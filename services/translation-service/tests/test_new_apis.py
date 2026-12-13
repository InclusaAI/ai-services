"""Tests for ``/v1/languages`` and ``/v1/translate``."""

from __future__ import annotations

from app.api.rest import build_router
from app.config import Settings
from app.inference.engine import TranslationEngine
from fastapi.testclient import TestClient
from inclusaai_ai_core import create_app


def _client(settings: Settings) -> TestClient:
    engine = TranslationEngine(settings)
    app = create_app(settings, extra_routers=[build_router(engine, settings)])
    return TestClient(app)


def test_languages_reports_per_language_readiness(settings: Settings) -> None:
    client = _client(settings)
    with client:
        body = client.get("/v1/languages").json()
    by_code = {language["code"]: language for language in body["languages"]}
    assert by_code["fr"]["asr"] == "ready"
    assert by_code["ha"]["asr"] == "starting"
    assert by_code["ar"]["translation"] == "starting"
    assert by_code["yo"]["translation"] == "unavailable"
    assert by_code["en"]["translation"] == "ready"


def test_languages_downgrades_when_model_is_not_ready(settings: Settings) -> None:
    settings.model_name = "requested-but-missing"
    client = _client(settings)
    with client:
        body = client.get("/v1/languages").json()
    by_code = {language["code"]: language for language in body["languages"]}
    assert by_code["en"]["translation"] == "starting"


def test_translate_uses_aliases_and_rejects_unavailable_target(settings: Settings) -> None:
    client = _client(settings)
    with client:
        ok = client.post(
            "/v1/translate",
            json={"text": "hello", "sourceLanguage": "en", "targetLanguage": "fr"},
        )
        assert ok.status_code == 200
        assert ok.json() == {"translatedText": "[fr] hello", "detectedSourceLanguage": "en"}

        bad = client.post(
            "/v1/translate",
            json={"text": "hello", "sourceLanguage": "en", "targetLanguage": "yo"},
        )
        assert bad.status_code == 422


def test_detect_script() -> None:
    from app import language

    assert language.detect("مرحبا بالعالم") == "ar"
    assert language.detect("你好") == "zh"
    assert language.detect("hello") == "en"
