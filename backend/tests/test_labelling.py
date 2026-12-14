"""The training page's list (web /training): rallies to tag in full, and when each is done."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fakes import FakeStore
from tests.media_helpers import MEDIA_CAPS, create_match, run_pipeline, upload_all, worker_client
from wieplay.core.models import Event


def rally(start: int, end: int) -> dict[str, Any]:
    return {"id": str(uuid.uuid4()), "kind": "rally", "start_ms": start, "end_ms": end}


def test_rallies_to_tag_are_listed_with_what_is_left(
    app: FastAPI, club: dict[str, TestClient], store: FakeStore, as_: Any
) -> None:
    coach, admin = club["coach"], club["admin"]
    video = upload_all(coach, store, create_match(coach).json())
    run_pipeline(worker_client(app, admin, MEDIA_CAPS), MEDIA_CAPS, store)
    period = {"id": str(uuid.uuid4()), "no": 1, "start_ms": 0, "first_serve": "us"}
    r1, r2 = rally(10_000, 20_000), rally(21_000, 30_000)
    body = {"periods": [period], "segments": [r1, r2]}
    assert coach.post(f"/api/videos/{video['id']}/changes", json=body).status_code == 200

    add = {"segment_ids": [r1["id"], r2["id"]], "note": "test set"}
    assert coach.post("/api/labelling", json=add).status_code == 403  # admins only
    assert admin.post("/api/labelling", json=add).status_code == 204
    assert admin.post("/api/labelling", json=add).status_code == 204  # again: no duplicates
    bad = {"segment_ids": [str(uuid.uuid4())]}
    assert admin.post("/api/labelling", json=bad).status_code == 422

    # WiePlay suggested a serve in rally 1; a person tagged a touch in rally 2.
    with app.state.sessionmaker() as db:
        db.add(
            Event(
                id=uuid.uuid4(), video_id=uuid.UUID(video["id"]), segment_id=uuid.UUID(r1["id"]),
                sport="volleyball", taxonomy_version=1, code="S", t_ms=10_500, side="us",
                attributes={}, source="model", review="check", version=1,
            )
        )  # fmt: skip
        db.commit()
    tag = {"id": str(uuid.uuid4()), "code": "S", "t_ms": 21_500, "side": "us",
           "attributes": {}, "time_precision": "live"}  # fmt: skip
    assert (
        coach.post(f"/api/videos/{video['id']}/changes", json={"events": [tag]}).status_code == 200
    )

    [listed] = admin.get("/api/labelling").json()
    assert listed["video_id"] == video["id"]
    one, two = listed["rallies"]
    assert (one["open"], one["answered"], one["tagged"], one["done"]) == (1, 0, 0, False)
    assert one["set_no"] == 1 and one["note"] == "test set"
    assert (two["open"], two["tagged"], two["done"]) == (0, 1, True)
    assert coach.get("/api/labelling").status_code == 403

    assert admin.delete(f"/api/labelling/{r2['id']}").status_code == 204
    assert [r["segment_id"] for r in admin.get("/api/labelling").json()[0]["rallies"]] == [r1["id"]]
