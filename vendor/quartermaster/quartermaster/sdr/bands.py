"""The name of what is usually heard on a frequency, so that a number on the screen comes with a word: 121.5 MHz is
the air emergency channel, 462.6 MHz a walkie-talkie. Who may use a frequency differs by country, so some names are
only given where they hold. A name says what a band is set aside for, never who is transmitting there right now."""

# The countries of the settings, by the rules they share. Everything else gets only the names that hold everywhere.
NORTH_AMERICA = frozenset(("US", "CA"))
EUROPE = frozenset(("GB", "DE", "FR", "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "GR", "HU", "IS", "IE",
                    "IT", "LV", "LI", "LT", "LU", "MT", "NL", "NO", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "CH"))
PACIFIC = frozenset(("AU", "NZ"))
EVERYWHERE = None


def but(*countries):
    """Everywhere except in these countries."""
    return ("but", frozenset(countries))


def holds(where, country):
    """Whether a name holds in a country."""
    if where is EVERYWHERE:
        return True
    if isinstance(where, tuple):
        return country not in where[1]
    return country in where


# (from MHz, to MHz, name, the countries it holds in). Where two fit, the narrower one is the name.
BANDS = (
    (26.965, 27.405, "CB radio", EVERYWHERE),
    (28.0, 29.7, "10 m ham radio", EVERYWHERE),
    (50.0, 54.0, "6 m ham radio", NORTH_AMERICA | PACIFIC),
    (50.0, 52.0, "6 m ham radio", EUROPE),
    (54.0, 72.0, "TV broadcast", NORTH_AMERICA),
    (76.0, 88.0, "TV broadcast", NORTH_AMERICA),
    (76.0, 95.0, "FM radio", frozenset(("JP",))),
    (87.5, 108.0, "FM radio", but("JP")),
    (108.0, 117.975, "Air navigation beacons", EVERYWHERE),
    (117.975, 137.0, "Airband", EVERYWHERE),
    (121.45, 121.55, "Air emergency channel", EVERYWHERE),
    (137.0, 138.0, "Weather satellites", EVERYWHERE),
    (144.0, 146.0, "2 m ham radio", EVERYWHERE),
    (146.0, 148.0, "2 m ham radio", NORTH_AMERICA | PACIFIC | frozenset(("MX", "BR", "CN"))),
    (156.0, 157.45, "Marine VHF", EVERYWHERE),
    (160.6, 162.05, "Marine VHF", EVERYWHERE),
    (156.775, 156.825, "Marine channel 16, distress", EVERYWHERE),
    (161.95, 162.05, "Ship positions (AIS)", EVERYWHERE),
    (162.375, 162.575, "Weather radio", NORTH_AMERICA),
    (174.0, 216.0, "TV broadcast", NORTH_AMERICA),
    (174.0, 230.0, "DAB digital radio", EUROPE),
    (222.0, 225.0, "1.25 m ham radio", NORTH_AMERICA),
    (225.0, 400.0, "Military aircraft", NORTH_AMERICA | EUROPE | PACIFIC),
    (314.0, 316.0, "315 MHz remotes and sensors", NORTH_AMERICA | frozenset(("MX", "JP", "TW"))),
    (380.0, 385.0, "Emergency services (TETRA)", EUROPE),
    (390.0, 395.0, "Emergency services (TETRA)", EUROPE),
    (400.15, 406.0, "Weather balloons", EVERYWHERE),
    (406.0, 406.1, "Emergency beacons", EVERYWHERE),
    (420.0, 450.0, "70 cm ham radio", frozenset(("US",))),
    (430.0, 450.0, "70 cm ham radio", frozenset(("CA", "AU"))),
    (430.0, 440.0, "70 cm ham radio", EVERYWHERE),
    (433.05, 434.79, "433 MHz remotes and sensors", but("JP")),
    (446.0, 446.2, "PMR446 walkie-talkies", EUROPE),
    (462.5375, 462.7375, "FRS and GMRS walkie-talkies", NORTH_AMERICA),
    (467.5375, 467.7375, "FRS and GMRS walkie-talkies", NORTH_AMERICA),
    (470.0, 608.0, "TV broadcast", NORTH_AMERICA),
    (470.0, 694.0, "TV broadcast", EUROPE),
    (698.0, 756.0, "Mobile phones", NORTH_AMERICA),
    (776.0, 787.0, "Mobile phones", NORTH_AMERICA),
    (791.0, 862.0, "Mobile phones", EUROPE),
    (824.0, 849.0, "Mobile phones", NORTH_AMERICA),
    (863.0, 870.0, "868 MHz remotes and sensors", EUROPE),
    (869.0, 894.0, "Mobile phones", NORTH_AMERICA),
    (880.0, 915.0, "Mobile phones", EUROPE),
    (925.0, 960.0, "Mobile phones", EUROPE),
    (902.0, 928.0, "915 MHz remotes and sensors", NORTH_AMERICA),
    (915.0, 928.0, "915 MHz remotes and sensors", PACIFIC | frozenset(("BR",))),
    (929.0, 932.0, "Pagers", NORTH_AMERICA),
    (977.0, 979.0, "Aircraft positions (UAT)", frozenset(("US",))),
    (1029.0, 1031.0, "Air traffic radar", EVERYWHERE),
    (1089.0, 1091.0, "Aircraft positions (ADS-B)", EVERYWHERE),
    (1226.0, 1229.2, "GPS (L2)", EVERYWHERE),
    (1240.0, 1300.0, "23 cm ham radio", EVERYWHERE),
    (1525.0, 1559.0, "Inmarsat satellites", EVERYWHERE),
    (1574.0, 1576.8, "GPS (L1)", EVERYWHERE),
    (1616.0, 1626.5, "Iridium satellites", EVERYWHERE),
)


def label(mhz, country=""):
    """What a frequency in MHz is set aside for in that country, or "" where this table has no name for it."""
    try:
        mhz = float(mhz)
    except (TypeError, ValueError):
        return ""
    best, width = "", None
    for low, high, name, where in BANDS:
        if low <= mhz <= high and holds(where, country):
            if width is None or high - low < width:
                best, width = name, high - low
    return best
