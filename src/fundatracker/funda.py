"""Follow new Funda listings by walking their ids.

Funda's search API only answers its own app: since August 2026 it wants a Firebase App
Check token, which Google issues to a genuine installed app. Looking up one listing by id
needs no token, and ids are handed out in order, so new listings are found by asking for
each id after the last one seen. About 1,300 ids are issued a day and roughly one in seven
does not exist. The approach comes from pyfunda (https://github.com/0xMH/pyfunda).

Homes already stored are looked up again every so often, which adds a row to the table
when the price or status changed.
"""

import datetime
import logging
import math
import re
import time
import uuid
from dataclasses import dataclass, field

import xxhash
from curl_cffi import requests

DETAIL_URL = "https://listing-detail-page.funda.io/api/v4/listing/object/nl/{id}"
SUMMARY_URL = "https://listing-detail-summary.funda.io/api/v1/listing/nl/{id}"
NEIGHBOURHOOD_URL = (
    "https://marketinsights.funda.io/v2/LocalInsights/preview/{neighbourhood}"
)
# The API turns away browsers; these are the headers Funda's Android app sends.
HEADERS = {
    "user-agent": "Dart/3.11 (dart:io)",
    "x-funda-app-platform": "android",
    "x-funda-app-version": "7.14.11",
    "content-type": "application/json",
    "accept-encoding": "gzip",
}

# This many missing ids in a row is the end of the list. Inside it, gaps are 1 or 2 long.
END_OF_LIST = 60
# Funda publishes nothing on some holidays, but never for this long.
MAX_QUIET_DAYS = 7
BATCH_SIZE = 50

# A home with one of these statuses is no longer looked up. "gone" is ours: Funda has
# removed the listing.
FINAL_STATUSES = ("sold", "rented", "gone")

run_id = str(uuid.uuid4())


class FundaBlockedError(RuntimeError):
    """Funda refuses the request, so asking for the next listing will not help."""


@dataclass(frozen=True)
class Area:
    """The surroundings of a postal code: listings within ``km_radius`` of its centre."""

    postal_code: str
    latitude: float
    longitude: float
    km_radius: float = 15

    def distance_km(self, latitude: float, longitude: float) -> float:
        lat1, lat2 = math.radians(self.latitude), math.radians(latitude)
        half_dlat = (lat2 - lat1) / 2
        half_dlon = math.radians(longitude - self.longitude) / 2
        a = (
            math.sin(half_dlat) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin(half_dlon) ** 2
        )
        return 2 * 6371 * math.asin(math.sqrt(a))


def get_funda_schema():
    return {
        "id": "VARCHAR(100) PRIMARY KEY",
        "agent_id": "VARCHAR(100)",
        "agent_url": "VARCHAR(500)",
        "listing_id": "VARCHAR(100)",
        "agent_name": "VARCHAR(500)",
        "agent_association": "VARCHAR(500)",
        "address_country": "VARCHAR(100)",
        "address_province": "VARCHAR(100)",
        "address_city": "VARCHAR(100)",
        "address_neighbourhood": "VARCHAR(100)",
        "address_municipality": "VARCHAR(100)",
        "address_house_number": "VARCHAR(100)",
        "address_house_number_suffix": "VARCHAR(100)",
        "address_postal_code": "VARCHAR(100)",
        "address_street_name": "VARCHAR(500)",
        "number_of_bedrooms": "INTEGER",
        "number_of_rooms": "INTEGER",
        "object_type": "VARCHAR(100)",
        "energy_label": "VARCHAR(100)",
        "floor_area": "INTEGER",
        "plot_area": "INTEGER",
        "publish_date": "TIMESTAMP",
        "url_path": "VARCHAR(500)",
        "status": "VARCHAR(100)",
        "price": "INTEGER",
        "price_type": "VARCHAR(100)",
        "price_condition": "VARCHAR(100)",
        "placement_type": "VARCHAR(100)",
        "availability": "VARCHAR(100)",
        "amenities": "VARCHAR(1000)",
        "construction_date_range": "VARCHAR(100)",
        "construction_period": "VARCHAR(100)",
        "construction_type": "VARCHAR(100)",
        "handover_date_range": "VARCHAR(100)",
        "offering_type": "VARCHAR(100)",
        "project": "VARCHAR(100)",
        "sale_date_range": "VARCHAR(100)",
        "selected_area": "VARCHAR(100)",
        "description": "VARCHAR",
        "description_tags": "VARCHAR(1000)",
        "zoning": "VARCHAR(100)",
        "surrounding": "VARCHAR(1000)",
        "exterior_space_garden_size": "VARCHAR(100)",
        "exterior_space_type": "VARCHAR(100)",
        "exterior_space_garden_orientation": "VARCHAR(100)",
        "garage_capacity": "VARCHAR(100)",
        "garage_type": "VARCHAR(100)",
        "neighbourhood_inhabitants": "INTEGER",
        "neighbourhood_avg_askingprice_m2": "INTEGER",
        "neighbourhood_families_with_children_pct": "REAL",
        "listing_nr_of_saves": "INTEGER",
        "listing_nr_of_views": "INTEGER",
        "search_query": "VARCHAR(500)",
        "_processing_time": "TIMESTAMP",
        "_run_id": "VARCHAR(100)",
    }


def get_walk_schema():
    return {
        "name": "VARCHAR(50) PRIMARY KEY",
        "last_id": "BIGINT",
        "found_at": "TIMESTAMP",
    }


def get_watch_schema():
    return {
        "listing_id": "BIGINT PRIMARY KEY",
        "price": "BIGINT",
        "status": "VARCHAR(255)",
        "checked_at": "TIMESTAMP",
    }


class FundaClient:
    """Asks for one thing at a time, with a pause before each request."""

    def __init__(self, delay: float = 1.0, attempts: int = 3):
        self.delay = delay
        self.attempts = attempts
        self._session = requests.Session()
        self._neighbourhoods: dict[str, dict] = {}

    def _get(self, url: str) -> dict | None:
        """The JSON at ``url``, or None when Funda has nothing there."""
        for attempt in range(1, self.attempts + 1):
            time.sleep(self.delay * attempt)
            try:
                res = self._session.get(url, headers=HEADERS, timeout=20)
            except requests.exceptions.RequestException:
                if attempt == self.attempts:
                    raise
                continue
            if res.status_code == 200:
                return res.json()
            if res.status_code in (204, 404):
                return None
            if res.status_code in (401, 403, 429):
                raise FundaBlockedError(
                    f"Funda answered {res.status_code} for {url}: {res.text[:200]}"
                )
            if attempt == self.attempts:
                raise RuntimeError(f"Funda answered {res.status_code} for {url}")
        raise AssertionError("unreachable")

    def listing(self, listing_id: int) -> dict | None:
        return self._get(DETAIL_URL.format(id=listing_id))

    def agent(self, listing_id: int) -> dict:
        """Name and page of the selling agent, which only the summary carries."""
        summary = self._get(SUMMARY_URL.format(id=listing_id)) or {}
        return (summary.get("brokers") or [{}])[0]

    def neighbourhood(self, identifier: str) -> dict:
        """Statistics for a neighbourhood such as ``rotterdam/tarwewijk``."""
        if not identifier:
            return {}
        if identifier not in self._neighbourhoods:
            url = NEIGHBOURHOOD_URL.format(neighbourhood=identifier)
            self._neighbourhoods[identifier] = self._get(url) or {}
        return self._neighbourhoods[identifier]


def _number(text) -> int | None:
    """``"1.551 m²"`` -> 1551"""
    match = re.match(r"\s*(\d[\d.]*)", str(text or ""))
    return int(match[1].replace(".", "")) if match else None


def _snake_case(text) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", text or "").lower()


def _characteristic(listing: dict, wanted_id: str) -> str | None:
    """The value of one of the (nested) characteristics on a listing's page."""
    queue = [
        item
        for section in listing.get("KenmerkSections") or []
        for item in section.get("KenmerkenList") or []
    ]
    while queue:
        item = queue.pop()
        if item.get("Id") == wanted_id:
            return item.get("Value")
        queue.extend(item.get("KenmerkenList") or [])
    return None


def _price_type(price: dict) -> str:
    if price.get("IsAuction"):
        return "auction"
    return "regular" if price.get("NumericSellingPrice") else "on_request"


def _price_condition(price: dict) -> str:
    text = price.get("SellingPrice") or ""
    if "k.k." in text:
        return "kosten_koper"
    return "vrij_op_naam" if "v.o.n." in text else "unknown"


def _energy_label(label: str | None) -> str | None:
    """The app writes A++ as ``A2``; stored rows have the pluses."""
    match = re.fullmatch(r"A(\d)", label or "")
    return "A" + "+" * int(match[1]) if match else label or None


def parse_status(listing: dict) -> str:
    status = _snake_case(listing.get("Status"))
    # Rows from the search API call an available listing "none".
    return "none" if status == "available" else status


def parse_listing(listing: dict, agent: dict, neighbourhood: dict) -> dict:
    """One listing as a row for the ``funda`` table."""
    address = listing["AddressDetails"]
    price = listing.get("Price") or {}
    fast_view = listing.get("FastView") or {}
    insights = listing.get("ObjectInsights") or {}
    tracking = (listing.get("Tracking") or {}).get("Values") or {}
    return {
        "listing_id": str(listing["Identifiers"]["GlobalId"]),
        "agent_id": str(agent.get("officeId") or tracking.get("broker_id") or ""),
        "agent_url": (agent.get("officePageUrl") or "").removeprefix("~"),
        "agent_name": agent.get("name") or "",
        "agent_association": (tracking.get("broker_association") or "").upper(),
        "address_country": "NL",
        "address_province": address.get("Province") or "",
        "address_city": address.get("City") or "",
        "address_neighbourhood": address.get("NeighborhoodName") or "",
        "address_house_number": address.get("HouseNumber") or "",
        "address_house_number_suffix": address.get("HouseNumberExtension") or "",
        "address_postal_code": address.get("PostCode") or "",
        "address_street_name": address.get("StreetName") or "",
        "number_of_bedrooms": _number(fast_view.get("NumberOfBedrooms")),
        "number_of_rooms": _number(_characteristic(listing, "indeling-totalrooms")),
        "object_type": _snake_case(listing.get("ObjectType")) or None,
        "energy_label": _energy_label(fast_view.get("EnergyLabel")),
        "floor_area": _number(fast_view.get("LivingArea")),
        "plot_area": _number(fast_view.get("PlotArea")),
        "publish_date": listing.get("PublicationDate"),
        "url_path": listing["Urls"]["FriendlyUrl"]["RelativeUrl"],
        "status": parse_status(listing),
        "price": price.get("NumericSellingPrice"),
        "price_type": _price_type(price),
        "price_condition": _price_condition(price),
        "construction_type": "resale"
        if listing.get("ConstructionType") == "ExistingConstruction"
        else "newly_built",
        "offering_type": "{buy}",
        "description": (listing.get("ListingDescription") or {}).get("Description")
        or "",
        "neighbourhood_inhabitants": neighbourhood.get("inhabitants"),
        "neighbourhood_avg_askingprice_m2": neighbourhood.get(
            "averageAskingPricePerM2"
        ),
        "neighbourhood_families_with_children_pct": neighbourhood.get(
            "familiesWithChildren"
        ),
        "listing_nr_of_views": _number(insights.get("Views")),
        "listing_nr_of_saves": _number(insights.get("Saves")),
    }


def matching_area(listing: dict, areas: list[Area]) -> Area | None:
    """The nearest area a listing for sale falls in."""
    if listing.get("OfferingType") != "Sale":
        return None
    coordinates = listing.get("Coordinates") or {}
    latitude, longitude = coordinates.get("Latitude"), coordinates.get("Longitude")
    if latitude is None or longitude is None:
        return None
    distances = [(area.distance_km(latitude, longitude), area) for area in areas]
    near = [pair for pair in distances if pair[0] <= pair[1].km_radius]
    return min(near, key=lambda pair: pair[0])[1] if near else None


def store_results(results, table, conn):
    cursor = conn.cursor()
    for result in results:
        data = {
            "id": xxhash.xxh64(
                "~~".join([str(x) for x in result.values()])
            ).hexdigest(),
            **result,
            "_processing_time": str(datetime.datetime.now()),
            "_run_id": run_id,
        }
        query = f"""
            INSERT INTO {table}({", ".join(data.keys())})
            VALUES({", ".join(["%s"] * len(data.keys()))})
            ON CONFLICT (id) DO NOTHING
        """
        cursor.execute(query, tuple(data.values()))


def load_position(conn) -> tuple[int, datetime.datetime] | None:
    """The newest id found so far, and when it was found."""
    cursor = conn.cursor()
    cursor.execute("SELECT last_id, found_at FROM funda_walk WHERE name = 'listings'")
    return cursor.fetchone()


def save_position(conn, last_id: int) -> None:
    conn.cursor().execute(
        """
        INSERT INTO funda_walk(name, last_id, found_at) VALUES('listings', %s, %s)
        ON CONFLICT (name) DO UPDATE
        SET last_id = EXCLUDED.last_id, found_at = EXCLUDED.found_at
        """,
        (last_id, datetime.datetime.now()),
    )


def watch(conn, listing_id: int, price: int | None, status: str) -> None:
    """Remember what a listing looked like just now."""
    conn.cursor().execute(
        """
        INSERT INTO funda_watch(listing_id, price, status, checked_at)
        VALUES(%s, %s, %s, %s)
        ON CONFLICT (listing_id) DO UPDATE
        SET price = EXCLUDED.price, status = EXCLUDED.status,
            checked_at = EXCLUDED.checked_at
        """,
        (listing_id, price, status, datetime.datetime.now()),
    )


def watch_stored_listings(conn, since: datetime.date) -> None:
    """Start watching the homes stored since ``since`` that are not watched yet."""
    conn.cursor().execute(
        """
        INSERT INTO funda_watch(listing_id, price, status, checked_at)
        SELECT listing_id, price, status, seen_at FROM (
            SELECT DISTINCT ON (listing_id) listing_id::bigint AS listing_id,
                price::bigint AS price, status, _processing_time::timestamp AS seen_at
            FROM funda
            WHERE _processing_time::timestamp >= %s
            ORDER BY listing_id, _processing_time::timestamp DESC
        ) AS latest
        ON CONFLICT (listing_id) DO NOTHING
        """,
        (since,),
    )


def load_due(conn, checked_before: datetime.datetime, limit: int) -> list[tuple]:
    """Watched listings not looked up lately, longest ago first: id, price, status."""
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT listing_id, price, status FROM funda_watch
        WHERE checked_at < %s AND status <> ALL(%s)
        ORDER BY checked_at LIMIT %s
        """,
        (checked_before, list(FINAL_STATUSES), limit),
    )
    return cursor.fetchall()


@dataclass
class WalkResult:
    last_id: int
    asked: int = 0
    found: int = 0
    stored: int = 0
    reached_end: bool = False
    pending: list[dict] = field(default_factory=list, repr=False)


def track(
    areas: list[Area],
    connection,
    *,
    start_after_id: int,
    max_ids: int = 4000,
    client: FundaClient | None = None,
) -> WalkResult:
    """Store every new listing for sale in ``areas``.

    Continues after the newest id of the previous run; ``start_after_id`` is only for the
    first. ``max_ids`` bounds one run, and the next picks up where it stopped.
    """
    client = client or FundaClient()
    position = load_position(connection)
    walk = WalkResult(last_id=position[0] if position else start_after_id)
    listing_id = walk.last_id
    missing_in_a_row = 0

    def save() -> None:
        # Rows first: stopping in between repeats a few listings instead of losing them.
        store_results(walk.pending, "funda", connection)
        for row in walk.pending:
            watch(connection, int(row["listing_id"]), row["price"], row["status"])
        walk.stored += len(walk.pending)
        walk.pending.clear()
        save_position(connection, walk.last_id)

    unsaved = 0
    try:
        while walk.asked < max_ids:
            listing_id += 1
            walk.asked += 1
            listing = client.listing(listing_id)
            if listing is None:
                missing_in_a_row += 1
                if missing_in_a_row >= END_OF_LIST:
                    walk.reached_end = True
                    break
                continue
            missing_in_a_row = 0
            area = matching_area(listing, areas)
            if area is not None:
                neighbourhood = listing["AddressDetails"].get("NeighborhoodIdentifier")
                row = parse_listing(
                    listing,
                    client.agent(listing_id),
                    client.neighbourhood(neighbourhood),
                )
                row["search_query"] = f"{area.postal_code}~{area.km_radius:g}~new"
                walk.pending.append(row)
            walk.found += 1
            walk.last_id = listing_id
            unsaved += 1
            if unsaved >= BATCH_SIZE:
                save()
                unsaved = 0
                logging.info(
                    "At id %d: %d found, %d stored", listing_id, walk.found, walk.stored
                )
    finally:
        if unsaved:
            save()

    if walk.found == 0 and position:
        quiet = datetime.datetime.now() - position[1]
        if quiet > datetime.timedelta(days=MAX_QUIET_DAYS):
            raise RuntimeError(
                f"No new listing after id {walk.last_id} in {quiet.days} days. "
                "Funda probably changed how it numbers or serves listings."
            )
    logging.info(
        "Asked for %d ids: %d found, %d stored", walk.asked, walk.found, walk.stored
    )
    return walk


@dataclass
class RecheckResult:
    checked: int = 0
    price_changed: int = 0
    status_changed: int = 0
    gone: int = 0


def recheck(
    connection,
    *,
    every_days: float = 7,
    max_checks: int = 1000,
    client: FundaClient | None = None,
) -> RecheckResult:
    """Look up stored homes again and add a row for each new price or status.

    A home comes up once every ``every_days``, or less often when more than ``max_checks``
    are due per run.
    """
    client = client or FundaClient()
    result = RecheckResult()
    before = datetime.datetime.now() - datetime.timedelta(days=every_days)
    for listing_id, old_price, old_status in load_due(connection, before, max_checks):
        listing = client.listing(listing_id)
        result.checked += 1
        if listing is None:
            result.gone += 1
            watch(connection, listing_id, old_price, "gone")
            continue
        price = (listing.get("Price") or {}).get("NumericSellingPrice")
        status = parse_status(listing)
        if (price, status) != (old_price, old_status):
            result.price_changed += price != old_price
            result.status_changed += status != old_status
            neighbourhood = listing["AddressDetails"].get("NeighborhoodIdentifier")
            row = parse_listing(
                listing, client.agent(listing_id), client.neighbourhood(neighbourhood)
            )
            row["search_query"] = "recheck"
            store_results([row], "funda", connection)
        watch(connection, listing_id, price, status)
    logging.info("Rechecked stored homes: %s", result)
    return result
