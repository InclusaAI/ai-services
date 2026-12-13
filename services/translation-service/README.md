# translation-service

Translates transcript segments into a participant's target language.

## I/O

| | Topic / event key | Payload |
|---|---|---|
| Consumes | `ai.transcript.segment` | `TranscriptSegment` |
| Consumes | `accessibility.preference.updated` | handled by the base pipeline (drives gating) |
| Publishes | `ai.translation.result` | `TranslationResult` |
| Publishes | `ai.usage.aggregate` (periodic) | `UsageAggregate` (unit = `translation`) |

**Preference-gated** on the `translation` channel: if no participant in a session
has translation enabled, the work is skipped (`output_channel = TRANSLATION`).

> TODO(prefs): the scaffold translates to a single `default_target_language`. In
> production, fan out one translation per distinct participant target language.

## Client-facing APIs

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/v1/languages` | Per-language ASR/translation readiness for the UI status badges. |
| `POST` | `/v1/translate` | `{ text, sourceLanguage, targetLanguage }` → `{ translatedText, detectedSourceLanguage }`. |

Readiness reflects the live engine: if a real model was requested but failed to
load, otherwise-ready translation statuses are reported as `starting` instead of
being advertised as available. Unsupported targets return `422`.

See `services/asr-service` for the fuller reference (incl. the optional gRPC servicer).
