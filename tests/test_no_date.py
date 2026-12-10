"""Классификация событий, которым не нашлась дата."""

from src.pipeline.no_date import NoDateKind, classify, extract_period


class TestClassify:
    def test_sold_out_is_advertising(self):
        """«СТОЛЫ SOLD OUT» — реклама: событие есть, даты в тексте нет."""
        text = (
            "СТОЛЫ SOLD OUT, НО МЫ НАШЛИ ВЫХОД! Предлагаем план: берёте билеты "
            "на танцпол со скидкой по промокоду, а столик бронируете в ресторане"
        )
        assert classify(text) is NoDateKind.ADVERTISING

    def test_date_change_is_advertising(self):
        text = "Изменение даты проведения BLESSED x FAUNA. Информация будет позже"
        assert classify(text, has_venue=False) is NoDateKind.ADVERTISING

    def test_ticket_sale_is_not_ongoing(self):
        """«Открыта продажа билетов» — реклама, а не «открылась выставка»."""
        text = "УРА! Продажа билетов на фолк-фестиваль лета открыта. Первые 250 билетов"
        assert classify(text) is NoDateKind.ADVERTISING

    def test_open_exhibition_is_ongoing(self):
        text = "Новогодняя выставка в ОЦКНТ принимает первых посетителей"
        assert classify(text) is NoDateKind.ONGOING

    def test_works_until_january_is_ongoing(self):
        text = "Выставка работает ежедневно до 15 января"
        assert classify(text) is NoDateKind.ONGOING

    def test_new_year_mail_is_ongoing(self):
        """«Почта Деда Мороза заработала» — работает без дат."""
        text = "Почта Деда Мороза заработала в парках Липецка"
        assert classify(text) is NoDateKind.ONGOING

    def test_plain_announcement_is_not_event(self):
        text = "Новогодние приключения, игры и встречи с любимыми героями"
        assert classify(text) is NoDateKind.NOT_EVENT


class TestExtractPeriod:
    def test_range(self):
        text = "Выставка принимает посетителей с 20 декабря по 15 января"
        assert extract_period(text) == ("20 декабря", "15 января")

    def test_dash_range(self):
        assert extract_period("Выставка с 1 декабря — 20 января") == (
            "1 декабря",
            "20 января",
        )

    def test_no_period(self):
        assert extract_period("Просто текст без дат") is None
