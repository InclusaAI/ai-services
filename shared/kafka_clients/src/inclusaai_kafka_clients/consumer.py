"""Async Kafka consumer wrapper that yields validated, typed event payloads."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import AsyncIterator

from aiokafka import AIOKafkaConsumer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from inclusaai_contracts import schema_registry
from inclusaai_telemetry import EVENTS_CONSUMED, get_logger
from pydantic import BaseModel

from inclusaai_kafka_clients.security import security_kwargs
from inclusaai_kafka_clients.topics import topic_to_event_key

log = get_logger(__name__)


def _auto_create_topics_enabled() -> bool:
    return os.environ.get("KAFKA_AUTO_CREATE_TOPICS", "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _topics_to_pattern(topics: list[str]) -> str:
    """Exact-match regex for a set of fixed topic names.

    Fixed topics are subscribed by *pattern* rather than by explicit topic
    list: aiokafka's ``AIOKafkaConsumer.start()`` calls ``_wait_topics()``,
    which waits on metadata for every explicitly named topic and raises
    ``UnknownTopicOrPartitionError`` if one is missing. On a managed broker
    with auto-create disabled (Aiven Inkless/Standard), a topic nobody has
    created yet therefore crash-looped the service at startup. Pattern
    subscriptions skip ``_wait_topics()`` entirely and discover matching
    topics on each metadata refresh, so a topic that appears later (created
    by a producer or by the admin client below) is picked up without a
    restart.
    """
    return "^(" + "|".join(re.escape(topic) for topic in topics) + ")$"


# Kafka error codes (CreateTopics per-topic errors arrive in the response
# body, they are NOT raised as Python exceptions by aiokafka).
_ERR_NONE = 0
_ERR_TOPIC_ALREADY_EXISTS = 25

_CREATE_ATTEMPTS = 3
_CREATE_TIMEOUT_MS = 60_000
_TOPIC_VISIBILITY_TIMEOUT_SECONDS = 60.0
_TOPIC_VISIBILITY_POLL_SECONDS = 2.0


def _topic_errors(response) -> dict[str, tuple[int, str | None]]:
    """Map topic name -> (error_code, error_message) from a CreateTopics response."""
    try:
        obj = response.to_object() if hasattr(response, "to_object") else response
    except Exception:  # noqa: BLE001 — an unparsable response is treated as empty
        return {}
    errors: dict[str, tuple[int, str | None]] = {}
    for entry in obj.get("topic_errors", []) if isinstance(obj, dict) else []:
        name = entry.get("topic") or entry.get("name")
        if name:
            errors[str(name)] = (
                int(entry.get("error_code") or 0),
                entry.get("error_message"),
            )
    return errors


async def _create_topic_with_retries(admin: AIOKafkaAdminClient, topic: str) -> None:
    for attempt in range(1, _CREATE_ATTEMPTS + 1):
        try:
            response = await admin.create_topics(
                [NewTopic(name=topic, num_partitions=1, replication_factor=1)],
                timeout_ms=_CREATE_TIMEOUT_MS,
            )
        except TopicAlreadyExistsError:
            return
        except Exception as exc:  # noqa: BLE001 — retryable transport/controller errors
            log.warning(
                "consumer.topic_create_failed",
                topic=topic,
                attempt=attempt,
                error=str(exc),
            )
            if attempt < _CREATE_ATTEMPTS:
                await asyncio.sleep(2 * attempt)
            continue

        code, message = _topic_errors(response).get(topic, (_ERR_NONE, None))
        if code == _ERR_NONE:
            log.info("consumer.topic_created", topic=topic)
            return
        if code == _ERR_TOPIC_ALREADY_EXISTS:
            return
        log.warning(
            "consumer.topic_create_rejected",
            topic=topic,
            attempt=attempt,
            error_code=code,
            error_message=message,
        )
        if attempt < _CREATE_ATTEMPTS:
            await asyncio.sleep(2 * attempt)


async def _ensure_topics_exist(
    bootstrap_servers: str, topics: list[str], service_name: str
) -> None:
    """Create any missing fixed topics before subscribing, then wait until
    they are visible in cluster metadata.

    Managed clusters (Aiven) ship with broker-side auto-create disabled, so
    subscribing to a topic nobody has created yet makes aiokafka wait for
    metadata until it raises ``UnknownTopicOrPartitionError`` and the whole
    process exits at startup (crash-loop on Render). Every fixed topic this
    platform consumes is declared in ``topics.py``, so creating it here —
    one partition, replication factor 1 — is safe and idempotent.

    Two subtleties learned from the Aiven deployment:

    * aiokafka's ``create_topics`` does not raise per-topic broker errors —
      they come back in the response ``topic_errors``, so they must be parsed
      (and retried) explicitly, or a rejected creation looks like success.
    * A newly created topic is not instantly visible to a fresh consumer's
      metadata requests, so visibility is polled via ``list_topics`` for up
      to ``_TOPIC_VISIBILITY_TIMEOUT_SECONDS`` before subscribing.

    Set ``KAFKA_AUTO_CREATE_TOPICS=false`` to opt out when topics are
    provisioned centrally.
    """
    if not _auto_create_topics_enabled() or not topics:
        return

    admin = AIOKafkaAdminClient(
        bootstrap_servers=bootstrap_servers,
        client_id=f"{service_name}-topic-admin",
        request_timeout_ms=120_000,
        **security_kwargs(),
    )
    try:
        await admin.start()
        for topic in topics:
            await _create_topic_with_retries(admin, topic)

        deadline = time.monotonic() + _TOPIC_VISIBILITY_TIMEOUT_SECONDS
        while True:
            try:
                visible = set(await admin.list_topics())
            except Exception as exc:  # noqa: BLE001 — keep polling until the deadline
                log.warning("consumer.topic_list_failed", error=str(exc))
                visible = set()
            missing = [topic for topic in topics if topic not in visible]
            if not missing:
                break
            if time.monotonic() >= deadline:
                log.error(
                    "consumer.topic_not_visible",
                    topics=missing,
                    timeout_seconds=_TOPIC_VISIBILITY_TIMEOUT_SECONDS,
                )
                break
            await asyncio.sleep(
                min(_TOPIC_VISIBILITY_POLL_SECONDS, max(0.0, deadline - time.monotonic()))
            )
        log.info("consumer.topics_ensured", topics=topics)
    except Exception as exc:  # noqa: BLE001 — subscribe below surfaces the real error
        log.warning("consumer.topic_ensure_failed", topics=topics, error=str(exc))
    finally:
        try:
            await admin.stop()
        except Exception:  # noqa: BLE001,S110 — stopping the admin client is best-effort
            pass


class KafkaEventConsumer:
    """Consumes a topic list and/or a regex pattern, decoding each message into its
    pydantic model via the contracts schema registry.

    Usage:
        consumer = KafkaEventConsumer(bootstrap, group, pattern=AUDIO_CHUNK_SUBSCRIPTION)
        await consumer.start()
        async for event_key, model, record in consumer.messages():
            ...
        await consumer.stop()   # ends the async-for cleanly (graceful shutdown)
    """

    def __init__(
        self,
        bootstrap_servers: str,
        group_id: str,
        *,
        topics: list[str] | None = None,
        pattern: str | None = None,
        service_name: str = "ai-service",
        auto_offset_reset: str = "latest",
    ) -> None:
        if not topics and not pattern:
            raise ValueError("KafkaEventConsumer needs either `topics` or `pattern`.")
        self._bootstrap = bootstrap_servers
        self._group = group_id
        self._topics = topics
        self._pattern = pattern
        self._service = service_name
        self._auto_offset_reset = auto_offset_reset
        self._consumer: AIOKafkaConsumer | None = None

    async def start(self) -> None:
        # Best-effort creation of fixed topics. Never fatal: pattern
        # subscription below means a missing topic can no longer crash boot.
        if not self._pattern:
            await _ensure_topics_exist(self._bootstrap, self._topics or [], self._service)

        self._consumer = AIOKafkaConsumer(
            bootstrap_servers=self._bootstrap,
            group_id=self._group,
            auto_offset_reset=self._auto_offset_reset,
            enable_auto_commit=True,
            # Discover topics created after startup within a few seconds.
            metadata_max_age_ms=5_000,
            **security_kwargs(),
        )
        if self._pattern:
            subscription = self._pattern
        else:
            subscription = _topics_to_pattern(self._topics or [])
        self._consumer.subscribe(pattern=subscription)
        await self._consumer.start()
        log.info(
            "consumer.started",
            group=self._group,
            topics=self._topics,
            pattern=subscription,
        )

    async def stop(self) -> None:
        if self._consumer is not None:
            await self._consumer.stop()
            self._consumer = None
            log.info("consumer.stopped")

    async def messages(self) -> AsyncIterator[tuple[str, BaseModel, object]]:
        if self._consumer is None:
            raise RuntimeError("KafkaEventConsumer.start() must be called before messages().")
        async for record in self._consumer:
            try:
                payload = json.loads(record.value.decode())
                event_key = topic_to_event_key(record.topic)
                # The Aiven plan caps user topics, so transcript segments and
                # translation results share `ai.transcript.segment`. A
                # TranslationResult always carries `translated_text`; a
                # TranscriptSegment never does. Restore the logical event key
                # before validation so each service still receives its own
                # typed model and metrics stay attributed correctly.
                if (
                    event_key == "ai.transcript.segment"
                    and isinstance(payload, dict)
                    and "translated_text" in payload
                ):
                    event_key = "ai.translation.result"
                model = schema_registry.validate(event_key, payload)
            except Exception as exc:  # noqa: BLE001 — a poison message must not kill the loop
                log.warning("consumer.decode_failed", topic=record.topic, error=str(exc))
                continue
            EVENTS_CONSUMED.labels(self._service, event_key).inc()
            yield event_key, model, record
