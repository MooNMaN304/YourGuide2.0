"""Выбор картинки-афиши из вложений поста."""

from src.pipeline.poster import best_poster_heuristic


class TestBestPoster:
    def test_first_image_is_poster(self):
        """Афиша идёт первой в картинках поста."""
        urls = [
            "https://sun9-1.userapi.com/photo/poster.jpg",
            "https://sun9-2.userapi.com/photo/summer.jpg",
        ]
        assert best_poster_heuristic(urls) == urls[0]

    def test_skips_tiny_icon(self):
        """Иконка 75x75 — не афиша, берём следующую."""
        urls = [
            "https://sun9-1.userapi.com/img/x.jpg?size=75x75",
            "https://sun9-2.userapi.com/img/poster.jpg?size=1080x1350",
        ]
        assert best_poster_heuristic(urls) == urls[1]

    def test_all_small_still_returns_something(self):
        """Одна мелкая картинка лучше, чем никакой."""
        urls = ["https://sun9-1.userapi.com/img/x.jpg?size=75x75"]
        assert best_poster_heuristic(urls) == urls[0]

    def test_url_without_size_is_taken(self):
        assert best_poster_heuristic(["https://x/y.jpg"]) == "https://x/y.jpg"

    def test_empty_list(self):
        assert best_poster_heuristic([]) is None

    def test_blank_url_skipped(self):
        assert best_poster_heuristic(["", "https://x/y.jpg"]) == "https://x/y.jpg"
