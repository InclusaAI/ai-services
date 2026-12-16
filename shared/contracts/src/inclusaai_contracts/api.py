"""HTTP/WebSocket request & response DTOs for the public AI APIs.

The Kafka event models in :mod:`inclusaai_contracts.events` describe traffic on the
internal event bus. This module describes the *client-facing* JSON shapes used by
``@inclusaai/api-client`` (and by the WebSocket streams), so the frontend and the
services share one source of truth.

Wire shapes intentionally follow the documented frontend contract (camelCase keys
such as ``startMs`` / ``sourceLanguage``). Python code uses idiomatic snake_case
field names; ``populate_by_name=True`` means both spellings are accepted on input,
and FastAPI serialises responses by alias by default.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ApiModel(BaseModel):
    """Base for client-facing DTOs: accept both snake_case and camelCase on input."""

    model_config = ConfigDict(populate_by_name=True)


# --------------------------------------------------------------------------- #
# ASR streaming
# --------------------------------------------------------------------------- #
class TranscriptMessageType(StrEnum):
    PARTIAL = "partial"
    FINAL = "final"
    ERROR = "error"


class TranscriptionMessage(ApiModel):
    """A partial hypothesis or a final commit sent over ``/v1/transcribe/stream``."""

    type: TranscriptMessageType
    text: str
    start_ms: int = Field(default=0, alias="startMs")
    end_ms: int = Field(default=0, alias="endMs")
    is_final: bool = Field(default=False, alias="isFinal")
    session_id: str | None = Field(default=None, alias="sessionId")
    confidence: float | None = None


# --------------------------------------------------------------------------- #
# Translation & language readiness
# --------------------------------------------------------------------------- #
class ReadinessStatus(StrEnum):
    READY = "ready"
    STARTING = "starting"
    UNAVAILABLE = "unavailable"


class LanguageSupport(ApiModel):
    """Readiness of a language for ASR input and for translation output."""

    code: str
    name: str
    asr: ReadinessStatus = ReadinessStatus.UNAVAILABLE
    translation: ReadinessStatus = ReadinessStatus.UNAVAILABLE


class LanguagesResponse(ApiModel):
    languages: list[LanguageSupport]


class TranslateRequest(ApiModel):
    text: str
    source_language: str = Field(default="en", alias="sourceLanguage")
    target_language: str = Field(alias="targetLanguage")


class TranslateResponse(ApiModel):
    translated_text: str = Field(alias="translatedText")
    detected_source_language: str = Field(alias="detectedSourceLanguage")


# --------------------------------------------------------------------------- #
# Text -> sign gloss
# --------------------------------------------------------------------------- #
SignLanguage = Literal["asl", "bsl", "is", "nsl"]


class GlossRequest(ApiModel):
    text: str
    sign_language: SignLanguage = Field(default="asl", alias="signLanguage")


class GlossResponse(ApiModel):
    gloss_tokens: list[str] = Field(alias="glossTokens")
    expressions: list[str] = Field(default_factory=lambda: ["neutral"])


# --------------------------------------------------------------------------- #
# Avatar pose (REST + streaming)
# --------------------------------------------------------------------------- #
class PoseFormat(StrEnum):
    KEYPOINTS = "keypoints"
    BONES = "bones"


class PoseRequest(ApiModel):
    """The documented ``POST /v1/pose`` body (snake_case keys by design)."""

    text: str
    session_id: str = "pose-request"
    start_ms: int = 0
    format: PoseFormat = PoseFormat.KEYPOINTS


class Quaternion(ApiModel):
    x: float
    y: float
    z: float
    w: float


class BoneRotation(ApiModel):
    rotation: Quaternion


class Keypoint(ApiModel):
    x: float
    y: float
    z: float = 0.0
    visibility: float = 1.0


class PoseFrame(ApiModel):
    frame_index: int
    timestamp_ms: int
    keypoints: list[Keypoint] | None = None
    bones: dict[str, BoneRotation] | None = None


class PoseResponse(ApiModel):
    session_id: str
    phrase_id: str | None = None
    fps: int = 30
    frame_count: int
    format: PoseFormat = PoseFormat.KEYPOINTS
    frames: list[PoseFrame]


class PoseStreamMessage(ApiModel):
    """One message pushed by ``/v1/pose/stream``."""

    type: str  # "frame" | "done" | "error"
    session_id: str | None = Field(default=None, alias="sessionId")
    frame: PoseFrame | None = None
    message: str | None = None


class VocabularyEntry(ApiModel):
    id: str
    english: str
    gloss: str
    category: str


class VocabularyResponse(ApiModel):
    phrases: list[VocabularyEntry]
    fingerspelling_alphabet: list[str] = Field(alias="fingerspellingAlphabet")
    note: str | None = None
    # Superset fields retained from the avatar debug REST surface: the closed
    # set size and frame rate, plus the alphabet under its plain field name.
    fps: int | None = None
    phrase_count: int | None = None
    fingerspelling: list[str] | None = None


# --------------------------------------------------------------------------- #
# Presenter live AI assistant telemetry
# --------------------------------------------------------------------------- #
class PaceStatus(StrEnum):
    SLOW = "slow"
    OPTIMAL = "optimal"
    FAST = "fast"


class InsightSnapshot(ApiModel):
    """A point-in-time view of presenter coaching telemetry for a session."""

    session_id: str = Field(alias="sessionId")
    timestamp_ms: int = Field(alias="timestampMs")
    wpm: int
    pace_status: PaceStatus = Field(alias="paceStatus")
    clarity_score: float = Field(default=0.0, alias="clarityScore")
    engagement_score: float = Field(default=0.0, alias="engagementScore")
    recommendation: str | None = None
    sample_count: int = Field(default=0, alias="sampleCount")
