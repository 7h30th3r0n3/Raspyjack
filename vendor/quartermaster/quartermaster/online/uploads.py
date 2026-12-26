"""Send finished logs to WiGLE, WDGWars and Wardrift, and remember what each site already has.

Every file is sent over verified HTTPS: logs as WigleWifi CSV, aircraft as signed
records to WDGWars or gzipped JSON to Wardrift, and mesh nodes as JSON. A file counts
as delivered once the site confirms its records or says it already has them.
WDGWars queued jobs remain pending until processing finishes; subsequent passes
check the job instead of resending it. Unconfirmed delivery is retried later.
Aircraft and mesh files go to WDGWars and Wardrift only.
"""

import base64
import errno
import fnmatch
import json
import os
from pathlib import Path
import re
import secrets
import socket
import threading
import time
import urllib.parse
import uuid
import zlib

from quartermaster import __version__
from quartermaster.aircraft import adsb
from quartermaster.logbook import unlocated, wigle
from quartermaster.lora import mesh
from quartermaster.online import accounts as keys
from quartermaster.system import faults

ENDPOINTS = {"wigle": "https://api.wigle.net", "wdgwars": "https://wdgwars.pl", "wardrift": "https://wardrift.net"}
SERVICES = tuple(ENDPOINTS)
AIRCRAFT_SERVICES = ("wdgwars", "wardrift")
WARDRIFT_MAX_BYTES = 10 * 1024 * 1024
WDGWARS_AIRCRAFT_BATCH = 1000
USER_AGENT = "Quartermaster/%s (CardputerZero)" % __version__
# Wardrift's mesh route turns away anything that does not look like a browser.
BROWSER_AGENT = ("Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 "
                 "Safari/537.36 Quartermaster/%s" % __version__)

DONE, DUPLICATE, REJECTED, AUTH, RETRY, NOTHING = "done", "duplicate", "rejected", "auth", "retry", "nothing"
SETTLED = (DONE, DUPLICATE, REJECTED, NOTHING)
BACKOFF = (60, 120, 300, 600, 900)
IDLE_CHECK = 60
JOB_POLL_BACKOFF = (5, 10, 20, 30, 60)
JOB_POLL_LIMIT = 30
MAX_PASS_REQUESTS = 64
MAX_MANUAL_FAILURES = 5
CERTIFICATE_DATE = ("Certificate date check failed. Check device date/time and internet time sync. "
                    "If correct, the site may need to renew its certificate.")
_DATE_ERRORS = (CERTIFICATE_DATE, "The clock is not set yet. Will try again")
_LOG_NAME = re.compile("|".join(fnmatch.translate(pattern) for pattern in (wigle.LOG_GLOB, adsb.FILE_GLOB,
                                                                                mesh.FILE_GLOB)))


def log_paths(folder):
    """The wardrive logs, aircraft files and mesh files in a folder, by name, read with one look at the folder."""
    folder = Path(folder)
    with os.scandir(folder) as found:
        names = sorted(entry.name for entry in found if _LOG_NAME.match(entry.name))
    return [folder / name for name in names]


class Outcome:
    """What a site did with a file. sent: confirmed mesh nodes, or confirmed Wardrift aircraft parts."""
    __slots__ = ("state", "detail", "ref", "sent", "counts", "job", "pending")

    def __init__(self, state, detail="", ref="", sent=0, counts=None, job=None, pending=False):
        self.state, self.detail, self.ref, self.sent = state, str(detail)[:160], str(ref)[:64], sent
        self.counts = counts
        self.job = job
        self.pending = pending

    def __repr__(self):
        return "Outcome(%r, %r, %r)" % (self.state, self.detail, self.ref)


def _request(method, url, headers, parts=(), timeout=60, agent=USER_AGENT):
    """Send bytes and files in order as one body. Returns (status, first 64 KiB of the reply)."""
    import http.client
    import ssl
    target = urllib.parse.urlsplit(url)
    length = sum(len(part) if isinstance(part, bytes) else os.path.getsize(part) for part in parts)
    if target.scheme == "https":
        conn = http.client.HTTPSConnection(target.hostname, target.port or 443, timeout=timeout,
                                           context=ssl.create_default_context())
    else:
        conn = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=timeout)
    try:
        conn.putrequest(method, target.path or "/", skip_accept_encoding=True)
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.putheader("User-Agent", agent)
        conn.putheader("Accept", "application/json")
        conn.putheader("Connection", "close")
        if method != "GET":
            conn.putheader("Content-Length", str(length))
        conn.endheaders()
        for part in parts:
            if isinstance(part, bytes):
                conn.send(part)
                continue
            with open(part, "rb") as source:
                while True:
                    chunk = source.read(65536)
                    if not chunk:
                        break
                    conn.send(chunk)
        response = conn.getresponse()
        return response.status, response.read(65536)
    finally:
        conn.close()


def sites(name):
    """The sites a file is for: aircraft and mesh files are not for WiGLE."""
    if unlocated.is_local(name) or re.search(r"\.(?:summary|nofix(?:-[0-9]+)?)\.csv\Z", str(name)):
        return ()
    return AIRCRAFT_SERVICES if adsb.is_aircraft(name) or mesh.is_mesh(name) else SERVICES


def _multipart(path, content_type="text/csv"):
    boundary = "----Quartermaster" + uuid.uuid4().hex
    head = ('--%s\r\nContent-Disposition: form-data; name="file"; filename="%s"\r\n'
            'Content-Type: %s\r\n\r\n' % (boundary, path.name, content_type)).encode("ascii")
    tail = ("\r\n--%s--\r\n" % boundary).encode("ascii")
    return "multipart/form-data; boundary=" + boundary, [head, path, tail]


def _json(body):
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _reason(data):
    for field in ("message", "error", "detail"):
        value = data.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _refused(site, status, data):
    """Map a status that is not a success to what should happen with the file."""
    reason = _reason(data)
    if status in (401, 403):
        return Outcome(AUTH, "%s did not accept the key" % site)
    if status in (408, 425, 429) or status >= 500:
        return Outcome(RETRY, "%s is busy (%d). Will try again" % (site, status))
    if status == 413:
        return Outcome(REJECTED, "%s says the file is too large" % site)
    return Outcome(REJECTED, "%s refused the file (%d)%s" % (site, status, ": " + reason if reason else ""))


def _guarded(call):
    import http.client
    import ssl
    try:
        return call()
    except ssl.SSLCertVerificationError as exc:
        text = str(exc).lower()
        if getattr(exc, "verify_code", None) in (9, 10) or "not yet valid" in text or "expired" in text:
            # A wrong local date and an expired server certificate both fail this check. Do not diagnose the
            # clock from a TLS error alone, and never bypass certificate verification to send the log or key.
            return Outcome(RETRY, CERTIFICATE_DATE)
        return Outcome(RETRY, "Secure connection failed. Will try again")
    except socket.gaierror:
        return Outcome(RETRY, "No internet connection")
    except (TimeoutError, socket.timeout):
        return Outcome(RETRY, "No answer in time. Will try again")
    except ssl.SSLError:
        return Outcome(RETRY, "Secure connection failed. Will try again")
    except (http.client.HTTPException, OSError) as exc:
        said = getattr(exc, "strerror", None)
        if not said:
            closed = isinstance(exc, ConnectionError)
            said = "the site closed the connection" if closed else "the answer could not be read"
        return Outcome(RETRY, "Connection problem: %s" % said)


def _wigle_upload(path, accounts, base):
    content_type, parts = _multipart(path)
    status, body = _request("POST", base + "/api/v2/file/upload",
                            {"Authorization": "Basic " + keys.wigle_basic(accounts), "Content-Type": content_type},
                            parts, timeout=180)
    data = _json(body)
    if status == 200 and data.get("success") is True and not data.get("error"):
        results = data.get("results") if isinstance(data.get("results"), dict) else {}
        ids = [t.get("transId") for t in results.get("transids") or () if isinstance(t, dict) and t.get("transId")]
        return Outcome(DONE, "WiGLE has it" + (" (%s)" % ids[0] if ids else ""), ids[0] if ids else "")
    if status == 200:
        reason = _reason(data)
        if "already" in reason.lower() or "duplicate" in reason.lower():
            return Outcome(DUPLICATE, "WiGLE already had it")
        if data.get("success") is not False and not data.get("error"):
            return Outcome(RETRY, "WiGLE answered without a valid receipt. Delivery is unconfirmed; will retry")
        return Outcome(REJECTED, "WiGLE refused the file%s" % (": " + reason if reason else ""))
    return _refused("WiGLE", status, data)


def _wigle_test(accounts, base):
    status, body = _request("GET", base + "/api/v2/profile/user",
                            {"Authorization": "Basic " + keys.wigle_basic(accounts)}, timeout=30)
    data = _json(body)
    if status == 200 and data.get("success") is not False:
        user = data.get("userid") or data.get("user") or ""
        return Outcome(DONE, "Signed in to WiGLE%s" % (" as %s" % user if isinstance(user, str) and user else ""))
    if status == 200:
        return Outcome(AUTH, "WiGLE did not accept the name and token")
    outcome = _refused("WiGLE", status, data)
    return Outcome(RETRY, "WiGLE could not check the key (%d)" % status) if outcome.state == REJECTED else outcome


def _wdgwars_job(accounts, base, job):
    """Check one queued job without resending its file or trusting a returned polling URL."""
    if type(job) is not int or job <= 0:
        return Outcome(RETRY, "The saved WDGWars job ID is invalid. Check the site before retrying", job=job)
    response = _guarded(lambda: _request("GET", base + "/api/v2/upload-job/%d" % job,
                                        {"X-API-Key": accounts["wdgwars_key"]}, timeout=30))
    if isinstance(response, Outcome):
        response.ref, response.job = str(job), job
        return response
    status, body = response
    data = _json(body)
    if status in (401, 403):
        return Outcome(AUTH, "WDGWars did not accept the key; job %d is still pending" % job, job, job=job)
    unknown = Outcome(RETRY, "WDGWars job %d is unconfirmed; will check again" % job, job, job=job)
    if status != 200 or data.get("ok") is not True:
        return unknown
    if "job_id" in data and (type(data["job_id"]) is not int or data["job_id"] != job):
        return unknown
    state, result = data.get("status"), data.get("result")
    if state == "failed":
        reason = _reason(data) or (_reason(result) if isinstance(result, dict) else "") or "no reason given"
        return Outcome(REJECTED, "WDGWars job %d failed: %s" % (job, reason), job)
    if data.get("error"):
        return unknown
    if state in ("queued", "processing"):
        return Outcome(RETRY, "WDGWars job %d is %s; will check again" % (job, state), job, job=job, pending=True)
    if state != "done" or not isinstance(result, dict):
        return unknown
    if result.get("ok") is False or result.get("success") is False or result.get("error"):
        return Outcome(REJECTED, "WDGWars job %d failed: %s" % (job, _reason(result) or "no reason given"), job)
    return Outcome(DONE, "WDGWars finished processing (job %d); check the site for imported records" % job,
                   job, counts={"result": result})


def _wdgwars_upload(path, accounts, base, file_type="text/csv", job=None):
    if job is not None:
        return _wdgwars_job(accounts, base, job)
    headers = {"X-API-Key": accounts["wdgwars_key"]}
    for route in ("/api/v2/upload-csv", "/api/upload-csv"):
        content_type, parts = _multipart(path, file_type)
        status, body = _request("POST", base + route, dict(headers, **{"Content-Type": content_type}), parts,
                                timeout=180)
        if status not in (404, 405):
            break
    data = _json(body)
    if status == 409 and b"duplicate" in body.lower():
        return Outcome(DUPLICATE, "WDGWars already had it")
    if status in (200, 201, 202) and data.get("ok") is True and not data.get("error"):
        job = data.get("job_id")
        if type(job) is int and job > 0:
            return Outcome(RETRY, "WDGWars queued it (job %d); processing is pending" % job, job, job=job, pending=True)
        if status != 202 and "job_id" not in data:
            return Outcome(DONE, "WDGWars has it")
    if status in (200, 201, 202):
        if data.get("ok") is not False and not data.get("error"):
            return Outcome(RETRY, "WDGWars answered without a valid receipt. Delivery is unconfirmed; will retry")
        return Outcome(REJECTED, "WDGWars refused the file: %s" % (_reason(data) or "no reason given"))
    return _refused("WDGWars", status, data)


def _wdgwars_test(accounts, base):
    status, body = _request("GET", base + "/api/me", {"X-API-Key": accounts["wdgwars_key"]}, timeout=30)
    data = _json(body)
    if status == 200:
        user = data.get("username")
        if not isinstance(user, str) and isinstance(data.get("user"), dict):
            user = data["user"].get("username")
        return Outcome(DONE, "Signed in to WDGWars%s" % (" as %s" % user if isinstance(user, str) and user else ""))
    outcome = _refused("WDGWars", status, data)
    return Outcome(RETRY, "WDGWars could not check the key (%d)" % status) if outcome.state == REJECTED else outcome


def _wardrift_headers(accounts, name):
    return {"X-API-Key": accounts["wardrift_key"], "Content-Type": "text/csv", "X-File-Name": name}


def _wardrift_capture_count(data):
    """A modern aircraft receipt counts parsed aircraft separately from ground items and rewards."""
    capture = data.get("capture")
    count = capture.get("aircraft_count") if isinstance(capture, dict) else None
    return count if data.get("accepted") is True and type(count) is int and count >= 0 else None


def _wardrift_receipt(data, kind, aircraft_count=None):
    """An HTTP success is delivery only when Wardrift confirms records or a duplicate."""
    if data.get("ok") is False or data.get("success") is False or data.get("error"):
        return Outcome(REJECTED, "Wardrift refused the file: %s" % (_reason(data) or "no reason given"))
    if kind == "aircraft" and data.get("accepted") is False:
        return Outcome(REJECTED, "Wardrift refused the aircraft upload")
    if data.get("duplicate") is True:
        return Outcome(DUPLICATE, "Wardrift already had it")
    if kind == "aircraft" and data.get("accepted") is True and "capture" in data:
        captured = _wardrift_capture_count(data)
        credited = data.get("adsb_count")
        if captured is None or any(type(data[key]) is not int or data[key] < 0
                                   for key in ("item_count", "adsb_count") if key in data) or \
                credited is not None and credited > captured:
            return Outcome(RETRY, "Wardrift answered without a valid aircraft receipt. Delivery is unconfirmed")
        if captured == 0:
            return Outcome(REJECTED, "Wardrift accepted no aircraft. The file is kept; check the site before retrying")
        if aircraft_count is not None and captured != aircraft_count:
            return Outcome(REJECTED, "Wardrift reported %d of %d aircraft. The file is kept; check the site before retrying" %
                           (captured, aircraft_count))
        detail = "Wardrift accepted upload; %d aircraft parsed" % captured
        detail += "; %d credited" % credited if credited is not None else "; credit count unavailable"
        return Outcome(DONE, detail)
    if "item_count" not in data and kind == "aircraft":
        credited = data.get("adsb_count")
        if type(credited) is int and credited >= 0:
            return Outcome(DONE, "Wardrift confirmed upload (%d aircraft credited)" % credited)
    count = data.get("item_count", data.get("accepted") if kind == "signals" else None)
    if "item_count" not in data and kind == "signals" and count is True:
        return Outcome(DONE, "Wardrift accepted the upload")
    if type(count) is not int or count < 0:
        return Outcome(RETRY, "Wardrift answered without a valid receipt. Delivery is unconfirmed; will retry")
    if count == 0:
        return Outcome(REJECTED, "Wardrift accepted no %s. The file is kept; check the site before retrying" % kind)
    return Outcome(DONE, "Wardrift has it (%d %s)" % (count, kind))


def _checkpoint(progress, sent, counts=None):
    """Persist confirmed batches before sending another; callers without a ledger still work as before."""
    outcome = Outcome(RETRY, "Upload is incomplete; remaining parts are pending", sent=sent, counts=counts)
    if progress is not None and not progress(outcome):
        return Outcome(RETRY, "Upload progress could not be saved. Uploads paused until storage recovers",
                       sent=sent, counts=counts)
    return None


def _wardrift_upload(path, accounts, base):
    if path.stat().st_size > WARDRIFT_MAX_BYTES:
        return Outcome(REJECTED, "Too large for Wardrift (10 MB limit)")
    status, body = _request("POST", base + "/v1/ingest/signals", _wardrift_headers(accounts, path.name), [path],
                            timeout=180)
    data = _json(body)
    if status == 200:
        return _wardrift_receipt(data, "signals")
    return _refused("Wardrift", status, data)


def _wardrift_aircraft(path, accounts, base, sent=0, progress=None, counts=None):
    """Aircraft go to Wardrift as gzipped JSON with their times counted back from now, in parts of 5000 at most."""
    try:
        data = adsb.load(path)
    except (OSError, EOFError, ValueError, zlib.error):
        return Outcome(REJECTED, "The aircraft file cannot be read")
    now = time.time()
    headers = {"X-API-Key": accounts["wardrift_key"], "Content-Type": "application/gzip"}
    confirmed = max(int(sent or 0), 0)
    known = counts if isinstance(counts, dict) else {}
    counted, counted_parts, duplicates = (known.get(field) for field in ("accepted", "parts", "duplicates"))
    if any(type(value) is not int or value < 0 for value in (counted, counted_parts, duplicates)) or \
            not duplicates <= counted_parts <= confirmed:
        counted = counted_parts = duplicates = 0
    credited, credited_parts = (known.get(field, 0) for field in ("credited", "credited_parts"))
    if any(type(value) is not int or value < 0 for value in (credited, credited_parts)) or \
            credited_parts > counted_parts - duplicates:
        credited = credited_parts = 0
    capture_parts = known.get("capture_parts", 0)
    if type(capture_parts) is not int or not 0 <= capture_parts <= counted_parts - duplicates:
        capture_parts = 0
    aircraft_count = sum(isinstance(item, dict) for item in data["aircraft"])
    parts = 0

    def totals():
        result = dict(accepted=counted, parts=counted_parts, duplicates=duplicates,
                      credited=credited, credited_parts=credited_parts)
        if capture_parts:
            result["capture_parts"] = capture_parts
        return result

    for number, body in enumerate(adsb.batches(data, now), 1):
        if number <= confirmed:
            parts += 1
            continue
        name = adsb.part_name(path.name, parts + 1)
        response = _guarded(lambda: _request("POST", base + "/v1/ingest/signals",
                                            dict(headers, **{"X-File-Name": name}), [body], timeout=180))
        answer = {}
        if isinstance(response, Outcome):
            receipt = response
        else:
            status, reply = response
            answer = _json(reply)
            expected = min(adsb.WARDRIFT_BATCH, aircraft_count - (number - 1) * adsb.WARDRIFT_BATCH)
            receipt = _wardrift_receipt(answer, "aircraft", expected) if status == 200 else \
                _refused("Wardrift", status, answer)
        if receipt.state not in (DONE, DUPLICATE):
            receipt.sent, receipt.counts = parts, totals()
            if parts:
                receipt.detail = "Part %d not completed; earlier parts may be accepted. %s" % (parts + 1,
                                                                                           receipt.detail)
            return receipt
        parts += 1
        counted_parts += 1
        duplicates += receipt.state == DUPLICATE
        if receipt.state == DONE:
            captured = _wardrift_capture_count(answer)
            if captured is not None:
                counted += captured
                capture_parts += 1
                if "adsb_count" in answer:
                    credited += answer["adsb_count"]
                    credited_parts += 1
            elif "item_count" in answer:
                counted += answer["item_count"]
            else:
                credited += answer["adsb_count"]
                credited_parts += 1
        paused = _checkpoint(progress, parts, totals())
        if paused is not None:
            return paused
    if not parts:
        return Outcome(REJECTED, "The aircraft file holds no aircraft")
    newest = max((data["now"] - item["seen"] for item in data["aircraft"]
                  if isinstance(item, dict) and isinstance(item.get("seen"), (int, float))), default=data["now"])
    if duplicates == parts:
        return Outcome(DUPLICATE, "Wardrift already had it")
    detail = "Wardrift has it"
    if counted_parts != parts:
        detail += "; acceptance count unavailable"
    elif capture_parts == counted_parts - duplicates:
        detail = "Wardrift accepted upload; %d aircraft parsed" % counted
        detail += "; %d credited" % credited if credited_parts == capture_parts else "; credit count unavailable"
    elif capture_parts:
        detail = "Wardrift confirmed upload; %d aircraft reported, %d aircraft credited" % (counted, credited)
    elif credited_parts:
        detail = "Wardrift confirmed upload (%d aircraft credited)" % credited
        if counted:
            detail += "; %d accepted in earlier parts" % counted
    elif counted:
        detail += " (%d aircraft)" % counted
    if now - newest > adsb.CREDIT_SECONDS:
        detail += ". Over 3 days old, so it earns no points"
    return Outcome(DONE, detail)


def _wardrift_test(accounts, base):
    # Wardrift has no key-check call. A log with no rows is refused with 400, but only after the key passes.
    lines = "%s\n%s\n" % (",".join(wigle.pre_header()), ",".join(wigle.COLUMNS))
    status, body = _request("POST", base + "/v1/ingest/signals",
                            _wardrift_headers(accounts, "quartermaster_keycheck.wigle.csv"),
                            [lines.encode("utf-8")], timeout=30)
    if status in (200, 400):
        return Outcome(DONE, "Wardrift accepted the key")
    outcome = _refused("Wardrift", status, _json(body))
    return Outcome(RETRY, "Wardrift could not check the key (%d)" % status) if outcome.state == REJECTED else outcome


def _count(data, key):
    value = data.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _reasons(found):
    return ", ".join("%s %d" % (reason, count) for reason, count in sorted(found.items(), key=lambda i: -i[1])[:3])


def _wdgwars_aircraft(path, accounts, base, sent=0, counts=None, progress=None, job=None):
    """Send aircraft through WDGWars' signed aircraft API, retaining receipts before the next batch."""
    # A file queued by an earlier release already belongs to that server job.
    if job is not None and not (isinstance(counts, dict) and "pending" in counts):
        return _wdgwars_job(accounts, base, job)
    try:
        data = adsb.load(path)
    except (OSError, EOFError, ValueError, zlib.error):
        return Outcome(REJECTED, "The aircraft file cannot be read")
    records = adsb.wdgwars_records(data)
    if not records:
        return Outcome(NOTHING, "No aircraft has its own valid position and capture time for WDGWars")
    taken = min(max(int(sent or 0), 0), len(records))
    fields = ("new", "seen", "unconfirmed")
    known = counts if isinstance(counts, dict) else {}
    if any(type(known.get(field)) is not int or known[field] < 0 for field in fields):
        known = dict(new=0, seen=0, unconfirmed=taken)
    new, seen, unconfirmed = (known[field] for field in fields)
    pending = known.get("pending", 0)
    key = accounts["wdgwars_key"]
    headers = {"X-API-Key": key, "Content-Type": "application/json"}

    def totals():
        return dict(new=new, seen=seen, unconfirmed=unconfirmed, pending=pending)

    def partial(outcome):
        outcome.sent, outcome.counts = taken, totals()
        return outcome

    if type(pending) is not int or pending < 0 or pending > WDGWARS_AIRCRAFT_BATCH or \
            pending > len(records) - taken or bool(pending) != (job is not None):
        return partial(Outcome(RETRY, "The saved WDGWars aircraft batch is invalid; check the site before retrying",
                               job=job))

    while taken < len(records):
        part = records[taken:taken + (pending or WDGWARS_AIRCRAFT_BATCH)]
        if job is not None:
            outcome = _wdgwars_job(accounts, base, job)
            if outcome.state != DONE:
                return partial(outcome)
            status, answer = 200, outcome.counts["result"]
        else:
            import hashlib
            import hmac
            nonce = secrets.token_hex(8)
            payload = {"networks": [], "aircraft": part, "meshcore_nodes": []}
            encoded = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode("ascii")
            sig = hmac.new(key.encode(), (nonce + encoded).encode("ascii"), hashlib.sha256).hexdigest()
            body = json.dumps({"data": encoded, "nonce": nonce, "sig": sig}).encode()
            response = _guarded(lambda: _request("POST", base + "/api/upload", headers, [body], timeout=180))
            if isinstance(response, Outcome):
                return partial(response)
            status, reply = response
            answer = _json(reply)
            if status == 202 and answer.get("ok") is True and not answer.get("error"):
                queued = answer.get("job_id")
                if type(queued) is int and queued > 0:
                    pending = len(part)
                    return partial(Outcome(RETRY, "WDGWars queued an aircraft batch (job %d)" % queued,
                                           queued, job=queued, pending=True))
        if status in (201, 202) and answer.get("ok") is not False and not answer.get("error"):
            return partial(Outcome(RETRY, "WDGWars answered without a valid aircraft receipt. "
                                   "Delivery is unconfirmed; will retry"))
        if status != 200:
            return partial(_refused("WDGWars", status, answer))
        if answer.get("ok") is False or answer.get("error"):
            return partial(Outcome(REJECTED, "WDGWars refused the aircraft: %s" %
                                   (_reason(answer) or "no reason given")))
        values = [answer.get(field) for field in ("aircraft_imported", "aircraft_already_seen")]
        present = [value for field, value in zip(("aircraft_imported", "aircraft_already_seen"), values)
                   if field in answer]
        if not present or any(type(value) is not int or not 0 <= value <= len(part) for value in present) or \
                sum(present) > len(part):
            return partial(Outcome(RETRY, "WDGWars answered without a valid aircraft receipt. "
                                   "Delivery is unconfirmed; will retry", job=job))
        imported, already = (value or 0 for value in values)
        if imported + already == 0:
            return partial(Outcome(REJECTED, "WDGWars reported no imported or already-seen aircraft; check the site"))
        new, seen = new + imported, seen + already
        unconfirmed += len(part) - imported - already
        taken += len(part)
        pending, job = 0, None
        paused = _checkpoint(progress, taken, totals())
        if paused is not None:
            return paused
    if not new and not unconfirmed:
        return Outcome(DUPLICATE, "WDGWars already had the %d aircraft" % seen)
    detail = "WDGWars confirmed %d new, %d already-seen aircraft" % (new, seen)
    if unconfirmed:
        detail += "; %d not confirmed" % unconfirmed
    skipped = len(data["aircraft"]) - len(records)
    if skipped:
        detail += "; %d lacked position/time" % skipped
    return Outcome(REJECTED if unconfirmed else DONE, detail, sent=taken if unconfirmed else 0,
                   counts=totals() if unconfirmed else None)


def _wdgwars_mesh(path, accounts, base, sent=0, counts=None, progress=None):
    """Advance whole mesh batches only when the receipt accounts for every submitted node."""
    try:
        data = mesh.load(path)
    except (OSError, EOFError, ValueError, zlib.error):
        return Outcome(REJECTED, "The mesh file cannot be read")
    records = mesh.wdgwars_records(data)
    if not records:
        return Outcome(NOTHING, "Nothing to send. No node gave its own position")
    key = accounts["wdgwars_key"]
    headers = {"X-API-Key": key, "Content-Type": "application/json"}
    taken = min(max(int(sent or 0), 0), len(records))
    fields = ("new", "seen", "merged", "refused", "skipped")
    if not taken or not isinstance(counts, dict) or any(type(counts.get(k)) is not int or counts[k] < 0 for k in fields):
        taken, counts = 0, {key: 0 for key in fields}
    new, seen, merged, refused, skipped = (counts[key] for key in fields)
    reasons = counts.get("reasons")
    reasons = dict(reasons) if isinstance(reasons, dict) else {}

    def totals():
        return dict(new=new, seen=seen, merged=merged, refused=refused, skipped=skipped, reasons=dict(reasons))

    def partial(outcome):
        outcome.sent, outcome.counts = taken, totals()
        return outcome

    for start in range(taken, len(records), mesh.WDGWARS_BATCH):
        part = records[start:start + mesh.WDGWARS_BATCH]
        response = _guarded(lambda: _request("POST", base + "/api/upload", headers,
                                             [mesh.wdgwars_body(part, key, secrets.token_hex(8))], timeout=180))
        if isinstance(response, Outcome):
            return partial(response)
        status, reply = response
        answer = _json(reply)
        if status == 413 and answer.get("error") != "payload-too-large":
            return partial(Outcome(RETRY, "WDGWars is busy (413). Will try again"))
        if status != 200:
            return partial(_refused("WDGWars", status, answer))
        if answer.get("ok") is False or answer.get("error"):
            return partial(Outcome(REJECTED, "WDGWars refused the nodes: %s" % (_reason(answer) or "no reason given")))
        receipt_fields = ["meshcore_" + name for name in ("imported", "already_seen", "merged", "rejected")]
        received = [_count(answer, name) for name in receipt_fields]
        note = " ".join(str(answer.get(field) or "") for field in ("info", "message", "note")).lower()
        # A transport-success page without a usable receipt must not settle the file as refused.
        present = [answer[name] for name in receipt_fields if name in answer]
        duplicate = "already uploaded recently" in note or "no new processing" in note
        if any(type(value) is not int or not 0 <= value <= len(part) for value in present) or \
                not present and not duplicate:
            return partial(Outcome(RETRY, "WDGWars answered without a valid mesh receipt. "
                                          "Delivery is unconfirmed; will retry"))
        if not any(received):
            if duplicate:
                skipped += len(part)
            else:
                return partial(Outcome(RETRY, "WDGWars did not account for the %d nodes. "
                                       "Delivery is unconfirmed; will retry" % len(part)))
        elif sum(received) != len(part):
            # Aggregate counters do not identify which rows received a verdict. Do not guess that a
            # partial count is a prefix, or that overlapping counts mean every node was processed.
            return partial(Outcome(RETRY, "WDGWars mesh receipt does not account for this whole batch. "
                                   "Delivery is unconfirmed; will retry"))
        new, seen, merged, refused = new + received[0], seen + received[1], merged + received[2], refused + received[3]
        why = answer.get("meshcore_reject_reasons")
        for reason, count in (why.items() if isinstance(why, dict) else ()):
            if type(count) is int and count > 0:
                reason = re.sub(r"[^a-z0-9_]", "", str(reason).lower())[:24] or "other"
                reasons[reason] = reasons.get(reason, 0) + count
        taken += len(part)
        # Preserve receipt counts with the cursor: processing a refused node is not successful delivery.
        paused = _checkpoint(progress, taken, totals())
        if paused is not None:
            return paused
    if new + merged == 0 and refused and not seen and not skipped:
        why = " (%s)" % _reasons(reasons) if reasons else ""
        return Outcome(REJECTED, "WDGWars refused all %d nodes%s" % (refused, why))
    if new + merged + refused == 0:
        return Outcome(DUPLICATE, "WDGWars already had the %d nodes" % len(records))
    parts = ["%d new" % new] + (["%d merged" % merged] if merged else []) + \
        (["%d already seen" % seen] if seen else []) + \
        (["%d refused (%s)" % (refused, _reasons(reasons)) if reasons else "%d refused" % refused] if refused else [])
    left = len(data["nodes"]) - len(records)
    return Outcome(DONE, "WDGWars took %s%s" % (", ".join(parts), ". %d gave no position" % left if left else ""))


class Reporter:
    """Who sends Wardrift mesh nodes: an id that stays, and a request number that only goes up. Both are kept in
    the settings. The number follows the clock as well, so a number that was not saved is never sent twice."""

    def __init__(self, cfg, clock=time.time):
        self.cfg, self.clock = cfg, clock
        self.on_change = lambda: None
        self._lock = threading.Lock()

    def id(self):
        with self._lock:
            value = self.cfg.get("wardrift_reporter")
            try:
                if isinstance(value, str) and uuid.UUID(value).int:
                    return value
            except ValueError:
                pass
            self.cfg["wardrift_reporter"] = value = str(uuid.uuid4())
        self.on_change()
        return value

    def next(self):
        with self._lock:
            last = self.cfg.get("wardrift_sequence")
            last = last if isinstance(last, int) and not isinstance(last, bool) else 0
            self.cfg["wardrift_sequence"] = value = max(int(self.clock()), last + 1)
        self.on_change()
        return value


def _wardrift_mesh(path, accounts, base, reporter, sent=0, progress=None, counts=None):
    """Mesh nodes go to Wardrift as JSON, 100 at a time. Each request is taken only when its receipt names it.
    The first `sent` nodes were confirmed on an earlier try and are not sent again."""
    try:
        data = mesh.load(path)
    except (OSError, EOFError, ValueError, zlib.error):
        return Outcome(REJECTED, "The mesh file cannot be read")
    now = time.time()
    nodes = mesh.wardrift_nodes(data, now)
    if not nodes:
        return Outcome(NOTHING, "Nothing to send. No node had what Wardrift needs")
    headers = {"X-API-Key": accounts["wardrift_key"], "Content-Type": "application/json"}
    taken = min(max(int(sent or 0), 0), len(nodes))
    known = counts if isinstance(counts, dict) else {}
    accepted, counted = known.get("accepted"), known.get("counted")
    if type(accepted) is not int or type(counted) is not int or not 0 <= accepted <= counted <= taken:
        accepted = counted = 0
    receipt = known.get("receipt") if isinstance(known.get("receipt"), str) else ""

    def totals():
        return dict(accepted=accepted, counted=counted, receipt=receipt)

    def partial(outcome):
        outcome.sent, outcome.counts = taken, totals()
        return outcome

    for body, batch, count in mesh.wardrift_bodies(nodes[taken:], now, reporter.id(), reporter.next):
        response = _guarded(lambda: _request("POST", base + "/v1/ingest/mesh", headers, [body], timeout=90,
                                            agent=BROWSER_AGENT))
        if isinstance(response, Outcome):
            return partial(response)
        status, reply = response
        answer = _json(reply)
        outcome = None
        if status == 409 and answer.get("error") == "sequence_conflict":
            outcome = Outcome(RETRY, "Wardrift is busy with another upload. Will try again")
        elif status == 403 and not answer:
            outcome = Outcome(RETRY, "Wardrift is blocking the upload. Will try again")
        elif status == 403:
            reason = _reason(answer)
            outcome = Outcome(REJECTED, "Wardrift refused the mesh upload (403)%s" %
                              (": " + reason if reason else ""))
        elif not 200 <= status < 300:
            outcome = _refused("Wardrift", status, answer)
        elif answer.get("ok") is False or answer.get("error"):
            reason = _reason(answer)
            outcome = Outcome(REJECTED, "Wardrift refused the nodes%s" % (": " + reason if reason else ""))
        elif answer.get("ok") is not True or answer.get("batch_id") != batch or \
                not isinstance(answer.get("receipt_id"), str) or not answer["receipt_id"].strip():
            outcome = Outcome(RETRY, "Wardrift answered without a valid mesh receipt. "
                                     "Delivery is unconfirmed; will retry")
        elif "reports_accepted" in answer and (type(answer["reports_accepted"]) is not int or
                                               not 0 <= answer["reports_accepted"] <= count):
            outcome = Outcome(RETRY, "Wardrift answered with an invalid mesh count. "
                                     "Delivery is unconfirmed; will retry")
        if outcome is not None:
            return partial(outcome)
        taken += count
        receipt = str(answer["receipt_id"])
        if "reports_accepted" in answer:
            accepted += answer["reports_accepted"]
            counted += count
        paused = _checkpoint(progress, taken, totals())
        if paused is not None:
            return paused
    detail = "Wardrift confirmed %d nodes; " % taken
    detail += "%d reports accepted" % accepted if counted == taken else "acceptance count unavailable"
    return Outcome(DONE, detail, receipt)


_UPLOAD = {"wigle": _wigle_upload, "wdgwars": _wdgwars_upload, "wardrift": _wardrift_upload}
_TEST = {"wigle": _wigle_test, "wdgwars": _wdgwars_test, "wardrift": _wardrift_test}


def upload(service, path, accounts, endpoints=None, reporter=None, sent=0, progress=None, counts=None, job=None,
           job_only=False):
    path = Path(path)
    if service not in sites(path.name):
        return Outcome(REJECTED, "Not for %s" % keys.SERVICE_NAMES[service])
    base = (endpoints or ENDPOINTS)[service]
    if job_only and service == "wdgwars":
        return _guarded(lambda: _wdgwars_job(accounts, base, job))
    if mesh.is_mesh(path):
        if service == "wdgwars":
            return _guarded(lambda: _wdgwars_mesh(path, accounts, base, sent, counts, progress))
        return _guarded(lambda: _wardrift_mesh(path, accounts, base, reporter or Reporter({}), sent, progress, counts))
    if adsb.is_aircraft(path) and service == "wardrift":
        return _guarded(lambda: _wardrift_aircraft(path, accounts, base, sent, progress, counts))
    if adsb.is_aircraft(path) and service == "wdgwars":
        return _guarded(lambda: _wdgwars_aircraft(path, accounts, base, sent, counts, progress, job))
    if service == "wdgwars":
        content_type = "application/gzip" if adsb.is_aircraft(path) else "text/csv"
        return _guarded(lambda: _wdgwars_upload(path, accounts, base, content_type, job))
    send = _UPLOAD[service]
    return _guarded(lambda: send(path, accounts, base))


def test(service, accounts, endpoints=None):
    """Check a site's key without uploading anything. DONE means the key works."""
    if not keys.configured(accounts, service):
        return Outcome(AUTH, "No %s key saved yet" % keys.SERVICE_NAMES[service])
    base = (endpoints or ENDPOINTS)[service]
    return _guarded(lambda: _TEST[service](accounts, base))


class Ledger:
    """Which site has which file. One small JSON file beside the logs."""

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self._damaged = None
        self._read_failed = False
        self._load()

    @staticmethod
    def _held(entry=None):
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry.update(state=REJECTED, review=True,
                     detail="Upload history needs review. Check the site before retrying this file")
        if type(entry.get("job")) is int and entry["job"] > 0:
            entry["job_review"] = True
        return entry

    def _load(self):
        self.data, self.unsaved, self._read_failed = {}, False, False
        try:
            original = self.path.read_bytes()
        except FileNotFoundError:
            return
        except OSError:
            self.unsaved = self._read_failed = True
            faults.note("Reading the upload list")
            return
        try:
            data = json.loads(original)
        except (ValueError, UnicodeError):
            data = None
        if not isinstance(data, dict):
            # The old delivery history is unknown. Hold existing files rather than silently upload
            # the entire archive again; new recordings can still be uploaded normally.
            try:
                files = log_paths(self.path.parent / "logs")
            except FileNotFoundError:
                files = []
            except OSError:
                self.unsaved = self._read_failed = True
                faults.note("Recovering the upload list")
                return
            data = {path.name: {service: self._held() for service in sites(path.name)} for path in files}
            self.unsaved = True
        for name, services in data.items():
            if not isinstance(services, dict):
                self.data[name] = {service: self._held() for service in sites(name)}
                self.unsaved = True
                continue
            self.data[name] = {}
            for service, entry in services.items():
                clean = self._clean_entry(name, service, entry)
                self.data[name][service] = clean
                self.unsaved |= clean != entry
        if self.unsaved:
            self._damaged = original

        # Older versions settled a queued 202 response immediately. Only this exact old receipt identifies
        # a server job; synchronous receipts and unrelated references must keep their existing meaning.
        for services in self.data.values():
            entry = services.get("wdgwars")
            if not isinstance(entry, dict) or entry.get("state") != DONE:
                continue
            match = re.fullmatch(r"WDGWars has it \(job ([1-9][0-9]*)\)", str(entry.get("detail", "")))
            if match is None or entry.get("ref") != match.group(1):
                continue
            entry.update(state=RETRY, job=int(match.group(1)),
                         detail="WDGWars queued it (job %s); processing is pending" % match.group(1))
            self.unsaved = True

    def _clean_entry(self, name, service, entry):
        if not isinstance(entry, dict):
            return self._held()
        clean = dict(entry)
        for field in ("tries", "time"):
            if field in clean and (type(clean[field]) is not int or clean[field] < 0):
                clean[field] = 0
        for field in ("detail", "ref"):
            if field in clean and not isinstance(clean[field], str):
                clean[field] = ""
        state = clean.get("state", "")
        if state not in (*SETTLED, AUTH, RETRY):
            return self._held(clean)
        if "source" in clean and not self._valid_source(clean["source"]):
            if state in (DONE, DUPLICATE, NOTHING):
                clean.pop("source", None)
            else:
                return self._held(clean)
        # A damaged display/attempt counter must not invalidate a confirmed receipt. Progress, however,
        # decides which records would be sent next: preserve it for review instead of resetting to zero.
        if state in SETTLED:
            clean.pop("manual", None)
            return clean
        if "manual" in clean:
            intent = clean["manual"]
            if not isinstance(intent, dict) or set(intent) != {"token", "size", "mtime_ns", "failures", "polls"} or \
                    not isinstance(intent.get("token"), str) or not re.fullmatch(r"[0-9a-f]{32}", intent["token"]) or \
                    any(type(intent.get(k)) is not int or intent[k] < 0 for k in ("size", "mtime_ns", "failures", "polls")) or \
                    intent["failures"] > MAX_MANUAL_FAILURES or intent["polls"] > JOB_POLL_LIMIT:
                clean.pop("manual", None)
                return self._held(clean)
            if "source" not in clean and clean.get("job_review") is not True:
                clean["source"] = {key: intent[key] for key in ("size", "mtime_ns")}
        if "job" in clean and (type(clean["job"]) is not int or clean["job"] <= 0):
            return self._held(clean)
        if "job_review" in clean:
            if clean["job_review"] is True and service == "wdgwars" and \
                    type(clean.get("job")) is int and clean["job"] > 0:
                return clean
            return self._held(clean)
        sent = clean.get("sent", 0)
        if type(sent) is not int or sent < 0:
            return self._held(clean)
        counts = clean.get("counts", {})
        if not isinstance(counts, dict):
            return self._held(clean)
        count_fields = ("new", "seen", "merged", "refused", "skipped", "unconfirmed", "pending",
                        "accepted", "counted", "parts", "duplicates", "credited", "credited_parts", "capture_parts")
        if any(type(counts[field]) is not int or counts[field] < 0 for field in count_fields if field in counts):
            return self._held(clean)
        if service == "wdgwars" and mesh.is_mesh(name) and sent:
            fields = ("new", "seen", "merged", "refused", "skipped")
            if any(field not in counts for field in fields) or sum(counts[field] for field in fields) != sent:
                return self._held(clean)
        if "reasons" in counts:
            reasons = counts["reasons"]
            valid = {k: v for k, v in reasons.items() if type(v) is int and v >= 0} \
                if isinstance(reasons, dict) else {}
            if valid != reasons:
                clean["counts"] = dict(counts, reasons=valid)
        return clean

    def entry(self, name, service):
        with self.lock:
            entry = self.data.get(name, {}).get(service)
            out = dict(entry) if isinstance(entry, dict) else {}
            if isinstance(out.get("manual"), dict):
                out["manual"] = dict(out["manual"])
            if isinstance(out.get("source"), dict):
                out["source"] = dict(out["source"])
            return out

    def status_entries(self, names, *, wait=True):
        """One consistent display snapshot; a busy durable write may defer a refresh.

        Sending and receipt persistence keep their existing blocking operations.
        Only the three fields used for display counts are copied, without a
        second copy of receipt payloads or the complete historical ledger.
        """
        if not self.lock.acquire(blocking=wait):
            return None
        try:
            found = {}
            for name in names:
                services = self.data.get(name, {})
                for service in sites(name):
                    entry = services.get(service, {})
                    out = {key: entry[key] for key in ("state", "detail") if key in entry}
                    if isinstance(entry.get("manual"), dict):
                        out["manual"] = {key: entry["manual"][key] for key in ("failures", "polls")}
                    found[name, service] = out
            return found, self.unsaved
        finally:
            self.lock.release()

    @staticmethod
    def _valid_source(source):
        return isinstance(source, dict) and set(source) == {"size", "mtime_ns"} and \
            all(type(source[key]) is int and source[key] >= 0 for key in source)

    @classmethod
    def _unbound_partial(cls, entry):
        held = cls._held(entry)
        held.pop("manual", None)
        held["detail"] = "Partial upload has no saved file identity. Check the saved file and site before retrying"
        return held

    def authorize(self, pairs, now):
        """Persist the explicit file/destination snapshot without changing its receipts."""
        with self.lock:
            if self._read_failed:
                return ()
            admitted, changed = [], False
            for name, service, size, mtime_ns in pairs:
                entry = self.data.setdefault(name, {}).setdefault(service, {})
                if entry.get("state") in SETTLED or entry.get("review"):
                    continue
                if "source" in entry and not self._valid_source(entry["source"]):
                    self.data[name][service] = self._held(entry)
                    changed = True
                    continue
                intent = entry.get("manual")
                source = entry.get("source", intent if entry.get("job_review") is not True else None)
                if isinstance(source, dict) and (source["size"], source["mtime_ns"]) != (size, mtime_ns):
                    self.data[name][service] = self._changed_file(entry)
                    changed = True
                    continue
                if source is None and entry.get("sent", 0) > 0 and "job" not in entry:
                    self.data[name][service] = self._unbound_partial(entry)
                    changed = True
                    continue
                entry.setdefault("state", RETRY)
                entry.setdefault("detail", "Queued for upload")
                entry.setdefault("time", int(now))
                if source is not None or "job" not in entry:
                    entry["source"] = dict(size=size, mtime_ns=mtime_ns)
                elif adsb.is_aircraft(name):
                    entry["job_review"] = True
                entry["manual"] = dict(token=uuid.uuid4().hex, size=size, mtime_ns=mtime_ns, failures=0, polls=0)
                admitted.append((name, service))
            if admitted or changed:
                self._save()
            return tuple(admitted) if not self.unsaved else ()

    def bind_source(self, name, service, source, now):
        """Bind newly submitted contents, never invent identity for an old partial receipt."""
        with self.lock:
            if self._read_failed or not self._valid_source(source):
                return False
            entry = self.data.setdefault(name, {}).setdefault(service, {})
            if entry.get("state") in SETTLED or entry.get("review"):
                return False
            previous = entry.get("source")
            if previous is not None:
                if previous != source:
                    self.data[name][service] = self._changed_file(entry)
                    self._save()
                    return False
            elif type(entry.get("job")) is int and entry["job"] > 0:
                # Existing accepted jobs can still be checked. An aircraft job
                # must not continue with later parts whose identity is unknown.
                if adsb.is_aircraft(name):
                    entry["job_review"] = True
                    self._save()
            elif entry.get("sent", 0) > 0:
                self.data[name][service] = self._unbound_partial(entry)
                self._save()
                return False
            else:
                entry.setdefault("state", RETRY)
                entry.setdefault("detail", "Queued for upload")
                entry.setdefault("time", int(now))
                entry["source"] = dict(source)
                self._save()
            return not self.unsaved

    @classmethod
    def _changed_file(cls, entry):
        held = cls._held(entry)
        held.pop("manual", None)
        held["detail"] = "The queued file changed. Check the saved file and site before retrying"
        return held

    def hold_changed(self, name, service, token):
        with self.lock:
            entry = self.data.get(name, {}).get(service, {})
            if entry.get("manual", {}).get("token") != token:
                return
            self.data[name][service] = self._changed_file(entry)
            self._save()

    def state(self, name, service):
        return self.entry(name, service).get("state", "")

    def settled(self, name, service):
        return self.state(name, service) in SETTLED

    def record(self, name, service, outcome, now, *, manual_token=None, job_polls=None, file_changed=False):
        with self.lock:
            if self._read_failed:
                return False
            entry = self.data.setdefault(name, {}).setdefault(service, {})
            previous_job = entry.get("job")
            if file_changed:
                # The response belongs to the submitted contents, not the replacement
                # now at this path. Preserve its receipt without settling that file.
                entry.update(ref=outcome.ref, time=int(now), tries=int(entry.get("tries", 0)) + 1,
                             job_result=outcome.state, job_detail=outcome.detail)
                if outcome.job is not None:
                    entry["job"] = outcome.job
                if outcome.sent:
                    entry["sent"] = outcome.sent
                if outcome.counts is not None:
                    entry["counts"] = outcome.counts
                    entry["job_receipt"] = outcome.counts
                self.data[name][service] = self._changed_file(entry)
                self._save()
                return not self.unsaved
            intent = entry.get("manual")
            if isinstance(intent, dict) and intent.get("token") == manual_token:
                if outcome.state == RETRY and not outcome.pending:
                    intent["failures"] = min(MAX_MANUAL_FAILURES, intent["failures"] + 1)
                if job_polls is not None:
                    intent["polls"] = min(JOB_POLL_LIMIT, job_polls) if outcome.job == previous_job else 0
            entry.update(state=outcome.state, detail=outcome.detail, ref=outcome.ref, time=int(now),
                         tries=int(entry.get("tries", 0)) + 1)
            if outcome.state in SETTLED:
                entry.pop("manual", None)
            elif isinstance(intent, dict) and intent["failures"] >= MAX_MANUAL_FAILURES:
                entry["detail"] = "Upload paused after %d failed attempts. Press Upload to retry" % MAX_MANUAL_FAILURES
            if entry.get("job_review") is True and service == "wdgwars" and \
                    type(entry.get("job")) is int and entry["job"] > 0:
                # A readable job result cannot recover a damaged batch cursor. Keep the original progress
                # and job identity; this was a status check, not evidence that the entire file is delivered.
                if outcome.state in SETTLED:
                    entry.update(state=REJECTED, review=True, job_result=outcome.state, job_detail=outcome.detail,
                                 job_receipt=outcome.counts,
                                 detail=("WDGWars job %s %s. Batch history needs review before retrying this file" %
                                         (entry["job"], "finished" if outcome.state == DONE else "failed")))
                self._save()
                return not self.unsaved
            if outcome.job is not None and outcome.state not in SETTLED:
                entry["job"] = outcome.job
            else:
                entry.pop("job", None)
            if (getattr(outcome, "sent", 0) or outcome.job is not None) and outcome.state != DONE:
                entry["sent"] = outcome.sent
                if outcome.counts is not None:
                    entry["counts"] = outcome.counts
                else:
                    entry.pop("counts", None)
            else:
                entry.pop("sent", None)
                entry.pop("counts", None)
            self._save()
            return not self.unsaved

    def reopen(self, name=None):
        """Let refused files be sent again: one file, or all of them."""
        with self.lock:
            changed = False
            for file_name, services in self.data.items():
                if name in (None, file_name):
                    for service in [s for s, e in services.items() if e.get("state") == REJECTED and
                                    (not e.get("review") or name is not None)]:
                        entry = services[service]
                        job = entry.get("job")
                        if service == "wdgwars" and entry.get("review") and type(job) is int and job > 0 and \
                                entry.get("job_result") not in SETTLED:
                            # Even an explicit retry must retain an already accepted server job.
                            entry.update(state=RETRY, job_review=True)
                            entry.pop("review", None)
                        elif not entry.get("review") and (adsb.is_aircraft(file_name) or mesh.is_mesh(file_name)) and \
                                ("sent" in entry or "job" in entry):
                            # Earlier parts already have receipts. Retry only
                            # what remains, using the same validation as a
                            # loaded pending entry. Invalid progress is held
                            # for review rather than reset to its first part.
                            pending = self._clean_entry(file_name, service, dict(entry, state=RETRY))
                            if not pending.get("review") and pending.get("sent", 0) > 0 and \
                                    "job" not in pending and "source" not in pending:
                                pending = self._unbound_partial(pending)
                            services[service] = pending
                        else:
                            del services[service]
                        changed = True
            if changed:
                self._save()

    def forget(self, name):
        with self.lock:
            if self.data.pop(name, None) is not None:
                self._save()

    def save(self):
        """Try again to save a list that could not be saved. True once it is on disk."""
        with self.lock:
            if self._read_failed:
                self._load()
                if self._read_failed:
                    return False
            if self.unsaved:
                self._save()
            return not self.unsaved

    def _save(self):
        tmp = self.path.with_name("." + self.path.name)
        try:
            if self._damaged is not None:
                backup = self.path.with_name(".%s.recovery-%s" % (self.path.name, secrets.token_hex(8)))
                fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as out:
                    out.write(self._damaged)
                    out.flush()
                    wigle.fsync(out.fileno())
                self._sync_folder()
                self._damaged = None
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(json.dumps(self.data, indent=1, sort_keys=True))
                out.flush()
                wigle.fsync(out.fileno())
            os.replace(tmp, self.path)
            self._sync_folder()
            self.unsaved = False
        except OSError:
            self.unsaved = True
            faults.note("Saving the upload list")
            try:
                tmp.unlink()
            except OSError:
                pass

    def _sync_folder(self):
        """Persist the new ledger name where directory fsync is supported, surfacing actual storage failures."""
        if os.name == "nt":
            return
        try:
            fd = os.open(str(self.path.parent), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        except OSError as exc:
            if exc.errno in (errno.EINVAL, errno.ENOTSUP):
                return
            raise
        try:
            wigle.fsync(fd)
        finally:
            os.close(fd)


class Uploader:
    """Background sender. Manual requests durably admit current files, never future recordings."""

    def __init__(self, root, cfg, active=None, accounts_path=None, endpoints=None, clock=time.time, sender=upload):
        self.logs_dir = Path(root) / "logs"
        self.cfg = cfg
        self.active = active or (lambda: None)
        self.accounts_path = accounts_path
        self.endpoints = endpoints
        self.clock = clock
        self.sender = sender
        self.logs_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.ledger = Ledger(Path(root) / "uploads.json")
        self.current = None
        self.current_action = ""
        self.queue_error = ""
        self.blocked = {}
        self.last = {}
        self.next_try = None
        self.failures = 0
        self._stamp = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._manual = False
        self._manual_reset = set()
        self._wake_lock = threading.Lock()
        self._thread = None
        self._pass = threading.Lock()
        self._with_rows = set()
        self._job_polls = {}
        self._polling = False
        self._last_polled_job = None
        self._job_waiting = False
        self._ordinary_retry = False
        self._pass_limited = False
        self._resume_path = None
        self.reporter = Reporter(cfg, clock)

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="uploader")
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def kick(self, manual=False, name=None):
        admitted = self._authorize_manual(name) if manual else ()
        with self._wake_lock:
            self._manual = self._manual or bool(admitted)
            self._manual_reset.update(admitted)
            self._wake.set()
        return len(admitted)

    def _authorize_manual(self, name):
        # This snapshot is taken at the action, not the next background pass.
        # It contains no account secrets and cannot authorize a later new key.
        if not self.ledger.save():
            self.queue_error = "Upload queue could not be saved. Uploads are paused until storage recovers"
            return ()
        services = keys.ready(keys.load(self.accounts_path))
        pairs = []
        for path in self.logs():
            if name is not None and path.name != name:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            for service in services:
                if service in sites(path.name) and not self.ledger.settled(path.name, service):
                    pairs.append((path.name, service, stat.st_size, stat.st_mtime_ns))
        admitted = self.ledger.authorize(pairs, self.clock())
        self.queue_error = "Upload queue could not be saved. Uploads are paused until storage recovers" if self.ledger.unsaved else ""
        return admitted

    def send_again(self, name=None):
        self.ledger.reopen(name)
        return self.kick(manual=True, name=name)

    def unblock(self, service):
        self.blocked.pop(service, None)
        if self.last.get(service, ("",))[0] == AUTH:
            self.last.pop(service, None)

    def _loop(self):
        delay = 8
        while not self._stop.is_set():
            self._wake.wait(delay)
            if self._stop.is_set():
                return
            # Consume the request and wakeup together. A click arriving here must
            # either join this pass or wake the next one, even with Auto off.
            with self._wake_lock:
                manual, self._manual = self._manual, False
                reset, self._manual_reset = self._manual_reset, set()
                self._wake.clear()
            if manual:
                self._job_polls = {job: count for job, count in self._job_polls.items()
                                   if (job[0], "wdgwars") not in reset}
            pending_only = not self.cfg.get("auto_upload", True)
            try:
                retry = self.run_pass(pending_only=pending_only)
                jobs = self._pending_jobs()
                manual_work = self._manual_work()
            except Exception:
                faults.note("Uploads")
                retry, jobs, manual_work = True, set(), set()
                self._ordinary_retry = True
            self.failures = self.failures + 1 if retry and (self._ordinary_retry or
                not self._job_waiting and not self._pass_limited) else 0
            delay = BACKOFF[max(1, min(self.failures, len(BACKOFF))) - 1] if retry else IDLE_CHECK
            self._polling = bool(jobs)
            if jobs and self._job_waiting and not self._ordinary_retry:
                attempt = self._job_polls.get(self._last_polled_job, 0)
                delay = JOB_POLL_BACKOFF[min(attempt, len(JOB_POLL_BACKOFF) - 1)]
            if self._pass_limited and not self._ordinary_retry:
                if not jobs:
                    delay = 1
                elif not self._job_waiting:
                    delay = JOB_POLL_BACKOFF[0]
            self.next_try = self.clock() + delay if jobs or manual_work or retry and self.cfg.get("auto_upload", True) else None

    def _pending_jobs(self):
        """Only accepted WDGWars jobs authorize status checks while automatic uploads are off."""
        if "wdgwars" in self.blocked or not keys.configured(keys.load(self.accounts_path), "wdgwars"):
            return set()
        jobs = set()
        for path in self.logs():
            entry = self.ledger.entry(path.name, "wdgwars")
            job = entry.get("job")
            if not mesh.is_mesh(path) and entry.get("state") not in SETTLED and type(job) is int and job > 0:
                intent = entry.get("manual")
                if isinstance(intent, dict):
                    self._job_polls[(path.name, job)] = max(self._job_polls.get((path.name, job), 0), intent["polls"])
                    if not self.cfg.get("auto_upload", True) and intent["failures"] >= MAX_MANUAL_FAILURES:
                        continue
                jobs.add((path.name, job))
        self._job_polls = {job: count for job, count in self._job_polls.items() if job in jobs}
        if not self.cfg.get("auto_upload", True):
            jobs = {job for job in jobs if self._job_polls.get(job, 0) < JOB_POLL_LIMIT}
        return jobs

    def _manual_allowed(self, path, service, entry):
        intent = entry.get("manual")
        if not isinstance(intent, dict) or entry.get("state") in SETTLED:
            return False
        try:
            stat = path.stat()
        except OSError:
            return False
        if (stat.st_size, stat.st_mtime_ns) != (intent["size"], intent["mtime_ns"]):
            self.ledger.hold_changed(path.name, service, intent["token"])
            return False
        return intent["failures"] < MAX_MANUAL_FAILURES and (
            "job" not in entry or intent["polls"] < JOB_POLL_LIMIT)

    @staticmethod
    def _file_source(path):
        try:
            stat = path.stat()
        except OSError:
            return None
        return dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)

    def _record_progress(self, path, service, outcome, source):
        if not path.exists():
            return False
        changed = source is not None and self._file_source(path) != source
        saved = self.ledger.record(path.name, service, outcome, self.clock(), file_changed=changed)
        return saved and not changed

    def _manual_work(self):
        services = [s for s in keys.ready(keys.load(self.accounts_path)) if s not in self.blocked]
        return {(path.name, service) for path in self.logs() for service in services
                if service in sites(path.name) and self._manual_allowed(path, service, self.ledger.entry(path.name, service))}

    def logs(self):
        """Finished logs with at least one row, and aircraft and mesh files, oldest first. The file still being
        written is left out."""
        before = self.active()
        try:
            files = log_paths(self.logs_dir)
        except OSError:
            return []
        active = {before, self.active()}
        return [path for path in files if path not in active and self._has_rows(path)]

    def _has_rows(self, path):
        if adsb.is_aircraft(path) or mesh.is_mesh(path):
            return True
        if path.name not in self._with_rows and wigle.data_rows(path, limit=1):
            self._with_rows.add(path.name)
        return path.name in self._with_rows

    def _accounts(self):
        stamp = keys.stamp(self.accounts_path)
        accounts = keys.load(self.accounts_path)
        if stamp != self._stamp:
            self._stamp = stamp
            self.blocked.clear()
        return accounts

    def run_pass(self, pending_only=False):
        """Try missing uploads, or only finish previously accepted jobs. True means work remains unconfirmed."""
        with self._pass:
            self._last_polled_job, self._job_waiting, self._ordinary_retry = None, False, False
            self._pass_limited = False
            if not self.ledger.save():
                self._ordinary_retry = True
                return True
            accounts = self._accounts()
            services = [s for s in keys.ready(accounts) if s not in self.blocked]
            pending = self._pending_jobs()
            next_job = min(pending, key=lambda job: (self._job_polls.get(job, 0), job)) if pending else None
            paths = self.logs()
            if next_job is not None:
                paths.sort(key=lambda path: (path.name != next_job[0], path.name))
            if self._resume_path is not None:
                index = next((i for i, path in enumerate(paths) if path.name == self._resume_path), 0)
                paths = paths[index:] + paths[:index]
            self._resume_path = None
            retry = False
            requests = 0
            try:
                for path in paths:
                    waiting = [s for s in services if s in sites(path.name) and not self.ledger.settled(path.name, s)]
                    if not waiting:
                        continue
                    for service in waiting:
                        if self._stop.is_set():
                            return retry
                        extra = {}
                        entry = self.ledger.entry(path.name, service)
                        job_key = (path.name, entry.get("job")) if type(entry.get("job")) is int else None
                        manual_allowed = self._manual_allowed(path, service, entry)
                        if entry.get("manual") and self.ledger.state(path.name, service) in SETTLED:
                            continue
                        if pending_only and not manual_allowed and (service != "wdgwars" or job_key not in pending):
                            continue
                        if pending_only and job_key is not None and service == "wdgwars" and job_key not in pending:
                            continue
                        if requests >= MAX_PASS_REQUESTS:
                            self._pass_limited = True
                            self._resume_path = path.name
                            return True
                        source = self._file_source(path)
                        if source is None:
                            continue
                        if not self.ledger.bind_source(path.name, service, source, self.clock()):
                            if self.ledger.unsaved:
                                self._ordinary_retry = True
                                return True
                            continue
                        entry = self.ledger.entry(path.name, service)
                        source = entry.get("source")
                        # Eligibility checks and concurrent manual actions can dirty
                        # the ledger after the pass began. Never start another request
                        # until that updated authorization/history is durable.
                        if not self.ledger.save():
                            self._ordinary_retry = True
                            return True
                        self.current = (path.name, service)
                        self.current_action = "poll" if service == "wdgwars" and job_key is not None else "submit"
                        if service == "wdgwars" and not mesh.is_mesh(path) and "job" in entry:
                            extra["job"] = entry["job"]
                            if job_key is not None:
                                self._job_polls[job_key] = self._job_polls.get(job_key, 0) + 1
                                self._last_polled_job = job_key
                        if entry.get("job_review") is True and service == "wdgwars" and \
                                job_key is not None and job_key[1] > 0:
                            extra["job_only"] = True
                        elif mesh.is_mesh(path) or adsb.is_aircraft(path):
                            extra.update({"sent": entry.get("sent", 0),
                                     "progress": lambda outcome: self._record_progress(path, service, outcome, source)})
                            if mesh.is_mesh(path) and service == "wardrift":
                                extra["reporter"] = self.reporter
                            extra["counts"] = entry.get("counts")
                        requests += 1
                        outcome = self.sender(service, path, accounts, self.endpoints, **extra)
                        if outcome.state == RETRY and not getattr(outcome, "pending", False):
                            self._ordinary_retry = True
                        if service == "wdgwars":
                            self._job_waiting |= getattr(outcome, "pending", False)
                        if not path.exists():
                            continue
                        intent = entry.get("manual")
                        receipt_options = dict(manual_token=intent["token"],
                            job_polls=self._job_polls.get(job_key, 0)) if isinstance(intent, dict) else {}
                        if source is not None:
                            receipt_options["file_changed"] = self._file_source(path) != source
                        # A concurrent admission/checkpoint save failure cannot erase
                        # the receipt from a request already in flight. Record it in
                        # memory and attempt one durable save before any further send.
                        saved = self.ledger.record(path.name, service, outcome, self.clock(), **receipt_options)
                        self.last[service] = (outcome.state, self.ledger.entry(path.name, service).get("detail", outcome.detail), self.clock())
                        if pending_only and outcome.job is not None and job_key is not None and \
                                self._job_polls.get(job_key, 0) >= JOB_POLL_LIMIT and outcome.state == RETRY:
                            self.last[service] = (RETRY, "WDGWars job still unconfirmed. Press Upload to check again; "
                                                  "the queued file will not be resent", self.clock())
                        if not saved:
                            self._ordinary_retry = True
                            return True
                        if outcome.state == AUTH:
                            self.blocked[service] = True
                            services.remove(service)
                        elif outcome.state == RETRY:
                            retry = True
                            if not getattr(outcome, "pending", False):
                                services.remove(service)
                    if not services:
                        break
            finally:
                self.current = None
                self.current_action = ""
            return retry

    def marks(self, name, accounts=None):
        """Per site: "done", "rejected", "waiting", "" when no key is saved for it, or "none": not a file for it."""
        accounts = accounts or keys.load(self.accounts_path)
        out = {}
        for service in SERVICES:
            state = self.ledger.state(name, service)
            if service not in sites(name) or state == NOTHING:
                out[service] = "none"
            elif state in (DONE, DUPLICATE):
                out[service] = "done"
            elif not keys.configured(accounts, service):
                out[service] = ""
            else:
                out[service] = "rejected" if state == REJECTED else "waiting"
        return out

    def poll_status(self):
        """Refresh display counts unless a receipt is still being saved."""
        return self.status(wait=False)

    def status(self, *, wait=True):
        accounts = keys.load(self.accounts_path)
        files = [path.name for path in self.logs()]
        snapshot = self.ledger.status_entries(files, wait=wait)
        if snapshot is None:
            return None
        records, unsaved = snapshot
        services = {}
        for service in SERVICES:
            entries = [records[name, service] for name in files if service in sites(name)]
            states = [entry.get("state", "") for entry in entries]
            ready = keys.configured(accounts, service)
            state, detail, when = self.last.get(service, ("", "", None))
            services[service] = {
                "name": keys.SERVICE_NAMES[service], "configured": ready, "blocked": service in self.blocked,
                "sent": sum(1 for s in states if s in (DONE, DUPLICATE)),
                "refused": sum(1 for s in states if s == REJECTED),
                "waiting": sum(1 for s in states if s not in SETTLED) if ready else 0,
                "clock_check": ready and any(entry.get("state") == RETRY and entry.get("detail") in _DATE_ERRORS
                                              for entry in entries),
                "last_state": state, "last": detail, "last_time": when}
        waiting = sum(s["waiting"] for s in services.values())
        manual_waiting = manual_paused = 0
        for name in files:
            for service in sites(name):
                entry = records[name, service]
                intent = entry.get("manual")
                if isinstance(intent, dict) and entry.get("state") not in SETTLED:
                    paused = intent["failures"] >= MAX_MANUAL_FAILURES or intent["polls"] >= JOB_POLL_LIMIT or \
                        service in self.blocked or not keys.configured(accounts, service)
                    manual_paused += bool(paused)
                    manual_waiting += not paused
        return {"files": len(files), "services": services, "waiting": waiting, "current": self.current,
                "current_action": self.current_action, "manual_waiting": manual_waiting, "manual_paused": manual_paused,
                "queue_error": self.queue_error if unsaved else "",
                "uploading": self.current is not None,
                "next_try": self.next_try if self.cfg.get("auto_upload", True) or self._polling or manual_waiting else None,
                "auto": bool(self.cfg.get("auto_upload", True)), "keys": len(keys.ready(accounts))}
