"""Presenter live AI-assistant telemetry (``GET /v1/sessions/{id}/insights``)."""

from __future__ import annotations

from fastapi import APIRouter
from inclusaai_contracts.api import InsightSnapshot

from app.insights import InsightStore


def build_insights_router(insights: InsightStore) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["insights"])

    @router.get("/sessions/{session_id}/insights", response_model=InsightSnapshot)
    def get_insights(session_id: str) -> InsightSnapshot:
        """Current speaking pace, clarity and engagement for a live session.

        A session with no samples yet returns an empty snapshot (``sampleCount: 0``)
        rather than a 404, so the UI can poll from the moment a broadcast starts.
        """
        return insights.snapshot(session_id)

    return router
