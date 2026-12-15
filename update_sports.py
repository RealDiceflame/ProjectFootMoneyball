"""Publish one validated snapshot per league, preserving other leagues on failure."""
import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys

from app.sport_schedules import collect_nba, collect_nhl, collect_mlb
from app.sport_leaders import refresh_leaders

SPORTS = Path(__file__).resolve().parent / "docs" / "data" / "sports"
COLLEGE_COUNTS = {"fbs": 138, "fcs": 128}
TEAM_COUNTS = {"NBA": 30, "MLB": 30, "NHL": 32, "CFB": sum(COLLEGE_COUNTS.values())}


def season_year(league, today):
    # Use the most recently started season through the offseason, until new
    # schedules are normally available. Incomplete downloads cannot replace it.
    start_month = {"NBA": 10, "NHL": 10, "CFB": 8, "MLB": 3}[league]
    return today.year - (today.month < start_month)


def validate(data, league, previous=None):
    if data["schemaVersion"] != 1 or data["league"] != league:
        raise ValueError("Unexpected league or schema")
    clubs = {t["id"] for t in data["teams"]}
    members = clubs
    if league == "CFB":
        if any(type(t.get(key)) is not bool for t in data["teams"] for key in COLLEGE_COUNTS):
            raise ValueError("Missing college subdivision")
        for key, count in COLLEGE_COUNTS.items():
            if sum(t[key] for t in data["teams"]) != count:
                raise ValueError(f"Incomplete {key.upper()} directory")
        # Non-Division I opponents have only a partial schedule.
        members = {t["id"] for t in data["teams"] if t["fbs"] or t["fcs"]}
    if len(members) != TEAM_COUNTS[league] or len(clubs) != len(data["teams"]):
        raise ValueError("Incomplete or duplicate team directory")
    if not all(isinstance(t[k], str) and t[k].strip() for t in data["teams"]
               for k in ("id", "name", "abbr", "group")):
        raise ValueError("Missing team identifiers")
    ids, completed, regular = set(), set(), {club: 0 for club in clubs}
    for game in data["games"]:
        if not isinstance(game["id"], str) or not game["id"] or game["id"] in ids:
            raise ValueError("Missing or duplicate game identifier")
        ids.add(game["id"])
        if game["home"] == game["away"] or not {game["home"], game["away"]} <= clubs:
            raise ValueError(f'Unknown opponents in {game["id"]}')
        if game["status"] not in {"scheduled", "postponed", "canceled", "live", "final"}:
            raise ValueError("Unknown game status")
        if game["phase"] not in {"regular", "playoffs", "preseason", "other"}:
            raise ValueError("Unknown competition phase")
        date.fromisoformat(game["date"])
        if type(game.get("gameNumber", 1)) is not int or game.get("gameNumber", 1) < 1:
            raise ValueError("Invalid game number")
        if type(game["overtime"]) is not bool or type(game.get("neutralSite", False)) is not bool:
            raise ValueError("Invalid game flags")
        if game["start"] is not None and not datetime.fromisoformat(game["start"].replace("Z", "+00:00")).tzinfo:
            raise ValueError("Game time needs a time zone")
        scores = (game["homeScore"], game["awayScore"])
        if game["status"] not in {"live", "final"} and scores != (None, None):
            raise ValueError("Unexpected scores for an unplayed game")
        if not all(s is None or (type(s) is int and s >= 0) for s in scores):
            raise ValueError("Invalid score")
        if game["status"] == "final":
            if None in scores or scores[0] == scores[1]:
                raise ValueError(f'Invalid final score for {game["id"]}')
            completed.add(game["id"])
        if league == "CFB":
            if not {game["home"], game["away"]} & members or type(game.get("conferenceGame")) is not bool:
                raise ValueError("Missing Division I opponent or conference game flag")
        if game["phase"] == "regular":
            regular[game["home"]] += 1
            regular[game["away"]] += 1
    # Guard the first run and the first snapshot after a season rollover too.
    for team in data["teams"]:
        minimum = {"NBA": 75, "NHL": 75, "MLB": 150, "CFB": 10 if team.get("fcs") else 11}[league]
        if team["id"] in members and regular[team["id"]] < minimum:
            raise ValueError("Incomplete season schedule")
    if previous:
        if data["season"] < previous["season"]:
            raise ValueError("Season regression")
        if data["season"] == previous["season"]:
            finals = {g["id"] for g in previous["games"] if g["status"] == "final"}
            if not finals <= completed:
                raise ValueError(f"Missing {len(finals - completed)} previously completed games")
            if len(ids) < len(previous["games"]) * .98:
                raise ValueError("Unexpected drop in schedule coverage")
    return len(completed)


def publish(data, league, directory=SPORTS, *, refresh=None):
    destination = directory / f"{league.lower()}.json"
    previous = json.loads(destination.read_text(encoding="utf8")) if destination.exists() else None
    finished = validate(data, league, previous)
    complete = refresh(data, previous) if refresh else True
    directory.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf8")
    temp.replace(destination)
    print(f'{league} {data["season"]} · {len(data["teams"])} teams · {len(data["games"])} games · {finished} finals')
    return complete


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--league", action="append", choices=TEAM_COUNTS)
    args = parser.parse_args()
    failed = []
    for league in args.league or TEAM_COUNTS:
        try:
            year = season_year(league, datetime.now(timezone.utc).date())
            if league == "CFB":
                from app.college_schedule import collect_cfb
                data = collect_cfb(year)
            else:
                data = {"NBA": collect_nba, "MLB": collect_mlb, "NHL": collect_nhl}[league](year)
            if not publish(data, league, refresh=refresh_leaders):
                failed.append(league)
        except Exception as error:
            failed.append(league)
            print(f"{league} kept its previous snapshot. {type(error).__name__}: {error}", file=sys.stderr)
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
