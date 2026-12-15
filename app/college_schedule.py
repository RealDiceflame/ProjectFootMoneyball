"""Division I FBS and FCS schedules, including other opponents."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import re

from app.sport_schedules import fetch_json, fixture, merge_game, season_board


STANDINGS = "https://site.api.espn.com/apis/v2/sports/football/college-football/standings"
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard"
SUBDIVISIONS = {"fbs": 80, "fcs": 81}


def _team(team, conference=None, subdivision=None):
    return {"id": str(team["id"]), "name": team["displayName"], "abbr": team["abbreviation"],
            "group": conference or "Other opponents",
            "fbs": subdivision == "fbs", "fcs": subdivision == "fcs"}


def _schools(standings, year, subdivision):
    if standings["season"]["year"] != year:
        raise ValueError("Unexpected college football standings season")
    teams = {}
    for conference in standings["children"]:
        # The Sun Belt and SWAC report separate East and West standings.
        for division in conference.get("children") or [conference]:
            for entry in division["standings"]["entries"]:
                team = _team(entry["team"], conference["name"], subdivision)
                if team["id"] in teams:
                    raise ValueError("Duplicate Division I school")
                teams[team["id"]] = team
    return teams


def _game(event, teams, year, season_type, subdivision):
    if event["season"]["year"] != year or event["season"]["type"] != season_type:
        raise ValueError("Unexpected college football event season")
    comp = event["competitions"][0]
    state = comp["status"]["type"]
    if state["name"] in ("STATUS_POSTPONED", "STATUS_SUSPENDED"):
        status = "postponed"
    elif state["name"] in ("STATUS_CANCELED", "STATUS_CANCELLED"):
        status = "canceled"
    elif state["completed"]:
        status = "final"
    else:
        status = {"in": "live", "pre": "scheduled"}[state["state"]]

    sides = {side["homeAway"]: side for side in comp["competitors"]}
    home, away = sides["home"], sides["away"]
    ids = [str(side["team"]["id"]) for side in (home, away)]
    title = next((note["headline"] for note in comp.get("notes", [])
                  if note.get("type") == "event" and note.get("headline")), "")
    # Early FCS playoff rounds appear under the regular season on ESPN.
    phase = "playoffs" if season_type == 3 or "fcs championship" in title.lower() else "regular"
    if phase == "regular" and "championship" in title.lower():
        phase = "other"

    # The CFP uses negative team IDs. FCS bracket placeholders can have real
    # numeric IDs but use the abbreviation TBA until opponents are known.
    if (any(not key.isdigit() or int(key) < 1 for key in ids)
            or any(side["team"]["abbreviation"] in ("TBA", "TBD") for side in (home, away))):
        if phase == "playoffs" and status == "scheduled":
            return None
        raise ValueError("Missing college football opponent")
    if not any(teams.get(key, {}).get(subdivision) for key in ids):
        raise ValueError(f"No {subdivision.upper()} team in matchup")
    for key, side in zip(ids, (home, away)):
        if key not in teams:
            teams[key] = _team(side["team"])

    scores = []
    for side in (home, away):
        raw = side.get("score")
        score = int(raw) if str(raw).isdigit() else None
        if score is None and status == "final":
            raise ValueError("Missing college football final score")
        scores.append(score)
    timed = comp.get("timeValid", True)
    game = fixture(event["id"], event["date"] if timed else None, *ids, status, phase, scores,
                   date=None if timed else event["date"][:10],
                   overtime=comp["status"].get("period", 0) > 4,
                   venue=comp.get("venue", {}).get("fullName"))
    # ESPN identifies out-of-conference meetings between conference peers.
    game["conferenceGame"] = phase == "regular" and comp["conferenceCompetition"]
    # The American excludes the annual Army–Navy rivalry despite ESPN's flag.
    # https://theamerican.org/news/2024/6/28/football-welcoming-army-to-the-american.aspx
    if year >= 2024 and set(ids) == {"349", "2426"}:
        game["conferenceGame"] = False
    game["neutralSite"] = comp.get("neutralSite", False)
    if title:
        game["eventName"] = title
    return game


def _without_replaced_postponements(games):
    # A makeup may receive its own ESPN event ID. Require both the explicit
    # replacement date and a matching final before dropping the old listing.
    results = {(g["home"], g["away"], g["phase"], g["date"]) for g in games if g["status"] == "final"}
    for game in games:
        if game["status"] == "postponed":
            match = re.fullmatch(r"Game postponed to (\d{1,2})/(\d{1,2})", game.get("eventName", ""), re.I)
            if match:
                day = date(int(game["date"][:4]), int(match[1]), int(match[2])).isoformat()
                if (game["home"], game["away"], game["phase"], day) in results:
                    continue
        yield game


def _collect_games(year, fetch, subdivision, teams, games):
    group = SUBDIVISIONS[subdivision]

    def week_board(period):
        season_type, week = period
        data = fetch(f"{SCOREBOARD}?groups={group}&dates={year}&seasontype={season_type}&week={week}&limit=200")
        if data["season"]["year"] != year or data["season"]["type"] != season_type:
            raise ValueError("Unexpected college football scoreboard season")
        if any(event["week"]["number"] != week for event in data["events"]):
            raise ValueError("Unexpected college football scoreboard week")
        return data

    def add_week(board, season_type):
        for event in board["events"]:
            game = _game(event, teams, year, season_type, subdivision)
            if game:
                merge_game(games, game)

    first = week_board((2, 1))
    add_week(first, 2)
    calendar = first["leagues"][0]["calendar"]
    # The regular-season calendar includes Week 0 in Week 1. The single
    # bowl week already contains every CFP game, including January finals.
    regular = next(period for period in calendar if str(period["value"]) == "2")
    weeks = sorted({int(entry["value"]) for entry in regular["entries"]})
    if not weeks or weeks[0] != 1 or weeks[-1] != len(weeks):
        raise ValueError("Incomplete college football calendar")
    remaining = [(2, week) for week in weeks[1:]] + [(3, 1)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for (season_type, _), board in zip(remaining, pool.map(week_board, remaining)):
            add_week(board, season_type)


def collect_cfb(year: int, fetch=fetch_json):
    # Load both membership lists before classifying any cross-subdivision game.
    teams, games = {}, {}
    for subdivision, group in SUBDIVISIONS.items():
        schools = _schools(fetch(f"{STANDINGS}?season={year}&group={group}"), year, subdivision)
        if not schools or teams.keys() & schools.keys():
            raise ValueError("Missing or conflicting college football membership")
        teams.update(schools)
    for subdivision in SUBDIVISIONS:
        _collect_games(year, fetch, subdivision, teams, games)
    return season_board("CFB", str(year), ("ESPN", "https://www.espn.com/college-football/scoreboard"),
                        teams.values(), _without_replaced_postponements(games.values()))
