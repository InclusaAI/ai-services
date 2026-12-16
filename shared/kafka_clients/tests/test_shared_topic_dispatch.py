"""Transcript and translation results share one physical topic on Aiven.

The plan caps user topics at 5 (7 already exist), so `ai.translation.result`
cannot be created. translation-service publishes results to
`ai.transcript.segment`, and KafkaEventConsumer restores the logical event
key from the `translated_text` field so each service still receives its own
typed model.
"""

from __future__ import annotations

import pytest
from aiokafka.structs import ConsumerRecord
from inclusaai_contracts.events import TranscriptSegment, TranslationResult
from inclusaai_kafka_clients import consumer as consumer_module
from inclusaai_kafka_clients.consumer import KafkaEventConsumer


class FakeConsumer:
    instances: list[FakeConsumer] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.records: list[ConsumerRecord] = []
        FakeConsumer.instances.append(self)

    def subscribe(self, topics=None, pattern=None):
        pass

    async def start(self):
        pass

    async def stop(self):
        pass

    def __aiter__(self):
        async def generator():
            for record in self.records:
                yield record
        return generator()


@pytest.fixture()
def fake_consumer(monkeypatch: pytest.MonkeyPatch):
    FakeConsumer.instances = []
    monkeypatch.setattr(consumer_module, "AIOKafkaConsumer", FakeConsumer)
    async def _no_ensure(*_args, **_kwargs):
        return None

    monkeypatch.setattr(consumer_module, "_ensure_topics_exist", _no_ensure)
    return FakeConsumer


def _record(topic: str, payload: dict) -> ConsumerRecord:
    import json

    return ConsumerRecord(
        topic=topic,
        partition=0,
        offset=0,
        timestamp=0,
        timestamp_type=0,
        key=b"",
        value=json.dumps(payload).encode(),
        checksum=None,
        serialized_key_size=0,
        serialized_value_size=0,
        headers=(),
    )


@pytest.mark.asyncio
async def test_transcript_payload_validates_as_transcript(fake_consumer) -> None:
    c = KafkaEventConsumer("broker", "svc", topics=["ai.transcript.segment"])
    await c.start()
    c._consumer.records = [
        _record(
            "ai.transcript.segment",
            {
                "session_id": "s1",
                "speaker_id": "p1",
                "segment_id": "seg1",
                "text": "hello",
                "start_ms": 0,
                "end_ms": 100,
            },
        )
    ]

    events = [(key, model) async for key, model, _ in c.messages()]
    assert events[0][0] == "ai.transcript.segment"
    assert isinstance(events[0][1], TranscriptSegment)


@pytest.mark.asyncio
async def test_translation_payload_on_shared_topic_validates_as_translation(
    fake_consumer,
) -> None:
    c = KafkaEventConsumer("broker", "tts-service", topics=["ai.transcript.segment"])
    await c.start()
    c._consumer.records = [
        _record(
            "ai.transcript.segment",
            {
                "session_id": "s1",
                "segment_id": "seg1",
                "source_language": "en",
                "target_language": "fr",
                "source_text": "hello",
                "translated_text": "bonjour",
            },
        )
    ]

    events = [(key, model) async for key, model, _ in c.messages()]
    assert events[0][0] == "ai.translation.result"
    assert isinstance(events[0][1], TranslationResult)
    assert events[0][1].translated_text == "bonjour"
