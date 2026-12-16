"""Language helpers: normalization, supported set, readiness and detection."""

from __future__ import annotations

import re
from dataclasses import dataclass

from inclusaai_contracts.api import LanguagesResponse, LanguageSupport, ReadinessStatus

# TODO(contracts): source the authoritative supported-language set from
# @inclusaai/kafka-contracts / the PRD once available.
SUPPORTED_LANGUAGES = {"en", "es", "fr", "de", "pt", "ar", "zh"}


@dataclass(frozen=True)
class LanguageInfo:
    name: str
    asr: ReadinessStatus
    translation: ReadinessStatus


# Declared readiness per the frontend's Service Status badges: a language can
# be ready for translation while its ASR model is still starting, or absent
# entirely. These are honest placeholders until the model registry publishes a
# per-language capability manifest.
_CATALOG: dict[str, LanguageInfo] = {
    "en": LanguageInfo("English (US)", ReadinessStatus.READY, ReadinessStatus.READY),
    "es": LanguageInfo("Spanish", ReadinessStatus.READY, ReadinessStatus.READY),
    "fr": LanguageInfo("French", ReadinessStatus.READY, ReadinessStatus.READY),
    "de": LanguageInfo("German", ReadinessStatus.READY, ReadinessStatus.READY),
    "pt": LanguageInfo("Portuguese", ReadinessStatus.READY, ReadinessStatus.READY),
    "ar": LanguageInfo("Arabic", ReadinessStatus.READY, ReadinessStatus.STARTING),
    "zh": LanguageInfo("Chinese", ReadinessStatus.STARTING, ReadinessStatus.READY),
    "ha": LanguageInfo("Hausa", ReadinessStatus.STARTING, ReadinessStatus.READY),
    "yo": LanguageInfo("Yoruba", ReadinessStatus.UNAVAILABLE, ReadinessStatus.UNAVAILABLE),
}

_ARABIC = re.compile(r"[\u0600-\u06ff]")
_CHINESE = re.compile(r"[\u4e00-\u9fff]")


def normalize(code: str) -> str:
    return code.strip().lower()


def is_supported(code: str) -> bool:
    return normalize(code) in SUPPORTED_LANGUAGES


def detect(text: str) -> str:
    """Best-effort script/language detection for the response contract.

    A real detector belongs in the model; this covers the common broadcast cases
    (Arabic and Chinese scripts) and defaults to English for Latin text.
    """
    if _ARABIC.search(text):
        return "ar"
    if _CHINESE.search(text):
        return "zh"
    return "en"


def languages_response(engine_ready: bool) -> LanguagesResponse:
    """Build ``GET /v1/languages`` from the catalog and the live engine state.

    A requested-but-unloaded real model downgrades every otherwise-ready
    translation status to ``starting`` rather than advertising a capability the
    service cannot currently deliver.
    """
    languages: list[LanguageSupport] = []
    for code, info in _CATALOG.items():
        translation = info.translation
        if not engine_ready and translation == ReadinessStatus.READY:
            translation = ReadinessStatus.STARTING
        languages.append(
            LanguageSupport(code=code, name=info.name, asr=info.asr, translation=translation)
        )
    return LanguagesResponse(languages=languages)
