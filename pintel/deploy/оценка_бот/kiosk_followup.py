# -*- coding: utf-8 -*-
"""Исход сделки — после того, как он наступил, а не в момент, когда клиент уходит.

Кладётся в `handlers/` бота Оценки рядом с kiosk_media.py; тот включает этот роутер и
запускает этот поток — в main.py ничего менять не нужно.

Как было до 10.12.2026. Сделка после цены жила с кнопками «Выкуп» и «Закрыть», и бонус за
оценку (100 ₸) платили только за одно из них. Поэтому «клиент подумает» закрывали сразу
причиной «Клиент думает» (40% закрытий за 60 дней; 992 из 1706 — в первый час после
создания), 13% сделок висели «Оценен» без бонуса и без причины, а каждый восьмой выкуп был
сделкой, которую сначала закрыли, потом подняли.

Как стало. Бонус платят за оценку (kiosk_media._бонус_за_оценку; в самом боте — flow.py и
admin.py, правка ishod_patch.py). Сделка со статусом «Оценен» — это «ждём клиента», и делать
с ней ничего не нужно. На следующий день бот сам спрашивает оценщика: «клиент вернулся?»
«Выкупили» ведёт в выкуп той же кнопкой, что под карточкой; «Не вернулся» закрывает сделку с
причиной «Клиент не вернулся»; «Ещё думает» откладывает вопрос на два дня. Через семь дней
без исхода сделка закрывается сама.

Сделки, созданные до 10.12.2026, не трогаем: их 2 560, и что с ними делать — закрыть разом,
начислять ли бонусы задним числом — решает владелец, а не фоновая задача.

Своя таблица — `deal_followups` (deal_followups.sql): когда спросили, сколько раз, что
ответили. Таблицы нет — поток пишет об этом в журнал раз в десять минут и ничего не делает;
сделки от этого не страдают.
"""
import asyncio
import datetime as dt
import logging
import zoneinfo

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import text

from database.engine import async_session_factory

try:                                   # лежит рядом, в handlers/
    from handlers import kiosk_core
except ImportError:                    # если handlers не пакет — просто соседний модуль
    import kiosk_core

router = Router()
log = logging.getLogger(__name__)

С_КАКОЙ_ДАТЫ = dt.datetime(2026, 12, 10)   # сделки, созданные раньше, — хвост; им занимается владелец
ПЕРВЫЙ_ВОПРОС_ЧЕРЕЗ_Ч = 20                 # «вернулся?» — на следующий день, не через час
ПОВТОР_ЧЕРЕЗ_Ч = 48                        # «ещё думает» и молчание — спросим снова через два дня
ВОПРОСОВ_НЕ_БОЛЬШЕ = 3                     # дальше только автозакрытие
АВТОЗАКРЫТИЕ_ЧЕРЕЗ_ДН = 7
С_КОТОРОГО_ЧАСА, ДО_КОТОРОГО_ЧАСА = 9, 21  # по Алматы: ночью сотрудникам не пишем
ОПРОС_С = 1800.0
ОТДЫХ_ПОСЛЕ_СБОЯ = 600.0
АЛМАТЫ = zoneinfo.ZoneInfo("Asia/Almaty")
СТАТУС_ЖДЁМ = kiosk_core.СТАТУС_АВТО       # «Оценен»: цена названа, ни выкупа, ни закрытия
СТАТУС_ЗАКРЫТ = kiosk_core.СТАТУС_ЗАКРЫТ

ОТВЕТ_НЕ_ВЕРНУЛСЯ, ОТВЕТ_АВТО = "lost", "auto"

ВОПРОС = "Сделка № {номер} · {аппарат}\nКлиент вернулся?"
ЗАКРЫТА = "Сделка № {номер} закрыта: клиент не вернулся."
ОТЛОЖЕНО = "Хорошо. Про сделку № {номер} спрошу через два дня."
УЖЕ_НЕ_ЖДЁМ = "Сделка № {номер} уже не ждёт клиента: у неё есть исход."

# Время в `devices.created` — алматинское без пояса (так пишет сама Оценка), поэтому и
# сравниваем с алматинским «сейчас», а не с now() сервера (он в UTC).
# Сделку без видео не спрашиваем: по кнопке «✅ Выкупили» её выкупили бы без единого кадра
# телефона, а владелец 12.12.2026 запретил показывать такие сделки в боте вовсе. Они и так
# закрыты с рождения (kiosk_media.ПРИЧИНА_ДУМАЕТ); условие — на случай старых строк.
СЕЙЧАС = "timezone('Asia/Almaty', now())"

ЖДУТ_ВОПРОСА = text(f"""
    SELECT d.id, d.model, d.ddr, u.chat_id, u.lang, COALESCE(f.asked_count, 0) AS asked_count
    FROM devices d
    JOIN users u ON u.id = d.user_grade
    LEFT JOIN deal_followups f ON f.device_id = d.id
    WHERE d.status_id = :s AND d.created >= :since
      AND d.created <= {СЕЙЧАС} - make_interval(hours => :h)
      AND u.chat_id IS NOT NULL
      AND COALESCE(d.video_phone, '') <> ''
      AND (f.device_id IS NULL
           OR (f.answer IS NULL AND f.asked_count < :max AND f.ask_again_at <= {СЕЙЧАС}))
    ORDER BY d.id
    LIMIT 50""")
СПРОСИЛИ = text(f"""
    INSERT INTO deal_followups (device_id, asked_at, asked_count, ask_again_at)
    VALUES (:d, {СЕЙЧАС}, 1, {СЕЙЧАС} + make_interval(hours => :h))
    ON CONFLICT (device_id) DO UPDATE
       SET asked_at = EXCLUDED.asked_at,
           asked_count = deal_followups.asked_count + 1,
           ask_again_at = EXCLUDED.ask_again_at""")
ОТЛОЖИТЬ = text(f"""
    INSERT INTO deal_followups (device_id, asked_at, asked_count, ask_again_at)
    VALUES (:d, {СЕЙЧАС}, 1, {СЕЙЧАС} + make_interval(hours => :h))
    ON CONFLICT (device_id) DO UPDATE
       SET ask_again_at = EXCLUDED.ask_again_at, answer = NULL""")
ОТВЕТИЛИ = text(f"""
    INSERT INTO deal_followups (device_id, asked_at, asked_count, answer, answered_at)
    VALUES (:d, {СЕЙЧАС}, 0, :a, {СЕЙЧАС})
    ON CONFLICT (device_id) DO UPDATE
       SET answer = EXCLUDED.answer, answered_at = EXCLUDED.answered_at""")
ПРОСРОЧЕННЫЕ = text(f"""
    UPDATE devices SET status_id = :closed, comment_close = :reason, updated = {СЕЙЧАС}
    WHERE status_id = :s AND created >= :since
      AND created <= {СЕЙЧАС} - make_interval(days => :d)
    RETURNING id""")
СТАТУС = text("SELECT status_id FROM devices WHERE id = :d")
ЗАКРЫТЬ = text(f"""
    UPDATE devices SET status_id = :closed, comment_close = :reason, updated = {СЕЙЧАС}
    WHERE id = :d AND status_id = :s""")


def рабочее_время(сейчас=None) -> bool:
    """Вопросы сотрудникам — только днём по Алматы. Автозакрытие времени не выбирает."""
    час = (сейчас or dt.datetime.now(АЛМАТЫ)).hour
    return С_КОТОРОГО_ЧАСА <= час < ДО_КОТОРОГО_ЧАСА


def аппарат(сделка) -> str:
    модель = str(сделка.get("model") or "").strip() or "телефон"
    память = сделка.get("ddr")
    return f"{модель} {память} ГБ" if память else модель


def кнопки(device_id: int):
    """«Выкупили» — та же кнопка, что под карточкой сделки: её ловит post_grade.py без
    фильтра по состоянию диалога, поэтому слать её можно и отсюда."""
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Выкупили", callback_data=f"vikup_buy_{device_id}")
    kb.button(text="❌ Не вернулся", callback_data=f"ishod_lost_{device_id}")
    kb.button(text="⏳ Ещё думает", callback_data=f"ishod_wait_{device_id}")
    kb.adjust(1)
    return kb.as_markup()


# ---------------------------------------------------------------- поток

async def поток(bot: Bot) -> None:
    """Пока бот жив — раз в полчаса: закрыть просроченные, спросить про вчерашние."""
    # WARNING намеренно: боевой бот пишет журнал от WARNING и выше
    log.warning("kiosk: слежу за исходами сделок без выкупа (каждые %s с)", int(ОПРОС_С))
    while True:
        пауза = ОПРОС_С
        try:
            await круг(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                 # noqa: BLE001
            # чаще всего — нет таблицы deal_followups: её ещё не поставили. Жаловаться
            # каждые полминуты незачем, бросать слежение нельзя: таблицу добавят, и поедет.
            log.warning("kiosk: исходы сделок не посмотреть (%s) — жду %s с", exc, int(ОТДЫХ_ПОСЛЕ_СБОЯ))
            пауза = ОТДЫХ_ПОСЛЕ_СБОЯ
        await asyncio.sleep(пауза)


async def круг(bot: Bot, сейчас=None) -> dict:
    """Один проход. → {"закрыто": [номера], "спросили": [номера]} — для журнала и тестов."""
    итог = {"закрыто": [], "спросили": []}
    for номер in await автозакрыть():
        итог["закрыто"].append(номер)
        log.warning("kiosk: сделка № %s закрыта сама — %s дней без исхода («%s»)",
                    номер, АВТОЗАКРЫТИЕ_ЧЕРЕЗ_ДН, kiosk_core.КЛИЕНТ_НЕ_ВЕРНУЛСЯ)
    if not рабочее_время(сейчас):
        return итог
    for сделка in await ждут_вопроса():
        if await спросить(bot, сделка):
            итог["спросили"].append(int(сделка["id"]))
    return итог


async def автозакрыть() -> list:
    """Семь дней без исхода — «Клиент не вернулся». Только сделки с 10.12.2026."""
    async with async_session_factory() as session:
        строки = (await session.execute(ПРОСРОЧЕННЫЕ, {
            "closed": СТАТУС_ЗАКРЫТ, "reason": kiosk_core.КЛИЕНТ_НЕ_ВЕРНУЛСЯ,
            "s": СТАТУС_ЖДЁМ, "since": С_КАКОЙ_ДАТЫ, "d": АВТОЗАКРЫТИЕ_ЧЕРЕЗ_ДН})).mappings().all()
        номера = [int(x["id"]) for x in строки]
        for номер in номера:
            await session.execute(ОТВЕТИЛИ, {"d": номер, "a": ОТВЕТ_АВТО})
        await session.commit()
    return номера


async def ждут_вопроса() -> list:
    async with async_session_factory() as session:
        строки = (await session.execute(ЖДУТ_ВОПРОСА, {
            "s": СТАТУС_ЖДЁМ, "since": С_КАКОЙ_ДАТЫ, "h": ПЕРВЫЙ_ВОПРОС_ЧЕРЕЗ_Ч,
            "max": ВОПРОСОВ_НЕ_БОЛЬШЕ})).mappings().all()
    return [dict(x) for x in строки]


async def спросить(bot: Bot, сделка: dict) -> bool:
    """Один вопрос оценщику. Не дошло (бот заблокирован) — всё равно отмечаем: спрашивать
    каждые полчаса того, кто не читает, незачем, через два дня попробуем снова."""
    номер = int(сделка["id"])
    дошло = True
    try:
        await bot.send_message(chat_id=int(сделка["chat_id"]),
                               text=ВОПРОС.format(номер=номер, аппарат=аппарат(сделка)),
                               reply_markup=кнопки(номер))
    except Exception as exc:                                     # noqa: BLE001
        дошло = False
        log.warning("kiosk: вопрос про сделку № %s не доставлен: %s", номер, exc)
    async with async_session_factory() as session:
        await session.execute(СПРОСИЛИ, {"d": номер, "h": ПОВТОР_ЧЕРЕЗ_Ч})
        await session.commit()
    return дошло


# ---------------------------------------------------------------- ответы сотрудника

async def закрыть_не_вернулся(номер: int) -> bool:
    """→ закрыли ли. Сделку с исходом (выкуп, закрытие) не трогаем."""
    async with async_session_factory() as session:
        статус = (await session.execute(СТАТУС, {"d": номер})).scalar()
        if статус != СТАТУС_ЖДЁМ:
            return False
        await session.execute(ЗАКРЫТЬ, {"closed": СТАТУС_ЗАКРЫТ, "reason": kiosk_core.КЛИЕНТ_НЕ_ВЕРНУЛСЯ,
                                        "d": номер, "s": СТАТУС_ЖДЁМ})
        await session.execute(ОТВЕТИЛИ, {"d": номер, "a": ОТВЕТ_НЕ_ВЕРНУЛСЯ})
        await session.commit()
    return True


async def отложить(номер: int) -> None:
    async with async_session_factory() as session:
        await session.execute(ОТЛОЖИТЬ, {"d": номер, "h": ПОВТОР_ЧЕРЕЗ_Ч})
        await session.commit()


def _номер(call: CallbackQuery) -> int:
    return int(str(call.data).rsplit("_", 1)[-1])


async def _ответить(call: CallbackQuery) -> None:
    try:
        await call.answer()
    except Exception:                                            # noqa: BLE001 — старый callback
        pass


async def _сказать(call: CallbackQuery, текст: str) -> None:
    """Ответ — вместо вопроса, чтобы кнопки исчезли; не вышло — отдельным сообщением."""
    try:
        await call.message.edit_text(текст)
    except Exception:                                            # noqa: BLE001
        try:
            await call.message.answer(текст)
        except Exception as exc:                                 # noqa: BLE001
            log.warning("kiosk: ответ по исходу не отправить: %s", exc)


async def _после_закрытия(bot: Bot, call: CallbackQuery, номер: int) -> None:
    """Как при закрытии из бота: бонус за оценку (если его ещё нет — у сделок, созданных до
    этой правки) и карточка в канал. Своя осечка здесь закрытие не отменяет."""
    try:
        from utils.utils import bonus_add_and_send
        await bonus_add_and_send(bonus_price_id=1, user_chat_id=call.message.chat.id,
                                 device_id=номер, bot=bot)
    except Exception as exc:                                     # noqa: BLE001
        log.warning("kiosk: бонус по сделке № %s не проверить: %s", номер, exc)
    try:
        from config import ACTIVE_CHANNEL_ID
        from utils.utils import send_channel_video_with_photos
        await send_channel_video_with_photos(bot=bot, channel_id=ACTIVE_CHANNEL_ID,
                                             device_id=номер, lang="ru")
    except Exception as exc:                                     # noqa: BLE001
        log.warning("kiosk: сделка № %s в канал не ушла: %s", номер, exc)


@router.callback_query(F.data.startswith("ishod_lost_"))
async def не_вернулся(call: CallbackQuery, bot: Bot):
    номер = _номер(call)
    await _ответить(call)
    if not await закрыть_не_вернулся(номер):
        await _сказать(call, УЖЕ_НЕ_ЖДЁМ.format(номер=номер))
        return
    await _сказать(call, ЗАКРЫТА.format(номер=номер))
    await _после_закрытия(bot, call, номер)


@router.callback_query(F.data.startswith("ishod_wait_"))
async def ещё_думает(call: CallbackQuery):
    номер = _номер(call)
    await _ответить(call)
    await отложить(номер)
    await _сказать(call, ОТЛОЖЕНО.format(номер=номер))
