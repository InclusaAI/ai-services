"""Tests for the streaming ASR and presenter-telemetry endpoints."""

from __future__ import annotations

from app.api.insights import build_insights_router
from app.api.rest import build_router
from app.api.stream import build_stream_router
from app.config import Settings
from app.inference.engine import AsrEngine
from app.insights import InsightStore
from fastapi.testclient import TestClient
from inclusaai_ai_core import create_app
from inclusaai_contracts.events import AudioChunk
from inclusaai_utils import now_ms


def _app(settings: Settings) -> tuple[TestClient, InsightStore]:
    insights = InsightStore()
    engine = AsrEngine(settings)
    app = create_app(
        settings,
        extra_routers=[
            build_router(engine, settings, insights),
            build_stream_router(engine, settings, insights),
            build_insights_router(insights),
        ],
    )
    return TestClient(app), insights


def test_websocket_stream_emits_partial_then_final(settings: Settings) -> None:
    client, insights = _app(settings)
    with client:
        with client.websocket_connect("/v1/transcribe/stream?session_id=s1&window_ms=100") as ws:
            # 16 kHz * 2 bytes * 100 ms = 3200 bytes per window.
            ws.send_bytes(b"0" * 3200)
            partial = ws.receive_json()
            assert partial["type"] == "partial"
            assert partial["sessionId"] == "s1"
            assert isinstance(partial["startMs"], int)
            assert partial["endMs"] >= partial["startMs"]
            ws.send_text('{"type": "end"}')
            final = ws.receive_json()
            assert final["type"] == "final"
            assert final["isFinal"] is True
            assert partial["text"] in final["text"]
    assert insights.snapshot("s1").sample_count >= 1


def test_rest_transcribe_feeds_insights_and_endpoint_reports_them(
    settings: Settings, audio_chunk: AudioChunk
) -> None:
    client, _ = _app(settings)
    with client:
        response = client.post(
            "/v1/transcribe",
            json={
                **audio_chunk.model_dump(),
                "timestamp_ms": now_ms(),
            },
        )
        assert response.status_code == 200
        insight = client.get("/v1/sessions/s1/insights")
        assert insight.status_code == 200
        body = insight.json()
        assert body["sessionId"] == "s1"
        assert body["sampleCount"] == 1
        assert body["paceStatus"] in {"slow", "optimal", "fast"}
        assert "timestampMs" in body  # aliased camelCase keys are present


def test_insight_store_window_and_recommendations() -> None:
    store = InsightStore()
    # 145 words in 60 seconds -> ~145 wpm (optimal band 130-160).
    words = " ".join(["hello"] * 145)
    store.record_transcript("s2", words, timestamp_ms=1000)
    snapshot = store.snapshot("s2", now=61_000)
    assert 140 <= snapshot.wpm <= 150
    assert snapshot.pace_status.value == "optimal"
    assert "optimal" in (snapshot.recommendation or "").lower()
    # Old samples fall out of the sliding window.
    assert store.snapshot("s2", now=200_000).sample_count == 0
