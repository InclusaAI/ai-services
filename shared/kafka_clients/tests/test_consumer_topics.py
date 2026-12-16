"""Consumer startup must not crash-loop on a cluster without the topic yet.

Regression: avatar-pose-service subscribed to ``ai.translation.result``,
which had never been created on the Aiven cluster (broker auto-create is
off there). aiokafka waited on metadata, then raised
``UnknownTopicOrPartitionError`` during lifespan startup, so Render
restart-looped the service forever.

``KafkaEventConsumer.start`` now ensures its fixed topics exist (one
partition, replication factor 1) before subscribing. Two aiokafka subtleties
are pinned here because both bit the first version of this fix:

* per-topic broker errors arrive in the CreateTopics *response*
  (``topic_errors``), they are not raised — already-exists (25) is the
  expected restart case, anything else is retried and logged;
* a newly created topic is not instantly visible to a fresh consumer, so
  visibility is polled via ``list_topics`` before subscribing.
"""

from __future__ import annotations

import asyncio
import re

import pytest
from inclusaai_kafka_clients import consumer as consumer_module
from inclusaai_kafka_clients.consumer import (
    KafkaEventConsumer,
    _auto_create_topics_enabled,
    _topics_to_pattern,
)

_ERR_ALREADY_EXISTS = 25
_ERR_POLICY_VIOLATION = 33


def test_topics_to_pattern_is_exact_match() -> None:
    compiled = re.compile(
        _topics_to_pattern(["ai.translation.result", "ai.transcript.segment"])
    )
    assert compiled.match("ai.translation.result")
    assert compiled.match("ai.transcript.segment")
    assert not compiled.match("ai.translation.result.extra")
    assert not compiled.match("other.topic")


class FakeResponse:
    def __init__(self, topic_errors):
        self._topic_errors = topic_errors

    def to_object(self):
        return {"topic_errors": self._topic_errors}


class FakeAdmin:
    """Records create_topics calls and answers like the broker response."""

    instances: list[FakeAdmin] = []
    existing: set[str] = set()
    fail_with: dict[str, tuple[int, str]] = {}
    fail_once: dict[str, tuple[int, str]] = {}
    never_visible: set[str] = set()

    def __init__(self, bootstrap_servers=None, client_id=None, **kwargs):
        self.bootstrap_servers = bootstrap_servers
        self.client_id = client_id
        self.created: list[str] = []
        self.create_calls: list[str] = []
        self.attempts: dict[str, int] = {}
        self.started = False
        self.stopped = False
        FakeAdmin.instances.append(self)

    async def start(self):
        self.started = True

    async def create_topics(self, topics, timeout_ms=None, validate_only=False):
        errors = []
        for topic in topics:
            self.create_calls.append(topic.name)
            attempt = self.attempts.get(topic.name, 0)
            self.attempts[topic.name] = attempt + 1
            if topic.name in self.existing:
                errors.append(
                    {
                        "topic": topic.name,
                        "error_code": _ERR_ALREADY_EXISTS,
                        "error_message": "Topic already exists.",
                    }
                )
            elif topic.name in self.fail_once and attempt == 0:
                code, message = self.fail_once[topic.name]
                errors.append(
                    {"topic": topic.name, "error_code": code, "error_message": message}
                )
            elif topic.name in self.fail_with:
                code, message = self.fail_with[topic.name]
                errors.append(
                    {"topic": topic.name, "error_code": code, "error_message": message}
                )
            else:
                self.created.append(topic.name)
        return FakeResponse(errors)

    async def list_topics(self):
        visible = set(self.existing) | set(self.created)
        return sorted(visible - self.never_visible)

    async def stop(self):
        self.stopped = True


@pytest.fixture()
def fake_admin(monkeypatch: pytest.MonkeyPatch):
    FakeAdmin.instances = []
    FakeAdmin.existing = set()
    FakeAdmin.fail_with = {}
    FakeAdmin.fail_once = {}
    FakeAdmin.never_visible = set()
    monkeypatch.setattr(consumer_module, "AIOKafkaAdminClient", FakeAdmin)
    monkeypatch.delenv("KAFKA_AUTO_CREATE_TOPICS", raising=False)
    # Keep visibility polling and retry backoff fast in tests.
    monkeypatch.setattr(consumer_module, "_TOPIC_VISIBILITY_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(consumer_module, "_TOPIC_VISIBILITY_POLL_SECONDS", 0.01)

    async def _fast_sleep(*_args, **_kwargs):
        return None

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
    return FakeAdmin


class FakeConsumer:
    instances: list[FakeConsumer] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.subscribed_topics = None
        self.subscribed_pattern = None
        self.started = False
        FakeConsumer.instances.append(self)

    def subscribe(self, topics=None, pattern=None):
        self.subscribed_topics = topics
        self.subscribed_pattern = pattern

    async def start(self):
        self.started = True

    async def stop(self):
        pass


@pytest.fixture()
def fake_consumer(monkeypatch: pytest.MonkeyPatch):
    FakeConsumer.instances = []
    monkeypatch.setattr(consumer_module, "AIOKafkaConsumer", FakeConsumer)
    return FakeConsumer


def test_auto_create_enabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KAFKA_AUTO_CREATE_TOPICS", raising=False)
    assert _auto_create_topics_enabled() is True
    monkeypatch.setenv("KAFKA_AUTO_CREATE_TOPICS", "false")
    assert _auto_create_topics_enabled() is False


@pytest.mark.asyncio
async def test_start_creates_missing_topics_before_subscribing(fake_admin, fake_consumer) -> None:
    consumer = KafkaEventConsumer(
        "broker:9092",
        "avatar-pose-service",
        topics=["ai.transcript.segment", "ai.translation.result"],
        service_name="avatar-pose-service",
    )
    await consumer.start()

    admin = FakeAdmin.instances[0]
    assert admin.created == ["ai.transcript.segment", "ai.translation.result"]
    assert admin.stopped is True
    # Fixed topics are subscribed by pattern: that is what prevents
    # _wait_topics() from crashing boot when a topic is missing.
    assert fake_consumer.instances[0].subscribed_topics is None
    assert fake_consumer.instances[0].subscribed_pattern == (
        r"^(ai\.transcript\.segment|ai\.translation\.result)$"
    )
    assert fake_consumer.instances[0].started is True


@pytest.mark.asyncio
async def test_start_tolerates_existing_topics(fake_admin, fake_consumer) -> None:
    FakeAdmin.existing = {"ai.translation.result"}
    consumer = KafkaEventConsumer(
        "broker:9092",
        "avatar-pose-service",
        topics=["ai.transcript.segment", "ai.translation.result"],
        service_name="avatar-pose-service",
    )
    await consumer.start()

    assert FakeAdmin.instances[0].created == ["ai.transcript.segment"]
    assert fake_consumer.instances[0].started is True


@pytest.mark.asyncio
async def test_create_rejected_then_succeeds_on_retry(fake_admin, fake_consumer) -> None:
    FakeAdmin.fail_once = {
        "ai.translation.result": (_ERR_POLICY_VIOLATION, "topic creation throttled")
    }
    consumer = KafkaEventConsumer(
        "broker:9092",
        "avatar-pose-service",
        topics=["ai.translation.result"],
        service_name="avatar-pose-service",
    )
    await consumer.start()

    admin = FakeAdmin.instances[0]
    assert admin.create_calls == ["ai.translation.result", "ai.translation.result"]
    assert admin.created == ["ai.translation.result"]
    assert fake_consumer.instances[0].started is True


@pytest.mark.asyncio
async def test_topic_create_failure_is_nonfatal(fake_admin, fake_consumer) -> None:
    FakeAdmin.fail_with = {
        "ai.translation.result": (_ERR_POLICY_VIOLATION, "nope")
    }
    consumer = KafkaEventConsumer(
        "broker:9092",
        "avatar-pose-service",
        topics=["ai.translation.result", "ai.transcript.segment"],
        service_name="avatar-pose-service",
    )
    await consumer.start()

    # The failing topic is retried, does not stop the others, and the
    # subscribe still happens (its own metadata wait surfaces real errors).
    admin = FakeAdmin.instances[0]
    assert admin.created == ["ai.transcript.segment"]
    assert admin.create_calls.count("ai.translation.result") == 3
    assert fake_consumer.instances[0].started is True


@pytest.mark.asyncio
async def test_topic_never_visible_does_not_block_subscribe(fake_admin, fake_consumer) -> None:
    FakeAdmin.never_visible = {"ai.translation.result"}
    consumer = KafkaEventConsumer(
        "broker:9092",
        "avatar-pose-service",
        topics=["ai.translation.result"],
        service_name="avatar-pose-service",
    )
    await consumer.start()

    assert FakeAdmin.instances[0].created == ["ai.translation.result"]
    assert fake_consumer.instances[0].started is True


@pytest.mark.asyncio
async def test_auto_create_disabled_skips_admin(fake_admin, fake_consumer, monkeypatch) -> None:
    monkeypatch.setenv("KAFKA_AUTO_CREATE_TOPICS", "false")
    consumer = KafkaEventConsumer(
        "broker:9092",
        "tts-service",
        topics=["ai.translation.result"],
        service_name="tts-service",
    )
    await consumer.start()

    assert FakeAdmin.instances == []
    assert fake_consumer.instances[0].started is True


@pytest.mark.asyncio
async def test_pattern_subscription_never_creates_topics(fake_admin, fake_consumer) -> None:
    consumer = KafkaEventConsumer(
        "broker:9092",
        "asr-service",
        pattern=r"media\.session\..+\.audio\.chunk",
        service_name="asr-service",
    )
    await consumer.start()

    assert FakeAdmin.instances == []
    assert fake_consumer.instances[0].subscribed_pattern == r"media\.session\..+\.audio\.chunk"
