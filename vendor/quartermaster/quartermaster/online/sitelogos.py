"""The logo of each wardriving site, for the Stats screens.

Wardrift's logo ships with Quartermaster, as it does with Quartermaster Desktop. The others are read from each site
itself the way the desktop app finds them: the largest icon its home page or its web manifest names, or its favicon.
A drawing (SVG) is left out, because this screen shows pictures only. A logo that was read is kept on the device and
read again after two weeks. A picture named after the site in the shipped folder always wins, and until a site has a
picture the screens draw a lettered badge.
"""

import io
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.parse

from PIL import IcoImagePlugin, Image, WebPImagePlugin

from quartermaster.online import uploads
from quartermaster.system import faults

HOMES = {"wigle": "https://wigle.net/", "wdgwars": "https://wdgwars.pl/", "wardrift": "https://wardrift.net/"}
SHIPPED = Path(__file__).resolve().parents[1] / "assets" / "logos"
KINDS = (".png", ".jpg", ".webp", ".gif", ".ico")
# Pillow knows the first four kinds from the start. The other two are loaded here, by name, so that the first
# picture does not load every kind Pillow has while a frame waits.
FORMATS = ("PNG", "JPEG", "GIF", "BMP", IcoImagePlugin.IcoImageFile.format, WebPImagePlugin.WebPImageFile.format)
SIDE = 96
MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 2048 * 2048
# An icon file is unpacked as soon as it is opened, so Pillow itself has to turn away a frame that is far too large.
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
SMALLEST = 12
WIDEST = 3
KEEP = 14 * 86400
RETRY = 3600
TIMEOUT = 20
MOST = 8
SAFE = ("https://",)
ACCEPT = "image/webp,image/png,image/*,text/html,application/json;q=0.9,*/*;q=0.8"
LINK = re.compile(r"<link\b[^>]*>", re.I)
PICTURE = re.compile(r"<img\b[^>]*>", re.I)
SIZE = re.compile(r"\b(\d{1,5})x\d")
# A picture counts as one that can be seen when this share of it is darker than this on white.
SEEN_SHARE, SEEN_BELOW = 0.02, 230


def _tags(kind, html):
    """The tags of one kind in the start of a page. Only up to the last tag that ends: a page cut inside a tag
    would be searched again from every tag before it."""
    cut = html[:200000]
    return kind.findall(cut[:cut.rfind(">") + 1])


def _size(text):
    """The first number of a sizes value such as 192x192, or 0."""
    found = SIZE.search(text)
    return int(found.group(1)) if found else 0


def _attr(tag, name):
    from html import unescape
    m = re.search(r'(?<![\w-])%s\s*=\s*("([^"]*)"|\'([^\']*)\'|([^\s>]+))' % name, tag, re.I)
    return unescape(m.group(2) or m.group(3) or m.group(4) or "").strip() if m else ""


def _safe(links):
    return [u for u in dict.fromkeys(links) if u.startswith(SAFE)]


def _join(base, address):
    """The full address of a link on a page, or "" for one that is not an address."""
    try:
        return urllib.parse.quote(urllib.parse.urljoin(base, address), safe="%/:=&?~#+!$,;'@()*[]")
    except ValueError:
        return ""


def _path(address):
    try:
        return urllib.parse.urlsplit(address)
    except ValueError:
        return urllib.parse.urlsplit("")


def _drawing(address, kind=""):
    return "svg" in kind.lower() or _path(address).path.lower().endswith(".svg")


def icon_links(html, base):
    """The icons a home page names, best first: large touch icons, then any icon, then /favicon.ico."""
    found = []
    for tag in _tags(LINK, html):
        rel = _attr(tag, "rel").lower()
        href = _join(base, _attr(tag, "href")) if _attr(tag, "href") else ""
        if not href or "icon" not in rel or "mask" in rel or _drawing(href, _attr(tag, "type")):
            continue
        found.append(((2 if "apple-touch" in rel else 1, _size(_attr(tag, "sizes"))), href))
    links = [url for _, url in sorted(found, key=lambda f: f[0], reverse=True)]
    links.append(_join(base, "/favicon.ico"))
    return _safe(links)


def manifest_link(html, base):
    for tag in _tags(LINK, html):
        if _attr(tag, "rel").lower() == "manifest" and _attr(tag, "href"):
            return _join(base, _attr(tag, "href"))
    return ""


def manifest_icons(text, base):
    """The icons a web manifest lists, largest first: these are usually the sharpest copy of a site's logo."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return []
    found = []
    for icon in (data.get("icons") if isinstance(data, dict) and isinstance(data.get("icons"), list) else [])[:40]:
        if not isinstance(icon, dict) or not isinstance(icon.get("src"), str):
            continue
        src = _join(base, icon["src"].strip())
        if "monochrome" in str(icon.get("purpose", "")) or _drawing(src, str(icon.get("type", ""))):
            continue
        found.append((_size(str(icon.get("sizes", ""))), src))
    return _safe([url for _, url in sorted(found, key=lambda f: f[0], reverse=True)])


def page_logos(html, base):
    """Pictures on the home page itself whose address says logo, from the site's own address only: the last thing
    tried, for a site that names no icon a screen can show."""
    home = _path(base).netloc
    found = []
    for tag in _tags(PICTURE, html):
        url = _join(base, _attr(tag, "src"))
        parts = _path(url)
        if parts.netloc == home and "logo" in parts.path.lower() and not _drawing(url):
            found.append(url)
    return _safe(found)[:3]


def candidates(page, root, get):
    """Where a site's logo may be, in the order Quartermaster Desktop tries them, then the pictures of the page. The
    first MOST of them are tried."""
    links = icon_links(page, root)
    manifest = manifest_link(page, root)
    if manifest and _safe([manifest]):
        try:
            data = get(manifest)
            listed = manifest_icons(data.decode("utf-8", "replace"), getattr(data, "address", "") or manifest)
        except Exception:
            listed = []
        links = _safe(listed[:1] + links + listed[1:])
    return _safe(links + page_logos(page, root))[:MOST]


def decode(data):
    """The bytes as a picture no larger than SIDE, or None when they are not a picture this device can show: not a
    picture at all, far too large, a dot, or a strip of words too wide to read on a small badge."""
    if not data or len(data) > MAX_BYTES:
        return None
    try:
        Image.preinit()
        with Image.open(io.BytesIO(data), formats=[name for name in FORMATS if name in Image.OPEN]) as source:
            short, long = sorted(source.size)
            if source.width * source.height > MAX_PIXELS or short < SMALLEST or long > WIDEST * short:
                return None
            picture = source.convert("RGBA")
    except Exception:
        return None
    picture.thumbnail((SIDE, SIDE), Image.Resampling.LANCZOS)
    return picture if _shows(picture) else None


def _shows(picture):
    """Whether a picture can be seen on the white plate the screens put it on. A clear one, or a white mark on a
    clear ground, would show as an empty square."""
    on_white = Image.alpha_composite(Image.new("RGBA", picture.size, "white"), picture).convert("L")
    return sum(on_white.histogram()[:SEEN_BELOW]) >= SEEN_SHARE * picture.width * picture.height


class Read(bytes):
    """What an address answered, with the address it came from in the end."""
    address = ""


def get(url):
    """One page or picture, asked as a browser (some sites turn other callers away) and following redirects (a
    favicon often moves to another address), but never to an address that is not secure. Nothing unless it ends
    with a plain answer."""
    import urllib.request

    class Secure(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, ask, answer, code, message, headers, address):
            return super().redirect_request(ask, answer, code, message, headers, address) if _safe([address]) else None

    ask = urllib.request.Request(url, headers={"User-Agent": uploads.BROWSER_AGENT, "Accept": ACCEPT})
    with urllib.request.build_opener(Secure).open(ask, timeout=TIMEOUT) as answer:
        if answer.status != 200 or not _safe([answer.geturl()]):
            return b""
        data = Read(answer.read(MAX_BYTES + 1))
        data.address = answer.geturl()
        return data


class Logos:
    """A picture per site. picture() answers at once from what is on the device. want() reads the missing ones of
    the sites it is given in the background and calls on_change when a new picture is ready. folder None never
    reads a site. go() says whether a site may be asked now: once it says no, a read that is on its way asks
    nothing more."""

    def __init__(self, folder=None, homes=None, get=get, clock=time.time, mono=time.monotonic, shipped=SHIPPED):
        self.folder = Path(folder) if folder else None
        self.shipped = Path(shipped) if shipped else None
        self.homes = dict(HOMES, **(homes or {}))
        self.get, self.clock, self.mono = get, clock, mono
        self.on_change = lambda: None
        self.go = lambda: True
        self._lock = threading.Lock()
        self._pictures, self._failed = {}, {}
        self._busy, self._later = False, set()

    def _shipped(self, service):
        for kind in KINDS if self.shipped else ():
            path = self.shipped / (service + kind)
            if path.is_file():
                return path
        return None

    def _kept(self, service):
        return self.folder / (service + ".png") if self.folder else None

    def picture(self, service):
        """The site's logo, or None while there is none."""
        with self._lock:
            if service in self._pictures:
                return self._pictures[service]
        picture = None
        for path in (self._shipped(service), self._kept(service)):
            try:
                picture = decode(path.read_bytes()) if path is not None else None
            except OSError:
                picture = None
            if picture is not None:
                break
        with self._lock:
            return self._pictures.setdefault(service, picture)

    def missing(self, sites=None):
        """The sites whose logo should be read now: none shipped, none kept or the kept one old, and no failed try
        in the last hour. Of these sites only, when some are given."""
        wanted = []
        for service in self.homes if self.folder else ():
            if sites is not None and service not in sites or self._shipped(service) is not None:
                continue
            if self.mono() - self._failed.get(service, -RETRY) < RETRY:
                continue
            try:
                age = self.clock() - self._kept(service).stat().st_mtime
            except OSError:
                age = None
            if age is None or not 0 <= age < KEEP or self._pictures.get(service, True) is None:
                wanted.append(service)
        return wanted

    def want(self, sites=None):
        """Read the missing logos on one background thread: of these sites, or of every site. Returns the sites it
        reads now. While a read is on its way nothing new starts, and these sites are looked at when it ends."""
        sites = set(self.homes if sites is None else sites)
        with self._lock:
            if self._busy:
                self._later |= sites
                return []
            wanted = self.missing(sites)
            if not wanted:
                return []
            self._busy = True
        threading.Thread(target=self._run, args=(wanted,), daemon=True, name="stats-logos").start()
        return wanted

    def _run(self, wanted):
        changed = False
        try:
            for service in wanted:
                try:
                    picture = self.find(service)
                except Exception:
                    faults.note("Logo of %s" % service)
                    picture = None
                if picture is None and not self.go():
                    break
                if picture is None or not self._keep(service, picture):
                    self._failed[service] = self.mono()
                    continue
                with self._lock:
                    self._pictures[service] = picture
                changed = True
        finally:
            with self._lock:
                self._busy = False
                later, self._later = self._later, set()
        if changed:
            self.on_change()
        if later and self.go():
            self.want(later)

    def _ask(self, url):
        return self.get(url) if self.go() else b""

    def find(self, service):
        """The first picture among the places a site's logo may be, or None."""
        root = self.homes[service]
        try:
            data = self._ask(root)
            root = getattr(data, "address", "") or root
            page = data.decode("utf-8", "replace")
        except Exception:
            page = ""
        for url in candidates(page, root, self._ask):
            try:
                picture = decode(self._ask(url))
            except Exception:
                picture = None
            if picture is not None:
                return picture
        return None

    def _keep(self, service, picture):
        path = self._kept(service)
        tmp = path.with_name("." + path.name)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as out:
                picture.save(out, "PNG")
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        return True
