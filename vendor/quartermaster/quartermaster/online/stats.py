"""Your own standing on WiGLE, WDGWars and Wardrift, for the Stats screens.

WiGLE and WDGWars answer with the same keys the uploads use. Wardrift's upload key cannot read a dashboard, so
Wardrift asks for one sign-in with the account. Only the session it gives back is kept, never the password, and when
Wardrift ends that session the screen asks to sign in again.

Every answer is kept with the time it came, so the screens show the last numbers with no internet, and one point a
day of each site's main number shows how it grew. A site is asked only when refresh() is called, which the Stats
screens do while they are open.
"""

import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time
import urllib.parse

from quartermaster.online import accounts as keys, sitelogos, uploads
from quartermaster.system import faults

ENDPOINTS = dict(uploads.ENDPOINTS)
SERVICES = uploads.SERVICES
NAMES = keys.SERVICE_NAMES
HEADLINE = {"wigle": "wifi", "wdgwars": "total", "wardrift": "networks"}
TEXTS = ("user", "first", "last", "gang", "since", "hero", "class", "faction")

# How often each site is asked by itself while the screens are open. WiGLE keeps a tight daily allowance for its API.
EVERY = {"wigle": 3 * 3600, "wdgwars": 30 * 60, "wardrift": 30 * 60}
# The first look after a start asks unless the saved answer is newer than this.
FRESH = 10 * 60
# Refresh pressed by hand still waits this long between two questions to the same site.
MIN_GAP = 60
OFFLINE_GAP = 5
# A question no site answered, with no internet for one, is asked again this soon.
RETRY = 60
LONGEST_WAIT = 15 * 60
TIMEOUT = 20
# A question with no answer after this long counts as lost: the timeout of a request does not bound the name lookup.
LOST_AFTER = 4 * TIMEOUT + 10
HISTORY_DAYS = 400
WEEK = 7 * 86400
MAX_REPLY = 2 * 1024 * 1024
LARGEST = 10 ** 15
# A time stamp before the year 2000 is some other number: no wardriving site is that old.
EARLIEST = 946684800

OK, NO_KEY, SIGN_IN, AUTH, BUSY, OFFLINE, ERROR = "ok", "nokey", "signin", "auth", "busy", "offline", "error"
STATES = (OK, NO_KEY, SIGN_IN, AUTH, BUSY, OFFLINE, ERROR)
FACTIONS = {1: "Arcanum", 2: "Crusade", 3: "Technocracy"}
ENDED = "Wardrift ended the sign-in. Sign in again"
UNREADABLE = "%s sent an answer this version cannot read"


def path_for(accounts_path=None):
    """Where the answers are kept: beside the keys, in the folder only the user can read."""
    return Path(accounts_path or keys.PATH).with_name("stats.json")


class Answer:
    """What one question to a site gave: a state, a line for people, and the numbers when it worked. wait is how
    long the site wants to be left alone. reached is False when no site answered at all."""

    __slots__ = ("state", "detail", "data", "wait", "reached")

    def __init__(self, state, detail="", data=None, wait=0, reached=True):
        self.state, self.detail, self.data, self.wait, self.reached = state, str(detail)[:160], data, wait, reached

    def __repr__(self):
        return "Answer(%r, %r)" % (self.state, self.detail)


def _digits(text):
    return text.isascii() and text.isdigit()


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        value = int(value) if math.isfinite(value) else None
    elif isinstance(value, str):
        text = value.strip()
        digits = text[1:] if text.startswith("-") else text
        value = int(text) if _digits(digits) and len(digits) < 19 else None
    return value if isinstance(value, int) and abs(value) < LARGEST else None


def _first(data, *names):
    for name in names:
        value = _number(data.get(name)) if isinstance(data, dict) else None
        if value is not None:
            return value
    return None


def _place(data, *names):
    """A rank, or None for no place yet: sites send 0 for that."""
    for name in names:
        value = _first(data, name)
        if value is not None and value > 0:
            return value
    return None


def _text(value, limit=40):
    if isinstance(value, str) and value.strip():
        return "".join(ch for ch in value.strip() if ch.isprintable())[:limit].strip()
    return ""


def _date(when):
    """The day of a time as 2019-05-04, or "" for a time this system cannot tell."""
    try:
        return time.strftime("%Y-%m-%d", time.localtime(when))
    except (OverflowError, OSError, ValueError):
        return ""


def _day(value):
    """'2019-05-04 ...', a time stamp, or the name WiGLE gives an upload (20190504-00012), as 2019-05-04."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        when = value / 1000 if 1e11 < value < 1e14 else value
        return _date(when) if EARLIEST <= when <= 1e11 else ""
    text = _text(value, 64)
    if len(text) >= 9 and text[8] == "-" and _digits(text[:8]):
        text = "%s-%s-%s" % (text[:4], text[4:6], text[6:8])
    if len(text) >= 10 and text[4] == "-" and text[7] == "-" and _digits(text[:4] + text[5:7] + text[8:10]):
        return text[:10]
    return ""


def _when(value):
    """A saved time, or 0 for anything that is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value if 0 < value < 1e11 else 0


def _dict(value):
    return value if isinstance(value, dict) else {}


def tidy(numbers):
    """The numbers of one site with every value checked: words as short text, counts as whole numbers, and nothing
    else. What a site sends and what the file holds both pass through here before a screen draws them."""
    kept = {}
    for name, value in _dict(numbers).items():
        value = _text(value) if name in TEXTS else _number(value)
        if isinstance(name, str) and value not in (None, ""):
            kept[name] = value
    return kept


def read_wigle(data):
    stats = _dict(data.get("statistics"))
    both = dict(stats, **{k: v for k, v in data.items() if k != "statistics"})
    return tidy({
        "user": data.get("user") or data.get("userName") or stats.get("userName"),
        "wifi": _first(stats, "discoveredWiFiGPS", "discoveredWiFi"),
        "wifi_all": _first(stats, "discoveredWiFi"),
        "bluetooth": _first(stats, "discoveredBtGPS", "discoveredBt"),
        "cell": _first(stats, "discoveredCellGPS", "discoveredCell"),
        "locations": _first(stats, "totalWiFiLocations"),
        "month": _first(stats, "eventMonthCount"),
        "last_month": _first(stats, "eventPrevMonthCount"),
        "rank": _place(both, "rank"),
        "month_rank": _place(both, "monthRank"),
        "prev_rank": _place(both, "prevRank"),
        "prev_month_rank": _place(both, "prevMonthRank"),
        "first": _day(stats.get("first")),
        "last": _day(stats.get("last")),
    })


def _gang(value):
    if isinstance(value, dict):
        name = _text(value.get("name") or value.get("tag"))
        tag = _text(value.get("tag"), 8)
        return "%s [%s]" % (name[:37 - len(tag)].strip(), tag) if name and tag and tag != name else name
    return _text(value)


def read_wdgwars(data):
    user = _dict(data.get("user"))
    both = dict(user, **data)
    badges = both.get("badges")
    limit = both.get("new_ap_limit")
    used = cap = None
    if isinstance(limit, dict):
        used = _first(limit, "used", "count", "today")
        cap = _first(limit, "limit", "max", "cap")
    wifi, ble = _first(both, "wifi", "wifi_count"), _first(both, "ble", "bluetooth", "ble_count")
    aircraft, mesh = _first(both, "aircraft", "aircraft_count"), _first(both, "mesh", "meshcore", "mesh_count")
    total = _first(both, "total", "total_count")
    if total is None and any(v is not None for v in (wifi, ble, aircraft, mesh)):
        total = sum(v or 0 for v in (wifi, ble, aircraft, mesh))
    return tidy({
        "user": both.get("username") or both.get("name"),
        "total": total, "wifi": wifi, "ble": ble, "aircraft": aircraft, "mesh": mesh,
        "badges": len(badges) if isinstance(badges, list) else _number(badges),
        "gang": _gang(both.get("gang") or both.get("team")),
        "rank": _place(both, "rank", "position", "global_rank"),
        "level": _first(both, "level"),
        "new_used": used, "new_cap": cap,
        "since": _day(both.get("created_at") or both.get("joined") or both.get("member_since")),
    })


def _unwrap(data, *wanted):
    """Some answers hold the useful part one level down, under data or similar."""
    if any(k in data for k in wanted):
        return data
    for key in ("data", "dashboard", "result", "user", "profile"):
        inner = data.get(key)
        if isinstance(inner, dict) and any(k in inner for k in wanted):
            return inner
    return data


def read_wardrift(data):
    data = _unwrap(data, "characters", "wardrive")
    people = data.get("characters") if isinstance(data.get("characters"), list) else []
    hero = next((c for c in people if isinstance(c, dict)), {})
    drive = _dict(data.get("wardrive"))
    life = _dict(drive.get("lifetime"))
    faction = hero.get("faction")
    if not _text(faction):
        code = _number(hero.get("faction_id") if hero.get("faction_id") is not None else faction)
        faction = FACTIONS.get(code, "") if code is not None else ""
    user = _dict(data.get("user"))
    return tidy({
        "user": user.get("username") or data.get("username"),
        "hero": hero.get("name"),
        "class": hero.get("class_name"),
        "faction": faction,
        "level": _first(hero, "level"),
        "coin": _first(hero, "currency"),
        "to_next": _first(hero, "exp_to_next_level"),
        "networks": _first(life, "access_points_discovered"),
        "routes": _first(life, "routes_logged"),
        "threats": _first(life, "threats_flagged"),
        "streak": _first(drive, "streak_days"),
        "exp": _first(hero, "exp", "experience", "xp", "current_exp"),
        "since": _day(user.get("created_at") or data.get("created_at")),
    })


def _request(method, url, headers, body=None, timeout=TIMEOUT, agent=uploads.USER_AGENT):
    """Like the uploader's request, but reads the whole answer: a dashboard runs far past the 64 KiB an upload reply
    needs, and a cut answer is not JSON at all."""
    import http.client
    import ssl
    target = urllib.parse.urlsplit(url)
    if target.scheme == "https":
        conn = http.client.HTTPSConnection(target.hostname, target.port or 443, timeout=timeout,
                                           context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=timeout)
    try:
        conn.putrequest(method, (target.path or "/") + ("?" + target.query if target.query else ""),
                        skip_accept_encoding=True)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.putheader("User-Agent", agent)
        conn.putheader("Accept", "application/json")
        conn.putheader("Connection", "close")
        if body is not None:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        if body is not None:
            conn.send(body)
        response = conn.getresponse()
        return response.status, response.read(MAX_REPLY + 1)
    finally:
        conn.close()


def _decode(reply):
    """The answer as data, or None for one that is not JSON or is larger than any dashboard: that one was cut."""
    if len(reply) > MAX_REPLY:
        return None
    try:
        return json.loads(reply.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return None


def _ask(method, url, headers, body=None, picky=False):
    """picky: a site whose front door turns away what does not look like a browser (Wardrift's does on some
    routes). A refusal that is a web page rather than an answer is then asked once more as a browser."""
    status, reply = _request(method, url, headers, body)
    data = _decode(reply)
    if picky and status == 403 and data is None:
        status, reply = _request(method, url, headers, body, agent=uploads.BROWSER_AGENT)
        data = _decode(reply)
    return status, data


def _refused(site, status, data):
    reason = uploads._reason(data) if isinstance(data, dict) else ""
    if status in (401, 403):
        return Answer(AUTH, "%s did not accept the key" % site)
    if status == 429:
        return Answer(BUSY, "%s asks to wait a while" % site, wait=15 * 60)
    if status >= 500 or status in (408, 425):
        return Answer(BUSY, "%s is busy (%d)" % (site, status), wait=5 * 60)
    return Answer(ERROR, "%s answered %d%s" % (site, status, ": " + reason if reason else ""))


def _read(site, reader, data):
    """The numbers in a site's answer. An answer with none of them in it is not one this version can show."""
    numbers = reader(data) if isinstance(data, dict) else None
    return Answer(OK, "", numbers) if numbers else Answer(ERROR, UNREADABLE % site)


def _guarded(call):
    outcome = uploads._guarded(call)
    if isinstance(outcome, Answer):
        return outcome
    text = outcome.detail.replace(". Will try again", "")
    return Answer(OFFLINE if "internet" in text.lower() else BUSY, text, reached=False)


def fetch_wigle(accounts, base, session=None):
    if not keys.configured(accounts, "wigle"):
        return Answer(NO_KEY, "Add your WiGLE API name and token under Settings > Keys")

    def call():
        status, data = _ask("GET", base + "/api/v2/stats/user",
                            {"Authorization": "Basic " + keys.wigle_basic(accounts)})
        if status == 200 and isinstance(data, dict) and data.get("success") is False:
            return Answer(AUTH, "WiGLE did not accept the name and token")
        if status == 200:
            return _read("WiGLE", read_wigle, data)
        return _refused("WiGLE", status, data)
    return _guarded(call)


def fetch_wdgwars(accounts, base, session=None):
    if not keys.configured(accounts, "wdgwars"):
        return Answer(NO_KEY, "Add your WDGWars API key under Settings > Keys")

    def call():
        status, data = _ask("GET", base + "/api/me", {"X-API-Key": accounts["wdgwars_key"]})
        if status == 200:
            return _read("WDGWars", read_wdgwars, data)
        return _refused("WDGWars", status, data)
    return _guarded(call)


def fetch_wardrift(accounts, base, session=None):
    token = _dict(session).get("token", "")
    if not token:
        return Answer(SIGN_IN, "Sign in to Wardrift once to see your stats")

    def call():
        status, data = _ask("GET", base + "/v1/dashboard", {"Authorization": "Bearer " + token}, picky=True)
        if status == 200:
            return _read("Wardrift", read_wardrift, data)
        if status == 403 and data is None:
            return Answer(BUSY, "Wardrift turned the question away", wait=5 * 60)
        if status in (401, 403):
            return Answer(SIGN_IN, ENDED)
        return _refused("Wardrift", status, data)
    return _guarded(call)


def sign_in_wardrift(username, password, base):
    """Returns (Answer, session). The password goes to Wardrift alone and is not kept anywhere."""
    username = str(username or "").strip()[:80]
    if not username or not password:
        return Answer(SIGN_IN, "Type your Wardrift username and password"), None
    body = json.dumps({"username": username, "password": str(password), "remember_me": True}).encode("utf-8")
    holder = {}

    def call():
        status, data = _ask("POST", base + "/v1/auth/sign-in/username", {"Content-Type": "application/json"}, body,
                            picky=True)
        found = data.get("session") if isinstance(data, dict) else None
        token = found.get("token") if isinstance(found, dict) else None
        if status == 200 and _text(token, 4096):
            holder["session"] = {"token": _text(token, 4096), "expires": _text(found.get("expires_at"), 40),
                                 "username": username}
            return Answer(OK, "Signed in to Wardrift as %s" % username)
        if status == 403 and data is None:
            return Answer(BUSY, "Wardrift turned the sign-in away. Try again later")
        if status in (400, 401, 403, 422):
            return Answer(SIGN_IN, "Wardrift did not accept that username and password")
        if status == 200:
            return Answer(ERROR, "Wardrift signed in but sent no session")
        return _refused("Wardrift", status, data)
    answer = _guarded(call)
    return answer, holder.get("session")


FETCH = {"wigle": fetch_wigle, "wdgwars": fetch_wdgwars, "wardrift": fetch_wardrift}


def mark(service, accounts, session=None):
    """Whose numbers an answer holds, without the key itself: a new key or another account starts afresh."""
    if service == "wardrift":
        session = _dict(session)
        return _text(session.get("username"), 80).casefold() if session.get("token") else ""
    if not keys.configured(accounts, service):
        return ""
    secret = "\n".join(accounts[field] for field in keys.SERVICES[service])
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]


def _gap(entry):
    """How long Refresh rests after a question. One that never left the device costs the site nothing."""
    return OFFLINE_GAP if entry.get("state") == OFFLINE else MIN_GAP


class Stats:
    """The last answer of each site, the growth of its main number, and the Wardrift session, in one file that only
    the user can read. path None keeps everything in memory."""

    def __init__(self, path=None, endpoints=None, clock=time.time, fetch=None, mono=time.monotonic, logos=None):
        self.path = Path(path) if path else None
        self.endpoints = dict(ENDPOINTS, **(endpoints or {}))
        self.clock, self.mono = clock, mono
        self.fetch = dict(FETCH, **(fetch or {}))
        self.logos = logos if logos is not None else sitelogos.Logos(self.path.parent / "logos" if self.path else None)
        self.on_change = lambda: None
        self.logos.on_change = lambda: self.on_change()
        self.open, self._reached = False, set()
        self.logos.go = lambda: self.open
        self._lock = threading.Lock()
        self._asks, self._asked, self._next, self._quiet = {}, {}, {}, {}
        self._owed = set()
        self._signing = None
        self.data = self._load()

    def _load(self):
        data = {"services": {}, "history": {}, "wardrift_session": {}}
        if self.path is None:
            return data
        try:
            loaded = _dict(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError, RecursionError):
            return data
        saved, history = _dict(loaded.get("services")), _dict(loaded.get("history"))
        for service in SERVICES:
            entry = _dict(saved.get(service))
            if entry:
                data["services"][service] = {
                    "state": entry.get("state") if entry.get("state") in STATES else "",
                    "detail": _text(entry.get("detail"), 160), "key": _text(entry.get("key"), 80),
                    "owner": _text(entry.get("owner"), 80), "numbers": tidy(entry.get("numbers")),
                    "time": _when(entry.get("time")), "checked": _when(entry.get("checked")),
                    "wait_until": _when(entry.get("wait_until"))}
            points = history.get(service)
            if isinstance(points, list):
                data["history"][service] = _points(points)[-HISTORY_DAYS - 2:]
        session = _dict(loaded.get("wardrift_session"))
        if _text(session.get("username"), 80):
            data["wardrift_session"] = {"username": _text(session["username"], 80)}
            if _text(session.get("token"), 4096):
                data["wardrift_session"].update(token=_text(session["token"], 4096),
                                                expires=_text(session.get("expires"), 40))
        return data

    def _save(self):
        """Write the file. False when it could not be written: the file is then as it was before."""
        if self.path is None:
            return True
        tmp = self.path.with_name("." + self.path.name)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(self.data, out, indent=1)
                out.write("\n")
            os.replace(tmp, self.path)
            return True
        except OSError:
            faults.note("Saving the stats")
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def _erase(self):
        """Remove the file, for a sign-out on storage that takes no new file. The numbers of the other sites stay
        in memory and are written again with the next answer."""
        try:
            self.path.unlink(missing_ok=True)
            return True
        except OSError:
            faults.note("Erasing the stats")
            return False

    def signed_in(self):
        """The Wardrift user the kept session is for, or ""."""
        with self._lock:
            session = self.data["wardrift_session"]
            return session.get("username", "") if session.get("token") else ""

    def last_user(self):
        """The Wardrift user who signed in last, kept after Wardrift ends the session so the name is not typed
        again."""
        with self._lock:
            return self.data["wardrift_session"].get("username", "")

    def signing(self):
        started = self._signing
        return started is not None and self.mono() - started < LOST_AFTER

    def kept(self):
        """Whether anything of a Wardrift account is on this device: a sign-in, the name of one that ended, or
        numbers."""
        with self._lock:
            return bool(self.data["wardrift_session"] or self.data["services"].get("wardrift")
                        or self.data["history"].get("wardrift"))

    def ready(self, service, accounts):
        """A key to ask with: the upload key, or for Wardrift a sign-in."""
        if service == "wardrift":
            return bool(self.signed_in())
        return keys.configured(accounts, service)

    def linked(self, accounts):
        return [service for service in SERVICES if self.ready(service, accounts)]

    def busy(self, service):
        with self._lock:
            held = self._asks.get(service)
        return held is not None and self.mono() - held[1] < LOST_AFTER

    def due(self, service, accounts, manual=False):
        """Whether to ask this site now."""
        if not self.ready(service, accounts):
            return False
        now, mono = self.clock(), self.mono()
        with self._lock:
            if service in self._asks:
                return False
            entry = self.data["services"].get(service) or {}
            session = self.data["wardrift_session"]
            asked, after = self._asked.get(service), self._next.get(service, 0)
            owed, quiet = service in self._owed, self._quiet.get(service, 0)
        if owed or entry.get("key", "") != mark(service, accounts, session):
            return asked is None or mono - asked >= _gap(entry)
        if mono < quiet or 0 < entry.get("wait_until", 0) - now <= LONGEST_WAIT:
            return False
        if manual:
            return asked is None or mono - asked >= _gap(entry)
        if asked is None:
            return not 0 <= now - entry.get("time", 0) < FRESH
        return mono >= after

    def wait(self, service, accounts=None):
        """Seconds until Refresh may ask this site again, 0 when it may now. With the keys given, a key that this
        site has not been asked with yet waits only for the rest between two questions, as in due()."""
        now, mono = self.clock(), self.mono()
        with self._lock:
            entry = self.data["services"].get(service) or {}
            session = self.data["wardrift_session"]
            asked, quiet = self._asked.get(service), self._quiet.get(service, 0)
            owed = service in self._owed
        gap = max(0, _gap(entry) - (mono - asked)) if asked is not None else 0
        if owed or (accounts is not None and entry.get("key", "") != mark(service, accounts, session)):
            return gap
        site = entry.get("wait_until", 0) - now
        return max(gap, site if 0 < site <= LONGEST_WAIT else 0, quiet - mono)

    def lately(self, service):
        """Whether this site was asked less than a minute ago."""
        with self._lock:
            asked = self._asked.get(service)
        return asked is not None and self.mono() - asked < MIN_GAP

    def opened(self):
        """A Stats screen is showing. Only from here on, until close(), is anything read by itself."""
        if not self.open:
            self.open = True
            self._logos()

    def _logos(self):
        """Read the logo of each site whose last answer in this run sent stats. A site that was never asked, is busy
        or refused the key is never read."""
        with self._lock:
            reached = set(self._reached)
        if reached:
            self.logos.want(reached)

    def close(self):
        """The Stats screens are closed. An answer that is on its way is still kept, and nothing new is asked."""
        self.open = False

    def refresh(self, accounts, manual=False, services=SERVICES):
        """Ask every site that is due, each on its own thread. Returns the sites asked."""
        self._lose()
        started = []
        for service in services:
            if not self.due(service, accounts, manual):
                continue
            token = object()
            with self._lock:
                if service in self._asks:
                    continue
                session = dict(self.data["wardrift_session"])
                self._asks[service] = (token, self.mono(), mark(service, accounts, session))
                self._asked[service] = self.mono()
            threading.Thread(target=self._run, args=(service, dict(accounts), session, token), daemon=True,
                             name="stats-" + service).start()
            started.append(service)
        if started:
            self.on_change()
        return started

    def _lose(self):
        """A question with no answer for too long is told so, and may be asked again."""
        mono = self.mono()
        with self._lock:
            lost = [(service, token) for service, (token, since, _) in self._asks.items()
                    if mono - since >= LOST_AFTER]
        for service, token in lost:
            self.record(service, Answer(BUSY, "No answer in time", reached=False), token)

    def _run(self, service, accounts, session, token):
        try:
            answer = self.fetch[service](accounts, self.endpoints[service], session=session)
        except Exception:
            faults.note("Stats from %s" % NAMES[service])
            answer = Answer(ERROR, UNREADABLE % NAMES[service])
        try:
            self.record(service, answer, token)
        except Exception:
            faults.note("Keeping the stats from %s" % NAMES[service])

    def record(self, service, answer, token=None, key=None):
        """Keep an answer, with the mark of the key it was asked with. One whose question was replaced or given up
        meanwhile is dropped: returns False."""
        now, mono = self.clock(), self.mono()
        with self._lock:
            held = self._asks.get(service)
            if token is not None and (held is None or held[0] is not token):
                return False
            if held is not None and key is None:
                key = held[2]
            self._asks.pop(service, None)
            self._owed.discard(service)
            self._next[service] = mono + (answer.wait or (EVERY[service] if answer.reached else RETRY))
            self._quiet[service] = mono + answer.wait
            entry = dict(self.data["services"].get(service) or {})
            entry.update(state=answer.state, detail=answer.detail, checked=now,
                         wait_until=now + answer.wait if answer.wait else 0)
            if key is not None:
                entry["key"] = key
            self.data["services"][service] = entry
            if answer.state == OK and isinstance(answer.data, dict):
                if entry.get("owner", "") != entry.get("key", ""):
                    self.data["history"].pop(service, None)
                entry.update(numbers=tidy(answer.data), time=now, owner=entry.get("key", ""))
                self._grow(service, entry["numbers"].get(HEADLINE[service]), now)
            elif answer.state == SIGN_IN:
                self.data["wardrift_session"] = {"username": self.data["wardrift_session"].get("username", "")}
            if answer.state == OK:
                self._reached.add(service)
            else:
                self._reached.discard(service)
            self._save()
        if answer.state == OK and self.open:
            self._logos()
        self.on_change()
        return True

    def _grow(self, service, value, now):
        """One point a day of the main number: the newest of the day replaces the older one."""
        if value is None:
            return
        points = [p for p in _points(self.data["history"].get(service, [])) if p[0] <= now]
        if points and _date(points[-1][0]) == _date(now):
            points[-1] = [now, value]
        else:
            points.append([now, value])
        self.data["history"][service] = [p for p in points if now - p[0] <= HISTORY_DAYS * 86400]

    def sign_in(self, username, password, done=lambda answer: None):
        """Sign in to Wardrift in the background, keep the session and read the stats with it. done(answer) is
        called on that thread when the sign-in is over."""
        self._signing = self.mono()
        self.on_change()

        def work():
            try:
                answer, session = sign_in_wardrift(username, password, self.endpoints["wardrift"])
                if session:
                    self._keep(session)
            except Exception:
                faults.note("Wardrift sign-in")
                answer, session = Answer(ERROR, "The sign-in could not be finished"), None
            self._signing = None
            try:
                if session and self.open:
                    self.refresh({}, manual=True, services=("wardrift",))
                self.on_change()
                done(answer)
            except Exception:
                faults.note("Wardrift sign-in")
        threading.Thread(target=work, daemon=True, name="stats-signin").start()

    def _keep(self, session):
        """Keep a new Wardrift session. The numbers of another account go, a wait the site asked for ends, and the
        next look asks for the numbers whatever their age."""
        with self._lock:
            entry = self.data["services"].get("wardrift")
            if entry and entry.get("owner", "") != mark("wardrift", {}, session):
                self.data["services"].pop("wardrift")
                self.data["history"].pop("wardrift", None)
            elif entry:
                entry["wait_until"] = 0
            self.data["wardrift_session"] = session
            self._asks.pop("wardrift", None)
            self._asked.pop("wardrift", None)
            self._quiet.pop("wardrift", None)
            self._owed.add("wardrift")
            self._save()

    def sign_out(self):
        """Erase the Wardrift sign-in, name, numbers and history. False when they are gone from this run but could
        not be taken off the storage."""
        with self._lock:
            self.data["wardrift_session"] = {}
            self.data["services"].pop("wardrift", None)
            self.data["history"].pop("wardrift", None)
            self._asks.pop("wardrift", None)
            self._asked.pop("wardrift", None)
            self._quiet.pop("wardrift", None)
            self._owed.discard("wardrift")
            erased = self._save() or self._erase()
        self.on_change()
        return erased

    def view(self, service, accounts):
        """What a screen shows for a site. The saved numbers are shown only for the key or the account they were
        read with, and never for a key the site refused."""
        ready = self.ready(service, accounts)
        with self._lock:
            entry = dict(self.data["services"].get(service) or {})
            points = _points(self.data["history"].get(service, []))
            whose = mark(service, accounts, self.data["wardrift_session"])
        same = ready and entry.get("key", "") == whose
        ended = service == "wardrift" and not ready and entry.get("state") == SIGN_IN
        state = entry.get("state", "") if same else ""
        if not ready:
            state = SIGN_IN if service == "wardrift" else NO_KEY
        numbers = entry.get("numbers") if same and entry.get("owner", "") == whose and state != AUTH else None
        return {"service": service, "name": NAMES[service], "ready": ready, "state": state,
                "busy": (ready and self.busy(service)) or (service == "wardrift" and self.signing()),
                "detail": entry.get("detail", "") if same or ended else "", "numbers": numbers or {},
                "time": entry.get("time", 0) if numbers else 0,
                "growth": growth(points, self.clock()) if numbers else None,
                "last_find": last_find(points) if numbers else 0}


def _points(points):
    """The daily points of a site's main number that are (time, whole number), oldest first."""
    kept = [[_when(p[0]), p[1]] for p in points
            if isinstance(p, (list, tuple)) and len(p) == 2 and _when(p[0]) and isinstance(p[1], int)
            and _number(p[1]) is not None]
    return sorted(kept, key=lambda p: p[0])


def last_find(points):
    """When the main number last went up, from the daily points: 0 when it never moved."""
    found = 0
    for (_, v0), (t1, v1) in zip(points, points[1:]):
        if v1 > v0:
            found = t1
    return found


def growth(points, now, span=WEEK):
    """How much the main number grew, as (gain, seconds covered): over the last week when there are points from
    it, else since the point before the newest, however long ago that was. None with under an hour of points, and
    when the newest point is itself older than a week, because that growth is not of now."""
    if len(points) < 2 or now - points[-1][0] > span:
        return None
    newest = points[-1]
    start = next(p for p in points if now - p[0] <= span)
    if start is newest:
        start = points[-2]
    if newest[0] - start[0] < 3600:
        return None
    return newest[1] - start[1], newest[0] - start[0]
