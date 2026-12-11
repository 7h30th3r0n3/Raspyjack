"""SDL display and gamepad input for the R36MAX."""

from contextlib import ExitStack
from ctypes import byref, c_int, create_string_buffer
import os
import sys

from quartermaster.ui.keys import Key


class HandheldIO:
    profile = "r36max"
    width = height = 240

    def __init__(self):
        try:
            import sdl2 as sdl
        except RuntimeError as exc:
            raise OSError(str(exc)) from exc
        self._sdl = sdl

        with ExitStack() as opened:
            opened.callback(sdl.SDL_Quit)
            if sdl.SDL_Init(sdl.SDL_INIT_VIDEO | sdl.SDL_INIT_GAMECONTROLLER) != 0:
                raise self._error("Initialize SDL")
            windowed = os.environ.get("QUARTERMASTER_WINDOWED") == "1" or sdl.SDL_GetCurrentVideoDriver() == b"dummy"
            flags = sdl.SDL_WINDOW_SHOWN if windowed else sdl.SDL_WINDOW_FULLSCREEN_DESKTOP
            window = sdl.SDL_CreateWindow(b"Quartermaster", sdl.SDL_WINDOWPOS_UNDEFINED, sdl.SDL_WINDOWPOS_UNDEFINED,
                                          720, 720, flags)
            if not window:
                raise self._error("Open the display")
            opened.callback(sdl.SDL_DestroyWindow, window)
            sdl.SDL_ShowCursor(sdl.SDL_DISABLE)

            self._renderer = sdl.SDL_CreateRenderer(window, -1, 0)
            if not self._renderer:
                raise self._error("Open the renderer")
            opened.callback(sdl.SDL_DestroyRenderer, self._renderer)
            if sdl.SDL_RenderSetLogicalSize(self._renderer, self.width, self.height) != 0:
                raise self._error("Set the square display size")
            self._texture = sdl.SDL_CreateTexture(self._renderer, sdl.SDL_PIXELFORMAT_RGB24,
                                                  sdl.SDL_TEXTUREACCESS_STREAMING, self.width, self.height)
            if not self._texture:
                raise self._error("Create the display texture")
            opened.callback(sdl.SDL_DestroyTexture, self._texture)

            width, height = c_int(), c_int()
            sdl.SDL_GetRendererOutputSize(self._renderer, byref(width), byref(height))
            driver = (sdl.SDL_GetCurrentVideoDriver() or b"unknown").decode(errors="replace")
            print("SDL video %s, output %dx%d" % (driver, width.value, height.value), file=sys.stderr)
            count = sdl.SDL_NumJoysticks()
            print("SDL joysticks detected: %d" % count, file=sys.stderr)
            for index in range(count):
                name = (sdl.SDL_JoystickNameForIndex(index) or b"unknown").decode(errors="replace")
                guid = create_string_buffer(33)
                sdl.SDL_JoystickGetGUIDString(sdl.SDL_JoystickGetDeviceGUID(index), guid, len(guid))
                status = "unmapped"
                if sdl.SDL_IsGameController(index):
                    controller = sdl.SDL_GameControllerOpen(index)
                    status = "mapped but could not open"
                    if controller:
                        status = "mapped"
                        opened.callback(sdl.SDL_GameControllerClose, controller)
                print("  %s (%s, %s)" % (name, guid.value.decode(), status), file=sys.stderr)
            sdl.SDL_StartTextInput()
            opened.callback(sdl.SDL_StopTextInput)
            self._resources = opened.pop_all()

        self._buttons = {
            sdl.SDL_CONTROLLER_BUTTON_DPAD_UP: "UP", sdl.SDL_CONTROLLER_BUTTON_DPAD_DOWN: "DOWN",
            sdl.SDL_CONTROLLER_BUTTON_DPAD_LEFT: "LEFT", sdl.SDL_CONTROLLER_BUTTON_DPAD_RIGHT: "RIGHT",
            sdl.SDL_CONTROLLER_BUTTON_A: "ENTER", sdl.SDL_CONTROLLER_BUTTON_B: "ESC",
            sdl.SDL_CONTROLLER_BUTTON_X: "TAB",
        }
        self._keys = {
            sdl.SDLK_UP: "UP", sdl.SDLK_DOWN: "DOWN", sdl.SDLK_LEFT: "LEFT", sdl.SDLK_RIGHT: "RIGHT",
            sdl.SDLK_RETURN: "ENTER", sdl.SDLK_KP_ENTER: "ENTER", sdl.SDLK_ESCAPE: "ESC", sdl.SDLK_TAB: "TAB",
            sdl.SDLK_BACKSPACE: "BACKSPACE", sdl.SDLK_DELETE: "DELETE",
        }

    def _error(self, action):
        detail = self._sdl.SDL_GetError().decode(errors="replace")
        return OSError("%s: %s" % (action, detail))

    def show(self, image):
        sdl = self._sdl
        if image.size != (self.width, self.height):
            raise ValueError("Expected a %dx%d frame" % (self.width, self.height))
        rgb = image.convert("RGB").tobytes()
        if sdl.SDL_UpdateTexture(self._texture, None, rgb, self.width * 3) != 0:
            raise self._error("Update the display texture")
        if sdl.SDL_RenderClear(self._renderer) != 0 or sdl.SDL_RenderCopy(self._renderer, self._texture, None, None) != 0:
            raise self._error("Draw the display frame")
        sdl.SDL_RenderPresent(self._renderer)

    def poll(self, timeout):
        sdl = self._sdl
        event = sdl.SDL_Event()
        ready = (sdl.SDL_WaitEventTimeout(byref(event), max(1, round(timeout * 1000))) if timeout > 0
                 else sdl.SDL_PollEvent(byref(event)))
        keys = []
        while ready:
            if event.type == sdl.SDL_QUIT:
                keys.append(Key("QUIT"))
            elif event.type == sdl.SDL_CONTROLLERBUTTONDOWN:
                if name := self._buttons.get(event.cbutton.button):
                    keys.append(Key(name))
            elif event.type == sdl.SDL_KEYDOWN:
                if name := self._keys.get(event.key.keysym.sym):
                    keys.append(Key(name, repeat=bool(event.key.repeat)))
            elif event.type == sdl.SDL_TEXTINPUT:
                for char in event.text.text.decode(errors="replace"):
                    if char.isprintable():
                        keys.append(Key("SPACE" if char == " " else char.upper(), char))
            ready = sdl.SDL_PollEvent(byref(event))
        return keys

    def flush(self):
        sdl = self._sdl
        sdl.SDL_PumpEvents()
        for kind in (sdl.SDL_KEYDOWN, sdl.SDL_TEXTINPUT, sdl.SDL_CONTROLLERBUTTONDOWN):
            sdl.SDL_FlushEvent(kind)

    def close(self):
        self._resources.close()
