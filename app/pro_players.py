"""Three regular seasons of ESPN basketball, MLB and NHL player profiles.

Use the source player ID across trades and seasons. A missing season means that
the provider returned no line for this player, never zero production.
"""
from datetime import datetime, timezone
from math import isfinite

from app.nba_nhl_leaders import NBA_STATS, fetch_json


# (field from provider, short column heading, full heading)
_GROUPS = {
    "NBA": {
        "perGame": ("Per game", (
            ("gamesPlayed", "GP", "Games played"),
            ("avgPoints", "PTS", "Points per game"),
            ("avgRebounds", "REB", "Rebounds per game"),
            ("avgAssists", "AST", "Assists per game"),
            ("avgSteals", "STL", "Steals per game"),
            ("avgBlocks", "BLK", "Blocks per game"),
            ("avgTurnovers", "TO", "Turnovers per game"),
            ("avgMinutes", "MIN", "Minutes per game"))),
        "shooting": ("Shooting", (
            ("points", "PTS", "Total points"),
            ("fieldGoalsMade", "FGM", "Field goals made"),
            ("fieldGoalPct", "FG%", "Field goal percentage"),
            ("threePointFieldGoalsMade", "3PM", "Three-pointers made"),
            ("threePointFieldGoalPct", "3P%", "Three-point percentage"),
            ("freeThrowsMade", "FTM", "Free throws made"),
            ("freeThrowPct", "FT%", "Free throw percentage"))),
    },
    "MLB": {
        "batting": ("Batting", (
            ("gamesPlayed", "G", "Games played"),
            ("atBats", "AB", "At bats"),
            ("hits", "H", "Hits"),
            ("runs", "R", "Runs scored"),
            ("homeRuns", "HR", "Home runs"),
            ("rbi", "RBI", "Runs batted in"),
            ("stolenBases", "SB", "Stolen bases"),
            ("avg", "AVG", "Batting average"),
            ("ops", "OPS", "On-base plus slugging"))),
        "pitching": ("Pitching", (
            ("gamesPlayed", "G", "Games pitched"),
            ("wins", "W", "Wins"),
            ("losses", "L", "Losses"),
            ("saves", "SV", "Saves"),
            ("inningsPitched", "IP", "Innings pitched (.1 and .2 indicate one or two outs)"),
            ("strikeOuts", "SO", "Pitching strikeouts"),
            ("era", "ERA", "Earned run average"),
            ("whip", "WHIP", "Walks plus hits per inning pitched"))),
    },
    "NHL": {
        "skater": ("Skating", (
            ("gamesPlayed", "GP", "Games played"),
            ("goals", "G", "Goals"),
            ("assists", "A", "Assists"),
            ("points", "PTS", "Points"),
            ("ppGoals", "PPG", "Power-play goals"),
            ("gameWinningGoals", "GWG", "Game-winning goals"),
            ("shots", "SOG", "Shots on goal"),
            ("plusMinus", "+/−", "Plus-minus"),
            ("penaltyMinutes", "PIM", "Penalty minutes"))),
        "goalie": ("Goaltending", (
            ("gamesPlayed", "GP", "Games played"),
            ("wins", "W", "Wins"),
            ("losses", "L", "Losses"),
            ("otLosses", "OTL", "Overtime and shootout losses"),
            ("saves", "SV", "Saves"),
            ("savePct", "SV%", "Save percentage (decimal)"),
            ("goalsAgainstAverage", "GAA", "Goals against average"),
            ("shutouts", "SO", "Shutouts"))),
    },
}


def _season(league, year):
    return str(year) if league == "MLB" else f"{year}–{(year + 1) % 100:02d}"


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing player or team information")
    return value.strip()


def _id(value):
    if not str(value).isdigit() or int(value) < 1:
        raise ValueError("Invalid player identifier")
    return str(value)


def _number(value, field):
    if value is None or value in ("-.--", ".---", "--"):
        return None
    n = float(value)
    if isinstance(value, bool) or not isfinite(n) or (n < 0 and field != "plusMinus"):
        raise ValueError(f"Invalid statistic for {field}")
    if n.is_integer():
        return int(n)
    if field == "savePct":
        return round(n, 3)
    if field == "goalsAgainstAverage":
        return round(n, 2)
    return n


def _values(league, group, stats):
    return [_number(stats[key], key) for key, _, _ in _GROUPS[league][group][1]]


def _nba(year, fetch):
    # ESPN uses the ending year. Its case-sensitive lowercase flag includes
    # reserves and rookies below the leaderboard qualification threshold.
    query = f"season={year+1}&seasontype=2&sort=general.gamesPlayed:desc&limit=1000&isqualified=false"
    data = fetch(f"{NBA_STATS}?{query}")
    season = data["requestedSeason"]
    page = data["pagination"]
    if (season["year"] != year + 1 or season["type"]["type"] != 2 or
            page["pages"] != 1 or page["count"] != len(data["athletes"])):
        raise ValueError("Unexpected or truncated NBA season")
    columns = {g["name"]: g["names"] for g in data["categories"]}
    for entry in data["athletes"]:
        player = entry["athlete"]
        team_id = str(player["teamId"])
        teams = {str(t["id"]): _text(t["abbreviation"]) for t in player["teams"]}
        stats = {}
        for category in entry["categories"]:
            # ESPN's display values have the same rounding as our leaderboards.
            for key, value in zip(columns[category["name"]], category["totals"], strict=True):
                if key in stats:
                    raise ValueError("Ambiguous NBA player statistic")
                stats[key] = value
        for pct, attempts in (("fieldGoalPct", "fieldGoalsAttempted"),
                              ("threePointFieldGoalPct", "threePointFieldGoalsAttempted"),
                              ("freeThrowPct", "freeThrowsAttempted")):
            if not _number(stats[attempts], attempts):
                stats[pct] = None
        debut = player.get("debutYear")
        bio = f"NBA debut {debut}" if isinstance(debut, int) and 1946 <= debut <= year else ""
        groups = {key: _values("NBA", key, stats) for key in _GROUPS["NBA"]}
        yield (player["id"], player["displayName"], player["position"]["abbreviation"],
               team_id, teams[team_id], bio, " / ".join(teams.values()), groups)


def _mlb(year, fetch):
    # A player can have batting and pitching totals in the same season.
    season = {}
    for role, group in (("hitting", "batting"), ("pitching", "pitching")):
        query = (f"stats=season&group={role}&season={year}&sportIds=1&gameType=R"
                 "&playerPool=All&limit=3000&hydrate=team,person")
        section, = fetch("https://statsapi.mlb.com/api/v1/stats?" + query)["stats"]
        if (section["type"]["displayName"] != "season" or section["group"]["displayName"] != role
                or section["playerPool"] != "ALL" or not section["splits"]
                or len(section["splits"]) != section["totalSplits"]):
            raise ValueError("Unexpected or truncated MLB player pool")
        for row in section["splits"]:
            if row["season"] != str(year) or row["sport"]["id"] != 1:
                raise ValueError("Unexpected MLB player season or sport")
            player_id = _id(row["player"]["id"])
            lines = season.setdefault(player_id, {})
            if group in lines:
                raise ValueError("Duplicate MLB player line")
            lines[group] = row
    for player_id, lines in season.items():
        # MLB returns a single club beside aggregated totals after a trade.
        # Batting and pitching totals can have different affiliations.
        row = max(lines.values(), key=lambda r: (r["numTeams"], r["stat"]["gamesPlayed"]))
        player, team = row["player"], row["team"]
        clubs = list(dict.fromkeys(_text(r["team"]["abbreviation"]) for r in lines.values()))
        extra = row["numTeams"] - len(clubs)
        team_label = " / ".join(clubs) + (f" +{extra}" if extra > 0 else "")
        bio = " · ".join(f"{label} {player[field]['description'].lower()}"
                         for field, label in (("batSide", "Bats"), ("pitchHand", "Throws"))
                         if player.get(field, {}).get("description"))
        groups = {}
        for group, record in lines.items():
            stats = record["stat"].copy()
            if group == "batting" and not stats["atBats"]:
                stats["avg"] = stats["ops"] = None
            if group == "pitching" and not stats["outs"]:
                stats["era"] = stats["whip"] = None
            groups[group] = _values("MLB", group, stats)
        yield (player_id, player["fullName"], player["primaryPosition"]["abbreviation"],
               str(team["id"]), team["abbreviation"], bio, team_label, groups)


def _nhl(year, fetch):
    season_id = f"{year}{year+1}"
    for role in ("skater", "goalie"):
        # NHL caps each response at 100. A stable player ID sort avoids ties
        # changing the boundary between pages as games finish.
        start, total = 0, None
        while total is None or start < total:
            query = (f"cayenneExp=seasonId={season_id}%20and%20gameTypeId=2"
                     f"&start={start}&limit=100&sort=playerId")
            page = fetch(f"https://api.nhle.com/stats/rest/en/{role}/summary?{query}")
            if total is None:
                total = page["total"]
            if (page["total"] != total or not 0 < total <= 3000 or not page["data"]
                    or start + len(page["data"]) > total):
                raise ValueError("Incomplete or changing NHL player pool")
            for row in page["data"]:
                if str(row["seasonId"]) != season_id:
                    raise ValueError("Unexpected NHL player season")
                goalie = role == "goalie"
                clubs = [_text(t) for t in row["teamAbbrevs"].split(",")]
                hand = {"L": "left", "R": "right"}.get(row.get("shootsCatches"))
                bio = (("Catches " if goalie else "Shoots ") + hand) if hand else ""
                yield (row["playerId"], row[role + "FullName"], "G" if goalie else row["positionCode"],
                       clubs[-1], clubs[-1], bio, " / ".join(clubs),
                       {role: _values("NHL", role, row)})
            start += len(page["data"])


def collect_pro_players(board, fetch=fetch_json):
    """Build a profile for everyone listed in any of the three season tables."""
    league = board["league"]
    first = int(board["season"][:4])
    if board["season"] != _season(league, first):
        raise ValueError("Unexpected season label")
    collect, name, url = {
        "NBA": (_nba, "ESPN", f"https://www.espn.com/nba/stats/player/_/season/{first+1}/seasontype/2"),
        "MLB": (_mlb, "MLB", f"https://www.mlb.com/stats/regular-season/{first}"),
        "NHL": (_nhl, "NHL", f"https://www.nhl.com/stats/skaters?seasonFrom={first}{first+1}&seasonTo={first}{first+1}&gameType=2"),
    }[league]
    groups = [{"id": group, "label": label,
               "columns": [{"key": key, "label": short, "title": title} for key, short, title in fields]}
              for group, (label, fields) in _GROUPS[league].items()]
    directory = {str(t["id"]): t["abbr"] for t in board["teams"]}
    players = {}
    for year in range(first, first - 3, -1):
        seen = set()
        for raw_id, full_name, position, team_id, abbr, bio, team_label, stats in collect(year, fetch):
            pid = _id(raw_id)
            if pid in seen or (year == first and directory.get(team_id) != abbr):
                raise ValueError(f"Duplicate player or unrecognized {league} team")
            seen.add(pid)
            if pid not in players:
                players[pid] = {"id": pid, "name": _text(full_name), "position": _text(position),
                                "team": _text(abbr), "teamId": team_id if team_id in directory else "",
                                "seasons": []}
                if bio:
                    players[pid]["bio"] = bio
            players[pid]["seasons"].append({"season": _season(league, year), "team": team_label, "stats": stats})
        if not seen:
            raise ValueError(f"No {league} players for {year}")
    return {"schemaVersion": 1, "league": league, "season": board["season"],
            "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": {"name": name, "url": url}, "groups": groups,
            "players": sorted(players.values(), key=lambda p: (p["name"].casefold(), p["id"]))}
