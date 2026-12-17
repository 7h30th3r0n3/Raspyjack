#!/usr/bin/env python3
"""Draw a short message on the LCD framebuffer, then wait.

Used by the launcher to explain why RaspyJack did not start, before the app
(and its own display code) is running.

Usage: show_fb_message.py TITLE BODY [SECONDS]
"""
import sys
import time

import numpy
from PIL import Image, ImageDraw, ImageFont

FRAMEBUFFER_DEVICE = "/dev/fb0"
FRAMEBUFFER_SYSFS = "/sys/class/graphics/fb0"
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MARGIN = 8


def read_sysfs(name):
    with open("%s/%s" % (FRAMEBUFFER_SYSFS, name)) as sysfs_file:
        return sysfs_file.read().strip()


def wrap_text(draw, text, font, max_width):
    lines = []
    current = ""
    for word in text.split():
        candidate = (current + " " + word).strip()
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def render_message(width, height, title, body):
    image = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype(FONT_PATH, 13)
    except OSError:
        font = ImageFont.load_default()
    draw.rectangle([0, 0, width - 1, height - 1], outline=(255, 60, 60), width=2)
    draw.text((MARGIN, MARGIN), title, fill=(255, 60, 60), font=font)
    line_height = 18
    y = MARGIN + 26
    for line in wrap_text(draw, body, font, width - 2 * MARGIN):
        draw.text((MARGIN, y), line, fill=(255, 255, 255), font=font)
        y += line_height
    return image


def encode_for_framebuffer(image, stride, bits_per_pixel):
    pixels = numpy.asarray(image, dtype=numpy.uint16)
    height, width = pixels.shape[:2]
    red, green, blue = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    if bits_per_pixel == 16:
        packed = ((red >> 3) << 11) | ((green >> 2) << 5) | (blue >> 3)
        rows = packed.astype("<u2").tobytes()
        bytes_per_pixel = 2
    else:
        packed = numpy.stack([blue, green, red, numpy.full_like(red, 255)], axis=-1)
        rows = packed.astype(numpy.uint8).tobytes()
        bytes_per_pixel = 4
    row_bytes = width * bytes_per_pixel
    buffer = bytearray(stride * height)
    for y in range(height):
        buffer[y * stride : y * stride + row_bytes] = rows[y * row_bytes : (y + 1) * row_bytes]
    return bytes(buffer)


def main():
    if len(sys.argv) < 3:
        sys.exit("usage: show_fb_message.py TITLE BODY [SECONDS]")
    title, body = sys.argv[1], sys.argv[2]
    seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 5.0

    width, height = [int(value) for value in read_sysfs("virtual_size").split(",")]
    stride = int(read_sysfs("stride"))
    bits_per_pixel = int(read_sysfs("bits_per_pixel"))
    if bits_per_pixel not in (16, 32):
        sys.exit("unsupported framebuffer depth: %d bpp" % bits_per_pixel)

    image = render_message(width, height, title, body)
    with open(FRAMEBUFFER_DEVICE, "wb") as framebuffer:
        framebuffer.write(encode_for_framebuffer(image, stride, bits_per_pixel))
    time.sleep(seconds)


if __name__ == "__main__":
    main()
