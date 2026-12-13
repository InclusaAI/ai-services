"""Live 30fps pose WebSocket (``/v1/pose/stream``).

Rather than buffering a whole sentence before rendering (``POST /v1/pose``),
the client pushes text chunks as they are finalised by ASR/translation and the
service streams pose frames back immediately, keeping the avatar's audio clock
and animation in step.

Client protocol
---------------
* connect: ``/v1/pose/stream?session_id=s1&format=bones``
* send JSON: ``{"type": "text", "text": "hello everyone"}`` (or just ``{"text": ...}``)
* send JSON: ``{"type": "end"}`` when the utterance is complete
* receive: ``{"type":"frame","frame":{...}}`` messages, then ``{"type":"done"}``
"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from inclusaai_contracts.api import PoseFormat, PoseStreamMessage

from app.config import Settings
from app.frames import frames_for
from app.inference.engine import PoseEngine


def build_stream_router(engine: PoseEngine, settings: Settings) -> APIRouter:
    router = APIRouter(tags=["avatar-pose-stream"])

    @router.websocket("/v1/pose/stream")
    async def pose_stream(
        websocket: WebSocket,
        session_id: str | None = None,
        format: PoseFormat = PoseFormat.KEYPOINTS,
        start_ms: int = 0,
    ) -> None:
        await websocket.accept()
        sid = session_id or f"pose-{id(websocket)}"
        clock = start_ms
        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                raw = message.get("text") or ""
                try:
                    payload = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    await websocket.send_json(
                        PoseStreamMessage(type="error", message="invalid JSON").model_dump(
                            by_alias=True, exclude_none=True
                        )
                    )
                    continue
                if not isinstance(payload, dict):
                    continue
                kind = payload.get("type", "text")
                if kind in {"end", "stop", "final"}:
                    break
                text = payload.get("text") or ""
                if not isinstance(text, str) or not text.strip():
                    continue
                chunk_start = int(payload.get("start_ms", clock))
                _, frames = await asyncio.to_thread(
                    frames_for,
                    engine,
                    text,
                    start_ms=chunk_start,
                    fps=settings.fps,
                    format=format,
                )
                for frame in frames:
                    await websocket.send_json(
                        PoseStreamMessage(type="frame", session_id=sid, frame=frame).model_dump(
                            by_alias=True, exclude_none=True
                        )
                    )
                clock = chunk_start + len(frames) * max(1, int(1000 / settings.fps))
        except WebSocketDisconnect:
            pass
        finally:
            with suppress(Exception):  # client may already be gone
                await websocket.send_json(
                    PoseStreamMessage(type="done", session_id=sid).model_dump(
                        by_alias=True, exclude_none=True
                    )
                )

    return router
