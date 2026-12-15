"""Division I player histories joined by ESPN athlete ID, across transfers."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from math import ceil, isfinite
from urllib.parse import urlsplit

from app.college_schedule import STANDINGS, SUBDIVISIONS, _schools
from app.sport_schedules import fetch_json, utc_now


_DIRECTORY = "https://site.api.espn.com/apis/common/v3/sports/football/college-football/statistics/byathlete"
_ROWS = "/v2/sports/football/leagues/college-football/seasons"
_LIMIT = 500
# ESPN publishes some categories even when a player never attempted a play.
# Keep a reported zero within an active category, and leave missing values null.
_FIELDS = (
    ("general", "Games & fumbles", (
        ("gamesPlayed", "GP", "Games played"),
        ("fumbles", "FUM", "Fumbles"),
        ("fumblesLost", "LOST", "Fumbles lost"),
        ("fumblesForced", "FF", "Forced fumbles"),
        ("fumblesRecovered", "FR", "Fumble recoveries"),
    )),
    ("passing", "Passing", (
        ("completions", "CMP", "Completions"),
        ("passingAttempts", "ATT", "Pass attempts"),
        ("passingYards", "YDS", "Passing yards"),
        ("passingTouchdowns", "TD", "Passing touchdowns"),
        ("interceptions", "INT", "Interceptions thrown"),
        ("sacks", "SCK", "Times sacked"),
    )),
    ("rushing", "Rushing", (
        ("rushingAttempts", "CAR", "Carries"),
        ("rushingYards", "YDS", "Rushing yards"),
        ("rushingTouchdowns", "TD", "Rushing touchdowns"),
        ("longRushing", "LNG", "Longest run"),
    )),
    ("receiving", "Receiving", (
        ("receptions", "REC", "Receptions"),
        ("receivingYards", "YDS", "Receiving yards"),
        ("receivingTouchdowns", "TD", "Receiving touchdowns"),
        ("longReception", "LNG", "Longest reception"),
    )),
    ("defensive", "Defense", (
        ("totalTackles", "TKL", "Total tackles"),
        ("soloTackles", "SOLO", "Solo tackles"),
        ("tacklesForLoss", "TFL", "Tackles for loss"),
        ("sacks", "SCK", "Sacks"),
        ("interceptions", "INT", "Defensive interceptions"),
        ("passesDefended", "PD", "Passes defended"),
    )),
    ("kicking", "Kicking", (
        ("fieldGoalsMade", "FGM", "Field goals made"),
        ("fieldGoalAttempts", "FGA", "Field goal attempts"),
        ("extraPointsMade", "XPM", "Extra points made"),
        ("extraPointAttempts", "XPA", "Extra point attempts"),
    )),
    ("punting", "Punting", (
        ("punts", "PUNTS", "Punts"),
        ("puntYards", "YDS", "Punt yards"),
        ("puntsInside20", "IN20", "Punts inside the 20"),
        ("longPunt", "LNG", "Longest punt"),
    )),
    ("returning", "Returns", (
        ("kickReturns", "KR", "Kickoff returns"),
        ("kickReturnYards", "YDS", "Kickoff return yards"),
        ("kickReturnTouchdowns", "TD", "Kickoff return touchdowns"),
        ("puntReturns", "PR", "Punt returns"),
        ("puntReturnYards", "YDS", "Punt return yards"),
        ("puntReturnTouchdowns", "TD", "Punt return touchdowns"),
    )),
)

_GROUPS = [{"id": key, "label": label, "columns": [
    {"key": field, "label": short, "title": title} for field, short, title in columns
]} for key, label, columns in _FIELDS]


def _totals(item, year, phase):
    athlete_id = urlsplit(item["athlete"]["$ref"]).path.rsplit("/", 1)[-1]
    if not athlete_id.removeprefix("-").isdigit() or urlsplit(item["$ref"]).path != (
        f"{_ROWS}/{year}/types/{phase}/athletes/{athlete_id}/statistics/0"
    ):
        raise ValueError("Unexpected college player season, phase or source")
    raw = {g["name"]: {s["name"]: s.get("value") for s in g["stats"]}
           for g in item["splits"]["categories"]}
    if "defensiveInterceptions" in raw:
        raw.setdefault("defensive", {}).update(raw["defensiveInterceptions"])
    results = {}
    for key, _, columns in _FIELDS:
        if key not in raw:
            continue
        values = [raw[key].get(field) for field, _, _ in columns]
        if any(v is not None and (type(v) not in (int, float) or not isfinite(v)) for v in values):
            raise ValueError("Non-numeric college player total")
        if any(values):
            results[key] = [int(v) if isinstance(v, float) and v.is_integer() else v for v in values]
    return athlete_id, results


def _page(fetch, year, phase, group, kind, page):
    if kind == "stats":
        data = fetch(f"https://sports.core.api.espn.com{_ROWS}/{year}/types/{phase}/statistics/0/"
                     f"byathlete?groupId={group}&limit={_LIMIT}&page={page}")
        paging = data["pageIndex"], data["pageSize"], data["pageCount"], data["count"]
        pairs = [_totals(row, year, phase) for row in data["items"]]
    else:
        # ESPN rounds this directory's season phase up to postseason for college
        # football, so use it for identity only. Totals come from the exact phase.
        data = fetch(f"{_DIRECTORY}?season={year}&seasontype={phase}&conference={group}"
                     f"&isqualified=false&limit={_LIMIT}&page={page}")
        if data["requestedSeason"]["year"] != year:
            raise ValueError("Unexpected college player directory year")
        p = data["pagination"]
        paging = p["page"], p["limit"], p["pages"], p["count"]
        pairs = []
        for entry in data["athletes"]:
            a = entry["athlete"]
            pairs.append((str(a["id"]), (a.get("displayName"), (a.get("position") or {}).get("abbreviation") or "",
                                          str(a.get("teamId") or ""))))
    index, limit, pages, count = paging
    if (index != page or limit != _LIMIT or not 1 <= pages <= 40 or pages != ceil(count / _LIMIT)
            or len(pairs) != min(_LIMIT, count - (page - 1) * _LIMIT)):
        raise ValueError("Incomplete college player page")
    return pages, count, pairs


def _batch(fetch, year, phase, group, kind):
    def read(page):
        return _page(fetch, year, phase, group, kind, page)

    pages, count, pairs = read(1)
    records = dict(pairs)
    # Convert pages to compact records inside each worker, bounding memory even
    # though the source includes hundreds of statistics per player.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for n, total, other in pool.map(read, range(2, pages + 1)):
            if n != pages or count != total:
                raise ValueError("College player count changed during collection")
            records.update(other)
    if len(records) != count:
        raise ValueError("Duplicate college athlete within a subdivision")
    return records


def _collect_season(board, year, fetch):
    current = str(year) == board["season"]
    if current:
        # Include same-day fixtures in case the stats arrive before the score.
        today = utc_now()[:10]
        available = Counter(g[side] for g in board["games"] for side in ("home", "away")
                            if g["status"] in ("live", "final")
                            or g["status"] == "scheduled" and g["date"] <= today)
    # Match the leaderboards' type 2 season totals. Completed years use ESPN's
    # cumulative postseason table, which also includes bowls and title games.
    phase = 2 if current else 3
    seen = set()
    for division, group in SUBDIVISIONS.items():
        if current:
            schools = {t["id"]: t for t in board["teams"] if t[division]}
        else:
            schools = _schools(fetch(f"{STANDINGS}?season={year}&group={group}"), year, division)
        directory = _batch(fetch, year, phase, group, "site")
        totals = _batch(fetch, year, phase, group, "stats")
        # The directory can also include postseason-only players.
        if not totals.keys() <= directory.keys() or seen.intersection(totals):
            raise ValueError("Conflicting college player directory and season totals")
        seen.update(totals)
        represented = set()
        for athlete_id, stats in totals.items():
            name, position, team_id = directory[athlete_id]
            gp = stats.get("general", [None])[0]
            # Negative IDs are temporary player or team placeholders.
            if int(athlete_id) <= 0:
                continue
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Invalid college player identity")
            # Exclude ambiguous assignments to a school outside the season's
            # subdivision, and merged provider records with impossible workloads.
            if team_id not in schools or type(gp) is not int or not 1 <= gp <= 18:
                continue
            if current and gp > available[team_id]:
                continue
            team = schools[team_id]
            represented.add(team_id)
            row = {"season": str(year), "team": team["abbr"], "teamId": team_id,
                   "division": division, "stats": stats}
            yield athlete_id, name.strip(), position, team["name"], row
        if not schools or represented != schools.keys():
            raise ValueError(f"Missing {year} {division.upper()} schools in college player history")


def collect_college_players(board, previous=None, fetch=fetch_json):
    """Update the active season and reuse completed seasons within a year."""
    year = int(board["season"])
    players, teams = {}, {}
    history = [str(year - 1), str(year - 2)]
    cached = (previous and previous.get("league") == "CFB" and previous.get("season") == str(year)
              and previous.get("groups") == _GROUPS and previous.get("historyYears") == history)
    if cached:
        teams.update(previous["teams"])
        for player in previous["players"]:
            older = [s for s in player["seasons"] if s["season"] in history]
            if older:
                players[player["id"]] = {**player, "team": older[0]["team"], "teamId": older[0]["teamId"],
                                         "division": older[0]["division"], "seasons": older}
    for season in ([year] if cached else [year - 2, year - 1, year]):
        for pid, name, position, team_name, row in _collect_season(board, season, fetch):
            teams[row["teamId"]] = team_name
            prior = players.get(pid, {}).get("seasons", [])
            players[pid] = {"id": pid, "name": name, "position": position, "team": row["team"],
                            "teamId": row["teamId"], "division": row["division"], "seasons": [row, *prior]}
    return {"schemaVersion": 1, "league": "CFB", "season": board["season"], "updatedAt": utc_now(),
            "source": {"name": "ESPN", "url": "https://www.espn.com/college-football/stats/player"},
            "historyYears": history, "teams": teams, "groups": _GROUPS,
            "players": sorted(players.values(), key=lambda player: (player["name"].casefold(), player["id"]))}
