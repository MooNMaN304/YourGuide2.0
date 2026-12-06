"""Приём сырья от русского парсера: контракт и запись в БД.

Главная проверка: то, что отдаёт удалённый парсер, должно проходить
в существующий пайплайн без изменений. Если это ломается, значит
форматы разошлись и сырьё с сайтов РФ будет обрабатываться иначе,
чем с VK.
"""

from datetime import UTC, datetime

import pytest

from src.collectors.base import CollectedItem
from src.models import RawItem, Source, SourceKind
from src.pipeline.remote_ingest import ingest, to_collected
from src.schemas.remote import RemoteBatch, RemoteItem, RemotePush


def make_item(**kwargs) -> RemoteItem:
    defaults = {
        "text": "Спектакль «Снежная королева» 5 декабря в 18:00, театр кукол",
        "external_id": "post-1",
        "published_at": datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        "url": "https://mega48.ru/event/1",
        "payload": {"venue": "КРК Мегаполис"},
    }
    defaults.update(kwargs)
    return RemoteItem(**defaults)


class TestRemoteContract:
    def test_item_rejects_empty_text(self):
        with pytest.raises(ValueError):
            RemoteItem(text="   ")

    def test_batch_rejects_unknown_kind(self):
        with pytest.raises(ValueError):
            RemoteBatch(source_name="x", source_kind="скрейпинг", items=[])

    def test_push_counts_items(self):
        push = RemotePush(
            batches=[
                RemoteBatch(source_name="a", source_kind="html", items=[make_item()]),
                RemoteBatch(source_name="b", source_kind="rss", items=[make_item(), make_item()]),
            ]
        )
        assert push.total_items() == 3

    def test_serialization_roundtrip(self):
        """Пакет переживает JSON — так он и передаётся между серверами."""
        push = RemotePush(
            batches=[RemoteBatch(source_name="mega48", source_kind="html",
                                 source_url="https://mega48.ru", items=[make_item()])]
        )
        restored = RemotePush.model_validate_json(push.model_dump_json())
        assert restored.batches[0].items[0].text == make_item().text


class TestToCollected:
    def test_fields_mapped_identically(self):
        remote = make_item()
        collected = to_collected(remote)

        assert isinstance(collected, CollectedItem)
        assert collected.text == remote.text
        assert collected.url == remote.url
        assert collected.published_at == remote.published_at
        assert collected.payload == remote.payload

    def test_content_hash_same_as_local(self):
        """Один и тот же пост с сервера РФ и с локального — один хэш."""
        remote = make_item()
        collected = to_collected(remote)
        local = CollectedItem(text=remote.text, url=remote.url)
        assert collected.content_hash() == local.content_hash()


class TestIngest:
    def test_creates_source_and_stores_items(self, db):
        batch = RemoteBatch(
            source_name="mega48.ru",
            source_kind="html",
            source_url="https://mega48.ru",
            items=[make_item(), make_item(external_id="post-2", url="https://mega48.ru/2")],
        )
        ack = ingest(db, [batch])

        assert ack.accepted == 2
        source = db.query(Source).filter_by(name="mega48.ru").one()
        assert source.kind == SourceKind.HTML
        assert source.last_post_at is not None
        assert db.query(RawItem).count() == 2

    def test_second_push_is_deduplicated(self, db):
        """Парсер может прислать тот же пост дважды — дедуп не даст дубля."""
        batch = RemoteBatch(source_name="mega48.ru", source_kind="html", items=[make_item()])

        first = ingest(db, [batch])
        second = ingest(db, [batch])

        assert first.accepted == 1
        assert second.accepted == 0
        assert second.duplicates == 1
        assert db.query(RawItem).count() == 1

    def test_known_source_reused(self, db):
        batch = RemoteBatch(source_name="mega48.ru", source_kind="html", items=[make_item()])
        ingest(db, [batch])
        ingest(db, [batch])

        assert db.query(Source).filter_by(name="mega48.ru").count() == 1

    def test_empty_batch_ignored(self, db):
        batch = RemoteBatch(source_name="empty", source_kind="html", items=[])
        ack = ingest(db, [batch])
        assert ack.accepted == 0
        assert db.query(Source).count() == 0

    def test_mixed_batches_in_one_push(self, db):
        """Один запрос может нести несколько источников разом."""
        push = RemotePush(
            batches=[
                RemoteBatch(source_name="mega48.ru", source_kind="html",
                            items=[make_item()]),
                RemoteBatch(source_name="liptur.ru", source_kind="html",
                            items=[make_item(external_id="l-1", url="https://liptur.ru/1")]),
            ]
        )
        ack = ingest(db, push.batches)

        assert ack.accepted == 2
        assert db.query(Source).count() == 2
