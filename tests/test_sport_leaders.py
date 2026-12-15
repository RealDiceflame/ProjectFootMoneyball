from copy import deepcopy

import pytest

from app.sport_leaders import refresh_leaders, validate_leaders


def schedule():
    return {"season": "2026–27", "league": "NBA", "games": [{"status": "final", "phase": "regular"}]}


def fetch(league, year):
    assert (league, year) == ("NBA", 2026)
    return {"source": {"name": "Stats", "url": "https://example.org/nba/stats"},
            "categories": [{"id": abbr, "label": abbr, "unit": abbr, "rows": [
                {"id": str(i), "name": f"Player {i}", "team": "A", "value": value}
                for i, value in enumerate((19.7, 18.2, 18.2))]} for abbr in ("PPG", "APG", "RPG")]}


def unavailable(*args):
    raise ValueError("No leaderboard")


def test_valid_ties_and_independent_leader_recovery():
    saved = schedule()
    assert refresh_leaders(saved, None, fetch=fetch)
    changed = schedule()
    changed["games"][0]["homeScore"] = 111
    assert not refresh_leaders(changed, saved, fetch=unavailable)
    assert changed["games"][0]["homeScore"] == 111
    assert changed["leaders"] == saved["leaders"]
    for old in [{**saved, "season": "2025–26"}, {**saved, "league": "NHL"}, None]:
        new = schedule()
        assert not refresh_leaders(new, old, fetch=unavailable)
        assert "leaders" not in new


def test_early_season_has_no_guessed_leaders():
    board = schedule()
    board["games"][0]["phase"] = "preseason"
    assert refresh_leaders(board, None, fetch=unavailable)
    assert "leaders" not in board


@pytest.mark.parametrize("broken", ["FBS", "FCS"])
def test_college_leaders_recover_independently_and_reject_wrong_subdivision(broken):
    # Schools can share an abbreviation. The team ID must also match.
    teams = [{"id": "1", "abbr": "A", "fbs": True, "fcs": False},
             {"id": "2", "abbr": "A", "fbs": False, "fcs": True}]
    board = {**schedule(), "league": "CFB", "season": "2026", "teams": teams}
    saved = deepcopy(board)

    def college(division, year):
        table = fetch("NBA", year)
        for category in table["categories"]:
            for row in category["rows"]:
                row.update(teamId="1" if division == "FBS" else "2", name=division + row["name"])
        return table

    assert refresh_leaders(saved, None, fetch=college)

    def wrong(division, year):
        result = college("FCS" if broken == "FBS" else "FBS", year)
        result["categories"][0]["rows"][0]["name"] = "Updated"
        return result

    assert not refresh_leaders(board, saved, fetch=wrong)
    for division, field in [("FBS", "leaders"), ("FCS", "fcsLeaders")]:
        if division == broken:
            assert board[field] == saved[field]
        else:
            assert board[field]["categories"][0]["rows"][0]["name"] == "Updated"


@pytest.mark.parametrize("change", [{"value": -1}, {"value": float("nan")}, {"value": 20},
                                    {"value": True}, {"team": ""}, {"name": " "}, {"id": "0"}])
def test_bad_player_data_cannot_replace_previous_table(change):
    previous = schedule()
    assert refresh_leaders(previous, None, fetch=fetch)
    broken = deepcopy(previous["leaders"])
    broken["categories"][0]["rows"][1].update(change)
    board = schedule()
    assert not refresh_leaders(board, previous, fetch=lambda *_: broken)
    assert board["leaders"] == previous["leaders"]


def test_bad_categories_and_untrusted_sources():
    saved = schedule()
    assert refresh_leaders(saved, None, fetch=fetch)
    good = saved["leaders"]
    for change in [{"categories": good["categories"][:2]}, {"categories": good["categories"] * 2},
                   {"season": "2023–24"}, {"source": {"name": "Stats", "url": "javascript:void(0)"}}]:
        with pytest.raises(ValueError):
            validate_leaders({**good, **change}, saved["season"])
