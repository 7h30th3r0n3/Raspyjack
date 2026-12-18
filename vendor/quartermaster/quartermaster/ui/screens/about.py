"""About, Check for updates, and the tips."""



from quartermaster.system.language import message as ui_message
from quartermaster import __version__
from quartermaster.online import updates_check
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, FAINT, GOLD, GREEN, MUTED, TEXT, W, font,
                                  image)
from quartermaster.ui.screens.base import TOP, WHITE, Details, Screen


REPO = "github.com/valleytechsolutions/Quartermaster"


THANKS = ("Thanks to justcallmekoko, Code_Hedge, Ekoms_Savior, Jesse Hale, ChrisDaCrunk, Vileer from "
          "Hacker\u00a0Gadgets, LocoSp, Awok and Talking Sasquach")


class Updates(Screen):
    title = "UPDATES"
    refresh = 0.5
    COLORS = {updates_check.LATEST: GREEN, updates_check.STORE: GOLD, updates_check.GITHUB: GOLD}

    def hints(self, app):
        return [("OK", "Check again"), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        state, text = app.update_state()
        c.text((10, TOP + 2), "Quartermaster %s" % __version__, font("bold", 12), GOLD)
        if state in ("busy", ""):
            text, color = "Checking…", MUTED
        else:
            color = self.COLORS.get(state, AMBER)
        for i, line in enumerate(c.wrap(text, W - 20, font("ui", 10))[:3]):
            c.text((10, TOP + 24 + i * 14), line, font("ui", 10), color)
        install = "Use the DIY package to update your Pi." if app.square else "Use the AppStore on the Cardputer."
        note = c.wrap("Apps never update by themselves. %s Quartermaster only asks, and never downloads anything."
                      % install, W - 20, font("ui", 8))[:3]
        for i, line in enumerate(note):
            c.text((10, CONTENT_BOTTOM - 2 - (len(note) - i) * 11), line, font("ui", 8), FAINT)

    def handle(self, key, app):
        if key == "ENTER":
            app.check_updates()
            return True
        return super().handle(key, app)


class About(Screen):
    title = "ABOUT"

    def hints(self, app):
        return [("T", "Tips"), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        c.paste(c.art("quartermaster-logo-dark.png", (120, 84)), (8, TOP + 3))
        c.text((126, TOP + 2), "Quartermaster", font("display", 17), GOLD)
        c.text((126, TOP + 23), "Version %s" % __version__, font("ui", 10), TEXT)
        c.text((126, TOP + 36), "Local test preview" if "~" in __version__ else "Wardriver for every radio",
               font("ui", 9), MUTED)
        c.text((126, TOP + 47), "for the Raspberry Pi" if app.square else "for the CardputerZero", font("ui", 9), MUTED)
        c.text((126, TOP + 60), REPO, font("ui", 7), FAINT)
        for i, line in enumerate(c.wrap(THANKS, W - 134, font("ui", 7))[:3]):
            c.text((126, TOP + 69 + i * 8), line, font("ui", 7), MUTED)
        y = CONTENT_BOTTOM - 37
        c.rect((8, y, W - 8, y + 34), fill=WHITE, radius=6)
        c.paste(image("bwm-logo.png", (28, 28)), (16, y + 3))
        c.paste(image("vts-logo.png", (28, 28)), (W - 42, y + 3))
        c.text_center(W // 2, y + 5, "Valleytech Solutions", font("bold", 11), (0, 0, 0))
        c.text_center(W // 2, y + 19, "GPL-3.0 open source", font("ui", 9), (90, 90, 90))

    def handle(self, key, app):
        if key == "T":
            app.push(Tips())
            return True
        return super().handle(key, app)


class Tips(Details):
    def __init__(self):
        super().__init__("TIPS")

    def rows(self, app):
        controls = [
            ("F  X  Z  C", "Up, down, left, right. The arrow keys work too."),
            ("OK", "Open or confirm"),
            ("Esc", ui_message("Back")),
            ("Sym", "Then a key: the symbol printed on it"),
            ("Tab", "In a text box: lists every symbol"),
            ("Space", "Start or stop a wardrive from the menu"),
        ]
        battery_help = ("At 5 % off the charger, a loud alarm sounds. Quartermaster saves and stops the wardrive. "
                        "At 3 % Quartermaster closes so the Cardputer can switch off safely.")
        if app.square:
            battery_help = ("When a system battery gauge reports 5 %, a running wardrive is saved in full and "
                            "keeps recording. Almost empty, a running wardrive is saved and Quartermaster closes.")
            controls = [("Joystick", "Move through menus. Press the stick or K1 to select."),
                        ("K2", "Go back."),
                        ("K3", "Tap for Home. Hold for actions or Check controls."),
                        ("Text", "Hold K3 for the keyboard. Press K1 to type. K2 closes it."),
                        ("USB", "An external keyboard works too.")]
            if app.square.handheld:
                controls = [("D-pad", "Move through menus."), ("A", "Select or confirm."),
                            ("B", "Go back. On the main menu, open the quit prompt."),
                            ("X", "Open actions or open the on-screen keyboard."),
                            ("Text", "Move to a character and press A. Press X to close the keyboard.")]
        return [("", ui_message("Keys"), GOLD), *controls,
            ("", ui_message("Wardrive"), GOLD),
            ("", "Every Wi-Fi adapter scans at once, with Bluetooth beside them. Rows are logged only with a GPS "
                 "fix, so WiGLE accepts every one.", MUTED),
            ("", "Each device is listed once. Its strongest and weakest sightings are always written, which is "
                 "the closest and the farthest point you heard it from.", MUTED),
            ("", battery_help, MUTED),
            ("", "Uploads", GOLD),
            ("", "Add your keys once under Settings > Keys. Finished logs are then sent to WiGLE, WDGWars and "
                 "Wardrift whenever the device is online.", MUTED),
            ("", ui_message("Stats"), GOLD),
            ("", "Your own numbers and ranks on WiGLE, WDGWars and Wardrift, one page each. WiGLE and WDGWars "
                 "answer with your upload keys. Wardrift asks you to sign in once.", MUTED),
            ("", ui_message("Recon"), GOLD),
            ("", "Watches for cameras, trackers and other surveillance gear. It never runs together with a "
                 "wardrive.", MUTED),
            ("", "A match is broadcast evidence, not proof of recording, intent or ownership.", FAINT),
        ]
