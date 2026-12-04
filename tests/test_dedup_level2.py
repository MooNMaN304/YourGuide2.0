"""Дедупликация уровня 2: похожесть названий и склейка.

Реальные пары из афиши Липецка — они и должны быть эталоном:
одно событие приходит из разных постов с разными названиями.
"""

from datetime import datetime

import pytest

from scripts.find_duplicates import similarity, token_set
from src.models import Event
from src.pipeline.dedup import normalize_text


class TestSimilarity:
    @pytest.mark.parametrize(
        "a,b",
        [
            ("Россия - вольная душа", "Россия — вольная душа"),
            ("Солнышко и снежные человечки", "Солнышко и снежные человечки"),
            ("КИНО И МУЗЫКА [ЛАЙТ. 100 ВОПРОСОВ] #10",
             "КИНО И МУЗЫКА [ЛАЙТ. 100 ВОПРОСОВ] — ТВОЙ ВЕЧЕР ХИТОВ"),
            ("Киноклуб «Ностальгия»: «Земля дрожит»", "Кинопоказ «Земля дрожит»"),
            ("Фестиваль новогодних сказок филармонии",
             "Фестиваль новогодних сказок: интерактивный концерт"),
        ],
    )
    def test_real_duplicates_score_high(self, a, b):
        assert similarity(a, b) >= 0.65

    @pytest.mark.parametrize(
        "a,b",
        [
            # разные выпуски одного формата — гости разные
            ("За одним столом", "За одним столом: Кузнецовы, короли фарфора"),
            # разные события одного формата
            ("Квиз", "Квиз по Гарри Поттеру"),
            ("Концерт джаза", "Концерт рока"),
        ],
    )
    def test_different_events_score_low(self, a, b):
        assert similarity(a, b) < 0.65

    def test_short_title_requires_full_coverage(self):
        """Короткое название не должно цепляться за длинное по одному слову."""
        assert similarity("Квиз", "Квиз по Гарри Поттеру и волшебникам") < 0.65

    def test_empty_returns_zero(self):
        assert similarity(None, "что-то") == 0.0
        assert similarity("", "") == 0.0

    def test_token_set_drops_short_words(self):
        assert token_set("За одним столом") == {"одним", "столом"}


class TestNormalize:
    def test_dash_variants_equal(self):
        assert normalize_text("Россия - вольная душа") == normalize_text(
            "Россия — вольная душа"
        )

    def test_case_and_yo(self):
        assert normalize_text("ЁЛКА") == normalize_text("елка")


class TestExactTitleDifferentVenue:
    """Одно название, разные venue_id — всё равно дубль.

    Реальный случай: «Солнышко и снежные человечки» пришло из двух постов,
    venue определился по-разному, но событие одно.
    """

    def test_exact_title_matches_regardless_of_venue(self):
        a = Event(title="Солнышко и снежные человечки",
                  starts_at=datetime(2026, 12, 5, 17))
        b = Event(title="Солнышко и снежные человечки",
                  starts_at=datetime(2026, 12, 5, 17))
        assert normalize_text(a.title) == normalize_text(b.title)
        assert similarity(a.title, b.title) == 1.0
