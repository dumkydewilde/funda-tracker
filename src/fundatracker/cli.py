import argparse
import logging
import os

from . import utils
from .funda import (
    Area,
    get_funda_schema,
    get_walk_schema,
    get_watch_schema,
    recheck,
    track,
)


def parse_area(value: str) -> tuple[str, float, float]:
    postal_code, latitude, longitude = value.split(",")
    return postal_code, float(latitude), float(longitude)


def cli():
    parser = argparse.ArgumentParser(
        description="Store new Funda listings around one or more postal codes."
    )
    parser.add_argument(
        "--area",
        type=parse_area,
        action="append",
        required=True,
        metavar="POSTAL_CODE,LAT,LON",
        help="e.g. 1012,52.373,4.893; repeat for more areas",
    )
    parser.add_argument("--km_radius", type=float, default=15)
    parser.add_argument(
        "--start_after_id",
        type=int,
        required=True,
        help="first run only: the id of a recent listing (GlobalId)",
    )
    parser.add_argument("--max_ids", type=int, default=4000)
    parser.add_argument("--recheck_days", type=float, default=7)
    parser.add_argument("--max_checks", type=int, default=1000)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    connection = utils.get_database_connection(
        db_name="funda",
        db_user=os.environ.get("USER"),
        db_password=os.environ.get("PASSWORD"),
        db_host=os.environ.get("HOST"),
    )
    utils.db_setup("funda", get_funda_schema(), connection)
    utils.db_setup("funda_walk", get_walk_schema(), connection)
    utils.db_setup("funda_watch", get_watch_schema(), connection)
    track(
        [Area(*area, km_radius=args.km_radius) for area in args.area],
        connection,
        start_after_id=args.start_after_id,
        max_ids=args.max_ids,
    )
    recheck(connection, every_days=args.recheck_days, max_checks=args.max_checks)
