"""Joining several videos of one match into one (core/join.py)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.fakes import FakeStore
from tests.media_helpers import (
    H3,
    THUMBS,
    claim,
    create_match,
    game_id,
    ingest_result,
    run_pipeline,
    transcode_result,
    upload_all,
    worker_client,
)
from tests.test_videos import MEDIA_CAPS
from wieplay.worker.handlers import _link_or_copy


def _ready_video(app: FastAPI, club: dict[str, TestClient], store: FakeStore) -> dict[str, Any]:
    coach = club["coach"]
    created = create_match(coach, sizes=(1000,))
    assert created.status_code == 201, created.text
    video = upload_all(coach, store, created.json())
    run_pipeline(worker_client(app, club["admin"], MEDIA_CAPS), MEDIA_CAPS, store)
    ready: dict[str, Any] = coach.get(f"/api/videos/{video['id']}").json()
    assert ready["status"] == "ready"
    return ready


def _finish(w: TestClient) -> None:
    while jobs := claim(w, MEDIA_CAPS):
        job = jobs[0]
        body = transcode_result(job) if job["kind"] == "transcode" else THUMBS
        assert w.post(f"/api/worker/jobs/{job['id']}/complete", json=body).status_code == 204


def test_two_set_videos_become_one(
    app: FastAPI, club: dict[str, TestClient], as_: Any, store: FakeStore, db_engine: Engine
) -> None:
    coach = club["coach"]
    first, second = _ready_video(app, club, store), _ready_video(app, club, store)
    # The second set was filmed first by the camera's clock: it goes first.
    with db_engine.begin() as conn:
        for vid, at in (
            (first["id"], "2026-11-30T19:40:00"),
            (second["id"], "2026-11-30T19:10:00"),
        ):
            conn.execute(
                text(
                    "UPDATE video SET capture = jsonb_build_object("
                    "'creation_time', CAST(:at AS text))"
                    " WHERE id = :id"
                ),
                {"at": at, "id": vid},
            )
        # The automatic analysis' own set is no one's work: the join still goes.
        conn.execute(
            text(
                "INSERT INTO period (id, video_id, no, start_ms, source, review, version)"
                " VALUES (gen_random_uuid(), :id, 1, 0, 'model', 'auto', 1)"
            ),
            {"id": first["id"]},
        )
    ids = [first["id"], second["id"]]

    assert as_("player-h3").post("/api/videos/join", json={"video_ids": ids}).status_code == 403
    assert coach.post("/api/videos/join", json={"video_ids": [ids[0], ids[0]]}).status_code == 422

    r = coach.post("/api/videos/join", json={"video_ids": ids})
    assert r.status_code == 201, r.text
    joined = r.json()
    assert joined["status"] == "queued"
    assert coach.post("/api/videos/join", json={"video_ids": ids}).status_code == 409  # running

    w = worker_client(app, club["admin"], MEDIA_CAPS)
    [ingest] = claim(w, MEDIA_CAPS)
    params = ingest["params"]
    assert params["replaces"] == [second["id"], first["id"]]
    with db_engine.connect() as conn:
        paths = dict(
            conn.execute(
                text(
                    "SELECT video_id::text, nas_path FROM video_source_file"
                    " WHERE video_id::text = ANY(:ids)"
                ),
                {"ids": ids},
            ).all()
        )
    assert [f["raw_path"] for f in params["files"]] == [paths[second["id"]], paths[first["id"]]]
    assert not any(f["object_key"] for f in params["files"])

    # The old videos stay until the joined one plays.
    assert (
        w.post(f"/api/worker/jobs/{ingest['id']}/complete", json=ingest_result(ingest)).status_code
        == 204
    )
    assert coach.get(f"/api/videos/{first['id']}").status_code == 200
    _finish(w)

    assert coach.get(f"/api/videos/{joined['id']}").json()["status"] == "ready"
    assert coach.get(f"/api/videos/{first['id']}").status_code == 404
    assert coach.get(f"/api/videos/{second['id']}").status_code == 404
    listed = coach.get(f"/api/games/{game_id(H3, 1)}/videos").json()["videos"]
    assert [v["id"] for v in listed] == [joined["id"]]
    with db_engine.connect() as conn:
        purged = (
            conn.execute(text("SELECT video_id::text FROM job WHERE kind = 'purge'"))
            .scalars()
            .all()
        )
        joined_log = conn.execute(
            text("SELECT count(*) FROM audit_log WHERE action = 'video_joined'")
        ).scalar()
    assert set(purged) == set(ids) and joined_log == 2


def test_a_video_someone_worked_on_is_not_joined(
    app: FastAPI, club: dict[str, TestClient], store: FakeStore, db_engine: Engine
) -> None:
    coach = club["coach"]
    first, second = _ready_video(app, club, store), _ready_video(app, club, store)
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE video SET name_us = 'KSCW' WHERE id = :id"), {"id": first["id"]})
    r = coach.post("/api/videos/join", json={"video_ids": [first["id"], second["id"]]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "worked_on"


def test_work_started_during_the_join_keeps_that_video(
    app: FastAPI, club: dict[str, TestClient], store: FakeStore, db_engine: Engine
) -> None:
    coach = club["coach"]
    first, second = _ready_video(app, club, store), _ready_video(app, club, store)
    r = coach.post("/api/videos/join", json={"video_ids": [first["id"], second["id"]]})
    assert r.status_code == 201, r.text
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE video SET name_us = 'KSCW' WHERE id = :id"), {"id": second["id"]})
    w = worker_client(app, club["admin"], MEDIA_CAPS)
    [ingest] = claim(w, MEDIA_CAPS)
    assert (
        w.post(f"/api/worker/jobs/{ingest['id']}/complete", json=ingest_result(ingest)).status_code
        == 204
    )
    _finish(w)
    assert coach.get(f"/api/videos/{first['id']}").status_code == 404
    assert coach.get(f"/api/videos/{second['id']}").status_code == 200


def test_a_linked_original_survives_the_old_folder(tmp_path: Path) -> None:
    old = tmp_path / "old"
    old.mkdir()
    source = old / "01_set1.mp4"
    source.write_bytes(b"video")
    target = tmp_path / "new" / "01_set1.mp4"
    target.parent.mkdir()
    _link_or_copy(source, target)
    source.unlink()  # the old video's purge
    assert target.read_bytes() == b"video"
    assert not target.with_suffix(".mp4.part").exists()
