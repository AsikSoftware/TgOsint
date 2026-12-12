# -*- coding: utf-8 -*-
"""Настройки из переменных окружения (в Docker — из .env)."""
import os
from dataclasses import dataclass, field



def _list_int(s, default):
    try:
        return [int(x) for x in str(s).replace(";", ",").split(",") if x.strip()] or default
    except ValueError:
        return default


@dataclass
class Settings:
    database_url: str = os.environ.get("PINTEL_DATABASE_URL", "sqlite:///./pintel.db")
    secret_key: str = os.environ.get("PINTEL_SECRET_KEY", "dev-secret-change-me")
    public_url: str = os.environ.get("PINTEL_PUBLIC_URL", "http://localhost:8000").rstrip("/")
    # Ключ привязки киосков: один на всю сеть, лежит в сборке киоска (pintel_kiosk/config.py).
    # Токены точкам больше не раздают руками — киоск с этим ключом заводит себя сам, а
    # администратор видит его в «Настройки → Киоски» и может отключить одной кнопкой.
    kiosk_key: str = os.environ.get("PINTEL_KIOSK_KEY", "pintel-kiosk-2026")
    sickw_key: str = os.environ.get("PINTEL_SICKW_KEY", "")
    sickw_services: list = field(default_factory=lambda: _list_int(os.environ.get("PINTEL_SICKW_SERVICES", "61"), [61]))
    # Запасная служба чёрного списка. Спрашивается ТОЛЬКО когда основная ответила без строки
    # «Blacklist Status»: 09.12.2026 с 16:00 служба 61 отдавала паспорт Apple целиком, а чёрный
    # список — нет, и каждая сделка уходила к оценщику руками. 54 = «WW BLACKLIST STATUS», 4 цента.
    sickw_fallback_services: list = field(default_factory=lambda: _list_int(os.environ.get("PINTEL_SICKW_FALLBACK_SERVICES", "54"), [54]))
    # Служба описания (модель, объём, цвет; 2 цента) — зовётся, когда основные не дали объём или цвет. 0 — выключено.
    sickw_description_service: int = field(default_factory=lambda: int(os.environ.get("PINTEL_SICKW_DESCRIPTION_SERVICE", "161") or 0))
    # Таблица заявок с сайта: по ней киоск узнаёт, что по этому IMEI клиенту уже называли
    # цену онлайн. Ссылка живёт в окружении, а не в сборке: репозиторий открытый.
    requests_sheet_url: str = os.environ.get("PINTEL_REQUESTS_SHEET_URL", "")
    gservice_json: str = os.environ.get("PINTEL_GSERVICE_JSON", "gservice.json")
    tz: str = os.environ.get("PINTEL_TZ", "Asia/Almaty")
    session_days: int = int(os.environ.get("PINTEL_SESSION_DAYS", "14"))
    currency: str = os.environ.get("PINTEL_CURRENCY", "₸")
    kiosk_return_seconds: int = int(os.environ.get("PINTEL_KIOSK_RETURN_SECONDS", "60"))
    apple_history_seconds: int = int(os.environ.get("PINTEL_APPLE_HISTORY_SECONDS", "90"))

    # Сколько дней держать сырьё: слепок телефона внутри оценки и файл эталона. Сама
    # оценка (паспорт, батарея, вердикт, чек, тест) живёт вечно — она и есть то, ради чего
    # всё это. Сырьё весит около мегабайта на аппарат: при двух сотнях оценок в день это
    # 6 ГБ в месяц, а нужно оно первые недели, пока по нему чинят разбор. 0 — не чистить.
    snapshot_keep_days: int = int(os.environ.get("PINTEL_SNAPSHOT_KEEP_DAYS", "60"))

    # где лежат загруженные клиентом фото/видео (в Docker — том)
    media_dir: str = os.environ.get("PINTEL_MEDIA_DIR", "media")
    media_max_files: int = int(os.environ.get("PINTEL_MEDIA_MAX_FILES", "12"))
    media_max_mb: int = int(os.environ.get("PINTEL_MEDIA_MAX_MB", "64"))

    # --- импорт сделки в Pintel Оценка (тестовый контур) ---
    # пусто = импорт выключен; наш сервер пишет в БД Оценки напрямую (тот же VPS).
    ocenka_db_url: str = os.environ.get("PINTEL_OCENKA_DB_URL", "")
    ocenka_bot_token: str = os.environ.get("PINTEL_OCENKA_BOT_TOKEN", "")   # для фото/видео → file_id
    ocenka_media_chat: str = os.environ.get("PINTEL_OCENKA_MEDIA_CHAT", "")  # чат/канал-хранилище
    ocenka_shop_litera: str = os.environ.get("PINTEL_OCENKA_SHOP_LITERA", "")
    ocenka_status_id: int = int(os.environ.get("PINTEL_OCENKA_STATUS_ID", "2"))  # «Ожидает оценку»

    @property
    def ocenka_enabled(self):
        return bool(self.ocenka_db_url)

    @property
    def secure_cookies(self):
        return self.public_url.startswith("https://")

    @property
    def is_sqlite(self):
        return self.database_url.startswith("sqlite")


settings = Settings()
