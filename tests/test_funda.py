import copy
import datetime

import pytest

from fundatracker import funda
from fundatracker.funda import Area, FundaBlockedError, matching_area, parse_listing

ROTTERDAM = Area("3011", 51.922, 4.488)
DEN_HAAG = Area("2511", 52.078, 4.313)

LISTING = {
    "Identifiers": {"GlobalId": 100, "TinyId": "44000100"},
    "Price": {
        "SellingPrice": "€ 985.000 k.k.",
        "NumericSellingPrice": 985000,
        "IsAuction": False,
    },
    "KenmerkSections": [
        {"KenmerkenList": [{"Label": "Oppervlakten", "KenmerkenList": []}]},
        {
            "KenmerkenList": [
                {
                    "Id": "indeling",
                    "KenmerkenList": [
                        {
                            "Id": "indeling-totalrooms",
                            "Value": "5 kamers (4 slaapkamers)",
                        }
                    ],
                }
            ]
        },
    ],
    "Urls": {"FriendlyUrl": {"RelativeUrl": "/detail/koop/rotterdam/huis-1/44000100/"}},
    "ListingDescription": {"Description": "Een huis."},
    "AddressDetails": {
        "City": "Rotterdam",
        "Province": "Zuid-Holland",
        "NeighborhoodName": "Tarwewijk",
        "NeighborhoodIdentifier": "rotterdam/tarwewijk",
        "HouseNumber": "1",
        "HouseNumberExtension": "",
        "PostCode": "3081XB",
    },
    "Coordinates": {"Latitude": 51.892, "Longitude": 4.484},
    "Tracking": {"Values": {"broker_id": 7, "broker_association": "nvm"}},
    "FastView": {
        "LivingArea": "213 m²",
        "PlotArea": "1.551 m²",
        "NumberOfBedrooms": "4",
        "EnergyLabel": "A2",
    },
    "Status": "SoldUnderReservation",
    "ObjectType": "House",
    "OfferingType": "Sale",
    "ConstructionType": "ExistingConstruction",
    "PublicationDate": "2026-12-24T00:00:00",
    "ObjectInsights": {"Views": "1.352", "Saves": "14"},
}


def listing(**changes) -> dict:
    return {**copy.deepcopy(LISTING), **changes}


def test_a_listing_becomes_a_row_with_the_values_older_rows_use():
    agent = {"name": "Makelaar", "officeId": 7, "officePageUrl": "~/makelaar/7-m/"}
    row = parse_listing(LISTING, agent, {"inhabitants": 12245})

    assert set(row) <= set(funda.get_funda_schema())
    assert row["price"] == 985000
    assert row["price_condition"] == "kosten_koper"
    assert row["price_type"] == "regular"
    assert row["plot_area"] == 1551
    assert row["number_of_rooms"] == 5
    assert row["listing_nr_of_views"] == 1352
    assert row["energy_label"] == "A++"
    assert row["status"] == "sold_under_reservation"
    assert row["construction_type"] == "resale"
    assert row["agent_url"] == "/makelaar/7-m/"
    assert row["agent_association"] == "NVM"
    assert row["neighbourhood_inhabitants"] == 12245


def test_a_sparse_listing_still_becomes_a_row():
    row = parse_listing(
        listing(Price={}, FastView={}, ObjectInsights=None, Status="Available"), {}, {}
    )
    assert row["price"] is None
    assert row["price_type"] == "on_request"
    assert row["status"] == "none"
    assert row["listing_nr_of_views"] is None


def test_a_listing_belongs_to_the_nearest_area_in_reach():
    assert matching_area(LISTING, [DEN_HAAG, ROTTERDAM]) is ROTTERDAM
    between = listing(Coordinates={"Latitude": 51.99, "Longitude": 4.39})
    assert matching_area(between, [ROTTERDAM, DEN_HAAG]) in (ROTTERDAM, DEN_HAAG)
    far = listing(Coordinates={"Latitude": 53.2, "Longitude": 6.5})
    assert matching_area(far, [ROTTERDAM]) is None
    assert matching_area(listing(OfferingType="Rental"), [ROTTERDAM]) is None
    assert matching_area(listing(Coordinates=None), [ROTTERDAM]) is None


class FakeClient:
    def __init__(self, listings: dict, blocked_at: int | None = None):
        self.listings, self.blocked_at, self.asked = listings, blocked_at, []

    def listing(self, listing_id):
        self.asked.append(listing_id)
        if listing_id == self.blocked_at:
            raise FundaBlockedError("403")
        return self.listings.get(listing_id)

    def agent(self, listing_id):
        return {}

    def neighbourhood(self, identifier):
        return {}


@pytest.fixture
def database(monkeypatch):
    class Database:
        position = None
        rows: list = []

    database = Database()
    database.rows = []
    monkeypatch.setattr(funda, "load_position", lambda conn: database.position)
    monkeypatch.setattr(
        funda,
        "save_position",
        lambda conn, last_id: setattr(
            database, "position", (last_id, datetime.datetime.now())
        ),
    )
    monkeypatch.setattr(
        funda,
        "store_results",
        lambda rows, table, conn: database.rows.extend(copy.deepcopy(rows)),
    )
    database.watched = {}
    monkeypatch.setattr(
        funda,
        "watch",
        lambda conn, i, price, status: database.watched.update({i: (price, status)}),
    )
    monkeypatch.setattr(
        funda,
        "load_due",
        lambda conn, before, limit: [
            (i, *seen)
            for i, seen in database.watched.items()
            if seen[1] not in funda.FINAL_STATUSES
        ][:limit],
    )
    return database


def numbered(*ids) -> dict:
    return {i: listing(Identifiers={"GlobalId": i}) for i in ids}


def test_the_walk_steps_over_gaps_and_continues_from_the_last_listing(database):
    first = FakeClient(numbered(101, 104))
    result = funda.track([ROTTERDAM], None, start_after_id=100, client=first)
    assert result.reached_end
    assert [row["listing_id"] for row in database.rows] == ["101", "104"]
    assert database.position[0] == 104

    second = FakeClient(numbered(101, 104, 106))
    funda.track([ROTTERDAM], None, start_after_id=0, client=second)
    assert second.asked[0] == 105
    assert database.position[0] == 106


def test_a_run_is_bounded(database):
    client = FakeClient(numbered(*range(1, 50)))
    result = funda.track([ROTTERDAM], None, start_after_id=0, max_ids=10, client=client)
    assert (result.asked, database.position[0]) == (10, 10)
    assert not result.reached_end


def test_a_block_fails_the_run_but_keeps_what_was_found(database):
    client = FakeClient(numbered(1, 2, 3, 4), blocked_at=3)
    with pytest.raises(FundaBlockedError):
        funda.track([ROTTERDAM], None, start_after_id=0, client=client)
    assert [row["listing_id"] for row in database.rows] == ["1", "2"]
    assert database.position[0] == 2


def test_a_quiet_holiday_passes_but_a_quiet_fortnight_fails(database):
    now = datetime.datetime.now()
    database.position = (100, now - datetime.timedelta(days=2))
    funda.track([ROTTERDAM], None, start_after_id=0, client=FakeClient({}))

    database.position = (100, now - datetime.timedelta(days=14))
    with pytest.raises(RuntimeError, match="No new listing"):
        funda.track([ROTTERDAM], None, start_after_id=0, client=FakeClient({}))


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_is_not_retried(monkeypatch, status):
    client = funda.FundaClient(delay=0)
    calls = []

    class Response:
        status_code, text = status, "no token provided"

    monkeypatch.setattr(
        client._session, "get", lambda *a, **k: calls.append(1) or Response()
    )
    with pytest.raises(FundaBlockedError):
        client.listing(1)
    assert len(calls) == 1


def test_a_new_home_is_watched_and_a_price_drop_adds_a_row(database):
    funda.track([ROTTERDAM], None, start_after_id=0, client=FakeClient(numbered(1, 2)))
    assert set(database.watched) == {1, 2}

    listings = numbered(1, 2)
    listings[2]["Price"]["NumericSellingPrice"] = 950000
    result = funda.recheck(None, client=FakeClient(listings))
    assert (result.checked, result.price_changed, result.status_changed) == (2, 1, 0)
    assert [(r["listing_id"], r["price"]) for r in database.rows] == [
        ("1", 985000),
        ("2", 985000),
        ("2", 950000),
    ]

    # The new price is now the known one.
    assert funda.recheck(None, client=FakeClient(listings)).price_changed == 0


def test_a_home_is_followed_until_it_is_sold_or_removed(database):
    funda.track([ROTTERDAM], None, start_after_id=0, client=FakeClient(numbered(1, 2)))
    sold = {1: listing(Identifiers={"GlobalId": 1}, Status="Sold")}
    result = funda.recheck(None, client=FakeClient(sold))
    assert (result.status_changed, result.gone) == (1, 1)
    assert database.rows[-1]["status"] == "sold"
    assert funda.recheck(None, client=FakeClient(sold)).checked == 0
