"""Normalize season schedules into a small, provider-independent public format."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import time

import requests

NBA_API = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
NHL_API = "https://api-web.nhle.com/v1"
MLB_API = "https://statsapi.mlb.com/api/v1"
NBA_EAST = set("ATL BOS BKN CHA CHI CLE DET IND MIA MIL NY ORL PHI TOR WSH".split())


def fetch_json(url):
    for attempt in range(2):
        try:
            response = requests.get(url, timeout=(6, 25))
            if response.status_code < 500 or attempt:
                response.raise_for_status()
                return response.json()
        except (requests.ConnectionError, requests.Timeout):
            if attempt:
                raise
        time.sleep(2)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def season_board(league, season, source, teams, games):
    return {"schemaVersion": 1, "league": league, "season": season,
            "updatedAt": utc_now(), "source": {"name": source[0], "url": source[1]},
            "teams": sorted(teams, key=lambda t: t["name"]),
            "games": sorted(games, key=lambda g: (g["date"], g.get("gameNumber", 1), g["start"] or "", g["id"]))}


def merge_game(games, game):
    """Club feeds may lag each other. Never demote a final or count it twice."""
    prior = games.get(game["id"])
    if prior:
        if (prior["home"], prior["away"]) != (game["home"], game["away"]):
            raise ValueError(f'Conflicting teams in game {game["id"]}')
        if prior["status"] == "final":
            if game["status"] == "final" and any(prior[k] != game[k] for k in ("homeScore", "awayScore", "overtime")):
                raise ValueError(f'Conflicting final results for {game["id"]}')
            return
        if prior["status"] == "live" and game["status"] == "scheduled":
            return
    games[game["id"]] = game


def fixture(game_id, start, home, away, status, phase, scores, *, date=None, overtime=False, venue=None):
    if not date:
        time_utc = datetime.fromisoformat(start.replace("Z", "+00:00"))
        date = time_utc.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    if status not in ("final", "live"):
        scores = (None, None)
    return {"id": str(game_id), "date": date, "start": start, "home": str(home),
            "away": str(away), "homeScore": scores[0], "awayScore": scores[1],
            "status": status, "phase": phase, "overtime": overtime, "venue": venue or ""}


def mlb_game(item):
    state = item["status"]
    detail = state["detailedState"].lower()
    if "postpon" in detail or "suspend" in detail:
        status = "postponed"
    elif "cancel" in detail:
        status = "canceled"
    else:
        status = {"Final": "final", "Live": "live", "Preview": "scheduled"}[state["abstractGameState"]]
    home, away = (item["teams"][side] for side in ("home", "away"))
    game = fixture(item["gamePk"], None if state.get("startTimeTBD") else item["gameDate"],
                   home["team"]["id"], away["team"]["id"], status,
                   "regular" if item["gameType"] == "R" else "playoffs",
                   (home.get("score"), away.get("score")), date=item["officialDate"],
                   venue=item.get("venue", {}).get("name"))
    # Game two of a doubleheader may have no announced start time.
    game["gameNumber"] = item.get("gameNumber", 1)
    return game


def collect_mlb(year, fetch=fetch_json):
    clubs = fetch(f"{MLB_API}/teams?sportId=1&season={year}")["teams"]
    teams = [{"id": str(t["id"]), "name": t["name"], "abbr": t["abbreviation"],
              "group": t["division"]["name"].replace("American League", "AL").replace("National League", "NL")}
             for t in clubs]
    schedule = fetch(f"{MLB_API}/schedule?sportId=1&season={year}&gameTypes=R,F,D,L,W")
    games = {}
    for date in schedule["dates"]:
        for item in date["games"]:
            # A makeup may be listed on its original date as well as its actual date.
            if item.get("season") != str(year):
                raise ValueError("Unexpected MLB season")
            game = mlb_game(item)
            if any(side not in {t["id"] for t in teams} for side in [game["home"], game["away"]]):
                if game["phase"] == "playoffs" and game["status"] == "scheduled":
                    continue  # Participants not yet known.
                raise ValueError("Unknown MLB team")
            merge_game(games, game)
    return season_board("MLB", str(year), ("MLB", "https://www.mlb.com/schedule"),
                        teams, games.values())


def nhl_game(item):
    state = item["gameState"]
    schedule = item.get("gameScheduleState")
    if schedule in ("PPD", "SUSP"):
        status = "postponed"
    elif schedule in ("CNCL", "CANCELLED"):
        status = "canceled"
    else:
        status = {"FUT": "scheduled", "PRE": "scheduled", "LIVE": "live", "CRIT": "live",
                  "OFF": "final", "FINAL": "final", "OVER": "final"}[state]
    h, a = item["homeTeam"], item["awayTeam"]
    period = item.get("periodDescriptor", {})
    return fixture(item["id"], None if schedule == "TBD" else item.get("startTimeUTC"),
                   h["abbrev"], a["abbrev"], status, {2: "regular", 3: "playoffs"}[item["gameType"]],
                   (h.get("score"), a.get("score")), date=item["gameDate"],
                   overtime=period.get("periodType") in ("OT", "SO") or period.get("number", 0) > 3,
                   venue=item.get("venue", {}).get("default"))


def collect_nhl(year, fetch=fetch_json):
    clubs = fetch(f"{NHL_API}/standings/now")["standings"]
    teams = [{"id": c["teamAbbrev"]["default"], "name": c["teamName"]["default"],
              "abbr": c["teamAbbrev"]["default"], "group": c["divisionName"]} for c in clubs]
    season = f"{year}{year + 1}"
    games = {}
    urls = [f'{NHL_API}/club-schedule-season/{t["abbr"]}/{season}' for t in teams]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for data in pool.map(fetch, urls):
            for item in data["games"]:
                if item["gameType"] in (2, 3):
                    if str(item["season"]) != season:
                        raise ValueError("Unexpected NHL season")
                    if item.get("gameScheduleState") != "CNCL" and (
                            not item["homeTeam"].get("abbrev") or not item["awayTeam"].get("abbrev")):
                        if item["gameType"] == 3 and item["gameState"] == "FUT":
                            continue
                        raise ValueError("Unknown NHL team")
                    merge_game(games, nhl_game(item))
    return season_board("NHL", f"{year}–{str(year+1)[2:]}", ("NHL", "https://www.nhl.com/schedule"),
                        teams, games.values())


def nba_game(event):
    comp = event["competitions"][0]
    status = comp["status"]["type"]
    name = status["name"]
    if name in {"STATUS_POSTPONED", "STATUS_SUSPENDED"}:
        state = "postponed"
    elif name in {"STATUS_CANCELED", "STATUS_CANCELLED"}:
        state = "canceled"
    else:
        state = "final" if status.get("completed") else {"in": "live", "pre": "scheduled"}[status["state"]]
    opponents = {team["homeAway"]: team for team in comp["competitors"]}
    home, away = opponents["home"], opponents["away"]
    phase = {2: "regular", 3: "playoffs"}.get(event["seasonType"]["type"], "other")
    # The NBA Cup championship is an extra game, excluded from league records.
    notes = " ".join(n.get("headline", "") for n in comp.get("notes", []))
    if "cup" in notes.lower() and any(s in notes.lower() for s in ("championship", "cup final")):
        phase = "other"
    scores = tuple((c.get("score") or {}).get("value") for c in (home, away))
    # The NBA feed serializes whole scores as floats. Do not truncate fractions.
    scores = tuple(int(s) if isinstance(s, float) and s.is_integer() else s for s in scores)
    game = fixture(event["id"], comp["date"], home["id"], away["id"], state, phase, scores,
                   overtime=comp["status"].get("period", 0) > 4, venue=comp.get("venue", {}).get("fullName"))
    game["neutralSite"] = bool(comp.get("neutralSite", False))
    if not comp.get("timeValid", True):
        game["start"] = None
    return game


def collect_nba(year, fetch=fetch_json):
    clubs = fetch(f"{NBA_API}/teams?limit=40")["sports"][0]["leagues"][0]["teams"]
    teams = [{"id": str(t["id"]), "name": t["displayName"], "abbr": t["abbreviation"],
              "group": "Eastern" if t["abbreviation"] in NBA_EAST else "Western"}
             for t in (c["team"] for c in clubs)]
    games = {}
    phases = [2]
    if datetime.now(timezone.utc).date().isoformat() >= f"{year+1}-04-01":
        phases.append(3)
    urls = [f'{NBA_API}/teams/{t["id"]}/schedule?season={year + 1}&seasontype={phase}'
            for t in teams for phase in phases]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for data in pool.map(fetch, urls):
            for event in data["events"]:
                if event["season"]["year"] != year + 1:
                    raise ValueError("Unexpected NBA season")
                merge_game(games, nba_game(event))
    return season_board("NBA", f"{year}–{str(year + 1)[2:]}",
                        ("ESPN", "https://www.espn.com/nba/schedule"), teams, games.values())
