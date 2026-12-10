"""Отсев рекламы услуг и извлечение ссылки на билеты."""

from src.pipeline.advertisement import is_advertisement
from src.pipeline.links import extract_ticket_url


class TestIsAdvertisement:
    def test_corporate_party_is_advertisement(self):
        """«Осталось несколько мест… РЕЗЕРВ: 566-333» — продажа, не афиша."""
        text = (
            "НОВОГОДНИЕ КОРПОРАТИВЫ В СВ \"Больше Чем Бар\"\n"
            "11 12 17 21 22 28 30 декабря осталось несколько мест именно для тебя. "
            "Успей забронировать!\nРЕЗЕРВ: 566 - 333."
        )
        assert is_advertisement(text) is True

    def test_corporate_word_alone_is_not_advertisement(self):
        """Слово «корпоратив» в дайджесте не делает весь пост рекламой."""
        text = (
            "ДЕКАБРЬ БУДЕТ ОГНЕННЫМ! ВАШ ПЛАН НА ПОСЛЕДНИЙ МЕСЯЦ ГОДА!\n"
            "1 ДЕКАБРЯ 19:00 — КЛАССИЧЕСКИЙ КВИЗ, КАФЕ «ВОБЛА», 500 руб.\n"
            "📍 РЕСТОРАН «РЕСПУБЛИКА» — отмечайте корпоратив с нами! "
            "Уникальный формат, где игра и праздник идут рядом."
        )
        assert is_advertisement(text) is False

    def test_orphanage_phone_is_not_advertisement(self):
        """Справочный телефон детской программы — не продажа."""
        text = (
            "Приглашаем на праздничную программу для детей в археологической "
            "резиденции Деда Мороза. Запись по телефону 8 (4742) 22-33-44"
        )
        assert is_advertisement(text) is False

    def test_free_tables_is_advertisement(self):
        text = "11 и 18 декабря появились свободные места на новогодние корпоративы"
        assert is_advertisement(text) is True

    def test_phone_and_booking_is_advertisement(self):
        text = "Липецк, ул. Скороходова, 1Б  Бронирование: 8 (919) 250-00-50"
        assert is_advertisement(text) is True

    def test_normal_concert_is_not(self):
        text = (
            "11 декабря вокальный цикл Шумана «Любовь поэта». Исполнит солист "
            "Сергей Петрищев с Симфоническим оркестром. Билеты здесь: vk.cc/d4HHKh"
        )
        assert is_advertisement(text) is False

    def test_quiz_announcement_is_not(self):
        text = "10 декабря в 19:00 квиз в кафе Вобла. Собирайте команду!"
        assert is_advertisement(text) is False


class TestExtractTicketUrl:
    def test_ticket_link_after_word(self):
        text = "Если вы не любите полагаться на фортуну — билеты здесь: vk.cc/d4HHKh"
        assert extract_ticket_url(text) == "vk.cc/d4HHKh"

    def test_registration_link(self):
        text = "Вход свободный, по регистрации https://docs.google.com/forms/d/e/abc"
        assert extract_ticket_url(text) == "https://docs.google.com/forms/d/e/abc"

    def test_qtickets_domain_without_context(self):
        assert extract_ticket_url("Подробности: https://qtickets.ru/event/272746") == (
            "https://qtickets.ru/event/272746"
        )

    def test_group_link_is_not_ticket(self):
        """Ссылка на группу ВК — не билетная."""
        text = "Подписывайтесь: https://vk.com/wall-117323002_27351"
        assert extract_ticket_url(text) is None

    def test_empty(self):
        assert extract_ticket_url("") is None
