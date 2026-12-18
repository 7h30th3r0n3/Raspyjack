"""Settings > My alert sounds: your own sounds, played as alert tones."""


from quartermaster.system.language import message as ui_message
from quartermaster.alerts import drive_watch, tones
from quartermaster.ui.gfx import CONTENT_BOTTOM, FAINT, GOLD, MUTED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, ListMixin, Screen, empty_state

ADD = ("Copy MP3 or WAV files into quartermaster/tones, or press OK to add one from your phone. The first 6 seconds "
       "play.")


def used_by(app, tone):
    """The kinds of device that alert with this sound."""
    return [kind for kind in drive_watch.TYPES if drive_watch.tone_for(app.cfg, kind) == tone]


class MySounds(Screen, ListMixin):
    title = "MY ALERT SOUNDS"
    short_title = "MY SOUNDS"
    VISIBLE = 7
    EMPTY = ("No sounds of your own", ADD)

    def __init__(self):
        self.index = self.top = 0

    @staticmethod
    def sounds():
        return list(tones.my_tones())

    def note(self, app, sounds):
        if not sounds:
            return ""
        kinds = used_by(app, sounds[self.index])
        if kinds:
            return "Plays for " + ", ".join(drive_watch.NAMES[kind] for kind in kinds) + "."
        return "Unused. Pick it in Alert me about."

    def hints(self, app):
        if not self.sounds():
            return [("OK", "Add from phone"), ("Esc", ui_message("Back"))]
        return [("OK", "Play"), ("A", ui_message("Add")), ("D", ui_message("Delete")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        sounds = self.sounds()
        if not sounds:
            empty_state(c, "speaker", self.EMPTY[0], ADD)
            return
        self.clamp(len(sounds), self.VISIBLE)
        for row, tone in enumerate(sounds[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 16
            if self.top + row == self.index:
                c.select(y, 15)
            c.text((11, y + 2), tones.name(tone), font("ui", 10), TEXT, width=W - 110)
            used = len(used_by(app, tone))
            c.text_right(W - 14, y + 3, "%d kind%s" % (used, "" if used == 1 else "s") if used else "unused",
                         font("mono", 9), GOLD if used else MUTED)
        self.scrollbar(c, len(sounds), self.VISIBLE)
        c.text((10, CONTENT_BOTTOM - 13), self.note(app, sounds), font("ui", 8), FAINT, width=W - 20)

    def square(self, ui, c, app):
        """On a square HAT: the sounds as a list, with what plays the chosen one under it."""
        sounds = self.sounds()
        if not sounds:
            ui.empty_state(c, *self.EMPTY)
            return "OK add · K2 back"
        self.clamp(len(sounds), self.VISIBLE)
        entries = []
        for tone in sounds:
            used = len(used_by(app, tone))
            entries.append((tones.name(tone), str(used) if used else "", GOLD if used else MUTED))
        ui.listing(c, entries, self.index, self.note(app, sounds))
        return "OK play · K3 actions"

    def handle(self, key, app):
        sounds = self.sounds()
        self.clamp(len(sounds), self.VISIBLE)
        if self.move(key, len(sounds), self.VISIBLE):
            return True
        if key == "A" or (key == "ENTER" and not sounds):
            from quartermaster.ui.screens.uploads import PhoneSetup
            app.push(PhoneSetup(app))
        elif key == "ENTER" and sounds:
            app.preview(sounds[self.index])
        elif key == "D" and sounds:
            tone = sounds[self.index]
            app.confirm("Delete %s?" % tones.name(tone), "Kinds that play it go back to their own tone.", ui_message("Delete"),
                        lambda: self.delete(app, tone), danger=True)
        else:
            return super().handle(key, app)
        return True

    @staticmethod
    def delete(app, tone):
        path = tones.my_path(tone)
        try:
            if path is not None:
                path.unlink()
        except OSError:
            app.toast("Could not delete it", FAINT)
            return
        sounds = {kind: drive_watch.DEFAULT_TONES.get(kind, "blip") if value == tone else value
                  for kind, value in app.cfg.get("drive_alert_sounds", {}).items()}
        app.change("drive_alert_sounds", sounds)
        app.toast("Deleted %s" % tones.name(tone), MUTED)
