"""Persistent binary WebSocket for streaming ASR (``/v1/transcribe/stream``).

The REST ``POST /v1/transcribe`` pays an HTTP handshake per 100 ms chunk. This
endpoint keeps one connection open and accepts raw ``pcm_s16le`` slices (16 kHz,
mono, 16-bit) as *binary* frames, emitting partial hypotheses as they accumulate
and a single final commit when the client signals end-of-speech.

Client protocol
---------------
* connect: ``/v1/transcribe/stream?session_id=s1&sample_rate=16000``
* send: binary frames of ~100 ms of PCM (3200 bytes at 16 kHz)
* send (optional): a JSON text frame ``{"type": "end"}`` to commit immediately
* receive: ``{"type":"partial","text":...,"startMs":...,"endMs":...}`` then
  ``{"type":"final", ...}``

Disconnecting without an explicit ``end`` still commits whatever is buffered, so
a client that simply closes its mic gets a final transcript rather than losing it.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from inclusaai_contracts.api import TranscriptionMessage, TranscriptMessageType
from inclusaai_utils import now_ms

from app.config import Settings
from app.inference.engine import AsrEngine, Transcription
from app.insights import InsightStore


def build_stream_router(
    engine: AsrEngine, settings: Settings, insights: InsightStore | None = None
) -> APIRouter:
    router = APIRouter(tags=["asr-stream"])

    @router.websocket("/v1/transcribe/stream")
    async def transcribe_stream(
        websocket: WebSocket,
        session_id: str | None = None,
        sample_rate: int = 16000,
        encoding: str = "pcm_s16le",
        window_ms: int = 1000,
    ) -> None:
        await websocket.accept()
        sid = session_id or f"stream-{id(websocket)}"
        # 16-bit mono PCM: bytes = sample_rate * 2 * ms / 1000.
        bytes_per_window = max(1, sample_rate * 2 * max(1, window_ms) // 1000)
        buffer = bytearray()
        started_ms = now_ms()
        committed: list[str] = []
        pending: list[TranscriptionMessage] = []

        def emit(transcriptions: list[Transcription], *, final: bool) -> None:
            if not transcriptions:
                return
            text = " ".join(t.text for t in transcriptions if t.text).strip()
            if not text:
                return
            message = TranscriptionMessage(
                type=TranscriptMessageType.FINAL if final else TranscriptMessageType.PARTIAL,
                text=text,
                start_ms=transcriptions[0].start_ms,
                end_ms=transcriptions[-1].end_ms,
                is_final=final,
                session_id=sid,
                confidence=next(
                    (t.confidence for t in transcriptions if t.confidence is not None), None
                ),
            )
            pending.append(message)
            # Every emitted hypothesis contributes to the eventual final commit.
            committed.append(text)
            if insights is not None:
                insights.record_transcript(
                    sid,
                    text,
                    timestamp_ms=message.start_ms,
                    confidence=message.confidence,
                    duration_ms=message.end_ms - message.start_ms or 1000,
                )

        async def drain() -> None:
            for out in pending:
                await websocket.send_json(out.model_dump(by_alias=True, exclude_none=True))
            pending.clear()

        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                payload = message.get("bytes")
                if payload is not None:
                    buffer.extend(payload)
                    while len(buffer) >= bytes_per_window:
                        window = bytes(buffer[:bytes_per_window])
                        del buffer[:bytes_per_window]
                        # The stub engine is O(len(pcm)); a real model is CPU-bound.
                        # Offload so slow devices keep draining the socket.
                        results = await asyncio.to_thread(
                            engine.transcribe,
                            window,
                            sample_rate=sample_rate,
                            base_ms=started_ms,
                        )
                        emit(results, final=False)
                    await drain()
                    continue

                text = message.get("text") or ""
                try:
                    control = json.loads(text) if text else {}
                except json.JSONDecodeError:
                    control = {}
                if isinstance(control, dict) and control.get("type") in {
                    "end",
                    "stop",
                    "final",
                    "commit",
                }:
                    if buffer:
                        results = await asyncio.to_thread(
                            engine.transcribe,
                            bytes(buffer),
                            sample_rate=sample_rate,
                            base_ms=started_ms,
                        )
                        buffer.clear()
                        emit(results, final=False)
                    await drain()
                    break
                # Other JSON control frames (e.g. a config ping) are no-ops; echo the
                # negotiated parameters so clients can confirm the connection.
                await websocket.send_json(
                    {
                        "type": "state",
                        "sessionId": sid,
                        "sampleRate": sample_rate,
                        "encoding": encoding,
                    }
                )
        except WebSocketDisconnect:
            pass
        finally:
            if buffer:
                results = engine.transcribe(
                    bytes(buffer), sample_rate=sample_rate, base_ms=started_ms
                )
                emit(results, final=False)
                await drain()
            with suppress(Exception):  # client may already be gone
                await websocket.send_json(
                    TranscriptionMessage(
                        type=TranscriptMessageType.FINAL,
                        text=" ".join(committed).strip(),
                        start_ms=started_ms,
                        end_ms=now_ms(),
                        is_final=True,
                        session_id=sid,
                    ).model_dump(by_alias=True, exclude_none=True)
                )

    return router
