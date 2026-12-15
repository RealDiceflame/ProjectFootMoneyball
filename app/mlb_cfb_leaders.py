"""Regular-season MLB totals and ESPN season totals for Division I football."""
import json
from math import isfinite
from urllib.parse import urlsplit

import requests


MLB_CATEGORIES = {
    "hitting": {
        "homeRuns": ("home-runs", "Total home runs", "HR"),
        "runsBattedIn": ("runs-batted-in", "Total runs batted in", "RBI"),
        "stolenBases": ("stolen-bases", "Total stolen bases", "SB"),
    },
    "pitching": {
        "strikeouts": ("strikeouts", "Total pitching strikeouts", "SO"),
        "wins": ("wins", "Total pitching wins", "W"),
    },
}


def _get(url):
    response = requests.get(url, timeout=(6, 25))
    response.raise_for_status()
    return response.content


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing player name or team")
    return value.strip()


def _player(player_id, name, team, value):
    if not str(player_id).isdigit() or int(player_id) <= 0:
        raise ValueError("Invalid player identifier")
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("Invalid player total")
    return {"id": str(player_id), "name": _text(name), "team": _text(team), "value": value}


def _category(description, players):
    key, label, unit = description
    # Stable sort preserves the league's ordering of ties, including at tenth.
    rows = sorted(players, key=lambda player: -player["value"])[:10]
    if len(rows) != 10 or len({row["id"] for row in rows}) != 10:
        raise ValueError(f"Expected ten distinct players for {key}")
    if rows[-1]["value"] < 0:
        raise ValueError(f"Insufficient nonnegative leaders for {key}")
    return {"id": key, "label": label, "unit": unit, "rows": rows}


def collect_mlb_leaders(year: int, fetch=_get):
    categories = []
    for group, metrics in MLB_CATEGORIES.items():
        url = ("https://statsapi.mlb.com/api/v1/stats/leaders"
               f"?leaderCategories={','.join(metrics)}&season={year}&sportId=1"
               f"&statGroup={group}&gameType=R&limit=10&hydrate=team")
        results = json.loads(fetch(url))["leagueLeaders"]
        by_name = {section["leaderCategory"]: section for section in results}
        if len(results) != len(metrics) or by_name.keys() != metrics.keys():
            raise ValueError("Unexpected MLB leader categories")
        for field, description in metrics.items():
            section = by_name[field]
            if (section["statGroup"] != group or section["gameType"]["id"] != "R"
                    or str(section["season"]) != str(year)):
                raise ValueError("Unexpected MLB season or competition")
            players = []
            for entry in section["leaders"]:
                if (str(entry["season"]) != str(year) or entry["sport"]["id"] != 1
                        or not str(entry["value"]).isdigit()):
                    raise ValueError("Invalid MLB player statistic")
                person = entry["person"]
                players.append(_player(person["id"], person["fullName"],
                                       entry["team"]["abbreviation"], int(entry["value"])))
            categories.append(_category(description, players))
    return {"source": {"name": "MLB", "url": f"https://www.mlb.com/stats/regular-season/{year}"},
            "categories": categories}


CFB_CATEGORIES = {
    "passingYards": ("passing-yards", "Total passing yards", "YDS"),
    "passingTouchdowns": ("passing-touchdowns", "Passing touchdowns", "TD"),
    "rushingYards": ("rushing-yards", "Total rushing yards", "YDS"),
    "rushingTouchdowns": ("rushing-touchdowns", "Rushing touchdowns", "TD"),
    "receivingYards": ("receiving-yards", "Total receiving yards", "YDS"),
    "receivingTouchdowns": ("receiving-touchdowns", "Receiving touchdowns", "TD"),
    "receptions": ("receptions", "Receptions", "REC"),
    "totalTackles": ("tackles", "Total tackles", "TKL"),
    "sacks": ("sacks", "Total sacks", "SCK"),
    "interceptions": ("interceptions", "Defensive interceptions", "INT"),
}


def _identifier(ref, prefix):
    # Extract the ID only. Never make a request to a URL supplied by the feed.
    path = urlsplit(ref["$ref"]).path
    value = path.removeprefix(prefix + "/")
    if not value.isdigit():
        raise ValueError("Unexpected college football season or reference")
    return value


def collect_cfb_leaders(year: int, fetch=_get, *, division="FBS"):
    # ESPN includes early FCS playoff games in its type 2 season totals.
    # The combined NCAA summary supplies names only.
    group_id = {"FBS": 80, "FCS": 81}[division]
    root = f"/v2/sports/football/leagues/college-football/seasons/{year}"
    path = root + f"/types/2/groups/{group_id}/leaders"
    ranked = json.loads(fetch(f"https://sports.core.api.espn.com{path}?limit=10"))
    if urlsplit(ranked["$ref"]).path != path or ranked["type"] != "season":
        raise ValueError(f"Unexpected {division} season, phase or division")
    summary = json.loads(fetch("https://site.api.espn.com/apis/site/v2/sports/football/college-football/"
                               f"statistics?season={year}&limit=100"))
    if summary["season"]["year"] != year:
        raise ValueError("Unexpected season for player names")
    names = {}
    for group in summary["stats"]["categories"]:
        for row in group["leaders"]:
            athlete, team = row.get("athlete"), row.get("team")
            if athlete and team:
                names[(str(athlete["id"]), str(team["id"]))] = (athlete["displayName"], team["abbreviation"])
    groups = {group["name"]: group["leaders"] for group in ranked["categories"]}
    categories = []
    for stat, description in CFB_CATEGORIES.items():
        players = []
        for row in groups[stat]:
            player = _identifier(row["athlete"], root + "/athletes")
            school = _identifier(row["team"], root + "/teams")
            name, abbr = names[player, school]
            value = row["value"]
            if type(value) is float and value.is_integer():
                value = int(value)
            players.append({**_player(player, name, abbr, value), "teamId": school})
        categories.append(_category(description, players))
    return {"source": {"name": "ESPN", "url": f"https://www.espn.com/college-football/stats/player/_/season/{year}/group/{group_id}"},
            "categories": categories}
