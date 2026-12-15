"""League-wide, regular-season leaderboards. Year is the season's starting year."""
from math import isfinite

import requests


NBA_STATS = "https://site.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete"
NHL_STATS = "https://api-web.nhle.com/v1/skater-stats-leaders"

NBA_CATEGORIES = (
    ("points", "Points per game", "PPG", "offensive", "avgPoints"),
    ("assists", "Assists per game", "APG", "offensive", "avgAssists"),
    ("rebounds", "Rebounds per game", "RPG", "general", "avgRebounds"),
    ("steals", "Steals per game", "SPG", "defensive", "avgSteals"),
    ("blocks", "Blocks per game", "BPG", "defensive", "avgBlocks"),
)
NHL_CATEGORIES = (
    ("points", "Total points", "PTS", "points"),
    ("goals", "Total goals", "G", "goals"),
    ("assists", "Total assists", "A", "assists"),
    ("power-play-goals", "Total power-play goals", "PPG", "goalsPp"),
)


def fetch_json(url):
    response = requests.get(url, timeout=(6, 25))
    response.raise_for_status()
    return response.json()


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing player name or team")
    return value.strip()


def _row(player_id, name, team, value):
    if not str(player_id).isdigit() or int(player_id) <= 0:
        raise ValueError("Missing or invalid player id")
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        raise ValueError("Missing or invalid player statistic")
    return {"id": str(player_id), "name": _text(name), "team": _text(team), "value": value}


def _category(key, label, unit, rows):
    # Keep provider ordering, including its ordering of athletes tied for tenth.
    if len(rows) != 10 or len({row["id"] for row in rows}) != 10:
        raise ValueError(f"Expected ten distinct players for {key}")
    if any(a["value"] < b["value"] for a, b in zip(rows, rows[1:])):
        raise ValueError(f"Unsorted results for {key}")
    return {"id": key, "label": label, "unit": unit, "rows": rows}


def _nba_row(entry, group, index):
    athlete = entry["athlete"]
    teams = [team for team in athlete["teams"] if str(team["id"]) == str(athlete["teamId"])]
    if len(teams) != 1:
        raise ValueError("No unique current team for NBA athlete")
    stats = next((item for item in entry["categories"] if item["name"] == group), None)
    if not stats or index >= len(stats["values"]) or index >= len(stats["totals"]):
        raise ValueError(f"Missing NBA statistic in {group}")
    row = _row(athlete["id"], athlete["displayName"], teams[0]["abbreviation"], stats["values"][index])
    # ESPN's displayed string uses half-up rounding (e.g. 3.25 becomes 3.3).
    display = float(_text(stats["totals"][index]))
    if not isfinite(display) or display < 0 or abs(display - row["value"]) > .05001:
        raise ValueError("Inconsistent ESPN player average")
    row["value"] = display
    return row


def collect_nba_leaders(year: int, fetch=fetch_json):
    # ESPN uses the season ending year and supplies its own player qualification rules.
    season = year + 1
    categories = []
    for key, label, unit, group, stat in NBA_CATEGORIES:
        data = fetch(f"{NBA_STATS}?season={season}&seasontype=2&sort={group}.{stat}:desc&limit=10")
        requested = data["requestedSeason"]
        if requested["year"] != season or requested["type"]["type"] != 2:
            raise ValueError("Unexpected NBA season or phase")
        names = next((item["names"] for item in data["categories"] if item["name"] == group), [])
        if names.count(stat) != 1:
            raise ValueError(f"Missing or ambiguous NBA column {stat}")
        index = names.index(stat)
        rows = [_nba_row(entry, group, index) for entry in data["athletes"][:10]]
        categories.append(_category(key, label, unit, rows))
    source = {"name": "ESPN", "url": f"https://www.espn.com/nba/stats/player/_/season/{season}/seasontype/2"}
    return {"source": source, "categories": categories}


def collect_nhl_leaders(year: int, fetch=fetch_json):
    # The NHL endpoint encodes the season and regular-season game type in the path.
    season = f"{year}{year + 1}"
    fields = ",".join(category[3] for category in NHL_CATEGORIES)
    data = fetch(f"{NHL_STATS}/{season}/2?categories={fields}&limit=10")
    categories = []
    for key, label, unit, stat in NHL_CATEGORIES:
        rows = []
        for player in data[stat][:10]:
            name = " ".join(_text(player[part]["default"]) for part in ("firstName", "lastName"))
            if type(player["value"]) is not int:
                raise ValueError(f"Expected a whole number for NHL {stat}")
            rows.append(_row(player["id"], name, player["teamAbbrev"], player["value"]))
        categories.append(_category(key, label, unit, rows))
    source = {"name": "NHL", "url": f"https://www.nhl.com/stats/skaters?seasonFrom={season}&seasonTo={season}&gameType=2"}
    return {"source": source, "categories": categories}
