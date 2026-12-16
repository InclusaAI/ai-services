# API gaps — implementation status

Implementation of the frontend's *AI & Avatar Pose Services Integration &
Requirements Gap Analysis*. Every item is live as a FastAPI router on the service
that owns the capability. DTOs live in
[`inclusaai_contracts.api`](shared/contracts/src/inclusaai_contracts/api.py) so the
services and `@inclusaai/api-client` share one wire contract (camelCase aliases
where the frontend document specifies them).

| # | Gap | Endpoint | Service | Tests |
|---|---|---|---|---|
| 3.1 | Streaming audio ingestion | `WebSocket /v1/transcribe/stream` | `asr-service` | `tests/test_new_apis.py` |
| 3.2 | Translation & language readiness | `GET /v1/languages`, `POST /v1/translate` | `translation-service` | `tests/test_new_apis.py` |
| 3.3 | Text-to-gloss | `POST /v1/gloss` | `avatar-pose-service` | `tests/test_new_apis.py` |
| 3.4 | Live pose stream | `WebSocket /v1/pose/stream` | `avatar-pose-service` | `tests/test_new_apis.py` |
| 3.5 | Rigged bone rotations | `POST /v1/pose` with `format: "bones"` | `avatar-pose-service` | `tests/test_new_apis.py` |
| 3.6 | Presenter telemetry | `GET /v1/sessions/{sessionId}/insights` | `asr-service` | `tests/test_new_apis.py` |

## Protocols at a glance

### `wss://…/v1/transcribe/stream`
Query params: `session_id`, `sample_rate` (default 16000), `encoding`
(default `pcm_s16le`), `window_ms` (default 1000).

Client → server: binary PCM slices (~100 ms = 3200 bytes at 16 kHz), then
`{"type":"end"}` (or disconnect). Server → client:
`{"type":"partial","text":"Welcome to our","startMs":0,"endMs":1200,...}`,
followed by one `{"type":"final",...}` on commit. Every hypothesis also feeds the
session's coaching telemetry.

### `GET /v1/languages` / `POST /v1/translate`
Statuses are `ready` / `starting` / `unavailable`. If a real translation model was
requested but cannot be loaded, advertised `ready` translation capabilities are
downgraded to `starting`. `POST /v1/translate` returns `422` for a target that is
not available.

### `POST /v1/gloss`
`{"text":"I am going to the store","signLanguage":"asl"}` →
`{"glossTokens":["ME","GO","STORE"],"expressions":["neutral"]}`. Phrase matches
from the closed vocabulary win; leftover words are mapped from a small content
table, dropped if function words, or fingerspelled. **All glosses are unverified
placeholders pending the ADR-0002 consultation.**

### `wss://…/v1/pose/stream`
Query params: `session_id`, `format` (`keypoints` | `bones`), `start_ms`.
Client sends `{"type":"text","text":"…"}` chunks as they are finalised and
`{"type":"end"}`; the server pushes `{"type":"frame","frame":{…}}` messages then
`{"type":"done"}`. Frames for a chunk are emitted immediately, so the avatar can
follow the audio clock instead of waiting for a whole sentence.

### `format: "bones"`
`POST /v1/pose` with `{"format":"bones"}` returns frames with
`{"frame_index":0,"timestamp_ms":33,"bones":{"neck":{"rotation":{x,y,z,w}},…}}`.
Rotations are computed by `keypoints_to_bones` in `inclusaai_pose_tools` (unit
quaternions; identity for degenerate joints). This moves inverse kinematics off
low-powered mobile clients.

### `GET /v1/sessions/{sessionId}/insights`
`{"sessionId":"s1","timestampMs":…,"wpm":145,"paceStatus":"optimal",
"clarityScore":0.8,"engagementScore":0.72,"recommendation":"…","sampleCount":12}`.
Derived from a 60-second sliding window of transcript words/confidences written by
both ASR paths. A session with no samples returns an empty snapshot (200), so the
UI can poll from broadcast start. Multi-replica deployments should replace the
process-local store with shared state (Redis/Kafka); the API stays the same.

## Deployment note

These are separate Render web services (`render.yaml`). The public "AI service"
host must route:

* `/v1/transcribe*` and `/v1/sessions/*/insights` → `asr-service`
* `/v1/languages`, `/v1/translate` → `translation-service`
* `/v1/pose*`, `/v1/vocabulary`, `/v1/gloss` → `avatar-pose-service`

If a single-host aggregate is preferred, add a thin gateway that proxies by path;
the service contracts above do not need to change.

## Verification

```bash
# shared libs
uv run pytest -q

# per-service (standalone uv projects)
(cd services/asr-service && uv run pytest -q)
(cd services/translation-service && uv run pytest -q)
(cd services/avatar-pose-service && uv run pytest -q)
```
