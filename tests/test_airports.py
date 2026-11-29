from src.tools.airports import search_airports
from src.tools.travel_tools import TravelTools


def codes(keyword: str) -> list[str]:
    return [m["iata_code"] for m in search_airports(keyword)]


def test_a_city_name_finds_its_airports_with_the_big_ones_first():
    found = codes("London")

    assert found[:2] == ["LHR", "LGW"]
    assert {"STN", "LTN", "LCY"} <= set(found)


def test_an_exact_iata_code_comes_first():
    assert codes("ktm")[0] == "KTM"
    assert codes("JFK")[0] == "JFK"


def test_an_airport_name_finds_the_airport():
    assert "CDG" in codes("Charles de Gaulle")


def test_accents_and_case_do_not_matter():
    assert "ZRH" in codes("Zürich")
    assert "ZRH" in codes("ZURICH")


def test_results_have_the_documented_shape():
    first = search_airports("Kathmandu")[0]

    assert first == {
        "name": "Tribhuvan International Airport",
        "iata_code": "KTM",
        "type": "AIRPORT",
        "city": "Kathmandu",
        "country": "NP",
    }


def test_unknown_and_empty_keywords_return_nothing():
    assert search_airports("Nowhereville") == []
    assert search_airports("   ") == []


def test_at_most_eight_results_are_returned():
    assert len(search_airports("International")) == 8


async def test_the_tool_wraps_the_lookup_and_never_needs_the_network(respx_mock):
    result = await TravelTools().search_airports("Pokhara")

    assert result["success"] is True
    assert result["matches"][0]["iata_code"] == "PKR"
    assert result["count"] == len(result["matches"])
    assert not respx_mock.calls  # nothing was fetched
