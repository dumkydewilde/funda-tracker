Follow new listings on Funda around one or more postal codes and store them in a Postgres database.

Funda's search only answers its own app these days, but a single listing can still be looked up by id, and ids are handed out in order. So the tracker asks for each id after the last one it saw, keeps the homes for sale within reach of your postal codes, and remembers where it stopped. That is about 1,300 small requests a day, one per second.

1. Set up your Postgres database, e.g. with [DBngin](https://dbngin.com/) locally or anywhere else
2. Set environment variables for your Postgres `HOST`, `USER` and `PASSWORD`
3. `git clone https://github.com/dumkydewilde/funda-tracker.git && cd funda-tracker`
4. `uv run python -m fundatracker --area 1012,52.373,4.893 --km_radius 5 --start_after_id 8269000`

Among other things this will return:
- Object type (apartment, house, parking, land, etc.)
- Price and energy label
- Floor area and plot area in m2
- Status (none, sold, sold_under_reservation, etc.)
- Neighbourhood stats (inhabitants, avg. asking price)
- Listing insights (saves, views)

## Command line options
| arg | description |
| --- | ---- |
| `--area` | `postal_code,latitude,longitude` of the centre; repeat for more areas |
| `--km_radius` | distance from each centre, 15 by default |
| `--start_after_id` | where the very first run starts: the GlobalId of a recent listing |
| `--max_ids` | most ids to ask for in one run, 4000 by default |
| `--recheck_days` | look up each stored home again after this many days, 7 by default |
| `--max_checks` | most homes to look up again in one run, 1000 by default |

A home gets a row when it is new, and another each time its price or status changes. It is followed until it is sold or removed.

NB. This is just a tool for convenience, so treat it as if you were a regular browser of the site.

## Development

### Setup
```bash
# Clone the repository
git clone https://github.com/dumkydewilde/funda-tracker.git
cd funda-tracker

# Install dependencies with uv
uv sync --extra dev

# Install pre-commit hooks
uv run pre-commit install
```

### Development Commands
```bash
# Run tests
make test
# or
uv run pytest

# Run linting and formatting
make check
# or
uv run ruff check . && uv run ruff format .

# Test pre-commit hooks
make pre-commit-test
# or
uv run pre-commit run --all-files
```

### Pre-commit Hooks
This project uses pre-commit hooks that will run automatically before each commit:
- **ruff** - Fast Python linter and formatter
- **pytest** - Run all tests
- **General hooks** - Check YAML, remove trailing whitespace, etc.

The hooks ensure code quality and that all tests pass before code is committed.
