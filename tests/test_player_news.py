from datetime import datetime, timezone
import json

import pandas as pd

from app.player_news import build_player_news, espn_team_url, match_headlines, normalize_name, _download_headlines, _league_news_snapshot, _parse_headlines, _injury_context, _injury_event
from types import SimpleNamespace
import pytest


def _rankings(path):
    path.write_text(json.dumps({
        "columns": ["overall_rank", "player", "team", "pos"],
        "boards": {"12team_2qb_te_premium_half_ppr": [
            [1, "Starter Runner", "BUF", "RB"],
            [2, "Reserve Receiver", "KC", "WR"],
        ]},
    }), encoding="utf-8")


def test_league_rss_preserves_original_links_and_publication_times():
    xml = b'''<rss><channel><item><title>League-wide update</title><link>https://www.espn.com/nfl/story/123</link><pubDate>Sun, 13 Sep 2026 12:00:00 -0400</pubDate></item><item><title>Undated report</title><link>https://www.espn.com/nfl/story/456</link><pubDate>Unknown</pubDate></item></channel></rss>'''
    rows = _download_headlines(get=lambda *a, **k: SimpleNamespace(content=xml, raise_for_status=lambda: None))
    assert rows[0]["published_at"] == "2026-09-13T16:00:00+00:00"
    assert rows[0]["url"] == "https://www.espn.com/nfl/story/123"
    assert rows[1]["published_at"] is None
    with pytest.raises(ValueError, match="RSS"):
        _download_headlines(get=lambda *a, **k: SimpleNamespace(content=b"<html>Unavailable</html>", raise_for_status=lambda: None), sleep=lambda _: None)


def test_rss_retry_yahoo_fallback_and_original_attribution():
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        content = b"" if "espn.com" in url else b'<rss><channel><item><title>NFL update</title><link>https://sports.yahoo.com/nfl/article/update-123.html</link></item></channel></rss>'
        return SimpleNamespace(content=content, status_code=200, headers={}, raise_for_status=lambda: None)
    rows = _download_headlines(get=get, sleep=lambda _: None, status=lambda _: None)
    assert len(calls) == 3 and rows[0]["source"] == "Yahoo Sports"
    assert rows[0]["url"].startswith("https://sports.yahoo.com/")


@pytest.mark.parametrize("title_xml", [
    "<![CDATA[D&#39;Andre Swift says &quot;ready&quot; &amp; returns]]>",
    "<![CDATA[D&#x27;Andre Swift says &#34;ready&#34; &amp; returns]]>",
    "D&amp;apos;Andre Swift says &amp;quot;ready&amp;quot; &amp;amp; returns",
    "<![CDATA[D&amp;#39;Andre Swift says &amp;quot;ready&amp;quot; &amp;amp; returns]]>",
])
def test_rss_title_entities_decode_without_changing_article_metadata(title_xml):
    xml = f'''<rss><channel><item>
        <title>{title_xml}</title>
        <link>https://sports.yahoo.com/nfl/article/report.html?quote=%22&amp;apostrophe=%27</link>
        <pubDate>Tue, 15 Sep 2026 09:00:00 -0400</pubDate>
    </item></channel></rss>'''.encode("utf-8")
    rows = _parse_headlines(xml, "Yahoo Sports", {"sports.yahoo.com"})
    assert rows == [{
        "title": 'D\'Andre Swift says "ready" & returns',
        "url": "https://sports.yahoo.com/nfl/article/report.html?quote=%22&apostrophe=%27",
        "date": "2026-09-15",
        "published_at": "2026-09-15T13:00:00+00:00",
        "source": "Yahoo Sports",
    }]


def test_league_snapshot_normalizes_saved_title_without_changing_metadata(tmp_path):
    article = {
        "title": "D&amp;#39;Andre Swift says &amp;quot;ready&amp;quot;",
        "url": "https://sports.yahoo.com/nfl/article/report.html?quote=%22&apostrophe=%27",
        "date": "2026-09-15",
        "published_at": "2026-09-15T13:00:00+00:00",
        "source": "Yahoo Sports",
    }
    snapshot = _league_news_snapshot([article], datetime(2026, 9, 15, 14, tzinfo=timezone.utc), tmp_path / "news.json")
    assert snapshot["items"] == [{**article, "title": 'D\'Andre Swift says "ready"'}]
    assert article["title"] == "D&amp;#39;Andre Swift says &amp;quot;ready&amp;quot;"


def test_empty_feed_keeps_last_good_timestamp(tmp_path):
    destination = tmp_path / "news.json"
    saved = {"source": "Yahoo Sports RSS", "source_url": "https://sports.yahoo.com/nfl/", "updated_at": "2026-09-13T16:00:00Z",
             "items": [{"title": "Saved", "url": "https://sports.yahoo.com/nfl/story.html", "source": "Yahoo Sports"}]}
    destination.write_text(json.dumps({"league_news": saved}))
    result = _league_news_snapshot([], datetime(2026,9,15,tzinfo=timezone.utc), destination)
    assert result["items"] == saved["items"] and result["updated_at"] == saved["updated_at"]
    assert result["status"] == "unavailable" and result["source"] == "Yahoo Sports RSS"


def test_league_snapshot_keeps_unmatched_stories_and_last_good_feed_on_failure(tmp_path):
    destination = tmp_path / "news.json"
    now = datetime(2026, 9, 13, 16, tzinfo=timezone.utc)
    article = {"title": "League-wide coaching news", "url": "https://www.espn.com/nfl/story/123", "date": "2026-09-13"}
    snapshot = _league_news_snapshot([article, article, {**article, "url": "javascript:alert(1)"}, {**article, "url": "https://evil.test/story"}], now, destination)
    assert len(snapshot["items"]) == 1
    assert snapshot["items"][0]["title"] == article["title"]
    assert snapshot["status"] == "ok"
    destination.write_text(json.dumps({"league_news": snapshot}), encoding="utf-8")
    failed = _league_news_snapshot(None, datetime(2026, 9, 13, 22, tzinfo=timezone.utc), destination)
    assert failed["status"] == "unavailable"
    assert failed["updated_at"] == snapshot["updated_at"]
    assert failed["items"] == snapshot["items"]
    assert failed["attempted_at"] != failed["updated_at"]


def test_normalize_name_ignores_common_suffixes_and_punctuation():
    assert normalize_name("Brian Thomas Jr.") == normalize_name("Brian Thomas")
    assert normalize_name("Kenneth Walker III") == normalize_name("Kenneth Walker")


def test_espn_team_url_handles_team_code_differences():
    assert espn_team_url("depth", "BUF").endswith("/name/buf")
    assert espn_team_url("depth", "LA").endswith("/name/lar")
    assert espn_team_url("roster", "WAS").endswith("/name/wsh")


def test_match_headlines_uses_full_name_in_url_and_labels_injury_watch():
    players = [
        {"player": "Starter Runner", "team": "BUF", "pos": "RB"},
        {"player": "Another Player", "team": "KC", "pos": "WR"},
    ]
    matched = match_headlines(players, [{
        "title": "Runner misses practice with injury",
        "date": "2026-09-04",
        "url": "https://www.espn.com/nfl/story/starter-runner-injury",
    }])
    assert matched["starter runner|BUF"][0]["severity"] == "watch"
    assert matched["starter runner|BUF"][0]["category"] == "Recent news"


def test_match_headlines_decodes_apostrophe_names_before_matching():
    players = [{"player": "D'Andre Swift", "team": "CHI", "pos": "RB"}]
    article = {
        "title": "D&#39;Andre Swift says &quot;ready&quot; after injury",
        "date": "2026-09-15",
        "url": "https://sports.yahoo.com/nfl/article/report.html?quote=%22&apostrophe=%27",
        "source": "Yahoo Sports",
    }
    matched = match_headlines(players, [article])
    assert len(matched) == 1
    events = next(iter(matched.values()))
    assert len(events) == 1
    assert events[0]["title"] == 'D\'Andre Swift says "ready" after injury'
    assert events[0]["date"] == article["date"]
    assert events[0]["source"] == {"title": "Yahoo Sports NFL News", "url": article["url"]}
    assert events[0]["severity"] == "watch"


def test_match_headlines_skips_ambiguous_roster_names():
    players = [{"player": "Same Name", "team": "BUF", "pos": "QB"}]
    headlines = [{
        "title": "Same Name changes teams",
        "date": "2026-09-04",
        "url": "https://www.espn.com/nfl/story/same-name",
    }]

    assert match_headlines(players, headlines, ambiguous_names={"samename"}) == {}


def test_build_player_news_creates_depth_roster_and_position_updates(tmp_path):
    rankings = tmp_path / "rankings.json"
    destination = tmp_path / "player_news.json"
    _rankings(rankings)
    roster = pd.DataFrame([
        {
            "team": "BUF",
            "status": "ACT",
            "full_name": "Starter Runner",
            "status_description_abbr": None,
            "headshot_url": "https://static.www.nfl.com/image/upload/f_auto,q_auto/league/starter",
            "birth_date": "1998-02-14",
        },
        {"team": "KC", "status": "RES", "full_name": "Reserve Receiver Jr.", "status_description_abbr": "R/I"},
    ])
    current_depth = pd.DataFrame([
        {"dt": "2026-09-04T12:00:00Z", "team": "BUF", "player_name": "New Backup", "pos_abb": "RB", "pos_rank": 1},
        {"dt": "2026-09-04T12:00:00Z", "team": "BUF", "player_name": "Starter Runner", "pos_abb": "RB", "pos_rank": 2},
        {"dt": "2026-09-04T12:00:00Z", "team": "KC", "player_name": "Reserve Receiver Jr.", "pos_abb": "WR", "pos_rank": 4},
    ])
    previous_depth = pd.DataFrame([
        {"dt": "2025-12-31T12:00:00Z", "team": "BUF", "player_name": "Old Backup", "pos_abb": "RB", "pos_rank": 1},
        {"dt": "2025-12-31T12:00:00Z", "team": "BUF", "player_name": "Starter Runner", "pos_abb": "RB", "pos_rank": 2},
        {"dt": "2025-12-31T12:00:00Z", "team": "KC", "player_name": "Reserve Receiver Jr.", "pos_abb": "WR", "pos_rank": 2},
    ])
    build_player_news(
        rankings,
        destination,
        season=2026,
        current_roster=roster,
        current_depth=current_depth,
        previous_depth=previous_depth,
        now=datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc),
    )
    payload = json.loads(destination.read_text(encoding="utf-8"))
    starter = payload["reports"]["starter runner|BUF"]
    reserve = payload["reports"]["reserve receiver|KC"]
    assert payload["player_count"] == 2
    assert starter["listed_team"] == "BUF"
    assert starter["current_team"] == "BUF"
    assert starter["headline_name_ambiguous"] is False
    assert starter["headshot_url"] == (
        "https://static.www.nfl.com/image/upload/"
        "f_auto,q_auto,w_160,c_fill,g_face/league/starter"
    )
    assert starter["birth_date"] == "1998-02-14"
    assert reserve["birth_date"] is None
    assert {event["category"] for event in starter["events"]} >= {"Depth chart", "Arrival", "Departure"}
    depth_event = next(event for event in starter["events"] if event["category"] == "Depth chart")
    assert depth_event["source"] == {
        "title": "View BUF depth chart at ESPN",
        "url": "https://www.espn.com/nfl/team/depth/_/name/buf",
    }
    assert starter["signal"] == "watch"
    assert reserve["signal"] == "risk"
    assert reserve["events"][0]["title"] == "Reserve-list status"
    assert reserve["events"][0]["source"]["url"] == "https://www.espn.com/nfl/team/roster/_/name/kc"


def test_build_player_news_records_both_listed_and_current_team(tmp_path):
    rankings = tmp_path / "rankings.json"
    destination = tmp_path / "player_news.json"
    rankings.write_text(json.dumps({
        "columns": ["overall_rank", "player", "team", "pos"],
        "boards": {"12team_2qb_te_premium_half_ppr": [[1, "Moved Player", "WAS", "WR"]]},
    }), encoding="utf-8")
    roster = pd.DataFrame([{
        "team": "NYG",
        "status": "ACT",
        "full_name": "Moved Player",
        "status_description_abbr": None,
        "headshot_url": "https://static.example.com/moved-player.png",
    }])
    current_depth = pd.DataFrame([{
        "dt": "2026-09-04T12:00:00Z",
        "team": "NYG",
        "player_name": "Moved Player",
        "pos_abb": "WR",
        "pos_rank": 2,
    }])
    depth_columns = ["dt", "team", "player_name", "pos_abb", "pos_rank"]

    build_player_news(
        rankings,
        destination,
        season=2026,
        current_roster=roster,
        current_depth=current_depth,
        previous_depth=pd.DataFrame(columns=depth_columns),
        now=datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc),
    )

    report = json.loads(destination.read_text(encoding="utf-8"))["reports"]["moved player|WAS"]
    assert report["listed_team"] == "WAS"
    assert report["current_team"] == "NYG"
    assert report["signal"] == "watch"
    assert report["team_changed"] is True
    assert report["only_team_change"] is True
    assert report["headshot_url"] == "https://static.example.com/moved-player.png"
    assert report["events"][0]["source"]["url"] == "https://www.espn.com/nfl/team/roster/_/name/nyg"
    depth_event = next(event for event in report["events"] if event["category"] == "Depth chart")
    assert depth_event["title"] == "Listed as WR2"
    assert depth_event["source"]["url"] == "https://www.espn.com/nfl/team/depth/_/name/nyg"


def test_player_id_prevents_same_name_roster_collision(tmp_path):
    rankings = tmp_path / "rankings.json"
    destination = tmp_path / "player_news.json"
    rankings.write_text(json.dumps({
        "columns": ["overall_rank", "player", "player_id", "team", "pos"],
        "boards": {"12team_2qb_te_premium_half_ppr": [[
            1, "DeVonta Smith", "00-0036912", "PHI", "WR",
        ]]},
    }), encoding="utf-8")
    roster = pd.DataFrame([
        {
            "gsis_id": "00-0036912",
            "full_name": "DeVonta Smith",
            "team": "PHI",
            "position": "WR",
            "status": "ACT",
            "status_description_abbr": None,
            "headshot_url": "https://static.example.com/eagles-smith.png",
        },
        {
            "gsis_id": "00-0041153",
            "full_name": "Devonta Smith",
            "team": "CAR",
            "position": "DB",
            "status": "DEV",
            "status_description_abbr": None,
            "headshot_url": "https://static.example.com/panthers-smith.png",
        },
    ])
    depth = pd.DataFrame([{
        "dt": "2026-09-04T12:00:00Z",
        "team": "PHI",
        "player_name": "DeVonta Smith",
        "pos_abb": "WR",
        "pos_rank": 1,
    }])

    build_player_news(
        rankings,
        destination,
        season=2026,
        current_roster=roster,
        current_depth=depth,
        previous_depth=depth,
        now=datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc),
    )

    report = json.loads(destination.read_text(encoding="utf-8"))["reports"]["devonta smith|PHI"]
    assert report["player_id"] == "00-0036912"
    assert report["current_team"] == "PHI"
    assert report["headshot_url"] == "https://static.example.com/eagles-smith.png"
    assert report["headline_name_ambiguous"] is True
    assert all(event["category"] != "Roster" for event in report["events"])


def test_position_fallback_separates_same_name_players_without_an_id(tmp_path):
    rankings = tmp_path / "rankings.json"
    destination = tmp_path / "player_news.json"
    rankings.write_text(json.dumps({
        "columns": ["overall_rank", "player", "team", "pos"],
        "boards": {"12team_2qb_te_premium_half_ppr": [[1, "Josh Allen", "BUF", "QB"]]},
    }), encoding="utf-8")
    roster = pd.DataFrame([
        {"full_name": "Josh Allen", "team": "BUF", "position": "QB", "status": "ACT"},
        {"full_name": "Josh Allen", "team": "JAX", "position": "DE", "status": "ACT"},
    ])
    depth = pd.DataFrame([{
        "dt": "2026-09-04T12:00:00Z",
        "team": "BUF",
        "player_name": "Josh Allen",
        "pos_abb": "QB",
        "pos_rank": 1,
    }])

    build_player_news(
        rankings,
        destination,
        season=2026,
        current_roster=roster,
        current_depth=depth,
        previous_depth=depth,
        now=datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc),
    )

    report = json.loads(destination.read_text(encoding="utf-8"))["reports"]["josh allen|BUF"]
    assert report["current_team"] == "BUF"
    assert all(event["category"] != "Roster" for event in report["events"])


def test_current_injury_is_published_as_structured_interface_data(tmp_path):
    rankings = tmp_path / "rankings.json"
    destination = tmp_path / "player_news.json"
    rankings.write_text(json.dumps({
        "columns": ["overall_rank", "player", "player_id", "team", "pos"],
        "boards": {"12team_2qb_te_premium_half_ppr": [[
            1, "Injured Runner", "00-0099999", "BUF", "RB",
        ]]},
    }), encoding="utf-8")
    roster = pd.DataFrame([{
        "gsis_id": "00-0099999", "full_name": "Injured Runner", "team": "BUF",
        "position": "RB", "status": "ACT", "headshot_url": None,
    }])
    depth = pd.DataFrame([{
        "dt": "2026-09-04T12:00:00Z", "team": "BUF",
        "player_name": "Injured Runner", "pos_abb": "RB", "pos_rank": 1,
    }])
    injuries = pd.DataFrame([{
        "week": 1, "gsis_id": "00-0099999", "full_name": "Injured Runner",
        "team": "BUF", "position": "RB", "report_primary_injury": "Ankle",
        "report_status": "Doubtful", "practice_primary_injury": "Ankle",
        "practice_status": "Did Not Participate",
    }])

    build_player_news(
        rankings,
        destination,
        season=2026,
        current_roster=roster,
        current_depth=depth,
        previous_depth=depth,
        injuries=injuries,
        schedule={"season": 2026, "games": [{"week": 1, "gameday": "2026-09-13", "home": "BUF", "away": "KC"}]},
        now=datetime(2026, 9, 10, 15, 0, tzinfo=timezone.utc),
    )

    report = json.loads(destination.read_text(encoding="utf-8"))["reports"]["injured runner|BUF"]
    assert report["signal"] == "risk"
    assert report["injury"] == {
        "name": "Ankle",
        "injuries": ["Ankle"],
        "status": "Doubtful",
        "report_status": "Doubtful",
        "practice_status": "Did Not Participate",
        "week": 1,
        "season": 2026,
        "current": True,
        "freshness": "current",
        "report_severity": "risk",
        "severity": "risk",
    }


def test_questionable_player_shows_primary_and_secondary_injuries_without_risk(tmp_path):
    rankings = tmp_path / "rankings.json"
    destination = tmp_path / "player_news.json"
    rankings.write_text(json.dumps({
        "columns": ["overall_rank", "player", "player_id", "team", "pos"],
        "boards": {"12team_2qb_te_premium_half_ppr": [[
            1, "Injured Runner", "00-0099999", "BUF", "RB",
        ]]},
    }), encoding="utf-8")
    roster = pd.DataFrame([{
        "gsis_id": "00-0099999", "full_name": "Injured Runner", "team": "BUF",
        "position": "RB", "status": "ACT", "headshot_url": None,
    }])
    depth = pd.DataFrame([{
        "dt": "2026-09-04T12:00:00Z", "team": "BUF",
        "player_name": "Injured Runner", "pos_abb": "RB", "pos_rank": 1,
    }])
    injuries = pd.DataFrame([{
        "week": 1, "gsis_id": "00-0099999", "full_name": "Injured Runner",
        "team": "BUF", "position": "RB", "report_primary_injury": "Ankle",
        "report_secondary_injury": "Knee", "report_status": "Questionable",
        "practice_primary_injury": "Ankle", "practice_secondary_injury": "Knee",
        "practice_status": "Limited Participation",
    }])

    build_player_news(
        rankings,
        destination,
        season=2026,
        current_roster=roster,
        current_depth=depth,
        previous_depth=depth,
        injuries=injuries,
        schedule={"season": 2026, "games": [{"week": 1, "gameday": "2026-09-13", "home": "BUF", "away": "KC"}]},
        now=datetime(2026, 9, 10, 15, 0, tzinfo=timezone.utc),
    )

    report = json.loads(destination.read_text(encoding="utf-8"))["reports"]["injured runner|BUF"]
    assert report["signal"] == "watch"
    assert report["injury"]["injuries"] == ["Ankle", "Knee"]
    assert report["injury"]["severity"] == "watch"


def test_roster_exemption_is_a_risk(tmp_path):
    rankings = tmp_path / "rankings.json"
    destination = tmp_path / "player_news.json"
    rankings.write_text(json.dumps({
        "columns": ["overall_rank", "player", "player_id", "team", "pos"],
        "boards": {"12team_2qb_te_premium_half_ppr": [[
            1, "Exempt Runner", "00-0099998", "GB", "RB",
        ]]},
    }), encoding="utf-8")
    roster = pd.DataFrame([{
        "gsis_id": "00-0099998", "full_name": "Exempt Runner", "team": "GB",
        "position": "RB", "status": "EXE", "status_description_abbr": "E02",
        "headshot_url": None,
    }])
    depth = pd.DataFrame([{
        "dt": "2026-09-04T12:00:00Z", "team": "GB",
        "player_name": "Exempt Runner", "pos_abb": "RB", "pos_rank": 1,
    }])

    build_player_news(
        rankings,
        destination,
        season=2026,
        current_roster=roster,
        current_depth=depth,
        previous_depth=depth,
        now=datetime(2026, 9, 4, 15, 0, tzinfo=timezone.utc),
    )

    report = json.loads(destination.read_text(encoding="utf-8"))["reports"]["exempt runner|GB"]
    assert report["signal"] == "risk"
    availability = next(event for event in report["events"] if event["category"] == "Availability")
    assert availability["severity"] == "risk"


INJURY_SCHEDULE = {"season": 2026, "games": [
    {"week": 3, "gameday": "2026-09-24", "home": "BUF", "away": "KC"},
    {"week": 3, "gameday": "2026-09-28", "home": "PHI", "away": "NYG"},
    {"week": 4, "gameday": "2026-10-01", "home": "BUF", "away": "KC"},
]}


def _injury_rows(season=2026, week=3, status="Out"):
    return pd.DataFrame([{"season": season, "week": week, "full_name": "Starter Runner", "team": "BUF",
                          "position": "RB", "report_status": status, "report_primary_injury": "Knee"}])


@pytest.mark.parametrize("season,week,freshness,current", [
    (2025, 18, "historical", False), (2026, 2, "historical", False),
    (2026, 4, "future", False), (2027, 1, "future", False), (2026, 3, "current", True),
])
def test_report_currentness_uses_schedule_season_and_week(season, week, freshness, current):
    rows = _injury_rows(season, week)
    context = _injury_context(rows, 2026, datetime(2026, 9, 27, tzinfo=timezone.utc), INJURY_SCHEDULE)
    event, injury = _injury_event({"player": "Starter Runner", "team": "BUF", "pos": "RB"}, rows, context)
    assert context["expected_week"] == 3
    assert injury["season"] == season and injury["week"] == week
    assert injury["current"] == current and injury["freshness"] == freshness
    assert event["severity"] == ("risk" if current else "info")
    assert event["category"] == ("Injury" if current else "Injury history")


def test_same_league_week_does_not_advance_after_a_team_game_and_expires_tuesday():
    rows = _injury_rows()
    monday = _injury_context(rows, 2026, datetime(2026, 9, 29, 3, 59, tzinfo=timezone.utc), INJURY_SCHEDULE)
    tuesday = _injury_context(rows, 2026, datetime(2026, 9, 29, 4, tzinfo=timezone.utc), INJURY_SCHEDULE)
    assert monday["expected_week"] == 3 and monday["status"] == "current"
    assert tuesday["expected_week"] == 4 and tuesday["status"] == "behind"
    assert tuesday["latest_report_week"] == 3
    assert tuesday["valid_from"] == "2026-09-29T00:00:00-04:00"
    assert tuesday["awaiting_until"] == "2026-09-30T12:00:00-04:00"
    _, injury = _injury_event({"player": "Starter Runner", "team": "BUF", "pos": "RB"}, rows, tuesday)
    assert not injury["current"] and injury["freshness"] == "historical"


def test_new_report_window_ends_by_wednesday_noon_or_first_game_day_and_never_covers_older_data():
    tuesday = datetime(2026, 9, 29, 10, tzinfo=timezone.utc)
    deadline = datetime(2026, 9, 30, 16, tzinfo=timezone.utc)
    assert "awaiting_until" not in _injury_context(_injury_rows(), 2026, deadline, INJURY_SCHEDULE)
    early_game = {"season": 2026, "games": [dict(INJURY_SCHEDULE["games"][-1], gameday="2026-09-29")]}
    assert "awaiting_until" not in _injury_context(_injury_rows(), 2026, tuesday, early_game)
    for rows in (_injury_rows(2026, 2), _injury_rows(2025, 3), _injury_rows(2026, 4), pd.DataFrame()):
        assert "awaiting_until" not in _injury_context(rows, 2026, tuesday, INJURY_SCHEDULE)


def test_byes_and_unverified_weeks_never_make_latest_reports_current():
    rows = _injury_rows()
    now = datetime(2026, 9, 27, tzinfo=timezone.utc)
    missing = _injury_context(rows, 2026, now, None)
    assert missing["expected_week"] is None and missing["status"] == "unknown"
    assert missing["latest_report_week"] == 3
    event, injury = _injury_event({"player": "Starter Runner", "team": "BUF", "pos": "RB"}, rows, missing)
    assert injury["current"] is False and event["severity"] == "info"
    bye = _injury_context(rows, 2026, now, {"season": 2026, "games": [INJURY_SCHEDULE["games"][1]]})
    _, injury = _injury_event({"player": "Starter Runner", "team": "BUF", "pos": "RB"}, rows, bye)
    assert injury["current"] is False
    assert _injury_context(pd.DataFrame(), 2026, now, INJURY_SCHEDULE)["status"] == "unavailable"


def test_build_retains_history_during_missing_reports_without_carrying_forward_risk(tmp_path):
    rankings, destination = tmp_path / "rankings.json", tmp_path / "player_news.json"
    _rankings(rankings)
    roster = pd.DataFrame([{"team": "BUF", "status": "ACT", "full_name": "Starter Runner", "position": "RB"},
                           {"team": "KC", "status": "ACT", "full_name": "Reserve Receiver", "position": "WR"}])
    depth = pd.DataFrame([{"dt": "2026-09-27T00:00:00Z", "team": "BUF", "player_name": "Starter Runner", "pos_abb": "RB", "pos_rank": 1},
                          {"dt": "2026-09-27T00:00:00Z", "team": "KC", "player_name": "Reserve Receiver", "pos_abb": "WR", "pos_rank": 1}])
    arguments = {"season": 2026, "current_roster": roster, "current_depth": depth, "previous_depth": depth,
                 "schedule": INJURY_SCHEDULE, "now": datetime(2026, 9, 27, 12, tzinfo=timezone.utc)}
    build_player_news(rankings, destination, injuries=_injury_rows(2026, 2), **arguments)
    payload = json.loads(destination.read_text())
    player = payload["reports"]["starter runner|BUF"]
    assert player["signal"] == "stable" and player["current_injury"] is None
    assert player["health_status"] == "unknown" and player["injury"]["week"] == 2
    assert payload["injury_context"]["status"] == "behind"
    build_player_news(rankings, destination, injuries=_injury_rows(), **arguments)
    player = json.loads(destination.read_text())["reports"]["starter runner|BUF"]
    assert player["signal"] == "risk" and player["current_injury"]["week"] == 3
    build_player_news(rankings, destination, injuries=pd.DataFrame(), **arguments)
    payload = json.loads(destination.read_text())
    player = payload["reports"]["starter runner|BUF"]
    assert player["signal"] == "stable" and player["current_injury"] is None
    assert player["health_status"] == "unknown" and player["injury"]["carried_forward"] is True
    assert player["injury"]["week"] == 3 and payload["injury_context"]["status"] == "unavailable"
    assert any(event["category"] == "Injury history" for event in player["events"])
