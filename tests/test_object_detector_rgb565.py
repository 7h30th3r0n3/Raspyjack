#!/usr/bin/env python3
"""The RGB565 framebuffer packing used by object_detector.

The capture thread writes the preview frame to the LCD framebuffer as
little-endian RGB565; a wrong packing would show garbage, and the variable
being undefined (the original bug) killed the thread outright.
"""

import unittest

try:
    import numpy as np
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False


def pack_rgb565(rgb_frame):
    """Same expression object_detector uses."""
    return (
        ((rgb_frame[:, :, 0].astype(np.uint16) & 0xF8) << 8)
        | ((rgb_frame[:, :, 1].astype(np.uint16) & 0xFC) << 3)
        | (rgb_frame[:, :, 2].astype(np.uint16) >> 3)
    ).astype("<u2")


@unittest.skipUnless(HAVE_NUMPY, "numpy not installed")
class Rgb565Packing(unittest.TestCase):
    def test_size_matches_framebuffer(self):
        W, H = 320, 170
        frame = np.zeros((H, W, 3), dtype=np.uint8)
        self.assertEqual(len(pack_rgb565(frame).tobytes()), W * H * 2)

    def test_primary_colors(self):
        frame = np.zeros((1, 4, 3), dtype=np.uint8)
        frame[0, 0] = [255, 0, 0]
        frame[0, 1] = [0, 255, 0]
        frame[0, 2] = [0, 0, 255]
        frame[0, 3] = [255, 255, 255]
        out = pack_rgb565(frame)
        self.assertEqual(int(out[0, 0]), 0xF800)  # red
        self.assertEqual(int(out[0, 1]), 0x07E0)  # green
        self.assertEqual(int(out[0, 2]), 0x001F)  # blue
        self.assertEqual(int(out[0, 3]), 0xFFFF)  # white


if __name__ == "__main__":
    unittest.main()
