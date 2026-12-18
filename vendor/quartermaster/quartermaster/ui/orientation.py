"""Clockwise orientation of the two square Waveshare HATs and their joysticks."""

from PIL import Image

from quartermaster.ui.keys import Key


PROFILES = ("st7735-128", "st7789-240")
ANGLES = (0, 90, 180, 270)
_TRANSPOSE = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
              270: Image.Transpose.ROTATE_90}
_DIRECTIONS = ("UP", "RIGHT", "DOWN", "LEFT")


def checked(angle):
    if type(angle) is not int or angle not in ANGLES:
        raise ValueError("Waveshare rotation must be 0, 90, 180 or 270 degrees")
    return angle


def frame(image, angle):
    return image.transpose(_TRANSPOSE[angle]) if angle else image


def button(key, angle):
    """Map a physical joystick direction back into the rotated picture's coordinates."""
    if angle and key.name in _DIRECTIONS:
        name = _DIRECTIONS[(_DIRECTIONS.index(key.name) - angle // 90) % 4]
        return Key(name, char=key.char, repeat=key.repeat)
    return key


def apply(display, keyboard, angle):
    """Never change a CardputerZero framebuffer or another handheld's controls."""
    if getattr(display, "profile", None) not in PROFILES:
        return
    checked(angle)
    display.set_rotation(angle)
    if keyboard is not display:
        keyboard.set_rotation(angle)
