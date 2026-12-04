"""Stats, in the menu: your own standing on WiGLE, WDGWars and Wardrift.

The first page shows all three sites with their main number. Right goes through one page per site: its logo, who
you are there, the main number and how it grew, your ranks, the bar that matters most on that site and six more
numbers. The numbers come from quartermaster.online.stats, which keeps the last answer of each site for when there is no
internet. A square screen shows the same four pages, with the numbers of a site as a list to scroll.
"""

import functools
import re

from PIL import Image, ImageDraw

from quartermaster.online import stats
from quartermaster.ui.gfx import (AMBER, BG, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GOLD_DIM, GOLD_INK, GREEN, LINE, MUTED,
                                  RED, SURFACE, SURFACE_2, TEXT, VIOLET, W, font)
from quartermaster.ui.screens import TOP, WHITE, Keys, Screen, TextInput

PAGES = ("all",) + stats.SERVICES
TABS = {"all": "ALL", "wigle": "WiGLE", "wdgwars": "WDGWars", "wardrift": "Wardrift"}
COLORS = {"wigle": CYAN, "wdgwars": GREEN, "wardrift": VIOLET}
WHAT = {"wigle": "Wi-Fi networks", "wdgwars": "Total found", "wardrift": "Networks"}
BRIEF = {"wigle": "Wi-Fi", "wdgwars": "found", "wardrift": "networks"}
WHY = {stats.OFFLINE: "no internet", stats.BUSY: "no answer", stats.ERROR: "site error"}
KEY_ROW = {"wigle": 1, "wdgwars": 3}
REFUSED = (150, 24, 28)
LINK = {"wigle": "Add your WiGLE API name and token under Settings > Keys. The same key sends your logs.",
        "wdgwars": "Add your WDGWars API key under Settings > Keys. The same key sends your logs.",
        "wardrift": "Sign in with your Wardrift account to see your stats. The upload key cannot read them. "
                    "Your password goes to Wardrift only and is never saved."}
TAB_TOP, TAB_H = TOP - 2, 13
BODY = TAB_TOP + TAB_H + 5
SPLIT = 172
UNITS = ((10 ** 12, "T"), (10 ** 9, "B"), (10 ** 6, "M"), (10 ** 3, "K"))
GROUPED = re.compile(r"\d{1,3}(?:,\d{3})+")
LINK_SQUARE = ("Sign in with your Wardrift account. The upload key cannot read stats. Your password goes to "
               "Wardrift only and is never saved.")
NOT_ERASED = "Storage problem. Wardrift is back after a restart"
# A mark 14 high. With half of that as the radius every Pillow version draws the same round ends.
ROUND = {"height": 13, "radius": 7}


def fmt(value):
    return "—" if value is None else "{:,}".format(value)


def short(value):
    """48,211 as 48.2K, for a number with little room."""
    if value is None:
        return "—"
    for place, (size, unit) in enumerate(UNITS):
        if abs(value) >= size:
            text = ("%.1f" % (value / size)).rstrip("0").rstrip(".")
            if place and text.lstrip("-") == "1000":
                text, unit = text[:-3], UNITS[place - 1][1]
            return text + unit
    return str(value)


def compact(text):
    """The same words with every long number in short: 812 / 48,211 as 812 / 48.2K."""
    return GROUPED.sub(lambda found: short(int(found.group().replace(",", ""))), text)


def snug(c, text, room, face):
    """The text when it fits the room, else with its long numbers in short, else cut."""
    return text if c.text_width(text, face) <= room else c.fit(compact(text), room, face)


def rank(value):
    return "—" if value is None else "#{:,}".format(value)


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return "%d min ago" % (seconds // 60)
    if seconds < 86400:
        return "%d h ago" % (seconds // 3600)
    days = seconds // 86400
    return "%d day%s ago" % (days, "" if days == 1 else "s")


def tiles(service, n):
    """The six smaller numbers of a site: (name, text)."""
    if service == "wigle":
        return [("Bluetooth", fmt(n.get("bluetooth"))), ("Cell towers", fmt(n.get("cell"))),
                ("This month", fmt(n.get("month"))), ("Last month", fmt(n.get("last_month"))),
                ("Sightings", short(n.get("locations"))), ("All Wi-Fi", fmt(n.get("wifi_all")))]
    if service == "wdgwars":
        return [("Wi-Fi", fmt(n.get("wifi"))), ("Bluetooth", fmt(n.get("ble"))),
                ("Aircraft", fmt(n.get("aircraft"))), ("Mesh nodes", fmt(n.get("mesh"))),
                ("Badges", fmt(n.get("badges"))), ("Rank", rank(n.get("rank")))]
    streak = n.get("streak")
    return [("Routes", fmt(n.get("routes"))), ("Threats", fmt(n.get("threats"))),
            ("Streak", "%s day%s" % (fmt(streak), "" if streak == 1 else "s") if streak is not None else "—"),
            ("Level", fmt(n.get("level"))), ("Coin", fmt(n.get("coin"))), ("To next level", fmt(n.get("to_next")))]


def trend(now, before):
    """A rank against the one before, where a smaller number is a better place: "▲12", "▼3" or ""."""
    if now is None or before is None or now == before:
        return ""
    return "▲%s" % fmt(before - now) if now < before else "▼%s" % fmt(now - before)


def pills(service, n):
    """The marks under the main number: (text, the same without its trend, color)."""
    out = []
    if service == "wigle":
        for name, key, before, color in (("World", "rank", "prev_rank", GOLD),
                                         ("Month", "month_rank", "prev_month_rank", CYAN)):
            if n.get(key) is not None:
                plain = "%s %s" % (name, rank(n[key]))
                out.append(("%s %s" % (plain, trend(n[key], n.get(before))), plain, color))
    elif service == "wdgwars":
        if n.get("gang"):
            out.append((n["gang"], n["gang"], GREEN))
        if n.get("level") is not None:
            out.append(("Level %s" % fmt(n["level"]), "Level %s" % fmt(n["level"]), GOLD))
        elif n.get("badges"):
            out.append(("★ %s badge%s" % (fmt(n["badges"]), "" if n["badges"] == 1 else "s"),
                        "★ %s" % fmt(n["badges"]), GOLD))
    else:
        if n.get("level") is not None:
            out.append(("Lv %s %s" % (fmt(n["level"]), n.get("class") or ""), "Lv %s" % fmt(n["level"]), GOLD))
        if n.get("faction"):
            out.append((n["faction"], n["faction"], VIOLET))
    return [(text.strip(), plain, color) for text, plain, color in out]


def facts(service, n):
    """The same marks as rows for a narrow screen: (name, text, color)."""
    if service == "wigle":
        return [(name, ("%s %s" % (rank(n[key]), trend(n[key], n.get(before)))).strip(), color)
                for name, key, before, color in (("World rank", "rank", "prev_rank", GOLD),
                                                 ("Month rank", "month_rank", "prev_month_rank", CYAN))
                if n.get(key) is not None]
    if service == "wdgwars":
        level = [("Level", fmt(n["level"]), GOLD)] if n.get("level") is not None else []
        return ([("Gang", n["gang"], GREEN)] if n.get("gang") else []) + level
    return [(name, n[key], color) for name, key, color in (("Class", "class", GOLD), ("Faction", "faction", VIOLET))
            if n.get(key)]


def meter(service, n):
    """The one bar that matters most on each site: (title, value, part from 0 to 1 or None, color), or None."""
    if service == "wigle":
        month, last = n.get("month"), n.get("last_month")
        if month is None:
            return None
        return ("Month vs last", "%s / %s" % (fmt(month), fmt(last or 0)),
                max(0, month) / max(last or 0, month, 1), CYAN)
    if service == "wdgwars":
        used, cap = n.get("new_used"), n.get("new_cap")
        if used is None or not cap or cap < 0:
            return None
        part = max(0, used) / cap
        return "New APs today", "%s / %s" % (fmt(used), fmt(cap)), part, AMBER if part >= 0.8 else GREEN
    exp, left = n.get("exp"), n.get("to_next")
    if left is None:
        return None
    level = n.get("level")
    title = "To level %s" % fmt(level + 1) if level is not None else "To next level"
    part = exp / (exp + left) if exp is not None and exp >= 0 and left >= 0 and exp + left > 0 else None
    return title, "%s exp to go" % fmt(left), part, VIOLET


def subline(service, n, signed_in=""):
    """Who you are on the site, under its name."""
    who = n.get("user") or signed_in
    if service == "wardrift" and n.get("hero"):
        who = "%s · %s" % (n["hero"], who) if who and who != n["hero"] else n["hero"]
    since = n.get("first") or n.get("since")
    return " · ".join(part for part in (who, "since %s" % since[:4] if since else "") if part)


def gain(view, now):
    """How the main number moved, as (text, color), or None. The growth is "this week" only when it is the growth
    of about a week: a longer time since the last look is said in days."""
    grown = view["growth"]
    if grown and grown[0] > 0:
        days = max(1, round(grown[1] / 86400))
        return "▲ %s %s" % (fmt(grown[0]), "this week" if days in (6, 7) else "in %d day%s"
                            % (days, "" if days == 1 else "s")), GREEN
    if view["last_find"]:
        return "Last new find %s" % ago(now - view["last_find"]), MUTED
    return None


def chip(view):
    """The state of a site in a word, as (text, color, fill), or None."""
    state, numbers = view["state"], view["numbers"]
    if view["busy"]:
        return ("READING" if view["ready"] else "SIGNING IN"), MUTED, SURFACE_2
    if state == stats.AUTH:
        return "KEY REFUSED", WHITE, REFUSED
    if state == stats.NO_KEY:
        return "NO KEY", MUTED, SURFACE_2
    if state == stats.SIGN_IN:
        return "SIGN IN", GOLD, GOLD_DIM
    if state == stats.OK and numbers:
        return "LIVE", GREEN, SURFACE_2
    if state:
        return ("SAVED", AMBER, SURFACE_2) if numbers else ("NO ANSWER", AMBER, SURFACE_2)
    return None


def word(view):
    """The same in small letters for a narrow screen, as (text, color)."""
    mark = chip(view)
    if mark is None:
        return "", MUTED
    return ("refused", RED) if mark[0] == "KEY REFUSED" else (mark[0].lower(), mark[1])


def notice(view, app):
    """What a site's page says when it has no numbers to show: (title, words, color of the words)."""
    service, name, state = view["service"], view["name"], view["state"]
    if view["busy"] and not view["ready"]:
        return "Signing in", "Asking Wardrift now.", MUTED
    if view["busy"]:
        return "Reading your stats", "Asking %s now." % name, MUTED
    if not state:
        return "Waiting to ask", "%s is asked within a minute." % name, MUTED
    if state == stats.SIGN_IN:
        if view["detail"] == stats.ENDED:
            return "Sign in to Wardrift", stats.ENDED + ".", AMBER
        return "Sign in to Wardrift", LINK_SQUARE if app.square else LINK[service], MUTED
    if state == stats.NO_KEY:
        return "%s is not linked" % name, LINK[service], MUTED
    if state == stats.AUTH:
        return view["detail"] or "%s did not accept the key" % name, "Check the key under Settings > Keys.", MUTED
    again, wait = "K3 > Refresh asks again." if app.square else "Press R to ask again.", app.stats.wait(service)
    if wait > 90:
        again = "It is asked again in %d min." % ((wait + 59) // 60)
    return view["detail"] or "No answer yet", "Nothing is saved from %s yet. %s" % (name, again), MUTED


def plain(view, app):
    """The same with a title that always fits: the state in two words, and what the site said in the words."""
    title, words, tint = notice(view, app)
    if title == view["detail"]:
        words = "%s. %s" % (title.rstrip("."), words)
    mark = chip(view)
    return (mark[0].capitalize() if mark else "Waiting"), words, tint


def brief(view, app, narrow=False):
    """A site with no numbers to show, in a few words."""
    state = view["state"]
    if not view["busy"] and state == stats.NO_KEY:
        return "No key yet"
    if not view["busy"] and state == stats.SIGN_IN:
        return "Sign in again" if view["detail"] == stats.ENDED else "Not signed in yet"
    if narrow and not view["busy"] and state:
        return "Check the key" if state == stats.AUTH else WHY.get(state, "no answer").capitalize()
    return notice(view, app)[0]


@functools.lru_cache(maxsize=16)
def _corners(size, radius):
    scale = 4
    mask = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size * scale - 1, size * scale - 1), radius=radius * scale,
                                           fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


_plates = {}


def plate(service, picture, size):
    """A site's logo on a white rounded square, as Quartermaster Desktop draws it: a picture that is about square
    fills it, and a wordmark is fitted inside it whole."""
    kept = _plates.get((service, size))
    if kept is not None and kept[0] is picture:
        return kept[1]
    wide = picture.width / picture.height
    scale = (max if 0.8 <= wide <= 1.25 else min)(size / picture.width, size / picture.height)
    width, height = max(1, round(picture.width * scale)), max(1, round(picture.height * scale))
    scaled = picture.resize((width, height), Image.Resampling.LANCZOS)
    left, top = max(0, (width - size) // 2), max(0, (height - size) // 2)
    scaled = scaled.crop((left, top, left + min(width, size), top + min(height, size)))
    tile = Image.new("RGBA", (size, size), WHITE + (255,))
    tile.alpha_composite(scaled, ((size - scaled.width) // 2, (size - scaled.height) // 2))
    tile.putalpha(_corners(size, max(2, size // 4)))
    _plates[(service, size)] = (picture, tile)
    return tile


def badge(c, app, service, x, y, size):
    """The site's logo, or its first letters in the site's color until there is one."""
    picture = app.stats.logos.picture(service)
    if picture is not None:
        c.paste(plate(service, picture, size), (x, y))
        return
    c.rect((x, y, x + size - 1, y + size - 1), fill=COLORS[service], radius=max(2, size // 4))
    c.put((x + size / 2, y + size / 2), stats.NAMES[service][:2].upper(), font("bold", max(7, round(size * 0.38))),
          BG, "mm")


def tile(app):
    """What the menu says under Stats."""
    return "%d of 3 linked" % len(app.stats.linked(app.accounts())), MUTED


class StatsPages(Screen):
    title = "STATS"
    refresh = 2.0

    def __init__(self):
        self.page = self.row = self.top = 0
        self.asked = set()
        self.name = ""
        self.listed = None

    @property
    def service(self):
        return PAGES[self.page] if self.page else None

    def closed(self, app):
        app.stats.close()

    def views(self, app):
        """Ask the sites that are due, and what each one shows now. A site that Refresh asked and that gave no
        numbers says why."""
        saved = app.accounts()
        app.stats.opened()
        app.stats.refresh(saved)
        views = [app.stats.view(service, saved) for service in stats.SERVICES]
        for view in views:
            if view["service"] in self.asked and not view["busy"]:
                self.asked.discard(view["service"])
                if view["state"] != stats.OK and view["detail"]:
                    app.toast(view["detail"], AMBER, 4)
        return views

    def action(self, app, view=None):
        """What OK does on the page of a site, as (label, sentence, call), or None."""
        if view is None:
            view = app.stats.view(self.service, app.accounts())
        service = view["service"]
        if view["busy"]:
            return None
        if service == "wardrift":
            return None if view["ready"] else ("Sign in", "Press OK to sign in", lambda: self.sign_in(app))
        if not view["ready"]:
            return "Add key", "Press OK to add your key", lambda: self.open_keys(app, service)
        if view["state"] == stats.AUTH:
            return "Keys", "Press OK to open Keys", lambda: self.open_keys(app, service)
        return None

    def hints(self, app):
        saved = app.accounts()
        if not self.page:
            hints = [("Z/C", "Page"), ("F/X", "Move"), ("OK", "Open")]
            return hints + ([("R", "Refresh")] if app.stats.linked(saved) else []) + [("Esc", "Back")]
        view = app.stats.view(self.service, saved)
        hints = [("Z/C", "Page")]
        action = self.action(app, view)
        if action:
            hints.append(("OK", action[0]))
        return hints + self.more(app, view) + [("Esc", "Back")]

    def more(self, app, view):
        """What the page of a site offers beside OK."""
        hints = [("R", "Refresh")] if view["ready"] else []
        if view["service"] == "wardrift" and app.stats.kept():
            hints.append(("D", "Sign out") if app.stats.signed_in() else ("D", "Erase"))
        return hints

    def open_keys(self, app, service):
        screen = Keys()
        screen.index = KEY_ROW[service]
        app.push(screen)

    def sign_in(self, app):
        def named(name):
            self.name = name

            def given(word):
                app.toast("Signing in to Wardrift…", GOLD, 4)
                app.stats.sign_in(name, word, lambda answer: app.call_soon(lambda: self.signed(app, answer)))
            app.push(TextInput("Wardrift password", given, hint="It goes to Wardrift only and is never saved.",
                               limit=128, secret=True, strip=False, peek=True, ok="Sign in"))
        app.push(TextInput("Wardrift username", named, initial=self.name or app.stats.last_user(),
                           hint="The name you sign in with at wardrift.net.", limit=80, ok="Next"))

    def signed(self, app, answer):
        app.toast(answer.detail, GREEN if answer.state == stats.OK else AMBER, 6)

    def sign_out(self, app):
        """Sign out, or with no sign-in left erase the name and the numbers that are still kept. Both ask first."""
        signed = bool(app.stats.signed_in())

        def gone():
            self.name = ""
            if app.stats.sign_out():
                app.toast("Signed out of Wardrift" if signed else "Wardrift erased from this device")
            else:
                app.toast(NOT_ERASED, AMBER, 8)
        if signed:
            app.confirm("Sign out of Wardrift?",
                        "The sign-in and the saved Wardrift stats are erased from this device.", "Sign out", gone,
                        danger=True)
        else:
            app.confirm("Erase Wardrift?", "Your Wardrift name and the saved Wardrift stats are erased from this "
                        "device.", "Erase", gone, danger=True)

    def ask(self, app):
        """Refresh, by hand. When no site is asked, say why."""
        saved = app.accounts()
        wanted = stats.SERVICES if not self.page else (self.service,)
        started = app.stats.refresh(saved, manual=True, services=wanted)
        self.asked.update(started)
        if started:
            return
        linked = [service for service in wanted if app.stats.ready(service, saved)]
        if not linked and "wardrift" in wanted and app.stats.signing():
            words = "Already signing in"
        elif not linked:
            words = "Sign in to Wardrift first" if wanted == ("wardrift",) else "Add a key under Settings > Keys first"
        elif any(app.stats.busy(service) for service in linked):
            words = "Already reading"
        else:
            wait, service = min((app.stats.wait(service, saved), service) for service in linked)
            when = "a minute" if wait > stats.OFFLINE_GAP else "a moment"
            if wait > 90:
                words = "Try again in %d min" % ((wait + 59) // 60)
            elif app.stats.lately(service):
                words = "Just asked. Try again in %s" % when
            else:
                words = "Try again in %s" % when
        app.toast(words, AMBER)

    def handle(self, key, app):
        if key.name in ("LEFT", "RIGHT"):
            if not key.repeat:
                self.page = (self.page + (1 if key == "RIGHT" else -1)) % len(PAGES)
                self.top = 0
        elif key.name in ("UP", "DOWN"):
            step = 1 if key == "DOWN" else -1
            if not self.page:
                self.row = (self.row + step) % len(stats.SERVICES)
            elif app.square:
                self.top = max(0, self.top + step)
        elif key == "ENTER":
            if key.repeat:
                return True
            if not self.page:
                self.page, self.top = self.row + 1, 0
                return True
            action = self.action(app)
            if action is None:
                return False
            action[2]()
        elif key == "R":
            if not key.repeat:
                self.ask(app)
        elif key == "D" and self.service == "wardrift" and app.stats.kept():
            self.sign_out(app)
        else:
            return super().handle(key, app)
        return True

    def render(self, c, app):
        views = self.views(app)
        self.tabs(c)
        if self.page:
            self.site(c, app, views[self.page - 1])
        else:
            self.overview(c, app, views)

    def tabs(self, c):
        width = (W - 8) // len(PAGES)
        for i, page in enumerate(PAGES):
            x = 4 + i * width
            if i == self.page:
                c.rect((x + 1, TAB_TOP, x + width - 2, TAB_TOP + TAB_H), fill=GOLD, radius=4)
            c.put((x + width / 2, TAB_TOP + TAB_H / 2 + 0.5), TABS[page], font("bold", 9),
                  GOLD_INK if i == self.page else MUTED, "mm")

    def overview(self, c, app, views):
        now, height, gap = app.stats.clock(), 37, 2
        for i, view in enumerate(views):
            service, n = view["service"], view["numbers"]
            y = BODY - 2 + i * (height + gap)
            chosen = i == self.row
            c.rect((4, y, W - 5, y + height - 1), fill=SURFACE_2 if chosen else SURFACE,
                   outline=GOLD if chosen else LINE, radius=6)
            badge(c, app, service, 10, y + 5, 27)
            mark, right = chip(view), W - 13
            if n:
                face = font("display", 19)
                value = snug(c, fmt(n.get(stats.HEADLINE[service])), 132, face)
                c.text_right(right, y + 2, value, face, TEXT)
                below, color = WHAT[service], MUTED
                if mark and mark[0] != "LIVE":
                    below, color = "%s · %s" % (WHAT[service], mark[0].lower()), mark[1]
                c.text_right(right, y + 24, below, font("ui", 8), color)
                room = right - c.text_width(value, face) - 56
                under = min(room, right - c.text_width(below, font("ui", 8)) - 52)
                who = subline(service, n, app.stats.signed_in() if service == "wardrift" else "")
            else:
                width = int(c.text_width(mark[0], font("monob", 8))) + 10 if mark else 0
                if mark:
                    fill = BG if chosen and mark[2] == SURFACE_2 else mark[2]
                    c.pill(right - width, y + 12, mark[0], font("monob", 8), mark[1], fill, pad=5, **ROUND)
                room = under = right - width - 56
                who = brief(view, app)
                if c.text_width(who, font("ui", 9)) > under:
                    head = who.split(": ", 1)[0]
                    who = head if c.text_width(head, font("ui", 9)) <= under else brief(view, app, narrow=True)
            used = c.text((46, y + 5), view["name"], font("bold", 12), TEXT, width=room) + 8
            moved = gain(view, now)
            if moved and moved[1] == GREEN:
                for words in (moved[0], " ".join(moved[0].split(" ")[:2])):
                    if used + c.text_width(words, font("bold", 9)) <= room:
                        c.text((46 + used, y + 7), words, font("bold", 9), GREEN)
                        break
            c.text((46, y + 21), who, font("ui", 9), MUTED, width=under)

    def site(self, c, app, view):
        service, n, now = view["service"], view["numbers"], app.stats.clock()
        color, right = COLORS[service], W - 8
        badge(c, app, service, 8, BODY - 1, 28)
        mark = chip(view)
        width = int(c.text_width(mark[0], font("monob", 8))) + 10 if mark else 0
        if mark:
            c.pill(right - width, BODY, mark[0], font("monob", 8), mark[1], mark[2], pad=5, **ROUND)
        if not n:
            title, words, tint = notice(view, app)
            if c.text_width(title, font("bold", 10)) > right - 44:
                title, words, tint = plain(view, app)
            c.text((44, BODY - 2), view["name"], font("display", 15), TEXT, width=right - width - 50)
            c.text((44, BODY + 15), title, font("bold", 10), color)
            for i, line in enumerate(c.wrap(words, W - 24, font("ui", 10))[:4]):
                c.text((12, BODY + 35 + i * 12), line, font("ui", 10), tint)
            action = self.action(app, view)
            if action:
                face = font("bold", 10)
                half = int(c.text_width(action[1], face)) // 2 + 14
                c.rect((W // 2 - half, CONTENT_BOTTOM - 23, W // 2 + half, CONTENT_BOTTOM - 6), fill=GOLD, radius=8)
                c.put((W / 2, CONTENT_BOTTOM - 14), action[1], face, GOLD_INK, "mm")
            return
        named = c.text((44, BODY - 2), view["name"], font("display", 15), TEXT, width=SPLIT - 48)
        who = subline(service, n, app.stats.signed_in() if service == "wardrift" else "")
        c.text((44, BODY + 15), who, font("ui", 9), MUTED, width=SPLIT - 48)
        whole = n.get(stats.HEADLINE[service])
        value, face = next(((text, font("display", size)) for text in (fmt(whole), short(whole))
                            for size in (27, 23, 19) if c.text_width(text, font("display", size)) <= SPLIT - 14),
                           (short(whole), font("display", 19)))
        c.put((8, BODY + 54), value, face, TEXT, "ls")
        c.text((8, BODY + 56), WHAT[service], font("ui", 9), color)
        moved = gain(view, now)
        if moved:
            c.text((8, BODY + 67), snug(c, moved[0], SPLIT - 14, font("bold", 9)), font("bold", 9), moved[1])
        self.pills(c, pills(service, n), 8, BODY + 82, SPLIT - 14)
        self.meter(c, meter(service, n), 8, BODY + 99, SPLIT - 14)
        x0 = SPLIT + 2
        if view["time"]:
            read, room = ago(now - view["time"]), right - (width + 5 if mark else 0) - 53 - int(named)
            why = "%s · %s" % (read, WHY.get(view["state"], "no answer"))
            if not view["busy"] and view["state"] != stats.OK and c.text_width(why, font("ui", 8)) <= room:
                read = why
            c.text_right(right - (width + 5 if mark else 0), BODY + 2, c.fit(read, room, font("ui", 8)),
                         font("ui", 8), FAINT)
        rows = tiles(service, n)
        top = BODY + 18
        step = (CONTENT_BOTTOM - top) // len(rows)
        c.rect((x0, top, W - 5, top + step * len(rows) - 1), fill=SURFACE, radius=6)
        room = W - 19 - x0
        for i, (name, text) in enumerate(rows):
            y = top + i * step
            if i:
                c.line((x0 + 6, y, W - 11, y), fill=LINE)
            text = snug(c, text, room - 6 - c.text_width(name, font("ui", 9)), font("bold", 10))
            c.text_right(W - 12, y + (step - 12) // 2, text, font("bold", 10), TEXT if text != "—" else FAINT)
            c.text((x0 + 7, y + (step - 11) // 2), name, font("ui", 9), MUTED)

    def pills(self, c, marks, x, y, room):
        """Up to two marks side by side. With too little room the trends go first, then the second mark."""
        face = font("bold", 8)

        def width(texts):
            return sum(c.text_width(text, face) + 12 for text in texts) + 4 * (len(texts) - 1)
        for texts in ([text for text, _, _ in marks], [plain for _, plain, _ in marks],
                      [compact(plain) for _, plain, _ in marks]):
            if width(texts) <= room:
                break
        while len(texts) > 1 and width(texts) > room:
            texts.pop()
        for text, (_, _, color) in zip(texts, marks):
            text = c.fit(text, room - 12, face)
            x += c.pill(x, y, text, face, color, SURFACE_2, pad=6, **ROUND) + 4

    def meter(self, c, data, x, y, room):
        if data is None:
            return
        title, value, part, color = data
        face = font("bold", 8)
        title = snug(c, title, room // 2, font("ui", 8))
        value = snug(c, value, room - 6 - c.text_width(title, font("ui", 8)), face)
        c.text_right(x + room, y, value, face, TEXT)
        c.text((x, y), title, font("ui", 8), MUTED)
        if part is not None:
            c.progress((x, y + 11, x + room, y + 15), part, fg=color, bg=SURFACE_2)

    def square(self, ui, c, app):
        """The same four pages on a square screen. Returns the footer."""
        views = self.views(app)
        title = TABS[PAGES[self.page]] if self.page else self.title
        ui.heading(c, title, app.hw.battery)
        side = 4 if ui.large else 3
        x, y = 5 + int(c.text_width(title, ui.bold)) + 2 * side, (ui.top - side) // 2
        for i in range(len(PAGES)):
            c.rect((x, y, x + side - 1, y + side - 1), fill=GOLD if i == self.page else FAINT,
                   radius=side // 2 if ui.large else 0)
            x += 2 * side
        if self.page:
            return self.square_site(ui, c, app, views[self.page - 1])
        self.square_overview(ui, c, app, views)
        return "↔ · OK open · K3 actions" if app.stats.linked(app.accounts()) else "↔ site · OK open"

    @staticmethod
    def bar(c, x, y, track, first, visible, count):
        """The mark at the edge that says there is more to scroll to. Returns whether there is."""
        if count > visible:
            c.line((x, y + first * track // count, x, y + (first + visible) * track // count), fill=GOLD)
        return count > visible

    def square_overview(self, ui, c, app, views):
        now, size = app.stats.clock(), ui.size
        height = (ui.bottom - ui.top - 2) // len(views)
        side = 40 if ui.large else 20
        lift = ui.bold.size - ui.small.size
        for i, view in enumerate(views):
            service, n = view["service"], view["numbers"]
            y = ui.top + 2 + i * height
            if i == self.row:
                c.rect((2, y - 1, size - 3, y + height - 3), fill=SURFACE_2, outline=GOLD, radius=3)
            badge(c, app, service, 5, y - 1 + (height - 2 - side) // 2, side)
            x, right = 5 + side + (8 if ui.large else 4), size - 7
            said, tint = word(view)
            dropped = max(c.text_width(name, ui.bold) for name in stats.NAMES.values()) \
                + c.text_width(said, ui.small) + (5 if ui.large else 3) > right - x
            if dropped:
                said = ""
            c.text_right(right, y + lift, said, ui.small, tint)
            c.text((x, y), view["name"], ui.bold, TEXT, width=right - x)
            y += ui.bold.size + (5 if ui.large else 3)
            if n:
                value = n.get(stats.HEADLINE[service])
                shown, gap = fmt(value), 5 if ui.large else 4
                if c.text_width(shown, ui.bold) + gap + c.text_width(BRIEF[service], ui.small) > right - x:
                    shown = short(value)
                used = c.text((x, y), shown, ui.bold, TEXT, width=right - x) + gap
                c.text((x + used, y + lift), BRIEF[service], ui.small, MUTED, width=right - x - used)
                below = gain(view, now) or (subline(service, n, app.stats.signed_in() if service == "wardrift"
                                                    else ""), MUTED)
            else:
                words = brief(view, app, narrow=True)
                if said and words.lower() == said and c.text_width(brief(view, app), ui.small) <= right - x:
                    words = brief(view, app)
                c.text((x, y + lift), words, ui.small, tint if dropped else MUTED, width=right - x)
                below = None
            if ui.large and below:
                c.text((x, y + ui.bold.size + 5), snug(c, below[0], right - x, ui.small), ui.small, below[1])

    def square_site(self, ui, c, app, view):
        service, n, now, size = view["service"], view["numbers"], app.stats.clock(), ui.size
        if self.listed != (service, bool(n)):
            self.listed, self.top = (service, bool(n)), 0
        side = 44 if ui.large else 24
        y, step = ui.top + (3 if ui.large else 5), ui.small.size + 3
        badge(c, app, service, 4, y, side)
        x, top = 4 + side + (8 if ui.large else 5), y + side + (6 if ui.large else 4)
        action = self.action(app, view)
        foot = "↔ site" + (" · OK %s" % action[0].lower() if action else "") + (
            " · K3 actions" if self.more(app, view) else "")
        visible = max(1, (ui.bottom - top) // step)
        if not n:
            title, words, tint = plain(view, app)
            words = words.replace(" > ", "\u00a0>\u00a0")
            warns = word(view)[1]
            c.put((x, y + side / 2), title, ui.bold, warns if warns in (RED, AMBER) else COLORS[service], "lm")
            count = len(c.wrap(words, size - 10, ui.small))
            self.top = max(0, min(self.top, count - visible))
            ui.paragraph(c, words, top, tint, face=ui.small, offset=self.top)
            if self.bar(c, size - 1, top, visible * step, self.top, visible, count):
                foot = foot.replace("↔ site", "↔ site · ↕", 1)
            return self.snug_foot(c, ui, foot)
        value, room = n.get(stats.HEADLINE[service]), size - x - 4
        shown = fmt(value)
        face = next((font("display", height) for height in ((30, 26, 22) if ui.large else (17, 15))
                     if c.text_width(shown, font("display", height)) <= room), None)
        if face is None:
            face, shown = font("display", 22 if ui.large else 15), short(value)
        c.put((x, y + side - ui.small.size - (8 if ui.large else 5)), shown, face, TEXT, "ls")
        said, tint = word(view)
        c.text_right(size - 4, y + side - ui.small.size - 3, said, ui.small, tint)
        beside = room - (c.text_width(said, ui.small) + 4 if said else 0)
        label = WHAT[service]
        if c.text_width(label, ui.small) > beside:
            label = BRIEF[service][:1].upper() + BRIEF[service][1:]
        c.text((x, y + side - ui.small.size - 3), label, ui.small, COLORS[service], width=beside)
        rows, saved = [], not view["busy"] and view["state"] != stats.OK
        read = [("Read", ago(now - view["time"]), MUTED)] if view["time"] else []
        if saved and view["detail"]:
            rows.append(("", view["detail"], AMBER))
        if saved:
            rows += read
        who = subline(service, n, app.stats.signed_in() if service == "wardrift" else "")
        if who:
            rows.append(("", who, MUTED))
        moved = gain(view, now)
        if moved:
            rows.append(("", moved[0], moved[1]))
        rows += facts(service, n)
        bar = meter(service, n)
        if bar:
            rows.append((bar[0], bar[1], TEXT))
            if bar[2] is not None:
                rows.append((None, bar[2], bar[3]))
        rows += [(name, text, TEXT if text != "—" else FAINT) for name, text in tiles(service, n)]
        if not saved:
            rows += read
        lines = []
        for name, text, tint in rows:
            if name is None:
                lines.append(("bar", "", text, tint))
            elif not name:
                lines += [("words", "", part, tint) for part in c.wrap(text, size - 10, ui.small)]
            elif c.text_width(name, ui.small) + c.text_width(text, ui.small) + 8 <= size - 10:
                lines.append(("pair", name, text, tint))
            else:
                lines += [("pair", snug(c, name, size - 10, ui.small), "", tint),
                          ("pair", "", snug(c, text, size - 10, ui.small), tint)]
        self.top = max(0, min(self.top, len(lines) - visible))
        if self.bar(c, size - 1, top, visible * step, self.top, visible, len(lines)):
            foot = foot.replace("↔ site", "↔ site · ↕", 1)
        for kind, name, text, tint in lines[self.top:self.top + visible]:
            if kind == "bar":
                c.progress((5, top + 2, size - 6, top + (8 if ui.large else 6)), text, fg=tint, bg=SURFACE_2)
            elif kind == "words":
                c.text((5, top), text, ui.small, tint, width=size - 10)
            else:
                c.text((5, top), name, ui.small, MUTED)
                c.text_right(size - 6, top, text, ui.small, tint)
            top += step
        return self.snug_foot(c, ui, foot)

    @staticmethod
    def snug_foot(c, ui, foot):
        """The footer of a page, without the word site, and then without the word actions, when it is too long."""
        bare = foot.replace("↔ site", "↔", 1)
        for short in (foot, bare, bare.replace(" actions", "")):
            if c.text_width(short, ui.small) <= ui.size - 6:
                return short
        return short
