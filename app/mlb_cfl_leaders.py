"""Regular-season player totals from MLB and the CFL's public stats pages."""
import json
from math import isfinite

import requests
from bs4 import BeautifulSoup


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
CFL_CATEGORIES = {
    "passing": {"passesSucceededYards": ("passing-yards", "Total passing yards", "YDS")},
    "rushing": {"rushingYards": ("rushing-yards", "Total rushing yards", "YDS")},
    "receiving": {"receptionsYards": ("receiving-yards", "Total receiving yards", "YDS")},
    "defence": {"sacks": ("sacks", "Total sacks", "SCK"),
                "tackles": ("tackles", "Total tackles incl. special teams", "TKL")},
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
    # Yardage can be negative at the bottom of the full CFL player table.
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


def _cfl_players(html, group, year, metrics):
    # Read the exact season's All Teams table from the public page's indexed
    # JSON. No browser scripts or additional provider endpoints are needed.
    script = BeautifulSoup(html, "html.parser").find("script", id="__NUXT_DATA__")
    if not script or not script.string:
        raise ValueError("Missing CFL statistics")
    values = json.loads(script.string)

    def value(index):
        if type(index) is not int or not 0 <= index < len(values):
            raise ValueError("Invalid CFL statistics reference")
        return values[index]

    def unwrap(index):
        item = value(index)
        if isinstance(item, list) and item and item[0] in ("ShallowReactive", "Reactive"):
            return value(item[1])
        return item

    data = unwrap(unwrap(0)["data"])
    table = f"player-stats-{group}-{year}-all"
    if table not in data:
        raise ValueError(f"Missing CFL season table for {group} {year}")
    players = {metric: [] for metric in metrics}
    for ref in value(data[table]):
        row = value(ref)
        for metric in metrics:
            # Some rows omit a statistic entirely. Do not manufacture a zero.
            if metric not in row:
                continue
            first = _text(value(row["firstname"]))
            last = _text(value(row["lastname"]))
            name = f"{first} {last.title() if last.isupper() else last}"
            players[metric].append(_player(value(row["player_id"]), name,
                                           value(row["team"]), value(row[metric])))
    return players


def collect_cfl_leaders(year: int, fetch=_get):
    categories = []
    for group, metrics in CFL_CATEGORIES.items():
        page = fetch(f"https://stats.cfl.ca/stats/players/{group}/{year}")
        players = _cfl_players(page, group, year, metrics)
        for metric, description in metrics.items():
            categories.append(_category(description, players[metric]))
    return {"source": {"name": "CFL", "url": "https://stats.cfl.ca/stats/leaders"},
            "categories": categories}
