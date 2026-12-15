"""Read scores and fixtures from the CFL's public season schedule."""
import json
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

from app.sport_schedules import fixture, merge_game, season_board


SCHEDULE = "https://cfl.ca/schedule/{}/"
PHASES = {"preseason": "preseason", "regularSeason": "regular",
          "postSeason": "playoffs", "greyCup": "playoffs"}
STATUSES = {"Finished": "final", "Final": "final", "InProgress": "live", "Live": "live",
            "Scheduled": "scheduled", "NotStarted": "scheduled", "Postponed": "postponed",
            "Cancelled": "canceled", "Canceled": "canceled"}


def _schedule_data(html, season):
    # Nuxt's embedded JSON uses array indices for shared values. Read only the
    # schedule and club fields we need, without running any page scripts.
    script = BeautifulSoup(html, "html.parser").find("script", id="__NUXT_DATA__")
    if not script or not script.string:
        raise ValueError("Missing CFL schedule data")
    values = json.loads(script.string)

    def value(index):
        if index is None or index == -1:  # Nuxt undefined
            return None
        if type(index) is not int or not 0 <= index < len(values):
            raise ValueError("Invalid CFL data reference")
        return values[index]

    def field(obj, *keys):
        for key in keys:
            if isinstance(obj, list) and obj[0] in ("ShallowReactive", "Reactive"):
                obj = value(obj[1])
            obj = value(obj.get(key))
        return obj

    data = field(values[0], "data")
    seasons = field(data, "page-schedule-primary", "enrichedData", "seasons")
    matching = [value(ref) for ref in seasons if field(value(ref), "year") == season]
    if len(matching) != 1:
        raise ValueError(f"Missing or ambiguous CFL season {season}")
    season_id = field(matching[0], "ID")
    teams, venues = [], {}
    for ref in field(data, "teams-primary", "teams"):
        fields = field(value(ref), "fields")
        club = field(fields, "pimsEntry", "data")
        abbr = field(club, "abbreviation")
        region = "BC" if abbr == "BC" else field(club, "region_label").title()
        teams.append({"id": str(field(club, "ID")), "abbr": abbr,
                      "name": f"{region} {field(club, 'name')}",
                      "group": {"eastern": "East", "western": "West"}[field(club, "team_zone")]})
        if field(fields, "homeVenue"):
            venue = field(fields, "homeVenue", "fields")
            venues[field(venue, "pimsId")] = field(venue, "title")

    fixtures = []
    for ref in field(data, f"schedule-{season_id}-primary", "fixtures"):
        item = value(ref)
        if field(item, "season_id") != season_id:
            raise ValueError("Unexpected CFL season")
        fixtures.append({key: field(item, key) for key in (
            "ID", "kind", "start_at_local", "start_at", "home_team_id", "away_team_id",
            "home_team_score", "away_team_score", "game_status", "total_periods", "venue_id")})
    return teams, venues, fixtures


def _game(item, venues):
    phase = PHASES[item["kind"]]
    date = (item["start_at_local"] or "")[:10]
    home, away = item["home_team_id"], item["away_team_id"]
    scores = (item["home_team_score"], item["away_team_score"])
    state = item["game_status"]
    if state is None and scores == (None, None):
        status = "scheduled"
    elif (state is None and phase == "preseason" and date == "2026-05-18"
          and (item["ID"], home, away, scores) == (6582, 6, 17, (20, 15))):
        # The May 18, 2026 preseason opener lacks a status. Confirmed by the league:
        # https://static.cfl.ca/wp-content/uploads/CFL-2026-Gm-1-CGY-vs-SSK-Final-Stats.pdf
        status = "final"
    elif state in STATUSES:
        status = STATUSES[state]
    else:
        raise ValueError(f"Unknown CFL game state for {item['ID']}")
    if not home or not away:
        if phase == "playoffs" and status == "scheduled":
            return None  # Playoff bracket options before the participants are known.
        raise ValueError("Missing CFL participant")
    if status == "final" and any(type(score) is not int or score < 0 for score in scores):
        raise ValueError("Missing or invalid CFL final score")
    start = item["start_at"]
    if not date and not start:
        raise ValueError("Missing CFL game date")
    if start:
        at = datetime.fromisoformat(start.replace("Z", "+00:00"))
        if at.tzinfo is None:
            raise ValueError("Missing CFL start time zone")
        start = at.astimezone(timezone.utc).isoformat()
    # The CFL restarts the period counter for overtime. A live first
    # quarter by itself is not evidence that the game went to overtime.
    periods = item["total_periods"] or 0
    return fixture(item["ID"], start, home, away, status, phase, scores,
                   date=date, venue=venues.get(item["venue_id"]),
                   overtime=status == "final" and (periods == 1 or periods > 4))


def collect_cfl(season: int):
    url = SCHEDULE.format(season)
    response = requests.get(url, timeout=(6, 25))
    response.raise_for_status()
    teams, venues, fixtures = _schedule_data(response.content, season)
    games = {}
    for item in fixtures:
        game = _game(item, venues)
        if game:
            merge_game(games, game)
    return season_board("CFL", str(season), ("CFL", url), teams, games.values())
