# asr-service

Speech-to-text. Consumes per-session audio and publishes transcript segments that
the rest of the accessibility pipeline (captions, translation, TTS, avatar) builds on.

**This is the reference service** — it is the fullest of the seven and the one to
copy when fleshing out the others. Its wiring (config → pipeline → engine →
pre/post-processing, plus the shared FastAPI app + health/metrics) is the template.

## I/O

| | Topic / event key | Payload |
|---|---|---|
| Consumes | `media.session.<id>.audio.chunk` (pattern) | `AudioChunk` |
| Consumes | `accessibility.preference.updated` | `AccessibilityPreferenceUpdated` (handled by the base pipeline) |
| Publishes | `ai.transcript.segment` | `TranscriptSegment` |
| Publishes | `ai.usage.aggregate` (periodic) | `UsageAggregate` (unit = `transcript_segment`) |

Transcripts are **foundational** — every downstream channel derives from them — so
this service does not preference-gate its output (`output_channel = None`). The
leaf services (tts, avatar-pose, translation) do the channel-specific gating.

## Layout

```
app/
  main.py            # ai_core.create_app(...) — FastAPI + health + metrics + lifespan
  config.py          # Settings(BaseServiceSettings): model + ASR specifics
  pipeline.py        # AsrPipeline(BaseInferencePipeline): audio.chunk -> transcript.segment
  preprocessing/     # audio.py  — decode/resample transported audio to PCM
  inference/         # engine.py — AsrEngine (MLflow model; deterministic stub until one is registered)
  models/            # loader.py — thin wrapper over shared model_loading
  postprocessing/    # segments.py — build the TranscriptSegment contract payload
  api/
    rest.py          # POST /v1/transcribe — synchronous debug endpoint (no Kafka)
    grpc_server.py   # streaming ASR servicer skeleton (implements grpc-contracts AsrService)
```

## Client-facing APIs

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/` | Service info |
| `GET` | `/v1/formats` | Supported audio encodings |
| `POST` | `/v1/transcribe` | One audio chunk (JSON/base64) |
| `POST` | `/v1/transcribe/file` | Complete audio file upload |
| `WebSocket` | `/v1/transcribe/stream` | Persistent binary PCM stream; partial hypotheses then a final commit |
| `GET` | `/v1/sessions/{sessionId}/insights` | Speaking pace (wpm), clarity, engagement and a recommendation |

The WebSocket accepts binary `pcm_s16le` frames (16 kHz mono) and an optional JSON
`{"type": "end"}` control frame. Responses use the frontend contract
(`startMs` / `endMs` / `sessionId`). Presenter telemetry is kept in a process-local
sliding window (`app/insights.py`) and updated by both transcription paths; a
multi-replica deployment should back it with shared state.

## Run locally

```bash
uv sync
# starts HTTP on :8080 with /healthz /readyz /metrics; consumes Kafka if reachable
uv run uvicorn app.main:app --host 0.0.0.0 --port 8080
```

With no `MODEL_NAME` set (the default), the engine runs in a **deterministic stub
mode** so the service is runnable end-to-end before a real model is promoted through
the ADR-0005 evaluation gate. To load a real model, configure `MODEL_NAME`,
`MLFLOW_TRACKING_URI`, and the registry/artifact-store access in the deployment
environment.

## Test

```bash
uv run pytest
```
