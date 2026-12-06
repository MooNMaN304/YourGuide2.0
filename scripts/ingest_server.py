"""HTTP-приём сырья от русского парсера.

Почему без FastAPI: эндпоинт один, трафик — раз в час несколько сотен
килобайт. По принципу «что сломается без этого» — ничего: http.server
из стандартной библиотеки справляется, а лишняя зависимость на сервере
это лишнее, что может обновиться несовместимо.

Запуск:
    python -m scripts.ingest_server            # слушать 0.0.0.0:8090
    python -m scripts.ingest_server --port 9000

Защита: общий токен в заголовке. Парсер шлёт X-Parser-Token, сервер
сверяет с PARSER_TOKEN из .env. Без токена любой, кто знает адрес,
может залить мусор в афишу.
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pydantic import ValidationError

from src.config import settings
from src.db.base import Base
from src.db.session import engine, session_scope
from src.logger import get_logger, setup_logging
from src.pipeline.remote_ingest import ingest
from src.schemas.remote import RemotePush

logger = get_logger(__name__)

MAX_BODY_BYTES = 20 * 1024 * 1024  # 20 МБ: пачка постов, не файлы


class IngestHandler(BaseHTTPRequestHandler):
    server_version = "YourGuideIngest/1.0"

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 — имя задано http.server
        """Проверка живости: парсер может пинговать перед отправкой."""
        if self.path in ("/health", "/health/"):
            self._reply(200, {"ok": True, "time": datetime.now(UTC).isoformat()})
        else:
            self._reply(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 — имя задано http.server
        if self.path not in ("/ingest", "/ingest/"):
            self._reply(404, {"ok": False, "error": "not found"})
            return

        expected = settings.PARSER_TOKEN
        if not expected:
            # Без токена приёмник не работает: иначе открытый порт = мусор в афише
            logger.error("PARSER_TOKEN не задан — приём отключён")
            self._reply(503, {"ok": False, "error": "ingest disabled: no token configured"})
            return

        if self.headers.get("X-Parser-Token") != expected:
            logger.warning("Отклонён запрос с неверным токеном")
            self._reply(401, {"ok": False, "error": "bad token"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._reply(400, {"ok": False, "error": "empty body"})
            return
        if length > MAX_BODY_BYTES:
            self._reply(413, {"ok": False, "error": "body too large"})
            return

        raw = self.rfile.read(length)
        try:
            push = RemotePush.model_validate_json(raw)
        except ValidationError as exc:
            logger.warning("Пакет не прошёл валидацию: %s", exc.errors()[:3])
            self._reply(422, {"ok": False, "error": "invalid payload",
                              "details": str(exc.errors()[:3])})
            return

        logger.info(
            "Принят пакет: источников %d, постов %d", len(push.batches), push.total_items()
        )

        try:
            with session_scope() as db:
                ack = ingest(db, push.batches)
        except Exception as exc:  # noqa: BLE001 — сервер не должен падать
            logger.exception("Ошибка приёма: %s", exc)
            self._reply(500, {"ok": False, "error": str(exc)[:200]})
            return

        logger.info("Записано: %d, дублей: %d", ack.accepted, ack.duplicates)
        self._reply(200, {"ok": True, **ack.model_dump()})

    def log_message(self, fmt: str, *args) -> None:  # noqa: ANN002
        """Глушим встроенный лог http.server — у нас свой."""
        return


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1",
                        help="127.0.0.1 — только локально; 0.0.0.0 — снаружи")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()

    setup_logging()
    Base.metadata.create_all(engine)

    if not settings.PARSER_TOKEN:
        logger.warning(
            "PARSER_TOKEN не задан: сервер поднимется, но POST /ingest будет отключён"
        )

    server = ThreadingHTTPServer((args.host, args.port), IngestHandler)
    logger.info("Приём сырья слушает http://%s:%d/ingest", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Остановлено")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
