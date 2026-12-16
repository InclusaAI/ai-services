"""Public REST routes for avatar-pose-service.

Exposes:
- ``POST /v1/pose``        — 30fps keypoint or bone-rotation pose sequence for text
- ``GET  /v1/vocabulary``  — the closed-set vocabulary the service can render
- ``POST /v1/gloss``       — natural text -> sign gloss tokens

Merged resolution for the deploy/setup <-> main conflict: the response
shapes are the shared contracts from ``inclusaai_contracts.api`` (the
documented frontend contract, PR #12), while the OpenAPI example carried a
filled-in request body as a *map* of Example objects (the deploy/setup fix),
so Swagger UI "Try it out" sends a request that actually works. The
vocabulary response additionally carries ``fps``/``phrase_count``/
``fingerspelling`` for the older debug-surface consumers.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body
from fastapi.openapi.models import Example
from inclusaai_contracts.api import (
    GlossRequest,
    GlossResponse,
    PoseRequest,
    PoseResponse,
    VocabularyEntry,
    VocabularyResponse,
)
from inclusaai_sign_vocab import FINGERSPELL_ALPHABET, PHRASES, phrase_ids

from app.config import Settings
from app.frames import frames_for
from app.gloss import to_gloss
from app.inference.engine import PoseEngine

_POSE_EXAMPLE_OPENAPI = Example(
    value={"text": "hello there", "session_id": "demo-session", "start_ms": 0},
    summary="Sign text from transcript or translation",
)


def build_router(engine: PoseEngine, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["avatar-pose"])

    @router.post("/pose", response_model=PoseResponse)
    def pose(
        request: Annotated[
            PoseRequest,
            # A dict, not a list: OpenAPI requires `examples` to be a MAP. A list is
            # passed through as an invalid array and Swagger UI falls back to the
            # schema, so no example renders.
            Body(openapi_examples={"signText": _POSE_EXAMPLE_OPENAPI}),
        ],
    ) -> PoseResponse:
        """Generate a 30fps pose sequence for ``text``.

        In-vocabulary text returns the phrase's frames with its ``phrase_id``
        set; out-of-vocabulary text is fingerspelled (``phrase_id`` null).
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
        """The closed-set sign vocabulary (out-of-vocabulary falls back to fingerspelling).

        Identical to what the sign-recognition service classifies against, so
        the two cannot drift — the matched-pair guarantee (ADR-0002).
        """
        alphabet = list(FINGERSPELL_ALPHABET)
        return VocabularyResponse(
            phrases=[
                VocabularyEntry(id=p.id, english=p.english, gloss=p.gloss, category=p.category)
                for p in PHRASES
            ],
            fingerspelling_alphabet=alphabet,
            fingerspelling=alphabet,
            phrase_count=len(phrase_ids()),
            fps=settings.fps,
            note="Starter vocabulary; ASL glosses are unverified placeholders (ADR-0002).",
        )

    @router.post("/gloss", response_model=GlossResponse)
    def gloss(request: GlossRequest) -> GlossResponse:
        """Translate natural-language text into sign gloss tokens."""
        return to_gloss(request.text, request.sign_language)

    return router
