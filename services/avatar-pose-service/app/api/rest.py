"""Public REST routes for avatar-pose-service.

Exposes:
- ``POST /v1/pose``        — 30fps keypoint or bone-rotation pose sequence for text
- ``GET  /v1/vocabulary``  — the closed-set vocabulary the service can render
- ``POST /v1/gloss``       — natural text -> sign gloss tokens
"""

from __future__ import annotations

from fastapi import APIRouter
from inclusaai_contracts.api import (
    GlossRequest,
    GlossResponse,
    PoseRequest,
    PoseResponse,
    VocabularyEntry,
    VocabularyResponse,
)
from inclusaai_sign_vocab import FINGERSPELL_ALPHABET, PHRASES

from app.config import Settings
from app.frames import frames_for
from app.gloss import to_gloss
from app.inference.engine import PoseEngine


def build_router(engine: PoseEngine, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["avatar-pose"])

    @router.post("/pose", response_model=PoseResponse)
    def pose(request: PoseRequest) -> PoseResponse:
        """Generate a 30fps pose sequence for ``text``.

        ``format="keypoints"`` (default) returns raw MediaPipe landmarks;
        ``format="bones"`` returns canonical bone rotations so the client can
        drive a rigged GLB without running inverse kinematics per frame.
        """
        phrase_id, frames = frames_for(
            engine,
            request.text,
            start_ms=request.start_ms,
            fps=settings.fps,
            format=request.format,
        )
        return PoseResponse(
            session_id=request.session_id,
            phrase_id=phrase_id,
            fps=settings.fps,
            frame_count=len(frames),
            format=request.format,
            frames=frames,
        )

    @router.get("/vocabulary", response_model=VocabularyResponse)
    def vocabulary() -> VocabularyResponse:
        """The closed-set sign vocabulary (out-of-vocabulary falls back to fingerspelling)."""
        return VocabularyResponse(
            phrases=[
                VocabularyEntry(id=p.id, english=p.english, gloss=p.gloss, category=p.category)
                for p in PHRASES
            ],
            fingerspelling_alphabet=list(FINGERSPELL_ALPHABET),
            note="Starter vocabulary; ASL glosses are unverified placeholders (ADR-0002).",
        )

    @router.post("/gloss", response_model=GlossResponse)
    def gloss(request: GlossRequest) -> GlossResponse:
        """Translate natural-language text into sign gloss tokens."""
        return to_gloss(request.text, request.sign_language)

    return router
