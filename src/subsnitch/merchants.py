"""Clean up statement descriptions and recognise well-known subscription merchants.

The table below is bundled with the tool. Cancel links point at each service's
own account or help page. subsnitch never opens them, logs in or cancels anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class Known:
    name: str
    category: str
    pattern: str
    cancel_url: Optional[str] = None
    aggregator: bool = False  # one descriptor shared by many subscriptions and one-off purchases
    bill: bool = False  # a household bill, kept out of the subscription total


MAX_DESC = 400  # no description needs more, and it keeps every pattern below quick on hostile input

# Order matters: the first pattern that matches wins.
KNOWN: List[Known] = [
    # Streaming
    Known("Netflix", "Streaming", r"NETFLIX", "https://www.netflix.com/cancelplan"),
    Known("Hulu", "Streaming", r"\bHULU", "https://secure.hulu.com/account"),
    Known("Disney+", "Streaming", r"DISNEY ?(PLUS|\+)", "https://www.disneyplus.com/account"),
    Known("HBO Max", "Streaming", r"HBO ?MAX|\bHBO\b|HELP\.MAX\.COM|\bMAX\.COM", "https://www.hbomax.com/account"),
    Known("Paramount+", "Streaming", r"PARAMOUNT ?(PLUS|\+)", "https://www.paramountplus.com/account/"),
    Known("Peacock", "Streaming", r"PEACOCK", "https://www.peacocktv.com/account"),
    Known("YouTube TV", "Streaming", r"YOUTUBE ?TV", "https://www.youtube.com/paid_memberships"),
    Known("YouTube Premium", "Streaming", r"YOUTUBE ?PREMIUM", "https://www.youtube.com/paid_memberships"),
    Known("YouTube Music", "Music", r"YOUTUBE ?MUSIC", "https://www.youtube.com/paid_memberships"),
    Known("YouTube", "Streaming", r"YOUTUBE ?MEMBER", "https://www.youtube.com/paid_memberships", aggregator=True),
    Known("Prime Video", "Streaming", r"PRIME ?VIDEO", "https://www.amazon.com/gp/video/settings"),
    Known("Crunchyroll", "Streaming", r"CRUNCHYROLL", "https://www.crunchyroll.com/account/membership"),
    Known("ESPN+", "Streaming", r"ESPN ?(PLUS|\+)", "https://www.espn.com/watch/espnplus"),
    Known("Sling TV", "Streaming", r"\bSLING ?TV|SLING\.COM", "https://www.sling.com/my-account"),
    Known("Fubo", "Streaming", r"\bFUBO", "https://www.fubo.tv/account"),
    Known("Twitch", "Streaming", r"\bTWITCH", "https://www.twitch.tv/subscriptions"),
    # Music and audio
    Known("Spotify", "Music", r"SPOTIFY", "https://www.spotify.com/account/subscription/"),
    Known("Tidal", "Music", r"\bTIDAL\b", "https://account.tidal.com"),
    Known("SiriusXM", "Music", r"SIRIUS ?XM|\bSXM\b", "https://www.siriusxm.com/account"),
    Known("Amazon Music", "Music", r"AMAZON MUSIC|AMZN MUSIC", "https://music.amazon.com/settings"),
    Known("Audible", "Books", r"AUDIBLE", "https://www.audible.com/account/overview"),
    Known("Kindle Unlimited", "Books", r"KINDLE (UNLTD|UNLIMITED)", "https://www.amazon.com/kindle-dbs/ku/ku-central"),
    # Shopping memberships
    Known("Amazon Prime", "Shopping", r"AMAZON PRIME|AMZN PRIME|PRIME MEMBERSHIP", "https://www.amazon.com/mc"),
    Known("Walmart+", "Shopping", r"WALMART ?(PLUS|\+)|WMT PLUS", "https://www.walmart.com/plus"),
    Known("Costco membership", "Shopping", r"COSTCO.*(MEMBER|ANNUAL)"),
    Known("Instacart+", "Food", r"INSTACART.*(PLUS|\+|EXPRESS|SUBSCRIPTION)",
          "https://www.instacart.com/store/account/instacart-plus"),
    Known("DoorDash DashPass", "Food", r"DASHPASS", "https://www.doordash.com/consumer/membership/"),
    Known("Uber One", "Food", r"UBER.*\bONE\b|UBER PASS", "https://www.uber.com/us/en/u/uber-one/"),
    Known("HelloFresh", "Food", r"HELLO ?FRESH", "https://www.hellofresh.com/account-settings"),
    Known("Blue Apron", "Food", r"BLUE ?APRON"),
    Known("Home Chef", "Food", r"HOME ?CHEF"),
    Known("EveryPlate", "Food", r"EVERY ?PLATE"),
    Known("Factor", "Food", r"FACTOR ?(75|MEALS)|FACTOR_"),
    Known("Dinnerly", "Food", r"DINNERLY"),
    Known("Green Chef", "Food", r"GREEN ?CHEF"),
    Known("Chewy", "Shopping", r"CHEWY", "https://www.chewy.com/app/account", aggregator=True),
    # Software and cloud
    Known("Adobe", "Software", r"\bADOBE", "https://account.adobe.com/plans"),
    Known("Microsoft 365", "Software", r"MICROSOFT.*(365|OFFICE)|MSFT ?\*? ?(365|OFFICE)",
          "https://account.microsoft.com/services"),
    Known("Xbox", "Games", r"XBOX|GAME ?PASS", "https://account.microsoft.com/services", aggregator=True),
    Known("Microsoft", "Software", r"\bMICROSOFT\b|\bMSFT\b", "https://account.microsoft.com/services",
          aggregator=True),
    Known("Google One", "Software", r"GOOGLE.*\bONE\b|GOOGLE STORAGE", "https://one.google.com/settings"),
    Known("Dropbox", "Software", r"DROPBOX", "https://www.dropbox.com/account/plan"),
    Known("1Password", "Software", r"1PASSWORD", "https://my.1password.com"),
    Known("Notion", "Software", r"\bNOTION\b", "https://www.notion.so/my-account"),
    Known("Canva", "Software", r"\bCANVA\b", "https://www.canva.com/settings/billing-and-plans"),
    Known("GitHub", "Software", r"\bGITHUB", "https://github.com/settings/billing"),
    Known("ChatGPT", "Software", r"OPENAI|CHATGPT", "https://chatgpt.com/#settings/Subscription"),
    Known("Zoom", "Software", r"\bZOOM\.(US|COM)|\bZOOM VIDEO", "https://zoom.us/billing"),
    Known("Evernote", "Software", r"EVERNOTE", "https://www.evernote.com/Settings.action"),
    Known("Grammarly", "Software", r"GRAMMARLY", "https://account.grammarly.com/subscription"),
    Known("LinkedIn", "Software", r"LINKEDIN", "https://www.linkedin.com/premium/manage", aggregator=True),
    Known("NordVPN", "Software", r"NORD ?VPN|NORDACCOUNT", "https://my.nordaccount.com"),
    Known("ExpressVPN", "Software", r"EXPRESS ?VPN", "https://www.expressvpn.com/subscriptions"),
    Known("Squarespace", "Software", r"SQUARESPACE|\bSQSP\b", "https://www.squarespace.com/account"),
    Known("Duolingo", "Education", r"DUOLINGO", "https://www.duolingo.com/settings/super"),
    Known("Patreon", "Creators", r"PATREON", "https://www.patreon.com/settings/memberships"),
    Known("Discord", "Software", r"DISCORD", "https://support.discord.com", aggregator=True),
    Known("Ancestry", "Other", r"ANCESTRY", "https://www.ancestry.com/account/subscriptions"),
    Known("Tinder", "Dating", r"\bTINDER", "https://account.gotinder.com"),
    # Games
    # A games store sells games as well as memberships, so the name stays the store's
    Known("PlayStation", "Games", r"PLAYSTATION|\bPSN\b|SONY ?NETWORK", "https://www.playstation.com/support/",
          aggregator=True),
    Known("Nintendo", "Games", r"NINTENDO", "https://accounts.nintendo.com", aggregator=True),
    # News
    Known("New York Times", "News", r"NYTIMES|NEW YORK TIMES|\bNYT\b", "https://www.nytimes.com/account"),
    Known("Wall Street Journal", "News", r"\bWSJ\b|WALL ST(REET)? J", "https://customercenter.wsj.com"),
    Known("Washington Post", "News", r"WASHINGTON ?POST|WASHPOST", "https://www.washingtonpost.com/my-account/"),
    Known("Medium", "News", r"\bMEDIUM\.COM|MEDIUM MEMBERSHIP|MEDIUM MONTHLY|MEDIUM ANNUAL",
          "https://medium.com/me/settings/membership"),
    Known("Substack", "News", r"SUBSTACK", "https://substack.com/settings"),
    # Fitness and wellbeing
    Known("Peloton", "Fitness", r"PELOTON", "https://support.onepeloton.com"),
    Known("Planet Fitness", "Fitness", r"PLANET ?FIT|\bPF\b.*CLUB FEES", "https://www.planetfitness.com/my-account"),
    Known("Strava", "Fitness", r"STRAVA", "https://www.strava.com/account"),
    Known("ClassPass", "Fitness", r"CLASSPASS", "https://classpass.com/account"),
    Known("Calm", "Wellbeing", r"\bCALM\b", "https://support.calm.com"),
    Known("Headspace", "Wellbeing", r"HEADSPACE", "https://help.headspace.com"),
    # Catch-all billing descriptors shared by many subscriptions
    Known("Apple (App Store, iCloud, Apple TV+)", "Apple", r"APPLE\.COM/BILL|APPLE ?SERVICES|ITUNES",
          "https://support.apple.com/en-us/118428", aggregator=True),
    Known("Google Play", "Google", r"GOOGLE ?PLAY|^GOOGLE\b", "https://play.google.com/store/account/subscriptions",
          aggregator=True),
    # Household bills (listed, but kept out of the subscription total)
    Known("Verizon", "Bills", r"VERIZON|\bVZW", bill=True),
    Known("AT&T", "Bills", r"\bAT ?& ?T\b|\bATT\b", bill=True),
    Known("T-Mobile", "Bills", r"T-?MOBILE|TMOBILE", bill=True),
    Known("Xfinity", "Bills", r"COMCAST|XFINITY", bill=True),
    Known("Spectrum", "Bills", r"\bSPECTRUM\b", bill=True),
    Known("GEICO", "Bills", r"\bGEICO", bill=True),
    Known("State Farm", "Bills", r"STATE ?FARM", bill=True),
    Known("Progressive", "Bills", r"PROGRESSIVE", bill=True),
]

# Places people simply shop at again and again. A repeat visit here is not a subscription.
EVERYDAY_RE = re.compile(
    r"KROGER|SAFEWAY|TRADER JOE|WHOLE ?FOODS|WHOLEFDS|\bALDI\b|PUBLIX|H-?E-?B\b|WEGMANS|SPROUTS|"
    r"COSTCO|WAL-?MART|WM SUPERCENTER|\bTARGET\b|SAMS ?CLUB|"
    r"\bSHELL\b|CHEVRON|EXXON|MOBIL\b|\bBP\b|\bARCO\b|SUNOCO|MARATHON|SPEEDWAY|7-ELEVEN|CIRCLE K|\bWAWA\b|"
    r"QUIKTRIP|\bQT\b|STARBUCKS|DUNKIN|MCDONALD|CHIPOTLE|\bSUBWAY\b|TACO BELL|WENDY|CHICK-FIL|"
    r"\bCVS\b|WALGREENS|\bUBER\b|\bLYFT\b|AMZN MKTP|AMAZON\.COM|AMAZON MKTPL|AMAZON MARK|"
    r"\bMARKET\b|\bMKT\b|\bMART\b|GROCER|\bFOODS?\b|SUPERMARKET|\bFUEL\b|\bGAS\b|PETROL|\bOIL\b|"
    r"COFFEE|\bCAFE\b|PIZZA|\bGRILL\b|RESTAURANT|\bBAR\b|\bDELI\b|BAKERY|PARKING|LIQUOR|PHARMACY|"
    r"TAQUERIA|\bDINER\b|\bKITCHEN\b|BURGER|SUSHI|\bPUB\b|BREWERY|\bTOLL\b|\bMETER\b"
)

BILL_RE = re.compile(
    r"\bRENT\b|MORTGAGE|\bLOAN\b|INSURANCE|UTILIT|ELECTRIC|\bWATER\b|\bENERGY\b|\bPOWER\b|TUITION|"
    r"DAYCARE|\bHOA\b|PROPERTY|\bTAX\b|\bLEASE\b|WIRELESS|INTERNET|BROADBAND|SEWER|"
    r"\bGAS (CO|COMPANY|SERVICE|LIGHT|UTIL|DISTRIB)|\bGAS ?(&|AND) ?(ELEC|POWER|LIGHT)|NATURAL GAS|\bELEC\b|"
    r"\bPG ?& ?E\b|EDISON|APARTMENT|\bAPTS?\b|REALTY|LANDLORD|\bMGMT\b|PROPERTY MANAGEMENT"
)

_CATEGORY_GUESS: List[Tuple[str, str]] = [
    (r"GYM|FITNESS|YOGA|PILATES|CROSSFIT|CLIMB|\bMMA\b|ATHLETIC", "Fitness"),
    (r"\bVPN\b|SOFTWARE|CLOUD|HOSTING|DOMAIN|\bAPP\b|\.IO\b|\bLABS\b|\bTECH", "Software"),
    (r"TIMES|JOURNAL|\bNEWS|MAGAZINE|\bPOST\b|TRIBUNE|HERALD|GAZETTE", "News"),
    (r"\bTV\b|STREAM|FLIX|VIDEO|CINEMA", "Streaming"),
    (r"MUSIC|RADIO|PODCAST", "Music"),
    (r"STORAGE", "Storage"),
    (r"\bBOX\b|\bCLUB\b|\bCRATE\b", "Memberships"),
    (r"INSURANCE|UTILIT|ELECTRIC|WATER|ENERGY|WIRELESS|INTERNET|\bRENT\b|MORTGAGE", "Bills"),
]

_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND "
    "OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)
_CITIES = {
    "NEW YORK", "LOS ANGELES", "CHICAGO", "HOUSTON", "PHOENIX", "PHILADELPHIA", "SAN ANTONIO", "SAN DIEGO",
    "DALLAS", "SAN JOSE", "AUSTIN", "JACKSONVILLE", "FORT WORTH", "COLUMBUS", "CHARLOTTE", "SAN FRANCISCO",
    "INDIANAPOLIS", "SEATTLE", "DENVER", "WASHINGTON", "BOSTON", "EL PASO", "NASHVILLE", "DETROIT",
    "OKLAHOMA CITY", "PORTLAND", "LAS VEGAS", "MEMPHIS", "LOUISVILLE", "BALTIMORE", "MILWAUKEE", "ALBUQUERQUE",
    "TUCSON", "FRESNO", "SACRAMENTO", "MESA", "KANSAS CITY", "ATLANTA", "OMAHA", "COLORADO SPRINGS", "RALEIGH",
    "MIAMI", "OAKLAND", "MINNEAPOLIS", "TULSA", "CLEVELAND", "WICHITA", "ARLINGTON", "NEW ORLEANS", "TAMPA",
    "HONOLULU", "ANAHEIM", "ST LOUIS", "SAINT LOUIS", "PITTSBURGH", "CINCINNATI", "ORLANDO", "IRVINE", "NEWARK",
    "DURHAM", "PLANO", "BROOKLYN", "QUEENS", "BRONX", "MANHATTAN", "SALT LAKE CITY", "BOISE", "RICHMOND",
    "SAN MATEO", "PALO ALTO", "MOUNTAIN VIEW", "MENLO PARK", "LOS GATOS", "CUPERTINO", "SUNNYVALE", "REDMOND",
    "BELLEVUE", "SANTA MONICA", "PASADENA", "BERKELEY", "CAMBRIDGE", "SOMERVILLE", "JERSEY CITY", "HOBOKEN",
    "SCOTTSDALE", "TEMPE", "MADISON", "ANN ARBOR", "BOULDER", "ROUND ROCK", "SAN RAFAEL", "WILMINGTON",
}

_BANK_PREFIX = re.compile(
    r"^(?:(?:ZELLE PAYMENT TO|ZELLE TO|ZELLE PAYMENT|ZELLE|WIRE TRANSFER TO|WIRE TO|OUTGOING WIRE|DOMESTIC WIRE|WIRE|TRANSFER TO|VENMO PAYMENT TO|VENMO PAYMENT|VENMO|POS|DEBIT CARD|CHECK ?CARD|CARD|PURCHASE|RECURRING|ACH|ELECTRONIC|WITHDRAWAL|PAYMENT TO|"
    r"AUTHORIZED ON|VISA|MASTERCARD|DBT|CRD|DEBIT|PRE-?AUTHORIZED|PMT|ONLINE|EXTERNAL|POINT OF SALE|"
    r"PAYMENT|BILL ?PAY|BILLPAY|SIGNATURE|PIN|INTL|INTERNATIONAL)\s+)+"
)
_LEADING_DATE = re.compile(r"^(?:\d{2}/\d{2}(?:/\d{2,4})?|\d{4})\s+")
_PROCESSOR = re.compile(
    r"^(?:SQ|TST|SP|PY|PP|PAYPAL|IN|FS|DD|CKO|WPY|ZSK|EB|BT|GUMROAD|PADDLE\.NET|FSPRG|CCI|SQU|GOOGLE)\s*\*\s*"
)
_PHONE = re.compile(r"^(?:\+?1[-.]?)?\(?\d{3}\)?[-.]?\d{3}[-.]?\d{4}$|^\d{3}-\d{4}$|^\d{3}-\d{7}$")


def _is_noise_token(tok: str, first: bool) -> bool:
    if _PHONE.match(tok):
        return True
    if tok.startswith("#") and len(tok) > 1:
        return True
    digits = sum(c.isdigit() for c in tok)
    letters = sum(c.isalpha() for c in tok)
    if first:
        return False
    if "/" in tok or tok.startswith(("HELP.", "WWW.", "HTTP")):
        return True
    if digits and not letters:
        return True
    if digits >= 4:
        return True
    if digits >= 2 and letters and len(tok) >= 6 and "." not in tok:
        return True
    if re.fullmatch(r"X{2,}\d*", tok):
        return True
    return False


def _strip_place(tokens: List[str]) -> List[str]:
    if len(tokens) >= 2 and tokens[-1] in _STATES:
        tokens = tokens[:-1]
        for n in (3, 2, 1):
            if len(tokens) > n and " ".join(tokens[-n:]) in _CITIES:
                return tokens[:-n]
        return tokens
    for n in (3, 2):
        if len(tokens) > n and " ".join(tokens[-n:]) in _CITIES:
            return tokens[:-n]
    return tokens


@lru_cache(maxsize=20000)
def normalize(raw: str) -> str:
    """'SQ *BLUE BOTTLE COFFEE #114 Oakland CA' -> 'BLUE BOTTLE COFFEE'."""
    s = (raw or "")[:MAX_DESC].upper().strip()
    if not s:
        return "UNKNOWN"
    # Many banks pad the city and state into fixed-width columns.
    segments = [seg for seg in re.split(r"\s{2,}", s) if seg]
    if len(segments) > 1:
        head, tail = segments[0], segments[1:]
        while tail and (tail[-1] in _STATES or tail[-1] in _CITIES or _PHONE.match(tail[-1])
                        or re.fullmatch(r"[\d ]+", tail[-1])):
            dropped = tail.pop()
            if dropped in _STATES and tail and re.fullmatch(r"[A-Z .'-]{3,24}", tail[-1]) and len(head) >= 4:
                tail.pop()
        s = " ".join([head] + tail)
    s = _BANK_PREFIX.sub("", s)
    s = _LEADING_DATE.sub("", s)
    s = _BANK_PREFIX.sub("", s)
    s = _PROCESSOR.sub("", s)
    s = s.replace("*", " ")
    s = re.sub(r"\s+", " ", s).strip()
    tokens = s.split(" ")
    kept = [t for i, t in enumerate(tokens) if not _is_noise_token(t.strip(",;:"), i == 0)]
    kept = _strip_place(kept)
    kept = [t for i, t in enumerate(kept) if not _is_noise_token(t.strip(",;:"), i == 0)]
    out = " ".join(kept).strip(" -,.;:#")
    out = re.sub(r"\s+#?\d+$", "", out).strip()
    return out or s or "UNKNOWN"


@lru_cache(maxsize=20000)
def lookup(raw: str) -> Optional[Known]:
    """Find the bundled entry for a statement description, if there is one."""
    text = (raw or "")[:MAX_DESC].upper()
    norm = normalize(raw)
    for k in _compiled():
        if k[0].search(norm) or k[0].search(text):
            return k[1]
    return None


@lru_cache(maxsize=1)
def _compiled():
    return [(re.compile(k.pattern), k) for k in KNOWN]


def is_everyday(raw: str) -> bool:
    """A shop, restaurant or petrol station. 'PACIFIC GAS & ELEC' is a utility, not a petrol station."""
    norm, text = normalize(raw), (raw or "")[:MAX_DESC].upper()
    if BILL_RE.search(norm) or BILL_RE.search(text):
        return False
    return bool(EVERYDAY_RE.search(norm) or EVERYDAY_RE.search(text))


def is_bill_name(text: str) -> bool:
    return bool(BILL_RE.search(text.upper()))


def guess_category(norm: str) -> str:
    for pattern, cat in _CATEGORY_GUESS:
        if re.search(pattern, norm):
            return cat
    return "Other"


_SMALL = {"AND", "OF", "THE", "FOR", "AT", "BY"}


def pretty(norm: str) -> str:
    """Title-case a normalised description for display."""
    words = []
    for i, w in enumerate(norm.split()):
        if "." in w and re.search(r"\.(COM|NET|ORG|IO|CO|TV|APP|US)\b", w):
            words.append(w.lower())
        elif len(w) <= 3 and w.isalpha() and w not in _SMALL and not re.search(r"[AEIOUY]", w):
            words.append(w)
        elif w in _SMALL and i:
            words.append(w.lower())
        else:
            words.append(w.capitalize())
    return " ".join(words)
