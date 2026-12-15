"""Add season leaders to league snapshots without interrupting score updates."""
from datetime import datetime, timezone
from math import isfinite
import sys
from urllib.parse import urlsplit


def validate_leaders(leaders, season):
    def text(value):
        return isinstance(value, str) and bool(value.strip())

    if leaders["season"] != season or not datetime.fromisoformat(leaders["updatedAt"].replace("Z", "+00:00")).tzinfo:
        raise ValueError("Missing season or timestamp for leaders")
    source = leaders["source"]
    url = urlsplit(source["url"])
    if not text(source["name"]) or url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("Invalid leader source")
    categories = leaders["categories"]
    if not isinstance(categories, list) or len(categories) < 3:
        raise ValueError("Incomplete league leaders")
    seen = set()
    for category in categories:
        if not all(text(category[key]) for key in ("id", "label", "unit")) or category["id"] in seen:
            raise ValueError("Missing or duplicate leader category")
        seen.add(category["id"])
        rows = category["rows"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 10:
            raise ValueError("Expected up to ten ranked players")
        players, last = set(), float("inf")
        for row in rows:
            if not all(text(row[key]) for key in ("id", "name", "team")) or row["id"] in players:
                raise ValueError("Invalid or duplicate player in ranking")
            players.add(row["id"])
            score = row["value"]
            if type(score) not in (int, float) or not isfinite(score) or not 0 <= score <= last:
                raise ValueError("Expected nonnegative leader values in descending order")
            last = score


def collect(league, year):
    if league in ("NBA", "NHL"):
        from app.nba_nhl_leaders import collect_nba_leaders, collect_nhl_leaders
        return (collect_nba_leaders if league == "NBA" else collect_nhl_leaders)(year)
    from app.mlb_cfb_leaders import collect_mlb_leaders, collect_cfb_leaders
    if league == "MLB":
        return collect_mlb_leaders(year)
    return collect_cfb_leaders(year, division=league)


def refresh_leaders(board, previous, *, fetch=collect):
    """A failed leader feed must never roll back game results or cross seasons."""
    if not any(g["status"] == "final" and g["phase"] == "regular" for g in board["games"]):
        return True
    if board["league"] == "CFB":
        # Preserve the two tables independently, even if one provider request fails.
        fbs = _refresh_table(board, previous, "FBS", "leaders", fetch)
        fcs = _refresh_table(board, previous, "FCS", "fcsLeaders", fetch)
        return fbs and fcs
    return _refresh_table(board, previous, board["league"], "leaders", fetch)


def _refresh_table(board, previous, league, key, fetch):
    season = board["season"]

    def check(table):
        validate_leaders(table, season)
        if board["league"] == "CFB":
            schools = {team["id"]: team["abbr"] for team in board["teams"] if team[league.lower()]}
            if any(schools.get(row.get("teamId")) != row["team"]
                   for category in table["categories"] for row in category["rows"]):
                raise ValueError(f"Player outside the {league} school directory")

    try:
        result = fetch(league, int(season[:4]))
        leaders = {**result, "season": season, "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        check(leaders)
    except Exception as error:
        print(f"{league} leader refresh failed. {type(error).__name__}: {error}", file=sys.stderr)
        old = (previous or {}).get(key)
        if old and previous.get("league") == board["league"] and previous.get("season") == season:
            try:
                check(old)
            except (ValueError, KeyError, AttributeError, TypeError):
                return False
            board[key] = old
        return False
    board[key] = leaders
    print(f"{league} verified {len(leaders['categories'])} player leaderboards")
    return True
