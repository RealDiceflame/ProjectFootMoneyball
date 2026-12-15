"""Season splits from the same archived regular-season games as NFL leaders."""
from collections import defaultdict
from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path

from app.league_leaders import MAXIMUM_STATS, STAT_GROUPS

COLUMNS = {
    "Passing": "YDS TD CMP ATT 1D",
    "Rushing": "YDS TD ATT 1D",
    "Receiving": "YDS TD REC TGT YAC 1D",
    "Defense": "SOLO AST TFL SACK HIT INT PD FF TD",
    "Kicking": "FG FGA LONG 50–59 60+ XP",
    "Punting": "YDS NET IN20 LONG",
    "Returns": "KICK PUNT ST-TD",
    "Fantasy": "STD PPR",
}


def _groups():
    groups = []
    for name, labels in COLUMNS.items():
        columns = [{"key": key, "title": title, "label": label}
                   for (key, title), label in zip(STAT_GROUPS[name].items(), labels.split(), strict=True)]
        groups.append({"id": name.lower(), "label": name, "columns": columns})
    return groups


def _season(folder, year, index):
    totals, identity = defaultdict(dict), {}
    for game_id, info in sorted(index["games"].items()):
        if not game_id.startswith(f"{year}_") or not game_id.replace("_", "").isalnum():
            raise ValueError("Invalid archive identifier")
        game = json.loads((folder / (game_id + ".json")).read_bytes())
        if game["season"] != year or game["game"]["game_id"] != game_id or len(game["players"]) != info["player_rows"]:
            raise ValueError("Wrong or incomplete archived game")
        seen = set()
        for row in game["players"]:
            stat = dict(zip(game["player_columns"], row, strict=True))
            pid = stat["player_id"]
            if not pid:
                continue
            if (stat["game_id"] != game_id or stat["season_type"] != "REG" or stat["season"] != year
                    or stat["team"] not in (info["home"], info["away"]) or pid in seen):
                raise ValueError(f"Conflicting player or game in {game_id}")
            seen.add(pid)
            person = identity.setdefault(pid, {"teams": []})
            if stat["team"] not in person["teams"]:
                person["teams"].append(stat["team"])
            person.update(name=stat["player_display_name"] or stat["player_name"] or pid,
                          position=stat["position"] or "", team=stat["team"])
            values = totals[pid]
            for fields in STAT_GROUPS.values():
                for field in fields:
                    value = stat.get(field)
                    if value is None:
                        continue
                    if type(value) not in (int, float) or not isfinite(value):
                        raise ValueError("Invalid player statistic")
                    if field in MAXIMUM_STATS:
                        values[field] = max(values.get(field, value), value)
                    else:
                        values[field] = values.get(field, 0) + value
    return identity, totals


def collect_nfl_players(folder=Path(__file__).resolve().parents[1] / "docs/data/game_stats"):
    manifest = json.loads((folder / "index.json").read_bytes())
    groups, players = _groups(), {}
    for year in sorted(manifest["seasons"]):
        directory = folder / str(year)
        index = json.loads((directory / "index.json").read_bytes())
        if index["season"] != year:
            raise ValueError("Wrong archive season")
        roster, totals = _season(directory, year, index)
        for pid, person in roster.items():
            values, stats = totals[pid], {}
            for group in groups:
                fields = [values.get(c["key"]) for c in group["columns"]]
                # A defensive tackle's row also has zeroes for passing and kicking.
                # Omit inactive categories instead of inventing a games-played count.
                if any(fields):
                    stats[group["id"]] = [round(n, 3) if isinstance(n, float) else n for n in fields]
            if not stats:
                continue
            team = " / ".join(person.pop("teams"))
            profile = players.setdefault(pid, {"id": pid, "seasons": []})
            profile.update(person, teamId=person["team"])
            profile["seasons"].insert(0, {"season": str(year), "team": team, "stats": stats})
    return {"schemaVersion": 1, "league": "NFL", "season": str(manifest["current_season"]),
            "updatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": {"name": "nflverse", "url": "https://github.com/nflverse/nflverse-data/releases/tag/stats_player"},
            "groups": groups, "players": list(players.values())}
