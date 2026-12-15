"""Build a no-key, source-linked player news timeline from nflverse data."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from io import BytesIO
import json
from pathlib import Path
import re
import time
from typing import Callable
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from app.player_intel import DEFAULT_BOARD, load_ranked_players, player_key


ROSTER_URL = "https://github.com/nflverse/nflverse-data/releases/download/rosters/roster_{season}.csv.gz"
DEPTH_URL = "https://github.com/nflverse/nflverse-data/releases/download/depth_charts/depth_charts_{season}.csv.gz"
INJURY_URL = "https://github.com/nflverse/nflverse-data/releases/download/injuries/injuries_{season}.csv.gz"
ESPN_NEWS_URL = "https://www.espn.com/espn/rss/nfl/news"
ESPN_NEWS_SOURCE = "https://www.espn.com/nfl/"
NEWS_FEEDS = [
    ("ESPN", ESPN_NEWS_URL, ESPN_NEWS_SOURCE, {"www.espn.com", "espn.com"}),
    ("Yahoo Sports", "https://sports.yahoo.com/nfl/news/rss/", "https://sports.yahoo.com/nfl/", {"sports.yahoo.com"}),
]
ESPN_TEAM_CODES = {"LA": "lar", "WAS": "wsh"}
NFL_HEADSHOT_TRANSFORM = "/image/upload/f_auto,q_auto/"
NFL_HEADSHOT_COMPACT = "/image/upload/f_auto,q_auto,w_160,c_fill,g_face/"

CURRENT_STATUSES = {"ACT", "RES", "DEV", "EXE"}
STATUS_DETAILS = {
    "RES": ("Reserve-list status", "risk"),
    "DEV": ("Practice-squad/developmental status", "risk"),
    "CUT": ("Released or waived", "risk"),
    "RET": ("Retired status", "risk"),
    "EXE": ("Roster exemption", "risk"),
    "INA": ("Inactive status", "watch"),
    "TRD": ("Trade status", "watch"),
    "TRC": ("Contract terminated", "risk"),
}
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
NON_FOOTBALL_HEADLINE_TERMS = {
    "dating", "engagement", "engaged", "girlfriend", "home purchase", "marriage",
    "purchased", "real estate", "relationship", "wedding", "wife",
}


def headline_text(value: str) -> str:
    """Decode RSS title entities as text, including a second escaped layer."""
    text = str(value or "")
    for _ in range(2):
        decoded = unescape(text)
        if decoded == text:
            break
        text = decoded
    return text.strip()


def normalize_name(value: str) -> str:
    """Match common ranking names with roster names that include suffixes."""
    parts = re.findall(r"[a-z0-9]+", str(value).casefold())
    while parts and parts[-1] in NAME_SUFFIXES:
        parts.pop()
    return "".join(parts)


def espn_team_url(page: str, team: str) -> str:
    """Return the exact ESPN team page that lets a reader verify an update."""
    team_code = ESPN_TEAM_CODES.get(str(team).upper(), str(team).lower())
    return f"https://www.espn.com/nfl/team/{page}/_/name/{team_code}"


def _latest_by_team(depth: pd.DataFrame) -> pd.DataFrame:
    if depth.empty:
        return depth.copy()
    result = depth.copy()
    result["dt"] = pd.to_datetime(result["dt"], utc=True, errors="coerce")
    latest = result.groupby("team")["dt"].transform("max")
    return result[result["dt"] == latest].copy()


def _source(title: str, url: str) -> dict:
    return {"title": title, "url": url}


def _event(category: str, severity: str, date_label: str, title: str, detail: str, source: dict) -> dict:
    return {
        "category": category,
        "severity": severity,
        "date": date_label,
        "title": title,
        "detail": detail,
        "source": source,
    }


def _matching_rows(frame: pd.DataFrame, column: str, name: str) -> pd.DataFrame:
    if frame.empty:
        return frame.copy()
    normalized = frame[column].fillna("").map(normalize_name)
    return frame[normalized == normalize_name(name)].copy()


def _clean_player_id(value) -> str:
    if value is None or pd.isna(value):
        return ""
    player_id = str(value).strip()
    return "" if player_id.casefold() in {"", "-", "nan", "none"} else player_id


def _matching_roster_rows(roster: pd.DataFrame, player: dict) -> pd.DataFrame:
    """Match a roster identity by stable ID, falling back to name plus position."""
    if roster.empty:
        return roster.copy()
    player_id = _clean_player_id(player.get("player_id"))
    if player_id and "gsis_id" in roster.columns:
        ids = roster["gsis_id"].map(_clean_player_id)
        id_matches = roster[ids == player_id].copy()
        if not id_matches.empty:
            return id_matches
    matches = _matching_rows(roster, "full_name", player["player"])
    if matches.empty or "position" not in matches.columns:
        return matches
    position = str(player.get("pos") or "").upper()
    accepted = {"RB", "HB", "FB"} if position == "RB" else {position}
    return matches[matches["position"].fillna("").astype(str).str.upper().isin(accepted)].copy()


def _ambiguous_roster_names(roster: pd.DataFrame) -> set[str]:
    """Identify names belonging to multiple roster identities so headlines are not guessed."""
    if roster.empty or "full_name" not in roster.columns:
        return set()
    identities = roster.copy()
    identities["_name"] = identities["full_name"].map(normalize_name)
    if "gsis_id" in identities.columns:
        identities["_identity"] = identities["gsis_id"].map(_clean_player_id)
    else:
        position = identities.get("position", pd.Series("", index=identities.index)).fillna("").astype(str)
        team = identities.get("team", pd.Series("", index=identities.index)).fillna("").astype(str)
        identities["_identity"] = position + "|" + team
    counts = identities[identities["_identity"] != ""].groupby("_name")["_identity"].nunique()
    return set(counts[counts > 1].index)


def _headshot_url(player: dict, roster: pd.DataFrame, current_team: str | None) -> str | None:
    """Prefer the headshot attached to the player's current roster entry."""
    matches = _matching_roster_rows(roster, player)
    if matches.empty or "headshot_url" not in matches.columns:
        return None
    if current_team:
        current = matches[matches["team"] == current_team]
        matches = pd.concat([current, matches.drop(index=current.index)])
    for value in matches["headshot_url"].dropna():
        url = str(value).strip()
        if url.startswith(("https://", "http://")):
            return url.replace(NFL_HEADSHOT_TRANSFORM, NFL_HEADSHOT_COMPACT, 1)
    return None


def _birth_date(player: dict, roster: pd.DataFrame, current_team: str | None) -> str | None:
    """Return a stable ISO birth date from the player's current roster identity."""
    matches = _matching_roster_rows(roster, player)
    if matches.empty or "birth_date" not in matches.columns:
        return None
    if current_team:
        current = matches[matches["team"] == current_team]
        matches = pd.concat([current, matches.drop(index=current.index)])
    for value in matches["birth_date"].dropna():
        parsed = pd.to_datetime(value, errors="coerce")
        if not pd.isna(parsed):
            return parsed.date().isoformat()
    return None


def _roster_event(
    player: dict,
    roster: pd.DataFrame,
    generated_date: str,
) -> tuple[dict | None, str, str | None]:
    matches = _matching_roster_rows(roster, player)
    same_team = matches[matches["team"] == player["team"]]
    active_elsewhere = matches[
        (matches["team"] != player["team"]) & matches["status"].isin(CURRENT_STATUSES)
    ]

    if not active_elsewhere.empty:
        new_team = str(active_elsewhere.iloc[0]["team"])
        return _event(
            "Roster",
            "watch",
            generated_date,
            f"Current roster data lists {player['player']} with {new_team}",
            f"The draft board still lists {player['team']}. Verify the team and role before drafting.",
            _source(f"View {new_team} roster at ESPN", espn_team_url("roster", new_team)),
        ), "watch", new_team

    if same_team.empty:
        return _event(
            "Roster",
            "watch",
            generated_date,
            "Not matched on the current roster",
            "The player could not be matched to the current team roster. This may be a naming or roster-timing issue.",
            _source(f"View {player['team']} roster at ESPN", espn_team_url("roster", player["team"])),
        ), "watch", None

    row = same_team.sort_values(
        "status", key=lambda values: values.map({"ACT": 0, "RES": 1, "DEV": 2, "EXE": 3}).fillna(9)
    ).iloc[0]
    status = str(row.get("status") or "").upper()
    if status == "ACT":
        return None, "stable", player["team"]
    title, severity = STATUS_DETAILS.get(status, (f"Roster status: {status or 'unknown'}", "watch"))
    description = str(row.get("status_description_abbr") or "").strip()
    detail = f"Current roster status is {status}."
    if description and description.lower() != "nan":
        detail += f" The roster designation is {description}."
    return _event(
        "Availability",
        severity,
        generated_date,
        title,
        detail,
        _source(f"View {player['team']} roster at ESPN", espn_team_url("roster", player["team"])),
    ), severity, player["team"]


def _depth_event(player: dict, depth: pd.DataFrame, generated_date: str) -> tuple[dict, str]:
    matches = _matching_rows(depth, "player_name", player["player"])
    matches = matches[(matches["team"] == player["team"]) & (matches["pos_abb"] == player["pos"])]
    if matches.empty:
        return _event(
            "Depth chart",
            "risk",
            generated_date,
            "Not listed on the latest depth chart",
            "The newest depth-chart snapshot does not list this player at the board's team and position.",
            _source(f"View {player['team']} depth chart at ESPN", espn_team_url("depth", player["team"])),
        ), "risk"

    row = matches.sort_values("pos_rank").iloc[0]
    rank = int(row["pos_rank"])
    snapshot = pd.Timestamp(row["dt"]).date().isoformat()
    starter_cutoff = 3 if player["pos"] == "WR" else 1
    severity = "stable" if rank <= starter_cutoff else "watch"
    if player["pos"] == "WR" and rank <= 3:
        detail = f"The latest {player['team']} depth chart places {player['player']} among its top three wide receivers."
    elif rank == 1:
        detail = f"The latest {player['team']} depth chart lists {player['player']} first at {player['pos']}."
    else:
        detail = f"The latest {player['team']} depth chart lists {player['player']} at {player['pos']}{rank}."
    detail += " A depth-chart listing does not guarantee playing time or touches."
    return _event(
        "Depth chart",
        severity,
        snapshot,
        f"Listed as {player['pos']}{rank}",
        detail,
        _source(f"View {player['team']} depth chart at ESPN", espn_team_url("depth", player["team"])),
    ), severity


def _position_changes(
    player: dict,
    current: pd.DataFrame,
    previous: pd.DataFrame,
    ranked_names: set[str],
) -> list[dict]:
    current_group = current[
        (current["team"] == player["team"]) & (current["pos_abb"] == player["pos"])
    ].sort_values("pos_rank")
    previous_group = previous[
        (previous["team"] == player["team"]) & (previous["pos_abb"] == player["pos"])
    ].sort_values("pos_rank")
    cutoff = 6 if player["pos"] == "WR" else 4
    current_group = current_group[current_group["pos_rank"] <= cutoff]
    previous_group = previous_group[previous_group["pos_rank"] <= cutoff]
    current_names = {normalize_name(name): name for name in current_group["player_name"].dropna()}
    previous_names = {normalize_name(name): name for name in previous_group["player_name"].dropna()}
    current_ranks = {
        normalize_name(row.player_name): int(row.pos_rank)
        for row in current_group.itertuples()
    }
    previous_ranks = {
        normalize_name(row.player_name): int(row.pos_rank)
        for row in previous_group.itertuples()
    }
    own_name = normalize_name(player["player"])
    own_current_rank = current_ranks.get(own_name)
    own_previous_rank = previous_ranks.get(own_name)
    arrivals = [
        current_names[key]
        for key in current_names
        if key not in previous_names
        and key != own_name
        and (key in ranked_names or (own_current_rank is not None and current_ranks[key] < own_current_rank))
    ]
    departures = [
        previous_names[key]
        for key in previous_names
        if key not in current_names
        and key != own_name
        and (key in ranked_names or (own_previous_rank is not None and previous_ranks[key] < own_previous_rank))
    ]
    events = []
    if arrivals:
        events.append(_event(
            "Arrival",
            "watch",
            f"{current_group['dt'].max().year} offseason" if not current_group.empty else "Current offseason",
            f"New {player['pos']} competition",
            f"New names in the top of the {player['team']} position group: {', '.join(arrivals[:5])}.",
            _source(f"View {player['team']} depth chart at ESPN", espn_team_url("depth", player["team"])),
        ))
    if departures:
        events.append(_event(
            "Departure",
            "info",
            f"{current_group['dt'].max().year} offseason" if not current_group.empty else "Current offseason",
            f"Departures from the {player['pos']} room",
            f"Names no longer in the top of the {player['team']} position group: {', '.join(departures[:5])}.",
            _source(f"View {player['team']} depth chart at ESPN", espn_team_url("depth", player["team"])),
        ))
    return events


def _injury_context(injuries: pd.DataFrame, season: int, now: datetime, schedule: dict | None) -> dict:
    """Establish the report week from dated games, never the newest injury row.

    The league report week runs Tuesday through Monday in Eastern time. A team
    that has already played still shares that week; a bye does not keep its old
    report current. A missing schedule fails closed without asserting health.
    """
    context = {"season": season, "expected_week": None, "valid_from": None,
               "valid_until": None, "basis": "unavailable", "checked_at": now.isoformat(),
               "data_updated_at": None, "source_url": INJURY_URL.format(season=season),
               "latest_report_season": None, "latest_report_week": None,
               "teams": [], "status": "unknown", "note": "Current report week could not be verified."}
    if not injuries.empty and {"season", "week"} <= set(injuries.columns):
        periods = injuries[["season", "week"]].apply(pd.to_numeric, errors="coerce").dropna()
        periods = periods[(periods["season"] > 0) & periods["week"].between(1, 22)]
        if not periods.empty:
            latest = periods.sort_values(["season", "week"]).iloc[-1]
            context.update(latest_report_season=int(latest["season"]), latest_report_week=int(latest["week"]))
    if isinstance(schedule, dict) and schedule.get("season") == season:
        weeks = {}
        games = schedule.get("games")
        for game in games if isinstance(games, list) else []:
            try:
                week = int(game["week"])
                day = datetime.strptime(game["gameday"], "%Y-%m-%d").date()
                if not 1 <= week <= 22:
                    continue
                weeks.setdefault(week, []).append((day, game))
            except (KeyError, TypeError, ValueError):
                continue
        for week, games in sorted(weeks.items()):
            first_day = min(day for day, _ in games)
            last_day = max(day for day, _ in games)
            tuesday = first_day - timedelta(days=(first_day.weekday() - 1) % 7)
            start = datetime.combine(tuesday, datetime.min.time(), ZoneInfo("America/New_York"))
            end = max(start + timedelta(days=7), datetime.combine(last_day + timedelta(days=1), datetime.min.time(), ZoneInfo("America/New_York")))
            if start <= now < end:
                context.update(expected_week=week, valid_from=start.isoformat(), valid_until=end.isoformat(),
                               basis="schedule", teams=sorted({game.get(side) for _, game in games for side in ("home", "away") if game.get(side)}))
                break
    if injuries.empty:
        context.update(status="unavailable", note="No injury reports were supplied; current health is unknown.")
    elif context["expected_week"] is not None:
        matches = injuries[(injuries["season"] == season) & (injuries["week"] == context["expected_week"])]
        context.update(status="current" if not matches.empty else "behind",
                       note="Reports include the expected week; missing players have unknown health." if not matches.empty
                       else "The injury source has no reports for the expected week; current health is unknown.")
        # A fresh download shortly after Tuesday's rollover often still has
        # only last week's reports. Never carry those designations forward.
        if (matches.empty and context["latest_report_season"] == season
                and context["latest_report_week"] == context["expected_week"] - 1):
            game_day = datetime.combine(first_day, datetime.min.time(), ZoneInfo("America/New_York"))
            deadline = min(start + timedelta(hours=36), game_day)
            if start <= now < deadline:
                context["awaiting_until"] = deadline.isoformat()
                context["note"] = "Awaiting this week's first injury report. Current health is unknown."
    return context


def _injury_event(player: dict, injuries: pd.DataFrame, context: dict) -> tuple[dict | None, dict | None]:
    if injuries.empty:
        return None, None
    matches = _matching_roster_rows(injuries, player)
    matches = matches[matches["team"] == player["team"]]
    if matches.empty:
        return None, None
    row = matches.sort_values(["season", "week"]).iloc[-1]
    injury_names = []
    seen_injuries = set()
    for column in (
        "report_primary_injury",
        "report_secondary_injury",
        "practice_primary_injury",
        "practice_secondary_injury",
    ):
        value = row.get(column)
        if pd.isna(value) or not str(value).strip():
            continue
        clean_value = str(value).strip()
        normalized_value = clean_value.casefold()
        if normalized_value not in seen_injuries:
            injury_names.append(clean_value)
            seen_injuries.add(normalized_value)
    report = row.get("report_status")
    practice = row.get("practice_status")
    values = [*injury_names, *[
        value for value in (report, practice) if pd.notna(value) and str(value).strip()
    ]]
    if not values:
        return None, None
    report_severity = "risk" if str(report).strip().casefold() in {"out", "doubtful", "ir", "injured reserve", "reserve/injured"} else "watch"
    report_season, report_week = int(row["season"]), int(row["week"])
    expected_week = context.get("expected_week")
    current = (report_season == context["season"] and report_week == expected_week
               and player["team"] in context.get("teams", []))
    if current:
        freshness = "current"
    elif report_season < context["season"] or (report_season == context["season"] and expected_week is not None and report_week < expected_week):
        freshness = "historical"
    elif report_season > context["season"] or (report_season == context["season"] and expected_week is not None and report_week > expected_week):
        freshness = "future"
    else:
        freshness = "unknown"
    severity = report_severity if current else "info"
    clean_injury = ", ".join(injury_names) if injury_names else "Availability"
    clean_report = str(report).strip() if pd.notna(report) and str(report).strip() else None
    clean_practice = str(practice).strip() if pd.notna(practice) and str(practice).strip() else None
    snapshot = {
        "name": clean_injury,
        "injuries": injury_names,
        "status": clean_report or clean_practice,
        "report_status": clean_report,
        "practice_status": clean_practice,
        "season": report_season,
        "week": report_week,
        "current": current,
        "freshness": freshness,
        "report_severity": report_severity,
        "severity": severity,
    }
    return _event(
        "Injury" if current else "Injury history",
        severity,
        f"{report_season} · Week {report_week}",
        f"{'Injury report' if current else 'Saved injury report'}: {clean_injury}",
        "; ".join(str(value) for value in values) + ("" if current else ". Current health is unknown."),
        _source(f"View {player['team']} injuries at ESPN", espn_team_url("injuries", player["team"])),
    ), snapshot


def _headline_severity(headline: str) -> str:
    text = headline.casefold()
    risk_terms = (
        "out for season", "season-ending", "torn ", "suspended", "released", "waived", "retires",
        "commissioner's exempt", "commissioner exempt", "exempt list",
    )
    watch_terms = ("injury", "injured", "surgery", "misses", "miss ", "limited", "questionable", "holdout", "competition")
    if any(term in text for term in risk_terms):
        return "risk"
    if any(term in text for term in watch_terms):
        return "watch"
    return "info"


def match_headlines(
    players: list[dict],
    headlines: list[dict],
    *,
    ambiguous_names: set[str] | None = None,
) -> dict[str, list[dict]]:
    """Match RSS headlines conservatively when the full name appears in title or URL."""
    matched: dict[str, list[dict]] = {}
    ambiguous_names = ambiguous_names or set()
    for player in players:
        key = player_key(player["player"], player["team"])
        full_name = normalize_name(player["player"])
        if full_name in ambiguous_names:
            continue
        for article in headlines:
            headline = headline_text(article.get("title"))
            if any(term in headline.casefold() for term in NON_FOOTBALL_HEADLINE_TERMS):
                continue
            searchable = normalize_name(f"{headline} {article.get('url') or ''}")
            if not full_name or full_name not in searchable:
                continue
            matched.setdefault(key, []).append(_event(
                "Recent news",
                _headline_severity(headline),
                article.get("date") or "Recent",
                headline,
                "Open the original report for the full context.",
                _source(f"{article.get('source', 'ESPN')} NFL News", article.get("url") or ESPN_NEWS_SOURCE),
            ))
            if len(matched[key]) >= 3:
                break
    return matched


def build_player_news(
    rankings_path: str | Path,
    destination: str | Path,
    *,
    season: int,
    current_roster: pd.DataFrame,
    current_depth: pd.DataFrame,
    previous_depth: pd.DataFrame,
    injuries: pd.DataFrame | None = None,
    headlines: list[dict] | None = None,
    schedule: dict | None = None,
    now: datetime | None = None,
) -> Path:
    """Create a compact factual timeline for every ranked player."""
    now = now or datetime.now(timezone.utc)
    generated_date = now.date().isoformat()
    current_depth = _latest_by_team(current_depth)
    previous_depth = _latest_by_team(previous_depth)
    injuries = injuries if injuries is not None else pd.DataFrame()
    injuries = injuries.copy()
    # The year-specific source URL establishes season for older provider files.
    if not injuries.empty:
        if "season" not in injuries:
            injuries["season"] = season
        injuries["season"] = pd.to_numeric(injuries["season"], errors="coerce").fillna(season)
        injuries["week"] = pd.to_numeric(injuries["week"], errors="coerce")
        injuries = injuries[injuries["week"].between(1, 22) & (injuries["week"] % 1 == 0)]
    if schedule is None:
        try:
            schedule = json.loads(Path(destination).with_name("scores.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            schedule = None
    injury_context = _injury_context(injuries, season, now, schedule)
    try:
        previous_payload = json.loads(Path(destination).read_text(encoding="utf-8"))
        previous_reports = previous_payload.get("reports", {})
    except (OSError, ValueError, AttributeError):
        previous_payload, previous_reports = {}, {}
    players = {}

    ranked_players = load_ranked_players(rankings_path, DEFAULT_BOARD)
    ranked_names = {normalize_name(player["player"]) for player in ranked_players}
    ambiguous_names = _ambiguous_roster_names(current_roster)
    # Retain dated player headlines during provider outages without marking them fresh.
    league_news = _league_news_snapshot(headlines, now, Path(destination))
    matching_headlines = league_news["items"]
    def recent(article):
        try:
            value = datetime.fromisoformat(str(article.get("published_at") or "").replace("Z", "+00:00"))
            return value.tzinfo is not None and 0 <= (now - value).total_seconds() <= 7 * 86400
        except ValueError:
            return False
    if not headlines:
        matching_headlines = [article for article in matching_headlines if recent(article)]
    headline_events = match_headlines(
        ranked_players,
        matching_headlines,
        ambiguous_names=ambiguous_names,
    )
    for player in ranked_players:
        key = player_key(player["player"], player["team"])
        events = list(headline_events.get(key, []))
        severities = [event["severity"] for event in events]
        roster_event, roster_signal, current_team = _roster_event(player, current_roster, generated_date)
        if roster_event:
            events.append(roster_event)
        severities.append(roster_signal)
        current_player = {**player, "team": current_team or player["team"]}
        depth_event, depth_signal = _depth_event(current_player, current_depth, generated_date)
        events.append(depth_event)
        severities.append(depth_signal)
        position_events = _position_changes(current_player, current_depth, previous_depth, ranked_names)
        events.extend(position_events)
        severities.extend(event["severity"] for event in position_events)
        injury_event, injury = _injury_event(current_player, injuries, injury_context)
        if injury is None:
            previous_report = previous_reports.get(key, {}) if isinstance(previous_reports, dict) else {}
            previous_injury = previous_report.get("injury") if isinstance(previous_report, dict) else None
            if isinstance(previous_injury, dict) and previous_injury.get("week"):
                injury = {**previous_injury, "season": previous_injury.get("season") or previous_payload.get("season"),
                          "current": False, "carried_forward": True, "freshness": "unknown", "severity": "info"}
                injury_event = _event(
                    "Injury history", "info", f"{injury['season']} · Week {injury['week']}",
                    f"Previous injury report: {injury.get('name') or 'Availability'}",
                    f"{injury.get('status') or 'Status not provided'}. No new report supplied; current health is unknown.",
                    _source(f"View {current_player['team']} injuries at ESPN", espn_team_url("injuries", current_player["team"])),
                )
        if injury_event:
            events.insert(0, injury_event)
            severities.append(injury_event["severity"])
        signal = "risk" if "risk" in severities else "watch" if "watch" in severities else "stable"
        team_changed = bool(current_team and current_team != player["team"])
        only_team_change = team_changed and not any(
            event["category"] not in {"Roster", "Depth chart"} for event in events
        )
        players[key] = {
            "player": player["player"],
            "player_id": _clean_player_id(player.get("player_id")) or None,
            "team": player["team"],
            "listed_team": player["team"],
            "current_team": current_team,
            "headshot_url": _headshot_url(player, current_roster, current_team),
            # The homepage must check the full roster, not just ranked fantasy players.
            # Unknown coverage fails closed: a name alone cannot identify a player.
            "headline_name_ambiguous": (
                normalize_name(player["player"]) in ambiguous_names
                if not current_roster.empty and "full_name" in current_roster.columns
                else None
            ),
            "birth_date": _birth_date(player, current_roster, current_team),
            "pos": player["pos"],
            "signal": signal,
            "injury": injury,
            "current_injury": injury if injury and injury["current"] else None,
            "health_status": "reported" if injury and injury["current"] else "unknown",
            "team_changed": team_changed,
            "only_team_change": only_team_change,
            "events": events,
        }

    destination = Path(destination)
    payload = {
        "season": season,
        "generated_at": now.isoformat(),
        "player_count": len(players),
        "source": f"nflverse roster, depth-chart, and injury data plus {league_news['source']} headlines",
        "attribution_url": "https://github.com/nflverse/nflverse-data",
        "news_attribution_url": league_news["source_url"],
        "league_news": league_news,
        "injury_context": injury_context,
        "reports": players,
    }
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temporary.replace(destination)
    return destination


def _download_csv(url: str, columns: list[str], *, get: Callable = requests.get, optional: bool = False,
                  optional_columns: tuple[str, ...] = ()) -> pd.DataFrame:
    response = get(url, headers={"User-Agent": "ProjectFootMoneyball/1.0"}, timeout=180)
    if optional and response.status_code == 404:
        return pd.DataFrame(columns=columns)
    response.raise_for_status()
    frame = pd.read_csv(BytesIO(response.content), compression="gzip")
    missing = set(columns) - set(frame.columns)
    required_missing = missing - set(optional_columns)
    if required_missing:
        raise ValueError(f"Source is missing required columns: {sorted(required_missing)}")
    for column in missing:
        frame[column] = pd.NA
    return frame.loc[:, columns]


def _parse_headlines(content: bytes, provider: str, allowed_hosts: set[str]) -> list[dict]:
    if not content.strip() or len(content) > 2_000_000:
        raise ValueError("RSS response is empty or exceeds the size limit.")
    root = ElementTree.fromstring(content)
    if root.find("./channel") is None:
        raise ValueError("The news source did not return an RSS channel.")
    headlines = []
    for item in root.findall("./channel/item"):
        title = headline_text(item.findtext("title"))
        url = (item.findtext("link") or "").strip()
        published = (item.findtext("pubDate") or "").strip()
        try:
            published_time = parsedate_to_datetime(published)
            if published_time.tzinfo is None:
                published_time = published_time.replace(tzinfo=timezone.utc)
            published_at = published_time.astimezone(timezone.utc).isoformat()
            date_label = published_time.date().isoformat()
        except (TypeError, ValueError, OverflowError):
            date_label = "Recent"
            published_at = None
        try:
            parsed = urlsplit(url)
            safe = (parsed.scheme == "https" and parsed.hostname in allowed_hosts
                    and not parsed.username and not parsed.password and parsed.port in {None, 443})
        except ValueError:
            safe = False
        if title and safe:
            headlines.append({"title": title, "url": url, "date": date_label, "published_at": published_at, "source": provider})
    if not headlines:
        raise ValueError("RSS source returned no usable stories.")
    return headlines


def _download_headlines(*, get: Callable = requests.get, sleep: Callable = time.sleep,
                        status: Callable = print) -> list[dict]:
    for provider, url, _, hosts in NEWS_FEEDS:
        for attempt in range(2):
            response = None
            try:
                response = get(url, headers={"User-Agent": "Mozilla/5.0 ProjectFootMoneyball/1.0",
                                             "Accept": "application/rss+xml, application/xml, text/xml"}, timeout=30)
                response.raise_for_status()
                content = response.content
                status(f"[RSS] {provider}: HTTP {getattr(response, 'status_code', 200)}, {len(content)} bytes, "
                       f"{getattr(response, 'headers', {}).get('Content-Type', 'unknown type')}")
                headlines = _parse_headlines(content, provider, hosts)
                status(f"[RSS] Selected {provider}: {len(headlines)} stories.")
                return headlines
            except (requests.RequestException, ElementTree.ParseError, ValueError) as error:
                status(f"[WARN] {provider} RSS attempt {attempt + 1}/2 failed: {error}")
                # Respect denial/rate limits; use another openly syndicated source.
                if response is not None and getattr(response, "status_code", 200) in {401, 403, 429}:
                    break
                if attempt == 0:
                    sleep(2)
    raise ValueError("RSS feeds unavailable; keeping previously saved headlines.")


def _league_news_snapshot(headlines: list[dict] | None, now: datetime, destination: Path) -> dict:
    """Keep league-wide RSS links, including stories without a ranked player match."""
    items, seen = [], set()
    for article in headlines or []:
        if not isinstance(article, dict):
            continue
        title, url = headline_text(article.get("title")), str(article.get("url") or "").strip()
        try:
            parsed = urlsplit(url)
            safe = (parsed.scheme == "https" and parsed.hostname in {"www.espn.com", "espn.com", "sports.yahoo.com"}
                    and not parsed.username and not parsed.password and parsed.port in {None, 443})
        except ValueError:
            safe = False
        if not title or not safe or url in seen:
            continue
        seen.add(url)
        items.append({"title": title, "url": url, "date": article.get("date"),
                      "published_at": article.get("published_at"),
                      "source": "Yahoo Sports" if parsed.hostname == "sports.yahoo.com" else "ESPN"})
    provider = items[0]["source"] if items else None
    source_url = next((entry[2] for entry in NEWS_FEEDS if entry[0] == provider), ESPN_NEWS_SOURCE)
    base = {"source": f"{provider or 'NFL'} RSS", "source_url": source_url, "attempted_at": now.isoformat()}
    if items:
        return {**base, "status": "ok", "updated_at": now.isoformat(), "items": items[:50]}
    # An outage must not erase the last good feed or pretend its timestamp is fresh.
    try:
        previous = json.loads(destination.read_text(encoding="utf-8")).get("league_news", {})
    except (OSError, ValueError, AttributeError):
        previous = {}
    if not isinstance(previous, dict):
        previous = {}
    return {**base, "source": previous.get("source", base["source"]), "source_url": previous.get("source_url", source_url),
            "status": "unavailable", "updated_at": previous.get("updated_at"),
            "items": previous.get("items") if isinstance(previous.get("items"), list) else []}


def refresh_player_news(
    rankings_path: str | Path,
    destination: str | Path,
    *,
    season: int,
    schedule_path: str | Path | None = None,
    status: Callable[[str], None] = print,
) -> Path:
    """Download the public source data and refresh the website timeline."""
    status(f"[1/5] Loading {season} rosters...")
    roster = _download_csv(
        ROSTER_URL.format(season=season),
        [
            "team", "status", "full_name", "position", "gsis_id",
            "status_description_abbr", "headshot_url", "birth_date",
        ],
    )
    status(f"[2/5] Loading {season} depth charts...")
    current_depth = _download_csv(
        DEPTH_URL.format(season=season),
        ["dt", "team", "player_name", "pos_abb", "pos_rank"],
    )
    status(f"[3/5] Comparing {season - 1} depth charts...")
    previous_depth = _download_csv(
        DEPTH_URL.format(season=season - 1),
        ["dt", "team", "player_name", "pos_abb", "pos_rank"],
    )
    status(f"[4/5] Checking {season} injury reports...")
    injuries = _download_csv(
        INJURY_URL.format(season=season),
        [
            "season", "team", "week", "gsis_id", "position", "full_name",
            "report_primary_injury", "report_secondary_injury", "report_status",
            "practice_primary_injury", "practice_secondary_injury", "practice_status",
        ],
        optional=True,
        optional_columns=("season", "report_secondary_injury", "practice_secondary_injury"),
    )
    status("[5/5] Loading recent NFL RSS headlines...")
    try:
        headlines = _download_headlines(status=status)
    except (requests.RequestException, ElementTree.ParseError, ValueError) as error:
        status(f"[WARN] Recent headlines are temporarily unavailable: {error}")
        headlines = None
    schedule = None
    if schedule_path is not None:
        try:
            schedule = json.loads(Path(schedule_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            schedule = {}
    result = build_player_news(
        rankings_path,
        destination,
        season=season,
        current_roster=roster,
        current_depth=current_depth,
        previous_depth=previous_depth,
        injuries=injuries,
        headlines=headlines,
        schedule=schedule,
    )
    status(f"[OK] Player news ready: {result}")
    return result
