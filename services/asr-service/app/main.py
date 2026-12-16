"""asr-service entrypoint.

Builds the shared FastAPI app (health, readiness, metrics, structured logging,
tracing) and attaches the ASR pipeline to its lifespan plus the debug REST router,
the streaming WebSocket endpoint, and presenter telemetry.

Run with:  uv run uvicorn app.main:app --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

from inclusaai_ai_core import create_app, run

from app.api.insights import build_insights_router
from app.api.rest import build_router
from app.api.stream import build_stream_router
from app.config import settings
from app.insights import InsightStore
from app.pipeline import AsrPipeline

pipeline = AsrPipeline(settings)
insights = InsightStore()
app = create_app(
    settings,
    pipeline=pipeline,
    extra_routers=[
        build_router(pipeline.engine, settings, insights),
        build_stream_router(pipeline.engine, settings, insights),
        build_insights_router(insights),
    ],
)


if __name__ == "__main__":
    run(app, settings)
