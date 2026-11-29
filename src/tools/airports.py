"""
Offline airport lookup: turns a city or airport name into IATA codes.

This replaces the airport search that used to call a flight API. The data ships inside the
`airportsdata` package, so a lookup needs no network, no key and no quota.
"""
import unicodedata
from functools import lru_cache

import airportsdata

# The dataset has no passenger numbers, so when several airports match equally well (for example
# "London" also matches London, Canada) these well-known hubs are listed first, in this order
# (roughly biggest first).
_MAJOR_HUBS = tuple(
    """
    ATL DXB DFW HND LHR DEN IST DEL CDG ORD LAX JFK PEK PVG CAN SIN AMS FRA MAD BCN ICN BKK KUL
    HKG CGK SYD MEL MEX GRU BOM DOH MUC FCO LGW ZRH VIE CPH OSL ARN HEL DUB LIS MAN BRU ATH WAW
    PRG BUD SFO SEA LAS MCO MIA EWR LGA BOS IAD DCA PHX IAH CLT MSP DTW PHL YYZ YVR YUL NRT KIX
    ITM TPE MNL SGN HAN DAD BLR MAA HYD CCU AMD GOI KTM PKR DAC CMB MLE AUH RUH JED CAI JNB CPT
    NBO ADD LOS CMN SVO DME LED KBP TLV AMM AKL BNE PER SCL EZE BOG LIM PTY CUN HNL ANC STN LTN
    LCY ORY NCE LYS MRS GVA BHX EDI GLA
    """.split()
)
_HUB_RANK = {code: position for position, code in enumerate(_MAJOR_HUBS)}


@lru_cache(maxsize=1)
def _airports() -> dict[str, dict]:
    return airportsdata.load("IATA")  # keyed by 3-letter IATA code


def _normalise(text: str) -> str:
    """Lower-case and strip accents so 'Zürich' matches 'zurich'."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()


def search_airports(keyword: str, limit: int = 8) -> list[dict]:
    """
    Airports matching a city name, airport name or IATA code, best match first.

    Ranking: exact IATA code, then exact city, then city prefix, then name, then city substring.
    Ties go to major hubs (in the order listed above), then to names containing
    "International", then alphabetical.
    """
    query = _normalise(keyword)
    if not query:
        return []

    ranked = []
    for code, airport in _airports().items():
        city = _normalise(airport["city"])
        name = _normalise(airport["name"])
        if len(query) == 3 and code.casefold() == query:
            score = 0
        elif city == query:
            score = 1
        elif city.startswith(query):
            score = 2
        elif query in name:
            score = 3
        elif query in city:
            score = 4
        else:
            continue
        hub = _HUB_RANK.get(code, len(_HUB_RANK))
        international = 0 if "international" in name else 1
        ranked.append((score, hub, international, name, code, airport))

    ranked.sort(key=lambda row: row[:5])
    return [
        {
            "name": airport["name"],
            "iata_code": code,
            "type": "AIRPORT",
            "city": airport["city"],
            "country": airport["country"],  # ISO 3166 two-letter code, e.g. "GB"
        }
        for *_, code, airport in ranked[:limit]
    ]
