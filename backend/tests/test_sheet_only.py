"""Matches with only their scoresheet (core/sheet_only.py): a coach adds one for a played game
without a video, the sheet is typed in, the season's stats count it, and a video uploaded
later takes the match over with its sheet."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.media_helpers import H3, game_id
from tests.test_scoresheet_api import put, sheet_sets
from tests.test_scoring_api import OFFICIAL, match


def test_a_game_with_only_its_sheet(club: dict[str, TestClient], as_: Any) -> None:
    coach, player = club["coach"], as_("player-h3")
    gid = game_id(H3, 0)  # played, official sets OFFICIAL
    url = f"/api/teams/{H3}/games/{gid}/sheet"

    assert player.post(url).status_code == 403
    assert coach.post(f"/api/teams/{H3}/games/{game_id(H3, 5)}/sheet").status_code == 422
    game = coach.get(f"/api/games/{gid}/videos").json()
    assert game["game"]["team"]["can_add_sheet"] is True
    assert player.get(f"/api/games/{gid}/videos").json()["game"]["team"]["can_add_sheet"] is False

    r = coach.post(url)
    assert r.status_code == 201, r.text
    video = r.json()
    assert video["status"] == "sheet" and video["game_id"] == gid
    again = coach.post(url)
    assert again.status_code == 409 and again.json()["detail"]["video_id"] == video["id"]
    # The players see it, as a ready video.
    assert [v["id"] for v in player.get(f"/api/teams/{H3}/videos").json()] == [video["id"]]
    assert player.get(f"/api/videos/{video['id']}").status_code == 200

    played, _ = match()
    saved = put(coach, video, sheet_sets(played))
    assert saved.status_code == 200, saved.text
    assert [c["status"] for c in saved.json()["checks"]] == ["consistent"] * 4

    stats = coach.get(f"/api/teams/{H3}/stats").json()
    [m] = stats["matches"]
    assert m["video_id"] == video["id"] and m["tagged"] is False
    rotations = stats["season_box"]["rotations"]
    assert sum(line["rallies"] for line in rotations) == sum(a + b for a, b in OFFICIAL)

    # The video comes after all: the upload takes the match over, sheet and all.
    up = coach.post(
        f"/api/teams/{H3}/videos",
        json={
            "kind": "match",
            "game_id": gid,
            "files": [{"name": "C0001.MP4", "size": 1000, "type": "video/mp4"}],
        },
    )
    assert up.status_code == 201, up.text
    assert up.json()["id"] == video["id"] and up.json()["status"] == "uploading"
    sheet = coach.get(f"/api/videos/{video['id']}/scoresheet").json()
    assert sheet["exists"] is True
