"""Consumer startup must not crash-loop on a cluster without the topic yet.

Regression: avatar-pose-service (deploy/setup branch) subscribed to
``ai.translation.result``, which had never been created on the Aiven cluster
(broker auto-create is off there). aiokafka waited on metadata, then raised
``UnknownTopicOrPartitionError`` during lifespan startup, so Render
restart-looped the service forever.

``KafkaEventConsumer.start`` now ensures its fixed topics exist (one
partition, replication factor 1) before subscribing. These tests pin that:
missing topics are created, existing ones are tolerated per-topic, failures
are non-fatal (the subscribe below surfaces the real connectivity error),
and ``KAFKA_AUTO_CREATE_TOPICS=false`` opts out entirely.
"""

from __future__ import annotations

import pytest
from aiokafka.errors import TopicAlreadyExistsError
from inclusaai_kafka_clients import consumer as consumer_module
from inclusaai_kafka_clients.consumer import KafkaEventConsumer, _auto_create_topics_enabled


class FakeAdmin:
    """Records create_topics calls; can be told which topics raise."""

    instances: list[FakeAdmin] = []

    def __init__(self, bootstrap_servers=None, client_id=None, **kwargs):
        self.bootstrap_servers = bootstrap_servers
        self.client_id = client_id
        self.created: list[str] = []
        self.started = False
        self.stopped = False
        FakeAdmin.instances.append(self)

    async def start(self):
        self.started = True

    async def create_topics(self, topics):
        for topic in topics:
            if topic.name in self.fail_with:
                raise self.fail_with[topic.name]
            if topic.name in self.existing:
                raise TopicAlreadyExistsError(f"Topic {topic.name} already exists.")
            self.created.append(topic.name)

    async def stop(self):
        self.stopped = True


@pytest.fixture()
def fake_admin(monkeypatch: pytest.MonkeyPatch):
    FakeAdmin.instances = []
    FakeAdmin.existing = set()  # type: ignore[attr-defined]
    FakeAdmin.fail_with = {}  # type: ignore[attr-defined]
    monkeypatch.setattr(consumer_module, "AIOKafkaAdminClient", FakeAdmin)
    monkeypatch.delenv("KAFKA_AUTO_CREATE_TOPICS", raising=False)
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
    assert fake_consumer.instances[0].subscribed_topics == [
        "ai.transcript.segment",
        "ai.translation.result",
    ]
    assert fake_consumer.instances[0].started is True


@pytest.mark.asyncio
async def test_start_tolerates_existing_topics(fake_admin, fake_consumer) -> None:
    FakeAdmin.existing = {"ai.translation.result"}  # type: ignore[attr-defined]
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
async def test_topic_create_failure_is_nonfatal(fake_admin, fake_consumer) -> None:
    FakeAdmin.fail_with = {"ai.translation.result": RuntimeError("no permission")}  # type: ignore[attr-defined]
    consumer = KafkaEventConsumer(
        "broker:9092",
        "avatar-pose-service",
        topics=["ai.translation.result", "ai.transcript.segment"],
        service_name="avatar-pose-service",
    )
    await consumer.start()

    # The failing topic does not stop the others or the subscribe.
    assert FakeAdmin.instances[0].created == ["ai.transcript.segment"]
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
