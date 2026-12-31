"""Field-aware Canada eligibility classification.

Structured ``location_raw`` is primary evidence. Description text may only
confirm hiring eligibility via explicit phrases — never via incidental office
mentions or English words that collide with province abbreviations (e.g. ``on``).
"""

from __future__ import annotations

import re
from typing import Any

# Full province names (case-insensitive) — safe in location fields.
_PROVINCE_NAMES: dict[str, str] = {
    "ontario": "Ontario",
    "quebec": "Quebec",
    "québec": "Quebec",
    "british columbia": "British Columbia",
    "alberta": "Alberta",
    "manitoba": "Manitoba",
    "saskatchewan": "Saskatchewan",
    "nova scotia": "Nova Scotia",
    "new brunswick": "New Brunswick",
    "newfoundland": "Newfoundland and Labrador",
    "newfoundland and labrador": "Newfoundland and Labrador",
    "prince edward island": "Prince Edward Island",
    "yukon": "Yukon",
    "northwest territories": "Northwest Territories",
    "nunavut": "Nunavut",
}

# Two-letter codes — ONLY matched with geographic context / uppercase in location.
_PROVINCE_CODES: dict[str, str] = {
    "ON": "Ontario",
    "QC": "Quebec",
    "BC": "British Columbia",
    "AB": "Alberta",
    "MB": "Manitoba",
    "SK": "Saskatchewan",
    "NS": "Nova Scotia",
    "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador",
    "PE": "Prince Edward Island",
    "YT": "Yukon",
    "NT": "Northwest Territories",
    "NU": "Nunavut",
}

_CANADIAN_CITIES = (
    "toronto",
    "greater toronto area",
    "gta",
    "vancouver",
    "lower mainland",
    "montreal",
    "montréal",
    "québec city",
    "ottawa",
    "kanata",
    "calgary",
    "edmonton",
    "winnipeg",
    "halifax",
    "victoria",
    "waterloo",
    "waterloo region",
    "kitchener-waterloo",
    "kitchener",
    "mississauga",
    "brampton",
    "hamilton",
    "london, on",  # disambiguate from London, UK via province context elsewhere
    "quebec city",
    "saskatoon",
    "regina",
    "gatineau",
    "laval",
    "brossard",
    "longueuil",
    "surrey",
    "burnaby",
    "richmond",
    "richmond hill",
    "north york",
    "etobicoke",
    "markham",
    "vaughan",
    "oakville",
    "burlington",
    "oshawa",
    "windsor",
    "st. john's",
    "st johns",
    "charlottetown",
    "whitehorse",
    "yellowknife",
    "iqaluit",
)

# City → Province canonical mapping (used only when province is not explicitly present).
_CITY_TO_PROVINCE: dict[str, str] = {
    # Ontario
    "toronto": "Ontario",
    "ottawa": "Ontario",
    "kanata": "Ontario",
    "waterloo": "Ontario",
    "waterloo region": "Ontario",
    "kitchener-waterloo": "Ontario",
    "kitchener": "Ontario",
    "mississauga": "Ontario",
    "brampton": "Ontario",
    "hamilton": "Ontario",
    "london": "Ontario",
    "markham": "Ontario",
    "vaughan": "Ontario",
    "oakville": "Ontario",
    "burlington": "Ontario",
    "oshawa": "Ontario",
    "windsor": "Ontario",
    "richmond hill": "Ontario",
    "north york": "Ontario",
    "etobicoke": "Ontario",
    "greater toronto area": "Ontario",
    "gta": "Ontario",
    # Quebec
    "montreal": "Quebec",
    "montréal": "Quebec",
    "québec city": "Quebec",
    "gatineau": "Quebec",
    "laval": "Quebec",
    "brossard": "Quebec",
    "longueuil": "Quebec",
    "quebec city": "Quebec",
    # British Columbia
    "vancouver": "British Columbia",
    "lower mainland": "British Columbia",
    "victoria": "British Columbia",
    "surrey": "British Columbia",
    "burnaby": "British Columbia",
    "richmond": "British Columbia",
    # Alberta
    "calgary": "Alberta",
    "edmonton": "Alberta",
    # Manitoba
    "winnipeg": "Manitoba",
    # Saskatchewan
    "saskatoon": "Saskatchewan",
    "regina": "Saskatchewan",
    # Atlantic
    "halifax": "Nova Scotia",
    "st. john's": "Newfoundland and Labrador",
    "st johns": "Newfoundland and Labrador",
    "charlottetown": "Prince Edward Island",
    # Territories
    "whitehorse": "Yukon",
    "yellowknife": "Northwest Territories",
    "iqaluit": "Nunavut",
}

def province_from_cities(cities: list[str]) -> str | None:
    """Return canonical province name from the first recognized Canadian city.

    Only used when a province is not explicitly present. Never invents a province
    for generic/non-Canadian city names.
    """
    for city in cities or []:
        key = str(city or "").strip().casefold()
        if not key:
            continue
        prov = _CITY_TO_PROVINCE.get(key)
        if prov:
            return prov
    return None

# Hiring-eligibility phrases acceptable in description (not office tourism).
_CANADA_HIRE = re.compile(
    r"""
    \bremote\s+(?:in\s+|from\s+)?canada\b |
    \bcanada\s*\(\s*remote\s*\) |
    \bremote\s*[-–—]\s*canada\b |
    \bcanada\s*[-–—]\s*remote\b |
    \bwork\s+from\s+canada\b |
    \bworking\s+from\s+canada\b |
    \blocations?\s+include[sd]?\s+canada\b |
    \banywhere\s+in\s+canada\b |
    \bhire\s+(?:in|from)\s+canada\b |
    \beligible\s+to\s+work\s+in\s+canada\b |
    \bopen\s+to\s+(?:candidates?\s+in\s+)?canada\b |
    \bcanadians?\s+(?:welcome|encouraged|eligible)\b |
    \bcanada\s+remote\b |
    \bremote\s+canada\b
    """,
    re.I | re.X,
)

# Bare "Canada" / "Canadian" in the structured location field only.
_CANADA_WORD = re.compile(r"\bcanada\b|\bcanadian\b", re.I)

# Genuine worldwide remote — NOT "offices worldwide".
_WORLDWIDE_REMOTE = re.compile(
    r"""
    \bwork\s+from\s+anywhere\b |
    \bremote\s*\(\s*anywhere\s*\) |
    \banywhere\s+in\s+the\s+world\b |
    \bglobally\s+remote\b |
    \bhire\s+from\s+anywhere\b |
    \bcandidates?\s+from\s+anywhere\b |
    \bremote[\s-]?first\b.{0,60}\banywhere\b |
    \bfully\s+remote\b.{0,40}\b(?:worldwide|anywhere)\b |
    \bworldwide\s+remote\b |
    \bremote\s+worldwide\b |
    \bwork\s+remotely\s+from\s+anywhere\b
    """,
    re.I | re.X,
)

_OFFICES_WORLDWIDE = re.compile(
    r"\b(?:offices?|locations?|headquarters|hq|presence)\b.{0,40}\bworldwide\b|"
    r"\bworldwide\b.{0,40}\b(?:offices?|locations?|presence)\b",
    re.I,
)

_US_ONLY = re.compile(
    r"""
    \b(?:must|only)\s+be\s+(?:located\s+in\s+|based\s+in\s+)?(?:the\s+)?(?:united\s+states|u\.?s\.?a?\.?)\b |
    \bus[\s-]?only\b |
    \bunited\s+states\s+only\b |
    \bmust\s+reside\s+in\s+(?:the\s+)?(?:united\s+states|u\.?s\.?)\b |
    \bus\s+work\s+authorization\s+required\b |
    \bmust\s+be\s+eligible\s+to\s+work\s+in\s+(?:the\s+)?(?:united\s+states|u\.?s\.?)\b |
    \bremote\s+within\s+(?:the\s+)?(?:united\s+states|u\.?s\.?)\s+only\b |
    \bonly\s+(?:open\s+to|hiring)\s+(?:candidates\s+in\s+)?(?:the\s+)?(?:united\s+states|u\.?s\.?)\b |
    # Exclusive US remote — require USA / U.S.A. / United States (not bare "US"
    # which also appears in dual "Remote US & Canada" location strings).
    \bremote[,\s\-–—]+(?:only\s+)?(?:in\s+)?(?:the\s+)?(?:united\s+states|u\.s\.a\.?|usa)\b |
    \bremote,\s*u\.?s\.?\s*$ |
    \b(?:united\s+states|u\.s\.a\.?|usa)[,\s\-–—]+remote\b |
    \bremote\s+(?:role|position|job)\s*(?:[-–—:,]|\s+in\s+)\s*(?:the\s+)?(?:united\s+states|u\.s\.a\.?|usa)\b
    """,
    re.I | re.X,
)

_US_GEO = re.compile(
    r"\b(?:united\s+states|u\.?s\.?a?\.?|usa)\b",
    re.I,
)

_EXCLUDE_CANADA = re.compile(
    r"""
    \bexcept\s+canada\b |
    \bexcluding\s+canada\b |
    \bnot\s+(?:available|open)\s+in\s+canada\b |
    \bcanada\s+not\s+eligible\b
    """,
    re.I | re.X,
)

_REMOTE = re.compile(r"\bremote\b|\bwfh\b|work\s+from\s+home", re.I)
_HYBRID = re.compile(r"\bhybrid\b", re.I)
_ONSITE = re.compile(r"\b(?:on[\s-]?site|in[\s-]?office|office[\s-]?based)\b", re.I)
# Strong full-time office signals (description) — not weak "our office is in…"
_FULL_TIME_OFFICE = re.compile(
    r"""
    \bmust\s+work\s+in\s+(?:the\s+)?office\b |
    \bwork\s+(?:from|in)\s+(?:the\s+)?office\s+(?:full[\s-]?time|(?:5|five)\s+days?)\b |
    \b(?:5|five)\s+days?\s+(?:a|per)\s+week\b.{0,40}\b(?:office|in[\s-]?office|on[\s-]?site)\b |
    \b(?:office|in[\s-]?office|on[\s-]?site)\b.{0,40}\b(?:5|five)\s+days?\s+(?:a|per)\s+week\b |
    \bin[\s-]?person\s+(?:only|full[\s-]?time)\b |
    \bno\s+remote\b |
    \bnot\s+a\s+remote\s+(?:role|position|job)\b
    """,
    re.I | re.X,
)
_NORTH_AMERICA = re.compile(r"\bnorth\s+america\b|\bnamer\b", re.I)
# Explicit remote-across-North-America tokens (not bare "Americas").
_NORTH_AMERICA_REMOTE = re.compile(
    r"""
    \bnamer\b |
    \bnorth\s+america\b |
    \bremote\s*[-–—:,]?\s*north\s+america\b |
    \bnorth\s+america\s*[-–—:,]?\s*remote\b
    """,
    re.I | re.X,
)

# Clear non-Canada geographic anchors in the location field.
# Prefer country / region / major-city patterns over fragile one-off city lists.
_OVERSEAS_LOCATION = re.compile(
    r"""
    \b(?:
        united\s+kingdom | u\.?k\.? |
        england | scotland | wales | ireland | dublin |
        london (?!\s*,?\s*on\b) |
        india | bengaluru | bangalore | hyderabad | chennai | pune | mumbai | delhi | gurugram | gurgaon |
        germany | berlin | munich | amsterdam | netherlands |
        france | paris | spain | madrid | portugal | lisbon | greece | athens |
        australia | sydney | melbourne | japan | tokyo | singapore |
        brazil | sao\s+paulo | mexico\s+city |
        # Country Mexico (not US state New Mexico — excluded via negative lookbehind)
        (?<!new\s)mexico |
        poland | warsaw | israel | tel\s+aviv |
        philippines | manila | quezon\s+city | lapu[\s-]?lapu | cebu | makati | davao |
        kenya | nairobi |
        # Greater China / East & SE Asia
        china | hong\s+kong | taiwan | macau | macao |
        sichuan | chengdu | shanghai | beijing | shenzhen | guangzhou | hangzhou | wuhan |
        south\s+korea | korea | seoul | vietnam | thailand | bangkok | indonesia | jakarta |
        malaysia | kuala\s+lumpur | pakistan | karachi | lahore | bangladesh | dhaka |
        nigeria | lagos | south\s+africa | johannesburg | cape\s+town |
        argentina | buenos\s+aires | chile | santiago | colombia | bogot[aá] |
        romania | bucharest | czech | prague | hungary | budapest | italy | rome | milan |
        switzerland | zurich | sweden | stockholm | norway | oslo | denmark | copenhagen |
        finland | helsinki | austria | vienna | belgium | brussels | uae | dubai |
        new\s+zealand | auckland | wellington
    )\b
    """,
    re.I | re.X,
)

# US city / state patterns commonly appearing alone in location_raw.
# Full state names + unambiguous state codes in "City, ST" form (avoid ON/OR/IN/ME/OK).
_US_LOCATION_HINT = re.compile(
    r"""
    \b(?:
        san\s+francisco | new\s+york | nyc | seattle | austin | boston | chicago |
        los\s+angeles | denver | atlanta | miami | portland | philadelphia |
        washington,?\s*d\.?c\.? | bay\s+area | silicon\s+valley |
        mount\s+laurel | jersey\s+city | hoboken | brooklyn | manhattan |
        # Full US state / district names (not Canadian provinces)
        alabama | alaska | arizona | arkansas | california | colorado | connecticut |
        delaware | florida | georgia | hawaii | idaho | illinois | indiana | iowa |
        kansas | kentucky | louisiana | maryland | massachusetts | michigan |
        minnesota | mississippi | missouri | montana | nebraska | nevada |
        new\s+hampshire | new\s+jersey | new\s+mexico | new\s+york\s+state |
        north\s+carolina | north\s+dakota | ohio | oklahoma | oregon |
        pennsylvania | rhode\s+island | south\s+carolina | south\s+dakota |
        tennessee | texas | utah | vermont | virginia | washington\s+state |
        west\s+virginia | wisconsin | wyoming | district\s+of\s+columbia |
        # Unambiguous postal codes (exclude OR/IN/ME/OK/OH which collide with English)
        \b(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|KS|KY|LA|MD|MA|MI|MN|MS|MO|
           MT|NE|NV|NH|NJ|NM|NY|NC|ND|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b
    )
    """,
    re.I | re.X,
)

# "City, ST" / "City, State, USA" — structured US office signal.
_US_CITY_STATE = re.compile(
    r"""
    (?:^|[\s,;/|(\-–—])
    [A-Za-z][A-Za-z .'-]{1,40}
    ,\s*
    (?:
        AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|KS|KY|LA|MD|MA|MI|MN|MS|MO|
        MT|NE|NV|NH|NJ|NM|NY|NC|ND|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC|
        Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|
        Delaware|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|
        Kansas|Kentucky|Louisiana|Maryland|Massachusetts|Michigan|
        Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|
        New\s+Hampshire|New\s+Jersey|New\s+Mexico|New\s+York|
        North\s+Carolina|North\s+Dakota|Ohio|Oklahoma|Oregon|
        Pennsylvania|Rhode\s+Island|South\s+Carolina|South\s+Dakota|
        Tennessee|Texas|Utah|Vermont|Virginia|Washington|
        West\s+Virginia|Wisconsin|Wyoming
    )
    (?:\s*,\s*(?:USA|U\.S\.A\.?|United\s+States))?
    (?:$|[\s,;/)|\-–—])
    """,
    re.I | re.X,
)

# Province code in geographic context inside a location string (case-sensitive for letters).
_PROVINCE_CODE_IN_LOCATION = re.compile(
    r"(?:"
    r"(?:^|[\s,;/(|\-–—])(?P<code>"
    + "|".join(_PROVINCE_CODES.keys())
    + r")(?=$|[\s,;/)|\-–—])"
    r"|"
    r"(?P<code2>"
    + "|".join(_PROVINCE_CODES.keys())
    + r")\s*,\s*canada"
    r")",
    re.X,
)


def normalize_province_list(raw: list[Any] | None) -> list[str]:
    """Normalize configured provinces; recover YAML ``ON`` → ``True`` footgun."""
    out: list[str] = []
    for item in raw or []:
        if item is True:
            # PyYAML 1.1: unquoted ON → True
            out.append("ON")
            continue
        if item is False:
            out.append("OFF")  # unlikely; keep explicit
            continue
        if item is None:
            continue
        text = str(item).strip()
        if text:
            out.append(text)
    return out


def _configured_province_match(canonical: str, provinces: list[str]) -> bool:
    if not provinces:
        return True
    canon_cf = canonical.casefold()
    for p in provinces:
        pc = p.casefold().strip()
        if pc == canon_cf:
            return True
        if pc in _PROVINCE_CODES and _PROVINCE_CODES[pc.upper() if len(pc) == 2 else pc].casefold() == canon_cf:
            return True
        # Allow configuring "ON" while canonical is Ontario
        code = next((c for c, name in _PROVINCE_CODES.items() if name.casefold() == canon_cf), None)
        if code and pc == code.casefold():
            return True
        name = _PROVINCE_NAMES.get(pc)
        if name and name.casefold() == canon_cf:
            return True
    return False


def find_province_in_location(location: str, provinces: list[str] | None = None) -> str | None:
    """Find a Canadian province in a structured location field only."""
    if not location or not str(location).strip():
        return None
    loc = str(location)
    provinces = normalize_province_list(list(provinces) if provinces is not None else [])

    loc_cf = loc.casefold()
    # Longest full names first
    for name_key, canonical in sorted(_PROVINCE_NAMES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(name_key)}\b", loc_cf):
            if _configured_province_match(canonical, provinces):
                return canonical

    for match in _PROVINCE_CODE_IN_LOCATION.finditer(loc):
        code = (match.group("code") or match.group("code2") or "").upper()
        canonical = _PROVINCE_CODES.get(code)
        if canonical and _configured_province_match(canonical, provinces):
            return canonical
    return None


def find_city_in_location(location: str, cities: list[str] | None = None) -> str | None:
    """Match Canadian cities primarily in the location field."""
    if not location:
        return None
    loc_cf = location.casefold()
    preferred = [c.casefold() for c in (cities or []) if c]
    # Prefer configured cities, then known Canadian cities
    candidates = preferred + [c for c in _CANADIAN_CITIES if c not in preferred]
    # Special-case London: only with ON/Ontario/Canada context
    for city in candidates:
        if city in ("london",):
            continue
        if city == "london, on":
            if re.search(r"\blondon\b", loc_cf) and (
                find_province_in_location(location) == "Ontario"
                or _CANADA_WORD.search(location)
            ):
                return "London"
            continue
        if _has_canadian_city_mention(city, location, loc_cf):
            # Return original casing from config when possible
            for raw in cities or []:
                if raw.casefold() == city:
                    return raw
            if city in ("montreal", "montréal"):
                return "Montreal"
            return city.title()
    # London, ON specifically
    if re.search(r"\blondon\b", loc_cf) and (
        find_province_in_location(location) == "Ontario" or re.search(r"\bcanada\b", loc_cf)
    ):
        return "London"
    return None


def _location_has_overseas(location: str) -> re.Match[str] | None:
    if not location:
        return None
    # Avoid treating "London, ON" as UK
    if find_province_in_location(location) or find_city_in_location(location):
        # Still overseas if UK/India appears as a separate token alongside Canada?
        # Multi-location: handled by caller.
        pass
    return _OVERSEAS_LOCATION.search(location)


def _split_location_parts(location: str) -> list[str]:
    if not location:
        return []
    parts = re.split(r"[|/;]|(?:\s+[•·]\s+)|(?:\s+-\s+(?=[A-Z]))", location)
    return [p.strip() for p in parts if p and p.strip()]


def _part_is_canadian(part: str, provinces: list[str], cities: list[str]) -> bool:
    if _CANADA_WORD.search(part):
        return True
    if find_province_in_location(part, provinces):
        return True
    if find_city_in_location(part, cities):
        return True
    # NAMER / North America alone are not Canada tokens — handled as regional remote.
    if _NORTH_AMERICA.search(part) and re.search(r"\b(?:canada|canadian)\b", part, re.I):
        return True
    return False


def is_north_america_remote(location: str, description: str = "") -> bool:
    """True for REMOTE roles explicitly open across North America / NAMER.

    Matches NAMER, North America, Remote - North America. Does **not** match
    bare ``Americas`` (left unchanged unless Canada is named elsewhere).
    Onsite/hybrid NAMER is False.
    """
    loc = (location or "").strip()
    if not loc or not _NORTH_AMERICA.search(loc):
        return False
    # US-tied North America office strings are not region-wide remote eligibility.
    if _US_GEO.search(loc) or _US_LOCATION_HINT.search(loc) or _US_CITY_STATE.search(loc):
        # Dual "NAMER / Canada" without US city is fine; US geo in the same field
        # means the role is not clearly Canada-open regional remote.
        if not _CANADA_WORD.search(loc):
            return False
    arrangement = infer_work_arrangement(loc, description or "")
    if arrangement == "remote":
        return True
    # Location-field remote token without hybrid/onsite conflict.
    if _REMOTE.search(loc) and not _HYBRID.search(loc) and not _ONSITE.search(loc):
        return True
    return False


def _part_is_clearly_foreign(part: str) -> bool:
    if find_province_in_location(part) or find_city_in_location(part) or _CANADA_WORD.search(part):
        return False
    if _OVERSEAS_LOCATION.search(part):
        return True
    if _US_GEO.search(part) or _US_LOCATION_HINT.search(part) or _US_CITY_STATE.search(part):
        return True
    return False


def find_any_canadian_province(location: str) -> list[str]:
    """All Canadian provinces mentioned in a location string (ignores candidate prefs)."""
    if not location or not str(location).strip():
        return []
    found: list[str] = []
    seen: set[str] = set()
    loc = str(location)
    loc_cf = loc.casefold()
    for name_key, canonical in sorted(_PROVINCE_NAMES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(name_key)}\b", loc_cf) and canonical not in seen:
            found.append(canonical)
            seen.add(canonical)
    for match in _PROVINCE_CODE_IN_LOCATION.finditer(loc):
        code = (match.group("code") or match.group("code2") or "").upper()
        canonical = _PROVINCE_CODES.get(code)
        if canonical and canonical not in seen:
            found.append(canonical)
            seen.add(canonical)
    # Fallback: infer from known Canadian cities when no province tokens found.
    if not found:
        loc_cf = loc_cf  # already computed above
        # Simple city token presence without province recursion to avoid cycles.
        # Prefer longer city names first (e.g., "Richmond Hill" over "Richmond").
        matched_tokens: list[str] = []
        for city_key, prov in sorted(_CITY_TO_PROVINCE.items(), key=lambda kv: -len(kv[0])):
            ck = city_key.casefold()
            # Skip ambiguous bare "london" without ON context
            if ck == "london":
                continue
            # Word-boundary city token (correctly use \b, not a literal backslash+b)
            pattern = rf"\b{re.escape(ck)}\b"
            if re.search(pattern, loc_cf):
                # Avoid adding a shorter homonym (e.g., "Richmond") after a longer match ("Richmond Hill")
                if any(tok.startswith(ck) or ck.startswith(tok) for tok in matched_tokens):
                    continue
                if prov not in seen:
                    found.append(prov)
                    seen.add(prov)
                matched_tokens.append(ck)
    return found


# US (or other non-CA) qualifiers that share names with Canadian cities.
# A bare "Vancouver" remains Canadian; "Vancouver, Washington" does not.
_US_HOMONYM_CITY = {
    "vancouver": re.compile(
        r"\bvancouver\s*,\s*(?:washington|wa)\b"
        r"|\bvancouver\s*,\s*united\s+states\b"
        r"|\bvancouver\s*\(\s*(?:washington|wa|usa|us)\s*\)",
        re.I,
    ),
}


def _has_canadian_city_mention(city: str, location: str, loc_cf: str) -> bool:
    """True when ``city`` appears as a Canadian location, not a US homonym."""
    if city == "vancouver":
        # Count Vancouver only when at least one mention is not WA/US-qualified.
        us_spans = [m.span() for m in _US_HOMONYM_CITY["vancouver"].finditer(loc_cf)]
        for m in re.finditer(r"\bvancouver\b", loc_cf):
            if any(start <= m.start() < end for start, end in us_spans):
                continue
            # Also skip when the immediate ", State/Country" suffix is US-only.
            after = loc_cf[m.end() : m.end() + 48]
            if re.match(
                r"\s*,\s*(?:washington|wa|united\s+states|usa|us)\b",
                after,
            ):
                continue
            return True
        return False
    return bool(re.search(rf"\b{re.escape(city)}\b", loc_cf))


def find_any_canadian_cities(location: str) -> list[str]:
    """All known Canadian cities mentioned in a location string (ignores candidate prefs)."""
    if not location:
        return []
    loc_cf = location.casefold()
    found: list[str] = []
    seen: set[str] = set()
    for city in sorted(_CANADIAN_CITIES, key=len, reverse=True):
        if city in ("london",):
            continue
        if city == "london, on":
            if re.search(r"\blondon\b", loc_cf) and (
                find_any_canadian_province(location) == ["Ontario"]
                or "ontario" in loc_cf
                or _CANADA_WORD.search(location)
            ):
                if "London" not in seen:
                    found.append("London")
                    seen.add("London")
            continue
        # "Victoria" is also an Australian state — skip AU office strings.
        if city == "victoria" and re.search(
            r"\b(australia|melbourne|sydney|new\s+south\s+wales|\bnsw\b)\b",
            loc_cf,
        ):
            continue
        if _has_canadian_city_mention(city, location, loc_cf):
            label = city.title() if city != "montréal" else "Montreal"
            if city == "montreal" or city == "montréal":
                label = "Montreal"
            if label.casefold() not in seen:
                found.append(label)
                seen.add(label.casefold())
    return found


def _candidate_city_set(cities: list[str]) -> set[str]:
    return {c.casefold().strip() for c in cities if c and str(c).strip()}


def _candidate_province_set(provinces: list[str]) -> set[str]:
    out: set[str] = set()
    for p in normalize_province_list(provinces):
        pc = p.casefold().strip()
        if pc in _PROVINCE_NAMES:
            out.add(_PROVINCE_NAMES[pc].casefold())
            continue
        code = pc.upper() if len(pc) == 2 else pc
        if code.upper() in _PROVINCE_CODES:
            out.add(_PROVINCE_CODES[code.upper()].casefold())
            continue
        out.add(pc)
    return out


def _province_matches_candidate(job_provinces: list[str], candidate_provinces: set[str]) -> bool:
    if not candidate_provinces:
        return True
    for jp in job_provinces:
        if jp.casefold() in candidate_provinces:
            return True
    return False


def _city_matches_candidate(job_cities: list[str], candidate_cities: set[str]) -> bool:
    if not candidate_cities:
        return True
    for jc in job_cities:
        if jc.casefold() in candidate_cities:
            return True
    return False


def _nationwide_canada_signal(location: str, description: str, loc_cfg: dict[str, Any]) -> str | None:
    """Return evidence string when the posting is Canada-wide (not city-bound)."""
    loc = location or ""
    for phrase in loc_cfg.get("preferred") or []:
        p = str(phrase).casefold()
        if p and p in loc.casefold():
            return str(phrase)
    if _CANADA_WORD.search(loc) and _REMOTE.search(loc):
        m = _CANADA_WORD.search(loc)
        return m.group(0) if m else "Canada remote"
    if re.search(r"\bcanada-?remote\b|\bremote\s+in\s+canada\b", loc, re.I):
        return "Canada-remote"
    # Bare "Canada" / "Remote, Canada" without a conflicting single-city hybrid
    if _CANADA_WORD.search(loc) and not find_any_canadian_cities(loc):
        m = _CANADA_WORD.search(loc)
        return m.group(0) if m else "Canada"
    if _CANADA_WORD.search(loc) and _REMOTE.search(loc):
        m = _CANADA_WORD.search(loc)
        return m.group(0) if m else "Canada"
    hire = _CANADA_HIRE.search(description or "")
    if hire:
        return hire.group(0)
    return None


def default_city_office_arrangement(location: str) -> str | None:
    """Signal city-office *eligibility* for bare Canadian city locations.

    Returns ``\"onsite\"`` as a **gate signal only** when the location names a
    Canadian city and has no remote/hybrid/onsite token. This does **not** mean
    the employer confirmed an onsite arrangement — public cards must keep
    ``unspecified`` unless arrangement evidence exists. Never invents remote.
    Returns None when arrangement remains unknown / not city-local.
    """
    loc = (location or "").strip()
    if not loc:
        return None
    if _REMOTE.search(loc) or _HYBRID.search(loc) or _ONSITE.search(loc):
        return None
    if find_any_canadian_cities(loc):
        return "onsite"
    return None


def infer_work_arrangement(location: str, description: str = "") -> str:
    """Infer work arrangement independently of geographic eligibility.

    Returns one of: ``remote``, ``hybrid``, ``onsite``, ``unknown``.
    Structured ``location_raw`` tokens win over description marketing copy.
    Never invents an arrangement when evidence is missing or contradictory.
    """
    loc = (location or "").strip()
    desc = description or ""
    loc_remote = bool(_REMOTE.search(loc))
    loc_hybrid = bool(_HYBRID.search(loc))
    loc_onsite = bool(_ONSITE.search(loc))
    desc_remote = bool(_REMOTE.search(desc))
    desc_hybrid = bool(_HYBRID.search(desc))
    desc_onsite = bool(_ONSITE.search(desc) or _FULL_TIME_OFFICE.search(desc))

    # Explicit location-field arrangement (highest trust).
    loc_flags = sum([loc_remote, loc_hybrid, loc_onsite])
    if loc_flags == 1:
        if loc_onsite:
            return "onsite"
        if loc_hybrid:
            return "hybrid"
        return "remote"
    if loc_flags > 1:
        # e.g. "Hybrid/Remote" or "Remote or On-site" — do not invent a single mode.
        if loc_onsite and not loc_remote and not loc_hybrid:
            return "onsite"
        if loc_hybrid and loc_remote and not loc_onsite:
            # Hybrid+remote often means hybrid with remote days — treat as hybrid.
            return "hybrid"
        return "unknown"

    # Description-only signals when location has no arrangement token.
    if desc_onsite and not desc_remote and not desc_hybrid:
        return "onsite"
    if desc_hybrid and not desc_onsite:
        return "hybrid"
    if desc_remote and not desc_onsite and not desc_hybrid:
        return "remote"
    if desc_onsite and (desc_remote or desc_hybrid):
        return "unknown"
    return "unknown"


def work_arrangement_compatible(arrangement: str, modes: set[str]) -> str:
    """Return PASS / FAIL / FLAG for work-arrangement vs candidate location modes.

    Geography is evaluated separately — this only answers whether the arrangement
    is allowed by configured modes.
    """
    modes_cf = {str(m).casefold() for m in modes}
    arr = (arrangement or "unknown").casefold()
    if arr == "onsite":
        return "PASS" if "onsite" in modes_cf else "FAIL"
    if arr == "hybrid":
        return "PASS" if "hybrid" in modes_cf else "FAIL"
    if arr == "remote":
        if "remote_canada" in modes_cf or "remote_province" in modes_cf:
            return "PASS"
        return "FAIL"
    # unknown — never invent ELIGIBLE from arrangement alone
    return "FLAG"


def _apply_arrangement_gate(
    eligibility: str,
    location_verdict: str,
    reasons: list[str],
    evidence: list[str],
    *,
    arrangement: str,
    modes: set[str],
) -> tuple[str, str, list[str], list[str]]:
    """Require work-arrangement compatibility before confirming ELIGIBLE."""
    if eligibility != "ELIGIBLE":
        return eligibility, location_verdict, reasons, evidence
    verdict = work_arrangement_compatible(arrangement, modes)
    reasons = list(reasons)
    if verdict == "PASS":
        reasons.append(f"work arrangement compatible: {arrangement}")
        return "ELIGIBLE", "PASS", reasons, evidence
    if verdict == "FAIL":
        reasons.append(
            f"work arrangement incompatible: job is {arrangement} but candidate "
            f"modes are {sorted(modes) or ['(none)']}"
        )
        return "INELIGIBLE", "FAIL", reasons, evidence
    reasons.append("uncertainty_code=work_arrangement_unspecified")
    reasons.append(
        f"work arrangement not evidenced (unknown); cannot confirm against modes "
        f"{sorted(modes) or ['(none)']}"
    )
    return "UNCERTAIN", "FLAG", reasons, evidence


def refine_candidate_geography(
    eligibility: str,
    location_verdict: str,
    reasons: list[str],
    evidence: list[str],
    job: dict[str, Any],
    search_cfg: dict[str, Any],
) -> tuple[str, str, list[str], list[str]]:
    """Downgrade Canada-level ELIGIBLE when incompatible with the candidate's city/province.

    Geography and work arrangement are separate gates — both must pass for
    ELIGIBLE. A matching city never overrides an incompatible arrangement
    (e.g. Toronto on-site for a remote/hybrid-only candidate).

    Hybrid/on-site roles must match the candidate's city (or an explicitly listed
    multi-city option). Nationwide remote Canada remains ELIGIBLE when remote
    modes are allowed. Multiple Canadian office cities alone do not imply remote.
    """
    if eligibility != "ELIGIBLE":
        return eligibility, location_verdict, reasons, evidence

    loc_cfg = search_cfg.get("location") or {}
    modes = {str(m).casefold() for m in (loc_cfg.get("modes") or ["remote_canada"])}
    candidate_cities = _candidate_city_set(
        [str(c) for c in (loc_cfg.get("cities") or []) if c and not isinstance(c, bool)]
    )
    candidate_provinces = _candidate_province_set(list(loc_cfg.get("provinces") or []))

    location = str(job.get("location_raw") or "").strip()
    description = str(job.get("description") or "")
    arrangement = infer_work_arrangement(location, description)
    job_cities = find_any_canadian_cities(location)
    job_provinces = find_any_canadian_province(location)
    loc_remote = bool(_REMOTE.search(location))
    loc_hybrid = bool(_HYBRID.search(location))
    loc_onsite = bool(_ONSITE.search(location))
    desc_remote = bool(_REMOTE.search(description))

    nationwide = _nationwide_canada_signal(location, description, loc_cfg)
    wfa = _WORLDWIDE_REMOTE.search(description) or _WORLDWIDE_REMOTE.search(location)
    reasons = list(reasons)
    evidence = list(evidence)

    # Structured office cities without remote in the location field are local/hybrid
    # options — description WFA marketing must not override them.
    structured_office_cities = bool(job_cities and not loc_remote and not _CANADA_WORD.search(location))

    # City-only Canadian locations (e.g. "Toronto, Canada") with no arrangement
    # token: when onsite mode is allowed, pass the arrangement gate for matching
    # cities without rewriting arrangement to confirmed onsite. Public cards keep
    # unspecified. Remote/hybrid evidence still wins via infer_work_arrangement.
    # Remote/hybrid-only candidates still FLAG/FAIL (correct).
    city_office_eligible = (
        arrangement == "unknown"
        and "onsite" in modes
        and default_city_office_arrangement(location) == "onsite"
    )

    def _done(
        elig: str, verdict: str, rsn: list[str], ev: list[str]
    ) -> tuple[str, str, list[str], list[str]]:
        if elig == "ELIGIBLE" and city_office_eligible:
            rsn = list(rsn)
            rsn.append(
                "city-only Canadian location eligible under onsite mode "
                "(arrangement remains unspecified; not employer-confirmed onsite)"
            )
            return "ELIGIBLE", "PASS", rsn, ev
        return _apply_arrangement_gate(
            elig, verdict, rsn, ev, arrangement=arrangement, modes=modes
        )

    # --- Structured location wins over description WFA ---
    if job_cities:
        if _city_matches_candidate(job_cities, candidate_cities):
            reasons.append(
                "candidate-compatible: job cities include candidate city "
                f"({', '.join(job_cities)})"
            )
            return _done("ELIGIBLE", "PASS", reasons, evidence)

        if loc_remote and _CANADA_WORD.search(location):
            reasons.append("candidate-compatible: remote Canada with hub cities")
            return _done("ELIGIBLE", "PASS", reasons, evidence)

        # Hub-remote "Toronto (Remote)" without Canada-wide token → UNCERTAIN off-city.
        if loc_remote and not _CANADA_WORD.search(location):
            reasons.append(
                f"hub-remote city {job_cities[0]} outside candidate city "
                "without nationwide Canada evidence"
            )
            evidence.extend(job_cities)
            return "UNCERTAIN", "FLAG", reasons, evidence

        # "Toronto, Canada" without remote is a city office, not nationwide remote.
        if not loc_remote:
            reasons.append(
                f"job city/cities ({', '.join(job_cities)}) incompatible with "
                f"candidate cities ({', '.join(sorted(candidate_cities)) or 'unset'}); "
                "city+Canada without remote is not remote-Canada eligibility"
            )
            evidence.extend(job_cities)
            return "INELIGIBLE", "FAIL", reasons, evidence

        if structured_office_cities:
            reasons.append(
                f"job city/cities ({', '.join(job_cities)}) incompatible with "
                f"candidate cities ({', '.join(sorted(candidate_cities)) or 'unset'}); "
                "structured office locations are not remote Canada "
                "(description WFA copy ignored)"
            )
            evidence.extend(job_cities)
            return "INELIGIBLE", "FAIL", reasons, evidence

    # Province-restricted hybrid / on-site — "Canada Hybrid (Ontario)" is NOT
    # nationwide remote Canada. The Canada token names the country; the province
    # restricts where the hybrid/office arrangement applies.
    if job_provinces and not job_cities and (loc_hybrid or loc_onsite) and not loc_remote:
        if _province_matches_candidate(job_provinces, candidate_provinces):
            reasons.append(
                f"candidate-compatible: province hybrid/on-site ({job_provinces[0]})"
            )
            return _done("ELIGIBLE", "PASS", reasons, evidence)
        reasons.append(
            f"province-restricted hybrid/on-site ({', '.join(job_provinces)}) "
            "outside candidate provinces"
        )
        evidence.extend(job_provinces)
        return "INELIGIBLE", "FAIL", reasons, evidence

    # Province-restricted remote (with or without a Canada country token).
    # "Remote, Ontario" and "Remote Ontario only" stay INELIGIBLE off-province.
    # "Remote Canada" with an additional named province that excludes the
    # candidate is UNCERTAIN (Canada-wide remote vs province-only is ambiguous).
    if job_provinces and not job_cities and (
        loc_remote or (desc_remote and not loc_hybrid and not loc_onsite)
    ):
        if _province_matches_candidate(job_provinces, candidate_provinces):
            reasons.append(f"candidate-compatible: province remote ({job_provinces[0]})")
            return _done("ELIGIBLE", "PASS", reasons, evidence)
        if _CANADA_WORD.search(location) and loc_remote:
            reasons.append(
                f"remote Canada listing also names province(s) "
                f"({', '.join(job_provinces)}) outside candidate provinces — ambiguous"
            )
            evidence.extend(job_provinces)
            return "UNCERTAIN", "FLAG", reasons, evidence
        reasons.append(
            f"province-restricted remote ({', '.join(job_provinces)}) "
            "outside candidate provinces"
        )
        evidence.extend(job_provinces)
        return "INELIGIBLE", "FAIL", reasons, evidence

    # Remote North America / NAMER — regionally open (includes Canada) but never
    # Canada-wide; public cards use remote_scope=americas + "North America (Remote)".
    if is_north_america_remote(location, description):
        if arrangement == "unknown":
            arrangement = "remote"
        reasons.append(
            "candidate-compatible: remote North America / NAMER "
            "(not Canada-wide; remote_scope=americas)"
        )
        return _apply_arrangement_gate(
            "ELIGIBLE", "PASS", reasons, evidence, arrangement=arrangement, modes=modes
        )

    # Nationwide Canada (preferred phrases, Remote Canada, hire-in-Canada, bare Canada)
    # only when no province restriction remains unresolved above.
    if nationwide and "canada" in nationwide.casefold():
        # Prefer remote arrangement when nationwide Canada remote phrases match.
        if arrangement == "unknown" and (
            loc_remote or _REMOTE.search(nationwide or "") or "remote" in (nationwide or "").casefold()
        ):
            arrangement = "remote"
        reasons.append("candidate-compatible: nationwide Canada eligibility")
        return _apply_arrangement_gate(
            "ELIGIBLE", "PASS", reasons, evidence, arrangement=arrangement, modes=modes
        )

    # Explicit remote Canada / country-level Canada without province restriction.
    if _CANADA_WORD.search(location) and loc_remote and not job_provinces:
        reasons.append("candidate-compatible: Canada location")
        return _done("ELIGIBLE", "PASS", reasons, evidence)
    if (
        _CANADA_WORD.search(location)
        and not job_cities
        and not job_provinces
        and not loc_hybrid
        and not loc_onsite
    ):
        reasons.append("candidate-compatible: Canada location")
        return _done("ELIGIBLE", "PASS", reasons, evidence)

    # Worldwide remote only when structured location is not a foreign/other-city office list.
    if wfa and not structured_office_cities and not job_cities:
        if arrangement == "unknown":
            arrangement = "remote"
        reasons.append("candidate-compatible: worldwide remote")
        return _apply_arrangement_gate(
            "ELIGIBLE", "PASS", reasons, evidence, arrangement=arrangement, modes=modes
        )

    if job_provinces and not job_cities:
        if _province_matches_candidate(job_provinces, candidate_provinces):
            reasons.append(f"candidate-compatible: province match ({job_provinces[0]})")
            return _done("ELIGIBLE", "PASS", reasons, evidence)
        reasons.append(
            f"job province ({', '.join(job_provinces)}) incompatible with candidate"
        )
        evidence.extend(job_provinces)
        return "INELIGIBLE", "FAIL", reasons, evidence

    # Unknown arrangement after Canada-level ELIGIBLE with no usable anchors.
    if not job_cities and not job_provinces and not nationwide and not wfa:
        reasons.append(
            "work arrangement / candidate city compatibility not evidenced (unknown)"
        )
        return "UNCERTAIN", "FLAG", reasons, evidence

    return _done(eligibility, location_verdict, reasons, evidence)


def classify_canada_eligibility(
    job: dict[str, Any], search_cfg: dict[str, Any]
) -> tuple[str, str, list[str], list[str]]:
    """Return (eligibility, location_verdict, reasons, evidence).

    eligibility: ELIGIBLE | UNCERTAIN | INELIGIBLE
    location_verdict: PASS | FLAG | FAIL

    Canada-level signals are refined by candidate city/province compatibility so
    a Toronto hybrid role is not ELIGIBLE for a Vancouver candidate who will not
    relocate.
    """
    elig, verdict, reasons, evidence = _classify_canada_level(job, search_cfg)
    return refine_candidate_geography(elig, verdict, reasons, evidence, job, search_cfg)


def _classify_canada_level(
    job: dict[str, Any], search_cfg: dict[str, Any]
) -> tuple[str, str, list[str], list[str]]:
    """Canada / overseas classification before candidate-city refinement."""
    loc_cfg = search_cfg.get("location") or {}
    reject_us_only = bool(loc_cfg.get("reject_us_only_remote", True))
    modes = {str(m).casefold() for m in (loc_cfg.get("modes") or ["remote_canada"])}
    provinces = normalize_province_list(loc_cfg.get("provinces") or [])
    cities = [str(c) for c in (loc_cfg.get("cities") or []) if c and not isinstance(c, bool)]

    location = str(job.get("location_raw") or "").strip()
    description = str(job.get("description") or "")
    # Prefer structured location; title rarely carries geo but keep out of province scans.
    evidence: list[str] = []
    reasons: list[str] = []

    blob_for_exclusions = f"{location}\n{description}"

    if _EXCLUDE_CANADA.search(blob_for_exclusions):
        m = _EXCLUDE_CANADA.search(blob_for_exclusions)
        evidence.append(m.group(0) if m else "excluding canada")
        return "INELIGIBLE", "FAIL", ["posting excludes Canada"], evidence

    us_only_hit = _US_ONLY.search(blob_for_exclusions)
    if us_only_hit and reject_us_only:
        # Dual-country structured locations ("Remote US & Canada") are not US-only.
        dual_country_location = bool(
            location
            and _CANADA_WORD.search(location)
            and _US_GEO.search(location)
        )
        if not dual_country_location:
            evidence.append(us_only_hit.group(0))
            return (
                "INELIGIBLE",
                "FAIL",
                ["US-only remote / US work-authorization requirement"],
                evidence,
            )

    # Preferred Canada phrases — location field first, then hire phrases in description.
    for phrase in loc_cfg.get("preferred") or []:
        p = str(phrase).casefold()
        if p and p in location.casefold():
            evidence.append(str(phrase))
            return "ELIGIBLE", "PASS", [f"matched preferred location phrase: {phrase}"], evidence

    loc_canada = bool(_CANADA_WORD.search(location))
    # Detect any Canadian city/province for Canada-level signal (candidate filter applied later).
    any_cities = find_any_canadian_cities(location)
    any_provinces = find_any_canadian_province(location)
    loc_province = find_province_in_location(location, provinces or None) or (
        any_provinces[0] if any_provinces else None
    )
    loc_city = find_city_in_location(location, cities or None) or (
        any_cities[0] if any_cities else None
    )
    loc_remote = bool(_REMOTE.search(location))
    loc_hybrid = bool(_HYBRID.search(location))
    loc_onsite = bool(_ONSITE.search(location))
    loc_na = bool(_NORTH_AMERICA.search(location))
    loc_overseas = _location_has_overseas(location)
    loc_us = bool(
        _US_GEO.search(location)
        or _US_LOCATION_HINT.search(location)
        or _US_CITY_STATE.search(location)
    )

    desc_hire = _CANADA_HIRE.search(description)
    desc_wfa = _WORLDWIDE_REMOTE.search(description) or _WORLDWIDE_REMOTE.search(location)
    offices_ww = _OFFICES_WORLDWIDE.search(description)
    desc_remote = bool(_REMOTE.search(description))
    desc_onsite = bool(_ONSITE.search(description))

    parts = _split_location_parts(location)
    canadian_parts = [p for p in parts if _part_is_canadian(p, provinces, cities)]
    foreign_parts = [p for p in parts if _part_is_clearly_foreign(p)]

    # --- Structured location decisions ---

    # All listed parts are Canadian cities/provinces (multi-city within Canada)
    # Treat as Canada-eligible regardless of candidate city list; arrangement refined later.
    if parts and canadian_parts and not foreign_parts:
        first = canadian_parts[0]
        evidence.append(first)
        reasons.append("structured multi-city Canadian location")
        return "ELIGIBLE", "PASS", reasons, evidence

    # Clear non-Canadian location (overseas city/country OR US city/state/country)
    # with no Canadian option → INELIGIBLE. Unknown/unfamiliar cities stay UNCERTAIN
    # unless foreign evidence is sufficient (_part_is_clearly_foreign).
    foreign_only = bool(
        location
        and foreign_parts
        and not canadian_parts
        and not loc_canada
        and not loc_province
        and not loc_city
        and not desc_hire
        and not desc_wfa
    )
    if foreign_only and (
        _OVERSEAS_LOCATION.search(location) or loc_us or bool(foreign_parts)
    ):
        evidence.append(foreign_parts[0])
        if loc_remote or desc_remote:
            return (
                "INELIGIBLE",
                "FAIL",
                ["non-Canadian location without Canadian hiring evidence"],
                evidence,
            )
        return (
            "INELIGIBLE",
            "FAIL",
            ["on-site / office location outside Canada"],
            evidence,
        )

    # Multi-location: Canada + foreign → Canada-level eligible; candidate city refined later.
    if canadian_parts and foreign_parts:
        evidence.append(canadian_parts[0])
        reasons.append("multi-location posting includes explicit Canadian location")
        return "ELIGIBLE", "PASS", reasons, evidence

    if loc_canada:
        evidence.append(_CANADA_WORD.search(location).group(0))  # type: ignore[union-attr]
        reasons.append("structured location names Canada")
        return "ELIGIBLE", "PASS", reasons, evidence

    if loc_city and ("hybrid" in modes or "onsite" in modes or "remote_province" in modes or "remote_canada" in modes):
        evidence.append(loc_city)
        if loc_us and not loc_canada:
            # e.g. "Toronto; San Francisco" without country clarity on which applies
            if foreign_parts and canadian_parts:
                return "ELIGIBLE", "PASS", [f"matched Canadian city: {loc_city}"], evidence
            if loc_overseas or (foreign_parts and not canadian_parts):
                return (
                    "UNCERTAIN",
                    "FLAG",
                    ["Canadian city mentioned alongside non-Canada geo — ambiguous"],
                    evidence,
                )
        return "ELIGIBLE", "PASS", [f"matched Canadian city: {loc_city}"], evidence

    if loc_province and (
        "remote_province" in modes or "hybrid" in modes or "onsite" in modes or "remote_canada" in modes
    ):
        evidence.append(loc_province)
        if loc_us and not loc_canada:
            return (
                "UNCERTAIN",
                "FLAG",
                ["Canadian province mentioned alongside US geo — ambiguous"],
                evidence,
            )
        return "ELIGIBLE", "PASS", [f"matched Canadian province: {loc_province}"], evidence

    if loc_na and not loc_us:
        na_token = _NORTH_AMERICA.search(location).group(0)  # type: ignore[union-attr]
        evidence.append(na_token)
        # Approved 2026-12-31: REMOTE roles explicitly open across North America
        # (NAMER / North America / Remote - North America) are Canada-eligible.
        # Label stays regional (not Canada-wide); remote_scope=americas.
        # Onsite/hybrid NAMER and bare Americas stay excluded / unchanged.
        if is_north_america_remote(location, description):
            reasons.append(
                "remote North America / NAMER — open across region including Canada"
            )
            return "ELIGIBLE", "PASS", reasons, evidence
        reasons.append("North America / NAMER location — country not explicit")
        return "UNCERTAIN", "FLAG", reasons, evidence

    # Description-only Canada hire phrases (never office mentions alone).
    if desc_hire:
        evidence.append(desc_hire.group(0))
        # If location is clearly overseas on-site, description hire phrase is contradictory → UNCERTAIN
        if foreign_parts and not canadian_parts and not loc_remote:
            return (
                "UNCERTAIN",
                "FLAG",
                ["Canada hire phrase in description conflicts with overseas location field"],
                evidence,
            )
        reasons.append("explicit Canada hiring eligibility in posting text")
        return "ELIGIBLE", "PASS", reasons, evidence

    # Genuine worldwide remote (not offices worldwide).
    # Structured US/overseas location fields win over marketing WFA copy.
    if desc_wfa and not us_only_hit:
        if (loc_us or (foreign_parts and not canadian_parts)) and not loc_canada:
            evidence.append(desc_wfa.group(0))
            evidence.append(location or (foreign_parts[0] if foreign_parts else "non-Canada location"))
            return (
                "INELIGIBLE",
                "FAIL",
                [
                    "work-from-anywhere language present but structured location "
                    "is US/overseas without Canada"
                ],
                evidence,
            )
        # Strict policy: worldwide remote alone is not explicit Canada evidence.
        evidence.append(desc_wfa.group(0))
        return (
            "UNCERTAIN",
            "FLAG",
            ["worldwide remote without explicit Canada evidence"],
            evidence,
        )

    # Offices worldwide alone is NOT eligibility.
    if offices_ww and not desc_wfa:
        evidence.append(offices_ww.group(0))
        return (
            "UNCERTAIN",
            "FLAG",
            ["offices/locations worldwide is not remote-work eligibility"],
            evidence,
        )

    # US-primary / foreign location without Canada evidence → INELIGIBLE.
    # Ambiguous remote with no country signal stays UNCERTAIN below.
    if (loc_us or (foreign_parts and not canadian_parts)) and not loc_canada:
        evidence.append(location or (foreign_parts[0] if foreign_parts else "US/overseas"))
        if loc_onsite or (desc_onsite and not loc_remote and not desc_remote):
            return (
                "INELIGIBLE",
                "FAIL",
                ["on-site / in-office outside Canada"],
                evidence,
            )
        return (
            "INELIGIBLE",
            "FAIL",
            ["non-Canadian location without Canadian hiring evidence"],
            evidence,
        )

    if loc_remote or desc_remote:
        return (
            "UNCERTAIN",
            "FLAG",
            ["remote role; Canada eligibility not evidenced (unknown)"],
            evidence,
        )

    if loc_hybrid and not loc_city and not loc_province and not loc_canada:
        return (
            "UNCERTAIN",
            "FLAG",
            ["hybrid role without Canadian city/province in location"],
            evidence,
        )

    return (
        "UNCERTAIN",
        "FLAG",
        ["location/Canada eligibility not evidenced (unknown)"],
        evidence,
    )
