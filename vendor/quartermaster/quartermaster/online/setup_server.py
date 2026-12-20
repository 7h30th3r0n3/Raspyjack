"""The setup page: paste upload keys from a phone or PC on the same network.

The page is served only while the Cardputer shows the setup screen, and only
after the PIN from that screen is entered. Of a saved key only the last four
characters are sent back to the browser.
"""

import hmac
import json
import os
from pathlib import Path
import re
import secrets
import threading
import urllib.parse

from quartermaster import __version__
from quartermaster.alerts import tones
from quartermaster.logbook import unlocated, wigle
from quartermaster.online import accounts as keys, uploads
from quartermaster.system import diagnostics

PORT = 8642
MAX_BODY = 32 * 1024
MAX_SOUND_BODY = 2 * 1024 * 1024     # the phone sends 6 seconds at 22050 Hz, about 260 KB
MAX_WRONG_PINS = 5
MAX_CONNECTIONS = 16
LOG_NAME = re.compile(r"quartermaster_[0-9]{8}-[0-9]{6}(-[0-9]+)?\.(wigle|summary|nofix(?:-[1-9][0-9]*)?)\.csv")
PERFORMANCE_NAME = re.compile(r"quartermaster_[0-9]{8}-[0-9]{6}(-[0-9]+)?\.performance\.json")
HINTS = {
    "wigle": "On wigle.net open Account, then Show My Token. Paste the API Name and API Token, "
             "or only the Encoded for use line.",
    "wdgwars": "On wdgwars.pl open your Profile and press Generate API key.",
    "wardrift": "On wardrift.net open the Dashboard, then API Keys, and create a key for a wardriving device.",
}
WORDS = {
    "unreachable": "Could not reach the Cardputer. Is the setup screen still open?",
    "locked": "Too many wrong PINs. Close the setup screen on the Cardputer and open it again for a new PIN.",
    "pin": "It is on the Cardputer screen right now.",
}
PI_WORDS = {
    "unreachable": "Could not reach the Pi. Is the setup screen still open?",
    "locked": "Too many wrong PINs. Close the setup screen on the Pi and open it again for a new PIN.",
    "pin": "It is on the Pi's screen right now.",
}
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                               "connect-src 'self'; form-action 'self'; base-uri 'none'",
}

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#06070a;color:#eaf1ed;font:16px/1.45 system-ui,sans-serif}
main{max-width:560px;margin:0 auto;padding:20px 16px 48px}
h1{margin:0;color:#f5b301;letter-spacing:.12em;font-size:22px}
.sub{margin:2px 0 18px;color:#88998f;font-size:13px}
section,form.card{background:#0d1317;border:1px solid #202d34;border-radius:12px;padding:14px;margin:0 0 14px}
h2{margin:0 0 4px;font-size:17px;color:#f5b301}
.hint{margin:0 0 10px;color:#88998f;font-size:13px}
label{display:block;margin:8px 0 0;font-size:13px;color:#b8c6bf}
input,textarea{width:100%;margin-top:4px;padding:10px;border-radius:8px;border:1px solid #2b3a42;background:#04070a;
color:#eaf1ed;font:15px ui-monospace,monospace}
textarea{min-height:96px}
button{margin-top:10px;padding:10px 16px;border-radius:8px;border:1px solid #2b3a42;background:#141d23;
color:#eaf1ed;font:600 15px system-ui,sans-serif}
button.primary{background:#f5b301;border-color:#f5b301;color:#1a1200;width:100%}
button.link{border:0;background:none;color:#88998f;padding:10px 4px;text-decoration:underline}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.note{font-size:13px;color:#88998f}.ok{color:#4dff4d}.bad{color:#ff5454}
.banner{background:#12300f;border:1px solid #2c6b27;color:#b6ffb0;border-radius:10px;padding:10px 12px;margin:0 0 14px}
.banner.bad{background:#3a1012;border-color:#7a2226;color:#ffc2c2}
table{width:100%;border-collapse:collapse;font-size:13px}td{padding:6px 4px;border-top:1px solid #202d34}
a{color:#f5b301}.pin{font-size:28px;letter-spacing:.3em;text-align:center}
"""

SCRIPT = """
const csrf = %s;
async function send(path, data) {
  const body = new URLSearchParams(Object.assign({csrf: csrf}, data));
  const reply = await fetch(path, {method: "POST", body: body, credentials: "same-origin"});
  return reply.json();
}
document.querySelectorAll("[data-test]").forEach(function (button) {
  button.addEventListener("click", async function () {
    const service = button.dataset.test, note = document.getElementById("result-" + service);
    const data = {service: service};
    button.closest("section").querySelectorAll("input").forEach(function (field) {
      if (field.value.trim()) { data[field.name] = field.value.trim(); }
    });
    note.textContent = "Checking...";
    note.className = "note";
    try {
      const result = await send("/test", data);
      note.textContent = result.detail;
      note.className = "note " + (result.ok ? "ok" : "bad");
    } catch (error) {
      note.textContent = %s;
      note.className = "note bad";
    }
  });
});
const soundForm = document.getElementById("sound-form");
if (soundForm) {
  soundForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const RATE = 22050, SECONDS = 6;
    const file = document.getElementById("sound-file").files[0], note = document.getElementById("sound-note");
    const typed = document.getElementById("sound-name").value.trim();
    function say(text, bad) { note.textContent = text; note.className = "note" + (bad ? " bad" : ""); }
    if (!file) { return say("Choose a sound file first.", true); }
    const name = typed || file.name.replace(/\\.[^.]*$/, "");
    say("Reading the sound...");
    let samples;
    try {
      // The phone or computer reads the MP3 or WAV itself and sends the first seconds as a plain WAV, one channel
      // at 22050 Hz, so the device needs no MP3 reader for it.
      const Context = window.AudioContext || window.webkitAudioContext;
      const context = new Context();
      const data = await file.arrayBuffer();
      const decoded = await new Promise(function (ok, fail) {
        const promise = context.decodeAudioData(data, ok, fail);
        if (promise && promise.then) { promise.then(ok, fail); }
      });
      if (context.close) { context.close(); }
      const frames = Math.max(1, Math.ceil(Math.min(SECONDS, decoded.duration) * RATE));
      const Offline = window.OfflineAudioContext || window.webkitOfflineAudioContext;
      const offline = new Offline(1, frames, RATE);
      const source = offline.createBufferSource();
      source.buffer = decoded;
      source.connect(offline.destination);
      source.start(0);
      const rendered = await new Promise(function (ok, fail) {
        offline.oncomplete = function (done) { ok(done.renderedBuffer); };
        const promise = offline.startRendering();
        if (promise && promise.then) { promise.then(ok, fail); }
      });
      samples = rendered.getChannelData(0);
    } catch (error) {
      return say("This browser could not read that file. Try an MP3 or WAV.", true);
    }
    const buffer = new ArrayBuffer(44 + samples.length * 2), view = new DataView(buffer);
    function text(at, word) { for (let i = 0; i < word.length; i++) { view.setUint8(at + i, word.charCodeAt(i)); } }
    text(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); text(8, "WAVE"); text(12, "fmt ");
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true); view.setUint16(32, 2, true);
    view.setUint16(34, 16, true); text(36, "data"); view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
      const value = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(44 + i * 2, value < 0 ? value * 32768 : value * 32767, true);
    }
    say("Sending...");
    try {
      const reply = await fetch("/sound?" + new URLSearchParams({csrf: csrf, name: name}),
                                {method: "POST", body: buffer, credentials: "same-origin",
                                 headers: {"Content-Type": "audio/wav"}});
      const result = await reply.json();
      if (result.ok) { location.href = "/?sound"; } else { say(result.detail, true); }
    } catch (error) {
      say(%s, true);
    }
  });
}
"""

UNLOCK_SCRIPT = """
const match = location.hash.match(/^#([0-9]{6})$/);
if (match) {
  document.getElementById("pin").value = match[1];
  history.replaceState(null, "", "/");
  document.forms[0].submit();
}
"""


def _same(a, b):
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def _escape(text):
    import html
    return html.escape(text)


def _page(title, body, script=""):
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>%s</title><style>%s</style></head><body><main><h1>QUARTERMASTER</h1>"
            "<p class=\"sub\">Setup page, version %s</p>%s</main>%s</body></html>"
            % (_escape(title), STYLE, _escape(__version__), body,
               "<script>%s</script>" % script if script else "")).encode("utf-8")


class SetupServer:
    def __init__(self, logs_dir, cfg=None, accounts_path=None, port=PORT, on_keys=None, on_ignore=None,
                 on_upload=None, tester=uploads.test, marks=None, host="0.0.0.0", diy=False, sounds_dir=None,
                 on_sound=None):
        self.logs_dir = Path(logs_dir)
        self.sounds_dir = Path(sounds_dir) if sounds_dir else None
        self.on_sound = on_sound
        self.words = PI_WORDS if diy else WORDS
        self.cfg = cfg if cfg is not None else {}
        self.accounts_path = accounts_path
        self.port, self.host = port, host
        self.on_keys, self.on_ignore, self.on_upload = on_keys, on_ignore, on_upload
        self.tester, self.marks = tester, marks
        self.pin = "%06d" % secrets.randbelow(1000000)
        self.token = secrets.token_urlsafe(24)
        self.csrf = secrets.token_urlsafe(24)
        self.wrong_pins = 0
        self.visits = 0
        self.saves = 0
        self.server = None
        self.lock = threading.Lock()

    @property
    def locked(self):
        return self.wrong_pins >= MAX_WRONG_PINS

    def start(self):
        import http.server
        handler = _handler(self)
        slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

        class Server(http.server.ThreadingHTTPServer):
            def process_request(self, request, client_address):
                if not slots.acquire(blocking=False):
                    self.shutdown_request(request)
                    return
                try:
                    super().process_request(request, client_address)
                except BaseException:
                    slots.release()
                    raise

            def process_request_thread(self, request, client_address):
                try:
                    super().process_request_thread(request, client_address)
                finally:
                    slots.release()

        for port in (self.port, 0):
            try:
                self.server = Server((self.host, port), handler)
                break
            except OSError:
                if port == 0:
                    raise
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True, name="setup-page").start()
        return self

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def unlock_page(self, wrong=False):
        if self.locked:
            body = "<div class=\"banner bad\">%s</div>" % _escape(self.words["locked"])
            return _page("Quartermaster setup", body)
        body = ("%s<form class=\"card\" method=\"post\" action=\"/unlock\"><h2>Enter the PIN</h2>"
                "<p class=\"hint\">%s</p>"
                "<input class=\"pin\" id=\"pin\" name=\"pin\" inputmode=\"numeric\" maxlength=\"6\" "
                "autocomplete=\"off\" autofocus><button class=\"primary\">Open setup</button></form>"
                % ("<div class=\"banner bad\">That PIN is not right.</div>" if wrong else "",
                   _escape(self.words["pin"])))
        return _page("Quartermaster setup", body, UNLOCK_SCRIPT)

    def main_page(self, notice=""):
        accounts = keys.load(self.accounts_path)
        hidden = "<input type=\"hidden\" name=\"csrf\" value=\"%s\">" % _escape(self.csrf)

        def field(name, label, secret=True):
            saved = keys.masked(accounts.get(name, ""))
            return ("<label>%s<input name=\"%s\" type=\"%s\" placeholder=\"%s\" autocomplete=\"off\" "
                    "autocapitalize=\"none\" spellcheck=\"false\" maxlength=\"%d\"></label>"
                    % (_escape(label), name, "password" if secret else "text",
                       _escape("Saved: " + saved if saved else "Not set"), keys.MAX_LENGTH))

        def site(service, fields):
            state = "Key saved" if keys.configured(accounts, service) else "No key yet"
            return ("<section><h2>%s</h2><p class=\"hint\">%s</p>%s<div class=\"row\">"
                    "<button type=\"button\" data-test=\"%s\">Save and test</button>"
                    "<span class=\"note\" id=\"result-%s\">%s</span></div></section>"
                    % (keys.SERVICE_NAMES[service], _escape(HINTS[service]), fields, service, service, state))

        parts = []
        if notice:
            parts.append("<div class=\"banner\">%s</div>" % _escape(notice))
        parts.append("<form method=\"post\" action=\"/save\">%s%s%s%s"
                     "<button class=\"primary\">Save keys</button>"
                     "<p class=\"hint\">Leave a box empty to keep the key that is already saved.</p></form>"
                     % (hidden,
                        site("wigle", field("wigle_name", "API name", False) + field("wigle_token", "API token")
                             + field("wigle_encoded", "or Encoded for use")),
                        site("wdgwars", field("wdgwars_key", "API key")),
                        site("wardrift", field("wardrift_key", "API key"))))
        ignore = "\n".join(self.cfg.get("ignore", ()))
        parts.append("<form class=\"card\" method=\"post\" action=\"/ignore\">%s<h2>Networks to leave out</h2>"
                     "<p class=\"hint\">One Wi-Fi name or MAC address per line, such as your home network or "
                     "phone hotspot. They still show on the screen but are never logged or uploaded.</p>"
                     "<textarea name=\"ignore\" spellcheck=\"false\">%s</textarea><button>Save list</button></form>"
                     % (hidden, _escape(ignore)))
        rows = []
        logs = sorted([p for p in self.logs_dir.glob(wigle.LOG_GLOB) if LOG_NAME.fullmatch(p.name)] +
                      unlocated.local_logs(self.logs_dir), reverse=True)
        for path in logs[:60]:
            marks = self.marks(path.name) if self.marks and not unlocated.is_local(path) else {}
            sent = "local only, never uploaded" if unlocated.is_local(path) else \
                ", ".join(keys.SERVICE_NAMES[s] for s, m in marks.items() if m == "done") or "not sent yet"
            summary = unlocated.summary_path(path).name
            extra = " · <a href=\"/log/%s\">summary</a>" % summary if (self.logs_dir / summary).exists() else ""
            for local in unlocated.companions(path):
                if ".nofix" in local.name:
                    extra += " · <a href=\"/log/%s\">local rows</a>" % local.name
            report = unlocated.base(path).name.replace(".wigle.csv", ".performance.json")
            if (self.logs_dir / report).is_file():
                extra += " · <a href=\"/log/%s\">performance</a>" % report
            rows.append("<tr><td><a href=\"/log/%s\">%s</a>%s</td><td>%d KB</td><td>%s</td></tr>"
                        % (path.name, path.name[14:29], extra, max(1, path.stat().st_size // 1024),
                           _escape(sent)))
        parts.append("<section><h2>Logs</h2><p class=\"hint\">Tap a log to download it. Times are UTC.</p>"
                     "<table>%s</table><form method=\"post\" action=\"/upload\">%s<button>Upload now</button>"
                     "</form></section>" % ("".join(rows) or "<tr><td>No wardrives saved yet</td></tr>", hidden))
        if (self.logs_dir / diagnostics.FILE).is_file():
            parts.append("<section><h2>Diagnostics</h2><p class=\"hint\">The report you exported in Settings. "
                         "Contains counts and hardware information, without keys, network names or locations.</p>"
                         "<a href=\"/log/%s\">Download diagnostics</a></section>" % diagnostics.FILE)
        if self.sounds_dir is not None:
            parts.append(self.sounds_section(hidden))
        for service in keys.SERVICES:
            if keys.configured(accounts, service):
                parts.append("<form method=\"post\" action=\"/remove\">%s<input type=\"hidden\" name=\"service\" "
                             "value=\"%s\"><button class=\"link\">Remove the %s key</button></form>"
                             % (hidden, service, keys.SERVICE_NAMES[service]))
        return _page("Quartermaster setup", "".join(parts),
                     SCRIPT % (json.dumps(self.csrf), json.dumps(self.words["unreachable"]),
                               json.dumps(self.words["unreachable"])))

    def sounds(self):
        """Your own sounds in the tones folder, by name."""
        return list(tones.my_files(self.sounds_dir)) if self.sounds_dir is not None else []

    def sounds_section(self, hidden):
        rows = "".join("<tr><td>%s</td><td><form method=\"post\" action=\"/sound-remove\">%s"
                       "<input type=\"hidden\" name=\"name\" value=\"%s\"><button class=\"link\">Delete</button>"
                       "</form></td></tr>" % (_escape(name), hidden, _escape(name)) for name in self.sounds())
        return ("<section><h2>Alert sounds</h2><p class=\"hint\">An MP3 or WAV from this phone or computer, to play "
                "as an alert tone. The first %d seconds are kept, as loud as the other tones. Then pick it for a "
                "kind of device in Settings &gt; Alert me about. Up to %d sounds. You can also copy MP3 and WAV "
                "files into the tones folder, in the quartermaster folder.</p>"
                "<table>%s</table><form id=\"sound-form\"><label>Sound file<input id=\"sound-file\" type=\"file\" "
                "accept=\"audio/*,.mp3,.wav\"></label><label>Name<input id=\"sound-name\" maxlength=\"32\" "
                "autocomplete=\"off\" placeholder=\"The file's name\"></label><div class=\"row\"><button>Add sound"
                "</button><span class=\"note\" id=\"sound-note\"></span></div></form></section>"
                % (int(tones.MY_SECONDS), tones.MY_LIMIT,
                   rows or "<tr><td>No sounds of your own yet</td></tr>"))

    def save_sound(self, name, raw):
        """Keep a sound sent from the page. Returns (saved, words for the page)."""
        import wave
        name = tones.my_name(name)
        if not name:
            return False, "Give the sound a name with letters or numbers."
        if self.sounds_dir is None:
            return False, "Sounds cannot be kept here."
        target = self.sounds_dir / (name + ".wav")
        with self.lock:
            if name not in self.sounds() and len(self.sounds()) >= tones.MY_LIMIT:
                return False, "There are %d sounds already. Delete one first." % tones.MY_LIMIT
            try:
                samples = tones.read_wav(raw)
            except ValueError:
                return False, "That is not a sound Quartermaster can play. Try an MP3 or WAV."
            data = (samples * 32767 * tones.PEAK).round().astype("<i2").tobytes()
            try:
                self.sounds_dir.mkdir(parents=True, exist_ok=True)
                tmp = target.with_name("." + target.name + ".part")
                with wave.open(str(tmp), "wb") as out:
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(tones.RATE)
                    out.writeframes(data)
                os.replace(tmp, target)
            except OSError:
                return False, "Could not save it. Is the storage full?"
        if self.on_sound:
            self.on_sound(name)
        return True, "Saved %s." % name

    def remove_sound(self, name):
        if self.sounds_dir is None or not tones.MY_NAME.fullmatch(name or ""):
            return
        path = tones.my_files(self.sounds_dir).get(name)
        try:
            if path is not None:
                path.unlink()
        except OSError:
            pass

    def save_keys(self, form):
        changes = {name: form[name] for name in ("wigle_name", "wigle_token", "wigle_encoded", "wdgwars_key",
                                                 "wardrift_key") if keys.clean(form.get(name))}
        if not changes:
            return False
        with self.lock:
            keys.update(changes, self.accounts_path)
            self.saves += 1
        if self.on_keys:
            self.on_keys()
        return True

    def remove_key(self, service):
        if service not in keys.SERVICES:
            return
        with self.lock:
            keys.update({field: "" for field in keys.SERVICES[service]}, self.accounts_path)
            self.saves += 1
        if self.on_keys:
            self.on_keys()

    def save_ignore(self, text):
        from quartermaster.system.config import MAX_IGNORED
        items = []
        for line in text.replace("\r", "").split("\n"):
            line = line.strip()[:64]
            if line and line not in items:
                items.append(line)
        self.cfg["ignore"] = items[:MAX_IGNORED]
        if self.on_ignore:
            self.on_ignore(self.cfg["ignore"])


def _handler(setup):
    from http import cookies
    import http.server

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "Quartermaster"
        sys_version = ""
        timeout = 5

        def log_message(self, *args):
            pass

        def authorised(self):
            jar = cookies.SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie", ""))
            except cookies.CookieError:
                return False
            return "qm" in jar and _same(jar["qm"].value, setup.token)

        def reply(self, status, body, content_type="text/html; charset=utf-8", extra=None, length=None):
            self.send_response(status)
            for name, value in dict(SECURITY_HEADERS, **(extra or {})).items():
                self.send_header(name, value)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body) if length is None else length))
            self.end_headers()
            if length is None:
                self.wfile.write(body)
            while length:
                chunk = body.read(min(length, 65536))
                if not chunk:
                    break
                self.wfile.write(chunk)
                length -= len(chunk)

        def redirect(self, where, extra=None):
            self.reply(303, b"", extra=dict({"Location": where}, **(extra or {})))

        def form(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            if not 0 <= length <= MAX_BODY:
                return None
            raw = self.rfile.read(length).decode("utf-8", "replace")
            return {name: values[0] for name, values in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

        def do_GET(self):
            setup.visits += 1
            path = urllib.parse.urlsplit(self.path)
            if not self.authorised():
                return self.reply(200, setup.unlock_page())
            if path.path == "/":
                notice = {"keys": "Keys saved.", "list": "List saved.", "upload": "Upload started.",
                          "removed": "Key removed.", "nothing": "Nothing to save: the boxes were empty.",
                          "sound": "Sound saved. Pick it in Settings > Alert me about.",
                          "sound-removed": "Sound deleted."}
                return self.reply(200, setup.main_page(notice.get(path.query, "")))
            if path.path.startswith("/log/"):
                name = path.path[5:]
                target = setup.logs_dir / name
                allowed = LOG_NAME.fullmatch(name) or PERFORMANCE_NAME.fullmatch(name) or name == diagnostics.FILE
                if allowed and not target.is_symlink() and target.is_file():
                    with open(target, "rb") as data:
                        content_type = "application/json" if name.endswith(".json") else "text/csv; charset=utf-8"
                        return self.reply(200, data, content_type,
                                          {"Content-Disposition": "attachment; filename=\"%s\"" % name},
                                          length=os.fstat(data.fileno()).st_size)
            self.reply(404, _page("Not found", "<div class=\"banner bad\">Nothing here.</div>"))

        def sound(self):
            """A sound from the page: the WAV the phone made, in the body, with its name and the form's token in
            the address."""
            query = {name: values[0] for name, values in
                     urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
            if not self.authorised() or not _same(query.get("csrf", ""), setup.csrf):
                return self.reply(403, b"{}", "application/json")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_SOUND_BODY:
                body = {"ok": False, "detail": "That sound is too long. Choose a shorter one."}
                return self.reply(413, json.dumps(body).encode("utf-8"), "application/json",
                                  {"Connection": "close"})
            saved, detail = setup.save_sound(query.get("name", ""), self.rfile.read(length))
            return self.reply(200, json.dumps({"ok": saved, "detail": detail}).encode("utf-8"), "application/json")

        def do_POST(self):
            if urllib.parse.urlsplit(self.path).path == "/sound":
                return self.sound()
            form = self.form()
            if form is None:
                return self.reply(413, b"")
            if self.path == "/unlock":
                if setup.locked:
                    return self.reply(429, setup.unlock_page())
                if _same(form.get("pin", "").strip(), setup.pin):
                    setup.wrong_pins = 0
                    cookie = "qm=%s; HttpOnly; SameSite=Strict; Path=/" % setup.token
                    return self.redirect("/", {"Set-Cookie": cookie})
                setup.wrong_pins += 1
                return self.reply(403, setup.unlock_page(wrong=True))
            if not self.authorised() or not _same(form.get("csrf", ""), setup.csrf):
                return self.reply(403, setup.unlock_page())
            if self.path == "/save":
                return self.redirect("/?keys" if setup.save_keys(form) else "/?nothing")
            if self.path == "/remove":
                setup.remove_key(form.get("service", ""))
                return self.redirect("/?removed")
            if self.path == "/ignore":
                setup.save_ignore(form.get("ignore", ""))
                return self.redirect("/?list")
            if self.path == "/sound-remove":
                setup.remove_sound(form.get("name", ""))
                return self.redirect("/?sound-removed")
            if self.path == "/upload":
                if setup.on_upload:
                    setup.on_upload()
                return self.redirect("/?upload")
            if self.path == "/test":
                service = form.get("service", "")
                if service not in keys.SERVICES:
                    return self.reply(400, b"{}", "application/json")
                setup.save_keys(form)
                outcome = setup.tester(service, keys.load(setup.accounts_path))
                body = json.dumps({"ok": outcome.state == uploads.DONE, "detail": outcome.detail})
                return self.reply(200, body.encode("utf-8"), "application/json")
            self.reply(404, b"")

    return Handler
