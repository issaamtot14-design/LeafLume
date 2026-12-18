import pytest

from leadgen.london import BOUNDARY, LONDON, OUTSIDE, UNKNOWN, classify, locality
from leadgen.sources.listing_cards import Listing


def listing(town: str, postcode: str, area: str) -> Listing:
    return Listing(
        name="Example Builders",
        trade="builders",
        town=town,
        postcode=postcode,
        area=area,
        number="+442000000000",
        profile="https://example.invalid/profile",
        source="https://example.invalid/profile",
        sites=(),
        captured="2026-12-18",
    )


def test_surrey_street_named_after_london_place_is_not_london():
    row = listing("Virginia Water", "GU25 4EB", "Harrow Bottom Road, Virginia Water GU25 4EB")
    assert row.london_status() == OUTSIDE
    assert not row.london


def test_surrey_street_without_postcode_is_not_london():
    row = listing("Virginia Water", "", "Harrow Bottom Road, Virginia Water")
    assert row.london_status() == UNKNOWN
    assert not row.london
    assert classify(area="Harrow Bottom Road Virginia Water") == UNKNOWN


def test_valid_harrow_listing_is_london():
    row = listing("Harrow", "HA1 2AB", "12 Station Road, Harrow HA1 2AB")
    assert row.london_status() == LONDON
    assert row.london


def test_harrow_without_postcode_uses_town():
    assert listing("Harrow", "", "12 Station Road, Harrow").london


@pytest.mark.parametrize(
    "postcode, expected",
    [
        ("SE1 9SG", LONDON),
        ("EC1A 1BB", LONDON),
        ("W1D 3QF", LONDON),
        ("DA14 6AA", LONDON),
        ("UB10 8AN", LONDON),
        ("TW13 4AA", LONDON),
        ("DA1 1AA", BOUNDARY),
        ("UB9 6AA", BOUNDARY),
        ("HA6 1AA", BOUNDARY),
        ("TN16 3AA", BOUNDARY),
        ("WD6 1AA", BOUNDARY),
        ("TW15 1AA", OUTSIDE),
        ("KT10 9AA", OUTSIDE),
        ("RM16 4AA", OUTSIDE),
        ("WD19 4AA", OUTSIDE),
        ("SL0 0AA", OUTSIDE),
    ],
)
def test_postcode_districts(postcode, expected):
    assert classify(postcode) == expected


def test_postcode_beats_place_names():
    # A London place name in the town field cannot override an outside postcode.
    assert classify("GU25 4EB", "Harrow", "Harrow Road, Harrow GU25 4EB") == OUTSIDE


def test_region_lookup_resolves_boundary_cases():
    assert classify("DA1 4AA", region="London") == LONDON
    assert classify("DA1 1AA", region="SOUTH EAST") == OUTSIDE
    assert (
        listing("Denham", "UB9 4AA", "1 Example Way, Denham UB9 4AA").london_status("SOUTH EAST")
        == OUTSIDE
    )


def test_full_postcode_in_address_when_field_is_empty():
    assert classify(area="2 Example Road, Sidcup DA14 6AA") == LONDON


def test_locality_drops_street_lines():
    assert locality("Harrow Bottom Road, Virginia Water GU25 4EB") == "VIRGINIA WATER"
    assert locality("Unit 5, 12 Harrow Road, Wembley HA9 7ND") == "WEMBLEY"
