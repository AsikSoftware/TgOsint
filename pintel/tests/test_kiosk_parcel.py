# -*- coding: utf-8 -*-
"""Сделка из таблицы обмена: бот забирает посылку сам, без кнопки.

Зачем это проверять отдельно. Раньше сделку создавало нажатие кнопки под карточкой в
Telegram — за ним стоял человек, и он же видел отказ. Теперь её создаёт бот, по таблице,
молча: посылку туда кладёт наш сервер. Значит, ошибиться стало некому и некому заметить,
а цена ошибки прежняя — сделка на чужой телефон либо две сделки на один.

Обработчик лежит в `deploy/оценка_бот/` и ставится на сервер руками, рядом с кодом Оценки,
которого здесь нет. Поэтому `aiogram` и её базу подменяем: проверяется не Telegram, а
порядок работы с посылкой — взять ровно один раз, не потерять причину отказа, сказать
сотруднику номер сделки.
"""
import asyncio
import importlib.util
import os
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ФАЙЛ = os.path.join(HERE, "..", "deploy", "оценка_бот", "kiosk_media.py")


class Пустышка:
    """Любой вызов и любое обращение возвращают её же: так выглядит `F` из aiogram."""

    def __call__(self, *a, **k):
        return self

    def __getattr__(self, _):
        return self

    def __or__(self, _):
        return self


def _фальшивый_aiogram(monkeypatch):
    """Ровно столько aiogram, сколько нужно, чтобы модуль обработчика импортировался."""
    пусто = Пустышка()

    class Router:
        def __init__(self, *a, **k):
            pass

        def message(self, *a, **k):
            return lambda f: f

        def callback_query(self, *a, **k):
            return lambda f: f

        def startup(self, *a, **k):
            return lambda f: f

        def include_router(self, *a, **k):   # kiosk_media включает роутер kiosk_followup
            pass

    aiogram = types.ModuleType("aiogram")
    aiogram.Bot, aiogram.Router, aiogram.F = type("Bot", (), {}), Router, пусто
    for имя, модуль in {
        "aiogram": aiogram,
        "aiogram.fsm": types.ModuleType("aiogram.fsm"),
        "aiogram.fsm.context": types.ModuleType("aiogram.fsm.context"),
        "aiogram.fsm.state": types.ModuleType("aiogram.fsm.state"),
        "aiogram.types": types.ModuleType("aiogram.types"),
        "aiogram.utils": types.ModuleType("aiogram.utils"),
        "aiogram.utils.keyboard": types.ModuleType("aiogram.utils.keyboard"),
    }.items():
        monkeypatch.setitem(sys.modules, имя, модуль)
    sys.modules["aiogram.fsm.context"].FSMContext = type("FSMContext", (), {})
    sys.modules["aiogram.fsm.state"].State = lambda *a, **k: None
    sys.modules["aiogram.fsm.state"].StatesGroup = type("StatesGroup", (), {})
    for имя in ("CallbackQuery", "Message"):
        setattr(sys.modules["aiogram.types"], имя, type(имя, (), {}))
    sys.modules["aiogram.utils.keyboard"].InlineKeyboardBuilder = type(
        "InlineKeyboardBuilder", (), {})


class Сессия:
    """Подменная сессия: помнит запросы и отдаёт заготовленные ответы."""

    def __init__(self, журнал, ответы):
        self.журнал, self.ответы = журнал, ответы

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def begin(self):
        return self                       # `async with session.begin()` — тот же объект

    async def execute(self, запрос, параметры=None):
        текст = " ".join(str(запрос).split())
        self.журнал.append((текст, dict(параметры or {})))
        ответ = self.ответы(текст, параметры or {})
        return types.SimpleNamespace(scalar=lambda: ответ,
                                     mappings=lambda: types.SimpleNamespace(first=lambda: ответ))

    async def commit(self):
        pass


@pytest.fixture
def бот_модуль(monkeypatch):
    """Модуль обработчика с подменёнными aiogram и базой."""
    _фальшивый_aiogram(monkeypatch)
    engine = types.ModuleType("database.engine")
    database = types.ModuleType("database")
    database.engine = engine
    monkeypatch.setitem(sys.modules, "database", database)
    monkeypatch.setitem(sys.modules, "database.engine", engine)
    engine.async_session_factory = lambda: Сессия([], lambda *a: None)

    # `kiosk_core` лежит рядом с обработчиком — на сервере они соседи в handlers/
    monkeypatch.syspath_prepend(os.path.dirname(ФАЙЛ))
    spec = importlib.util.spec_from_file_location("kiosk_media_под_тестом", ФАЙЛ)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class ФейкБот:
    def __init__(self):
        self.письма = []

    async def send_message(self, chat_id=None, text=None, **k):
        self.письма.append((chat_id, text))


# как у живой кассы: цвет и ошибка Panic full в сделке есть, иначе обработчик её не откроет
ПОСЫЛКА = ('{"версия": 1, "код": "ABCD12", "сделка": {"model": "iPhone 14 Pro", "color": "BLACK",'
           ' "akb_exact": 86, "phone_status": "Не был в ремонте", "panic_full": false}}')
СТРОКА = {"code": "ABCD12", "chat_id": 777, "user_id": 5, "shop_id": 14, "device_id": None,
          "photos": "f1||f2||f3||f4", "video": "v1", "checks": None}


def _подменить(м, monkeypatch, *, взято=ПОСЫЛКА, сделка=None, падать=None):
    """Посылка лежит, строка обмена такая-то, а создание сделки — заготовлено."""
    беды, созданы = [], []

    async def взять(код):
        return взято

    async def строка(код):
        return dict(СТРОКА)

    async def беда(код, почему):
        беды.append((код, почему))

    async def создать(bot, код, посылка, стр, нажал=None):
        созданы.append(код)
        if падать is not None:
            raise падать
        return (сделка or {"id": 7311, "цена": 185000, "оценщик": "Асылбек",
                           "точка": "16/38 Pintel"}), "карточка у оценщика в личке"

    monkeypatch.setattr(м, "_взять", взять)
    monkeypatch.setattr(м, "_строка", строка)
    monkeypatch.setattr(м, "_сказать_о_беде", беда)
    monkeypatch.setattr(м, "_создать", создать)
    return беды, созданы


def test_the_parcel_becomes_a_deal_and_the_employee_is_told(бот_модуль, monkeypatch):
    """Посылка превращается в сделку, а сотрудник узнаёт её номер.

    Сообщение идёт в тот чат, из которого пришли фото и видео: сотрудник только что им
    пользовался, значит оно дойдёт. Рабочей группы у бота может не быть вовсе — именно на
    ней всё и встало в прошлый раз («bot was blocked by the user»)."""
    беды, созданы = _подменить(бот_модуль, monkeypatch)
    бот = ФейкБот()
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))
    assert созданы == ["ABCD12"] and беды == []
    чат, текст = бот.письма[0]
    assert чат == 777 and "7311" in текст and "185 000" in текст


def test_a_parcel_taken_by_someone_else_is_not_taken_twice(бот_модуль, monkeypatch):
    """Пустой ответ на «забрать» значит, что посылку уже взяли, — и сделки больше нет.

    Замок один и тот же UPDATE: второй заход по тому же коду ничего не находит. Две
    сделки на один телефон дороже, чем потерянная посылка: потерянную отправят заново."""
    беды, созданы = _подменить(бот_модуль, monkeypatch, взято=None)
    asyncio.run(бот_модуль._обработать_посылку(ФейкБот(), "ABCD12"))
    assert созданы == [] and беды == []


def test_why_the_deal_failed_is_written_down_where_the_point_can_see_it(бот_модуль, monkeypatch):
    """Сделка не создалась — причина ложится в строку обмена, и касса показывает её.

    Иначе на экране остаётся «отправлено», сотрудник ждёт номера, а номера не будет."""
    беды, _ = _подменить(бот_модуль, monkeypatch,
                         падать=бот_модуль.kiosk_core.ОшибкаПосылки("в посылке нет кода"))
    asyncio.run(бот_модуль._обработать_посылку(ФейкБот(), "ABCD12"))
    assert беды == [("ABCD12", "в посылке нет кода")]

    # и любая другая поломка тоже: молча терять сделку нельзя
    беды, _ = _подменить(бот_модуль, monkeypatch, падать=RuntimeError("база отвалилась"))
    asyncio.run(бот_модуль._обработать_посылку(ФейкБот(), "ABCD12"))
    assert беды and "база отвалилась" in беды[0][1]


def test_the_deal_is_still_made_when_the_employee_cannot_be_reached(бот_модуль, monkeypatch):
    """Сообщение сотруднику не ушло — сделка всё равно создана и остаётся в Оценке.

    Карточка оценщику уходит отдельно (`_позвать_дальше`), и падение на последнем шаге не
    должно выглядеть как несозданная сделка: иначе её отправят второй раз."""
    беды, созданы = _подменить(бот_модуль, monkeypatch)

    class Немой(ФейкБот):
        async def send_message(self, **k):
            raise RuntimeError("Forbidden: bot was blocked by the user")

    asyncio.run(бот_модуль._обработать_посылку(Немой(), "ABCD12"))
    assert созданы == ["ABCD12"] and беды == []


def test_the_parcel_is_locked_read_and_only_then_cleared(бот_модуль, monkeypatch):
    """«Забрать себе» — запереть строку, прочитать посылку и очистить её в той же транзакции.

    Одним `UPDATE … RETURNING parcel` это не делается, хотя и просится: Postgres отдаёт в
    RETURNING **новое** значение, то есть уже очищенное. Ровно так и было написано
    сначала — на тестовом контуре посылки исчезали, сделки не появлялись, а в журнале
    было пусто. Поэтому здесь проверяется сам порядок: сначала чтение под замком, потом
    очистка.
    """
    журнал = []
    monkeypatch.setattr(бот_модуль, "async_session_factory",
                        lambda: Сессия(журнал, lambda т, п: ПОСЫЛКА if т.startswith("SELECT") else None))
    assert asyncio.run(бот_модуль._взять("ABCD12")) == ПОСЫЛКА
    читаем, чистим = журнал[0][0], журнал[1][0]
    assert читаем.startswith("SELECT parcel FROM kiosk_media") and читаем.endswith("FOR UPDATE")
    assert "parcel IS NOT NULL" in читаем and "device_id IS NULL" in читаем
    assert чистим.startswith("UPDATE kiosk_media SET parcel = NULL")
    assert "parcel_error = NULL" in чистим, "старая ошибка не должна пережить новую посылку"

    # посылки нет — и чистить нечего: лишний UPDATE затёр бы чужую ошибку
    журнал.clear()
    monkeypatch.setattr(бот_модуль, "async_session_factory",
                        lambda: Сессия(журнал, lambda т, п: None))
    assert asyncio.run(бот_модуль._взять("ABCD12")) is None
    assert len(журнал) == 1


# ---------------------------------------------------------------- порядок с 12.11.2026:
# привязка в начале, цена до сделки, медиа — после «Отправить на оценку»

ПОЛНАЯ = {
    "версия": 1, "код": "ABCD12", "shop_id": 14, "точка": "16/38 Pintel",
    "клиент": {"имя": "Арман", "телефон": "+77051234567"}, "imei": ["356789012345678"],
    # цвет и ошибка Panic full есть у живой кассы всегда: без них обработчик сделку не
    # откроет (решение владельца 17.11.2026, pintel_core/analysis/обязательное.py)
    "сделка": {"model": "iPhone 13", "ddr": 128, "akb": "75-79", "akb_exact": 75,
               "akb_cycles": 1810, "sim": "Стандарт", "phone_status": "Не был в ремонте",
               "color": "BLACK", "panic_full": False},
    "ручная_диагностика": {"keys": True, "vibro": True, "sim": True, "glue": True,
                           "wifi": True, "charge": True, "apple": True, "body": True},
    "тест_телефона": {"sensor": "ok", "multitouch": "ok", "screen": "ok", "speaker": "ok",
                      "mic": "ok", "camera_back": "ok", "camera_front": "ok"},
}


def _полная(м, **замены):
    """Посылка, которой для сделки не хватает только медиа. Ключи ручной диагностики берём у
    самого обработчика: список пунктов живёт в kiosk_core и может меняться."""
    п = __import__("copy").deepcopy(ПОЛНАЯ)
    п["ручная_диагностика"] = {k: True for k in м.kiosk_core.КЛЮЧИ}
    п.update(замены)
    return п


def _без_медиа(м, monkeypatch, посылка, **строка_замены):
    """Строка обмена: сотрудник привязан, посылка лежит, фото и видео ещё не присылали."""
    import json as _json
    строка = {"code": "ABCD12", "chat_id": 777, "user_id": 5, "shop_id": 14, "device_id": None,
              "photos": None, "video": None, "checks": None, "media_asked": None, "quote": None,
              "parcel": _json.dumps(посылка, ensure_ascii=False)}
    строка.update(строка_замены)
    взяли, беды, созданы = [], [], []

    async def _строка(код):
        return dict(строка)

    async def _взять(код):
        взяли.append(код)
        return строка["parcel"]

    async def _беда(код, почему):
        беды.append(почему)

    async def _создать(bot, код, п, стр, нажал=None):
        созданы.append(код)
        return {"id": 7311, "цена": 185000, "оценщик": "Асылбек", "точка": "16/38"}, "карточка в личке"

    async def _магазины():
        return [{"id": 14, "shop_name": "16/38 Pintel"}]

    monkeypatch.setattr(м, "_строка", _строка)
    monkeypatch.setattr(м, "_взять", _взять)
    monkeypatch.setattr(м, "_сказать_о_беде", _беда)
    monkeypatch.setattr(м, "_создать", _создать)
    monkeypatch.setattr(м, "_магазины", _магазины)
    м._уже_просили.clear()
    м._пробовали.clear()
    return строка, взяли, беды, созданы


def test_a_parcel_sent_before_the_media_asks_the_linked_employee_and_waits(бот_модуль, monkeypatch):
    """Касса отправляет сделку ДО медиа. Бот сам пишет привязанному сотруднику и ждёт:
    посылку не трогает, отказа не пишет, второй раз не просит."""
    строка, взяли, беды, созданы = _без_медиа(бот_модуль, monkeypatch, _полная(бот_модуль))
    бот = ФейкБот()
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))      # следующий круг опроса
    assert [ч for ч, _ in бот.письма] == [777], бот.письма
    текст = бот.письма[0][1]
    assert "iPhone 13 128 ГБ" in текст and "*#06#" in текст and "видео" in текст
    assert not взяли and not беды and not созданы


def test_the_price_already_named_to_the_point_is_repeated_in_the_media_request(бот_модуль, monkeypatch):
    """Цену сотрудник уже видел на кассе — в чате она та же, а не «без автоцены»."""
    _без_медиа(бот_модуль, monkeypatch, _полная(бот_модуль),
               quote='{"цена": 185000, "почему": "", "запрос": "q1"}')
    бот = ФейкБот()
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))
    assert "185 000 ₸" in бот.письма[0][1]


def test_the_deal_is_made_at_once_when_the_media_is_already_there(бот_модуль, monkeypatch):
    """Старый порядок жив: точка со старой сборкой шлёт посылку после медиа — ждать нечего."""
    строка, взяли, беды, созданы = _без_медиа(бот_модуль, monkeypatch, _полная(бот_модуль),
                                              photos="f1||f2||f3||f4", video="v1")
    бот = ФейкБот()
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))
    assert взяли == ["ABCD12"] and созданы == ["ABCD12"] and not беды
    assert "Сделка № 7311" in бот.письма[-1][1]


def test_a_broken_parcel_is_refused_at_once_not_parked_behind_a_media_request(бот_модуль, monkeypatch):
    """Нет модели — это не «ждём фото»: сотрудник прислал бы медиа, а сделки всё равно бы
    не было. Такая посылка идёт обычным путём и получает отказ со словами."""
    плохая = _полная(бот_модуль)
    плохая["сделка"].pop("model")
    строка, взяли, беды, созданы = _без_медиа(бот_модуль, monkeypatch, плохая)
    бот = ФейкБот()
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))
    assert взяли == ["ABCD12"]                       # не оставлена ждать
    assert not any("Пришлите" in т for _, т in бот.письма)


def test_an_unreachable_employee_is_named_on_the_point_screen_and_asked_again_later(бот_модуль, monkeypatch):
    """Бот не смог написать (его заблокировали) — касса обязана это показать, а не молча
    ждать медиа, которых никто не попросил."""
    строка, взяли, беды, созданы = _без_медиа(бот_модуль, monkeypatch, _полная(бот_модуль))

    class Глухой(ФейкБот):
        async def send_message(self, **k):
            raise RuntimeError("Forbidden: bot was blocked by the user")

    asyncio.run(бот_модуль._обработать_посылку(Глухой(), "ABCD12"))
    assert беды and "не смог написать" in беды[0]
    assert "ABCD12" not in бот_модуль._уже_просили   # попробуем ещё раз, когда разблокируют


def _прайс(monkeypatch, цена):
    """Подменный utils.google_price: прайс Оценки сюда не привезти."""
    увидел = []

    async def get_price_for_device(устройство):
        увидел.append(устройство)
        return цена

    utils = types.ModuleType("utils")
    gp = types.ModuleType("utils.google_price")
    gp.get_price_for_device = get_price_for_device
    utils.google_price = gp
    monkeypatch.setitem(sys.modules, "utils", utils)
    monkeypatch.setitem(sys.modules, "utils.google_price", gp)
    return увидел


def test_the_price_before_the_deal_is_counted_from_the_same_fields_as_the_deal(бот_модуль, monkeypatch):
    """Цена на экране кассы и в карточке сделки — одно число: прайсу уходят те же поля."""
    увидел = _прайс(monkeypatch, 185000)

    async def _магазины():
        return [{"id": 14}]
    monkeypatch.setattr(бот_модуль, "_магазины", _магазины)
    ответ = asyncio.run(бот_модуль._оценить(_полная(бот_модуль), {"shop_id": 3}))
    assert ответ == {"цена": 185000, "почему": ""}
    у = увидел[0]
    assert (у.producer, у.model, у.ddr, у.akb, у.akb_exact, у.shop_id_grade) == \
        ("Apple", "iPhone 13", 128, "75-79", 75, 14)       # точка — из посылки, а не сотрудника


def test_no_tray_is_priced_by_the_esim_row_before_the_deal_too(бот_модуль, monkeypatch):
    увидел = _прайс(monkeypatch, 170000)

    async def _магазины():
        return [{"id": 14}]
    monkeypatch.setattr(бот_модуль, "_магазины", _магазины)
    п = _полная(бот_модуль)
    п["сделка"]["sim"] = "E-sim"
    asyncio.run(бот_модуль._оценить(п, {"shop_id": 14}))
    assert увидел[0].model == "iPhone 13 (Esim)"


def test_no_auto_price_is_explained_in_words_and_the_price_list_is_not_even_asked(бот_модуль, monkeypatch):
    """Поломка, найденная руками, снимает автоцену — и касса должна знать почему."""
    увидел = _прайс(monkeypatch, 185000)

    async def _магазины():
        return [{"id": 14}]
    monkeypatch.setattr(бот_модуль, "_магазины", _магазины)
    п = _полная(бот_модуль)
    первый = бот_модуль.kiosk_core.КЛЮЧИ[0]
    п["ручная_диагностика"][первый] = False
    ответ = asyncio.run(бот_модуль._оценить(п, {"shop_id": 14}))
    assert ответ["цена"] is None and "проверка руками нашла" in ответ["почему"]
    assert not увидел

    ремонт = _полная(бот_модуль, переклассификация="кабель: экран меняли")
    ремонт["сделка"]["phone_status"] = "Ранее был в ремонте"
    ответ = asyncio.run(бот_модуль._оценить(ремонт, {"shop_id": 14}))
    assert ответ["цена"] is None and "был в ремонте" in ответ["почему"] and "экран меняли" in ответ["почему"]


def test_a_price_request_is_answered_where_the_point_reads_it(бот_модуль, monkeypatch):
    """Запрос цены забирается один раз, ответ ложится в `quote` вместе с меткой запроса."""
    import json as _json
    _прайс(monkeypatch, 185000)
    журнал = []
    запрос = _json.dumps(dict(_полная(бот_модуль), запрос_цены="q-42"), ensure_ascii=False)

    def ответы(текст, параметры):
        if текст.startswith("SELECT quote_request"):
            return запрос
        return None
    monkeypatch.setattr(бот_модуль, "async_session_factory", lambda: Сессия(журнал, ответы))

    async def _строка(код):
        return {"code": код, "shop_id": 14, "checks": None}

    async def _магазины():
        return [{"id": 14}]
    monkeypatch.setattr(бот_модуль, "_строка", _строка)
    monkeypatch.setattr(бот_модуль, "_магазины", _магазины)
    бот = ФейкБот()
    asyncio.run(бот_модуль._посчитать_цену(бот, "ABCD12"))
    тексты = [т for т, _ in журнал]
    assert any("FOR UPDATE" in т for т in тексты)
    assert any(т.startswith("UPDATE kiosk_media SET quote_request = NULL") for т in тексты)
    записано = [п for т, п in журнал if т.startswith("UPDATE kiosk_media SET quote = ")]
    assert записано and _json.loads(записано[0]["q"]) == {"цена": 185000, "почему": "", "запрос": "q-42"}
    assert бот.письма == [], "касса прежней сборки сумму не ждёт — сотрудника не спрашиваем"


def _запрос_цены(бот_модуль, monkeypatch, журнал, *, строка, цена=185000, **в_посылке):
    """Касса спросила цену: запрос лежит в таблице обмена, прайс отвечает `цена`."""
    import json as _json
    _прайс(monkeypatch, цена)
    запрос = _json.dumps(dict(_полная(бот_модуль), запрос_цены="q-42", **в_посылке),
                         ensure_ascii=False)
    monkeypatch.setattr(бот_модуль, "async_session_factory", lambda: Сессия(
        журнал, lambda текст, п: запрос if текст.startswith("SELECT quote_request") else None))

    async def _строка(код):
        return dict(строка, code=код)

    async def _магазины():
        return [{"id": 14}]
    monkeypatch.setattr(бот_модуль, "_строка", _строка)
    monkeypatch.setattr(бот_модуль, "_магазины", _магазины)

    def записано():
        return [_json.loads(п["q"]) for т, п in журнал if т.startswith("UPDATE kiosk_media SET quote = ")]
    return записано


def test_the_price_goes_to_the_employee_as_a_hint_and_the_point_waits_for_his_sum(бот_модуль, monkeypatch):
    """Новая касса цену из прайса клиенту не показывает. Бот шлёт её подсказкой привязанному
    сотруднику и спрашивает сумму; кассе отвечает «жду сумму» — и та просит подождать."""
    class Бот(ФейкБот):
        async def send_message(self, chat_id=None, text=None, **k):
            await super().send_message(chat_id=chat_id, text=text)
            return types.SimpleNamespace(message_id=5512)

    журнал, бот = [], Бот()
    записано = _запрос_цены(бот_модуль, monkeypatch, журнал, сумму_назовёт_сотрудник=True,
                            строка={"shop_id": 14, "checks": None, "chat_id": 777})
    asyncio.run(бот_модуль._посчитать_цену(бот, "ABCD12"))
    assert len(бот.письма) == 1 and бот.письма[0][0] == 777
    assert "185 000 ₸" in бот.письма[0][1] and "Какую сумму показать клиенту" in бот.письма[0][1]
    assert записано() == [{"цена": 185000, "почему": "", "запрос": "q-42", "ждём_сумму": True,
                           "вопрос": 5512}]

    # автоцены нет — спрашивать не о чем: сделку оценит человек
    журнал, бот = [], Бот()
    записано = _запрос_цены(бот_модуль, monkeypatch, журнал, цена=None, сумму_назовёт_сотрудник=True,
                            строка={"shop_id": 14, "checks": None, "chat_id": 777})
    asyncio.run(бот_модуль._посчитать_цену(бот, "ABCD12"))
    assert бот.письма == [] and записано()[0]["цена"] is None and "ждём_сумму" not in записано()[0]

    # бот не смог написать сотруднику — касса узнаёт причину, а не ждёт молча
    class Глухой(ФейкБот):
        async def send_message(self, **k):
            raise RuntimeError("Forbidden: bot was blocked by the user")

    журнал = []
    записано = _запрос_цены(бот_модуль, monkeypatch, журнал, сумму_назовёт_сотрудник=True,
                            строка={"shop_id": 14, "checks": None, "chat_id": 777})
    asyncio.run(бот_модуль._посчитать_цену(Глухой(), "ABCD12"))
    ответ = записано()[0]
    assert ответ["ждём_сумму"] is True and "не смог написать" in ответ["беда"]
    assert "blocked" not in ответ["беда"], "в ответ кассе — причина по-человечески, не текст Telegram"


class Письмо:
    """Сообщение сотрудника боту: текст, чат и то, на что он ответил."""

    def __init__(self, текст, chat_id=777, на=None):
        self.text, self.ответы = текст, []
        self.chat = types.SimpleNamespace(id=chat_id)
        self.reply_to_message = types.SimpleNamespace(message_id=на) if на else None

    async def answer(self, текст, **k):
        self.ответы.append(текст)


class Состояние:
    def __init__(self, имя=None):
        self.имя = имя

    async def get_state(self):
        return self.имя

    async def clear(self):
        self.имя = None


def test_the_employee_answers_with_a_number_and_it_becomes_the_sum_for_the_client(бот_модуль, monkeypatch):
    """Ответ сотрудника — сообщение из одних цифр. Его ловим по базе, а не по памяти бота:
    есть сделка с вопросом о сумме — число наше. Посреди другого дела в боте (там тоже
    спрашивают цифры) — не наше, кроме ответа именно на сообщение с вопросом."""
    import json as _json
    ждёт = {"цена": 185000, "почему": "", "запрос": "q-42", "ждём_сумму": True, "вопрос": 5512}
    журнал, хранится = [], {"quote": _json.dumps(ждёт, ensure_ascii=False)}

    def ответы(текст, п):
        if текст.startswith("SELECT code, quote FROM kiosk_media WHERE chat_id"):
            return {"code": "ABCD12", "quote": хранится["quote"]} if п["ch"] == 777 else None
        if текст.startswith("SELECT quote FROM kiosk_media WHERE code"):
            return хранится["quote"]
        if текст.startswith("UPDATE kiosk_media SET quote = "):
            хранится["quote"] = п["q"]
        return None
    monkeypatch.setattr(бот_модуль, "async_session_factory", lambda: Сессия(журнал, ответы))
    фильтр, принять = бот_модуль._сумма_без_состояния, бот_модуль.принять_сумму

    def спросить(письмо, состояние=None):
        return asyncio.run(фильтр(письмо, Состояние(состояние)))

    # не цифры, чужой чат, другое дело в боте — мимо; запрос к базе на слова не тратим
    assert спросить(Письмо("привет")) is False and журнал == []
    assert спросить(Письмо("170000", chat_id=999)) is False
    assert спросить(Письмо("170000"), "VikupState:price_buy") is False
    # ответ на сам вопрос — наш, чем бы сотрудник ни был занят
    assert спросить(Письмо("170000", на=5512), "VikupState:price_buy")["ksum_code"] == "ABCD12"
    наше = спросить(Письмо("170 000"))
    assert наше == {"ksum_code": "ABCD12", "ksum_quote": ждёт}

    # опечатку не принимаем и снова называем подсказку
    мало = Письмо("170")
    asyncio.run(принять(мало, **наше))
    assert "слишком мало" in мало.ответы[0] and "185 000 ₸" in мало.ответы[0]
    assert _json.loads(хранится["quote"]) == ждёт, "в ответ кассе ничего не записано"

    да = Письмо("170 000 тг")
    asyncio.run(принять(да, **наше))
    assert "170 000 ₸" in да.ответы[0] and "ниже автоцены на 15 000 ₸" in да.ответы[0]
    стало = _json.loads(хранится["quote"])
    assert стало == {"цена": 185000, "почему": "", "запрос": "q-42", "вопрос": 5512, "сумма": 170000}

    # передумал до отправки — сумму можно назвать другую
    ещё = спросить(Письмо("165000"))
    assert ещё and ещё["ksum_quote"]["сумма"] == 170000
    asyncio.run(принять(Письмо("165000"), **ещё))
    assert _json.loads(хранится["quote"])["сумма"] == 165000

    # касса уже пересчитывает цену (ответ стёрт) — записать некуда, так и говорим
    хранится["quote"] = None
    поздно = Письмо("160000")
    asyncio.run(принять(поздно, **ещё))
    assert "записать некуда" in поздно.ответы[0]


def _с_именами_состояний(бот_модуль, monkeypatch):
    """В подменном aiogram у состояний нет имён. Здесь они как настоящие, и у бота есть
    диспетчер с хранилищем, которое помнит, что в него ставили."""
    for имя in ("приём", "сумма"):
        monkeypatch.setattr(бот_модуль.KioskMediaState, имя,
                            types.SimpleNamespace(state=f"KioskMediaState:{имя}"), raising=False)
    base = types.ModuleType("aiogram.fsm.storage.base")
    base.StorageKey = lambda **k: (k["bot_id"], k["chat_id"], k["user_id"])
    monkeypatch.setitem(sys.modules, "aiogram.fsm.storage", types.ModuleType("aiogram.fsm.storage"))
    monkeypatch.setitem(sys.modules, "aiogram.fsm.storage.base", base)
    поставлено = []

    class Хранилище:
        async def set_state(self, key=None, state=None):
            поставлено.append((key, getattr(state, "state", state)))

        async def update_data(self, key=None, data=None):
            pass
    monkeypatch.setattr(бот_модуль, "_диспетчер", types.SimpleNamespace(storage=Хранилище()))
    return поставлено


def test_asking_for_the_sum_makes_the_next_number_the_sum_without_start(бот_модуль, monkeypatch):
    """Главное меню бота оставляет диалог сотрудника в своём состоянии после любой кнопки
    («Открытые оценки», «Выкуп») и не снимает его. Раньше число в ответ на вопрос о сумме в
    таком диалоге уходило мимо — сумма проходила только после /start. Теперь бот, задав
    вопрос, сам переводит диалог в «ждём сумму» — как он уже делает с фото и видео."""
    import json as _json
    поставлено = _с_именами_состояний(бот_модуль, monkeypatch)

    class Бот(ФейкБот):
        id = 42

        async def send_message(self, chat_id=None, text=None, **k):
            await super().send_message(chat_id=chat_id, text=text)
            return types.SimpleNamespace(message_id=5512)

    журнал = []
    _запрос_цены(бот_модуль, monkeypatch, журнал, сумму_назовёт_сотрудник=True,
                 строка={"shop_id": 14, "checks": None, "chat_id": 777})
    asyncio.run(бот_модуль._посчитать_цену(Бот(), "ABCD12"))
    assert поставлено == [((42, 777, 777), "KioskMediaState:сумма")], поставлено

    # автоцены нет или касса прежней сборки — вопроса нет, и диалог сотрудника не трогаем
    поставлено.clear()
    _запрос_цены(бот_модуль, monkeypatch, [], строка={"shop_id": 14, "checks": None, "chat_id": 777})
    asyncio.run(бот_модуль._посчитать_цену(Бот(), "ABCD12"))
    assert поставлено == []

    ждёт = {"цена": 185000, "почему": "", "запрос": "q-42", "ждём_сумму": True, "вопрос": 5512}
    хранится = {"quote": _json.dumps(ждёт, ensure_ascii=False)}

    def ответы(текст, п):
        if текст.startswith("SELECT code, quote FROM kiosk_media WHERE chat_id"):
            return {"code": "ABCD12", "quote": хранится["quote"]} if хранится["quote"] else None
        return None
    monkeypatch.setattr(бот_модуль, "async_session_factory", lambda: Сессия([], ответы))
    фильтр = бот_модуль._сумма_без_состояния

    # диалог ждёт сумму — число наше, без /start
    assert asyncio.run(фильтр(Письмо("170000"), Состояние("KioskMediaState:сумма")))["ksum_code"] == "ABCD12"
    # после вопроса сотрудник ушёл в другое дело (нажал кнопку меню) — число не наше…
    assert asyncio.run(фильтр(Письмо("170000"), Состояние("OcenkaState:open"))) is False
    # …кроме ответа на сам вопрос
    assert asyncio.run(фильтр(Письмо("170000", на=5512), Состояние("OcenkaState:open")))

    # суммы уже никто не ждёт, а диалог всё «ждёт сумму» — снимаем своё состояние, чужое не трогаем
    хранится["quote"] = None
    своё, чужое = Состояние("KioskMediaState:сумма"), Состояние("OcenkaState:open")
    assert asyncio.run(фильтр(Письмо("170000"), своё)) is False and своё.имя is None
    assert asyncio.run(фильтр(Письмо("170000"), чужое)) is False and чужое.имя == "OcenkaState:open"


def test_media_sent_while_the_dialog_still_waits_for_the_sum_is_taken(бот_модуль, monkeypatch):
    """Перевести диалог из «ждём сумму» в приём медиа могло не выйти. Присланное фото всё
    равно наше: по базе видно, что медиа у этого сотрудника просили. А вот в чужом диалоге
    фото не трогаем, как и раньше."""
    _с_именами_состояний(бот_модуль, monkeypatch)

    async def ждёт(chat_id):
        return "ABCD12"
    monkeypatch.setattr(бот_модуль, "_код_ждущий_медиа", ждёт)
    фильтр = бот_модуль._ждём_медиа_без_состояния
    assert asyncio.run(фильтр(Письмо(""), Состояние(None))) == {"kmedia_code": "ABCD12"}
    assert asyncio.run(фильтр(Письмо(""), Состояние("KioskMediaState:сумма"))) == {"kmedia_code": "ABCD12"}
    assert asyncio.run(фильтр(Письмо(""), Состояние("OcenkaState:video"))) is False


def test_cycles_are_left_out_of_the_deal_until_the_column_exists(бот_модуль, monkeypatch):
    """Колонку devices.akb_cycles добавляют отдельно. Пока её нет, вставка сделки не должна
    падать на всех точках из-за поля, без которого сделка обходилась."""
    ядро = бот_модуль.kiosk_core
    поля = ядро.колонки(_полная(бот_модуль))
    assert поля["akb_cycles"] == 1810 and "akb_cycles" in ядро.sql_devices(поля)
    monkeypatch.setattr(бот_модуль, "async_session_factory",
                        lambda: Сессия([], lambda т, п: None))          # колонки нет
    бот_модуль._колонки.clear()
    assert asyncio.run(бот_модуль._есть_колонка("devices", "akb_cycles")) is False
    monkeypatch.setattr(бот_модуль, "async_session_factory",
                        lambda: Сессия([], lambda т, п: 1))             # добавили на ходу
    assert asyncio.run(бот_модуль._есть_колонка("devices", "akb_cycles")) is True
    мусор = _полная(бот_модуль)
    мусор["сделка"]["akb_cycles"] = -5
    assert ядро.колонки(мусор)["akb_cycles"] is None


# ---------------------------------------------------------------- режим обновления МойСклада

def _мс_обстановка(бот_модуль, monkeypatch, *, строка, ответ=None, падает=None):
    """Запрос режима обновления лежит в таблице обмена; `utils.ms_card_update` подменён."""
    import json as _json
    журнал, вызовы = [], []
    просьба = {"версия": 1, "код": "ABCD12", "запрос_цены": "m-7", "точка": "16/38 Pintel",
               "imei": ["356789012345678"], "мойсклад": {"что": "найти"}, "поля": {"akb_exact": 88}}
    сырое = {"текст": _json.dumps(просьба, ensure_ascii=False)}
    monkeypatch.setattr(бот_модуль, "async_session_factory", lambda: Сессия(
        журнал, lambda текст, п: сырое["текст"] if текст.startswith("SELECT quote_request") else None))

    async def _строка(код):
        return dict(строка, code=код) if строка is not None else None
    monkeypatch.setattr(бот_модуль, "_строка", _строка)

    def обновить(посылка):
        вызовы.append(посылка)
        if падает:
            raise падает
        return ответ
    utils = types.ModuleType("utils")
    utils.ms_card_update = types.SimpleNamespace(обновить=обновить)
    monkeypatch.setitem(sys.modules, "utils", utils)
    monkeypatch.setitem(sys.modules, "utils.ms_card_update", utils.ms_card_update)

    def записано():
        return [_json.loads(п["q"]) for т, п in журнал if т.startswith("UPDATE kiosk_media SET quote = ")]

    def просить(что):
        просьба["мойсклад"] = {"что": что, **({"товар": "t-1"} if что == "записать" else {})}
        сырое["текст"] = _json.dumps(просьба, ensure_ascii=False)
    return записано, вызовы, просить


НАЙДЕН = {"что": "найти", "найден": True, "записано": False, "почему": "",
          "товар": {"id": "t-1", "код": "40117", "название": "026 Ip 13 128", "папка": "БУ телефоны/Apple"},
          "изменения": [{"поле": "АКБ", "было": "86-90%", "станет": "88%"}], "заметки": []}


def test_an_update_request_is_answered_from_the_warehouse_not_from_the_price_list(бот_модуль, monkeypatch):
    """Касса в скрытом режиме обновления шлёт запрос тем же путём, что и цену. Бот по ключу
    `мойсклад` идёт не в прайс, а в МойСклад, и отвечает туда же, где касса читает ответ.
    На «найти» сотруднику ничего не пишем: он смотрит на экран кассы."""
    async def нельзя(*a, **k):
        raise AssertionError("для режима обновления цену не считают")
    monkeypatch.setattr(бот_модуль, "_оценить", нельзя)
    записано, вызовы, _ = _мс_обстановка(бот_модуль, monkeypatch, ответ=НАЙДЕН,
                                         строка={"chat_id": 777, "user_id": 5, "shop_id": 14})
    бот = ФейкБот()
    asyncio.run(бот_модуль._посчитать_цену(бот, "ABCD12"))
    assert len(вызовы) == 1 and вызовы[0]["imei"] == ["356789012345678"]
    assert записано() == [{"запрос": "m-7", "мойсклад": НАЙДЕН}]
    assert бот.письма == []


def test_after_the_write_the_employee_gets_what_changed(бот_модуль, monkeypatch):
    """«Записать»: бот обновил карточку и пишет привязанному сотруднику, что именно изменилось."""
    записан = {**НАЙДЕН, "что": "записать", "записано": True}
    записано, вызовы, просить = _мс_обстановка(бот_модуль, monkeypatch, ответ=записан,
                                               строка={"chat_id": 777, "user_id": 5, "shop_id": 14})
    просить("записать")
    бот = ФейкБот()
    asyncio.run(бот_модуль._посчитать_цену(бот, "ABCD12"))
    assert вызовы[0]["мойсклад"] == {"что": "записать", "товар": "t-1"}
    assert записано()[0]["мойсклад"]["записано"] is True
    assert len(бот.письма) == 1 and бот.письма[0][0] == 777
    текст = бот.письма[0][1]
    assert "40117" in текст and "АКБ: 86-90% → <b>88%</b>" in текст and "16/38 Pintel" in текст


def test_an_unlinked_kiosk_cannot_change_the_warehouse(бот_модуль, monkeypatch):
    """Кассу без привязанного сотрудника не слушаем: в МойСклад не идём вовсе. И если МойСклад
    упал — касса узнаёт об этом словами, а не ждёт вечно."""
    записано, вызовы, просить = _мс_обстановка(бот_модуль, monkeypatch, ответ=НАЙДЕН,
                                               строка={"chat_id": None, "user_id": None})
    просить("записать")
    asyncio.run(бот_модуль._посчитать_цену(ФейкБот(), "ABCD12"))
    assert вызовы == [] and записано()[0]["мойсклад"]["найден"] is False
    assert "не привязана" in записано()[0]["мойсклад"]["почему"]

    записано, вызовы, _ = _мс_обстановка(бот_модуль, monkeypatch, падает=RuntimeError("HTTP 503"),
                                         строка={"chat_id": 777, "user_id": 5})
    бот = ФейкБот()
    asyncio.run(бот_модуль._посчитать_цену(бот, "ABCD12"))
    ответ = записано()[0]
    assert ответ["запрос"] == "m-7" and ответ["мойсклад"]["найден"] is False
    assert "МойСклад не ответил" in ответ["мойсклад"]["почему"] and "503" not in ответ["мойсклад"]["почему"]
    assert бот.письма == []


def test_the_update_link_binds_the_employee_with_its_own_words(бот_модуль, monkeypatch):
    """QR режима обновления ведёт в бота со своей командой («u»). Бот привязывает сотрудника
    так же, как в сделке, но отвечает про склад, а не про фото и видео."""
    core = бот_модуль.kiosk_core
    assert бот_модуль.ПРИВЯЗКА.match("/start uABCD12").groups() == ("u", "ABCD12")
    assert бот_модуль.ПРИВЯЗКА.match("/start kABCD12").groups() == ("k", "ABCD12")
    assert бот_модуль.ПРИВЯЗКА.match("/start pABCD12") is None, "«p» — прежний приём медиа, не привязка"
    заведено = []

    async def _сотрудник(chat_id):
        return types.SimpleNamespace(id=5, staff_id=1, shop_id=14, first_name="Асылбек")

    async def _строка(код):
        return None

    async def _завести(код, user_id, chat_id, shop_id=None):
        заведено.append((код, user_id, chat_id))

    async def _имя_точки(shop_id):
        return "16/38 Pintel"
    monkeypatch.setattr(бот_модуль, "_сотрудник", _сотрудник)
    monkeypatch.setattr(бот_модуль, "_строка", _строка)
    monkeypatch.setattr(бот_модуль, "_завести", _завести)
    monkeypatch.setattr(бот_модуль, "_имя_точки", _имя_точки)
    monkeypatch.setattr(core, "точка_сотрудника", lambda staff_id, shop_id: shop_id)
    склад, сделка = Письмо("/start uABCD12"), Письмо("/start kABCD12")
    asyncio.run(бот_модуль.привязать(склад, Состояние()))
    asyncio.run(бот_модуль.привязать(сделка, Состояние()))
    assert заведено == [("ABCD12", 5, 777), ("ABCD12", 5, 777)]
    assert "режиме обновления МойСклада" in склад.ответы[0] and "фото" not in склад.ответы[0]
    assert "Сделка на кассе привязана" in сделка.ответы[0]

    # запрос обновления узнаётся по одному ключу; обычный запрос цены им не считается
    assert core.запрос_мойсклада('{"мойсклад": {"что": "найти"}, "код": "A"}')["код"] == "A"
    assert core.запрос_мойсклада('{"сделка": {"model": "iPhone 13"}}') is None
    assert core.запрос_мойсклада("не json") is None
    пусто = core.текст_обновления_мойсклада({"товар": {"код": "40117", "название": "Ip 13"}, "изменения": []})
    assert "Менять было нечего" in пусто


# ---------------------------------------------------------------- номер модели в сделке

def _справочник(м, monkeypatch, ответы, журнал=None):
    """База бота, в которой справочник моделей отвечает так, как задано."""
    журнал = [] if журнал is None else журнал
    monkeypatch.setattr(м, "async_session_factory", lambda: Сессия(журнал, ответы))
    return журнал


def test_the_model_number_comes_from_her_own_reference_by_imei(бот_модуль, monkeypatch):
    """В сделке из бота `code_name` — номер модели из её справочника по началу IMEI.
    Сделка с кассы обязана получить тот же номер тем же путём, а не то, что прислала
    программа: до 17.11.2026 там лежал заводской код «iPhone15,2»."""
    п = {"imei": ["350585886690250", "356789012345678"]}
    журнал = _справочник(бот_модуль, monkeypatch,
                         lambda текст, пар: "A2890" if пар.get("t") == "35058588" else None)
    assert asyncio.run(бот_модуль._номер_модели(п)) == "A2890"
    assert len(журнал) == 1, "основной IMEI ответил — второй спрашивать незачем"
    запрос, параметры = журнал[0]
    assert "phone_tac" in запрос and "phone_codenames" in запрос
    assert параметры == {"t": "35058588"}, "в запрос идут восемь цифр и только через bind"
    assert not запрос.upper().startswith(("INSERT", "UPDATE", "DELETE")), "справочник только читаем"

    # основного в справочнике нет — спрашиваем второй
    журнал = _справочник(бот_модуль, monkeypatch,
                         lambda текст, пар: "A2892" if пар.get("t") == "35678901" else None)
    assert asyncio.run(бот_модуль._номер_модели(п)) == "A2892" and len(журнал) == 2

    # нет ни одного — пусто, а не выдумка
    _справочник(бот_модуль, monkeypatch, lambda *a: None)
    assert asyncio.run(бот_модуль._номер_модели(п)) is None


def test_a_broken_reference_never_stops_the_deal(бот_модуль, monkeypatch):
    """Справочник — мелочь рядом со сделкой: упал запрос — сделка создаётся без номера."""
    def упасть(*a):
        raise RuntimeError("relation phone_tac does not exist")

    _справочник(бот_модуль, monkeypatch, упасть)
    assert asyncio.run(бот_модуль._номер_модели({"imei": ["350585886690250"]})) is None


def test_the_deal_is_written_with_the_looked_up_model_number(бот_модуль, monkeypatch):
    """Проверяем саму вставку: в `devices.code_name` уходит номер из справочника, даже если
    касса старой сборки прислала заводской код; а чего в справочнике нет — номер, который
    назвала касса, но никогда не «iPhone15,2»."""
    database_database = types.ModuleType("database.database")
    database_database.AsyncOrm = type("AsyncOrm", (), {})
    monkeypatch.setitem(sys.modules, "database.database", database_database)

    async def нет_колонки(*a):
        return False

    async def без_цены(device_id):
        return None

    async def точка(shop_id):
        return "16/38 Pintel"

    monkeypatch.setattr(бот_модуль, "_есть_колонка", нет_колонки)
    monkeypatch.setattr(бот_модуль, "_автоцена", без_цены)
    monkeypatch.setattr(бот_модуль, "_имя_точки", точка)

    def вставленное(прислано, в_справочнике):
        def ответы(текст, пар):
            if "FROM phone_tac" in текст:
                return в_справочнике
            if текст.startswith("SELECT id FROM users"):
                return 41                                      # клиент уже есть
            if текст.startswith("INSERT INTO devices"):
                return 7311
            return None

        журнал = _справочник(бот_модуль, monkeypatch, ответы)
        п = {"версия": 1, "код": "ABCD12", "клиент": {"имя": "Зама", "телефон": "+77050000000"},
             "imei": ["350585886690250"], "imei_проверен": True,
             "сделка": {"model": "iPhone 14 Pro", "code_name": прислано, "ddr": 256,
                        "akb": "86-90", "akb_exact": 86, "color": "BLACK", "sim": "Стандарт",
                        "box": True, "cord": True, "phone_status": "Не был в ремонте"}}
        итог = asyncio.run(бот_модуль._вставить(п, dict(СТРОКА)))
        assert итог["id"] == 7311
        (_, поля), = [x for x in журнал if x[0].startswith("INSERT INTO devices")]
        return поля["code_name"]

    assert вставленное("iPhone15,2", "A2890") == "A2890"       # касса старой сборки
    assert вставленное("A2891", "A2890") == "A2890"            # справочник бота главнее
    assert вставленное("A2891", None) == "A2891"               # новой модели в справочнике нет
    assert вставленное("iPhone19,3", None) is None             # и номера нет — пусто


def test_a_parcel_without_the_mandatory_values_is_held_not_opened(бот_модуль, monkeypatch):
    """Последний заслон у бота: касса старой сборки может прислать сделку без цвета, без
    процента батареи, без статуса или без паники. По такой сделке цена была бы выдумкой —
    обработчик считает это «прочей бедой», а не ожиданием медиа: сделку он не откроет, а
    причина уйдёт словами в строку обмена, и касса её покажет."""
    import copy
    строка = {"code": "ABCD12", "chat_id": 777, "user_id": 5, "shop_id": 14, "device_id": None,
              "photos": "f1||f2||f3||f4", "video": "v1", "checks": None, "media_asked": None,
              "quote": None, "parcel": None}
    async def магазины():
        return [{"id": 14, "name": "16/38 Pintel"}]
    monkeypatch.setattr(бот_модуль, "_магазины", магазины)
    полная = _полная(бот_модуль)
    assert asyncio.run(бот_модуль._прочие_беды(полная, строка)) == [], "полную посылку задержали"

    for убрать, слово in (("color", "цвет"), ("akb_exact", "здоровье батареи"),
                          ("phone_status", "статус телефона"), ("panic_full", "Panic full")):
        п = copy.deepcopy(полная)
        п["сделка"].pop(убрать, None)
        беды = asyncio.run(бот_модуль._прочие_беды(п, строка))
        assert беды and any(слово in x for x in беды), (убрать, беды)

    # запечатанный читают не кабелем: с него ни батареи, ни паники не требуется
    зап = copy.deepcopy(полная)
    зап["сделка"].update({"phone_status": бот_модуль.kiosk_core.СТАТУС_НОВЫЙ,
                          "akb_exact": None, "panic_full": None})
    assert asyncio.run(бот_модуль._прочие_беды(зап, строка)) == []


# ─── «Закрыть» на кассе: оценка была, выкупа не будет ────────────────────────────────

class БотСКнопками(ФейкБот):
    """Тот же фейк, но помнит и клавиатуру: в закрытии она и есть главное."""

    def __init__(self):
        super().__init__()
        self.клавиатуры = []

    async def send_message(self, chat_id=None, text=None, reply_markup=None, **k):
        self.клавиатуры.append(reply_markup)
        return await super().send_message(chat_id=chat_id, text=text, **k)


def _причины(monkeypatch):
    """Подменные keyboards: список причин у бота свой, и повторять его здесь нельзя."""
    звали = []

    def cause(язык, device_id):
        звали.append((язык, device_id))
        return f"кнопки причин {язык}/{device_id}"

    keyboards_мод = types.ModuleType("keyboards")
    внутри = types.ModuleType("keyboards.keyboards")
    внутри.cause = cause
    keyboards_мод.keyboards = внутри
    monkeypatch.setitem(sys.modules, "keyboards", keyboards_мод)
    monkeypatch.setitem(sys.modules, "keyboards.keyboards", внутри)
    return звали


def test_a_closed_deal_is_not_parked_waiting_for_the_media(бот_модуль, monkeypatch):
    """Закрытой сделке фото и видео не нужны: карточку никто не откроет, аппарат никто не
    выкупит. Просить их — значит держать посылку в таблице обмена и ждать того, чего не
    будет: сотрудник отдал телефон клиенту и ушёл."""
    строка, взяли, беды, созданы = _без_медиа(бот_модуль, monkeypatch,
                                              _полная(бот_модуль, закрыть=True))
    бот = ФейкБот()
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))
    assert взяли == ["ABCD12"] and созданы == ["ABCD12"] and not беды
    assert not any("Пришлите" in т for _, т in бот.письма)


def _бонус_подменный(бот_модуль, monkeypatch):
    """Бонус за оценку при создании — отдельная функция; здесь только помним, кому звали."""
    начислено = []

    async def бонус(bot, сделка, строка):
        начислено.append(сделка["id"])
        return True

    monkeypatch.setattr(бот_модуль, "_бонус_за_оценку", бонус)
    return начислено


def _бот_оценки(monkeypatch):
    """Подменные модули самого бота, которые зовёт концовка сделки: карточка, кнопки, канал."""
    канал = []

    async def create_tex(device_id, lang="ru", **k):
        return f"<b>Сделка № {device_id}</b>"

    async def send_channel_video_with_photos(bot, channel_id, device_id, lang):
        канал.append((channel_id, device_id))

    utils_мод, внутри = types.ModuleType("utils"), types.ModuleType("utils.utils")
    внутри.create_tex, внутри.send_channel_video_with_photos = create_tex, send_channel_video_with_photos
    utils_мод.utils = внутри
    config = types.ModuleType("config")
    config.ACTIVE_CHANNEL_ID = -100500
    keyboards_мод, кнопки = types.ModuleType("keyboards"), types.ModuleType("keyboards.keyboards")
    кнопки.user_vikup_kb = lambda lang, device_id: f"выкуп/закрыть {lang}/{device_id}"
    кнопки.cause = lambda lang, device_id: pytest.fail("список причин здесь не нужен")
    keyboards_мод.keyboards = кнопки
    for имя, модуль in (("utils", utils_мод), ("utils.utils", внутри), ("config", config),
                        ("keyboards", keyboards_мод), ("keyboards.keyboards", кнопки)):
        monkeypatch.setitem(sys.modules, имя, модуль)
    return канал


def _строка_без_медиа():
    return {"code": "ABCD12", "chat_id": 777, "user_id": 5, "shop_id": 14,
            "device_id": None, "photos": None, "video": None, "checks": None}


def _создание(бот_модуль, monkeypatch, сделка):
    """Общее для концовок: точка, вставка с готовым ответом, администратора не зовут."""
    async def магазины():
        return [{"id": 14, "shop_name": "16/38 Pintel"}]

    async def вставить(посылка, строка, нажал=None):
        return dict(сделка)

    monkeypatch.setattr(бот_модуль, "_магазины", магазины)
    monkeypatch.setattr(бот_модуль, "_вставить", вставить)
    monkeypatch.setattr(бот_модуль, "_позвать_дальше",
                        lambda *a, **k: pytest.fail("сделку без выкупа администратору не несут"))


def test_a_reason_named_at_the_kiosk_closes_the_deal_without_a_question(бот_модуль, monkeypatch):
    """Касса назвала причину сама («не сошлись в цене», сумма клиента) — сделка рождается
    закрытой с ней, и спрашивать сотрудника нечего. Ему — одной строкой. В канал (архив) —
    карточкой, как при закрытии кнопкой в боте; без фото и видео тоже, текстом с пометкой:
    в архиве каждая сделка (владелец, 12.12.2026). Бонус за оценку — при создании."""
    канал = _бот_оценки(monkeypatch)
    бонусы = _бонус_подменный(бот_модуль, monkeypatch)
    _создание(бот_модуль, monkeypatch, {
        "id": 7311, "статус": бот_модуль.kiosk_core.СТАТУС_ЗАКРЫТ, "цена": None, "оценщик": "Асылбек",
        "точка": "16/38", "lang": "ru", "оценщик_id": 5,
        "причина_закрытия": "Не сошлись в цене, клиент хотел 150 000 ₸"})
    бот = БотСКнопками()
    посылка = _полная(бот_модуль, исход={"решение": "не_сдаёт", "причина": "price", "цена_клиента": 150000},
                      клиент={"имя": "", "телефон": ""})       # уходящий контакта не оставляет
    сделка, куда = asyncio.run(бот_модуль._создать(бот, "ABCD12", посылка, _строка_без_медиа()))

    assert сделка["id"] == 7311 and куда == "закрыта: Не сошлись в цене, клиент хотел 150 000 ₸"
    assert бот.письма == [(777, "Сделка № 7311 закрыта: Не сошлись в цене, клиент хотел 150 000 ₸.")]
    assert бот.клавиатуры == [None]                     # никаких кнопок причин
    assert бонусы == [7311] and канал == [(-100500, 7311)]


def test_a_thinking_client_without_media_is_kept_but_shown_to_nobody(бот_модуль, monkeypatch):
    """«Подумает» без фото и видео: сделка сохранена (закрытой, «Клиент думает»), касса
    свободна, а в боте её не видит никто — сотруднику одна строка без карточки и без
    «Выкуп», администратора не зовут даже без автоцены (владелец, 12.12.2026: за три дня
    четыре сделки выкупили по такой карточке без единого кадра телефона). В канал-архив —
    уходит, как любая сделка. Вернётся клиент — касса проверит телефон заново и заведёт
    новую сделку. Бонус за оценку — при создании, как и раньше."""
    канал = _бот_оценки(monkeypatch)
    бонусы = _бонус_подменный(бот_модуль, monkeypatch)
    ядро = бот_модуль.kiosk_core
    _создание(бот_модуль, monkeypatch, {
        "id": 7311, "статус": ядро.СТАТУС_ЗАКРЫТ, "цена": 185000, "оценщик": "Асылбек",
        "точка": "16/38", "lang": "kz", "оценщик_id": 5, "причина_закрытия": "Клиент думает",
        "без_медиа": True})
    бот = БотСКнопками()
    посылка = _полная(бот_модуль, исход={"решение": "подумает"})
    сделка, куда = asyncio.run(бот_модуль._создать(бот, "ABCD12", посылка, _строка_без_медиа()))

    assert куда == "ждёт клиента без фото и видео, в боте не показана, в архиве" and бонусы == [7311]
    assert канал == [(-100500, 7311)]
    (чат, слова), = бот.письма
    assert чат == 777 and бот.клавиатуры == [None]
    assert слова.startswith("⏳ Клиент думает") and "7311" in слова and "без фото и видео" in слова
    assert "185 000 ₸" in слова and "кассе" in слова and "новую сделку" in слова
    assert "Выкуп" not in слова and "спрошу" not in слова

    # автоцены нет — раньше звали администратора; без медиа не зовут и его
    async def вставить(посылка, строка, нажал=None):
        return {"id": 7312, "статус": ядро.СТАТУС_ЗАКРЫТ, "цена": None, "оценщик": "Асылбек",
                "точка": "16/38", "lang": "ru", "оценщик_id": 5, "причина_закрытия": "Клиент думает",
                "без_медиа": True}

    monkeypatch.setattr(бот_модуль, "_вставить", вставить)
    бот = БотСКнопками()
    сделка, куда = asyncio.run(бот_модуль._создать(бот, "ABCD12", посылка, _строка_без_медиа()))
    assert куда == "ждёт клиента без фото и видео, в боте не показана, в архиве"
    assert канал == [(-100500, 7311), (-100500, 7312)]
    (_, слова), = бот.письма
    assert "7312" in слова and "₸" not in слова


def test_a_thinking_client_with_media_still_gets_the_card(бот_модуль, monkeypatch):
    """Фото и видео у сделки есть (клиент вернулся, снял, и снова подумал) — прежний путь:
    сотруднику карточка с «Выкуп»/«Закрыть» и слова, что бот напомнит сам; без автоцены —
    к администратору."""
    _бот_оценки(monkeypatch)
    бонусы = _бонус_подменный(бот_модуль, monkeypatch)
    ядро = бот_модуль.kiosk_core
    _создание(бот_модуль, monkeypatch, {
        "id": 7311, "статус": ядро.СТАТУС_АВТО, "цена": 185000, "оценщик": "Асылбек",
        "точка": "16/38", "lang": "kz", "оценщик_id": 5, "причина_закрытия": None})
    бот = БотСКнопками()
    посылка = _полная(бот_модуль, исход={"решение": "подумает"})
    сделка, куда = asyncio.run(бот_модуль._создать(бот, "ABCD12", посылка, dict(СТРОКА)))

    assert куда == "ждём клиента, карточка у сотрудника" and бонусы == [7311]
    (чат1, слова), (чат2, карточка) = бот.письма
    assert чат1 == чат2 == 777
    assert slova_ok(слова)
    assert карточка == "<b>Сделка № 7311</b>" and бот.клавиатуры == [None, "выкуп/закрыть kz/7311"]

    позвали = []

    async def дальше(bot, строка, сделка):
        позвали.append(сделка["id"])
        return "ждёт оценки"

    async def вставить(посылка, строка, нажал=None):
        return {"id": 7312, "статус": ядро.СТАТУС_АДМИН, "цена": None, "оценщик": "Асылбек",
                "точка": "16/38", "lang": "ru", "оценщик_id": 5, "причина_закрытия": None}

    monkeypatch.setattr(бот_модуль, "_позвать_дальше", дальше)
    monkeypatch.setattr(бот_модуль, "_вставить", вставить)
    сделка, куда = asyncio.run(бот_модуль._создать(БотСКнопками(), "ABCD12", посылка, dict(СТРОКА)))
    assert куда == "ждёт оценки" and позвали == [7312]


def slova_ok(слова: str) -> bool:
    return слова.startswith("⏳ Клиент думает") and "7311" in слова and "касса свободна" in слова \
        and "Завтра спрошу сам" in слова


def test_a_thinking_client_must_leave_a_contact(бот_модуль, monkeypatch):
    """Тому, кто подумает, напоминают и звонят — без имени и телефона сделку не сохраняем,
    и касса видит, чего не хватает."""
    _бот_оценки(monkeypatch)
    _бонус_подменный(бот_модуль, monkeypatch)
    _создание(бот_модуль, monkeypatch, {"id": 7311, "статус": 1, "оценщик_id": 5})
    посылка = _полная(бот_модуль, исход={"решение": "подумает"}, клиент={"имя": "Арман", "телефон": ""})
    with pytest.raises(бот_модуль.НеХватает) as беда:
        asyncio.run(бот_модуль._создать(БотСКнопками(), "ABCD12", посылка, _строка_без_медиа()))
    assert "клиент" in str(беда.value)


def test_the_grade_bonus_is_paid_when_the_deal_is_created(бот_модуль, monkeypatch):
    """100 ₸ за оценку — оценщику, в момент создания сделки, каким бы ни был исход. Один
    раз: второй заход ничего не начисляет и ничего не пишет. Нет оценщика — некому.
    База упала — сделка от этого не страдает."""
    начисления = []

    class AsyncOrm:
        @staticmethod
        async def get_bonus_price(bonus_price_id):
            assert bonus_price_id == 1
            return types.SimpleNamespace(id=1, price=100, name="Оценка")

        @staticmethod
        async def add_bonus(user_id, device_id, bonus_price, summ):
            if (user_id, device_id) in [(x[0], x[1]) for x in начисления]:
                return False
            начисления.append((user_id, device_id, summ))
            return True

    database_database = types.ModuleType("database.database")
    database_database.AsyncOrm = AsyncOrm
    monkeypatch.setitem(sys.modules, "database.database", database_database)
    бот = ФейкБот()
    сделка, строка = {"id": 7311, "оценщик_id": 5}, {"chat_id": 777}

    assert asyncio.run(бот_модуль._бонус_за_оценку(бот, сделка, строка)) is True
    assert начисления == [(5, 7311, 100)]
    assert бот.письма == [(777, "Вам начислен бонус\nв размере 100 тг\nза оценку телефона")]
    assert asyncio.run(бот_модуль._бонус_за_оценку(бот, сделка, строка)) is False
    assert len(начисления) == 1 and len(бот.письма) == 1
    assert asyncio.run(бот_модуль._бонус_за_оценку(бот, {"id": 7312}, строка)) is False

    class Сломанная(AsyncOrm):
        @staticmethod
        async def get_bonus_price(bonus_price_id):
            raise RuntimeError("база отвалилась")

    database_database.AsyncOrm = Сломанная
    assert asyncio.run(бот_модуль._бонус_за_оценку(бот, {"id": 7313, "оценщик_id": 5}, строка)) is False


def test_a_thinking_client_is_not_parked_waiting_for_the_media(бот_модуль, monkeypatch):
    """«Подумает» — телефон ушёл с клиентом, снимать нечего. Посылка, ждущая фото и видео,
    висела бы в таблице обмена, пока сотрудник не пришлёт то, чего нет, а касса — «ждите».
    Сделку создаём сразу; медиа попросят, когда клиент вернётся за выкупом."""
    строка, взяли, беды, созданы = _без_медиа(бот_модуль, monkeypatch,
                                              _полная(бот_модуль, исход={"решение": "подумает"}))
    бот = ФейкБот()
    asyncio.run(бот_модуль._обработать_посылку(бот, "ABCD12"))
    assert взяли == ["ABCD12"] and созданы == ["ABCD12"] and not беды
    assert not any("Пришлите" in т for _, т in бот.письма)


def test_closing_asks_the_employee_for_the_reason_and_calls_no_admin(бот_модуль, monkeypatch):
    """Старая сборка закрывает без причины — причину выбирает сотрудник в боте, своими
    кнопками, теми же, что при закрытии сделки из бота. Своего списка причин здесь нет
    нарочно: нажатие обрабатывает сам бот. Бонус за оценку к этому моменту уже начислен —
    при создании сделки, а не нажатием причины.

    Администратора не зовём: оценивать закрытую сделку некому и незачем."""
    звали = _причины(monkeypatch)
    бонусы = _бонус_подменный(бот_модуль, monkeypatch)

    async def магазины():
        return [{"id": 14, "shop_name": "16/38 Pintel"}]

    async def вставить(посылка, строка, нажал=None):
        return {"id": 7311, "статус": бот_модуль.kiosk_core.СТАТУС_ЗАКРЫТ, "цена": None,
                "оценщик": "Асылбек", "точка": "16/38", "lang": "ru"}

    async def сотрудник(chat_id):
        return types.SimpleNamespace(lang="kz", first_name="Асылбек", last_name="Н.")

    monkeypatch.setattr(бот_модуль, "_магазины", магазины)
    monkeypatch.setattr(бот_модуль, "_вставить", вставить)
    monkeypatch.setattr(бот_модуль, "_сотрудник", сотрудник)
    monkeypatch.setattr(бот_модуль, "_позвать_дальше",
                        lambda *a, **k: pytest.fail("закрытую сделку администратору не несут"))

    строка = {"code": "ABCD12", "chat_id": 777, "user_id": 5, "shop_id": 14,
              "device_id": None, "photos": None, "video": None, "checks": None}
    бот = БотСКнопками()
    сделка, куда = asyncio.run(бот_модуль._создать(
        бот, "ABCD12", _полная(бот_модуль, закрыть=True), строка))

    assert сделка["id"] == 7311 and "причину" in куда
    чат, текст = бот.письма[0]
    assert чат == 777 and "7311" in текст and "Почему клиент не сдал телефон" in текст
    assert "бонус" not in текст.lower()                 # бонус уже начислен, торговать им нечем
    assert звали == [("kz", 7311)] and бот.клавиатуры == ["кнопки причин kz/7311"]
    assert бонусы == [7311]


def test_a_closed_deal_gets_the_closed_status_right_away(бот_модуль, monkeypatch):
    """Статус ставим сразу, не дожидаясь причины. Иначе до первого нажатия в боте сделка
    висела бы как «ожидает оценку», звала администратора и попала в его очередь — а
    оценивать её незачем."""
    database_database = types.ModuleType("database.database")
    database_database.AsyncOrm = type("AsyncOrm", (), {})
    monkeypatch.setitem(sys.modules, "database.database", database_database)

    async def нет_колонки(*a):
        return False

    async def автоцена(device_id):
        return 185000

    async def точка(shop_id):
        return "16/38 Pintel"

    monkeypatch.setattr(бот_модуль, "_есть_колонка", нет_колонки)
    monkeypatch.setattr(бот_модуль, "_автоцена", автоцена)
    monkeypatch.setattr(бот_модуль, "_имя_точки", точка)

    def статус(строка=СТРОКА, **замены):
        def ответы(текст, пар):
            if текст.startswith("SELECT id FROM users"):
                return 41
            if текст.startswith("INSERT INTO devices"):
                return 7311
            return None

        журнал = _справочник(бот_модуль, monkeypatch, ответы)
        итог = asyncio.run(бот_модуль._вставить(_полная(бот_модуль, **замены), dict(строка)))
        (_, поля), = [x for x in журнал if x[0].startswith("UPDATE devices SET price_grade_auto")]
        assert поля["s"] == итог["статус"], "в базу ушёл один статус, а вызвавшему вернулся другой"
        (_, вставка), = [x for x in журнал if x[0].startswith("INSERT INTO devices")]
        assert вставка["comment_close"] == итог["причина_закрытия"]
        return поля["s"], итог["причина_закрытия"], поля["p"]

    ядро = бот_модуль.kiosk_core
    assert статус(закрыть=True)[0] == ядро.СТАТУС_ЗАКРЫТ
    # клиент уже был: номер прошлой сделки — строкой в комментарий оценщика, сделка новая
    журнал = _справочник(бот_модуль, monkeypatch, lambda т, п: 41 if т.startswith("SELECT id FROM users")
                         else 7312 if т.startswith("INSERT INTO devices") else None)
    итог = asyncio.run(бот_модуль._вставить(_полная(бот_модуль, прошлая_сделка=7311), dict(СТРОКА)))
    (_, вставка), = [x for x in журнал if x[0].startswith("INSERT INTO devices")]
    assert итог["id"] == 7312 and итог["статус"] == ядро.СТАТУС_АВТО
    assert вставка["comment_ocenka"].endswith("Повторный визит: прошлая сделка № 7311")
    assert бот_модуль._с_повтором("было", {"прошлая_сделка": "7311"}) == "было\nПовторный визит: прошлая сделка № 7311"
    assert бот_модуль._с_повтором("было", {"прошлая_сделка": "мусор"}) == "было"
    assert бот_модуль._с_повтором(None, {}) is None
    assert статус() == (ядро.СТАТУС_АВТО, None, 185000)      # обычная сделка — как раньше

    # «Подумает» без фото и видео: закрыта с рождения, «Клиент думает», в боте не видна.
    # Автоцена всё равно посчитана и записана: по ней касса продолжит сделку, когда клиент вернётся.
    без_видео = dict(СТРОКА, photos=None, video=None)
    assert статус(без_видео, исход={"решение": "подумает"}) == (ядро.СТАТУС_ЗАКРЫТ, "Клиент думает", 185000)
    # а с фото и видео «подумает» — как раньше, «Оценен»
    assert статус(исход={"решение": "подумает"}) == (ядро.СТАТУС_АВТО, None, 185000)


# ─── пока прошлую оценку не закрыли, следующей не будет ─────────────────────────────

def _карточка_сделки(monkeypatch):
    """Подменные keyboards и create_tex: карточку сделки рисует сам бот, своим кодом."""
    звали = []

    def reopened_deal_kb(язык, device_id, status_id=None):
        звали.append((язык, device_id, status_id))
        return f"карточка {язык}/{device_id}/{status_id}"

    async def create_tex(device_id, язык, redact=False):
        return f"<b>Сделка № {device_id}</b>"

    keyboards_мод = types.ModuleType("keyboards")
    внутри = types.ModuleType("keyboards.keyboards")
    внутри.reopened_deal_kb = reopened_deal_kb
    keyboards_мод.keyboards = внутри
    utils_мод = types.ModuleType("utils")
    utils_utils = types.ModuleType("utils.utils")
    utils_utils.create_tex = create_tex
    utils_мод.utils = utils_utils
    for имя, модуль in (("keyboards", keyboards_мод), ("keyboards.keyboards", внутри),
                        ("utils", utils_мод), ("utils.utils", utils_utils)):
        monkeypatch.setitem(sys.modules, имя, модуль)
    return звали


class Письма:
    """Чат сотрудника: что бот ему прислал и с какими кнопками."""

    def __init__(self):
        self.письма = []

    async def answer(self, text=None, reply_markup=None, **k):
        self.письма.append((text, reply_markup))


def _последняя(бот_модуль, monkeypatch, сделка):
    журнал = []

    def ответы(текст, пар):
        if "FROM kiosk_media m JOIN devices d" in текст:
            return сделка
        return None

    monkeypatch.setattr(бот_модуль, "async_session_factory", lambda: Сессия(журнал, ответы))
    return журнал


def test_the_last_kiosk_deal_without_an_outcome_is_the_one_that_holds_the_point(бот_модуль, monkeypatch):
    """Держит только последняя сделка с кассы и только без исхода. Выкупленную, закрытую и
    ждущую приемку (её уже выкупили) не считаем, пустой статус — тоже: это поломка данных, а
    не брошенная сделка, и запирать из-за неё работу на точке нельзя."""
    for статус, держит in ((1, True), (2, True), (4, True), (3, False), (5, False),
                           (6, False), (None, False)):
        _последняя(бот_модуль, monkeypatch,
                   {"id": 7311, "status_id": статус, "comment_close": "Клиент думает"})
        долг = asyncio.run(бот_модуль._незакрытая(5, "ABCD12"))
        assert (долг == (7311, статус)) is держит, статус
    _последняя(бот_модуль, monkeypatch, None)        # сделок с кассы у сотрудника нет вовсе
    assert asyncio.run(бот_модуль._незакрытая(5, "ABCD12")) is None

    # «Закрыт» без причины — не исход: причиной бот начисляет бонус за оценку, а кнопка на
    # кассе ставит статус сразу, не дожидаясь её. Статус отдаём пустым — по нему зовущий
    # поймёт, что спрашивать надо причину, а не «выкуп или закрытие».
    for пусто in (None, "", "   "):
        _последняя(бот_модуль, monkeypatch,
                   {"id": 7311, "status_id": 5, "comment_close": пусто})
        assert asyncio.run(бот_модуль._незакрытая(5, "ABCD12")) == (7311, None)

    # Спрашиваем ровно одну сделку — последнюю, и только свою: по сотруднику и мимо своего
    # кода. Запрос без этих условий держал бы сотрудника чужой сделкой.
    журнал = _последняя(бот_модуль, monkeypatch,
                        {"id": 7311, "status_id": 1, "comment_close": None})
    asyncio.run(бот_модуль._незакрытая(5, "ABCD12"))
    текст, пар = журнал[0]
    assert "ORDER BY d.id DESC LIMIT 1" in текст and "m.user_id = :u" in текст
    assert "m.code <> :c" in текст and пар == {"u": 5, "c": "ABCD12"}


def test_the_employee_gets_the_hanging_deal_card_right_from_the_qr(бот_модуль, monkeypatch):
    """Сотрудник отсканировал QR на кассе — и сразу получил карточку незакрытой сделки с
    кнопками «Выкуп» и «Закрыть». Иначе её пришлось бы искать в переписке: касса знает
    только номер, а закрывают сделку в боте.

    Карточку рисует сам бот (`create_tex`, `reopened_deal_kb`) — свою здесь не выдумываем:
    разойдись они, сотрудник увидел бы две разные сделки под одним номером."""
    звали = _карточка_сделки(monkeypatch)
    _последняя(бот_модуль, monkeypatch,
               {"id": 7311, "status_id": 1, "comment_close": None})
    чат = Письма()
    сотрудник = types.SimpleNamespace(id=5, lang="kz", first_name="Асылбек")
    asyncio.run(бот_модуль._напомнить_о_незакрытой(чат, сотрудник, "ABCD12"))

    предупреждение, карточка = чат.письма
    assert "7311" in предупреждение[0] and "без исхода" in предупреждение[0]
    # касса из-за неё не встаёт, и это подсказка, а не требование
    assert "не начнёт" not in предупреждение[0] and "напомню сам" in предупреждение[0]
    assert карточка[0] == "<b>Сделка № 7311</b>"
    assert карточка[1] == "карточка kz/7311/1" and звали == [("kz", 7311, 1)]

    # исход есть — молчим: привязка прошла, и мешать сотруднику незачем
    чат = Письма()
    _последняя(бот_модуль, monkeypatch,
               {"id": 7311, "status_id": 5, "comment_close": "Клиент думает"})
    asyncio.run(бот_модуль._напомнить_о_незакрытой(чат, сотрудник, "ABCD12"))
    assert чат.письма == []


def test_a_deal_closed_at_the_kiosk_without_a_reason_is_asked_for_it_again(бот_модуль, monkeypatch):
    """Сделку закрыли кнопкой на кассе, а причину выбрать забыли — спрашиваем снова, и сразу
    списком причин.

    Карточкой здесь не отделаться: у закрытой сделки кнопки «Закрыть» в карточке нет вовсе
    (reopened_deal_kb скрывает её при статусе 5), а без причины неизвестно, почему телефон
    не купили."""
    звали = _причины(monkeypatch)
    _последняя(бот_модуль, monkeypatch, {"id": 7311, "status_id": 5, "comment_close": ""})
    чат = Письма()
    asyncio.run(бот_модуль._напомнить_о_незакрытой(
        чат, types.SimpleNamespace(id=5, lang="ru"), "ABCD12"))

    (текст, кнопки), = чат.письма
    assert "7311" in текст and "Почему клиент не сдал телефон" in текст
    assert кнопки == "кнопки причин ru/7311" and звали == [("ru", 7311)]
    # тот же текст, что и сразу после закрытия на кассе: сотрудник видит знакомый вопрос
    assert текст == бот_модуль.СПРОСИТЬ_ПРИЧИНУ.format(номер=7311)


def test_a_failed_reminder_does_not_break_the_binding(бот_модуль, monkeypatch):
    """Напоминание — мелочь рядом с привязкой: она уже записана, а про саму сделку касса
    скажет сотруднику сама (она спрашивает сервер). Поэтому своя поломка здесь не падает
    наружу и привязку не рушит."""
    def упасть():
        raise RuntimeError("база отвалилась")

    monkeypatch.setattr(бот_модуль, "async_session_factory", упасть)
    чат = Письма()
    asyncio.run(бот_модуль._напомнить_о_незакрытой(
        чат, types.SimpleNamespace(id=5, lang="ru"), "ABCD12"))
    assert чат.письма == []


# ---------------------------------------------------------------- клиент вернулся

СТАРАЯ_СДЕЛКА = {"id": 7311, "status_id": 1, "user_client": 42, "user_grade": 5, "shop_id_grade": 14,
                 "price_grade_auto": 185000, "model": "iPhone 14 Pro", "ddr": 256,
                 "first_name": "Асылбек", "last_name": "Н.", "lang": "ru"}


def _продолжение(бот_модуль, monkeypatch, *, сделка=СТАРАЯ_СДЕЛКА, имеи_совпали=1, клиент_есть=42,
                 добавить_клиента=None):
    """База для продолжения: старая сделка, её IMEI, клиент по телефону. → журнал запросов."""
    журнал = []

    async def не_заводим(first_name, phone):
        pytest.fail("клиент найден по телефону — заводить второго незачем")

    monkeypatch.setitem(sys.modules, "database.database", types.SimpleNamespace(
        AsyncOrm=types.SimpleNamespace(add_client=добавить_клиента or не_заводим)))

    def ответы(текст, параметры):
        if текст.startswith("SELECT d.id, d.status_id"):
            return dict(сделка) if сделка else None
        if "count(*) FROM device_imeis" in текст:
            return имеи_совпали
        if texт_клиента(текст):
            return клиент_есть
        if texт_точки(текст):
            return "16/38 Pintel"
        return None

    monkeypatch.setattr(бот_модуль, "async_session_factory", lambda: Сессия(журнал, ответы))
    return журнал


def texт_клиента(текст):
    return texт_есть(текст, "SELECT id FROM users WHERE phone")


def texт_точки(текст):
    return texт_есть(текст, "SELECT shop_name FROM shops")


def texт_есть(текст, кусок):
    return кусок in текст


def test_a_returning_client_gets_his_old_deal_continued_not_a_second_one(бот_модуль, monkeypatch):
    """Касса прислала «продолжить: 7311» — фото и видео ложатся в ту сделку, новой нет,
    бонус второй раз не платится, бот больше не спрашивает «вернулся?», а карточка с
    «Выкуп» уходит дальше тем же путём, что у новой сделки (план 10.12.2026, п. 3.4)."""
    журнал = _продолжение(бот_модуль, monkeypatch)
    позвали = []

    async def позвать_дальше(bot, медиа, сделка):
        позвали.append(сделка)
        return "карточка у оценщика в личке"

    async def магазины():
        return [{"id": 14, "shop_name": "16/38 Pintel"}]

    monkeypatch.setattr(бот_модуль, "_магазины", магазины)
    monkeypatch.setattr(бот_модуль, "_позвать_дальше", позвать_дальше)
    monkeypatch.setattr(бот_модуль, "_вставить",
                        lambda *a, **k: pytest.fail("вернувшемуся клиенту вторую сделку не заводят"))
    monkeypatch.setattr(бот_модуль, "_бонус_за_оценку",
                        lambda *a, **k: pytest.fail("бонус за ту диагностику уже был"))
    посылка = _полная(бот_модуль, продолжить=7311, imei=["356789012345678"],
                      клиент={"имя": "Арман", "телефон": "+77051234567"})
    сделка, куда = asyncio.run(бот_модуль._создать(ФейкБот(), "ABCD12", посылка, dict(СТРОКА)))

    assert сделка["id"] == 7311 and сделка["продолжена"] is True and not сделка["открыта_заново"]
    assert сделка["статус"] == 1 and сделка["цена"] == 185000 and сделка["оценщик"] == "Асылбек Н."
    assert куда == "карточка у оценщика в личке" and позвали == [сделка]
    обновление = next(п for т, п in журнал if т.startswith("UPDATE devices SET photo_phone"))
    assert обновление == {"p": "f1||f2||f3||f4", "v": "v1", "c": 42, "s": 1, "z": False, "k": None,
                          "i": 7311}
    assert any(т.startswith("UPDATE kiosk_media SET done = true, device_id = :d") and п["d"] == 7311
               for т, п in журнал)
    assert any("INSERT INTO deal_followups" in т and p["d"] == 7311 for т, p in журнал)
    assert "продолжена: фото и видео добавлены · 185 000 ₸" in бот_модуль._итог_словами(сделка)


def test_a_closed_deal_is_reopened_when_the_client_comes_back(бот_модуль, monkeypatch):
    """«Не сдал» или закрытая ботом через неделю — клиент всё же пришёл: сделка открывается
    заново, статус по автоцене, причина закрытия снимается; клиент без контакта заменяется
    настоящим, а без телефона в посылке — остаётся прежний."""
    создан = []

    async def add_client(first_name, phone):
        создан.append((first_name, phone))
        return 77

    журнал = _продолжение(бот_модуль, monkeypatch,
                          сделка=dict(СТАРАЯ_СДЕЛКА, status_id=5, user_client=1, price_grade_auto=None),
                          клиент_есть=None, добавить_клиента=add_client)
    посылка = _полная(бот_модуль, продолжить=7311, imei=["356789012345678"],
                      клиент={"имя": "Арман", "телефон": "+77051234567"})
    сделка = asyncio.run(бот_модуль._продолжить(посылка, dict(СТРОКА), 7311))
    assert сделка["открыта_заново"] is True and сделка["статус"] == 2, "без автоцены — к администратору"
    обновление = next(п for т, п in журнал if т.startswith("UPDATE devices SET photo_phone"))
    assert обновление["z"] is True and обновление["c"] == 77 and создан == [("Арман", "+77051234567")]
    assert "открыта заново" in бот_модуль._итог_словами(сделка)

    журнал = _продолжение(бот_модуль, monkeypatch, сделка=dict(СТАРАЯ_СДЕЛКА, status_id=5))
    посылка = _полная(бот_модуль, продолжить=7311, imei=["356789012345678"], клиент={"имя": "", "телефон": ""})
    сделка = asyncio.run(бот_модуль._продолжить(посылка, dict(СТРОКА), 7311))
    assert сделка["статус"] == 1, "автоцена есть — снова «Оценен»"
    обновление = next(п for т, п in журнал if т.startswith("UPDATE devices SET photo_phone"))
    assert обновление["c"] == 42, "телефона в посылке нет — клиент прежний"


def test_a_client_who_comes_back_and_still_does_not_sell_leaves_the_deal_hidden(бот_модуль, monkeypatch):
    """Клиент вернулся, но снова подумает или не сдаёт: новых фото и видео нет, старых не было —
    сделка остаётся закрытой («Клиент думает» или причина с кассы), заново не открывается,
    в боте её никто не видит. Старые фото и видео пустотой не затираются; а если видео у
    сделки уже есть — она открывается заново, как раньше."""
    ядро = бот_модуль.kiosk_core
    строка = _строка_без_медиа()
    журнал = _продолжение(бот_модуль, monkeypatch, сделка=dict(СТАРАЯ_СДЕЛКА, status_id=5))
    посылка = _полная(бот_модуль, продолжить=7311, imei=["356789012345678"], исход={"решение": "подумает"})
    сделка = asyncio.run(бот_модуль._продолжить(посылка, dict(строка), 7311))
    assert сделка["статус"] == ядро.СТАТУС_ЗАКРЫТ and сделка["без_медиа"] is True
    assert сделка["причина_закрытия"] == "Клиент думает" and not сделка["открыта_заново"]
    обновление = next(п for т, п in журнал if т.startswith("UPDATE devices SET photo_phone"))
    assert обновление["z"] is True and обновление["k"] == "Клиент думает" and обновление["s"] == 5
    assert обновление["p"] is None and обновление["v"] is None
    assert "снова без выкупа" in бот_модуль._итог_словами(сделка)

    # не сдаёт с причиной — причина с кассы, сделка закрыта
    журнал = _продолжение(бот_модуль, monkeypatch, сделка=dict(СТАРАЯ_СДЕЛКА, status_id=1))
    посылка = _полная(бот_модуль, продолжить=7311, imei=["356789012345678"],
                      исход={"решение": "не_сдаёт", "причина": "look"})
    сделка = asyncio.run(бот_модуль._продолжить(посылка, dict(строка), 7311))
    assert сделка["статус"] == ядро.СТАТУС_ЗАКРЫТ and сделка["причина_закрытия"] == "Хотел только узнать цену"
    обновление = next(п for т, п in журнал if т.startswith("UPDATE devices SET photo_phone"))
    assert обновление["k"] == "Хотел только узнать цену" and обновление["z"] is True

    # у сделки видео уже есть (сняли в прошлый раз) — она не «без медиа»: открывается заново
    журнал = _продолжение(бот_модуль, monkeypatch, сделка=dict(СТАРАЯ_СДЕЛКА, status_id=5, video_phone="v0"))
    посылка = _полная(бот_модуль, продолжить=7311, imei=["356789012345678"], исход={"решение": "подумает"})
    сделка = asyncio.run(бот_модуль._продолжить(посылка, dict(строка), 7311))
    assert сделка["статус"] == 1 and сделка["без_медиа"] is False and сделка["открыта_заново"] is True
    обновление = next(п for т, п in журнал if т.startswith("UPDATE devices SET photo_phone"))
    assert обновление["v"] is None, "старое видео не затираем"
    assert "COALESCE(:v, video_phone)" in next(т for т, _ in журнал if т.startswith("UPDATE devices SET photo_phone"))


@pytest.mark.parametrize("сделка,имеи,слова", [
    (None, 1, "не найдена"),
    (СТАРАЯ_СДЕЛКА, 0, "IMEI телефона не совпадает"),
    (dict(СТАРАЯ_СДЕЛКА, status_id=6), 1, "уже выкуплена"),
    (dict(СТАРАЯ_СДЕЛКА, status_id=3), 1, "уже выкуплена"),
])
def test_a_deal_that_cannot_be_continued_is_refused_in_words(бот_модуль, monkeypatch, сделка, имеи, слова):
    """Чужая, выкупленная или принятая сделка — не продолжение. Отказ словами, в них же
    сказано, что делать: отправить как новую."""
    журнал = _продолжение(бот_модуль, monkeypatch, сделка=сделка, имеи_совпали=имеи)
    посылка = _полная(бот_модуль, продолжить=7311, imei=["356789012345678"])
    with pytest.raises(бот_модуль.kiosk_core.ОшибкаПосылки) as e:
        asyncio.run(бот_модуль._продолжить(посылка, dict(СТРОКА), 7311))
    assert слова in str(e.value) and "отправьте как новую" in str(e.value)
    assert not any(т.startswith("UPDATE") for т, _ in журнал), "ничего не меняли"
