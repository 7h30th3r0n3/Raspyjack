"""Explicit display labels for Recon; stored classifier records stay unchanged."""

from quartermaster.alerts import tones
from quartermaster.system.language import message as ui_message
from quartermaster.ui.status_text import status_message

CATEGORY_LABELS = {
    'flock': ui_message("Flock camera"),
    'axon': ui_message("Axon body camera"),
    'glasses': ui_message("Meta glasses"),
    'skimmer': ui_message("Card skimmer"),
    'raven': ui_message("Raven sensor"),
    'airtag': ui_message("AirTag"),
    'drone': ui_message("Drone"),
    'alpr': ui_message("ALPR"),
    'camera': ui_message("Camera"),
    'samsung_tag': ui_message("Samsung tag"),
    'google_tag': ui_message("Google tag"),
    'tile': ui_message("Tile"),
    'ring': ui_message("Ring camera"),
    'ibeacon': ui_message("Proximity beacon"),
    'hacker': ui_message("Hacker hardware"),
    'listener': ui_message("Smart speaker"),
    'adult': ui_message("ADULT DEVICE"),
    'karr': ui_message("KARR car alarm"),
    'deauth': ui_message("Deauth flood"),
    'eviltwin': ui_message("Evil twin AP"),
    'lorawan': ui_message("LoRaWAN network"),
    'mine': ui_message("My alert"),
}

CATEGORY_SHORT = {
    'flock': ui_message("FLOCK"),
    'axon': ui_message("AXON"),
    'glasses': ui_message("GLASSES"),
    'skimmer': ui_message("SKIMMER"),
    'raven': ui_message("RAVEN"),
    'airtag': ui_message("AIRTAG"),
    'drone': ui_message("DRONE"),
    'alpr': ui_message("ALPR"),
    'camera': ui_message("CAMERA"),
    'samsung_tag': ui_message("SMARTTAG"),
    'google_tag': ui_message("FIND HUB"),
    'tile': ui_message("TILE"),
    'ring': ui_message("RING"),
    'ibeacon': ui_message("IBEACON"),
    'hacker': ui_message("HACKER"),
    'listener': ui_message("SPEAKER"),
    'adult': ui_message("ADULT"),
    'karr': ui_message("KARR"),
    'deauth': ui_message("DEAUTH"),
    'eviltwin': ui_message("EVIL TWIN"),
    'lorawan': ui_message("LORAWAN"),
    'mine': ui_message("MY ALERT"),
}

CATEGORY_NAMES = {
    'flock': ui_message("Flock cameras"),
    'axon': ui_message("Axon body cams"),
    'glasses': ui_message("Meta glasses"),
    'skimmer': ui_message("Card skimmers"),
    'raven': ui_message("Raven sensors"),
    'airtag': ui_message("AirTags"),
    'drone': ui_message("Drones"),
    'alpr': ui_message("ALPR cameras"),
    'camera': ui_message("Cameras"),
    'samsung_tag': ui_message("Samsung tags"),
    'google_tag': ui_message("Google tags"),
    'tile': ui_message("Tile trackers"),
    'ring': ui_message("Ring cameras"),
    'deauth': ui_message("Deauth floods"),
    'eviltwin': ui_message("Evil twin APs"),
    'ibeacon': ui_message("Proximity beacons"),
    'hacker': ui_message("Hacker hardware"),
    'lorawan': ui_message("LoRaWAN networks"),
    'mine': ui_message("My alerts"),
    'listener': ui_message("Smart speakers"),
    'adult': ui_message("Adult devices"),
    'karr': ui_message("KARR car alarms"),
}

FLOOD_NAMES = {
    'flock': ui_message("Flock cameras"),
    'axon': ui_message("Axon body cams"),
    'glasses': ui_message("Meta glasses"),
    'skimmer': ui_message("card skimmers"),
    'raven': ui_message("Raven sensors"),
    'airtag': ui_message("AirTags"),
    'drone': ui_message("drones"),
    'alpr': ui_message("ALPR cameras"),
    'camera': ui_message("cameras"),
    'samsung_tag': ui_message("Samsung tags"),
    'google_tag': ui_message("Google tags"),
    'tile': ui_message("Tile trackers"),
    'ring': ui_message("Ring cameras"),
    'deauth': ui_message("deauth floods"),
    'eviltwin': ui_message("evil twin APs"),
    'ibeacon': ui_message("proximity beacons"),
    'hacker': ui_message("hacker devices"),
    'lorawan': ui_message("LoRaWAN networks"),
    'mine': ui_message("watched devices"),
    'listener': ui_message("smart speakers"),
    'adult': ui_message("adult devices"),
    'karr': ui_message("KARR car alarms"),
}

CONFIDENCE_NAMES = {
    0: ui_message("Unclassified"),
    1: ui_message("Weak indicator"),
    2: ui_message("Medium evidence"),
    3: ui_message("Strong signature"),
}

CONFIDENCE_SHORT = {
    0: ui_message("Unclassified"),
    1: ui_message("Weak"),
    2: ui_message("Medium"),
    3: ui_message("Strong"),
}

EVIDENCE = (
    ui_message("802.11 frame"),
    ui_message("Disconnect burst: %d frames to everyone in 3 s from several senders, ch %s"),
    ui_message("Disconnect burst: %d frames to everyone in 3 s from several senders"),
    ui_message("Disconnect burst: %d frames in 3 s from %s; %d to everyone, ch %s"),
    ui_message("Disconnect burst: %d frames in 3 s from %s; %d to everyone"),
    ui_message("Same access point %s on channels %s and %s within %d s"),
    ui_message("Same access point %s both open and protected within %d s"),
    ui_message("Same name open on %s and protected on %s; different makers"),
    ui_message("LoRaWAN address prefix of NetID %s; the likeliest of several operators"),
    ui_message("%s OUI; product/activity unverified"),
    ui_message("%s OUI; speaker with microphones, activity unverified"),
    ui_message("%s company ID; a camera of that maker, activity unknown"),
    ui_message("%s camera-vendor identifier; model/recording unknown"),
    ui_message("%s shared OUI; research address match, product unknown"),
    ui_message("%s toy service; heard, never contacted"),
    ui_message("%s; product unverified"),
    ui_message("AXEOFF UUID/address match; custom UUID or random address"),
    ui_message("AirTag advertised name only"),
    ui_message("Apple Hey Siri advert (HomePod class); spoofable"),
    ui_message("Apple advert of an AirTag's size; may be another Find My accessory"),
    ui_message("Apple pairing advert with AirTag model 0x0055; unpaired or reset AirTag"),
    ui_message("Axon / AB2 / AB3 / AB4 advertised name match"),
    ui_message("Axon body camera hotspot name; spoofable"),
    ui_message("Axon name match; arbitrary names are unverified"),
    ui_message("Axon public/source OUI 00:25:DF; model/recording unknown"),
    ui_message("Axon/TASER CID 034D + assigned service; model/recording unknown"),
    ui_message("Axon/TASER company or member service ID; model/recording unknown"),
    ui_message("Axon/TASER manufacturer CID 034D; model/recording unknown"),
    ui_message("Axon/TASER service FC81/FE6B/FE6C; model/recording unknown"),
    ui_message("BWCDEVICE body-camera payload marker; recording unknown"),
    ui_message("BWCDEVICE body-camera payload marker; spoofable, recording unknown"),
    ui_message("Biscuit name + service; Pro/Ultra model unverified"),
    ui_message("Biscuit name; Pro/Ultra model unverified"),
    ui_message("BodyWorn body camera name; spoofable"),
    ui_message("Chipolo identifier; network/model/owner unverified"),
    ui_message("DULT tracker service; owner unknown"),
    ui_message("Dahua OUI; product/activity unverified; a wider block of the maker"),
    ui_message("Dahua OUI; product/activity unverified; registered to the maker"),
    ui_message("Dragon fox training beacon; unauthenticated, not a threat"),
    ui_message("Each one is still listed and logged"),
    ui_message("FEAA shared with Eddystone beacons; Find Hub tracker unverified"),
    ui_message("FFFA service; no valid aircraft Remote ID decoded"),
    ui_message("Find Hub 40/41 frame and valid EID length; owner unknown"),
    ui_message("Find My near-owner frame; AirTag or Find My accessory with its owner"),
    ui_message("Find My protocol; may be AirTag or another accessory"),
    ui_message("Flipper Zero service 3081-3083; activity unverified"),
    ui_message("Flipper name only; spoofable"),
    ui_message("Flipper name; names can be changed"),
    ui_message("Flock accessory 128-bit service; camera presence unverified"),
    ui_message("Flock battery name; spoofable, camera unverified"),
    ui_message("Flock battery serial name on a static address; no other maker ID"),
    ui_message("Flock camera network name; spoofable"),
    ui_message("Flock prefix + wildcard probe IE fingerprint (flock-you); spoofable"),
    ui_message("Flock research OUI + wildcard probe IE fingerprint; spoofable"),
    ui_message("Flock research OUI; shared chip vendor possible"),
    ui_message("Flock research name; accessory/camera unverified"),
    ui_message("Flock-XXXXXX setup network named after its own address; spoofable"),
    ui_message("Flock/battery name match; arbitrary names are unverified"),
    ui_message("Glasses-vendor identifier; model/recording unverified"),
    ui_message("Google speaker setup hotspot; spoofable"),
    ui_message("HeyCyan camera glasses service; recording unknown"),
    ui_message("Hopping wildcard prober from a Flock prefix: probes on several channels within seconds, as Flock cameras do; spoofable"),
    ui_message("KARR Security module name; a dealer-fitted car alarm, spoofable"),
    ui_message("Kiiroo name + its service; spoofable"),
    ui_message("LoRaWAN address prefix of NetID %s"),
    ui_message("Local address research pattern; no vendor or camera identity"),
    ui_message("Local pentest address pattern; easily changed or spoofed"),
    ui_message("LoveSpouse toy command from its app or a radio tool; heard, never contacted"),
    ui_message("Lovense maker data; spoofable"),
    ui_message("Lovense-style name + serial service; spoofable"),
    ui_message("Lovense-type toy service; heard, never contacted"),
    ui_message("Luxottica company only; product unverified"),
    ui_message("Marauder OUI heuristic; Pager model unverified"),
    ui_message("Meta service only; glasses/recording not established"),
    ui_message("Meta/Luxottica + Meta service composite; recording unknown"),
    ui_message("My alerts: %s"),
    ui_message("Over %d new devices in %d s; this kind is muted for %d min"),
    ui_message("P2P camera hotspot name pattern; spoofable"),
    ui_message("Parrot / Parrot Sa; product unverified; a wider block of the maker"),
    ui_message("Pwnagotchi peer name + counter fields; spoofable"),
    ui_message("Raven name; service not observed"),
    ui_message("Ring-like name; spoofable"),
    ui_message("Rokid glasses OUI; model/recording unverified"),
    ui_message("Same name open on %s and protected on %s"),
    ui_message("Samsara fleet OUI; gateway or camera, product unverified"),
    ui_message("Samsung FD5A service; owner and model unknown"),
    ui_message("Satisfyer name + its chip maker ID; spoofable"),
    ui_message("Second-hand: a frame addressed to a Flock-prefix device; shared vendor possible"),
    ui_message("Shared radio vendor OUI; shared/research match, product unverified"),
    ui_message("SmartTag advertised name only"),
    ui_message("Snap company + FE45 service; model/recording unknown"),
    ui_message("Sonos company or service ID; speaker with microphones"),
    ui_message("SquachWatch Axon address match; shared radio vendor"),
    ui_message("Svakom maker data; spoofable"),
    ui_message("Tile-assigned service; owner unknown"),
    ui_message("Vuzix OUI; model/recording unverified"),
    ui_message("WatchGuard / Digital Ally vendor; body-camera model/recording unknown"),
    ui_message("WiFi Pineapple's own network name; spoofable"),
    ui_message("Wildcard probe from a Flock prefix; IE fingerprint not matched"),
    ui_message("Xuntong company + Flock battery name"),
    ui_message("Xuntong company ID of a Flock battery; camera unverified"),
    ui_message("Xuntong module company; camera or battery unverified"),
    ui_message("adult toy name; spoofable"),
    ui_message("advertised Flock name"),
    ui_message("advertised glasses name"),
    ui_message("advertised name only"),
    ui_message("advertised name; model unverified"),
    ui_message("advertised name; spoofable"),
    ui_message("camera-like advertised name"),
    ui_message("dashcam or camera setup hotspot name; spoofable"),
    ui_message("deauther-style name; hardware unverified"),
    ui_message("decoded Remote ID broadcast; position and identity self-reported"),
    ui_message("detector dashboard, not a camera"),
    ui_message("exact Raven research service; spoofable, field validation pending"),
    ui_message("generic serial module; skimming not established"),
    ui_message("iBeacon format; common benign proximity beacon"),
    ui_message("no specific signature"),
    ui_message("no Axon signature"),
    ui_message("probe request does not identify the advertised AP"),
    ui_message("pwned SSID/name prefix; hardware unverified"),
    ui_message("serial service; common benign module, not proof of a skimmer"),
)

ERRORS = (
    ui_message("Bluetooth scan failed. Trying again."),
    ui_message("Recon log write failed"),
    ui_message("Storage is almost full: Recon log paused"),
)


def evidence_text(value):
    """Translate known classifier wording only, never the original record."""
    if isinstance(value, str) and value.startswith("My alerts: "):
        pattern, separator, extra = value[11:].partition("; ")
        if separator:
            marked = status_message(extra, EVIDENCE)
            if marked is not extra:
                return ui_message("My alerts: %s; %s") % (pattern, marked)
    if isinstance(value, str) and value.startswith("Same name open on "):
        # A locally detected access-point clash may be appended once or twice.
        parts = value.split("; Same access point ", 2)
        if len(parts) > 1:
            from quartermaster.system.language import join_messages
            return join_messages("; ", [status_message(parts[0], EVIDENCE)] + [
                status_message("Same access point " + part, EVIDENCE) for part in parts[1:]])
    return status_message(value, EVIDENCE)


def recon_error(value):
    return status_message(value, ERRORS)


def category_label(category, fallback=""):
    return CATEGORY_LABELS.get(category, fallback)


def category_name(category, fallback=""):
    return CATEGORY_NAMES.get(category, fallback)


def category_short(category):
    return CATEGORY_SHORT.get(category, "?")


def confidence_name(confidence):
    return CONFIDENCE_NAMES.get(confidence, "")


def confidence_short(confidence):
    return CONFIDENCE_SHORT.get(confidence, "")


def flood_title(shown):
    """Flood headings are generated by the app; ordinary device names are not."""
    value = shown.get("name", "")
    if not shown.get("flood"):
        if shown.get("source") == "scan" and shown.get("incident") == "deauth" and value == "Disconnect flood":
            return ui_message("Disconnect flood")
        return value
    category = shown.get("category")
    name = FLOOD_NAMES.get(category)
    if name is None:
        return value
    for template in (ui_message("Flood: %d new %s"), ui_message("%d %s in 1 min")):
        marked = status_message(value, (template,))
        if marked is not value and marked.values[1] == name:
            return template % (marked.values[0], name)
    return value

TONE_NAMES = {
    'silent': ui_message("Silent"),
    'beep': ui_message("Recon beep"),
    'battery': ui_message("Low battery"),
    'space': ui_message("Storage low"),
    'write_error': ui_message("Log write failed"),
    'gps_lost': ui_message("GPS fix lost"),
    'gps_restored': ui_message("GPS fix restored"),
    'siren': ui_message("Siren"),
    'yelp': ui_message("Yelp"),
    'chirp': ui_message("Chirp"),
    'caw': ui_message("Crow caw"),
    'shutter': ui_message("Shutter"),
    'ping': ui_message("Ping"),
    'blip': ui_message("Blip"),
    'scream': ui_message("Scream"),
    'hilo': ui_message("Hi-lo"),
    'sonar': ui_message("Sonar"),
    'laser': ui_message("Laser"),
    'owl': ui_message("Owl hoot"),
    'horn': ui_message("Ship horn"),
    'whistle': ui_message("Wolf whistle"),
    'oolala': ui_message("Oo la la"),
    'powerup': ui_message("Power up"),
    'arcade': ui_message("Arcade alarm"),
    'sprinter': ui_message("Pixel sprint"),
    'boost': ui_message("Bit boost"),
    'beacon': ui_message("Beacon fanfare"),
    'wrist': ui_message("Wrist call"),
    'yesohmy': ui_message("Yes! Oh my God!"),
}


def tone_name(tone):
    return TONE_NAMES.get(tone) or tones.name(tone)
