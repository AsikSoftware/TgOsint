# -*- coding: utf-8 -*-
"""Приём оценки с точки: фото и видео от сотрудника + сама сделка из программы.

Кладётся в `handlers/` бота Оценки и включается одной строкой в `main.py` — ПЕРЕД
`router_start`, иначе его обработчик `/start` заберёт нашу ссылку себе.

Зачем это боту. Программа на точке не может писать в базу Оценки: порт Postgres закрыт
наружу, а своего сервера мы не держим. Зато у бота база под рукой — значит сделку создаёт
он. Канал один, Telegram:

* **медиа.** Программа показывает QR со ссылкой `https://t.me/<бот>?start=p<КОД>`.
  Сотрудник открывает её своим телефоном — бот по chat_id сразу знает, кто пришёл, и это
  же становится оценщиком сделки. Дальше бот ведёт его по шагам — IMEI на экране, лицевая
  сторона, задняя, видео, — и только собрав всё, спрашивает точку. Медиа ложатся в строку
  с этим кодом как `file_id`.
* **сделка.** Программа отправляет её JSON-файлом в рабочую группу, с читаемой карточкой и
  кнопкой. Нажатие на кнопку — единственное, что приносит боту эту посылку: свои
  исходящие сообщения бот не видит, а в `callback_query` Telegram отдаёт сообщение
  целиком, вместе с файлом. Нажатие заодно и подтверждение: в карточке видно ровно то,
  что уйдёт в сделку.

Почему `file_id`, а не файлы: Оценка и так хранит медиа сделок именно так — хранение
получается бесплатным, и ничего своего поднимать не нужно. Видео обязательно: карточку
сделки Оценка открывает через `InputMediaVideo(device.video_phone)`, и без него открытие
падает.

**Порядок с 12.11.2026 (касса 0.7.0 и новее).** Сотрудник сканирует QR в самом НАЧАЛЕ
сделки — ссылка `start=k<КОД>`: бот только запоминает, чья это сделка, и ничего не просит.
Дальше касса проверяет телефон и спрашивает у бота автоцену (`quote_request` → `quote`):
цену считает бот, тем же кодом, что и для сделки, только без вставки. Нажали на кассе
«Отправить на оценку» — посылка ложится в `parcel`, и бот САМ пишет привязанному
сотруднику «пришлите фото и видео»; после последнего шага создаёт сделку. QR для медиа
больше нет. Прежний порядок (`start=p<КОД>`: медиа сразу, потом посылка) оставлен — им
живут точки со старой сборкой.

Своего в базе Оценки заводится одна таблица `kiosk_media` (DDL рядом, kiosk_media.sql).
Код самой Оценки этот файл не трогает, разбор посылки и колонки — в kiosk_core.py рядом.
"""
import asyncio
import io
import json
import logging
import re
import time

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import text

from database.engine import async_session_factory

try:                                   # лежит рядом, в handlers/
    from handlers import kiosk_core
    from handlers import kiosk_followup
except ImportError:                    # если handlers не пакет — просто соседний модуль
    import kiosk_core
    import kiosk_followup

router_kiosk_media = Router()
# Исход сделки без выкупа («клиент вернулся?») — отдельным модулем, но тем же роутером:
# в main.py бота ничего добавлять не нужно.
router_kiosk_media.include_router(kiosk_followup.router)

# Ссылка приходит обычным сообщением «/start pКОД» — префикс «p» отделяет её от других
# переходов на бота. Фильтруем по тексту, а не параметрами CommandStart: так обработчик
# работает в любой версии aiogram 3 и наверняка не перехватит чужой /start.
СТАРТ = re.compile(r"^/start(?:@\w+)?\s+p([A-Z0-9]{4,12})\b")
# «k» — привязка в начале сделки: бот запоминает сотрудника и медиа пока не просит.
# «u» — то же для скрытого режима обновления МойСклада: сделки не будет, касса читает
# телефоны со склада и обновляет их карточки от имени этого сотрудника.
ПРИВЯЗКА = re.compile(r"^/start(?:@\w+)?\s+([ku])([A-Z0-9]{4,12})\b")
# пункт ручной диагностики: префикс, код сделки, ключ пункта (ASCII, из kiosk_core.ПУНКТЫ)
ПУНКТ = re.compile(r"^kmchk_([A-Z0-9]{4,12})_([a-z]+)$")
ГОТОВО_ДИАГ = re.compile(r"^kmchkok_([A-Z0-9]{4,12})$")


class KioskMediaState(StatesGroup):
    приём = State()
    # Бот спросил у сотрудника сумму клиенту и ждёт число. Состояние ставит сам бот, задав
    # вопрос (`_ждать_сумму_от`): главное меню оставляет диалог сотрудника в своём состоянии
    # после любой кнопки («Открытые оценки», «Выкуп») и не снимает его, и число, написанное
    # в ответ на наш вопрос, раньше уходило мимо — пока сотрудник не нажмёт /start.
    сумма = State()


def _имя_состояния(состояние):
    """Состояние aiogram → его имя строкой, как его отдаёт `state.get_state()`."""
    return getattr(состояние, "state", None)


def _свои_состояния() -> set:
    """Состояния диалога, в которых сотрудник занят кассой или не занят ничем."""
    return {None, _имя_состояния(KioskMediaState.приём), _имя_состояния(KioskMediaState.сумма)}


def _вид_медиа(message: Message):
    """Что прислали: (ЖДЁМ_ВИДЕО|ЖДЁМ_ФОТО, file_id) или (None, None) — не медиа вовсе.

    Документом присылают, когда отправляют «без сжатия» — это те же фото и видео."""
    if message.video or message.video_note:
        return kiosk_core.ЖДЁМ_ВИДЕО, (message.video or message.video_note).file_id
    if message.photo:
        return kiosk_core.ЖДЁМ_ФОТО, message.photo[-1].file_id
    if message.document:
        mime = message.document.mime_type or ""
        if mime.startswith("video/"):
            return kiosk_core.ЖДЁМ_ВИДЕО, message.document.file_id
        if mime.startswith("image/"):
            return kiosk_core.ЖДЁМ_ФОТО, message.document.file_id
    return None, None


async def _сотрудник(chat_id: int):
    """Кто это. Не сотрудник Pintel — не оценщик, и медиа от него не принимаем."""
    from database.database import AsyncOrm
    user = await AsyncOrm.get_user_chat_id(chat_id=chat_id)
    return user if (user and user.staff_id in kiosk_core.ОЦЕНЩИКИ) else None


def _имя(user) -> str:
    if not user:
        return "—"
    return " ".join(x for x in (user.first_name, user.last_name) if x) or (user.phone or "—")


async def _строка(код: str):
    """Строка обмена по коду. Берём её целиком, а не перечисляем колонки.

    Почему: отметки ручной диагностики приезжают теперь в посылке из программы, и колонка
    `checks` нужна только точкам со старой сборкой. В базе её может не быть вовсе —
    запрос с несуществующей колонкой упал бы целиком, и приём медиа встал бы на всех точках
    из-за того, чего мы уже не спрашиваем."""
    async with async_session_factory() as session:
        res = await session.execute(text("SELECT * FROM kiosk_media WHERE code = :c"), {"c": код})
        return res.mappings().first()


async def _завести(код: str, user_id, chat_id: int, shop_id=None) -> None:
    """Строку обмена создаёт бот: с точки в базу хода нет. Код самодостаточен — проверять
    его не у кого, поэтому на первое открытие ссылки просто заводим строку."""
    async with async_session_factory() as session:
        await session.execute(text(
            "INSERT INTO kiosk_media (code, user_id, chat_id, shop_id) VALUES (:c, :u, :ch, :s) "
            # COALESCE: админ мог уже выбрать точку, а потом пересканировать QR —
            # повторное открытие ссылки не должно стирать его выбор
            "ON CONFLICT (code) DO UPDATE SET user_id = :u, chat_id = :ch, "
            "shop_id = COALESCE(:s, kiosk_media.shop_id)"),
            {"c": код, "u": user_id, "ch": chat_id, "s": shop_id})
        await session.commit()


async def _поставить_диагностику(код: str, отметки: dict) -> bool:
    """Отметки из кнопок бота — в строку обмена. → записали?

    Путь для точек со старой сборкой: новая присылает отметки в посылке, и колонки `checks`
    в базе может не быть. Тогда записывать некуда — говорим об этом прямо, а не молча
    теряем нажатия."""
    try:
        async with async_session_factory() as session:
            await session.execute(text("UPDATE kiosk_media SET checks = :v WHERE code = :c"),
                                  {"v": kiosk_core.диагностика_сохранить(отметки), "c": код})
            await session.commit()
        return True
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning("kiosk: отметки не записались: %s", exc)
        return False


async def _магазины() -> list:
    async with async_session_factory() as session:
        res = await session.execute(text(
            "SELECT id, litera, shop_name FROM shops ORDER BY shop_name"))
        return [dict(r) for r in res.mappings()]


async def _поставить_точку(код: str, shop_id: int) -> None:
    async with async_session_factory() as session:
        await session.execute(text("UPDATE kiosk_media SET shop_id = :s WHERE code = :c"),
                              {"s": shop_id, "c": код})
        await session.commit()


async def _имя_точки(shop_id):
    if not shop_id:
        return ""
    async with async_session_factory() as session:
        return (await session.execute(text("SELECT shop_name FROM shops WHERE id = :i"),
                                      {"i": shop_id})).scalar() or ""


# ---------------------------------------------------------------- ручная диагностика

ЗНАЧКИ = {None: "⬜", True: "✅", False: "❌"}


def _кнопки_диагностики(код: str, отметки):
    """Пункты по два в ряд: нажатие переключает ⬜ → ✅ → ❌ → ⬜.

    Одно сообщение на всю диагностику, а не вопрос за вопросом: сотрудник держит телефон
    клиента в руках, и двенадцать отдельных сообщений он просто не дочитает. Счётчик живёт
    на кнопке «Готово» — тогда на каждое нажатие правится только клавиатура, одним запросом.
    """
    d = kiosk_core.диагностика_разобрать(отметки)
    kb = InlineKeyboardBuilder()
    for ключ in kiosk_core.КЛЮЧИ:
        kb.button(text=f"{ЗНАЧКИ[d.get(ключ)]} {kiosk_core.КОРОТКО[ключ]}",
                  callback_data=f"kmchk_{код}_{ключ}")
    kb.button(text=("☑️ " if d.get(kiosk_core.ЗАПЕЧАТАН) else "📦 ") + "Запечатан — не вскрывали",
              callback_data=f"kmchk_{код}_{kiosk_core.ЗАПЕЧАТАН}")
    осталось = kiosk_core.не_отмечено(d)
    kb.button(text="Готово" if not осталось else f"Готово · осталось {len(осталось)}",
              callback_data=f"kmchkok_{код}")
    kb.adjust(*([2] * (len(kiosk_core.КЛЮЧИ) // 2 + len(kiosk_core.КЛЮЧИ) % 2) + [1, 1]))
    return kb.as_markup()


def _текст_диагностики() -> str:
    """Текст с кнопками — только для точек со старой сборкой программы.

    Новая спрашивает то же самое на своём экране и присылает отметки в посылке; здесь они
    остались, чтобы такая точка не встала совсем, пока её не обновили."""
    пункты = "\n".join(f"{n}. <b>{к}</b> — {п}" for n, (_, к, п) in enumerate(kiosk_core.ПУНКТЫ, 1))
    return ("<b>Проверки руками</b>.\n"
            "Кабель этого не видит: проверьте телефон руками и отметьте каждый пункт.\n\n"
            + пункты
            + "\n\n⬜ не отмечено · ✅ работает · ❌ не работает или не проверить\n"
              "Нечем проверить — ставьте ❌: сделка уйдёт на оценку человеку.\n"
              "Без всех отметок сделку не создам.")


async def _дальше(отправить, код: str, шапка: str = "") -> None:
    """Что сотруднику делать прямо сейчас: фото → видео → отправка из программы.

    Одно место на все входы (ссылка из QR, присланное медиа): порядок шагов не должен
    расходиться между ними.

    Ни точку, ни проверки руками здесь не спрашивают. Точка приходит готовой в посылке:
    программа на точке знает свой `shop_id` (это тот же магазин Оценки, с тем же id).
    Проверки руками отмечают на экране программы, пока телефон клиента лежат на столе, —
    кнопки в чате были лишним шагом, на котором ещё и ошибались.
    """
    строка = await _строка(код)
    if строка is None:
        return
    осталось = kiosk_core.чего_не_хватает(строка)
    if осталось:
        await отправить(f"{шапка}Сейчас: {осталось[0]}")
        return
    if строка.get("parcel"):
        # касса уже отправила сделку и ждала только медиа — нажимать больше нечего
        await отправить(f"{шапка}Медиа собраны — создаю сделку…")
        return
    await отправить(f"{шапка}Медиа собраны. Отметьте проверки руками на экране программы "
                    "и отправьте оценку оттуда — сделку создам по этому коду.")


async def _добавить(код: str, file_id: str, видео: bool) -> None:
    """Видео одно — последнее присланное; фото копятся через «||», как в самой Оценке."""
    async with async_session_factory() as session:
        if видео:
            await session.execute(text("UPDATE kiosk_media SET video = :v WHERE code = :c"),
                                  {"v": file_id[:200], "c": код})
        else:
            await session.execute(text(
                "UPDATE kiosk_media SET photos = CASE WHEN photos IS NULL OR photos = '' "
                "THEN :p ELSE photos || '||' || :p END WHERE code = :c"),
                {"p": file_id, "c": код})
        await session.commit()


# ---------------------------------------------------------------- фото и видео

@router_kiosk_media.message(F.text.regexp(ПРИВЯЗКА.pattern))
async def привязать(message: Message, state: FSMContext):
    """QR в начале сделки: касса узнаёт, чья она. Фото и видео попросим сами, когда касса
    отправит оценку, — сейчас телефон клиента ещё даже не подключён."""
    совпало = ПРИВЯЗКА.match(message.text or "")
    if not совпало:
        return
    вид, код = совпало.group(1), совпало.group(2)
    сотрудник = await _сотрудник(message.chat.id)
    if сотрудник is None:
        await message.answer("Этот код — для сотрудников Pintel. Если вы сотрудник, "
                             "зарегистрируйтесь в боте и откройте ссылку снова.")
        return
    строка = await _строка(код)
    if строка and строка["device_id"]:
        await message.answer(f"По этому коду сделка № {строка['device_id']} уже создана.")
        return
    shop_id = kiosk_core.точка_сотрудника(сотрудник.staff_id, сотрудник.shop_id)
    await _завести(код, сотрудник.id, message.chat.id, shop_id)
    точка = (await _имя_точки(shop_id)) if shop_id else ""
    if вид == "u":
        await message.answer(kiosk_core.текст_привязки_обновления(сотрудник.first_name, точка))
        return
    await message.answer(kiosk_core.текст_привязки(сотрудник.first_name, точка))
    await _напомнить_о_незакрытой(message, сотрудник, код)


# Статусы сделки, у которой ещё нет исхода. Касса из-за такой сделки больше не встаёт
# (сервер кассы с 10.12.2026 отвечает ей «незакрытой нет»), а здесь по ним сотруднику
# присылают карточку прошлой сделки, когда он сканирует QR следующей: исход он к этому
# времени часто уже знает.
НЕЗАКРЫТЫЕ = (1, 2, 4)        # «Оценен», «Ожидает оценку», «Редактирование»
# «Закрыт» без причины — тоже не исход: статус кнопка на кассе ставит сразу (иначе сделка
# попала бы в очередь администратора), а причину касса старой сборки не присылает. Пока
# сотрудник её не выбрал, неизвестно, почему телефон не купили, — спрашиваем снова, тем же
# списком. Бонус за оценку от этого не зависит: он начислен при создании сделки.
СПРОСИТЬ_ПРИЧИНУ = ("Сделка № {номер} закрыта на кассе, без выкупа.\n"
                    "Почему клиент не сдал телефон?")
БОНУС_ОЦЕНКА = 1              # bonus_prices.id «Оценка» — 100 ₸ за сделанную диагностику


async def _незакрытая(user_id: int, кроме_кода: str):
    """Последняя сделка этого сотрудника с кассы без исхода. → (номер, статус) | None.

    Только последняя и только с кассы: старые брошенные сделки и заведённые в боте руками
    запирать работу на точке не должны.
    """
    async with async_session_factory() as session:
        строка = (await session.execute(text(
            "SELECT d.id, d.status_id, d.comment_close "
            "FROM kiosk_media m JOIN devices d ON d.id = m.device_id "
            "WHERE m.user_id = :u AND m.code <> :c ORDER BY d.id DESC LIMIT 1"),
            {"u": int(user_id), "c": str(кроме_кода or "")})).mappings().first()
    if not строка:
        return None
    статус = строка["status_id"]
    без_причины = (статус == kiosk_core.СТАТУС_ЗАКРЫТ
                   and not str(строка["comment_close"] or "").strip())
    if статус not in НЕЗАКРЫТЫЕ and not без_причины:
        return None
    return int(строка["id"]), (None if без_причины else int(статус))


async def _напомнить_о_незакрытой(message: Message, сотрудник, код: str) -> None:
    """Прошлая оценка этого сотрудника без исхода — сразу даём её карточку с кнопками.

    Касса из-за неё не встаёт (остановку сняли 10.12.2026), и бонус за оценку уже начислен,
    так что это подсказка, а не требование: сотрудник сканирует QR следующего клиента —
    значит, прошлый уже решил, и исход проще назвать сейчас, чем искать карточку в переписке.
    Забудет — через день спросит kiosk_followup.

    Своя осечка здесь ничего не ломает: привязка уже записана, а про саму сделку касса
    скажет сотруднику сама — она спрашивает сервер.
    """
    try:
        долг = await _незакрытая(сотрудник.id, код)
        if not долг:
            return
        from keyboards import keyboards
        номер, статус = долг
        язык = getattr(сотрудник, "lang", None) or "ru"
        if статус is None:
            # Сделку закрыли кнопкой на кассе, а причину выбрать забыли: кнопки «Закрыть» в
            # карточке у закрытой сделки нет, поэтому даём сразу список причин. Нажатие
            # допишет причину и начислит бонус — тем же обработчиком бота, что и всегда.
            await message.answer(СПРОСИТЬ_ПРИЧИНУ.format(номер=номер),
                                 reply_markup=keyboards.cause(язык, номер))
            return
        from utils.utils import create_tex
        await message.answer(
            f"ℹ️ Прошлая сделка № {номер} пока без исхода.\n"
            "Клиент вернулся — «Выкуп», не вернулся — «Закрыть». Забудете — завтра напомню сам.")
        await message.answer(await create_tex(номер, язык),
                             reply_markup=keyboards.reopened_deal_kb(язык, номер, статус))
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning(
            "kiosk: про незакрытую сделку сотрудника %s не напомнить: %s",
            getattr(сотрудник, "id", "?"), exc)


@router_kiosk_media.message(F.text.regexp(СТАРТ.pattern))
async def открыть_приём(message: Message, state: FSMContext):
    совпало = СТАРТ.match(message.text or "")
    if not совпало:                                   # сюда не попадём, но пусть будет явно
        return
    код = совпало.group(1)
    сотрудник = await _сотрудник(message.chat.id)
    if сотрудник is None:
        await message.answer("Этот код — для сотрудников Pintel. Если вы сотрудник, "
                             "зарегистрируйтесь в боте и откройте ссылку снова.")
        return
    строка = await _строка(код)
    if строка and строка["device_id"]:
        await message.answer(f"По этому коду сделка № {строка['device_id']} уже создана.")
        return

    shop_id = kiosk_core.точка_сотрудника(сотрудник.staff_id, сотрудник.shop_id)
    await _завести(код, сотрудник.id, message.chat.id, shop_id)
    await state.set_state(KioskMediaState.приём)
    await state.update_data(kmedia_code=код)
    # Точку не спрашиваем вовсе: её присылает программа (её `shop_id` — это тот же магазин
    # Оценки). Свою называем просто для спокойствия — видно, что бот понял, откуда сделка.
    точка = (f"Точка: <b>{await _имя_точки(shop_id)}</b> — ваша.\n" if shop_id
             else "Точку возьму из программы — выбирать её не нужно.\n")
    await message.answer(
        f"Принимаю оценку с точки, {сотрудник.first_name or 'коллега'}.\n"
        f"{точка}\n"
        f"{kiosk_core.шаги_списком()}\n\n"
        f"Медиа присылайте по одному, в этом порядке — приму только то, что нужно на шаге.\n"
        f"Проверки руками (кнопки, вибрация, SIM, герметик) отмечайте на экране программы: "
        f"телефон клиента у вас в руках, а не в чате."
    )
    # что именно сейчас, считает одно место: ссылку открывают и повторно, когда медиа уже
    # собраны, и тогда вместо «пришлите фото» нужна диагностика или отправка из программы
    await _дальше(message.answer, код)


async def _код_ждущий_медиа(chat_id: int):
    """Код сделки этого сотрудника, по которой бот уже попросил медиа и ещё ждёт. → код/None."""
    try:
        async with async_session_factory() as session:
            return (await session.execute(text(
                "SELECT code FROM kiosk_media WHERE chat_id = :ch AND device_id IS NULL "
                "AND parcel IS NOT NULL AND media_asked > now() - interval '12 hours' "
                "ORDER BY media_asked DESC LIMIT 1"), {"ch": chat_id})).scalar()
    except Exception:                                            # noqa: BLE001 — колонки ещё нет
        return None


async def _ждём_медиа_без_состояния(message: Message, state: FSMContext):
    """Фильтр на случай, когда бот забыл, что ждёт медиа: его перезапустили.

    Состояние диалога живёт в памяти бота, а запрос медиа — в базе. Если у сотрудника нет
    никакого состояния (он не посреди другого дела в боте) и в таблице обмена висит его
    сделка, по которой медиа уже просили, — присланное фото или видео наше. «Ждём сумму» —
    тоже наше состояние: если перевести диалог в приём медиа не вышло, оно так и осталось."""
    if await state.get_state() not in (None, _имя_состояния(KioskMediaState.сумма)):
        return False
    код = await _код_ждущий_медиа(message.chat.id)
    return {"kmedia_code": str(код)} if код else False


@router_kiosk_media.message(F.video | F.video_note | F.photo | F.document, _ждём_медиа_без_состояния)
async def принять_после_перезапуска(message: Message, state: FSMContext, kmedia_code: str = "",
                                    bot: Bot = None):
    if not kmedia_code:
        return
    await state.set_state(KioskMediaState.приём)
    await state.update_data(kmedia_code=kmedia_code)
    await принять(message, state, bot)


@router_kiosk_media.message(KioskMediaState.приём, F.video | F.video_note | F.photo | F.document)
async def принять(message: Message, state: FSMContext, bot: Bot = None):
    данные = await state.get_data()
    код = данные.get("kmedia_code")
    if not код:
        await state.clear()
        return

    что, file_id = _вид_медиа(message)
    if что is None:                        # не фото и не видео — не наше дело
        return
    строка = await _строка(код)
    if строка is None:
        return
    if строка["device_id"]:
        await message.answer(f"По этому коду сделка № {строка['device_id']} уже создана — "
                             "медиа к ней больше не принимаю.")
        return

    ждём = kiosk_core.что_ждём(строка)
    if ждём is not None and что != ждём:
        # Не своё не принимаем вовсе: иначе «Видео принято. Теперь фото задней стороны» —
        # и сотрудник думает, что видео уже учтено, хотя его шаг ещё впереди.
        await message.answer(kiosk_core.не_то_прислали(строка, что))
        return

    await _добавить(код, file_id, видео=(что == kiosk_core.ЖДЁМ_ВИДЕО))
    строка = await _строка(код)
    if строка is None:
        return
    if что == kiosk_core.ЖДЁМ_ВИДЕО:
        текст = "✅ Видео принято."
    else:
        n, надо = kiosk_core.сколько_фото(строка), len(kiosk_core.ЭТАПЫ_ФОТО)
        текст = (f"✅ Фото {n} из {надо} принято." if n <= надо
                 else f"✅ Ещё одно фото принято, всего {n}.")

    # что дальше — точка, ручная диагностика или отправка из программы — решает _дальше:
    # список точек и диагностику на каждое фото не шлём, только когда до них дошли
    await _дальше(message.answer, код, шапка=f"{текст}\n\n")
    # Касса уже отправила сделку и ждала только медиа — создаём её сразу, не дожидаясь
    # очередного круга опроса: сотрудник стоит с телефоном клиента в руках.
    if строка.get("parcel") and not kiosk_core.чего_не_хватает(строка):
        bot = bot or getattr(message, "bot", None)
        if bot is not None:
            await _обработать_посылку(bot, код)
            await state.clear()


@router_kiosk_media.callback_query(F.data.startswith("kmedia_done_"))
async def что_принято(call: CallbackQuery):
    """Кнопки «Я всё отправил» больше нет: бот ведёт по шагам и сам знает, когда собрано.

    Обработчик оставлен для кнопок в прежних сообщениях — они остались в чатах, и
    нажатие не должно висеть без ответа."""
    код = call.data.removeprefix("kmedia_done_")
    строка = await _строка(код)
    if строка is None:
        await call.answer("Код не найден", show_alert=True)
        return
    await call.answer()
    await _дальше(call.message.answer, код)


@router_kiosk_media.callback_query(F.data.startswith("kmedia_shop_"))
async def выбрать_точку(call: CallbackQuery):
    """Точку больше не выбирают: она приходит в посылке из программы.

    Обработчик оставлен для кнопок в прежних сообщениях — они остались в чатах, и нажатие
    не должно висеть без ответа."""
    await call.answer("Точку больше не выбирают: её присылает программа с точки",
                      show_alert=True)


# ---------------------------------------------------------------- ручная диагностика: нажатия

@router_kiosk_media.callback_query(F.data.regexp(ПУНКТ.pattern))
async def отметить_пункт(call: CallbackQuery):
    """Нажали на пункт диагностики: переключаем ⬜ → ✅ → ❌ → ⬜ и правим клавиатуру."""
    совпало = ПУНКТ.match(call.data or "")
    if not совпало:
        await call.answer()
        return
    код, ключ = совпало.group(1), совпало.group(2)
    if await _сотрудник(call.from_user.id) is None:
        await call.answer("Диагностику отмечают сотрудники Pintel", show_alert=True)
        return
    строка = await _строка(код)
    if строка is None:
        await call.answer("Код не найден", show_alert=True)
        return
    if строка["device_id"]:
        await call.answer(f"Сделка № {строка['device_id']} уже создана — отметки не меняю",
                          show_alert=True)
        return
    отметки = kiosk_core.диагностика_переключить(строка.get("checks"), ключ)
    if not await _поставить_диагностику(код, отметки):
        await call.answer("Отметки некуда записать: отметьте проверки на экране программы "
                          "на точке (обновите её, если такой карточки нет)", show_alert=True)
        return
    знак = {None: "не отмечено", True: "работает", False: "НЕ работает"}
    if ключ == kiosk_core.ЗАПЕЧАТАН:
        await call.answer("Коробку не вскрывали" if отметки.get(kiosk_core.ЗАПЕЧАТАН)
                          else "Отметка снята")
    else:
        await call.answer(f"{kiosk_core.КОРОТКО.get(ключ, ключ)}: {знак[отметки.get(ключ)]}")
    try:
        await call.message.edit_reply_markup(reply_markup=_кнопки_диагностики(код, отметки))
    except Exception:                      # noqa: BLE001 — то же сообщение, Telegram иногда отказывает
        pass


@router_kiosk_media.callback_query(F.data.regexp(ГОТОВО_ДИАГ.pattern))
async def подтвердить_диагностику(call: CallbackQuery):
    """«Готово» под диагностикой: либо называем, чего не отметили, либо подтверждаем."""
    совпало = ГОТОВО_ДИАГ.match(call.data or "")
    if not совпало:
        await call.answer()
        return
    код = совпало.group(1)
    строка = await _строка(код)
    if строка is None:
        await call.answer("Код не найден", show_alert=True)
        return
    осталось = kiosk_core.не_отмечено(строка.get("checks"))
    if осталось:
        await call.answer("Не отмечено: " + ", ".join(осталось)[:170], show_alert=True)
        return
    плох = [имя for _, имя in kiosk_core.плохие(строка.get("checks"))]
    await call.answer("Диагностика принята")
    итог = ("НЕ работает: " + ", ".join(плох) + ".\nСделка уйдёт оценщику на ручную оценку."
            if плох else "Всё работает.")
    await call.message.answer(f"✅ Ручная диагностика принята. {итог}\n\n"
                              "Отправьте оценку из программы — сделку создам по этому коду.")


# ---------------------------------------------------------------- сама сделка

class НеХватает(kiosk_core.ОшибкаПосылки):
    """Посылка пришла, но сделку из неё не собрать: нет видео, фото или отметок."""

    def __init__(self, чего: list, строка):
        super().__init__("Не хватает: " + "; ".join(чего))
        self.чего, self.строка = list(чего), строка


async def _создать(bot: Bot, код: str, посылка: dict, строка, нажал=None):
    """Проверить, вставить сделку и позвать дальше. → (сделка, куда словами).

    Одно и то же для обоих путей: и когда посылку принёс сервер (так теперь работает
    касса), и когда её принесло нажатие кнопки под карточкой (запасной путь — им же
    живут точки со старой сборкой). Разойтись этим двум нельзя: сделка должна получаться
    одинаковой, кто бы её ни принёс.
    """
    # Точка сделки — та, где стоит программа: её `shop_id` приходит в посылке и это тот
    # же магазин Оценки, с тем же id. Она главнее магазина сотрудника: медиа мог сдать
    # администратор, закреплённый за другой точкой, а сделка случилась здесь.
    свой = kiosk_core.точка_из_посылки(посылка, await _магазины())
    if свой and свой != строка["shop_id"]:
        await _поставить_точку(код, свой)
        строка = await _строка(код)
    # Что решил клиент — говорит касса (kiosk_core.исход). Сделке без выкупа — закрытой или
    # ждущей клиента — спрос полей меньше, медиа не просим, администратора без нужды не зовём.
    закрываем, ждём = kiosk_core.закрывают(посылка), kiosk_core.ждут_клиента(посылка)
    проверка = kiosk_core.проверить_для_закрытия if (закрываем or ждём) else kiosk_core.проверить
    нет = проверка(посылка, строка)
    if нет:
        raise НеХватает(нет, строка)
    продолжаем = kiosk_core.продолжение(посылка)
    if продолжаем:
        # Клиент вернулся: фото и видео — в его прежнюю сделку, бонус за неё уже был.
        сделка = await _продолжить(посылка, строка, продолжаем, нажал=нажал)
    else:
        сделка = await _вставить(посылка, строка, нажал=нажал)
        # Бонус за оценку — сейчас, за сделанную диагностику, каким бы ни был исход.
        await _бонус_за_оценку(bot, сделка, строка)
    try:
        if закрываем:
            куда = (await _закрыта_с_причиной(bot, строка, сделка) if сделка.get("причина_закрытия")
                    else await _спросить_причину(bot, строка, сделка))
        elif ждём:
            куда = await _ждать_клиента(bot, строка, сделка)
        else:
            куда = await _позвать_дальше(bot, строка, сделка)
    except Exception as exc:                                     # noqa: BLE001
        # сделка уже создана, но без карточки её никто не увидит — говорим прямо
        куда = f"⚠️ передать дальше не вышло: {type(exc).__name__}: {exc}"
    return сделка, куда


async def _бонус_за_оценку(bot: Bot, сделка: dict, строка) -> bool:
    """100 ₸ за оценку — оценщику, в момент создания сделки. → начислили ли сейчас.

    До 10.12.2026 бонус давало только закрытие с причиной или выкуп. Сделка без исхода
    бонуса не давала, и сотрудники закрывали сделки сразу, ради сотни: 55% закрытий за 60
    дней — в первый час после создания, у двух третей причина «Клиент думает» или «Просто
    оценил». Теперь платим за сделанную работу, а исход собираем отдельно и без спешки.

    Один раз на сделку: `add_bonus` сверяется по (device_id, bonus_price_id), так что прежние
    начисления при закрытии и выкупе в боте остаются как есть и второй сотни не дают. Своя
    осечка сделку не ломает: бонус можно доначислить потом, сделку — нет.
    """
    кому = сделка.get("оценщик_id")
    if not кому:
        return False
    log = logging.getLogger(__name__)
    try:
        from database.database import AsyncOrm
        цена = await AsyncOrm.get_bonus_price(БОНУС_ОЦЕНКА)
        if цена is None:
            return False
        начислен = await AsyncOrm.add_bonus(user_id=int(кому), device_id=int(сделка["id"]),
                                            bonus_price=цена, summ=цена.price)
    except Exception as exc:                                     # noqa: BLE001
        log.warning("kiosk: бонус за оценку по сделке № %s не начислить: %s", сделка.get("id"), exc)
        return False
    if начислен and строка.get("chat_id"):
        await _написать(bot, строка["chat_id"],
                        f"Вам начислен бонус\nв размере {цена.price} тг\nза оценку телефона")
    return bool(начислен)


async def _закрыта_с_причиной(bot: Bot, медиа, сделка: dict) -> str:
    """Касса назвала причину сама — сделка уже закрыта с ней, спрашивать нечего.

    Сотруднику — одной строкой, в канал — карточкой, как при закрытии кнопкой в боте
    (post_grade.cause_handler): иначе закрытия с кассы пропали бы из канала."""
    причина = сделка["причина_закрытия"]
    if медиа.get("chat_id"):
        await _написать(bot, медиа["chat_id"], f"Сделка № {сделка['id']} закрыта: {причина}.")
    try:
        from config import ACTIVE_CHANNEL_ID
        from utils.utils import send_channel_video_with_photos
        await send_channel_video_with_photos(bot=bot, channel_id=ACTIVE_CHANNEL_ID,
                                             device_id=сделка["id"], lang=сделка.get("lang") or "ru")
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning("kiosk: сделка № %s в канал не ушла: %s", сделка["id"], exc)
    return f"закрыта: {причина}"


async def _ждать_клиента(bot: Bot, медиа, сделка: dict) -> str:
    """Клиент подумает: сделка сохранена, касса свободна, карточка с «Выкуп» — у сотрудника.

    Автоцены нет — цену назначит администратор, и карточку сотруднику пришлёт он (обычный
    путь `_позвать_дальше`). Медиа у такой сделки нет, поэтому карточка — текстом; видео и
    фото попросят, когда клиент вернётся за выкупом."""
    if сделка["статус"] != kiosk_core.СТАТУС_АВТО:
        return await _позвать_дальше(bot, медиа, сделка)
    chat_id = медиа.get("chat_id")
    if not chat_id:
        return "⚠️ ждём клиента, но карточку отправить некому: сотрудник не привязан"
    from keyboards import keyboards
    from utils.utils import create_tex
    lang = сделка.get("lang") or "ru"
    await bot.send_message(
        chat_id=chat_id,
        text=(f"⏳ Клиент думает — сделка № {сделка['id']} сохранена, касса свободна.\n"
              "Вернётся — нажмите «Выкуп» под карточкой. Завтра спрошу сам, чем кончилось."))
    await bot.send_message(chat_id=chat_id, text=await create_tex(device_id=сделка["id"], lang=lang),
                           reply_markup=keyboards.user_vikup_kb(lang, сделка["id"]))
    return "ждём клиента, карточка у сотрудника"


async def _спросить_причину(bot: Bot, медиа, сделка: dict) -> str:
    """Сделку закрыли на кассе — осталась причина, и выбирает её сотрудник в боте.

    Сюда попадают старые сборки (посылка с «закрыть», без причины) и «Другое» без текста.
    Своей логики здесь нет нарочно: список причин у бота уже есть (`keyboards.cause`), и по
    нажатию его собственный обработчик пишет причину в сделку. Бонус за оценку к этому
    времени уже начислен (`_бонус_за_оценку`); обработчик бота его не задвоит — `add_bonus`
    сверяется по device_id.
    """
    from keyboards import keyboards
    chat_id = медиа["chat_id"]
    if not chat_id:
        return "⚠️ причину спросить некого: сотрудник не привязан"
    пользователь = await _сотрудник(chat_id)
    язык = getattr(пользователь, "lang", None) or сделка.get("lang") or "ru"
    await bot.send_message(
        chat_id=chat_id,
        text=СПРОСИТЬ_ПРИЧИНУ.format(номер=сделка["id"]),
        reply_markup=keyboards.cause(язык, сделка["id"]))
    return "спрашиваю причину у сотрудника"


def _итог_словами(сделка: dict) -> str:
    цена = f" · {сделка['цена']:,} ₸".replace(",", " ") if сделка.get("цена") else " · без автоцены"
    if сделка.get("продолжена"):
        # клиент вернулся: та же сделка, к ней добавились фото и видео
        что = ("открыта заново, фото и видео добавлены" if сделка.get("открыта_заново")
               else "фото и видео добавлены")
        return f"✅ Сделка № {сделка['id']} продолжена: {что}{цена}"
    return (f"✅ Сделка № {сделка['id']}{цена} · оценил {сделка['оценщик']}"
            + (f" · {сделка['точка']}" if сделка.get("точка") else ""))


async def _попросить_диагностику(bot: Bot, код: str, посылка: dict, строка) -> None:
    """Отметок нет и программа их не присылала — значит на точке старая сборка.

    Там проверки руками спрашивал бот кнопками; шлём их, как раньше, иначе такая точка не
    создаст ни одной сделки, пока её не обновят. Записывать отметки некуда, если в базе
    нет колонки `checks`, — тогда остаётся только обновить программу.
    """
    if kiosk_core.диагностика_из_посылки(посылка):
        return
    if not (строка["chat_id"] and "checks" in строка
            and not kiosk_core.диагностика_готова(строка.get("checks"))):
        return
    try:
        await bot.send_message(
            chat_id=строка["chat_id"],
            text=f"Сделку по коду {код} не создал: нет проверок руками.\n"
                 "На новой версии программы их отмечают на её экране — "
                 "а пока отметьте здесь.\n\n" + _текст_диагностики(),
            reply_markup=_кнопки_диагностики(код, строка.get("checks")))
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning("kiosk: диагностика не ушла: %s", exc)


@router_kiosk_media.callback_query(F.data.startswith(kiosk_core.ПРЕФИКС_КНОПКИ))
async def создать_сделку(call: CallbackQuery, bot: Bot):
    """Нажали «Создать сделку» под карточкой из программы."""
    код = call.data.removeprefix(kiosk_core.ПРЕФИКС_КНОПКИ)
    нажал = await _сотрудник(call.from_user.id)
    if нажал is None:
        await call.answer("Создавать сделки могут только сотрудники Pintel", show_alert=True)
        return
    строка = await _строка(код)
    if строка is None:
        await call.answer(f"По коду {код} медиа не присылали — откройте ссылку из программы "
                          "и пришлите видео", show_alert=True)
        return
    if строка["device_id"]:
        await call.answer(f"По этому коду сделка № {строка['device_id']} уже создана",
                          show_alert=True)
        return
    док = call.message.document if call.message else None
    if док is None:
        await call.answer("К карточке не приложен файл сделки", show_alert=True)
        return

    try:
        буфер = io.BytesIO()
        файл = await bot.get_file(док.file_id)
        await bot.download_file(файл.file_path, буфер)
        посылка = kiosk_core.разобрать(буфер.getvalue())
        if посылка["код"] != код:
            raise kiosk_core.ОшибкаПосылки("код в файле не совпадает с кнопкой")
        сделка, куда = await _создать(bot, код, посылка, строка, нажал=нажал)
    except НеХватает as exc:
        await call.answer(str(exc)[:180], show_alert=True)
        await _попросить_диагностику(bot, код, посылка, exc.строка)
        return
    except kiosk_core.ОшибкаПосылки as exc:
        await call.answer(str(exc)[:190], show_alert=True)
        return
    except Exception as exc:                                     # noqa: BLE001
        await call.answer("Не получилось создать сделку, подробности в чате", show_alert=True)
        await call.message.answer(f"❌ Сделка по коду {код} не создалась: "
                                  f"<code>{type(exc).__name__}: {exc}</code>")
        return

    await call.answer(f"Сделка № {сделка['id']} создана")
    шапка = (call.message.caption or "").split("\n\n")[0]
    хвост = f"{_итог_словами(сделка)}\n{куда}"
    try:
        await call.message.edit_caption(caption=f"{шапка}\n\n{хвост}")
    except Exception:                                            # noqa: BLE001 — подпись не главное
        await call.message.answer(хвост)


# ------------------------------------------------- посылки с точки: сделка без кнопки

ОПРОС_ПОСЫЛОК = 2.0          # как часто смотрим, не положил ли сервер новую посылку
ОТДЫХ_ПОСЛЕ_СБОЯ = 60.0      # базу не спросить (нет колонок, упала связь) — не долбим её
ЗА_РАЗ = 40                  # посылки теперь лежат, пока сотрудник шлёт медиа, — их больше
ЖДЁМ_МЕДИА_ЧАСОВ = 24        # дольше посылка медиа не ждёт: сделку начнут заново
ПОВТОР_ЗАПРОСА = 20.0        # не дошло сообщение сотруднику — пробуем снова не чаще

_диспетчер = None            # нужен, чтобы перевести диалог сотрудника в приём медиа
_уже_просили = set()         # коды, по которым запрос медиа ушёл (если колонки media_asked нет)
_пробовали = {}              # код → когда в последний раз не смогли написать сотруднику


async def _ожидают() -> list:
    """Коды, по которым посылка лежит и ждёт. Пусто — и ладно, это обычное состояние.

    Посылка может лежать долго: касса отправляет её ДО медиа, и бот ждёт, пока сотрудник
    пришлёт фото и видео. Поэтому берём не пять самых старых (застрявшие заслонили бы
    свежие), а все за последние сутки."""
    async with async_session_factory() as session:
        строки = (await session.execute(text(
            "SELECT code FROM kiosk_media WHERE parcel IS NOT NULL AND device_id IS NULL "
            f"AND parcel_at > now() - interval '{ЖДЁМ_МЕДИА_ЧАСОВ} hours' "
            "ORDER BY parcel_at LIMIT :n"), {"n": ЗА_РАЗ})).scalars().all()
    return [str(x) for x in строки]


async def _прочие_беды(посылка: dict, строка) -> list:
    """Чего не хватает сделке, КРОМЕ медиа. Пусто — дело только за фото и видео."""
    свой = kiosk_core.точка_из_посылки(посылка, await _магазины())
    вид = dict(строка)
    вид["video"] = вид.get("video") or "ждём"
    вид["shop_id"] = свой or вид.get("shop_id")
    return kiosk_core.проверить(посылка, вид)


def _цена_из_ответа(сырое):
    """Автоцена, которую бот уже назвал кассе по этому коду. → число или None."""
    try:
        цена = (json.loads(сырое) if сырое else {}).get("цена")
        return int(цена) if цена else None
    except Exception:                                            # noqa: BLE001
        return None


async def _перевести_диалог(bot: Bot, chat_id: int, состояние, данные: dict = None) -> bool:
    """Поставить диалогу сотрудника наше состояние — сами, без его /start. → вышло ли."""
    if _диспетчер is None or not chat_id:
        return False
    from aiogram.fsm.storage.base import StorageKey
    ключ = StorageKey(bot_id=bot.id, chat_id=int(chat_id), user_id=int(chat_id))
    await _диспетчер.storage.set_state(key=ключ, state=состояние)
    if данные:
        await _диспетчер.storage.update_data(key=ключ, data=данные)
    return True


async def _ждать_медиа_от(bot: Bot, chat_id: int, код: str) -> None:
    """Перевести диалог сотрудника в приём медиа по коду — сами, без его /start.

    Не вышло (другая версия aiogram, хранилище не то) — не беда: присланное медиа поймает
    `принять_после_перезапуска`, он смотрит в базу, а не в память бота."""
    try:
        await _перевести_диалог(bot, chat_id, KioskMediaState.приём, {"kmedia_code": код})
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning("kiosk: состояние приёма по %s не поставить: %s", код, exc)


async def _ждать_сумму_от(bot: Bot, chat_id: int, код: str) -> None:
    """Бот спросил сумму клиенту — переводим диалог сотрудника в ожидание этой суммы.

    Без этого число, написанное в ответ, принималось только у того, кто «не посреди другого
    дела в боте», — а главное меню оставляет состояние после любой своей кнопки и не снимает
    его. На деле сумма проходила лишь после /start. Вопрос задал бот — значит, следующего
    числа ждёт он, чем бы диалог ни был занят до этого; так же сделано с фото и видео.

    Не вышло — остаётся прежний путь: число примут без состояния или ответом на сам вопрос."""
    try:
        await _перевести_диалог(bot, chat_id, KioskMediaState.сумма)
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning("kiosk: состояние «ждём сумму» по %s не поставить: %s",
                                            код, exc)


async def _попросить_медиа(bot: Bot, код: str, посылка: dict, строка) -> None:
    """Касса отправила сделку, а фото и видео ещё нет — просим их у привязанного сотрудника.

    Один раз: посылка остаётся лежать, и каждый круг опроса сюда заходит снова."""
    if строка.get("media_asked") or код in _уже_просили:
        return
    сейчас = time.monotonic()
    if сейчас - _пробовали.get(код, -1e9) < ПОВТОР_ЗАПРОСА:
        return
    _пробовали[код] = сейчас
    if not строка.get("chat_id"):
        await _сказать_о_беде(код, "сделка не привязана к сотруднику — отсканируйте QR на кассе")
        return
    try:
        await bot.send_message(
            chat_id=строка["chat_id"],
            text=kiosk_core.текст_запроса_медиа(посылка, _цена_из_ответа(строка.get("quote")),
                                                kiosk_core.ответ_о_цене(строка.get("quote"))))
    except Exception as exc:                                     # noqa: BLE001
        await _сказать_о_беде(код, f"бот не смог написать сотруднику ({type(exc).__name__}) — "
                                   "откройте бота Оценки и нажмите «Старт»")
        return
    _уже_просили.add(код)
    _пробовали.pop(код, None)
    try:
        async with async_session_factory() as session:
            await session.execute(text(
                "UPDATE kiosk_media SET media_asked = now(), parcel_error = NULL WHERE code = :c"),
                {"c": код})
            await session.commit()
    except Exception as exc:                                     # noqa: BLE001 — колонки ещё нет
        logging.getLogger(__name__).warning("kiosk: запрос медиа по %s не отметить: %s", код, exc)
    await _ждать_медиа_от(bot, строка["chat_id"], код)
    logging.getLogger(__name__).warning("kiosk: по посылке %s попросили медиа у сотрудника", код)


async def _взять(код: str):
    """Забрать посылку себе — так, чтобы её не взяли дважды. → текст посылки или None.

    Строку сначала запираем (`SELECT … FOR UPDATE`), читаем посылку и в той же
    транзакции очищаем. Второй заход по тому же коду уже ничего не найдёт: `parcel`
    пуст. Сделка дороже посылки — лучше потерять её и попросить отправить заново, чем
    создать две.

    Одним `UPDATE … RETURNING parcel` это не делается, хотя и просится: Postgres отдаёт
    в RETURNING **новое** значение колонки, то есть уже очищенное. Так и было написано
    сначала — посылки исчезали, а сделки не появлялись, и в журнале было пусто.
    """
    async with async_session_factory() as session:
        async with session.begin():
            посылка = (await session.execute(text(
                "SELECT parcel FROM kiosk_media "
                "WHERE code = :c AND parcel IS NOT NULL AND device_id IS NULL "
                "FOR UPDATE"), {"c": код})).scalar()
            if посылка:
                await session.execute(text(
                    "UPDATE kiosk_media SET parcel = NULL, parcel_error = NULL "
                    "WHERE code = :c"), {"c": код})
    return посылка


async def _сказать_о_беде(код: str, почему: str) -> None:
    """Почему сделка не создалась — в ту же строку обмена: это видно на экране кассы.

    Иначе сотрудник смотрит на «отправлено» и ждёт номера, которого не будет."""
    try:
        async with async_session_factory() as session:
            await session.execute(text(
                "UPDATE kiosk_media SET parcel_error = :e WHERE code = :c"),
                {"e": str(почему)[:500], "c": код})
            await session.commit()
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning("kiosk: беду по %s не записать: %s", код, exc)


async def _обработать_посылку(bot: Bot, код: str) -> None:
    """Одна посылка: взять, создать сделку, сказать сотруднику."""
    log = logging.getLogger(__name__)
    строка = await _строка(код)
    if строка is None or строка.get("device_id"):
        return
    # Касса отправляет сделку ДО медиа. Если дело только за фото и видео — посылку не
    # трогаем, а просим их у привязанного сотрудника и ждём. Всё остальное (нет модели,
    # точки, отметок) — отказ сразу, как и раньше: ждать тут нечего.
    if строка.get("parcel") and kiosk_core.чего_не_хватает(строка):
        try:
            ранняя = kiosk_core.разобрать(строка["parcel"])
        except kiosk_core.ОшибкаПосылки:
            ранняя = None
        if (ранняя is not None and not kiosk_core.без_выкупа(ранняя)
                and not await _прочие_беды(ранняя, строка)):
            await _попросить_медиа(bot, код, ранняя, строка)
            return
    сырое = await _взять(код)
    if not сырое:
        return                                   # уже взяли в прошлый круг
    try:
        посылка = kiosk_core.разобрать(сырое)
        сделка, куда = await _создать(bot, код, посылка, строка)
    except НеХватает as exc:
        await _сказать_о_беде(код, str(exc))
        await _попросить_диагностику(bot, код, посылка, exc.строка)
        return
    except kiosk_core.ОшибкаПосылки as exc:
        await _сказать_о_беде(код, str(exc))
        return
    except Exception as exc:                                     # noqa: BLE001
        log.exception("kiosk: сделка по коду %s не создалась", код)
        await _сказать_о_беде(код, f"{type(exc).__name__}: {exc}")
        return
    log.warning("kiosk: сделка № %s %s по посылке %s (%s)", сделка["id"],
                "продолжена" if сделка.get("продолжена") else "создана", код, куда)
    # Сотруднику — короткой строкой в тот же чат, откуда пришли фото и видео. Он только
    # что им пользовался, значит сообщение дойдёт наверняка; в рабочую группу слать
    # нечего — карточку с кнопкой больше никто не подтверждает.
    if строка["chat_id"]:
        try:
            await bot.send_message(chat_id=строка["chat_id"],
                                   text=f"{_итог_словами(сделка)}\n{куда}")
        except Exception as exc:                                 # noqa: BLE001
            log.warning("kiosk: итог по %s не отправить: %s", код, exc)


async def _поток_посылок(bot: Bot) -> None:
    """Пока бот жив — смотрим, не положил ли сервер сделку с точки.

    Почему опросом, а не сообщением из сервера: писать боту может только Telegram, а
    держать между ними отдельный канал — это ещё одна вещь, которая ломается молча.
    Запрос дешёвый (индекс по `parcel_at`), две секунды задержки у кассы незаметны.
    """
    log = logging.getLogger(__name__)
    # Уровнем WARNING намеренно: боевой бот пишет журнал от WARNING и выше, и всё, что
    # сказано INFO, в нём попросту не видно. А сделки теперь создаются без человека —
    # по ним обязан оставаться след.
    log.warning("kiosk: слежу за посылками с точек (каждые %s с)", ОПРОС_ПОСЫЛОК)
    пауза = ОПРОС_ПОСЫЛОК
    цены_с = 0.0               # когда снова спрашивать цены: нет колонок — не чаще раза в минуту
    while True:
        # Запросы цены — отдельно от посылок: если колонок `quote_*` ещё нет, сделки всё
        # равно должны создаваться.
        if time.monotonic() >= цены_с:
            try:
                for код in await _ждут_цену():
                    await _посчитать_цену(bot, код)
            except asyncio.CancelledError:
                raise
            except Exception as exc:                             # noqa: BLE001
                log.warning("kiosk: запросы цены не посмотреть (%s) — жду %s с", exc, ОТДЫХ_ПОСЛЕ_СБОЯ)
                цены_с = time.monotonic() + ОТДЫХ_ПОСЛЕ_СБОЯ
        try:
            for код in await _ожидают():
                await _обработать_посылку(bot, код)
            пауза = ОПРОС_ПОСЫЛОК
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                 # noqa: BLE001
            # чаще всего это «нет колонки parcel» — базу ещё не обновили. Жаловаться
            # каждые две секунды незачем, а бросать слежение совсем нельзя: колонку
            # добавят, и всё поедет само.
            if пауза == ОПРОС_ПОСЫЛОК:
                log.warning("kiosk: посылки не посмотреть (%s) — жду %s с", exc, ОТДЫХ_ПОСЛЕ_СБОЯ)
            пауза = ОТДЫХ_ПОСЛЕ_СБОЯ
        await asyncio.sleep(пауза)


@router_kiosk_media.startup()
async def _завести_поток(bot: Bot, **прочее):
    """Запускаем слежение вместе с ботом: отдельной службы для этого не нужно."""
    global _диспетчер
    _диспетчер = прочее.get("dispatcher")
    asyncio.create_task(_поток_посылок(bot))
    asyncio.create_task(kiosk_followup.поток(bot))


# ---------------------------------------------------------------- автоцена до сделки

async def _ждут_цену() -> list:
    """Коды, по которым касса спросила автоцену и ещё не получила ответа."""
    async with async_session_factory() as session:
        строки = (await session.execute(text(
            "SELECT code FROM kiosk_media WHERE quote_request IS NOT NULL "
            "ORDER BY quote_at LIMIT :n"), {"n": ЗА_РАЗ})).scalars().all()
    return [str(x) for x in строки]


async def _взять_запрос_цены(код: str):
    """Забрать запрос цены — так же, как посылку: запереть, прочитать, очистить."""
    async with async_session_factory() as session:
        async with session.begin():
            запрос = (await session.execute(text(
                "SELECT quote_request FROM kiosk_media "
                "WHERE code = :c AND quote_request IS NOT NULL FOR UPDATE"), {"c": код})).scalar()
            if запрос:
                await session.execute(text(
                    "UPDATE kiosk_media SET quote_request = NULL WHERE code = :c"), {"c": код})
    return запрос


async def _оценить(посылка: dict, строка) -> dict:
    """Автоцена ДО сделки. → {"цена": число или None, "почему": слова}.

    Тот же путь, что после вставки сделки (`_вставить`): те же колонки, та же поправка на
    диагностику, то же правило «положена ли автоцена», тот же прайс точки. Разойтись им
    нельзя — на экране кассы стояла бы одна цена, а в карточке сделки другая. Отличие одно:
    сделки в базе ещё нет, поэтому прайсу отдаём не строку `devices`, а её поля."""
    from types import SimpleNamespace
    поля = kiosk_core.колонки(посылка)
    отметки = kiosk_core.отметки(посылка, строка)
    поля = kiosk_core.применить_диагностику(поля, отметки, посылка)
    почему = kiosk_core.почему_без_автоцены({"phone_status": поля.get("phone_status")},
                                            отметки, посылка)
    if почему:
        return {"цена": None, "почему": почему}
    shop_id = (kiosk_core.точка_из_посылки(посылка, await _магазины())
               or (строка or {}).get("shop_id"))
    устройство = SimpleNamespace(
        producer="Apple", model=поля.get("model"), ddr=поля.get("ddr"), akb=поля.get("akb"),
        akb_exact=поля.get("akb_exact"), shop_id_grade=shop_id)
    from utils.google_price import get_price_for_device
    цена = await get_price_for_device(устройство)
    if not цена:
        return {"цена": None, "почему": "в прайсе нет цены на эту модель"}
    return {"цена": int(цена), "почему": ""}


async def _посчитать_цену(bot: Bot, код: str) -> None:
    """Один запрос цены: взять, посчитать, положить ответ туда, где его увидит касса.

    Касса новой сборки (ключ `сумму_назовёт_сотрудник`) цену из прайса клиенту не
    показывает: её получает привязанный сотрудник — подсказкой в чат, вместе с вопросом,
    какую сумму показать клиенту. Касса до его ответа ждёт (`ждём_сумму`)."""
    log = logging.getLogger(__name__)
    сырое = await _взять_запрос_цены(код)
    if not сырое:
        return
    строка = await _строка(код)
    мойсклад = kiosk_core.запрос_мойсклада(сырое)
    if мойсклад is not None:
        # касса в режиме обновления: не цена и не сделка, а карточка товара на складе
        await _обновить_мойсклад(bot, код, мойсклад, строка)
        return
    запрос, посылка = "", {}
    try:
        посылка = kiosk_core.разобрать(сырое)
        запрос = str(посылка.get("запрос_цены") or "")[:40]
        ответ = await _оценить(посылка, строка)
    except kiosk_core.ОшибкаПосылки as exc:
        ответ = {"цена": None, "почему": str(exc)[:300]}
    except Exception as exc:                                     # noqa: BLE001
        log.exception("kiosk: цена по коду %s не посчиталась", код)
        ответ = {"цена": None, "почему": f"цену посчитать не вышло ({type(exc).__name__})"}
    ответ["запрос"] = запрос            # по нему касса узнаёт ответ на СВОЙ последний вопрос
    chat_id = (строка or {}).get("chat_id")
    if ответ.get("цена") and посылка.get("сумму_назовёт_сотрудник") and chat_id:
        ответ["ждём_сумму"] = True
        try:
            вопрос = await bot.send_message(
                chat_id=chat_id, text=kiosk_core.текст_вопроса_суммы(посылка, ответ["цена"]))
            # номер сообщения: ответ именно на него — точно сумма, чем бы сотрудник ни был занят
            ответ["вопрос"] = getattr(вопрос, "message_id", None)
            await _ждать_сумму_от(bot, chat_id, код)   # следующее число от него — сумма, без /start
        except Exception as exc:                                 # noqa: BLE001
            # Касса покажет это под «Пожалуйста, подождите»; там же кнопка «Напомнить в боте»
            ответ["беда"] = (f"бот не смог написать сотруднику ({type(exc).__name__}) — "
                             "откройте бота Оценки и нажмите «Старт»")
            log.warning("kiosk: вопрос о сумме по коду %s не ушёл: %s", код, type(exc).__name__)
    async with async_session_factory() as session:
        await session.execute(text("UPDATE kiosk_media SET quote = :q WHERE code = :c"),
                              {"q": json.dumps(ответ, ensure_ascii=False), "c": код})
        await session.commit()
    log.warning("kiosk: цена по коду %s: %s", код, ответ.get("цена") or ответ.get("почему"))


async def _обновить_мойсклад(bot: Bot, код: str, посылка: dict, строка) -> None:
    """Касса в скрытом режиме обновления прочитала телефон со склада. Находим его товар в
    МойСкладе по IMEI и отвечаем, что изменится («найти»), а после подтверждения сотрудника
    на кассе — пишем («записать»). Ответ кладём туда же, где касса читает ответ о цене.

    Пишет в МойСклад только привязанный сотрудник: кассу без привязки не слушаем — иначе
    карточки товаров мог бы менять кто угодно, знающий код обмена."""
    log = logging.getLogger(__name__)
    что = "записать" if (посылка.get("мойсклад") or {}).get("что") == "записать" else "найти"
    chat_id = (строка or {}).get("chat_id")
    if not chat_id:
        ответ = {"что": что, "найден": False,
                 "почему": "касса не привязана к сотруднику — отсканируйте QR в боте Оценки"}
    else:
        try:
            try:
                from utils import ms_card_update
            except ImportError:
                import ms_card_update
            ответ = await asyncio.to_thread(ms_card_update.обновить, посылка)
        except Exception as exc:                                 # noqa: BLE001
            log.exception("kiosk: МойСклад по коду %s не обновился", код)
            ответ = {"что": что, "найден": False,
                     "почему": f"МойСклад не ответил ({type(exc).__name__}) — попробуйте ещё раз"}
    итог = {"запрос": str(посылка.get("запрос_цены") or "")[:40], "мойсклад": ответ}
    async with async_session_factory() as session:
        await session.execute(text("UPDATE kiosk_media SET quote = :q WHERE code = :c"),
                              {"q": json.dumps(итог, ensure_ascii=False), "c": код})
        await session.commit()
    товар = (ответ.get("товар") or {}).get("код") or "—"
    log.warning("kiosk: МойСклад по коду %s: %s, товар %s, изменений %s%s", код, что, товар,
                len(ответ.get("изменения") or []),
                "" if ответ.get("найден") else f" — {ответ.get('почему')}")
    if ответ.get("записано") and chat_id:
        try:
            await bot.send_message(chat_id=chat_id, text=kiosk_core.текст_обновления_мойсклада(
                ответ, str(посылка.get("точка") or "")))
        except Exception as exc:                                 # noqa: BLE001 — запись уже сделана
            log.warning("kiosk: сотруднику про товар %s не написать: %s", товар, type(exc).__name__)


async def _есть_колонка(таблица: str, колонка: str) -> bool:
    """Есть ли колонка в базе. «Нет» перепроверяем каждый раз: её могли добавить на ходу."""
    if _колонки.get((таблица, колонка)):
        return True
    try:
        async with async_session_factory() as session:
            есть = (await session.execute(text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = :t AND column_name = :c"), {"t": таблица, "c": колонка})).scalar()
    except Exception:                                            # noqa: BLE001
        есть = None
    _колонки[(таблица, колонка)] = bool(есть)
    return bool(есть)


_колонки = {}


# ---------------------------------------------------------------- сумма клиенту

ЖДЁМ_СУММУ_ЧАСОВ = 2          # дольше вопрос о сумме не живёт: сделку бросили


async def _ждущая_сумму(chat_id: int):
    """Сделка этого сотрудника, по которой бот спросил сумму клиенту (или уже получил её,
    но касса сделку ещё не отправила — тогда сумму можно назвать другую). → (код, ответ)."""
    try:
        async with async_session_factory() as session:
            строка = (await session.execute(text(
                "SELECT code, quote FROM kiosk_media WHERE chat_id = :ch AND device_id IS NULL "
                "AND parcel IS NULL AND quote IS NOT NULL "
                f"AND quote_at > now() - interval '{ЖДЁМ_СУММУ_ЧАСОВ} hours' "
                "ORDER BY quote_at DESC LIMIT 1"), {"ch": chat_id})).mappings().first()
    except Exception:                                            # noqa: BLE001 — колонок ещё нет
        return None
    if not строка:
        return None
    ответ = kiosk_core.ответ_о_цене(строка["quote"])
    if ответ.get("цена") and (ответ.get("ждём_сумму") or ответ.get("сумма")):
        return str(строка["code"]), ответ
    return None


async def _сумма_без_состояния(message: Message, state: FSMContext):
    """Фильтр: сообщение из одних цифр от сотрудника, у которого касса ждёт сумму клиенту.

    Как и с медиа, смотрим в базу, а не в память бота. Задав вопрос, бот сам переводит
    диалог в «ждём сумму» (`_ждать_сумму_от`), поэтому обычный путь — число в этом состоянии.
    Если сотрудник после вопроса ушёл в другое дело в боте (нажал кнопку меню — там тоже
    спрашивают цифры, цену выкупа например), число не наше; исключение — он ответил именно
    на сообщение с вопросом о сумме."""
    if kiosk_core.разобрать_сумму(message.text) is None:
        return False
    состояние = await state.get_state()
    ждёт = await _ждущая_сумму(message.chat.id)
    if not ждёт:
        # Суммы никто не ждёт (сделку отправили или бросили), а диалог всё ещё «ждёт сумму» —
        # снимаем, чтобы наше состояние не висело на сотруднике без дела.
        if состояние is not None and состояние == _имя_состояния(KioskMediaState.сумма):
            try:
                await state.clear()
            except Exception:                                    # noqa: BLE001
                pass
        return False
    код, ответ = ждёт
    на_вопрос = bool(message.reply_to_message and ответ.get("вопрос")
                     and message.reply_to_message.message_id == ответ.get("вопрос"))
    if состояние not in _свои_состояния() and not на_вопрос:
        return False
    return {"ksum_code": код, "ksum_quote": ответ}


async def _записать_сумму(код: str, сумма: int) -> bool:
    """Положить сумму в ответ кассе. → False, если сделка уже ушла или цену пересчитывают."""
    async with async_session_factory() as session:
        async with session.begin():
            сырое = (await session.execute(text(
                "SELECT quote FROM kiosk_media WHERE code = :c AND device_id IS NULL "
                "AND parcel IS NULL AND quote IS NOT NULL FOR UPDATE"), {"c": код})).scalar()
            ответ = kiosk_core.ответ_о_цене(сырое)
            if not ответ.get("цена"):
                return False
            ответ["сумма"] = int(сумма)
            ответ.pop("ждём_сумму", None)
            ответ.pop("беда", None)
            await session.execute(text("UPDATE kiosk_media SET quote = :q WHERE code = :c"),
                                  {"q": json.dumps(ответ, ensure_ascii=False), "c": код})
    return True


@router_kiosk_media.message(F.text, _сумма_без_состояния)
async def принять_сумму(message: Message, ksum_code: str = "", ksum_quote: dict = None):
    """Сотрудник назвал сумму клиенту — касса покажет её вместо «Пожалуйста, подождите»."""
    цена = int((ksum_quote or {}).get("цена") or 0)
    if not (ksum_code and цена):
        return
    сумма = kiosk_core.разобрать_сумму(message.text)
    беда = kiosk_core.сумма_не_годится(сумма, цена)
    if беда:
        await message.answer(беда)
        return
    if not await _записать_сумму(ksum_code, сумма):
        await message.answer("Касса уже отправила сделку или пересчитывает цену — "
                             "эту сумму записать некуда. Если цена изменилась, я спрошу ещё раз.")
        return
    await message.answer(kiosk_core.текст_суммы_принята(сумма, цена))
    logging.getLogger(__name__).warning("kiosk: по коду %s сотрудник назвал сумму клиенту: %s "
                                        "(автоцена %s)", ksum_code, сумма, цена)


async def _клиент_id(посылка: dict) -> int:
    """Клиент из посылки → `users.id`: найти по телефону или завести методом самой Оценки."""
    from database.database import AsyncOrm
    клиент = посылка.get("клиент") or {}
    телефон = str(клиент.get("телефон") or "").strip()[:13]
    имя_клиента = str(клиент.get("имя") or "Клиент").strip()[:150]
    if not телефон:
        # Клиент не сдал телефон и контакта не оставил (kiosk_core.проверить_для_закрытия
        # его не требует). Сделке всё равно нужен клиент — общий «без контакта».
        телефон = kiosk_core.КЛИЕНТ_БЕЗ_КОНТАКТА["телефон"]
        имя_клиента = kiosk_core.КЛИЕНТ_БЕЗ_КОНТАКТА["имя"]

    async with async_session_factory() as session:
        client_id = (await session.execute(
            text("SELECT id FROM users WHERE phone = :ph"), {"ph": телефон})).scalar()

    if client_id is None:                                # заводим клиента её же методом
        client_id = await AsyncOrm.add_client(first_name=имя_клиента, phone=телефон)
        if client_id is None:
            raise kiosk_core.ОшибкаПосылки("не удалось создать клиента — проверьте номер")
    return client_id


async def _продолжить(посылка: dict, медиа, номер: int, нажал=None) -> dict:
    """Клиент вернулся: фото и видео — в его прежнюю сделку № `номер`, новой не заводим.

    Сделка должна быть по этому же IMEI и ещё ждать клиента: «Оценен», «Ожидает оценку»
    или «Закрыт» (не сдал, в том числе закрытая ботом через неделю). Закрытую открываем
    заново — статус по автоцене, причина закрытия снимается. Клиент с контактом заменяет
    «без контакта». Бонус за оценку не трогаем: он был за ту диагностику. Выкупленная или
    принятая сделка — это новый оборот аппарата, продолжать её нельзя: отказ словами, и
    касса отправит как новую."""
    имеи = [str(i) for i, _ in kiosk_core.имейки(посылка)]
    async with async_session_factory() as session:
        сделка = (await session.execute(text(
            "SELECT d.id, d.status_id, d.user_client, d.user_grade, d.shop_id_grade, "
            "d.price_grade_auto, d.model, d.ddr, u.first_name, u.last_name, u.lang "
            "FROM devices d LEFT JOIN users u ON u.id = d.user_grade WHERE d.id = :i"),
            {"i": номер})).mappings().first()
        совпало = (await session.execute(text(
            "SELECT count(*) FROM device_imeis WHERE device_id = :i AND imei = ANY(:imeis)"),
            {"i": номер, "imeis": имеи})).scalar() if сделка is not None else 0
    if сделка is None:
        raise kiosk_core.ОшибкаПосылки(f"сделка № {номер} не найдена — отправьте как новую")
    if not совпало:
        raise kiosk_core.ОшибкаПосылки(
            f"IMEI телефона не совпадает со сделкой № {номер} — отправьте как новую")
    if сделка["status_id"] not in kiosk_core.ПРОДОЛЖАЕМЫЕ_СТАТУСЫ:
        raise kiosk_core.ОшибкаПосылки(
            f"сделка № {номер} уже выкуплена или в приёмке — это новая оценка, отправьте как новую")

    телефон = str((посылка.get("клиент") or {}).get("телефон") or "").strip()
    client_id = await _клиент_id(посылка) if телефон else сделка["user_client"]
    фото = [x for x in str(медиа["photos"] or "").split("||") if x]
    заново = сделка["status_id"] == kiosk_core.СТАТУС_ЗАКРЫТ
    статус = ((kiosk_core.СТАТУС_АВТО if сделка["price_grade_auto"] else kiosk_core.СТАТУС_АДМИН)
              if заново else сделка["status_id"])
    async with async_session_factory() as session:
        await session.execute(text(
            "UPDATE devices SET photo_phone = :p, video_phone = :v, user_client = :c, "
            "status_id = :s, comment_close = CASE WHEN :z THEN NULL ELSE comment_close END "
            "WHERE id = :i"),
            {"p": ("||".join(фото) or None), "v": str(медиа["video"] or "")[:200],
             "c": client_id, "s": статус, "z": заново, "i": номер})
        await session.execute(text(
            "UPDATE kiosk_media SET done = true, device_id = :d WHERE code = :c"),
            {"d": номер, "c": посылка["код"]})
        await session.commit()
    # Бот больше не спрашивает «клиент вернулся?» — он вернулся, и это видно по сделке.
    try:
        async with async_session_factory() as session:
            await session.execute(text(
                "INSERT INTO deal_followups (device_id, answer, answered_at) "
                "VALUES (:d, 'kiosk', now()) "
                "ON CONFLICT (device_id) DO UPDATE SET answer = 'kiosk', answered_at = now()"),
                {"d": номер})
            await session.commit()
    except Exception as exc:                                     # noqa: BLE001
        logging.getLogger(__name__).warning(
            "kiosk: сделка № %s продолжена, но отметку «вернулся» не записать: %s", номер, exc)
    имя = " ".join(x for x in (сделка.get("first_name"), сделка.get("last_name")) if x)
    return {"id": int(номер), "статус": статус, "цена": сделка["price_grade_auto"],
            "оценщик": имя or _имя(нажал), "точка": await _имя_точки(сделка["shop_id_grade"]),
            "оценщик_id": сделка["user_grade"], "причина_закрытия": None,
            "lang": сделка.get("lang") or "ru", "модель": сделка.get("model"),
            "память": сделка.get("ddr"), "причина": None, "продолжена": True,
            "открыта_заново": заново}


async def _вставить(посылка: dict, медиа, нажал=None) -> dict:
    """Клиент, сделка и IMEI — одной транзакцией, ровно теми колонками, что пишет бот."""
    client_id = await _клиент_id(посылка)

    # оценщик — тот, кто снимал видео; если строку завели без него, пусть будет нажавший
    оценщик_id = медиа["user_id"] or (нажал.id if нажал else None)
    shop_id = медиа["shop_id"]                 # у продавца своя точка, админ выбрал её в боте
    фото = [x for x in str(медиа["photos"] or "").split("||") if x]
    поля = kiosk_core.колонки(посылка)
    # Ручная диагностика сотрудника, тест с телефона клиента и неполнота проверки — в
    # состояние сделки и в комментарий оценщика. Найденная руками поломка снимает автоцену,
    # иначе диагностика осталась бы отчётом ни о чём.
    отметки = kiosk_core.отметки(посылка, медиа)
    поля = kiosk_core.применить_диагностику(поля, отметки, посылка)
    # Сумма, которую сотрудник назвал клиенту, — в свою колонку devices.price_client
    # (price_client_patch.py --column): карточка сделки показывает её отдельной строкой.
    # Пока колонки нет — в комментарий оценщика, как раньше. Автоцену считаем ниже: она
    # остаётся в price_grade_auto, и премию бот считает от неё.
    поля = kiosk_core.вписать_цену_клиенту(
        поля, посылка, kiosk_core.ответ_о_цене((медиа or {}).get("quote")),
        колонкой=await _есть_колонка("devices", "price_client"))
    # Номер модели — как у сделки, заведённой в боте: из её справочника по началу IMEI.
    # Нет в справочнике — остаётся то, что прислала касса (номер из базы IMEI) или пусто.
    поля["code_name"] = await _номер_модели(посылка) or поля.get("code_name")
    # Циклы батареи — новая колонка devices. Пока её не добавили, в сделку не кладём:
    # иначе вставка падала бы на всех точках из-за поля, без которого сделка обходилась.
    if not await _есть_колонка("devices", "akb_cycles"):
        поля.pop("akb_cycles", None)
    # Ссылка на чек — тоже новая колонка (check_url_patch.py --column), и правило то же.
    чек = kiosk_core.ссылка_чека(посылка)
    if чек and await _есть_колонка("devices", "check_url"):
        поля["check_url"] = чек
    # Клиент не сдал телефон, и касса назвала причину сама — сделка рождается закрытой с ней
    # (kiosk_core.текст_причины). Причины нет — спросит бот (`_спросить_причину`).
    причина_закрытия = (kiosk_core.текст_причины(kiosk_core.исход(посылка))
                        if kiosk_core.закрывают(посылка) else None)
    поля.update({
        # цену и статус ставим после вставки: автоцену считает сама Оценка по своему
        # прайсу (utils/google_price.py), ровно как в её собственном потоке
        "status_id": None,
        "price_grade_auto": None,
        "user_client": client_id,
        "user_grade": оценщик_id,
        "shop_id_grade": shop_id,
        "photo_phone": ("||".join(фото) or None),
        "video_phone": str(медиа["video"] or "")[:200],
        "active_user": 0,
        "comment_close": причина_закрытия,
    })
    sql = kiosk_core.sql_devices(поля)
    async with async_session_factory() as session:
        device_id = (await session.execute(text(sql), поля)).scalar()
        for imei, первый in kiosk_core.имейки(посылка):
            await session.execute(text(
                "INSERT INTO device_imeis (device_id, imei, verifi, first) "
                "VALUES (:d, :i, :v, :f)"),
                {"d": device_id, "i": imei, "v": bool(посылка.get("imei_проверен", True)),
                 "f": первый})
        await session.execute(text(
            "UPDATE kiosk_media SET done = true, device_id = :d WHERE code = :c"),
            {"d": device_id, "c": посылка["код"]})
        await session.commit()

    # Цену считаем ТОЛЬКО там, где автооценка вообще положена: б/у в нормальном состоянии,
    # не был в ремонте, и проверка полная. Остальным колонка остаётся пустой — иначе в
    # карточке запечатанного или ремонтного аппарата стояла бы цена из прайса, которой
    # клиенту никто не называл, и её легко принять за оценку.
    можно = kiosk_core.автоцена_положена({"phone_status": поля.get("phone_status")},
                                         отметки, посылка)
    цена = await _автоцена(device_id) if можно else None
    статус = kiosk_core.статус_id({"phone_status": поля.get("phone_status"),
                                   "price_grade_auto": цена}, отметки, посылка)
    if kiosk_core.закрывают(посылка):
        # Закрытую на кассе сделку в очередь администратора не кладём: оценивать её
        # некому и незачем. Статус ставим сразу: причина либо уже в comment_close (касса
        # назвала её сама), либо допишется, когда сотрудник выберет её кнопкой в боте.
        статус = kiosk_core.СТАТУС_ЗАКРЫТ
    # Почему автоцены нет — в карточку, рядом с ценой, которую оценщик сейчас назначит
    # руками. Без этой строки сделка молча уходила на ручную оценку, и причину нельзя было
    # узнать потом ни по базе, ни по журналу: за месяц так ушли 473 сделки.
    причина = kiosk_core.причина_без_автоцены(
        {"phone_status": поля.get("phone_status"), "model": поля.get("model"),
         "akb": поля.get("akb")}, отметки, посылка, цена)
    комментарий = kiosk_core.с_причиной(поля.get("comment_ocenka"), причина)
    async with async_session_factory() as session:
        if комментарий != str(поля.get("comment_ocenka") or "").strip():
            await session.execute(text(
                "UPDATE devices SET price_grade_auto = :p, status_id = :s, comment_ocenka = :k "
                "WHERE id = :i"),
                {"p": цена, "s": статус, "k": комментарий, "i": device_id})
        else:
            await session.execute(text(
                "UPDATE devices SET price_grade_auto = :p, status_id = :s WHERE id = :i"),
                {"p": цена, "s": статус, "i": device_id})
        await session.commit()

    оценщик = None
    if оценщик_id:
        async with async_session_factory() as session:
            оценщик = (await session.execute(text(
                "SELECT first_name, last_name, phone, lang FROM users WHERE id = :i"),
                {"i": оценщик_id})).mappings().first()
    имя = " ".join(x for x in ((оценщик or {}).get("first_name"),
                               (оценщик or {}).get("last_name")) if x)
    return {"id": int(device_id), "статус": статус, "цена": цена,
            "оценщик": имя or _имя(нажал), "точка": await _имя_точки(shop_id),
            "оценщик_id": оценщик_id, "причина_закрытия": причина_закрытия,
            "lang": (оценщик or {}).get("lang") or "ru",
            # Для сообщения тому, кто сделку увидит: без модели и причины оно бесполезно.
            "модель": поля.get("model"), "память": поля.get("ddr"), "причина": причина}


async def _номер_модели(посылка: dict):
    """Номер модели («A2890») по началу IMEI — из справочника самой Оценки, того же, по
    которому его получает сделка, заведённая в боте (imei_api: phone_tac → phone_codenames).

    Только чтение, и сделку оно не держит: справочник не ответил или такого начала в нём
    нет — возвращаем пусто, сделка создаётся без номера модели."""
    for начало in kiosk_core.начала_imei(посылка):
        try:
            async with async_session_factory() as session:
                номер = (await session.execute(text(
                    "SELECT c.code_name FROM phone_tac t "
                    "JOIN phone_codenames c ON c.id = t.code_name_id "
                    "WHERE t.tac = :t LIMIT 1"), {"t": начало})).scalar()
        except Exception as exc:                                 # noqa: BLE001
            logging.getLogger(__name__).warning("kiosk: справочник моделей не ответил: %s", exc)
            return None
        номер = str(номер or "").strip()[:kiosk_core.ПРЕДЕЛЫ["code_name"]]
        if номер:
            return номер
    return None


async def _автоцена(device_id: int):
    """Цена по прайсу Оценки — её же методом. Прайс недоступен → None, и сделка уходит
    администратору на ручную оценку, как и у неё."""
    try:
        from database.database import AsyncOrm
        from utils.google_price import get_price_for_device
        устройство = await AsyncOrm.get_device(device_id)
        return await get_price_for_device(устройство) if устройство else None
    except Exception as exc:                                     # noqa: BLE001 — цена не повод терять сделку
        logging.getLogger(__name__).warning("kiosk: автоцена не посчиталась: %s", exc)
        return None


async def _позвать_дальше(bot: Bot, медиа, сделка: dict) -> str:
    """Сделку создали — теперь её должен кто-то увидеть. → куда она ушла, словами.

    У бота после создания есть продолжение, без которого сделка повисает:

    * статус «Оценен» (чистый аппарат с автоценой) — карточка с кнопками «Выкуп» и
      «Закрыть» уходит оценщику в личку. В списках такой сделки нет вовсе, и без карточки
      довести её до выкупа некому.
    * статус «Ожидает оценку» — админам «❗Ждут оценку❗», сделка видна в «💸 Новая оценка».

    Кнопки `vikup_buy_*` ловит post_grade.py без фильтра по состоянию FSM, поэтому слать
    их можно и отсюда.
    """
    # импорты внутри функции: в utils.utils круговой импорт с keyboards
    from aiogram.types import InputMediaPhoto, InputMediaVideo
    from database.database import AsyncOrm
    from keyboards import keyboards
    from utils.utils import create_tex

    lang = сделка.get("lang") or "ru"
    if сделка["статус"] == kiosk_core.СТАТУС_АВТО and медиа["chat_id"]:
        группа = [InputMediaVideo(media=медиа["video"])]
        группа += [InputMediaPhoto(media=p)
                   for p in str(медиа["photos"] or "").split("||")[:9] if p]
        await bot.send_media_group(chat_id=медиа["chat_id"], media=группа)
        await bot.send_message(chat_id=медиа["chat_id"],
                               text=await create_tex(device_id=сделка["id"], lang=lang),
                               reply_markup=keyboards.user_vikup_kb(lang, сделка["id"]))
        return "карточка у оценщика в личке"

    # Автоцены нет — сделку должен оценить человек. До 02.12.2026 здесь уходило одно
    # «❗Ждут оценку❗» администраторам: без номера, без модели, без причины. А 24.11.2026
    # у всех трёх администраторов доставка стала отдавать «бот заблокирован
    # пользователем» — и сделки перестали доходить до кого-либо вообще. Сотруднику,
    # который стоит с телефоном клиента в руках, не приходило ничего даже тогда, когда
    # доставка работала: он не знал ни номера сделки, ни того, что оценку назначат руками.
    #
    # Поэтому: сначала пишем тому, кто сдавал медиа (его чат точно рабочий — он только что
    # писал боту сам), потом администраторам, и в оба сообщения кладём номер, модель и
    # причину. Если не дошло ни до кого — это ошибка в журнале, а не тишина.
    log = logging.getLogger(__name__)
    шапка = kiosk_core.строка_сделки(сделка)
    причина = str(сделка.get("причина") or "").strip()
    дошло = []
    if медиа["chat_id"]:
        текст = ("⏳ " + шапка + "\nАвтоцены нет"
                 + (f": {причина}" if причина else "")
                 + "\nОценку назначит администратор — сделка уже в списке «💸 Новая оценка».")
        if await _написать(bot, медиа["chat_id"], текст):
            дошло.append("сотруднику в личку")

    админы = await AsyncOrm.get_active_admin_chat_ids()
    текст_админу = ("❗Ждут оценку❗ " + шапка
                    + (f"\nБез автооценки: {причина}" if причина else ""))
    сколько = 0
    for кому in админы or []:
        сколько += 1 if await _написать(bot, getattr(кому, "chat_id", кому), текст_админу) else 0
    if сколько:
        дошло.append(f"администраторам ({сколько} из {len(админы or [])})")

    if not дошло:
        log.error("kiosk: сделку № %s не увидел никто — ни сотрудник, ни администраторы "
                  "(%s). Оценка повиснет, пока её не найдут в «💸 Новая оценка» руками",
                  сделка["id"], f"администраторов в базе: {len(админы or [])}")
        return "⚠️ НИКОМУ не доставлено — ждёт в «💸 Новая оценка»"
    return "ждёт оценки, сказали: " + ", ".join(дошло)


async def _написать(bot: Bot, chat_id, текст: str) -> bool:
    """Одно сообщение. → дошло ли. Телеграм отказал — пишем кому и почему, но не падаем.

    Отдельной функцией, потому что `send_admins_any` самой Оценки проглатывает отказ:
    у неё нет возврата, и «не дошло ни до кого» выглядело там как успех."""
    if not chat_id:
        return False
    log = logging.getLogger(__name__)
    try:
        await bot.send_message(chat_id=int(chat_id), text=текст)
        return True
    except Exception as exc:                                     # noqa: BLE001
        log.warning("kiosk: сообщение в чат %s не доставлено (%s: %s)",
                    chat_id, type(exc).__name__, exc)
        return False


# ---------------------------------------------------------------- наладка

@router_kiosk_media.message(F.text.regexp(r"^/kiosk_id(?:@\w+)?\b"))
async def номер_чата(message: Message):
    """Чтобы узнать chat_id рабочей группы для настроек киоска — иначе его негде взять."""
    await message.answer(f"chat_id: <code>{message.chat.id}</code>\n"
                         "Впишите его в кассе: Настройки → Программа на точках, ocenka_chat_id.")
