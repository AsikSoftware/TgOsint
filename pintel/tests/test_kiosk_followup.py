# -*- coding: utf-8 -*-
"""Исход сделки — после того, как он наступил (deploy/оценка_бот/kiosk_followup.py).

Код лежит в deploy/оценка_бот/ и ставится в бота руками, поэтому проверяем его здесь, до
установки: кого спросить, кого закрыть, что ответить на кнопки. aiogram и базу подменяем
так же, как в test_kiosk_parcel.py.
"""
import asyncio
import datetime as dt
import importlib.util
import os
import sys
import types

import pytest

import test_kiosk_parcel as соседи

HERE = os.path.dirname(os.path.abspath(__file__))
ФАЙЛ = os.path.join(HERE, "..", "deploy", "оценка_бот", "kiosk_followup.py")


class Сессия:
    """Подменная сессия: помнит запросы и отдаёт заготовленные строки."""

    def __init__(self, журнал, ответы):
        self.журнал, self.ответы = журнал, ответы

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, запрос, параметры=None):
        текст = " ".join(str(запрос).split())
        self.журнал.append((текст, dict(параметры or {})))
        ответ = self.ответы(текст, параметры or {})
        строки = ответ if isinstance(ответ, list) else []
        return types.SimpleNamespace(
            scalar=lambda: ответ if not isinstance(ответ, list) else None,
            mappings=lambda: types.SimpleNamespace(all=lambda: строки))

    async def commit(self):
        pass


class Кнопки:
    """Подменный InlineKeyboardBuilder: помнит, что на кнопках."""

    def __init__(self):
        self.кнопки = []

    def button(self, text, callback_data):
        self.кнопки.append((text, callback_data))

    def adjust(self, *a):
        pass

    def as_markup(self):
        return self.кнопки


@pytest.fixture
def модуль(monkeypatch):
    соседи._фальшивый_aiogram(monkeypatch)
    engine = types.ModuleType("database.engine")
    database = types.ModuleType("database")
    database.engine = engine
    monkeypatch.setitem(sys.modules, "database", database)
    monkeypatch.setitem(sys.modules, "database.engine", engine)
    engine.async_session_factory = lambda: Сессия([], lambda *a: None)
    monkeypatch.syspath_prepend(os.path.dirname(ФАЙЛ))
    spec = importlib.util.spec_from_file_location("kiosk_followup_под_тестом", ФАЙЛ)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "InlineKeyboardBuilder", Кнопки)
    return m


def _база(модуль, monkeypatch, ответы):
    журнал = []
    monkeypatch.setattr(модуль, "async_session_factory", lambda: Сессия(журнал, ответы))
    return журнал


class Бот:
    def __init__(self, падать=False):
        self.письма, self.падать = [], падать

    async def send_message(self, chat_id=None, text=None, reply_markup=None, **k):
        if self.падать:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.письма.append((chat_id, text, reply_markup))


def test_questions_only_in_the_daytime_and_only_for_deals_since_the_decision(модуль):
    """Сотрудникам пишут днём по Алматы. Сделки до 10.12.2026 — хвост владельца, не наш."""
    assert модуль.рабочее_время(dt.datetime(2026, 12, 11, 9, 0))
    assert модуль.рабочее_время(dt.datetime(2026, 12, 11, 20, 59))
    assert not модуль.рабочее_время(dt.datetime(2026, 12, 11, 21, 0))
    assert not модуль.рабочее_время(dt.datetime(2026, 12, 11, 3, 0))
    assert модуль.С_КАКОЙ_ДАТЫ == dt.datetime(2026, 12, 10)
    assert модуль.ПЕРВЫЙ_ВОПРОС_ЧЕРЕЗ_Ч >= 12 and модуль.АВТОЗАКРЫТИЕ_ЧЕРЕЗ_ДН == 7
    # Оценен = ждём клиента, закрытие — тем же статусом, что и у бота
    assert модуль.СТАТУС_ЖДЁМ == 1 and модуль.СТАТУС_ЗАКРЫТ == 5


def test_the_sql_asks_the_right_deals_and_closes_the_overdue_ones(модуль):
    """Запросы — по сути: статус «Оценен», созданы не раньше решения, вопрос не раньше чем
    через сутки и не больше трёх раз; просроченные закрываются «Клиент не вернулся».
    Время сравниваем алматинское — так пишет сама Оценка в devices.created."""
    ждут = " ".join(str(модуль.ЖДУТ_ВОПРОСА).split())
    assert "d.status_id = :s" in ждут and "d.created >= :since" in ждут
    assert "make_interval(hours => :h)" in ждут and "f.asked_count < :max" in ждут
    assert "u.chat_id IS NOT NULL" in ждут and "timezone('Asia/Almaty', now())" in ждут
    # без видео сделку не спрашивают: по «✅ Выкупили» её выкупили бы без единого кадра
    assert "COALESCE(d.video_phone, '') <> ''" in ждут
    просроченные = " ".join(str(модуль.ПРОСРОЧЕННЫЕ).split())
    assert "UPDATE devices SET status_id = :closed, comment_close = :reason" in просроченные
    assert "make_interval(days => :d)" in просроченные and "RETURNING id" in просроченные
    закрыть = " ".join(str(модуль.ЗАКРЫТЬ).split())
    assert "WHERE id = :d AND status_id = :s" in закрыть   # сделку с исходом не трогаем


def test_one_round_closes_the_overdue_and_asks_about_yesterdays(модуль, monkeypatch):
    """Один проход: просроченные закрыты и записаны как «auto»; про вчерашние спросили
    оценщика — с тремя кнопками, из которых «Выкупили» — та же, что под карточкой."""
    def ответы(текст, пар):
        if текст.startswith("UPDATE devices SET status_id = :closed, comment_close = :reason, updated"):
            assert пар["reason"] == "Клиент не вернулся" and пар["closed"] == 5 and пар["d"] == 7
            return [{"id": 7001}, {"id": 7002}]
        if texto_select(текст):
            return [{"id": 7311, "model": "iPhone 13", "ddr": 128, "chat_id": 777, "lang": "ru",
                     "asked_count": 0}]
        return None

    журнал = _база(модуль, monkeypatch, ответы)
    бот = Бот()
    итог = asyncio.run(модуль.круг(бот, сейчас=dt.datetime(2026, 12, 11, 12, 0)))
    assert итог == {"закрыто": [7001, 7002], "спросили": [7311]}

    (чат, текст, кнопки), = бот.письма
    assert чат == 777 and текст == "Сделка № 7311 · iPhone 13 128 ГБ\nКлиент вернулся?"
    assert kнопки_ок(кнопки)
    # просроченные записаны как закрытые сами, вопрос — как заданный, с повтором через два дня
    авто = [п for т, п in журнал if "INSERT INTO deal_followups" in т and п.get("a") == "auto"]
    assert [п["d"] for п in авто] == [7001, 7002]
    спросили = [п for т, п in журнал if "asked_count = deal_followups.asked_count + 1" in т]
    assert спросили == [{"d": 7311, "h": модуль.ПОВТОР_ЧЕРЕЗ_Ч}]


def texto_select(текст: str) -> bool:
    return текст.startswith("SELECT d.id, d.model, d.ddr, u.chat_id")


def kнопки_ок(кнопки) -> bool:
    return кнопки == [("✅ Выкупили", "vikup_buy_7311"), ("❌ Не вернулся", "ishod_lost_7311"),
                      ("⏳ Ещё думает", "ishod_wait_7311")]


def test_at_night_the_overdue_still_close_but_nobody_is_written_to(модуль, monkeypatch):
    def ответы(текст, пар):
        if текст.startswith("UPDATE devices SET status_id = :closed"):
            return [{"id": 7001}]
        if texto_select(текст):
            pytest.fail("ночью сотрудников не спрашивают")
        return None

    _база(модуль, monkeypatch, ответы)
    бот = Бот()
    итог = asyncio.run(модуль.круг(бот, сейчас=dt.datetime(2026, 12, 11, 23, 30)))
    assert итог == {"закрыто": [7001], "спросили": []} and бот.письма == []


def test_a_blocked_bot_does_not_make_the_question_repeat_every_half_hour(модуль, monkeypatch):
    """Не дошло — всё равно отмечаем «спросили»: повтор через два дня, а не каждые полчаса."""
    журнал = _база(модуль, monkeypatch, lambda т, п: None)
    сделка = {"id": 7311, "model": "iPhone 13", "ddr": 128, "chat_id": 777, "lang": "ru"}
    assert asyncio.run(модуль.спросить(Бот(падать=True), сделка)) is False
    assert any("asked_count = deal_followups.asked_count + 1" in т for т, _ in журнал)


def test_not_returned_closes_only_a_deal_that_still_waits(модуль, monkeypatch):
    """«Не вернулся» закрывает сделку «Клиент не вернулся» — но только если она ещё ждёт.
    Выкупленную или закрытую не трогаем и говорим об этом."""
    def ждёт(текст, пар):
        return 1 if текст.startswith("SELECT status_id FROM devices") else None

    журнал = _база(модуль, monkeypatch, ждёт)
    assert asyncio.run(модуль.закрыть_не_вернулся(7311)) is True
    закрытие = [п for т, п in журнал if t_close(т)]
    assert закрытие == [{"closed": 5, "reason": "Клиент не вернулся", "d": 7311, "s": 1}]
    assert any(п.get("a") == "lost" for _, п in журнал)

    журнал = _база(модуль, monkeypatch, lambda т, п: 6 if "SELECT status_id" in т else None)
    assert asyncio.run(модуль.закрыть_не_вернулся(7311)) is False
    assert not [п for т, п in журнал if t_close(т)]


def t_close(текст: str) -> bool:
    return текст.startswith("UPDATE devices SET status_id = :closed") and "WHERE id = :d" in текст


class Вопрос:
    """Нажатие под вопросом: помним, чем бот заменил текст."""

    def __init__(self, data, chat_id=777):
        self.data, self.ответы, self.заменено = data, [], []
        сам = self

        class Сообщение:
            chat = types.SimpleNamespace(id=chat_id)

            async def edit_text(self, текст):
                сам.заменено.append(текст)

            async def answer(self, текст):
                сам.заменено.append("отдельно: " + текст)

        self.message = Сообщение()

    async def answer(self, *a, **k):
        self.ответы.append(True)


def _бот_оценки(monkeypatch):
    """Подменные bonus_add_and_send и карточка в канал — то, что зовут после закрытия."""
    звали = {"бонус": [], "канал": []}

    async def bonus_add_and_send(bonus_price_id, user_chat_id, device_id, bot):
        звали["бонус"].append((bonus_price_id, user_chat_id, device_id))

    async def send_channel_video_with_photos(bot, channel_id, device_id, lang):
        звали["канал"].append((channel_id, device_id))

    utils_мод, внутри = types.ModuleType("utils"), types.ModuleType("utils.utils")
    внутри.bonus_add_and_send = bonus_add_and_send
    внутри.send_channel_video_with_photos = send_channel_video_with_photos
    utils_мод.utils = внутри
    config = types.ModuleType("config")
    config.ACTIVE_CHANNEL_ID = -100500
    for имя, модуль in (("utils", utils_мод), ("utils.utils", внутри), ("config", config)):
        monkeypatch.setitem(sys.modules, имя, модуль)
    return звали


def test_the_not_returned_button_closes_pays_if_unpaid_and_posts_to_the_channel(модуль, monkeypatch):
    """Как при закрытии из бота: причина «Клиент не вернулся», бонус за оценку — если его ещё
    нет (сделки, созданные до этой правки), карточка — в канал. Текст вопроса заменяется
    ответом, кнопки исчезают."""
    звали = _бот_оценки(monkeypatch)
    _база(модуль, monkeypatch, lambda т, п: 1 if "SELECT status_id" in т else None)
    нажатие = Вопрос("ishod_lost_7311")
    asyncio.run(модуль.не_вернулся(нажатие, Бот()))
    assert нажатие.заменено == ["Сделка № 7311 закрыта: клиент не вернулся."]
    assert звали == {"бонус": [(1, 777, 7311)], "канал": [(-100500, 7311)]}

    # уже выкуплена — закрывать нечего, и в канал второй раз не шлём
    звали = _бот_оценки(monkeypatch)
    _база(модуль, monkeypatch, lambda т, п: 6 if "SELECT status_id" in т else None)
    нажатие = Вопрос("ishod_lost_7311")
    asyncio.run(модуль.не_вернулся(нажатие, Бот()))
    assert нажатие.заменено == ["Сделка № 7311 уже не ждёт клиента: у неё есть исход."]
    assert звали == {"бонус": [], "канал": []}


def test_still_thinking_postpones_the_question_for_two_days(модуль, monkeypatch):
    журнал = _база(модуль, monkeypatch, lambda т, п: None)
    нажатие = Вопрос("ishod_wait_7311")
    asyncio.run(модуль.ещё_думает(нажатие))
    assert нажатие.заменено == ["Хорошо. Про сделку № 7311 спрошу через два дня."]
    отложено = [п for т, п in журнал if "ask_again_at = EXCLUDED.ask_again_at, answer = NULL" in т]
    assert отложено == [{"d": 7311, "h": 48}]


def test_a_broken_table_does_not_kill_the_loop(модуль, monkeypatch):
    """Таблицы deal_followups ещё нет — круг падает, поток пишет в журнал и ждёт, а не
    умирает: таблицу поставят, и всё поедет само."""
    def упасть():
        raise RuntimeError('relation "deal_followups" does not exist')

    monkeypatch.setattr(модуль, "async_session_factory", упасть)
    with pytest.raises(RuntimeError):
        asyncio.run(модуль.круг(Бот()))

    паузы = []

    async def sleep(секунд):
        паузы.append(секунд)
        raise asyncio.CancelledError

    monkeypatch.setattr(модуль.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(модуль.поток(Бот()))
    assert паузы == [модуль.ОТДЫХ_ПОСЛЕ_СБОЯ]
