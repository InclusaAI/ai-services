"""Tests for pose generation (both formats), vocabulary, gloss and pose streaming."""

from __future__ import annotations

from app.api.rest import build_router
from app.api.stream import build_stream_router
from app.config import Settings
from app.gloss import to_gloss
from app.inference.engine import PoseEngine
from fastapi.testclient import TestClient
from inclusaai_ai_core import create_app


def _client(settings: Settings) -> TestClient:
    engine = PoseEngine(settings)
    app = create_app(
        settings,
        extra_routers=[build_router(engine, settings), build_stream_router(engine, settings)],
    )
    return TestClient(app)


def test_pose_default_keypoints(settings: Settings) -> None:
    client = _client(settings)
    with client:
        response = client.post(
            "/v1/pose",
            json={"text": "hello", "session_id": "s1", "start_ms": 100},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["phrase_id"] == "hello"
    assert body["fps"] == 30
    assert body["frame_count"] == len(body["frames"]) > 0
    first = body["frames"][0]
    assert first["frame_index"] == 0
    assert first["timestamp_ms"] == 100
    assert len(first["keypoints"]) == 51
    assert first["bones"] is None


def test_pose_bones_format(settings: Settings) -> None:
    client = _client(settings)
    with client:
        response = client.post(
            "/v1/pose",
            json={"text": "hello", "session_id": "s1", "format": "bones"},
        )
    assert response.status_code == 200
    body = response.json()
    first = body["frames"][0]
    assert first["keypoints"] is None
    bones = first["bones"]
    assert {"neck", "rightUpperArm", "rightLowerArm", "rightHand"} <= bones.keys()
    rotation = bones["rightUpperArm"]["rotation"]
    assert set(rotation) == {"x", "y", "z", "w"}
    # Unit quaternion (within float tolerance).
    assert abs(sum(v * v for v in rotation.values()) - 1.0) < 1e-6


def test_vocabulary(settings: Settings) -> None:
    client = _client(settings)
    with client:
        body = client.get("/v1/vocabulary").json()
    assert any(p["id"] == "hello" and p["gloss"] == "HELLO" for p in body["phrases"])
    assert "a" in body["fingerspellingAlphabet"]


def test_gloss_contract() -> None:
    response = to_gloss("I am going to the store")
    assert response.gloss_tokens[:3] == ["ME", "GO", "STORE"]
    assert response.expressions == ["neutral"]

    greeting = to_gloss("thank you")
    assert greeting.gloss_tokens == ["THANK-YOU"]


def test_pose_stream_frames(settings: Settings) -> None:
    client = _client(settings)
    with client:
        with client.websocket_connect("/v1/pose/stream?session_id=s1&format=bones") as ws:
            ws.send_text('{"type": "text", "text": "hello"}')
            frame = ws.receive_json()
            assert frame["type"] == "frame"
            assert "bones" in frame["frame"]
            # Drain the rest of the phrase's 8 frames, then commit the stream.
            for _ in range(7):
                assert ws.receive_json()["type"] == "frame"
            ws.send_text('{"type": "end"}')
            assert ws.receive_json()["type"] == "done"
