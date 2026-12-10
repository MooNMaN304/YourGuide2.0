"""Категория по названию, когда модель сказала «другое»."""

from src.pipeline.categories import categorize_by_title


class TestCategorizeByTitle:
    def test_new_year_mail_is_kids(self):
        assert categorize_by_title("Почта Деда Мороза в парках Липецка") == "kids"

    def test_snow_adventures_is_kids(self):
        assert categorize_by_title("Снежные приключения") == "kids"

    def test_dance_show_is_concert_not_cinema(self):
        """«Показ программы современного танца» — танец, а не кинопоказ."""
        title = "Показ программы современного танца «Песок и гололед»"
        assert categorize_by_title(title) == "concert"

    def test_contest_is_festival(self):
        title = "Конкурс «Зимняя сказка» на лучшую ёлочную игрушку"
        assert categorize_by_title(title) == "festival"

    def test_twilight_movie_night_is_cinema(self):
        assert categorize_by_title("Сумерки в BECKY") == "cinema"

    def test_unknown_stays_other(self):
        assert categorize_by_title("Непонятное название без признаков") == "other"

    def test_empty_title(self):
        assert categorize_by_title(None) == "other"
