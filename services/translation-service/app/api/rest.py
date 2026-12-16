"""Public REST routes for translation-service.

Exposes:
- ``GET  /v1/languages`` — per-language ASR/translation readiness for the UI badges
- ``POST /v1/translate``  — translate a text string between two languages
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from inclusaai_contracts.api import (
    LanguagesResponse,
    TranslateRequest,
    TranslateResponse,
)

from app import language
from app.config import Settings
from app.inference.engine import TranslationEngine


def build_router(engine: TranslationEngine, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/v1", tags=["translation"])

    @router.get("/languages", response_model=LanguagesResponse)
    def languages() -> LanguagesResponse:
        """Report readiness per language, reflecting the live engine state."""
        return language.languages_response(engine_ready=engine.ready)

    @router.post("/translate", response_model=TranslateResponse)
    def translate(request: TranslateRequest) -> TranslateResponse:
        """Translate ``text`` into ``targetLanguage``."""
        detected = language.detect(request.text)
        source = language.normalize(request.source_language) or detected
        target = language.normalize(request.target_language)
        if not language.is_supported(target):
            raise HTTPException(
                status_code=422,
                detail=f"target language {target!r} is not available for translation",
            )
        translated = engine.translate(request.text, source=source, target=target)
        return TranslateResponse(
            translated_text=translated,
            detected_source_language=source,
        )

    return router
