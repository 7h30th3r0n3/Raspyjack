"""The CardputerZero screen: a 320x170 RGB565 framebuffer."""

import fcntl
import mmap
import os
import struct

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602
# linux/fb.h: full records, including native unsigned-long widths and tail
# padding. A 64-bit kernel may serve a 32-bit process through its compat ABI,
# so use the Python process ABI rather than uname's machine name.
_FIXED_LAYOUTS = {4: struct.Struct("=16s5I3H2x4I3H2x"),
                  8: struct.Struct("=16sQ4I3H2xI4xQ2I3H2x")}
_VAR_INFO = struct.Struct("=40I")
_HIGH_RED = [v & 0xF8 for v in range(256)]
_HIGH_GREEN = [v >> 5 for v in range(256)]
_LOW_GREEN = [v << 3 & 0xE0 for v in range(256)]
_LOW_BLUE = [v >> 3 for v in range(256)]


def to_rgb565(img):
    """The picture as the screen takes it, made with Pillow alone. It never touches numpy, which the alert tones
    load on their own thread: a frame drawn while that import is still running would fail."""
    from PIL import Image, ImageChops
    r, g, b = img.convert("RGB").split()
    high = ImageChops.add(r.point(_HIGH_RED), g.point(_HIGH_GREEN))
    low = ImageChops.add(g.point(_LOW_GREEN), b.point(_LOW_BLUE))
    return Image.merge("LA", (low, high)).tobytes()


def _fixed_layout():
    try:
        return _FIXED_LAYOUTS[struct.calcsize("@L")]
    except KeyError:
        raise OSError("Unsupported framebuffer process ABI") from None


def _screen_info(fd, request, size):
    data = bytearray(size)
    try:
        fcntl.ioctl(fd, request, data)
    except SystemError as exc:
        # Surface an actionable startup error through the existing main() path.
        raise OSError("Framebuffer ioctl 0x%04x failed: %s" % (request, exc)) from exc
    return data


class FramebufferDisplay:
    profile = "cardputer"

    def __init__(self, device=None):
        self.device = device or os.environ.get("APPLAUNCH_LINUX_FBDEV_DEVICE", "/dev/fb0")
        self.fd, self.map = None, None
        self.fd = os.open(self.device, os.O_RDWR)
        try:
            var = _VAR_INFO.unpack_from(_screen_info(self.fd, FBIOGET_VSCREENINFO, _VAR_INFO.size))
            self.width, self.height, virtual_width, virtual_height, xoffset, yoffset, self.bpp = var[:7]
            layout = _fixed_layout()
            fix = layout.unpack_from(_screen_info(self.fd, FBIOGET_FSCREENINFO, layout.size))
            self.size, self.stride = fix[2], fix[9]
            if self.bpp != 16:
                raise OSError("Expected a 16-bit framebuffer")
            if (fix[3] != 0 or fix[5] != 2 or var[7] or var[20] or
                    var[8:17] != (11, 5, 0, 5, 6, 0, 0, 5, 0) or var[18]):
                raise OSError("Expected a packed true-color RGB565 framebuffer")
            self.offset = yoffset * self.stride + xoffset * 2
            row = self.width * 2
            if (not self.width or not self.height or not self.size or
                    virtual_width < xoffset + self.width or virtual_height < yoffset + self.height or
                    self.stride < (xoffset + self.width) * 2 or
                    self.offset + (self.height - 1) * self.stride + row > self.size):
                raise OSError("Framebuffer dimensions, stride or memory bounds are invalid")
            self.map = mmap.mmap(self.fd, self.size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        except BaseException:
            os.close(self.fd)
            self.fd = None
            raise

    def show(self, img):
        if self.map is None:
            raise OSError("Framebuffer is closed")
        if img.size != (self.width, self.height):
            img = img.resize((self.width, self.height))
        data = to_rgb565(img)
        row = self.width * 2
        if self.stride == row:
            self.map.seek(self.offset)
            self.map.write(data)
        else:
            for y in range(self.height):
                self.map.seek(self.offset + y * self.stride)
                self.map.write(data[y * row:(y + 1) * row])

    def close(self):
        mapped, fd = self.map, self.fd
        self.map, self.fd = None, None
        try:
            if mapped is not None:
                try:
                    row = b"\x00" * (self.width * 2)
                    for y in range(self.height):
                        mapped.seek(self.offset + y * self.stride)
                        mapped.write(row)
                finally:
                    mapped.close()
        finally:
            if fd is not None:
                os.close(fd)
