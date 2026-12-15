"""Publish independent, validated player directories and pregame sportsbook lines."""
import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

DATA = Path(__file__).resolve().parent / "docs/data"
LEAGUES = ("NFL", "NBA", "MLB", "NHL", "CFB")


def _read(path):
    return json.loads(path.read_bytes())


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _instant(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Missing time zone")
    return t


def _validate_source(source):
    url = urlsplit(source["url"])
    if not _text(source["name"]) or url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("Invalid source")


def validate_players(board, league, previous=None):
    if board["schemaVersion"] != 1 or board["league"] != league or not _text(board["season"]):
        raise ValueError("Invalid directory")
    _instant(board["updatedAt"])
    _validate_source(board["source"])
    sizes = {}
    for group in board["groups"]:
        columns = group["columns"]
        if (not _text(group["id"]) or group["id"] in sizes or not _text(group["label"]) or not columns
                or len(set(c["key"] for c in columns)) != len(columns)
                or not all(_text(c[k]) for c in columns for k in ("key", "title", "label"))):
            raise ValueError("Invalid stat group")
        sizes[group["id"]] = len(columns)
    ids, subdivisions = set(), set()
    for player in board["players"]:
        if (not _text(player["id"]) or player["id"] in ids or not _text(player["name"])
                or not _text(player["team"]) or not player["seasons"]):
            raise ValueError("Duplicate or invalid player")
        ids.add(player["id"])
        if league == "CFB":
            subdivisions.add(player["division"])
        seasons = set()
        for row in player["seasons"]:
            if (not _text(row["season"]) or row["season"] in seasons or not _text(row["team"])
                    or not row["stats"] or row["season"][:4] > board["season"][:4]):
                raise ValueError("Invalid or duplicate season")
            seasons.add(row["season"])
            for key, values in row["stats"].items():
                if (not isinstance(values, list) or len(values) != sizes.get(key)
                        or any(n is not None and not _number(n) for n in values)):
                    raise ValueError("Invalid stat values")
    if not ids or (league == "CFB" and subdivisions != {"fbs", "fcs"}):
        raise ValueError("Missing player coverage")
    if previous:
        if board["season"] < previous["season"]:
            raise ValueError("Season regression")
        if board["season"] == previous["season"] and len(ids) < len(previous["players"]) * .9:
            raise ValueError("Unexpected drop in player coverage")


def validate_spreads(data, boards, nfl):
    from app.sport_spreads import MAX_AGE, WINDOW
    if data["schemaVersion"] != 1 or set(data["leagues"]) != set(LEAGUES):
        raise ValueError("Incomplete lines file")
    checked = _instant(data["updatedAt"])
    for source in data["sources"]:
        _validate_source(source)
    for league, quotes in data["leagues"].items():
        games = ({game["game_id"]: game for game in nfl["games"]} if league == "NFL" else
                 {game["id"]: game for game in boards[league]["games"]})
        for game_id, quote in quotes.items():
            game = games[game_id]
            start = _instant(quote["start"])
            if (not checked < start <= checked + WINDOW or start != _instant(game.get("kickoff") or game["start"])
                    or any(game[side] != quote[side] for side in ("home", "away"))
                    or game.get("status", "scheduled") != "scheduled"):
                raise ValueError("Mismatched game for a sportsbook line")
            seen, points = set(), []
            for book in quote["books"]:
                key = "".join(book["name"].casefold().split())
                if not key or key in seen or not _number(book["homeSpread"]):
                    raise ValueError("Invalid or duplicate sportsbook")
                if book.get("updatedAt") and not checked - MAX_AGE <= _instant(book["updatedAt"]) <= checked:
                    raise ValueError("Stale or future line")
                seen.add(key)
                points.append(book["homeSpread"])
            if not points or not _number(quote["homeSpread"]) or abs(sum(points)/len(points) - quote["homeSpread"]) > .005001:
                raise ValueError("Spread must equal the mean line across distinct sportsbooks")


def save(path, value):
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(value, allow_nan=False, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf8")
    temp.replace(path)


def add_directory_context(board):
    league = board["league"]
    if league == "NFL":
        from app.odds_board import TEAM_NAMES
        board["teams"] = {**TEAM_NAMES, "SD": "San Diego Chargers", "OAK": "Oakland Raiders"}
        summary = _read(DATA / "game_stats" / board["season"] / "summary.json")
        leaders = summary["periods"]["all"]["leaders"].get("passing_yards", [])
        board["featured"] = {"nfl": leaders[0]["player_id"]} if leaders else {}
    else:
        schedule = _read(DATA / "sports" / (league.lower() + ".json"))
        board["teams"] = {**board.get("teams", {}), **{team["id"]: team["name"] for team in schedule["teams"]
                          if league != "CFB" or team["fbs"] or team["fcs"]}}
        tables = {"fbs": "leaders", "fcs": "fcsLeaders"} if league == "CFB" else {league.lower(): "leaders"}
        board["featured"] = {key: schedule[field]["categories"][0]["rows"][0]["id"]
                             for key, field in tables.items() if schedule.get(field)}


def refresh_players(league):
    path = DATA / "players" / (league.lower() + ".json")
    previous = _read(path) if path.exists() else None
    if league == "NFL":
        from app.nfl_players import collect_nfl_players
        board = collect_nfl_players()
    else:
        schedule = _read(DATA / "sports" / (league.lower() + ".json"))
        if league == "CFB":
            from app.college_players import collect_college_players
            board = collect_college_players(schedule, previous=previous)
        else:
            from app.pro_players import collect_pro_players
            board = collect_pro_players(schedule)
        if board["season"] != schedule["season"]:
            raise ValueError("Player and schedule seasons disagree")
    add_directory_context(board)
    validate_players(board, league, previous)
    save(path, board)
    print(league, len(board["players"]), "players", sum(len(p["seasons"]) for p in board["players"]), "season records")


def refresh_spreads():
    from app.sport_spreads import collect_spreads
    boards = {league: _read(DATA / "sports" / (league.lower() + ".json")) for league in LEAGUES if league != "NFL"}
    nfl = _read(DATA / "nfl_odds.json")
    data = collect_spreads(boards, nfl, api_key=os.getenv("SPREADS_API_KEY") or None)
    validate_spreads(data, boards, nfl)
    save(DATA / "players/spreads.json", data)
    for league, quotes in data["leagues"].items():
        print(league, len(quotes), "pregame lines,", sum(len(row["books"]) > 1 for row in quotes.values()), "averages")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("targets", nargs="+", choices=(*LEAGUES, "spreads"))
    failed = False
    for target in dict.fromkeys(parser.parse_args().targets):
        try:
            if target == "spreads":
                refresh_spreads()
            else:
                refresh_players(target)
        except Exception as error:
            # Provider exceptions can include an authenticated URL.
            detail = str(error)[:180] if target != "spreads" else "Unable to verify pregame markets"
            print(f"{target} kept its previous file. {type(error).__name__} {detail}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
