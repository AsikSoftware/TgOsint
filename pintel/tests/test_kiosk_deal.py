# -*- coding: utf-8 -*-
"""Сделка в одном окне: начать → проверка идёт, поля заполняются → отправка → чек.

За окном работает сотрудник, поэтому всё в одном месте: пока читается телефон, он уже
записывает имя клиента. Ворота те же: оформляем только телефоны, у которых Apple не нашла
ни ремонта, ни замены; остальные не оформляем, но слепок с них сохраняется.

Сделку создаёт бот Оценки — в её базу с точки хода нет. Здесь проверяется своя половина:
экран и то, что уходит боту.
"""
import json
import os
import tempfile

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp())

from PySide6.QtWidgets import QApplication, QPushButton   # noqa: E402

from pintel_core import colours, reference             # noqa: E402
from pintel_core.analysis import report as report_mod  # noqa: E402
from pintel_core.devicelink import snapshot            # noqa: E402
from pintel_kiosk import app as kapp                   # noqa: E402
from pintel_kiosk import config as kconfig             # noqa: E402
from pintel_kiosk import ui_deal, ui_start             # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


@pytest.fixture
def окно(monkeypatch):
    """Окно без фоновых потоков: USB и сеть в тесте не нужны."""
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(kapp.Poller, "run", lambda self: None)
    monkeypatch.setattr(kapp.NetThread, "run", lambda self: None)
    # update_repo пустой: иначе касса на старте КАЖДОГО теста уходит в GitHub по-настоящему
    # (это ~130 запросов за прогон). Поток запроса переживает окно, когда GitHub отвечает
    # дольше трёх секунд, и Qt роняет весь прогон на удалении живого потока — 01.12.2026.
    w = kapp.KioskWindow({**kconfig.УМОЛЧАНИЯ, "server": kconfig.СЕРВЕР, "token": "pk_тест",
                          "point": "16/38", "staff_name": "Асылбек", "update_repo": ""})
    yield w
    # потоки гасим ДО закрытия окна: QThread, разрушенный на ходу, роняет весь прогон
    for поток in (w.poller, w.net):
        поток.stop()
        поток.wait(2000)
    w.close()
    w.deleteLater()


def _отчёт(архив, цвет="BLACK"):
    """Отчёт по эталону. В эталонах ответа базы IMEI нет, а с ним и цвета; у живого телефона
    цвет есть почти всегда (32 из 34 в боевых проверках), поэтому по умолчанию он тут стоит.
    `цвет=None` — тот редкий телефон, по которому база цвета не дала: его выбирает сотрудник."""
    snap, _ = reference.load_bundle(os.path.join(HERE, "fixtures_real", "эталоны", архив),
                                    loads=snapshot.loads)
    # Эталоны сняты сборкой, которая ещё не читала отчёты о сбоях; живая проверка их читает
    # (18 случаев из 18 на нынешней сборке), и без них сделка теперь не создаётся.
    snap.setdefault("panic", {"проверено": True, "panic_full": False, "полных": 0, "паник_всего": 0})
    rep = report_mod.build(snap)
    if цвет and not rep["паспорт"].get("цвет"):
        rep["паспорт"]["цвет"] = цвет
    from pintel_core.analysis import обязательное as обяз_mod
    rep["обязательное_не_прочитано"] = [{"ключ": к, "что": н, "зачем": з}
                                        for к, н, з in обяз_mod.не_прочитано(rep)]
    return rep


АНКЕТА = {"состояние": "норма", "имя": "", "телефон": "", "imei": []}

# Эталон для тестов сверки деталей: iPhone 15 Pro Max на iOS 18.6. Аппарат чистый, но
# словаря состояния на этой прошивке нет, а в журнале Apple промолчала о материнской плате
# и заднем стекле — именно такой телефон сверку и требует. На iOS 26 словарь есть, Apple в
# нём высказывается обо всём, что ведёт, и спрашивать сотрудника там больше не о чем
# (владелец, 01.12.2026: «не стоит спрашивать, если не даёт»).
СВЕРКА_НУЖНА = "эталон_iPhone-15-Pro-Max_iOS18.6.zip"

def _с_снимком(архив="эталон_iPhone-14-Pro_iOS26.5.zip"):
    """Отчёт И слепок — так, как их отдаёт настоящее чтение телефона. → (отчёт, слепок).

    Слепок обязателен: по нему касса пересобирает отчёт после каждого ответа сотрудника по
    деталям (`_сверка_изменилась`). Без слепка этот путь молча обрывается, и тест идёт
    дорогой, которой на точке не бывает."""
    snap, _ = reference.load_bundle(os.path.join(HERE, "fixtures_real", "эталоны", архив),
                                    loads=snapshot.loads)
    snap.setdefault("panic", {"проверено": True, "panic_full": False, "полных": 0,
                              "паник_всего": 0})
    return _отчёт(архив), snap


def _тест_прошёл(окно, **ответы):
    """Тест на телефоне клиента вернулся с результатом. Без него сделку не отправить —
    отдельный шлюз, он проверяется своими тестами ниже."""
    from pintel_core import phonetest
    данные = {k: phonetest.ОК for k in phonetest.КЛЮЧИ}
    данные.update(ответы)
    окно._тест_с_телефона(данные)


def _медиа_собраны(окно):
    """Фото и видео дошли до бота. Касса узнаёт об этом от сервера (он читает базу Оценки) —
    без них кнопка «Отправить в Оценку» не нажимается, и это отдельный шлюз со своим
    тестом."""
    окно.s_work.set_медиа({"известно": True, "начали": True, "фото": 4, "видео": True,
                           "готово": True})


def _через_бота(окно, monkeypatch):
    """Сервер посылку не принял — касса уходит запасным путём, карточкой в Telegram.

    Главный путь теперь другой: посылка идёт на наш сервер, он кладёт её в таблицу обмена,
    и сделку создаёт сам бот. Но запасной обязан работать — им живут точки, у которых
    сервера под рукой нет, — и тесты карточки смотрят именно на него.
    """
    monkeypatch.setattr(окно.client, "отправить_посылку",
                        lambda код, посылка: {"принято": False, "почему": "в тесте сервера нет"})


def _через_сервер(окно, monkeypatch):
    """Главный путь: ловим посылку, которую касса отдаёт серверу. → куда она попала."""
    поймано = {}

    def принять(код, посылка):
        поймано.update(код=код, посылка=посылка)
        return {"принято": True}

    monkeypatch.setattr(окно.client, "отправить_посылку", принять)
    return поймано


def _детали_сверены(окно, **ответы):
    """Сотрудник сверил с экраном телефона те детали, про которые Apple смолчала.

    Касса спрашивает по каждой и без ответа сделку не пускает (владелец, 24.11.2026).
    По умолчанию отвечаем «в списке нет» — так выглядит чистый аппарат."""
    блок = окно.s_work.сверка
    пока = 0
    while len(блок.ответы) < len(блок.спросить) and пока < 20:
        ключ = блок.спросить[блок.номер][0]
        блок._ответ(ответы.get(ключ, "absent"))
        пока += 1
    окно.s_work._проверить()


def _руками_отмечено(окно, **ответы):
    """Проверки руками отмечены на экране кассы — ещё один шлюз со своим тестом ниже."""
    from pintel_core.external import ocenka_media
    окно.s_work.ручная = {k: ответы.get(k, True) for k in ocenka_media.КЛЮЧИ}
    окно.s_work._нарисовать_ручную()
    окно.s_work._проверить()


def _чистый_без_теста(окно):
    """То же, но без теста на телефоне: он — отдельный шлюз, и его проверяют свои тесты."""
    окно.cfg.setdefault("ocenka_bot", "")
    окно.cfg["ocenka_bot"] = окно.cfg["ocenka_bot"] or "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _руками_отмечено(окно)
    _медиа_собраны(окно)


def _чистый(окно):
    """Довести окно до состояния «телефон прочитан, аппарат чистый»: анкета заполнена
    («б/у в нормальном состоянии»), проверка прошла."""
    окно.cfg.setdefault("ocenka_bot", "")
    окно.cfg["ocenka_bot"] = окно.cfg["ocenka_bot"] or "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    _медиа_собраны(окно)


@pytest.mark.parametrize("вход,ждём", [
    ("8 705 883 79 53", "+77058837953"),
    ("+7 705 883 79 53", "+77058837953"),
    ("7058837953", "+77058837953"),
    ("87058837953", "+77058837953"),
    ("12345", ""),
    ("", ""),
])
def test_phone_is_normalised_before_the_deal(вход, ждём):
    """Телефон клиента уходит в Оценку как есть и по нему ищется клиент — формат должен
    быть один, как бы сотрудник его ни набрал."""
    assert ui_deal.нормальный_телефон(вход) == ждём


def test_deal_starts_with_the_intake_then_one_window(окно):
    """«Начать оценку» открывает анкету — состояние и клиент до кабеля, как у продавца в
    боте. Дальше одно рабочее окно: проверка, поля клиента и медиа на одном месте."""
    assert окно.state == "idle" and окно.stack.currentWidget() is окно.s_main
    окно.начать_сделку()
    # первым — «кто оценивает»: QR, по которому бот Оценки привязывает сделку к сотруднику
    assert окно.state == "link" and окно.stack.currentWidget() is окно.s_link
    окно._привязка_готова("Асылбек Н.")
    assert окно.state == "intake" and окно.stack.currentWidget() is окно.s_start
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    assert окно.state == "work" and окно.stack.currentWidget() is окно.s_work
    assert окно.stack.count() == 7, \
        "ожидание, привязка, анкета, работа плюс токен, меню администратора и скрытый режим МойСклада"


def test_the_intake_does_not_demand_the_client_before_the_phone_is_read(окно):
    """Имя и телефон на анкете — не ворота (владелец, 10.12.2026): кто не сдаёт, контакта
    может не оставить, а требовать его до цены незачем. Нужны они тому, кто сдаёт или
    подумает — это спросит окно сделки. Набранный неверно телефон анкета всё же не пропускает,
    а что клиента можно вписать в конце, написано над полями."""
    окно.начать_сделку()
    окно._привязка_готова("Асылбек Н.")
    а = окно.s_start
    assert not а.b_далее.isEnabled(), "состояние не выбрано"
    а.кнопки["норма"].setChecked(True)
    assert а.b_далее.isEnabled() and а._чего_не_хватает() == []
    а.телефон.setText("12345")
    assert not а.b_далее.isEnabled() and "набран неверно" in " ".join(а._чего_не_хватает())
    а.телефон.clear()
    а._далее()
    assert окно.state == "work" and окно.s_work.имя.text() == "" and окно.s_work.данные()["телефон"] == ""
    assert "можно вписать в конце" in ui_start.ПОДСКАЗКА_КЛИЕНТ.lower()


def test_client_is_taken_before_the_phone_is_read(окно):
    """Имя и телефон записаны до кабеля и уже стоят в окне сделки. Отправить до результата
    всё равно нельзя — сделку не из чего собрать."""
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    assert окно.s_work.имя.text() == "Зама" and окно.s_work.данные()["телефон"] == "+77058837953"
    assert not окно.s_work.b_отправить.isEnabled()          # результата ещё нет
    assert "в нормальном состоянии" in окно.s_work.состояние.text()
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    assert not окно.s_work.b_отправить.isEnabled()          # теста на телефоне ещё не было
    _тест_прошёл(окно)
    assert not окно.s_work.b_отправить.isEnabled()          # и фото с видео ещё не дошли
    _медиа_собраны(окно)
    assert not окно.s_work.b_отправить.isEnabled()          # проверок руками ещё нет
    _руками_отмечено(окно)
    assert окно.s_work.b_отправить.isEnabled()
    assert окно.статус_сделки == "Не был в ремонте" and окно.переклассификация is None


def test_clean_phone_fills_the_window(окно):
    """Чистый аппарат: шапка с моделью, цена подставлена, SIM её словарём, код для медиа."""
    _чистый(окно)
    assert окно.state == "work"
    assert "iPhone 14 Pro" in окно.s_work.аппарат.text()
    assert окно.s_work.данные()["sim"] == "Стандарт" and окно.s_work.лоток.isChecked()
    # лоток — галочка рядом с коробкой и шнуром; сняли — в Оценку уйдёт «E-sim»
    окно.s_work.лоток.setChecked(False)
    assert окно.s_work.данные()["sim"] == "E-sim"
    окно.s_work.лоток.setChecked(True)
    assert окно.код_медиа and окно.s_work.код.text() == окно.код_медиа


def test_a_long_warning_wraps_instead_of_being_cut(окно):
    """Длинную строку «Внимание» край карточки обрезал на полуслове (снимок с точки
    12.11.2026: «Apple: аккумулятор требует обслуживания (износ, деталь р»)."""
    from PySide6.QtWidgets import QLabel

    rep = _отчёт("эталон_iPhone-12_iOS18.7.8.zip")
    длинная = "Apple: аккумулятор требует обслуживания (износ, деталь при этом оригинальная)"
    rep["внимание"] = ["износ батареи: здоровье 79%", длинная]
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": rep, "client_id": "x"})
    _детали_сверены(окно)
    сетка = окно.s_work.итоги
    подписи = {w.text(): w for w in (сетка.itemAt(i).widget() for i in range(сетка.count()))
               if isinstance(w, QLabel)}
    assert подписи[длинная].wordWrap(), "длинная строка переносится"
    assert not подписи["износ батареи: здоровье 79%"].wordWrap(), "короткие стоят как стояли"


def test_repaired_phone_is_reclassified_not_refused(окно):
    """«Б/у в нормальном состоянии», а кабель нашёл замену: сделка не отказ, а «Телефон был
    в ремонте» — уйдёт админу на ручную оценку вместо автоцены. На плашке — на что и почему,
    с КАНАЛОМ и деталью: оценщик сверяет это с экраном телефона."""
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-15-Pro_iOS26.6.1.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    _медиа_собраны(окно)
    assert окно.s_work.b_отправить.isEnabled() and окно.код_медиа
    assert окно.статус_сделки == "Ранее был в ремонте"
    # на экране — новое состояние и ничего больше; причина уходит оценщику, а не в плашку
    текст = окно.s_work.состояние.text()
    assert "был в ремонте" in текст and "изменено" not in текст and "Экран" not in текст
    причина = окно.переклассификация
    assert ("по данным Apple" in причина or "по кабелю" in причина) and "Экран" in причина


def test_repair_chosen_by_hand_is_not_argued_with(окно):
    """Сотрудник выбрал «был в ремонте» — чистый по кабелю аппарат это не отменяет."""
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "состояние": "ремонт", "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    assert окно.статус_сделки == "Ранее был в ремонте" and окно.переклассификация is None
    assert "изменено" not in окно.s_work.состояние.text()


def test_phone_plugged_during_the_intake_waits(окно):
    """Телефон подключили раньше анкеты — читать его рано: сначала состояние и клиент."""
    from pintel_core.devicelink.connect import READY
    окно.начать_сделку()
    запуски = []
    окно.start_check = lambda: запуски.append(1)
    окно.on_tick(READY, "", 1)
    assert not запуски and окно.state == "link"             # даже привязка ещё не пройдена
    окно._привязка_готова("Асылбек Н.")
    окно.on_tick(READY, "", 1)
    assert not запуски and окно.state == "intake"
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    assert запуски == [1]                                       # анкета заполнена — читаем


def test_sealed_phone_goes_by_imei_without_the_cable(окно, monkeypatch):
    """Запечатанный: IMEI с коробки → база IMEI (служба для запечатанных) → реестр РФС →
    сделка. Кабель не трогаем, коробка и шнур на месте, состояние — «Прочее»."""
    from PySide6.QtWidgets import QApplication
    from pintel_core.devicelink.connect import READY
    from pintel_kiosk import worker
    окно.cfg.update({"ocenka_bot": "PintelOlxBot"})
    службы = []

    def sickw(imei, services=None):
        службы.append(list(services or []))
        return {"модель": "iPhone 15 Pro", "объём_гб": 256, "цвет": "натуральный титан",
                "активация": "Not Activated", "активирован": False, "в_чёрном_списке": False,
                "все_поля": {}}

    окно.client.sickw = sickw
    monkeypatch.setattr(worker.rfs, "проверить", lambda imeis, cache_dir=None, proxy=None, **kw: [
        {"imei": i, "verdict": "verified", "status_text": "Верифицирован", "deadline": None, "text": "ок", "ok": True}
        for i in imeis])
    окно.начать_сделку()
    окно.анкета_готова({"состояние": "новый", "имя": "Зама", "телефон": "+77058837953",
                        "imei": ["350585886690250", "350585881725184"]})
    assert окно.sealed is not None and окно.sealed.wait(5000)
    for _ in range(20):                                         # сигналы из потока — через очередь
        QApplication.processEvents()
        if окно.last:
            break
    assert окно.last and окно.last.get("запечатанный")
    assert службы == [[147]]                                     # не 61: другая служба
    assert "Запечатанный" in окно.s_work.аппарат.text() and "iPhone 15 Pro" in окно.s_work.аппарат.text()
    # окно в тесте не показано, поэтому isVisible() ложен у всех — смотрим, кого спрятали явно
    assert окно.s_work.шаги["connect"].isHidden() and not окно.s_work.шаги["rfs"].isHidden()
    assert окно.статус_сделки == "Прочее" and окно.код_медиа
    d = окно.s_work.данные()
    assert d["коробка"] and d["шнур"] and d["sim"] == "Стандарт"
    assert "SIM-лоток" in окно.s_work.sim_подпись.text() and not окно.s_work.sim_подпись.isHidden(), \
        "у запечатанного лоток по кабелю не узнать — экран просит отметить"
    запуски = []
    окно.start_check = lambda: запуски.append(1)
    окно.on_tick(READY, "", 1)
    assert not запуски, "запечатанный кабелем не читается"


def test_a_sealed_phone_without_a_storage_size_from_the_imei_base_takes_it_from_the_box(окно, monkeypatch):
    """12.12.2026, точка 7/12: по новому iPhone 17 база IMEI ответила «iPhone 17» — без объёма
    и без цвета. Цвет сотрудник выбрал кнопкой, а объём ввести было негде: касса ждала его
    только от базы, посылку было не собрать («не хватает: объём памяти»), и телефон
    оформляли в боте руками. Теперь объём берут с коробки кнопкой, и это слово, как цвет,
    записывается в нашу оценку и едет оценщику."""
    from PySide6.QtWidgets import QApplication
    from pintel_core.external import ocenka
    from pintel_kiosk import worker
    окно.cfg.update({"ocenka_bot": "PintelOlxBot"})
    окно.client.sickw = lambda imei, services=None: {
        "модель": "iPhone 17", "модель_строка": "iPhone 17", "объём_гб": None, "цвет": None,
        "активация": "Not Activated", "активирован": False, "в_чёрном_списке": False, "все_поля": {}}
    monkeypatch.setattr(worker.rfs, "проверить", lambda imeis, cache_dir=None, proxy=None, **kw: [
        {"imei": i, "verdict": "verified", "status_text": "Верифицирован", "deadline": None, "text": "ок", "ok": True}
        for i in imeis])
    окно.начать_сделку()
    окно.анкета_готова({"состояние": "новый", "имя": "Зама", "телефон": "+77058837953",
                        "imei": ["350585886690250", "350585881725184"]})
    assert окно.sealed is not None and окно.sealed.wait(5000)
    for _ in range(20):
        QApplication.processEvents()
        if окно.last:
            break
    э = окно.s_work
    assert окно.last and окно.last.get("запечатанный")
    assert э.объём_нужен and not э.объём_блок.isHidden(), "кнопки объёма обязаны быть на экране"
    assert э.цвет_нужен and not э.цвет_блок.isHidden()
    assert "объём" in э.ошибка.text().lower() and "sickw" not in э.ошибка.text().lower(), \
        "сотруднику говорят про коробку, а не про настройку службы"
    э._цвет_нажат("WHITE")
    assert not э.b_отправить.isEnabled() and "объём" in э.почему_нельзя().lower()
    assert "коробки" in э._чего_ждём_для_цены()
    with pytest.raises(ocenka.ОшибкаЭкспорта):             # пока объёма нет — посылку не собрать
        окно._собрать_посылку(э.данные(), клиент_нужен=False)

    окно.client.enabled = True
    окно.last["server"] = {"id": 77}
    дослано = {}
    monkeypatch.setattr(окно.client, "update_evaluation",
                        lambda ev_id, report, snapshot_patch=None: дослано.update(
                            id=ev_id, report=report, слепок=snapshot_patch))
    э._объём_нажат(256)
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(20):
        QApplication.processEvents()
    assert э.объём_выбран == 256 and э.объём_кнопки[256].isChecked()
    assert "объём" not in э.почему_нельзя().lower()
    assert дослано.get("id") == 77, "объём с коробки обязан дойти до нашей оценки"
    assert дослано["report"]["объём_сотрудником"] == 256 and дослано["слепок"]["объём_сотрудником"] == 256
    посылка = окно._собрать_посылку(э.данные(), клиент_нужен=False)
    assert посылка["сделка"]["model"] == "iPhone 17" and посылка["сделка"]["ddr"] == 256
    assert посылка["сделка"]["color"] == "WHITE"
    строки = посылка.get("не_прочиталось") or []
    assert any("с коробки" in x and "256 ГБ" in x for x in строки), строки
    assert not any("модель или объём" in x for x in строки), строки
    # то же нажатие второй раз сервер не беспокоит
    дослано.clear()
    э._объём_нажат(256)
    assert дослано == {}
    # новая сделка — выбор снят, блока нет
    окно.начать_сделку()
    assert э.объём_выбран is None and э.объём_блок.isHidden() and not э.объём_нужен


def test_a_sealed_phone_whose_storage_the_imei_base_named_asks_nothing(окно, monkeypatch):
    """База назвала объём — кнопок нет, выбирать нечего (слово базы старше)."""
    from PySide6.QtWidgets import QApplication
    from pintel_kiosk import worker
    окно.cfg.update({"ocenka_bot": "PintelOlxBot"})
    окно.client.sickw = lambda imei, services=None: {
        "модель": "iPhone 15 Pro", "объём_гб": 256, "цвет": "натуральный титан",
        "активация": "Not Activated", "активирован": False, "в_чёрном_списке": False, "все_поля": {}}
    monkeypatch.setattr(worker.rfs, "проверить", lambda imeis, cache_dir=None, proxy=None, **kw: [])
    окно.начать_сделку()
    окно.анкета_готова({"состояние": "новый", "имя": "Зама", "телефон": "+77058837953",
                        "imei": ["350585886690250"]})
    assert окно.sealed is not None and окно.sealed.wait(5000)
    for _ in range(20):
        QApplication.processEvents()
        if окно.last:
            break
    э = окно.s_work
    assert not э.объём_нужен and э.объём_блок.isHidden() and э.данные()["объём"] is None
    посылка = окно._собрать_посылку(э.данные(), клиент_нужен=False)
    assert посылка["сделка"]["ddr"] == 256
    assert not any("с коробки" in x for x in (посылка.get("не_прочиталось") or []))


def test_send_needs_the_client(окно):
    """Без имени и телефона сделку не создать — кнопка должна быть недоступна, а не
    выдавать ошибку после нажатия. Цену не спрашиваем вовсе: её считает бот."""
    _чистый(окно)
    assert not окно.s_work.b_отправить.isEnabled()
    окно.s_work.имя.setText("Зама")
    assert not окно.s_work.b_отправить.isEnabled()
    окно.s_work.телефон.setText("12345")                    # не телефон
    assert not окно.s_work.b_отправить.isEnabled()
    окно.s_work.телефон.setText("8 705 883 79 53")
    assert окно.s_work.b_отправить.isEnabled()
    # Цену на кассе не ВВОДЯТ: её называет бот, касса только показывает. Поля для неё нет.
    # Единственное поле с деньгами — «за сколько хотел клиент» у причины «не сошлись в
    # цене»: это не цена сделки, а слова клиента для прайса.
    from PySide6.QtWidgets import QLineEdit
    поля = [w.placeholderText().lower() for w in окно.s_work.findChildren(QLineEdit)]
    assert not any("цен" in п or "₸" in п for п in поля), "поля цены в окне быть не должно"
    assert "сколько хотел клиент" in поля


def test_media_code_is_made_on_the_point(окно):
    """Код придумываем на месте: в базу Оценки с точки хода нет, строку по нему заведёт
    сам бот, когда сотрудник откроет ссылку."""
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.новый_код_медиа()
    assert окно.код_медиа and окно.s_work.код.text() == окно.код_медиа
    assert f"?start=p{окно.код_медиа}" in окно.s_work.адрес_бота       # он в QR, на экране его нет


def test_media_without_config_says_so(окно):
    """Не задан бот — сотрудник читает причину, а не смотрит на пустой QR."""
    окно.новый_код_медиа()
    assert "ocenka_bot" in окно.s_work.медиа.text() and окно.код_медиа == ""


def test_export_without_bot_settings_says_so_instead_of_silence(окно):
    """Не заданы токен и чат — сотрудник должен это прочитать, а не нажимать впустую."""
    окно.last = {"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip")}
    окно.отправить_в_оценку({"имя": "Зама", "телефон": "+77058837953",
                             "sim": "Стандарт", "коробка": True, "шнур": True, "комментарий": ""})
    assert "ocenka_bot_token" in окно.s_work.ошибка.text()


def test_export_sends_the_payload_to_the_bot(окно, monkeypatch):
    """Что уходит боту: посылка с кодом, ценой и клиентом — и ничего про медиа."""
    import httpx
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    ушло = {}

    def фейк(url, data=None, files=None, timeout=None):
        ушло.update(url=url, data=data, files=files)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    _через_бота(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", фейк)
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)                      # отправка идёт в отдельном потоке
    assert ушло, "посылка не ушла: " + окно.s_work.ошибка.text()
    посылка = json.loads(ушло["files"]["document"][1].decode("utf-8"))
    assert посылка["код"] == окно.код_медиа
    assert посылка["сделка"]["model"] == "iPhone 14 Pro"
    # цены в посылке нет вовсе: её считает Оценка по своему прайсу
    assert "price_grade_auto" not in посылка["сделка"]
    assert посылка["клиент"]["телефон"] == "+77058837953"
    assert "Киоск 16/38" in посылка["сделка"]["comment_ocenka"]
    # состояние — её кнопка, выбранная до диагностики; чистый аппарат её не меняет → автоцена
    assert посылка["состояние"] == "📱 Б/у телефон в нормальном состоянии"
    assert посылка["сделка"]["phone_status"] == "Не был в ремонте" and "переклассификация" not in посылка
    assert посылка["сделка"]["comment_ocenka"].startswith("Состояние: 📱")


def test_sealed_export_sends_her_new_phone_fields(окно, monkeypatch):
    """Запечатанный уходит в Оценку как её «Запечатанный (новый)»: Прочее, батарея новая,
    модель и объём из базы IMEI."""
    import httpx
    from pintel_core.analysis import sealed
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    окно.начать_сделку()
    окно.анкета = {"состояние": "новый", "имя": "Зама", "телефон": "+77058837953",
                   "imei": ["350585886690250"]}
    окно.state = "work"
    окно.s_work.режим(True, ["350585886690250"])
    rep = sealed.build({"модель": "iPhone 15 Pro", "объём_гб": 256, "цвет": "натуральный титан",
                        "в_чёрном_списке": False, "активация": "Not Activated"}, ["350585886690250"],
                       [{"imei": "350585886690250", "verdict": "verified", "ok": True}])
    окно.on_sealed_done({"report": rep, "client_id": "box-1", "запечатанный": True,
                         "server": {"номер": 1, "локально": True}})
    _медиа_собраны(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    ушло = {}

    def фейк(url, data=None, files=None, timeout=None):
        ушло.update(url=url, data=data, files=files)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    _через_бота(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", фейк)
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    assert ушло, "посылка не ушла: " + окно.s_work.ошибка.text()
    посылка = json.loads(ушло["files"]["document"][1].decode("utf-8"))
    сд = посылка["сделка"]
    assert сд["model"] == "iPhone 15 Pro" and сд["ddr"] == 256 and сд["color"] == "NATURAL"
    assert сд["phone_status"] == "Прочее" and сд["akb"] == "100 (0-30)" and сд["box"] and сд["cord"]
    assert посылка["состояние"] == "📦 Запечатанный (новый)"
    assert "коробку не вскрывали" in посылка["тест_пропущен"], \
        "теста на телефоне у запечатанного быть не может, но пропуск обязан быть записан"
    assert посылка["рфс"][0]["статус"] == "верифицирован"
    assert "Запечатанный" in ушло["data"]["caption"] and "РФС 350585886690250: верифицирован" in ушло["data"]["caption"]


def test_sent_deal_shows_the_code_and_opens_printing(окно):
    """Номер сделки присваивает Оценка при подтверждении, обратного канала нет — на экране
    и в чеке наш код."""
    _чистый(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    окно.сделка_ушла({"код": окно.код_медиа, "message_id": 42})
    assert окно.s_work.номер.text() == окно.код_медиа
    assert окно.s_work.b_печать.isEnabled() and not окно.s_work.b_отправить.isEnabled()
    assert окно.сделка["клиент"] == "Зама" and окно.сделка["сотрудник"] == "Асылбек"


def _этапы_пройдены() -> dict:
    """Тест и проверки руками для чека: без них сертификат не печатается (19.11.2026).

    Сертификат обещает покупателю полную проверку, и напечатанный до теста он показывал бы
    пустой блок проверок."""
    from pintel_core import phonetest
    from pintel_core.external import ocenka_media
    return {"тест": {к: phonetest.ОК for к in phonetest.КЛЮЧИ},
            "ручная": {к: True for к in ocenka_media.КЛЮЧИ}}


def test_receipt_is_written_and_named_by_deal(окно, tmp_path, monkeypatch):
    """Чек складывается файлом — его печатает сотрудник из окна просмотра."""
    monkeypatch.setattr(kapp, "data_dir", lambda: str(tmp_path))
    os.makedirs(tmp_path / "out", exist_ok=True)
    окно.last = {"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip")}
    окно.сделка = {"номер": "7KQ4M", "клиент": "Зама",
                   "телефон": "+77058837953", "сотрудник": "Асылбек", "точка": "16/38",
                   "коробка": True, "шнур": False, **_этапы_пройдены()}
    monkeypatch.setattr(kapp.os, "startfile", lambda p: None, raising=False)
    окно.напечатать_чек()
    файл = tmp_path / "out" / "сертификат_7KQ4M.html"
    assert файл.is_file()
    текст = файл.read_text(encoding="utf-8")
    assert "iPhone 14 Pro" in текст and "Зама" in текст
    assert "Сертификат диагностики" in текст and "Сертификат сохранён" in окно.s_work.итог_текст.text()
    assert окно.s_work.b_печать.text() == "Печать сертификата"
    assert "₸" not in текст, "цены на чеке быть не должно — её называет Оценка"


# ---------------------------------------------------------------- тест на телефоне клиента

def test_the_deal_waits_for_the_phone_test(окно):
    """Кабель не нажмёт на экран, не послушает динамик и не посмотрит в камеру. Поэтому
    сделку нельзя отправить, пока телефон клиента не прогнал тест по QR с этого экрана, и
    сотрудник читает, чего именно не хватает, а не гадает, почему кнопка серая."""
    from pintel_core import phonetest
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    _чистый_без_теста(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    assert not окно.s_work.b_отправить.isEnabled()
    мешает = окно.s_work.почему_нельзя()
    assert "тест на телефоне" in мешает.lower() and "Сенсор" in мешает
    # пришла половина теста — всё ещё нельзя: «не проверили» это не «в порядке»
    окно._тест_с_телефона({"sensor": phonetest.ОК, "screen": phonetest.ПРОПУСК})
    assert not окно.s_work.b_отправить.isEnabled()
    assert "Динамик" in окно.s_work.почему_нельзя()
    _тест_прошёл(окно)
    assert окно.s_work.b_отправить.isEnabled() and окно.s_work.почему_нельзя() == ""


def test_a_failed_phone_test_is_seen_and_goes_into_the_deal(окно, monkeypatch):
    """Глухой динамик и чёрная камера видны только так. Результат виден сотруднику сразу и
    уходит в сделку: по нему бот снимает автоцену и пишет причину оценщику."""
    import httpx
    from pintel_core import phonetest
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый_без_теста(окно)
    _тест_прошёл(окно, speaker=phonetest.ПЛОХО, camera_back=phonetest.ПЛОХО)
    assert "Динамик" in окно.s_work.ошибка.text() and "Камера сзади" in окно.s_work.ошибка.text()
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    ушло = {}
    _через_бота(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda url, data=None, files=None, timeout=None:
                        (ушло.update(files=files),
                         httpx.Response(200, json={"ok": True, "result": {"message_id": 1}}))[1])
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    посылка = json.loads(ушло["files"]["document"][1].decode("utf-8"))
    assert посылка["тест_телефона"]["speaker"] == "fail"
    assert посылка["тест_телефона"]["sensor"] == "ok"
    # и в карточке, которую оценщик подтверждает в Telegram, это написано словами
    assert "НЕ ПРОШЛИ: Динамик" in посылка["сделка"]["comment_ocenka"]


def test_the_phone_test_cannot_be_skipped(окно):
    """Кнопку «Нет в нашей сети» владелец убрал: пропустить тест на телефоне нельзя, и без
    его результата сделка не уходит. Страница теста открывается с любого интернета, так что
    «телефон не в нашей сети» причиной больше не бывает."""
    from PySide6.QtWidgets import QLabel, QPushButton
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый_без_теста(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    э = окно.s_work
    assert not э.b_отправить.isEnabled()                    # теста не было
    assert not hasattr(окно, "тест_не_будет") and not hasattr(э, "пропустить_тест")
    страница = э.правая.widget(ui_deal.СТР_ТЕСТ)
    assert [b.text() for b in страница.findChildren(QPushButton)] == ["Другой код"]
    слова = " ".join(l.text() for l in страница.findChildren(QLabel)) + э.почему_нельзя()
    assert "нашей сети" not in слова
    assert "Нужен тест на телефоне" in э.почему_нельзя()
    _тест_прошёл(окно)
    assert э.b_отправить.isEnabled()                        # тест пройден — работать можно


def test_another_code_does_not_throw_away_a_test_already_being_taken(окно, monkeypatch):
    """«Другой код» нажали, а клиент уже открыл страницу по прошлому QR и проходит тест на
    ней. Его результат касса обязана принять: заставлять клиента проходить тест второй раз
    только потому, что на экране сменился код, нельзя. А вот после готового результата
    «Другой код» значит «тест заново» — и прежние коды в счёт уже не идут."""
    from pintel_core import phonetest
    окно.client.enabled = True
    _сразу(окно, monkeypatch)
    monkeypatch.setattr(окно.client, "открыть_тест",
                        lambda токен, ev_id=None: f"https://kiosk.pintelkz.com/t/{токен}")
    ответы = {}
    monkeypatch.setattr(окно.client, "результат_теста", lambda токен: ответы.get(токен, {}))
    monkeypatch.setattr(окно.client, "медиа", lambda код: {"известно": True, "начали": False})
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    первый = окно.код_теста
    окно._привязка_готова("Асылбек Н.")
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    окно.новый_код_теста()                                  # «Другой код»
    второй = окно.код_теста
    assert второй != первый and окно.коды_теста == [первый, второй]
    ответы[первый] = {k: phonetest.ОК for k in phonetest.КЛЮЧИ}   # тест прошли по первому QR
    окно._спросить_тест()
    assert окно.s_work._тест_закрыт() and окно.тест_телефона

    # результат есть; «Другой код» теперь — это тест заново, старый ответ не подставляется
    окно.новый_код_теста()
    assert окно.коды_теста == [окно.код_теста] and not окно.s_work._тест_закрыт()
    окно._спросить_тест()
    assert not окно.s_work._тест_закрыт(), "прошлый результат не должен закрыть новый тест"

    # новая сделка — коды прошлой в неё не идут
    окно.go_home()
    окно.начать_сделку()
    assert окно.коды_теста == [окно.код_теста] and первый not in окно.коды_теста


def test_the_kiosk_lan_address_is_not_shown_while_the_domain_is_asked(окно, monkeypatch):
    """Пока сервер не дал адрес на домене, QR на экране нет: адрес самой кассы открывается
    только с её Wi-Fi, и телефон, успевший его считать, грузил бы страницу без конца.
    Сервер не ответил — код кассы показываем, но говорим словами, что нужен Wi-Fi точки."""
    from pintel_kiosk.client import ServerError
    окно.client.enabled = True
    monkeypatch.setattr(kapp.phoneweb, "адрес_в_сети", lambda: "192.168.1.50")
    отложено = []
    monkeypatch.setattr(окно, "_run", lambda fn, ok=None, err=None: отложено.append((fn, ok, err)))
    окно.новый_код_теста()
    э = окно.s_work
    assert э.qr_тест.pm is None and э.тест_ссылка.text() == "", "адрес кассы показали до ответа"
    assert "Готовим код" in э.тест_подсказка.text()
    fn, ok, err = отложено.pop()
    ok(f"https://kiosk.pintelkz.com/t/{окно.код_теста}")
    assert "kiosk.pintelkz.com" in э.тест_ссылка.text() and э.qr_тест.pm is not None
    assert э.тест_подсказка.text() == ui_deal.ПОДСКАЗКА_ТЕСТА

    окно.новый_код_теста()
    fn, ok, err = отложено.pop()
    err(str(ServerError("нет связи с сервером")))
    assert "192.168.1.50" in э.тест_ссылка.text() and окно.тест_через_сервер is False
    assert "Wi-Fi точки" in э.тест_подсказка.text()


def test_every_deal_gets_its_own_one_time_link(окно):
    """Код теста свой на каждую сделку, и прошлая ссылка перестаёт работать: в сети точки
    стоят и другие телефоны, подбросить результат в чужую сделку они не должны."""
    окно.начать_сделку()
    первый = окно.код_теста
    assert первый
    окно.начать_сделку()
    assert окно.код_теста and окно.код_теста != первый
    окно.go_home()
    assert окно.код_теста == ""                                  # сделка закрыта — ссылки нет


def test_the_test_goes_through_our_domain_when_the_server_is_there(окно, monkeypatch):
    """С сервером ссылку на тест даёт домен: там HTTPS, и телефон пускает страницу к
    микрофону (по локальной сети Safari этого не разрешает). Результат ложится в базу, и
    касса забирает его опросом — сам он к ней не придёт."""
    from pintel_core import phonetest
    from pintel_kiosk.client import ServerError
    окно.client.enabled = True
    monkeypatch.setattr(окно.client, "открыть_тест",
                        lambda токен, ev_id=None: f"https://kiosk.pintelkz.com/t/{токен}")
    monkeypatch.setattr(окно.client, "результат_теста", lambda токен: {})
    окно.новый_код_теста()
    assert len(окно.код_теста) == 16
    for поток in окно.tasks:                              # домен спрашивается в отдельном потоке:
        поток.wait(5000)                                  # сделка начинается с нажатия, окно ждать не может
    for _ in range(50):
        QApplication.processEvents()
    assert окно.тест_через_сервер
    assert "kiosk.pintelkz.com" in окно.s_work.тест_ссылка.text()
    assert окно.тест_опрос.isActive()
    окно.state = "work"                                   # опрос идёт, только пока идёт сделка

    # телефон ещё не ответил — опрос ничего не меняет
    окно._спросить_тест()
    окно.tasks[-1].wait(5000)
    assert not окно.s_work._тест_закрыт()
    monkeypatch.setattr(окно.client, "результат_теста",
                        lambda токен: {k: phonetest.ОК for k in phonetest.КЛЮЧИ})
    окно._тест_спрашиваем = False
    окно._спросить_тест()
    окно.tasks[-1].wait(5000)
    for _ in range(50):                                   # сигнал приходит в поток окна
        QApplication.processEvents()
    assert окно.s_work._тест_закрыт() and not окно.тест_опрос.isActive()

    # сервер не ответил — остаётся мини-сервер в киоске, шаг не отменяется
    def падает(токен, ev_id=None):
        raise ServerError("нет связи с сервером")

    monkeypatch.setattr(окно.client, "открыть_тест", падает)
    окно.новый_код_теста()
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(50):
        QApplication.processEvents()
    assert окно.тест_через_сервер is False and not окно.тест_опрос.isActive()


def test_the_receipt_carries_a_link_to_itself(окно, monkeypatch):
    """Чек на бумаге несёт QR на тот же чек на домене: бумага теряется, ссылка остаётся.
    И тот же чек дописывается в сохранённую оценку — иначе в общей базе аппарат остался бы
    без того, чем кончилась сделка."""
    import httpx
    from pintel_core import receipt
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый(окно)
    окно.client.enabled = True
    окно.last["server"] = {"id": 77, "номер": 5, "ссылка_чека": "https://kiosk.pintelkz.com/check/abc"}
    дослано = {}
    monkeypatch.setattr(окно.client, "update_evaluation",
                        lambda ev_id, report, snapshot_patch=None: дослано.update(id=ev_id, report=report))
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _через_бота(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda url, data=None, files=None, timeout=None:
                        httpx.Response(200, json={"ok": True, "result": {"message_id": 1}}))
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    for _ in range(50):
        QApplication.processEvents()
    assert окно.сделка["ссылка"] == "https://kiosk.pintelkz.com/check/abc"
    бумага = receipt.html(окно.сделка, окно.last["report"])
    # на бумаге — только сам QR: адрес и пояснение рядом с ним владелец с листа убрал
    assert "<svg" in бумага and "check/abc" not in бумага
    assert receipt.html({**окно.сделка, "ссылка": ""}, окно.last["report"]).count("<svg") == 0
    for поток in окно.tasks:
        поток.wait(5000)
    assert дослано.get("id") == 77 and дослано["report"]["чек"]["клиент"] == "Зама"


# ---------------------------------------------------------------- токен точки и меню администратора

@pytest.fixture
def окно_без_токена(monkeypatch, tmp_path):
    """Первый запуск на новой точке: токена нет, настроек с сервера тоже."""
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(kapp.Poller, "run", lambda self: None)
    monkeypatch.setattr(kapp.NetThread, "run", lambda self: None)
    monkeypatch.setattr(kapp.config, "data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(kconfig, "data_dir", lambda: str(tmp_path))
    w = kapp.KioskWindow({**kconfig.УМОЛЧАНИЯ, "server": kconfig.СЕРВЕР, "token": ""})
    yield w
    for поток in (w.poller, w.net):
        поток.stop()
        поток.wait(2000)
    w.close()
    w.deleteLater()


def test_the_first_launch_asks_for_the_point_token(окно_без_токена, monkeypatch):
    """На точке не настраивают ничего, кроме токена, и спрашивают его здесь, а не в файле.
    Токен проверяется сразу: сказать «не подошёл» надо у стойки, а не молчанием на первом
    же аппарате."""
    окно = окно_без_токена
    assert окно.stack.currentWidget() is окно.s_token
    окно.открыть_меню()
    assert окно.stack.currentWidget() is окно.s_token, "пока нет токена, меню не открываем"

    # на первом экране выбирают точку из списка: это магазины Оценки с теми же id
    окно.s_token.показать_точки([{"id": 14, "название": "16/38 Pintel", "литера": "U"},
                                 {"id": 19, "название": "Апорт", "литера": "Z"}])
    assert len(окно.s_token.кнопки) == 2
    окно.s_token._выбрать({"id": 19, "название": "Апорт"})

    ответ = {"точка": "Апорт", "точка_id": 19,
             "настройки": {"point": "Апорт", "staff_name": "Асылбек", "ocenka_bot": "PintelOlxBot"}}
    monkeypatch.setattr(окно.client, "config", lambda: ответ)
    окно.s_token.поле.setText("pk_новый_токен")
    окно.s_token._принять()
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(50):
        QApplication.processEvents()

    assert окно.client.token == "pk_новый_токен" and окно.client.enabled
    assert kconfig.токен() == "pk_новый_токен", "токен переживёт перезапуск и обновление"
    assert kconfig.точка_id() == 19, "id точки = id магазина в Оценке, он поедет в сделку"
    assert окно.stack.currentWidget() is окно.s_main
    # надпись в углу — ровно то, что в базе, а не то, что кто-то вписал в файл
    assert "Апорт" in окно.s_main.point_label.text()
    assert окно.cfg["ocenka_bot"] == "PintelOlxBot"      # настройки пришли с сервера и сохранены
    assert kconfig.load()["point"] == "Апорт"


def test_a_wrong_token_says_so_instead_of_silence(окно_без_токена, monkeypatch):
    """Опечатались в токене — об этом говорят на экране сразу."""
    окно = окно_без_токена
    from pintel_kiosk.client import ServerError

    def падает():
        raise ServerError("сервер ответил 401: Нет токена точки")

    monkeypatch.setattr(окно.client, "config", падает)
    окно.s_token._выбрать({"id": 19, "название": "Апорт"})
    окно.новый_токен(19, "pk_чужой")
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(50):
        QApplication.processEvents()
    assert окно.stack.currentWidget() is окно.s_token
    assert "Не подошёл" in окно.s_token.ошибка.text()


def test_the_admin_menu_is_hidden_behind_a_key_combination(окно, monkeypatch):
    """Меню администратора не видно с экрана: у стойки стоит клиент. Открывается
    сочетанием клавиш, и в нём же меняют токен, когда точку перевыпустили."""
    окно.открыть_меню()
    assert окно.stack.currentWidget() is окно.s_admin
    подписи = окно._сведения()
    assert подписи["Сервер"] == окно.client.base and подписи["Токен"].endswith("…")
    окно.закрыть_меню()
    assert окно.stack.currentWidget() is окно.s_main


def test_the_deal_carries_the_shop_id_of_ocenka(окно, monkeypatch):
    """Точка у нас — это магазин Оценки с тем же id, и программа кладёт его прямо в посылку.
    Поэтому в боте точку больше не спрашивают: он берёт готовый shop_id."""
    import httpx
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001", "point_id": 14, "point": "16/38 Pintel"})
    _чистый(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    ушло = {}
    _через_бота(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda url, data=None, files=None, timeout=None:
                        (ушло.update(files=files),
                         httpx.Response(200, json={"ok": True, "result": {"message_id": 1}}))[1])
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    посылка = json.loads(ушло["files"]["document"][1].decode("utf-8"))
    assert посылка["shop_id"] == 14 and посылка["точка"] == "16/38 Pintel"


# ---------------------------------------------------------------- фото и видео в боте

def test_the_deal_waits_for_the_photos_and_the_video(окно):
    """Порядок сделки: проверка кабелем → тест на телефоне → проверки руками → фото и видео
    в боте → отправка. Пока медиа не собраны, «Отправить в Оценку» не нажимается.

    Раньше карточка уходила в рабочую группу и без них, а отказ прилетал от бота минутой
    позже — с телефоном клиента в руках это значит собирать сделку заново."""
    _чистый_без_теста(окно)
    окно.s_work.set_медиа({})                      # сбрасываем: медиа ещё не спрашивали
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _тест_прошёл(окно)
    assert not окно.s_work.b_отправить.isEnabled()
    assert "Сканируйте QR" in окно.s_work.почему_нельзя()

    # сотрудник открыл ссылку и прислал два фото из четырёх
    окно.s_work.set_медиа({"известно": True, "начали": True, "фото": 2, "видео": False,
                           "готово": False})
    assert not окно.s_work.b_отправить.isEnabled()
    мешает = окно.s_work.почему_нельзя()
    assert "фото: 2 из 4" in мешает and "видео" in мешает

    _медиа_собраны(окно)
    assert окно.s_work.b_отправить.isEnabled() and окно.s_work.почему_нельзя() == ""


def test_if_the_kiosk_cannot_see_the_bot_it_says_so_and_does_not_stop_the_point(окно):
    """Сервер не смог посмотреть в базу Оценки — это «не вижу», а не «медиа нет». Держать
    из-за своей же слепоты точку нельзя: бот всё равно не создаст сделку без видео. Но на
    экране это написано прямо, а не выглядит как «всё в порядке»."""
    _чистый_без_теста(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _тест_прошёл(окно)
    окно.s_work.set_медиа({"известно": False, "почему": "касса не видит базу Оценки"})
    assert окно.s_work.b_отправить.isEnabled()
    подписи = " ".join(окно.s_work.медиа_список.itemAt(i).widget().text()
                       for i in range(окно.s_work.медиа_список.count()))
    assert "не видит" in подписи and "без них бот сделку не создаст" in подписи


def test_without_a_server_the_point_still_works(окно):
    """Касса без связи с сервером спросить про медиа некого. Это не повод остановить
    точку: сделку бот всё равно не создаст без видео, а сотрудник у стойки должен
    работать. На экране при этом написано, что мы не видим бота."""
    _чистый_без_теста(окно)
    окно.client.enabled = False
    окно.новый_код_медиа()                        # новый код завёлся уже без связи
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _тест_прошёл(окно)
    assert окно.s_work.b_отправить.isEnabled()
    assert окно.s_work.медиа_состояние.get("известно") is False


# ---------------------------------------------------------------- проверки руками

def _подписи(список):
    return " ".join(список.itemAt(i).widget().text() for i in range(список.count())
                    if список.itemAt(i).widget() is not None)


def test_the_manual_checks_are_marked_on_the_screen_not_in_the_bot(окно):
    """Кнопки, вибрацию, SIM и следы воды отмечает сотрудник — на экране кассы.

    Раньше их спрашивал бот восемью кнопками в Telegram. Телефон клиента лежит на столе у
    кассы, а не рядом с чатом: переключать кнопки в переписке, держа аппарат в руке, — шаг
    на ровном месте, на котором ещё и ошибались. Теперь это карточка справа, и без всех
    отметок сделка не уходит."""
    from pintel_core.external import ocenka_media
    _чистый_без_теста(окно)
    окно.s_work.ручная = {}                        # сбрасываем: ничего ещё не отмечено
    окно.s_work._нарисовать_ручную()
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _тест_прошёл(окно)
    # на экране ровно наши пункты — и каждый с подсказкой, чем его проверить
    assert set(окно.s_work.пункты_ряды) == set(ocenka_media.КЛЮЧИ)
    assert not окно.s_work.b_отправить.isEnabled()
    мешает = окно.s_work.почему_нельзя()
    assert "Отметьте проверки руками" in мешает and "Кнопки" in мешает
    # отмечаем по одному: нажатие по ряду — ⬜ → ✅
    for ключ in ocenka_media.КЛЮЧИ[:-1]:
        окно.s_work.пункты_ряды[ключ].нажали.emit(ключ)
    assert not окно.s_work.b_отправить.isEnabled(), "последний пункт ещё не отмечен"
    assert "осталось 1" in _подписи(окно.s_work.медиа_список).lower()
    окно.s_work.пункты_ряды[ocenka_media.КЛЮЧИ[-1]].нажали.emit(ocenka_media.КЛЮЧИ[-1])
    assert окно.s_work.b_отправить.isEnabled() and окно.s_work.почему_нельзя() == ""
    assert окно.s_work.данные()["ручная"] == {k: True for k in ocenka_media.КЛЮЧИ}
    # второе нажатие — «не работает», третье снимает отметку: пропустить шаг нечем
    окно.s_work.пункты_ряды["glue"].нажали.emit("glue")
    assert окно.s_work.данные()["ручная"]["glue"] is False
    assert "НЕ работает" in окно.s_work.ручная_итог.text() and "Герметик" in окно.s_work.ручная_итог.text()
    assert окно.s_work.b_отправить.isEnabled()     # поломка не отказ: её оценит человек
    окно.s_work.пункты_ряды["glue"].нажали.emit("glue")
    assert "glue" not in окно.s_work.данные()["ручная"]
    assert not окно.s_work.b_отправить.isEnabled()


def test_the_marks_go_to_the_bot_with_the_deal(окно, monkeypatch):
    """Отметки уезжают в посылке: бот кладёт их в карточку и по ним снимает автоцену."""
    import httpx
    from pintel_core.external import ocenka_media
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый(окно)
    _руками_отмечено(окно, glue=False)            # следы воды в лотке — кабель их не видит
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    ушло = {}
    _через_бота(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda url, data=None, files=None, timeout=None: (
        ушло.update(files=files) or httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})))
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    assert ушло, "посылка не ушла: " + окно.s_work.ошибка.text()
    посылка = json.loads(ушло["files"]["document"][1].decode("utf-8"))
    отметки = посылка["ручная_диагностика"]
    assert отметки["glue"] is False and отметки["keys"] is True
    assert len(отметки) == len(ocenka_media.КЛЮЧИ)


def test_the_sealed_box_is_not_asked_to_be_checked_by_hand(окно):
    """Запечатанный аппарат не вскрывают — проверять руками нечего.

    Требовать отметки значило бы требовать соврать. Отметка «коробку не вскрывали» ставится
    сама и видна словами: автоцены у такой сделки нет в любом случае."""
    from pintel_core.external import ocenka_media
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "состояние": "новый", "имя": "Зама",
                        "телефон": "+77058837953", "imei": ["350585886690250"]})
    assert окно.s_work.данные()["ручная"] == {ocenka_media.ЗАПЕЧАТАН: True}
    assert ocenka_media.готова(окно.s_work.ручная)
    assert "не вскрывали" in окно.s_work.ручная_итог.text()


def test_after_the_phone_test_the_screen_asks_for_the_manual_checks(окно):
    """Порядок на экране — как в жизни: тест на телефоне → проверки руками → фото и видео.

    Сотрудник не обязан догадываться, какую карточку переключить: закончился тест — показали
    проверки руками, отметил все — показали QR для медиа."""
    from pintel_core.external import ocenka_media
    _чистый_без_теста(окно)
    окно.s_work.ручная = {}
    окно.s_work._нарисовать_ручную()
    окно.s_work.правая.setCurrentIndex(ui_deal.СТР_ТЕСТ)
    _тест_прошёл(окно)
    assert окно.s_work.правая.currentIndex() == ui_deal.СТР_РУЧНАЯ
    for ключ in ocenka_media.КЛЮЧИ:
        окно.s_work.отметить(ключ)
    assert окно.s_work.правая.currentIndex() == ui_deal.СТР_МЕДИА


# ---------------------------------------------------------------- чек до отправки

def test_the_receipt_can_be_printed_before_the_deal_is_sent(окно, tmp_path, monkeypatch):
    """Чек печатается сразу после медиа — до отправки в Оценку.

    Клиент стоит у кассы и уходит с бумагой. Раньше кнопка оживала только после «Отправить
    в Оценку», и человека держали ради нашего порядка шагов. Номер в чеке и так наш — это
    код обмена с того же экрана, по которому бот создаст сделку."""
    monkeypatch.setattr(kapp, "data_dir", lambda: str(tmp_path))
    os.makedirs(tmp_path / "out", exist_ok=True)
    monkeypatch.setattr(kapp.os, "startfile", lambda p: None, raising=False)
    _чистый_без_теста(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    # этапы проверки проходим: до них сертификат не печатается (19.11.2026). Речь в этом
    # тесте про другое — что ждать ОТПРАВКИ сделки не нужно.
    from pintel_core import phonetest
    нет = окно._чего_не_хватает_для_чека(окно._чек_данные())
    assert нет, "без теста и анкеты сертификат печатать нельзя"
    _руками_отмечено(окно)
    окно.s_work.set_тест({к: phonetest.ОК for к in phonetest.КЛЮЧИ})
    assert окно.s_work.b_печать.isEnabled(), "медиа дошли, а чек не напечатать"
    assert not окно.s_work.отправлено
    окно.напечатать_чек()
    файл = tmp_path / "out" / f"сертификат_{окно.код_медиа}.html"
    assert файл.is_file()
    текст = файл.read_text(encoding="utf-8")
    assert "Зама" in текст and окно.код_медиа in текст and "iPhone 14 Pro" in текст
    assert not окно.s_work.отправлено, "печать чека не должна отправлять сделку"
    assert "ещё не отправили" in окно.s_work.ошибка.text()
    # а до медиа печатать нечего: проверка ещё не кончилась
    окно.начать_сделку()
    assert not окно.s_work.b_печать.isEnabled()


# ---------------------------------------------------------------- прошлая проверка на экране

def test_a_reused_check_is_visible_with_a_way_out(окно):
    """Проверку взяли прошлую — это видно на плашке, и рядом есть кнопка «заново».

    Иначе экран выглядит как после обычного чтения по кабелю, и отчёт получасовой давности
    не отличить от сделанного минуту назад. Длинного текста «кабелем не перечитывали» под
    итогом нет — владелец его убрал; сомнение (сверка с телефоном не вышла) стоит в плашке."""
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    assert not окно.s_work.b_перепроверить.isVisible()
    rep = _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip")
    rep["повторная_проверка"] = {"словами": "сегодня в 13:20, 40 мин назад", "возраст_мин": 40,
                                 "сверка": "сошлась"}
    окно.state = "scanning"
    окно.on_done({"report": rep, "client_id": "x", "повторная": True})
    плашки = " ".join(окно.s_work.плашки.itemAt(i).widget().text()
                      for i in range(окно.s_work.плашки.count())
                      if окно.s_work.плашки.itemAt(i).widget() is not None)
    assert "Проверка прошлая" in плашки and "40 мин назад" in плашки
    assert "не сверена" not in плашки, "сверка сошлась — тревожить нечем"
    from PySide6.QtWidgets import QLabel
    assert not any("не перечитывали" in l.text() for l in окно.s_work.findChildren(QLabel))
    assert окно.s_work.b_перепроверить.isVisibleTo(окно.s_work)
    # телефон на сверку не ответил — прошлую проверку взяли, но это сказано тут же
    окно.s_work.показать({**rep, "повторная_проверка": {**rep["повторная_проверка"],
                                                       "сверка": "не сверили: телефон не ответил"}})
    плашки = " ".join(окно.s_work.плашки.itemAt(i).widget().text()
                      for i in range(окно.s_work.плашки.count())
                      if окно.s_work.плашки.itemAt(i).widget() is not None)
    assert "Проверка прошлая" in плашки and "с телефоном не сверена" in плашки
    # телефона на кабеле нет — говорим прямо, а не делаем вид, что читаем
    окно.кабель = "NO_DEVICE"
    окно.перепроверить_телефон()
    assert "на кабеле" in окно.s_work.ошибка.text()


def test_a_real_click_on_the_row_marks_it(окно):
    """Отметка ставится настоящим нажатием мыши — и именно так, как на точке.

    Так это и сломалось: ряд принимал только отпускание кнопки, а Qt отдаёт его лишь тому,
    кто принял нажатие. На точке окно живёт внутри QGraphicsView (экраны свёрстаны на
    1920×1080 и масштабируются целиком), и там непринятое нажатие теряется совсем — строки
    выглядели мёртвыми, хотя в обычном окне клик срабатывал. Поэтому кликаем через тот же
    QGraphicsView, а не по виджету напрямую: иначе тест этого не увидит.
    """
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    экран = окно.s_work
    _чистый_без_теста(окно)
    экран.ручная = {}
    экран._нарисовать_ручную()
    экран.правая.setCurrentIndex(ui_deal.СТР_РУЧНАЯ)
    хост = kapp.ScaledHost(экран)
    хост.resize(1920, 1080)
    хост.show()
    QApplication.processEvents()

    def кликнуть(виджет, точка=None):
        точка = точка if точка is not None else виджет.rect().center()
        на_экране = виджет.mapTo(экран, точка)
        QTest.mouseClick(хост.viewport(), Qt.LeftButton,
                         pos=хост.mapFromScene(на_экране.x(), на_экране.y()))
        QApplication.processEvents()

    ряд = экран.пункты_ряды["keys"]
    кликнуть(ряд)
    assert экран.данные()["ручная"].get("keys") is True, "клик по строке не отметил пункт"

    # попадают обычно по тексту, а не по рамке — подписи не должны съедать нажатие
    кликнуть(ряд.имя, QPoint(2, 2))
    assert экран.данные()["ручная"].get("keys") is False, "клик по названию не дошёл до строки"
    кликнуть(ряд.подробно, QPoint(2, 2))
    assert "keys" not in экран.данные()["ручная"], "третий клик должен снимать отметку"

    хост.close()
    экран.setParent(None)                  # вернуть экран окну: дальше его закрывает фикстура
    окно.stack.addWidget(экран)


def test_the_deal_goes_through_the_server_and_waits_for_its_number(окно, monkeypatch):
    """Главный путь: посылка уходит на наш сервер, а сделку создаёт бот — сам.

    Так было не всегда, и за это заплатили на точке. Раньше касса слала карточку файлом в
    чат Telegram, и бот получал посылку ТОЛЬКО когда кто-то нажимал под ней кнопку: свои
    исходящие сообщения бот не видит. Значит, сделка зависела от чата, а чат отказывал —
    «chat not found», «bot was blocked by the user», — и тогда создать её было нельзя
    вовсе: сотрудник стоял с телефоном клиента в руках и ничего не мог сделать.
    """
    import httpx
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    поймано = _через_сервер(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("в чат слать было незачем"))
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()                   # итог приходит сигналом в главный поток

    assert поймано.get("код") == окно.код_медиа, "посылка не ушла: " + окно.s_work.ошибка.text()
    assert поймано["посылка"]["сделка"]["model"] == "iPhone 14 Pro"
    assert поймано["посылка"]["клиент"]["телефон"] == "+77058837953"
    # номера сделки ещё нет: её создаёт бот, и касса честно говорит, что ждёт его
    assert окно.s_work.отправлено and "создаётся" in окно.s_work.итог_текст.text()

    # бот создал — номер приходит тем же опросом, которым касса следила за медиа
    окно._медиа_спросили({"известно": True, "начали": True, "фото": 4, "видео": True,
                          "готово": True, "сделка": 7311, "ошибка": ""})
    assert "7311" in окно.s_work.итог_текст.text()


def test_when_the_bot_cannot_create_the_deal_the_point_is_told(окно, monkeypatch):
    """Сделка не создалась — на экране причина и возможность отправить заново.

    Молчать здесь нельзя: написано «отправлено», сотрудник ждёт номера, а номера не
    будет — и узнает он об этом, когда клиент уже ушёл."""
    import httpx
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _через_сервер(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("в чат слать было незачем"))
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()

    окно._медиа_спросили({"известно": True, "начали": True, "фото": 4, "видео": True,
                          "готово": True, "сделка": None, "ошибка": "Не хватает: видео"})
    assert "видео" in окно.s_work.итог_текст.text()
    assert окно.s_work.b_отправить.isEnabled(), "отправить заново должно быть можно"


def test_without_the_server_the_card_still_goes_to_the_bot(окно, monkeypatch):
    """Сервера нет — касса шлёт карточку с кнопкой, как раньше.

    Это запасной путь, и он обязан работать: точка не должна останавливаться из-за того,
    что наш сервер недоступен."""
    import httpx
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    ушло = {}
    monkeypatch.setattr(окно.client, "отправить_посылку",
                        lambda код, посылка: {"принято": False, "почему": "сервер не ответил"})
    monkeypatch.setattr(httpx, "post", lambda url, data=None, files=None, timeout=None: (
        ушло.update(url=url, data=data),
        httpx.Response(200, json={"ok": True, "result": {"message_id": 42}}))[1])
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    assert ушло and "sendDocument" in ушло["url"]
    assert "Telegram" in окно.s_work.итог_текст.text(), "сотрудник должен знать, что ждёт кнопки"


def test_when_neither_path_works_both_reasons_are_on_the_screen(окно, monkeypatch):
    """Не прошло ни там, ни там — сотрудник читает обе причины, а не одну из них.

    По одной причине непонятно, что чинить: сервер на точке или бота."""
    import httpx
    from pintel_core.external import ocenka_tg
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _чистый(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    monkeypatch.setattr(окно.client, "отправить_посылку",
                        lambda код, посылка: {"принято": False, "почему": "сервер не ответил"})
    monkeypatch.setattr(ocenka_tg, "отправить", lambda *a, **k: (_ for _ in ()).throw(
        ocenka_tg.ОшибкаОтправки("Telegram отказал: Forbidden: bot was blocked by the user")))
    окно.s_work._отправить()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    текст = окно.s_work.ошибка.text()
    assert "сервер не ответил" in текст and "blocked" in текст


def test_ugolok_istorii_otkryvaetsya_i_zakryvaetsya(окно):
    """Окошко истории в углу: нажали — список, нажали снова — угол пустой.

    И главное: «ничего не нашли» и «не спросилось» на плашке выглядят по-разному. Пустой
    угол сотрудник читает как «аппарат у нас впервые» и называет цену с нуля — а это может
    быть молчащая база."""
    э = окно.s_work
    э.set_история({"есть": False, "почему": [], "оценки": [], "заявки": [], "наши": []})
    assert "ничего" in э.история_плашка.текст.text()
    э.история_переключить()
    assert э.история_панель.isHidden(), "разворачивать нечего"

    э.set_история({"почему": ["база Оценки не ответила: OperationalError"],
                   "оценки": [], "заявки": [], "наши": []})
    assert "не спросилась" in э.история_плашка.текст.text()

    э.set_история({"почему": [], "заявки": [], "наши": [],
                   "оценки": [{"сделка": 12367, "когда": "13.10.2026", "точка": "16/38 Pintel",
                               "модель": "iPhone 13 Pro Max 256 ГБ", "акб": "78%",
                               "автоцена": 180000, "выкуп": 80000, "статус": "Выкуплен"}]})
    assert "1 запись" in э.история_плашка.текст.text()
    э.история_переключить()
    assert not э.история_панель.isHidden()
    текст = э.история_панель.текст.text()
    assert "12367" in текст and "16/38 Pintel" in текст and "выкуп 80 000 ₸" in текст
    э.история_переключить()
    assert э.история_панель.isHidden()


ИСТОРИЯ_ОДНА = {"почему": [], "заявки": [], "наши": [],
                "оценки": [{"сделка": 12367, "когда": "13.10.2026", "точка": "16/38 Pintel",
                            "модель": "iPhone 13 Pro Max 256 ГБ", "акб": "78%",
                            "автоцена": 180000, "выкуп": 80000, "статус": "Выкуплен"}]}


def _закрыть_окно_истории(э):
    """Нажать «Понятно, продолжить» так, как это делает человек: не в первые полсекунды."""
    э.история_окно._открыто_в -= ui_deal.ПАУЗА_ЗАКРЫТИЯ_С + 0.1
    э.история_окно.b_закрыть.click()


def test_istoriya_sama_vstayot_oknom_i_zhdyot_poka_eyo_zakroyut(окно):
    """Кабель дочитал телефон, записи нашлись — они встают окном посреди экрана сами.

    Плашку в углу надо заметить и нажать, и её не нажимали: цену называли, не зная, что
    аппарат у нас уже оценивали. Окно закрывает только сотрудник и только кнопкой; плашка
    при этом остаётся как была — по ней список смотрят снова."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    э = окно.s_work
    окно.show_screen(э)
    assert э.история_окно.isHidden(), "до ответа сервера окна нет"

    э.set_история(None)                                   # спрашиваем
    assert э.история_окно.isHidden()
    э.set_история({"есть": False, "почему": [], "оценки": [], "заявки": [], "наши": []})
    assert э.история_окно.isHidden(), "записей нет — показывать нечего"
    э.set_история({"почему": ["база Оценки не ответила: OperationalError"],
                   "оценки": [], "заявки": [], "наши": []})
    assert э.история_окно.isHidden(), "не спросилось — это видно на плашке, окна нет"

    э.set_история(ИСТОРИЯ_ОДНА)
    о = э.история_окно
    assert not о.isHidden() and о.записей() == 1
    assert о.geometry() == э.rect(), "затемнение закрывает весь экран: под окно не нажать"
    assert abs(о.окно.geometry().center().x() - э.width() // 2) <= 1, "окно по центру"
    запись = о.список.layout().itemAt(0).widget()
    assert "12367" in запись.название.text() and "13.10.2026" in запись.когда.text()
    assert "автоцена" in запись.деньги.text() and "выкуп" in запись.деньги.text()
    assert "16/38 Pintel" in запись.подробно.text() and "Выкуплен" in запись.подробно.text()
    # плашка наверху — та же, что и без окна: её это окно не трогает
    assert "1 запись" in э.история_плашка.текст.text()
    assert э.история_панель.isHidden()

    # клавишами и поспешным нажатием окно не закрыть
    for клавиша in (Qt.Key_Return, Qt.Key_Space, Qt.Key_Escape, Qt.Key_Tab):
        QTest.keyClick(о, клавиша)
    assert not о.isHidden(), "Enter, пробел и Esc окно не закрывают"
    о.b_закрыть.click()
    assert not о.isHidden(), "нажатие в первые полсекунды — это нажатие по тому, что было под окном"

    _закрыть_окно_истории(э)
    assert о.isHidden()
    э.история_переключить()                               # и снова посмотреть — по плашке
    assert not э.история_панель.isHidden()
    э.история_переключить()


def test_te_zhe_zapisi_vtoroy_raz_ne_vyskakivayut(окно):
    """Телефон в одной сделке читают и дважды: переподключили кабель, «Проверить заново».
    История спрашивается каждый раз — но закрытое окно с теми же записями не возвращается.
    Вернётся, только если ответ стал другим, и у новой сделки."""
    э = окно.s_work
    окно.show_screen(э)
    э.set_история(ИСТОРИЯ_ОДНА)
    _закрыть_окно_истории(э)

    э.set_история(None)
    э.set_история(dict(ИСТОРИЯ_ОДНА))
    assert э.история_окно.isHidden(), "те же записи — сотрудник их уже закрыл"

    больше = dict(ИСТОРИЯ_ОДНА, наши=[{"номер": 7, "когда": "09.11.2026 11:20", "акб": 75,
                                       "циклы": 2128, "вердикт": "ПРОБЛЕМНЫЙ"}])
    э.set_история(больше)
    assert not э.история_окно.isHidden() and э.история_окно.записей() == 2, "ответ другой"
    # пока окно открыто, новый вопрос его не прячет, а ответ без записей — прячет
    э.set_история(None)
    assert not э.история_окно.isHidden()
    э.set_история({"почему": ["база Оценки не ответила: TimeoutError"],
                   "оценки": [], "заявки": [], "наши": []})
    assert э.история_окно.isHidden()

    э.set_история(больше)
    assert not э.история_окно.isHidden(), "закрыть его сотрудник так и не успел"
    э.начать()                                            # новая сделка
    assert э.история_окно.isHidden() and э.история_прочитана is None
    э.set_история(ИСТОРИЯ_ОДНА)
    assert not э.история_окно.isHidden(), "у новой сделки окно встаёт заново"


def test_okno_istorii_govorit_chto_chast_ne_sprosilas(окно):
    """Нашлась сделка, а таблица заявок не прочиталась — в окне обязано стоять, что это не
    вся история. Иначе «одна запись» сотрудник прочитает как «больше ничего нет»."""
    э = окно.s_work
    окно.show_screen(э)
    э.set_история(dict(ИСТОРИЯ_ОДНА, почему=["таблица заявок не прочиталась: HTTPError 503"]))
    о = э.история_окно
    assert not о.isHidden() and not о.беда_рамка.isHidden()
    assert "не спросилась" in о.беда.text() and "HTTPError 503" in о.беда.text()
    э.set_история(dict(ИСТОРИЯ_ОДНА, наши=[{"номер": 7, "когда": "09.11.2026"}]))
    assert о.беда_рамка.isHidden(), "спросилось всё — предупреждения нет"


def test_otvet_pro_proshlyy_telefon_ne_vstayot_oknom_v_novoy_sdelke(окно, monkeypatch):
    """Ответ сервера об истории опоздал: сделку уже бросили и начали другую.

    Раньше опоздавший ответ менял одну плашку в углу. Теперь записи встают окном посреди
    экрана — и чужая история остановила бы новую сделку. Принимаем ответ только на
    последний вопрос."""
    вопросы = []
    monkeypatch.setattr(окно, "_run", lambda fn, ok=None, err=None: вопросы.append((ok, err)))
    отчёт = {"паспорт": {"imei": "351234560000019"}}

    окно._спросить_историю(отчёт)
    первый, _ = вопросы[-1]
    окно.go_home()                                        # бросили
    окно.начать_сделку()                                  # и начали другую
    первый(ИСТОРИЯ_ОДНА)
    assert окно.s_work.история_окно.isHidden() and not окно.s_work.история

    окно._спросить_историю(отчёт)
    второй, отказ = вопросы[-1]
    окно._спросить_историю(отчёт)                         # телефон перечитали: вопрос новее
    третий, _ = вопросы[-1]
    второй(ИСТОРИЯ_ОДНА)
    отказ("ConnectError")
    assert окно.s_work.история is None, "ответ на прошлый вопрос не считается"
    третий(ИСТОРИЯ_ОДНА)
    assert not окно.s_work.история_окно.isHidden()


def test_otkaz_po_germetiku_vidno_na_plashke(окно):
    """Отметил «Герметик — НЕ работает» — плашка состояния тут же становится «Есть видимые
    дефекты». Узнавать об этом из карточки бота поздно: цену называют здесь."""
    from pintel_core.external import ocenka, ocenka_media

    _чистый_без_теста(окно)
    окно.s_work.ручная = {}
    окно.s_work._нарисовать_ручную()
    for ключ in ocenka_media.КЛЮЧИ:
        окно.s_work.пункты_ряды[ключ].нажали.emit(ключ)        # всё работает
    assert "дефект" not in окно.s_work.состояние.text().lower()
    окно.s_work.пункты_ряды["glue"].нажали.emit("glue")        # второе нажатие — «НЕ работает»
    assert окно.статус_сделки == ocenka.СТАТУС_ДЕФЕКТ
    надпись = окно.s_work.состояние.text()
    assert "дефект" in надпись.lower() and "Герметик" not in надпись    # причина — не на экран
    assert "Герметик" in окно.переклассификация


# ---------------------------------------------------------------- новый облик: Pintel Diagnostics

def test_ozhidanie_nachinaetsya_nazhatiem_v_lyuboe_mesto(окно):
    """На экране ожидания кнопки «Начать» нет: знак, одна фраза — и нажатие куда угодно.

    Перед стойкой стоит клиент, и искать на экране кнопку не должен никто. Клавиша тоже
    годится: у кассы под рукой клавиатура."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtCore import QEvent

    нажатий = []
    окно.s_main.начать.connect(lambda: нажатий.append(1))
    точка = QPointF(900, 500)
    for вид in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
        QApplication.sendEvent(окно.s_main, QMouseEvent(вид, точка, точка, Qt.LeftButton,
                                                         Qt.LeftButton, Qt.NoModifier))
    assert нажатий == [1]
    QApplication.sendEvent(окно.s_main, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier))
    assert нажатий == [1, 1]
    # и сделка действительно начинается — с привязки к сотруднику
    assert окно.stack.currentWidget() is окно.s_link


def test_shagi_sdelki_idut_za_sostoyaniem(окно):
    """Строка шагов сверху — карта сделки: что сделано, что идёт, где мы сейчас.

    Она обязана говорить правду: «Фото и видео» зелёным, пока сервер медиа не видел, — это
    сотрудник, который отдал телефон клиенту раньше, чем бот получил видео.

    Здесь сделка БЕЗ привязки (сервер не видел бота): медиа собирают по QR до отправки, а
    цены на кассе нет — поэтому «Автооценка» остаётся серой, пока сделка не ушла."""
    э = окно.s_work
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    assert э.степпер.готово == [False] * 5 and 0 in э.степпер.идут, "телефон ещё читается"

    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    assert э.степпер.готово[0] is True and not э.степпер.идут
    assert э.степпер.текущий == 1, "после кабеля — тест на телефоне"

    _тест_прошёл(окно)
    assert э.степпер.готово[1] is True and э.степпер.текущий == 2, "тест прошёл — проверки руками"

    _руками_отмечено(окно)
    assert э.степпер.готово[2] is True
    assert э.степпер.готово[3] is False, "цены на кассе нет — зелёным шаг быть не может"
    # сервер медиа не видит — шаг не зелёный, хотя сделку это не держит
    э.set_медиа({"известно": False, "почему": "сервер не ответил"})
    assert э.степпер.готово[4] is False
    _медиа_собраны(окно)
    assert э.степпер.готово[4] is True and э.степпер.готово[3] is False


def test_po_shagu_mozhno_nazhat(окно):
    """Шаги — ещё и навигация: кнопок «К тесту», «К фото» в карточках больше нет."""
    _чистый(окно)
    э = окно.s_work
    for шаг, страница in ((1, ui_deal.СТР_ТЕСТ), (2, ui_deal.СТР_РУЧНАЯ), (3, ui_deal.СТР_ЦЕНА),
                          (4, ui_deal.СТР_МЕДИА)):
        э.степпер.выбран.emit(шаг)
        assert э.правая.currentIndex() == страница and э.степпер.текущий == шаг
    э.степпер.выбран.emit(0)                       # «Проверка» — не страница
    assert э.правая.currentIndex() == ui_deal.СТР_МЕДИА


def test_pasport_govorit_glavnoe_krupno(окно):
    """Кольцо батареи — крупно в паспорте телефона. Итога одним словом («Хороший», «Идеальный»,
    «Есть проблемы») на экране нет: владелец убрал его отовсюду (17.11.2026). Отчёт его
    по-прежнему считает — это видно по самому отчёту, а не по экрану."""
    from PySide6.QtWidgets import QLabel
    _чистый(окно)
    э = окно.s_work
    assert э.кольцо.значение == 81
    assert "1642" in э.вердикт_подпись.text() and "цикл" in э.вердикт_подпись.text()
    assert "iPhone 14 Pro" in э.аппарат.text() and "IMEI" in э.аппарат_подробно.text()
    assert окно.last["report"]["итог"]["вердикт"] == "ХОРОШИЙ" and not hasattr(э, "вердикт")
    слова = " | ".join(l.text() for l in э.findChildren(QLabel))
    for слово in ("ИТОГ ПРОВЕРКИ", "Хороший", "Идеальный", "Есть проблемы", "Проверка неполная", "ХОРОШИЙ"):
        assert слово not in слова, слово
    # про память — только объём: «свободно …» владелец убрал, и телефон об этом больше не ждём
    assert "128 ГБ" in слова and "свободно" not in слова and "занято" not in слова
    # новая сделка — паспорт пустой: чужой телефон на экране остаться не может
    э.начать()
    assert э.кольцо.значение is None and э.вердикт_подпись.text() == "" and э.аппарат_подробно.text() == ""


def test_slova_bez_emodzi_i_s_pravilnym_chislom():
    """Надписи Оценки приходят с эмодзи — на экране кассы их нет. И «1064 цикла», а не «циклов»."""
    assert ui_deal.без_значка("📱 Б/у телефон в нормальном состоянии") == "Б/у телефон в нормальном состоянии"
    assert ui_deal.без_значка("📦 Запечатанный (новый)") == "Запечатанный (новый)"
    assert ui_deal.без_значка("«Детали»") == "«Детали»"
    assert [ui_deal.циклов(n) for n in (1, 2, 5, 11, 22, 101, 1064)] == [
        "1 цикл", "2 цикла", "5 циклов", "11 циклов", "22 цикла", "101 цикл", "1064 цикла"]


def test_panel_istorii_vmeshchaet_svoy_tekst(окно):
    """Развёрнутая история не обрезает строки. Раньше панель выходила ниже своего текста:
    высота подписи с переносом зависит от ширины, а `adjustSize` этого не считает."""
    э = окно.s_work
    э.set_история({"почему": [], "наши": [],
                   "заявки": [{"номер": "PT-0001", "когда": "19.10.2026 13:11", "имя": "Клиент",
                               "телефон": "…0011", "модель": "iPhone 14 Pro 256 ГБ", "цена": "220500",
                               "вид": "В идеальном состоянии", "не_работает": "всё работает"}],
                   "оценки": [{"сделка": 12367, "когда": "13.10.2026", "точка": "Тарлан",
                               "модель": "iPhone 14 Pro 256 ГБ", "акб": "78%", "автоцена": 180000,
                               "выкуп": 80000, "статус": "Выкуплен", "состояние": "Не был в ремонте"}]})
    э.история_переключить()
    панель = э.история_панель
    assert not панель.isHidden()
    assert панель.height() >= панель.высота_для(панель.width())
    assert панель.текст.heightForWidth(панель.текст.width()) <= панель.текст.height() + 1


def test_a_silent_apple_service_is_fixed_by_the_program_itself(окно, monkeypatch):
    """Служба Apple молчит: сначала программа молча пробует поднять её сама, и только если
    не вышло — показывает кнопку. Сотруднику не нужно знать слов «Apple Mobile Device
    Service»: раньше экран просил перезапустить её руками, и точка стояла."""
    from pintel_core.devicelink import apple_service
    from pintel_core.devicelink.connect import NO_DEVICE, NO_DRIVER

    попытки, по_кнопке = [], []
    monkeypatch.setattr(окно, "_run", lambda fn, ok=None, err=None: попытки.append((fn, ok)))
    # Здесь — порядок, в котором кнопка появляется сама, от сбоя. На Windows она теперь видна
    # всегда (свой тест ниже), поэтому этот режим включаем явно: тест не должен зависеть от
    # того, на какой машине его гоняют, — сборка doctor-86 упала именно на этом.
    окно._связь_всегда = False
    окно._кнопки_связи()
    кнопка = окно.s_main.b_связь
    assert кнопка.isHidden()

    окно.on_tick(NO_DRIVER, "", 0)
    assert len(попытки) == 1 and попытки[0][0] is apple_service.починить
    assert кнопка.isHidden(), "пока идёт тихая попытка, кнопку не показываем"
    окно.on_tick(NO_DRIVER, "", 0)
    assert len(попытки) == 1, "вторую попытку поверх первой не запускаем"

    попытки[0][1](apple_service.НУЖНЫ_ПРАВА)            # без прав не вышло
    окно.on_tick(NO_DRIVER, "", 0)
    assert not кнопка.isHidden() and "Починить связь" in кнопка.text()
    assert len(попытки) == 1, "молча пробуем один раз за сбой"

    # по кнопке — полный путь: установка или перезапуск с окном Windows
    monkeypatch.setattr(apple_service, "обеспечить",
                        lambda сказать=None, принудительно=False:
                        по_кнопке.append(принудительно) or (apple_service.ГОТОВО, "готово"))
    окно.починить_связь()
    assert not кнопка.isEnabled() and "Чиним" in кнопка.text()
    fn, ok = попытки[-1]
    ok(fn())
    assert по_кнопке == [True], "по кнопке служба перезапускается, даже если отвечает"
    assert кнопка.isHidden()                           # не Windows: без сбоя кнопки нет

    # связь вернулась — следующий сбой снова начнётся с тихой попытки
    окно.on_tick(NO_DEVICE, "", 0)
    окно.on_tick(NO_DRIVER, "", 0)
    assert len(попытки) == 3 and попытки[-1][0] is apple_service.починить


def test_the_repair_button_is_not_offered_outside_windows(окно, monkeypatch):
    """На маке и линуксе службы Apple нет вовсе — кнопка там была бы обманом."""
    from pintel_core.devicelink import apple_service
    from pintel_core.devicelink.connect import NO_DRIVER

    попытки = []
    monkeypatch.setattr(окно, "_run", lambda fn, ok=None, err=None: попытки.append((fn, ok)))
    окно.on_tick(NO_DRIVER, "", 0)
    попытки[0][1](apple_service.НЕ_WINDOWS)
    окно.on_tick(NO_DRIVER, "", 0)
    assert окно.s_main.b_связь.isHidden() and len(попытки) == 1
    assert окно.s_work.b_связь.isHidden()


# ---------------------------------------------------------------- порядок с 12.11.2026:
# привязка сотрудника в начале, автоцена до медиа, медиа — после «Отправить на оценку»

def _сразу(окно, monkeypatch):
    """Сетевые дела — без потоков: в тесте важен порядок, а не то, что он в фоне."""
    def run(fn, ok=None, err=None):
        try:
            итог = fn()
        except Exception as exc:                                 # noqa: BLE001
            if err:
                err(str(exc))
            return
        if ok:
            ok(итог)
    monkeypatch.setattr(окно, "_run", run)


def _руками_нажато(окно):
    """Проверки руками — настоящими нажатиями по плиткам: так экран сам переходит дальше."""
    from pintel_core.external import ocenka_media
    for ключ in ocenka_media.КЛЮЧИ:
        окно.s_work.отметить(ключ)


def _привязанный(окно, monkeypatch, цены=None):
    """Сделка, привязанная к сотруднику, с закрытыми проверками. → [запросы цены]."""
    запросы = цены if цены is not None else []
    _сразу(окно, monkeypatch)
    monkeypatch.setattr(окно.client, "спросить_цену",
                        lambda код, посылка: (запросы.append(посылка), {"принято": True})[1])
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.cfg["point_id"] = 14
    окно.начать_сделку()
    окно._привязка_готова("Асылбек Н.")
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _тест_прошёл(окно)
    _руками_нажато(окно)
    return запросы


def _бот_ответил(окно, запрос, цена=None, почему="", сумма=None, ждём=False, беда="", **прочее):
    """Ответ бота о цене, каким его отдаёт сервер. Без `ждём` и `сумма` — бот прежней версии:
    он сумму у сотрудника не спрашивает, и касса показывает цену из прайса, как раньше."""
    оценка = {"цена": цена, "почему": почему, "запрос": запрос}
    if ждём or сумма or беда:
        оценка.update({"ждём_сумму": bool(ждём), "сумма": сумма, "беда": беда})
    окно._медиа_спросили({"известно": True, "начали": True, "фото": 0, "видео": False,
                          "готово": False, "сделка": None, "ошибка": "", "сотрудник": "Асылбек Н.",
                          "оценка": оценка, **прочее})


def test_the_deal_is_linked_to_the_employee_before_anything_else(окно, monkeypatch):
    """QR на первом экране ведёт в бота с командой привязки («k»), а не приёма медиа («p»):
    бот запоминает сотрудника и ничего не просит. Привязка пришла — касса сама идёт дальше."""
    from pintel_kiosk import ui_link
    ссылки = []
    родной = ui_link.qr_pixmap
    monkeypatch.setattr(ui_link, "qr_pixmap", lambda текст, size=200: (ссылки.append(текст), родной(текст, size))[1])
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    assert окно.state == "link" and окно.код_медиа
    assert ссылки == [f"https://t.me/PintelOlxBot?start=k{окно.код_медиа}"]
    assert окно.привязан is False and окно.s_work.привязка is None

    # сервер: строки по коду ещё нет — ждём; телефон клиента в это время читать рано
    окно._медиа_спросили({"известно": True, "начали": False})
    assert окно.state == "link" and not окно.s_link.привязан

    окно._медиа_спросили({"известно": True, "начали": True, "сотрудник": "Асылбек Н."})
    assert окно.s_link.привязан and "Асылбек Н." in окно.s_link.статус.text()
    окно.s_link._уход.stop()
    окно.s_link.готово.emit(окно.s_link.имя)            # таймер показа имени истёк
    assert окно.state == "intake" and окно.stack.currentWidget() is окно.s_start
    assert окно.привязан and окно.s_work.привязка == "Асылбек Н."


def test_there_is_no_way_past_the_link_screen_without_linking(окно):
    """Обхода привязки нет: кнопку «Продолжить без привязки» владелец убрал. Сервер не видит
    бота — это не «никто не сканировал»: касса говорит об этом словами и ждёт, а на анкету
    уходит только когда привязка пришла."""
    from PySide6.QtWidgets import QPushButton
    from pintel_kiosk import ui_link

    def кнопки():
        return [b.text() for b in окно.s_link.findChildren(QPushButton) if not b.isHidden()]

    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    assert not hasattr(окно.s_link, "b_без") and not hasattr(окно, "_без_привязки")
    окно._медиа_спросили({"известно": False, "почему": "касса не видит базу Оценки"})
    assert "не видит" in окно.s_link.статус.text()
    assert "без привязки" not in окно.s_link.статус_подпись.text().lower()
    assert кнопки() == ["Отменить", "Другой код"] and окно.state == "link"
    # связь вернулась, сотрудник отсканировал — идём дальше сами
    окно._медиа_спросили({"известно": True, "начали": True, "сотрудник": "Асылбек Н."})
    assert окно.s_link.привязан

    # привязка не приходит полминуты (бот лежит или код не считался) — подсказываем взять
    # другой код; уйти без привязки по-прежнему нельзя
    окно.go_home()
    окно.начать_сделку()
    окно.s_link._начали -= ui_link.ТЕРПЕНИЕ_С + 1
    окно._медиа_спросили({"известно": True, "начали": False})
    assert "Другой код" in окно.s_link.статус_подпись.text()
    assert кнопки() == ["Отменить", "Другой код"] and окно.state == "link"

    # бот в кассе не задан вовсе — привязывать не к чему, и это сказано сразу
    окно.go_home()
    окно.cfg["ocenka_bot"] = ""
    окно.начать_сделку()
    assert "не задан" in окно.s_link.статус.text() and кнопки() == ["Отменить"]
    assert "без привязки" not in окно.s_link.статус_подпись.text().lower()


def test_the_price_is_asked_from_the_bot_when_the_checks_are_closed(окно, monkeypatch):
    """Автоцена — до медиа. Касса сама её не считает: отдаёт боту ту же посылку, что станет
    сделкой, и показывает ответ. Спрашивает один раз на одни и те же данные."""
    запросы = _привязанный(окно, monkeypatch)
    э = окно.s_work
    assert len(запросы) == 1, "проверки закрыты — цену спросили, и ровно один раз"
    п = запросы[0]
    assert п["код"] == окно.код_медиа and п["запрос_цены"] and п["shop_id"] == 14
    assert п["сделка"]["model"] and п["сделка"]["akb_cycles"] is not None, \
        "циклы батареи едут в сделку: в боте это отдельная переменная"
    assert э.правая.currentIndex() == ui_deal.СТР_ЦЕНА and э.цена == {"считаем": True}
    assert п["сумму_назовёт_сотрудник"] is True, "по этому ключу бот спрашивает сумму у сотрудника"
    assert э.цена_число.text().startswith(ui_deal.ПОДОЖДИТЕ) and э.степпер.готово[3] is False
    # пока бот считает, сделку не отправить: от ответа зависит, чего ждать дальше
    assert not э.b_отправить.isEnabled() and э.b_отправить.text() == "Сдаёт телефон"
    assert "Ждём ответа бота" in э.почему_нельзя()

    окно._спросить_медиа()                         # следующий круг опроса: данные те же
    assert len(запросы) == 1

    _бот_ответил(окно, "чужой-вопрос", цена=999)   # ответ не на наш вопрос — не показываем
    assert э.цена == {"считаем": True}
    # бот прежней версии сумму не спрашивает — цена из прайса на экране, как раньше
    _бот_ответил(окно, п["запрос_цены"], цена=185000)
    assert э.цена["цена"] == 185000 and э.цена_число.text() == "185 000 ₸"
    assert э.степпер.готово[3] is True and э.b_отправить.isEnabled()


def test_one_broken_connection_does_not_cost_the_deal_its_price(окно, monkeypatch):
    """08.12.2026, Озен Зиба: проверка была полной, вопрос о цене утонул в ConnectTimeout.

    Больше касса его не задавала — «данные не менялись», подпись-то уже записана. В бот не
    пришло ничего, сотрудник ждал, клиент стоял у стойки, сделку начали заново. Теперь
    неудавшийся вопрос повторяется тем же опросом, которым приходит ответ."""
    запросы, падать = [], [True]

    def спросить(код, посылка):
        запросы.append(посылка)
        if падать[0]:
            raise kapp.ServerError("нет связи с сервером: ConnectTimeout")
        return {"принято": True}

    _сразу(окно, monkeypatch)
    monkeypatch.setattr(окно.client, "спросить_цену", спросить)
    monkeypatch.setattr(окно.client, "медиа", lambda код: {"известно": False})
    окно.cfg["ocenka_bot"], окно.cfg["point_id"] = "PintelOlxBot", 14
    окно.начать_сделку()
    окно._привязка_готова("Асылбек Н.")
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _тест_прошёл(окно)
    _руками_нажато(окно)
    э = окно.s_work

    assert len(запросы) == 1, "цену не спросили вовсе"
    assert э.цена.get("готово") and э.цена.get("цена") is None, "экран молчит о том, что не вышло"
    assert "ConnectTimeout" in str(э.цена.get("почему"))
    # сделку это не держит: цену назовёт оценщик
    assert э.b_отправить.isEnabled(), э.почему_нельзя()

    окно._спросить_медиа()                    # тот же круг опроса, сразу — ещё рано
    assert len(запросы) == 1, "спрашивать каждые полторы секунды нельзя"

    окно._цена_повтор_с = 0.0                 # время пришло
    падать[0] = False
    окно._спросить_медиа()
    assert len(запросы) == 2, "вопрос о цене так и не повторили"
    assert запросы[1]["запрос_цены"] != запросы[0]["запрос_цены"], "вопрос должен быть новым"
    assert э.цена == {"считаем": True}

    _бот_ответил(окно, запросы[1]["запрос_цены"], цена=185000, ждём=True)
    assert э.цена["цена"] == 185000

    # а бесконечно переспрашивать нельзя: сервер может лежать, а точка — работать
    окно.s_work.set_цена({})
    окно._цена_подпись = окно._цена_сорвалось = ""
    падать[0] = True
    было = len(запросы)
    for _ in range(10):
        окно._цена_повтор_с = 0.0
        окно._спросить_медиа()
    assert len(запросы) - было == 1 + kapp.ПОВТОРОВ_ЦЕНЫ, len(запросы) - было


def test_the_employee_names_the_sum_in_the_bot_and_the_screen_only_waits(окно, monkeypatch):
    """Цену из прайса клиент не видит: бот шлёт её подсказкой сотруднику в чат и спрашивает,
    какую сумму показать. Касса всё это время говорит «Пожалуйста, подождите» — без цифр, —
    а потом показывает сумму сотрудника. Пока суммы нет, сделка не уходит."""
    запросы = _привязанный(окно, monkeypatch)
    э, запрос = окно.s_work, запросы[0]["запрос_цены"]
    _бот_ответил(окно, запрос, цена=185000, ждём=True)
    assert э.цена == {"ждём_сумму": True, "цена": 185000, "беда": ""}
    assert э.цена_число.text().startswith(ui_deal.ПОДОЖДИТЕ)
    видно = " ".join((э.цена_число.text(), э.цена_подпись.text(), э.цена_дальше.text(),
                      э.ошибка.text()))
    assert "185" not in видно, "цена из прайса — подсказка сотруднику, на экране её нет"
    assert э.степпер.готово[3] is False and not э.b_отправить.isEnabled()
    assert "Ждём сумму" in э.почему_нельзя() and э.сумма_клиенту() is None
    assert not э.b_напомнить_сумму.isHidden(), "не заметил вопрос бота — можно попросить ещё раз"
    э._отправить()
    assert not э.отправлено and "сумма клиенту" in э.ошибка.text()
    # точки бегут — видно, что программа жива, а не зависла
    э._шаг_точек()
    assert э.цена_число.text() == ui_deal.ПОДОЖДИТЕ + "."

    окно._цена_спросили_в -= 600                      # сотрудник думает долго — это не «бот молчит»
    _бот_ответил(окно, запрос, цена=185000, ждём=True)
    assert э.цена.get("ждём_сумму") and not э.цена.get("готово")

    _бот_ответил(окно, запрос, цена=185000, сумма=170000)
    assert э.цена_число.text() == "170 000 ₸" and э.сумма_клиенту() == 170000
    assert э.степпер.готово[3] is True and э.b_отправить.isEnabled()
    assert э.b_напомнить_сумму.isHidden()
    assert э.данные()["сумма_клиенту"] == 170000 and э.данные()["автоцена"] == 185000

    _бот_ответил(окно, запрос, цена=185000, сумма=165000)     # передумал — написал боту другую
    assert э.цена_число.text() == "165 000 ₸" and э.сумма_клиенту() == 165000

    поймано = _через_сервер(окно, monkeypatch)
    окно.cfg.update(ocenka_bot_token="t", ocenka_chat_id="1")
    окно.last["server"] = {"ссылка_чека": "https://kiosk.pintelkz.com/check/AbC_123-xyz"}
    э._отправить()
    assert поймано["посылка"]["цена_клиенту"] == 165000
    assert поймано["посылка"]["ссылка_чека"] == "https://kiosk.pintelkz.com/check/AbC_123-xyz"
    assert окно.сделка["сумма_клиенту"] == 165000 and окно.сделка["автоцена"] == 185000
    _бот_ответил(окно, запрос, цена=185000, сумма=150000)     # после отправки сумму не меняем
    assert э.сумма_клиенту() == 165000
    окно._медиа_спросили({"известно": True, "начали": True, "фото": 4, "видео": True,
                          "готово": True, "сделка": 7312, "ошибка": ""})
    assert "Сумма: 165 000 ₸" in э.итог_текст.text() and "185" not in э.итог_текст.text()
    assert э.итог_текст.text().startswith("Сделка № 7312 создана\n"), "без «она уже у оценщика в боте»"
    assert "клиенту" not in э.итог_текст.text() and "оценщика" not in э.итог_текст.text()


def test_the_bot_failing_to_ask_for_the_sum_is_said_and_can_be_retried(окно, monkeypatch):
    """Бот не смог написать сотруднику — касса не молчит под «подождите»: причина словами,
    а кнопка «Напомнить в боте» просит сервер написать ему ещё раз."""
    запросы = _привязанный(окно, monkeypatch)
    э = окно.s_work
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000, ждём=True,
                 беда="бот не смог написать сотруднику (TelegramForbiddenError) — откройте бота")
    assert э.цена_число.text().startswith(ui_deal.ПОДОЖДИТЕ)
    assert "не смог написать" in э.цена_подпись.text() and not э.b_напомнить_сумму.isHidden()
    коды = []
    monkeypatch.setattr(окно.client, "напомнить_о_медиа",
                        lambda код: (коды.append(код), {"отправлено": True, "почему": ""})[1])
    э.b_напомнить_сумму.click()
    assert коды == [окно.код_медиа]
    assert "написал вам ещё раз" in э.напомнить_сумму_итог.text()


def test_the_receipt_names_the_employee_the_deal_is_linked_to(окно, monkeypatch):
    """«Оценку провёл» в чеке — тот, к кому сделка привязана через бота. Раньше туда шло
    имя из настроек точки, которого на точках нет, и в чеке стоял прочерк."""
    запросы = _привязанный(окно, monkeypatch)
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000)
    окно.cfg["staff_name"] = ""
    assert окно._чек_данные()["сотрудник"] == "Асылбек Н."
    from pintel_core import receipt
    страница = receipt.html(окно._чек_данные(), окно.last["report"])
    assert "Асылбек Н." in страница
    окно.сотрудник = ""                                 # привязки нет — имя из настроек точки
    окно.cfg["staff_name"] = "Дежурный"
    assert окно._чек_данные()["сотрудник"] == "Дежурный"


def test_changing_what_the_price_depends_on_asks_again_and_a_note_does_not(окно, monkeypatch):
    """Сняли «SIM-лоток» — это другая строка прайса: прежняя цена с экрана уходит, вопрос
    задаётся заново. Заметка и комплект на цену не влияют — боту из-за них не пишем."""
    запросы = _привязанный(окно, monkeypatch)
    э = окно.s_work
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000)

    э.комментарий.setPlainText("скол на углу")
    э.коробка.setChecked(True)
    окно._спросить_медиа()
    assert len(запросы) == 1 and э.цена["цена"] == 185000

    э.лоток.setChecked(False)
    assert len(запросы) == 2 and запросы[1]["сделка"]["sim"] == "E-sim"
    assert запросы[1]["запрос_цены"] != запросы[0]["запрос_цены"]
    assert э.цена == {"считаем": True} and э.цена_число.text().startswith(ui_deal.ПОДОЖДИТЕ)
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000)      # опоздавший старый ответ
    assert э.цена == {"считаем": True}
    _бот_ответил(окно, запросы[1]["запрос_цены"], цена=170000)
    assert э.цена_число.text() == "170 000 ₸"


def test_a_thread_answering_after_the_window_closed_touches_nothing(окно):
    """Поток ответил, когда окно уже закрывают — обработчик не зовём.

    В журнале сборки 23.11.2026 это видно так: «Internal C++ object (QVBoxLayout) already
    deleted» из обработчика медиа. Экраны в ту секунду уже разрушались, а ответ из потока
    всё ещё шёл в них. Для PySide это необработанная ошибка в слоте — на точке она выскочит
    окном в момент закрытия смены."""
    пришло = []
    ответ = окно._если_живы(lambda состояние: пришло.append(состояние))
    ответ({"известно": True})
    assert пришло == [{"известно": True}], "пока окно живо, ответ доходит как обычно"

    окно.close()
    ответ({"известно": True})
    assert len(пришло) == 1, "после закрытия ответ из потока до экранов не доходит"
    assert not окно.медиа_опрос.isActive() and not окно.тест_опрос.isActive()


def test_answering_about_parts_never_jumps_over_the_manual_checks(окно):
    """Ответ по деталям не уводит на цену, пока проверки руками не отмечены.

    08.12.2026 на Озен Зибе так встали два аппарата подряд. Сотрудница отвечала по деталям,
    пока шёл тест на телефоне клиента; тест заканчивался первым, и ответ по деталям уводил
    карточку на ЦЕНУ. Цены при неотмеченных проверках руками не бывает — касса её даже не
    спрашивает, — и посреди экрана стоял прочерк с мелкой строкой «Осталось: проверки
    руками». Сотрудница ждала сообщения от бота, которого не будет: один аппарат
    перечитала заново, второй закрыла без выкупа. Владелец: «ДАВАЙ УЖЕ ИСКОРЕНИМ ЭТУ
    ПРОБЛЕМУ РАЗ И НАВСЕГДА».
    """
    from pintel_core.external import ocenka_media
    э = окно.s_work
    _чистый_без_теста(окно)
    _тест_прошёл(окно)
    э.ручная = {}                                   # проверки руками ещё не отмечены
    э._нарисовать_ручную()
    э.правая.setCurrentIndex(ui_deal.СТР_СВЕРКА)
    э._сверка_закончена()
    assert э.правая.currentIndex() == ui_deal.СТР_РУЧНАЯ, "касса ушла на цену через голову"
    for ключ in ocenka_media.КЛЮЧИ:
        э.отметить(ключ)
    assert э.правая.currentIndex() in (ui_deal.СТР_ЦЕНА, ui_deal.СТР_МЕДИА)


def test_a_parcel_we_cannot_build_is_said_out_loud_not_shown_as_waiting(окно, monkeypatch):
    """Посылку не собрать — пишем причину, а не «Пожалуйста, подождите» навсегда.

    Это была последняя дорога, на которой цена не появлялась никогда и молча: касса не
    спрашивала бота вовсе, а на карточке бежали точки — программа выглядела занятой."""
    from pintel_core.external import ocenka as ocenka_mod
    _привязанный(окно, monkeypatch)
    monkeypatch.setattr(ocenka_mod, "проверить_готовность",
                        lambda д, **k: (_ for _ in ()).throw(
                            ocenka_mod.ОшибкаЭкспорта("не хватает: здоровье батареи")))
    окно._цена_подпись = ""                      # данные «изменились» — спросим заново
    окно._цена_пересчитать()
    assert окно.s_work.цена.get("готово") and not окно.s_work.цена.get("цена")
    окно.s_work.правая.setCurrentIndex(ui_deal.СТР_ЦЕНА)
    окно.s_work._нарисовать_цену()
    assert "здоровье батареи" in окно.s_work.цена_подпись.text()
    assert окно.s_work.цена_число.text() == "Оценит человек"


def test_the_price_block_says_what_to_do_now_not_what_to_wait_for(окно):
    """Пока цены нет, посреди экрана стоит ближайшее ДЕЛО, а не ожидание.

    20.11.2026 на точке: клиент нажал «Не доверять», потом отвалилась служба Apple. Слева
    было написано, что делать, а посреди экрана висело «Появится, когда закончатся проверка,
    тест и проверки руками» — и сотрудник прочитал это как зависание программы."""
    from pintel_core.external import ocenka_media
    э = окно.s_work
    э.начать()
    э.set_привязка("Данияр К.")          # сделка привязана: цену показывает сама касса
    э.set_trouble("Телефон отключили. Подключите снова — проверка начнётся заново.")
    э._нарисовать_цену()
    assert "Подключите снова" in э.цена_подпись.text()
    assert "Появится, когда" not in э.цена_подпись.text()

    # кабель дочитал — остаётся то, что делает сам сотрудник. Дело называем ОДНО, ближайшее,
    # и к нему ведёт кнопка: список из двух пунктов сотрудник читает как «ждите оба».
    from pintel_core import phonetest
    э.готово = True
    э.set_trouble("")
    э.правая.setCurrentIndex(ui_deal.СТР_ЦЕНА)      # кнопку видно только на своей карточке
    э._нарисовать_цену()
    assert "тест на телефоне" in э.цена_подпись.text()
    assert э.b_к_осталось.isVisibleTo(э) and э.b_к_осталось.text() == "К тесту на телефоне"

    # тест закончился — следующее дело названо поимённо, и к нему ведёт та же кнопка
    э.тест = {к: "ok" for к in phonetest.КЛЮЧИ}
    э.правая.setCurrentIndex(ui_deal.СТР_ЦЕНА)
    э._нарисовать_цену()
    assert "проверки руками" in э.цена_подпись.text()
    assert э.b_к_осталось.isVisibleTo(э) and э.b_к_осталось.text() == "Отметить проверки руками"
    э._уйти_к_незакрытому()
    assert э.правая.currentIndex() == ui_deal.СТР_РУЧНАЯ

    # всё сделано — подпись пустая: число говорит само за себя
    for ключ in ocenka_media.КЛЮЧИ:
        э.ручная[ключ] = True
    э._нарисовать_цену()
    assert э.цена_подпись.text() == "" and not э.b_к_осталось.isVisibleTo(э)


def test_no_auto_price_is_said_in_words_not_shown_as_an_empty_number(окно, monkeypatch):
    """Автоцены нет — касса называет причину: «цены нет» без слов сотрудник примет за сбой."""
    запросы = _привязанный(окно, monkeypatch)
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=None, почему="аппарат был в ремонте")
    э = окно.s_work
    assert э.цена_число.text() == "Оценит человек"
    assert "аппарат был в ремонте" in э.цена_подпись.text()
    assert э.степпер.готово[3] is True, "ответ получен — шаг закрыт, сделку это не держит"
    assert э.b_отправить.isEnabled()
    # автоцены нет — сумму у сотрудника не спрашивали: цену назовёт оценщик
    assert э.b_напомнить_сумму.isHidden() and э.сумма_клиенту() is None
    assert э.данные()["сумма_клиенту"] is None and э.данные()["автоцена"] is None

    # сервер запрос не принял (бот на сервере ещё прежний) — тоже словами, и тоже не держим
    окно.go_home()
    monkeypatch.setattr(окно.client, "спросить_цену",
                        lambda код, посылка: {"принято": False, "почему": "бот ещё не умеет"})
    окно.начать_сделку()
    окно._привязка_готова("Асылбек Н.")
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _тест_прошёл(окно)
    _руками_нажато(окно)
    assert э.цена.get("готово") and "бот ещё не умеет" in э.цена_подпись.text()
    assert э.b_отправить.isEnabled()


def test_sending_makes_the_bot_ask_for_media_and_the_deal_appears_after_it(окно, monkeypatch):
    """«Отправить на оценку» — и дальше касса только показывает: бот сам пишет привязанному
    сотруднику, медиа приходят, сделка создаётся. QR для медиа на экране нет."""
    запросы = _привязанный(окно, monkeypatch)
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000)
    поймано = _через_сервер(окно, monkeypatch)
    окно.cfg.update(ocenka_bot_token="t", ocenka_chat_id="1")
    э = окно.s_work
    э._отправить()
    assert поймано["код"] == окно.код_медиа and поймано["посылка"]["сделка"]["akb_cycles"] is not None
    assert э.отправлено and окно._ждём_сделку
    assert э.правая.currentIndex() == ui_deal.СТР_МЕДИА
    assert э.медиа_код.isHidden() and not э.медиа_бот.isHidden(), "QR для медиа больше нет"
    assert э.b_другой_код.isHidden()
    assert "Асылбек Н." in э.медиа_бот_текст.text()
    assert э.медиа.isHidden(), "подзаголовка «бот сам напишет… код сканировать не нужно» нет"

    def строки():
        return [э.медиа_список.itemAt(i).widget().text() for i in range(э.медиа_список.count())]

    окно._медиа_спросили({"известно": True, "начали": True, "фото": 2, "видео": False,
                          "готово": False, "сделка": None, "ошибка": "", "медиа_просили": True,
                          "посылка_ждёт": True})
    assert any("Фото 2 из 4" in с for с in строки()) and окно._ждём_сделку
    assert "Откройте бота" in э.медиа_бот_заголовок.text()
    # что прислать, бот говорит сотруднику сам — на кассе только к кому привязано
    assert э.медиа_бот_текст.text() == "Привязано: Асылбек Н."
    assert э.степпер.готово[4] is False

    окно._медиа_спросили({"известно": True, "начали": True, "фото": 4, "видео": True,
                          "готово": True, "сделка": 7311, "ошибка": ""})
    assert not окно._ждём_сделку and э.правая.currentIndex() == ui_deal.СТР_ГОТОВО
    assert "№ 7311" in э.итог_текст.text() and "185 000 ₸" in э.итог_текст.text()
    assert э.степпер.готово[4] is True


def test_the_bot_failing_to_reach_the_employee_is_shown_and_can_be_retried(окно, monkeypatch):
    """Бот не смог написать сотруднику (его заблокировали) — на кассе это видно словами, и
    отправить можно ещё раз. Молча ждать медиа, которых никто не просил, нельзя."""
    запросы = _привязанный(окно, monkeypatch)
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000, сумма=170000)
    _через_сервер(окно, monkeypatch)
    окно.cfg.update(ocenka_bot_token="t", ocenka_chat_id="1")
    э = окно.s_work
    э._отправить()
    окно._медиа_спросили({"известно": True, "начали": True, "фото": 0, "видео": False,
                          "готово": False, "сделка": None,
                          "ошибка": "бот не смог написать сотруднику (TelegramForbiddenError)"})
    assert not э.отправлено and э.b_отправить.isEnabled()
    assert "не смог написать" in э.ошибка.text()
    assert э.правая.currentIndex() == ui_deal.СТР_ЦЕНА


def test_the_receipt_does_not_wait_for_media_when_the_deal_is_linked(окно, monkeypatch):
    """Клиент уходит с чеком. У привязанной сделки медиа идут после отправки — ждать их
    ради бумаги незачем: чек доступен, как только всё проверено."""
    _привязанный(окно, monkeypatch)
    assert окно.s_work.b_печать.isEnabled()
    # а у сделки без привязки — как раньше: только когда фото и видео дошли до бота
    окно.go_home()
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _тест_прошёл(окно)
    _руками_нажато(окно)
    assert not окно.s_work.b_печать.isEnabled() and not окно.s_work.b_отправить.isEnabled()
    assert окно.s_work.правая.currentIndex() == ui_deal.СТР_МЕДИА and not окно.s_work.медиа_код.isHidden()
    _медиа_собраны(окно)
    assert окно.s_work.b_печать.isEnabled() and окно.s_work.b_отправить.isEnabled()


def test_a_new_deal_forgets_the_previous_employee_and_price(окно, monkeypatch):
    """Следующую сделку у той же кассы может вести другой сотрудник: привязка и цена
    прошлой не должны дожить до неё."""
    запросы = _привязанный(окно, monkeypatch)
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000)
    прежний = окно.код_медиа
    окно.go_home()
    окно.начать_сделку()
    assert окно.код_медиа and окно.код_медиа != прежний
    assert окно.привязан is False and окно.s_work.привязка is None
    assert окно.s_work.цена == {} and окно.s_link.привязан is False


# ---------------------------------------------------------------- цвет: выбирает сотрудник

def _без_цвета(окно, модель=None):
    """Телефон, по которому база IMEI цвета не дала; всё остальное для отправки закрыто."""
    окно.cfg.setdefault("ocenka_bot", "")
    окно.cfg["ocenka_bot"] = окно.cfg["ocenka_bot"] or "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    rep = _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip", цвет=None)
    if модель:
        rep["паспорт"]["модель"] = модель
    окно.on_done({"report": rep, "client_id": "x"})
    _детали_сверены(окно)
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    _медиа_собраны(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    return окно.s_work


def test_colour_from_the_database_is_not_asked(окно):
    """База IMEI цвет дала — блока на экране нет, сотрудника не спрашиваем, отправке ничто
    не мешает."""
    _чистый(окно)
    э = окно.s_work
    э.имя.setText("Зама")
    э.телефон.setText("+77058837953")
    assert э.цвет_блок.isHidden() and not э.цвет_нужен
    assert э.данные()["цвет"] is None and э.b_отправить.isEnabled()


def test_missing_colour_is_chosen_with_a_button_before_sending(окно):
    """База цвета не дала (так у 2 телефонов из 34). В боте его больше не спросят, значит
    сделка без цвета уйти не должна: отправка закрыта, пока сотрудник не выбрал кнопкой."""
    э = _без_цвета(окно)
    assert not э.цвет_блок.isHidden() and э.цвет_нужен
    assert tuple(э.цвет_кнопки) == ("BLACK", "SILVER", "GOLD", "DEEP PURPLE")    # цвета iPhone 14 Pro
    assert not э.b_отправить.isEnabled()
    assert э.почему_нельзя() == "Выберите цвет телефона." and "цвет" in э.ошибка.text()
    э._отправить()                                    # и мимо кнопки тоже не уйдёт
    assert "цвет" in э.ошибка.text() and not э.отправлено

    э.цвет_кнопки["DEEP PURPLE"].click()
    assert э.цвет_выбран == "DEEP PURPLE"
    assert э.цвет_кнопки["DEEP PURPLE"].isChecked() and not э.цвет_кнопки["BLACK"].isChecked()
    assert э.цвет_подпись.isHidden()                   # подсказка нужна, только пока не выбрано
    assert э.b_отправить.isEnabled() and э.почему_нельзя() == ""

    э.цвет_кнопки["GOLD"].click()                     # передумал — выбран один, последний
    assert э.цвет_выбран == "GOLD" and not э.цвет_кнопки["DEEP PURPLE"].isChecked()


def test_chosen_colour_goes_into_the_deal_and_the_receipt(окно, monkeypatch):
    """Выбранное слово едет в сделку тем же полем, что и цвет из базы, — и в чек клиенту."""
    import httpx
    from pintel_core import receipt
    окно.cfg.update({"ocenka_bot_token": "123:ABC", "ocenka_chat_id": "-1001"})
    э = _без_цвета(окно)
    э.цвет_кнопки["GOLD"].click()
    assert "GOLD" in receipt.html(окно._чек_данные(), окно.last["report"])
    поймано = _через_сервер(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("в чат слать было незачем"))
    э._отправить()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    assert поймано.get("код") == окно.код_медиа, "посылка не ушла: " + э.ошибка.text()
    assert поймано["посылка"]["сделка"]["color"] == "GOLD"


def test_any_colour_of_the_dictionary_can_be_taken_from_the_full_list(окно):
    """Нужного цвета среди кнопок модели нет — «Другой цвет» открывает весь словарь. Взятый
    оттуда цвет встаёт кнопкой рядом с остальными, чтобы было видно, что выбрано."""
    э = _без_цвета(окно)
    assert э.цвет_другой.text() == "Другой цвет…"
    список = ui_deal.ВыборЦвета(э, None)
    assert {b.property("слово") for b in список.findChildren(QPushButton)
            if b.objectName() == "chip"} == set(colours.КАНОН)
    список.deleteLater()

    э._цвет_нажат("BURGUNDY")                         # то, что вернёт окно со списком
    assert э.цвет_выбран == "BURGUNDY" and э.цвет_кнопки["BURGUNDY"].isChecked()
    assert tuple(э.цвет_кнопки)[:4] == ("BLACK", "SILVER", "GOLD", "DEEP PURPLE")
    э._цвет_нажат("ЧЁРНЫЙ")                           # не слово словаря — в сделку не попадёт
    assert э.цвет_выбран == "BURGUNDY"


def test_unknown_model_gets_the_full_list_only(окно):
    """Модели нет в нашем списке (новая) — кнопок модели нет, одна кнопка открывает словарь.
    Отправка всё равно ждёт выбора."""
    э = _без_цвета(окно, модель="iPhone 18 Pro Max")
    assert э.цвет_кнопки == {} and э.цвет_другой.text() == "Выбрать цвет…"
    assert not э.b_отправить.isEnabled()
    э._цвет_нажат("BURGUNDY")
    assert э.b_отправить.isEnabled()


def test_the_choice_survives_a_redraw_and_dies_with_the_deal(окно):
    """Отчёт на экране перерисовывается (поздний вердикт Apple) — выбор сотрудника при этом
    остаётся. Новая сделка начинается без него. А если база цвет всё-таки назвала — берём
    её слово, и блок уходит."""
    э = _без_цвета(окно)
    э.цвет_кнопки["SILVER"].click()
    пас = dict(окно.last["report"]["паспорт"])
    э._спросить_цвет(пас)
    assert э.цвет_выбран == "SILVER" and э.цвет_кнопки["SILVER"].isChecked()

    э._цвет_нажат("BURGUNDY")
    э._спросить_цвет(пас)                              # взятый из списка тоже остаётся кнопкой
    assert э.цвет_выбран == "BURGUNDY" and э.цвет_кнопки["BURGUNDY"].isChecked()

    э._спросить_цвет({**пас, "цвет": "GOLD"})          # база ответила
    assert э.цвет_блок.isHidden() and э.цвет_выбран is None and not э.цвет_нужен

    окно.начать_сделку()
    assert э.цвет_выбран is None and not э.цвет_нужен and э.цвет_блок.isHidden()


def test_cable_colour_code_does_not_answer_for_the_employee(окно):
    """Источник цвета один — база IMEI. Код корпуса с кабеля грубый (у чёрного и графитового
    он общий), поэтому цветом не становится: даже когда он прочитан, касса спрашивает
    сотрудника и ничего за него не отмечает."""
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    rep = _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip", цвет=None)
    rep["паспорт"].update({"код_цвета_корпуса": 1, "цвет_по_коду": "BLACK / GRAPHITE"})
    окно.on_done({"report": rep, "client_id": "x"})
    _детали_сверены(окно)
    э = окно.s_work
    assert э.цвет_нужен and not э.цвет_блок.isHidden() and э.цвет_выбран is None
    assert not any(b.isChecked() for b in э.цвет_кнопки.values())


def test_buttons_speak_apple_and_the_deal_gets_the_dictionary_word(окно, monkeypatch):
    """На кнопке — название Apple для этой модели: сотрудник узнаёт телефон по «Natural
    Titanium», а не по NATURAL. В сделку и в название товара уходит короткое слово словаря."""
    import httpx
    окно.cfg.update({"ocenka_bot_token": "123:ABC", "ocenka_chat_id": "-1001"})
    э = _без_цвета(окно, модель="iPhone 15 Pro")
    assert [b.text() for b in э.цвет_кнопки.values()] == [
        "Black Titanium", "White Titanium", "Blue Titanium", "Natural Titanium"]
    assert tuple(э.цвет_кнопки) == ("BLACK", "WHITE", "BLUE", "NATURAL")
    э.цвет_кнопки["NATURAL"].click()
    assert э.цвет_выбран == "NATURAL" and э.цвет_подпись.isHidden()
    поймано = _через_сервер(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("в чат слать было незачем"))
    э._отправить()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    assert поймано["посылка"]["сделка"]["color"] == "NATURAL"


def test_the_price_page_says_only_what_cannot_be_seen(окно, monkeypatch):
    """На странице автооценки нет пояснений: ни «Цену считает бот…», ни подписи под готовой
    ценой, ни «Что будет дальше» с рассказом о боте — владелец их убрал. Остаются сама цена
    и к кому привязана сделка. Причина, по которой цены нет, по-прежнему говорится словами."""
    from PySide6.QtWidgets import QLabel
    запросы = _привязанный(окно, monkeypatch)
    _бот_ответил(окно, запросы[-1]["запрос_цены"], цена=385000)
    э = окно.s_work
    assert "385" in э.цена_число.text() and э.цена_подпись.text() == ""
    assert э.цена_дальше.text() == "Сделка привязана к: Асылбек Н.", "точка одна, а не две"
    слова = " ".join(l.text() for l in э.правая.widget(ui_deal.СТР_ЦЕНА).findChildren(QLabel))
    for лишнее in ("Цену считает бот", "Её же увидит клиент", "ЧТО БУДЕТ ДАЛЬШЕ", "напишет вам"):
        assert лишнее not in слова, лишнее


def test_the_repair_button_works_while_the_program_is_still_looking_at_the_link(окно, monkeypatch):
    """Осмотр связи перед работой не должен съедать нажатие сотрудника.

    Сборка #359 (08.12.2026) упала именно на этом: осмотр, который идёт сам перед каждой
    проверкой, поднимал тот же флаг «чиним связь», что и кнопка, — и нажатие молча
    пропадало. На маке этого не видно (осмотр только на Windows), поэтому держим здесь
    своим тестом: платформу подменяем, а поведение проверяем то же.
    """
    from pintel_core.devicelink import apple_service
    попытки = []
    monkeypatch.setattr(kapp.sys, "platform", "win32")
    monkeypatch.setattr(окно, "_run", lambda fn, ok=None, err=None: попытки.append((fn, ok)))
    monkeypatch.setattr(apple_service, "обеспечить",
                        lambda сказать=None, принудительно=False: (apple_service.ГОТОВО, "готово"))
    окно._связь_всегда = True
    окно._кнопки_связи()
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()                         # здесь и начинается осмотр связи
    assert окно._осматриваем_связь and not окно._чиним_связь, "осмотр не пошёл — тест смотрит не туда"

    окно.s_work.b_связь.click()                   # сотрудник нажал, пока мы смотрим
    assert окно._чиним_связь, "нажатие сотрудника пропало за осмотром"
    assert not окно.s_work.b_связь.isEnabled()
    # осмотр ответил позже — чужой экран он не трогает
    окно._связь_осмотрели("перед проверкой", (apple_service.НЕТ_СЛУЖБЫ, "служба молчит"))
    assert not окно._осматриваем_связь and окно._чиним_связь
    assert not окно.s_work.b_связь.isEnabled(), "осмотр перебил починку сотрудника"


def test_on_windows_the_repair_button_is_always_at_hand(окно, monkeypatch):
    """«В случае чего сотрудник нажал — и всё починилось»: на Windows кнопка «Починить связь»
    есть всегда — на экране ожидания и на экране сделки, пока телефон не прочитан, — а не
    только когда служба Apple молчит. Телефон не виден и при живой службе; тогда кнопка её
    перезапускает. Телефон прочитан — кнопка на экране сделки уходит вместе со страницей шагов."""
    from pintel_core.devicelink import apple_service
    from pintel_kiosk import ui_deal as ud
    попытки, вызовы = [], []
    monkeypatch.setattr(окно, "_run", lambda fn, ok=None, err=None: попытки.append((fn, ok)))
    monkeypatch.setattr(apple_service, "обеспечить",
                        lambda сказать=None, принудительно=False: (
                            вызовы.append(принудительно), сказать and сказать("Перезапускаем службу Apple"),
                            (apple_service.ГОТОВО, "Служба Apple перезапущена."))[-1])
    окно._связь_всегда = True
    окно._кнопки_связи()
    assert not окно.s_main.b_связь.isHidden() and окно.s_main.b_связь.text() == "Починить связь с iPhone"
    assert not окно.s_work.b_связь.isHidden() and окно.s_work.b_связь.text() == ud.ПОЧИНИТЬ_СВЯЗЬ

    # сделка идёт, телефон не читается — жмут на экране сделки
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.s_work.b_связь.click()
    assert not окно.s_work.b_связь.isEnabled() and not окно.s_main.b_связь.isEnabled()
    fn, ok = попытки[-1]
    итог = fn()
    QApplication.processEvents()
    assert "Перезапускаем" in окно.s_work.ошибка.text()          # ход починки виден там, где нажали
    ok(итог)
    assert вызовы == [True]
    assert окно.s_work.b_связь.isEnabled() and окно.s_work.b_связь.text() == ud.ПОЧИНИТЬ_СВЯЗЬ
    assert "перезапущена" in окно.s_work.ошибка.text()
    assert not окно.s_main.b_связь.isHidden() and окно.s_main.b_связь.isEnabled()

    # телефон прочитан — страница шагов сменилась, кнопки на экране сделки больше нет
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    assert not окно.s_work.b_связь.isVisible()


def test_the_employee_can_ask_the_bot_to_write_again(окно, monkeypatch):
    """Сотрудник нажал в боте что-то другое, и запрос фото и видео уехал вверх по чату. На
    кассе, пока она ждёт медиа, есть кнопка «Напомнить в боте»: бот пишет ему ещё раз.
    До отправки сделки и после её создания кнопки нет — напоминать не о чем."""
    запросы = _привязанный(окно, monkeypatch)
    _бот_ответил(окно, запросы[0]["запрос_цены"], цена=185000)
    _через_сервер(окно, monkeypatch)
    окно.cfg.update(ocenka_bot_token="t", ocenka_chat_id="1")
    э = окно.s_work
    assert э.b_напомнить.isHidden()
    э._отправить()
    окно._медиа_спросили({"известно": True, "начали": True, "фото": 1, "видео": False, "готово": False,
                          "сделка": None, "ошибка": "", "медиа_просили": True, "посылка_ждёт": True})
    assert not э.b_напомнить.isHidden() and э.b_напомнить.text() == ui_deal.НАПОМНИТЬ

    просили = []
    monkeypatch.setattr(окно.client, "напомнить_о_медиа",
                        lambda код: просили.append(код) or {"отправлено": True, "почему": ""})
    э.b_напомнить.click()
    assert просили == [окно.код_медиа]
    assert not э.b_напомнить.isEnabled() and "написал вам ещё раз" in э.напомнить_итог.text()

    # не вышло — причина словами, кнопка скоро снова доступна
    monkeypatch.setattr(окно.client, "напомнить_о_медиа",
                        lambda код: {"отправлено": False, "почему": "откройте бота Оценки и нажмите «Старт»"})
    э.b_напомнить.setEnabled(True)
    э.b_напомнить.click()
    assert "Не вышло" in э.напомнить_итог.text() and "«Старт»" in э.напомнить_итог.text()

    окно._медиа_спросили({"известно": True, "начали": True, "фото": 4, "видео": True,
                          "готово": True, "сделка": 7311, "ошибка": ""})
    assert not э.b_напомнить.isVisible()
    окно.начать_сделку()
    assert э.b_напомнить.isHidden() and э.напомнить_итог.isHidden()


# ---------------------------------------------------------------- тест на телефоне после привязки

def test_the_phone_test_result_arrives_after_the_link_screen(окно, monkeypatch):
    """Сделка начинается с экрана привязки, а код теста заведён ещё раньше. Пока сотрудник
    сканирует QR привязки, опрос результата глохнуть не должен: иначе клиент проходит тест,
    телефон отдаёт результат серверу, а касса ждёт вечно — и лечилось это только кнопкой
    «Другой код», после которой клиент проходил тест второй раз (точка 2, 13.11.2026:
    четыре сделки из четырёх)."""
    from pintel_core import phonetest
    окно.client.enabled = True
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    monkeypatch.setattr(окно.client, "открыть_тест",
                        lambda токен, ev_id=None: f"https://kiosk.pintelkz.com/t/{токен}")
    monkeypatch.setattr(окно.client, "результат_теста", lambda токен: {})
    monkeypatch.setattr(окно.client, "медиа", lambda код: {"известно": True, "начали": False})
    окно.начать_сделку()
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(50):
        QApplication.processEvents()
    assert окно.state == "link" and окно.тест_через_сервер and окно.тест_опрос.isActive()
    окно._спросить_тест()                      # тик опроса: сотрудник ещё сканирует QR привязки
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(50):
        QApplication.processEvents()
    assert окно.тест_опрос.isActive(), "опрос теста заглох на экране привязки"

    окно._привязка_готова("Асылбек Н.")
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    assert окно.тест_опрос.isActive(), "QR теста на экране, а результат никто не спрашивает"
    # клиент прошёл тест — следующий же круг опроса приносит результат на кассу
    monkeypatch.setattr(окно.client, "результат_теста",
                        lambda токен: {k: phonetest.ОК for k in phonetest.КЛЮЧИ})
    окно._тест_спрашиваем = False
    окно._спросить_тест()
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(50):
        QApplication.processEvents()
    assert окно.s_work._тест_закрыт() and окно.тест_телефона


# ---------------------------------------------------------------- режим модема iPhone

def test_the_tether_driver_is_dealt_with_quietly_and_only_when_needed(окно, monkeypatch, tmp_path):
    """Касса сама отключает на компьютере драйвер режима модема iPhone — но окно Windows
    «Разрешить?» показывает, только когда драйвер включён, и не чаще раза в неделю после
    отказа. По кнопке из меню администратора — всегда."""
    monkeypatch.setattr(kapp, "data_dir", lambda: str(tmp_path))
    просили, сказано = [], []
    окно.модем_сказал.connect(сказано.append)
    состояние = {"драйвер": kapp.tether.ОТКЛЮЧЁН, "ответ": (kapp.tether.ГОТОВО, "отключён")}
    monkeypatch.setattr(kapp.tether, "драйвер", lambda окр=None: состояние["драйвер"])
    monkeypatch.setattr(kapp.tether, "обеспечить", lambda окр=None: (просили.append(1), состояние["ответ"])[1])

    # уже отключён или драйвера нет — ни окна, ни слова
    for что in (kapp.tether.ОТКЛЮЧЁН, kapp.tether.НЕТ):
        состояние["драйвер"] = что
        assert окно._модем_работа(сам=True) == ("тихо", что)
    assert просили == [] and сказано == []

    # включён — просим права; отказали — запоминаем и сами неделю не спрашиваем
    состояние["драйвер"] = kapp.tether.ВКЛЮЧЁН
    состояние["ответ"] = (kapp.tether.НУЖНЫ_ПРАВА, "нажмите «Да»")
    итог = окно._модем_работа(сам=True)
    assert итог[0] == kapp.tether.НУЖНЫ_ПРАВА and просили == [1] and "нажмите «Да»" in сказано[0]
    окно._модем_итог(итог)
    assert окно._модем_спрашивали and os.path.isfile(окно._модем_отметка())
    assert окно._модем_работа(сам=True)[0] == "тихо" and просили == [1], "после отказа сами не спрашиваем"

    # а по кнопке администратора — спрашиваем сразу; согласились — отметка об отказе снята
    состояние["ответ"] = (kapp.tether.ГОТОВО, "отключён")
    итог = окно._модем_работа(сам=False)
    assert итог[0] == kapp.tether.ГОТОВО and просили == [1, 1]
    окно._модем_итог(итог)
    assert not os.path.isfile(окно._модем_отметка())

    # «не прочитан» — состояние, которого раньше не было: по кнопке касса честно говорит, что
    # не проверила, а меню администратора от незнакомого состояния не падает
    состояние["драйвер"] = kapp.tether.НЕ_ЗНАЕМ
    состояние["ответ"] = (kapp.tether.НЕ_ВЫШЛО, kapp.tether.ЧЕЛОВЕКУ[kapp.tether.НЕ_ЗНАЕМ])
    итог = окно._модем_работа(сам=False)
    assert итог[0] == kapp.tether.НЕ_ВЫШЛО and "не сказала" in итог[1]
    monkeypatch.setattr(kapp.sys, "platform", "win32")
    assert окно._сведения()["Режим модема iPhone"] == "не прочитан"
    окно.открыть_меню()


def test_a_phone_seen_as_a_network_makes_the_kiosk_ask_again_after_the_deal(окно, monkeypatch):
    """На новом компьютере драйвера режима модема ещё нет — он появляется с первым таким
    телефоном. Касса видит это по самой сделке и, вернувшись на главный экран, проверяет
    драйвер снова, даже если в этот запуск уже спрашивала."""
    окно._модем_спрашивали = True
    окно._модем_замечен_у_телефона("172.20.10.2")
    assert окно._модем_замечен and not окно._модем_спрашивали
    назначено = []
    monkeypatch.setattr(kapp.QTimer, "singleShot", lambda мс, что: назначено.append(что))
    окно.go_home()
    assert not окно._модем_замечен and назначено and назначено[-1] == окно.модем_проверить


# ---------------------------------------------------------------- обязательное к прочтению

def test_a_deal_is_not_allowed_while_something_mandatory_is_unread(окно, monkeypatch):
    """Решение владельца: есть список величин, без которых сделку не пускаем.

    Цена по такой проверке была бы выдумкой, поэтому касса не даёт её отправить, называет
    сотруднику, чего не хватило, и показывает единственный выход — перечитать телефон."""
    from pintel_core.external import ocenka_media
    rep = _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip")
    rep["батарея"]["здоровье_%"] = None            # телефон не отдал процент батареи
    from pintel_core.analysis import обязательное as обяз
    from pintel_core.analysis import сверка_деталей as сверка
    rep["сверка_сотрудником"] = {к: "absent" for к, _и in сверка.детали(rep)}   # как у живого
    rep["обязательное_не_прочитано"] = [{"ключ": к, "что": н, "зачем": з}
                                        for к, н, з in обяз.не_прочитано(rep)]
    assert [x["ключ"] for x in rep["обязательное_не_прочитано"]] == ["батарея"]

    окно.анкета = dict(АНКЕТА)
    окно.s_work.показать(rep)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _тест_прошёл(окно)
    окно.s_work.ручная = {k: True for k in ocenka_media.КЛЮЧИ}
    окно.s_work._проверить()

    assert not окно.s_work.b_отправить.isEnabled(), "сделку пустили без обязательного"
    почему = окно.s_work.почему_нельзя()
    assert "здоровье батареи" in почему and "заново" in почему
    assert not окно.s_work.b_перепроверить.isHidden(), "выхода «перечитать» на экране нет"
    assert not окно.s_work.проверки_закрыты(), "цену по такой проверке спрашивать нельзя"

    # прочитали — и всё открылось
    rep["батарея"]["здоровье_%"] = 86
    rep["обязательное_не_прочитано"] = []
    окно.s_work.показать(rep)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")
    _тест_прошёл(окно)
    окно.s_work.ручная = {k: True for k in ocenka_media.КЛЮЧИ}
    окно.s_work._проверить()
    # всё обязательное на месте: проверки закрыты, и об обязательном речи больше нет
    assert окно.s_work.проверки_закрыты()
    assert "здоровье батареи" not in окно.s_work.почему_нельзя()
    assert окно.s_work.b_перепроверить.isHidden(), "кнопка «перечитать» должна была уйти"


def test_the_deal_waits_until_the_employee_checks_every_part_on_the_phone(окно):
    """Владелец, 24.11.2026: «не прочитанные по деталям с открытого раздела спрашивать по
    каждой детали — один большой блок на передний план, пока не ответит, не пройдёт».

    Подлинность подтверждает только Apple и только с экрана телефона: по кабелю её не
    отдаёт никто, а в журнал телефон пишет вердикт не на всех iOS (на 659 эталонах
    подтверждения нет у 16% аппаратов). Ответ при этом есть — он на экране, в руках у
    сотрудника, и касса спрашивает его по каждой детали отдельно."""
    from pintel_kiosk.ui_deal import СТР_СВЕРКА
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": _отчёт(СВЕРКА_НУЖНА), "client_id": "x"})
    э = окно.s_work
    блок = э.сверка
    assert блок.спросить, "у этого аппарата Apple сказала не про все детали — должны спросить"
    э.show_prompt(False)                       # шаг Apple кончился
    assert э.правая.currentIndex() == СТР_СВЕРКА, "блок сверки не вышел на передний план"
    assert блок.деталь.text() and "из" in блок.счёт.text()

    _тест_прошёл(окно)
    _руками_отмечено(окно)
    _медиа_собраны(окно)
    э.имя.setText("Зама")
    э.телефон.setText("+77058837953")
    э._проверить()
    assert not э.b_отправить.isEnabled(), "сделку пустили, пока детали не сверены"
    нет = [x["ключ"] for x in э.обязательное_не_прочитано()]
    assert нет == ["сверка_деталей"], нет

    _детали_сверены(окно)
    assert э.правая.currentIndex() != СТР_СВЕРКА, "после сверки экран остался на вопросах"
    assert э.обязательное_не_прочитано() == []
    assert э.b_отправить.isEnabled(), э.почему_нельзя()


def test_the_price_step_never_leaves_the_employee_waiting_for_nothing(окно):
    """27.11.2026 на точке: сделка привязана, телефон прочитан, тест пройден — а сверка
    деталей осталась без ответа. Цену касса в этом случае не спрашивает (обязательное не
    закрыто), значит бот сотруднику ничего не пишет. Сотрудник стоял на шаге «Автооценка» и
    ждал сообщения, которого не будет; через три минуты он отключил телефон и начал заново.

    Ждал он из-за трёх вещей сразу, и здесь проверяется каждая:
      · шаг «Проверка» был зелёным, хотя обязательное не закрыто, — три зелёных шага
        говорили, что всё в порядке;
      · посреди экрана стояло «телефон не отдал … Перечитайте телефон» — совет, который
        сверку деталей не закроет НИКОГДА: это вопрос человеку, а не кабелю;
      · вернуться к вопросам по деталям было нельзя вовсе: их страница есть, но ни один
        шаг сверху на неё не ведёт."""
    from pintel_kiosk.ui_deal import СТР_СВЕРКА, СТР_ЦЕНА
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": _отчёт(СВЕРКА_НУЖНА), "client_id": "x"})
    э = окно.s_work
    э.set_привязка("Динара А.")
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    assert [x["ключ"] for x in э.обязательное_не_прочитано()] == ["сверка_деталей"]

    э.правая.setCurrentIndex(СТР_ЦЕНА)
    э._нарисовать_цену()
    э._шаги_обновить()
    assert not э.степпер.готово[0], "шаг «Проверка» зелёный, а обязательное не закрыто"

    подпись = э.цена_подпись.text()
    assert "по деталям" in подпись, подпись          # сказано действие, а не название беды
    assert "еречита" not in подпись, "совет перечитать телефон сверку не закроет: " + подпись
    assert э.b_к_сверке.isVisibleTo(э), "кнопки назад к вопросам по деталям нет"
    assert not э.b_перепроверить.isVisibleTo(э), "кнопка перечитывания здесь ничего не изменит"

    assert 0 in э.степпер.доступны, "к шагу «Проверка» не вернуться"
    э._к_шагу(0)
    assert э.правая.currentIndex() == СТР_СВЕРКА, "шаг «Проверка» не привёл к вопросам"

    # Дорога назад не должна стирать уже данные ответы: отвечаем на одну деталь, уходим на
    # автооценку и возвращаемся кнопкой. Ответ обязан остаться — иначе сотрудник ходил бы
    # по кругу, отвечая заново.
    э.сверка._ответ("absent")
    отвечено = dict(э.сверка.ответы)
    assert len(отвечено) == 1, отвечено
    э.правая.setCurrentIndex(СТР_ЦЕНА)
    э.к_сверке()
    assert э.правая.currentIndex() == СТР_СВЕРКА
    assert э.сверка.ответы == отвечено, "ответы по деталям стёрлись при возврате"

    _детали_сверены(окно)
    э._нарисовать_цену()
    э._шаги_обновить()
    assert э.степпер.готово[0] and not э.b_к_сверке.isVisibleTo(э)
    assert 0 not in э.степпер.доступны


def test_a_check_that_cannot_be_closed_still_reaches_a_human(окно):
    """Владелец, 08.12.2026: «если наши проверки стопорят — оценка доходит до этапа
    "автооценка" и там всё застревает. Нет бы хотя бы в ручную оценку уходило».

    Так и было. Запрет владельца стоит на АВТОцене, а исполнялся на сделке: обязательное
    закрыть бывает нечем — у модели нет раздела «Детали и обслуживание», телефон не отдаёт
    величину сколько ни перечитывай, база IMEI молчит. Кнопка «Отправить на оценку»
    оставалась серой навсегда, сделки не возникало, и клиент уходил ни с чем.

    Теперь у сотрудника есть кнопка «Оценит человек»: автоцены не будет (её и не должно
    быть), но сделка создаётся, и бот по списку незакрытого позовёт администратора."""
    from pintel_kiosk.ui_deal import СТР_ЦЕНА
    окно.cfg["point_id"] = 14
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    окно.on_done({"report": _отчёт(СВЕРКА_НУЖНА), "client_id": "x"})
    э = окно.s_work
    э.set_привязка("Динара А.")
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    э.имя.setText("Зама")
    э.телефон.setText("+77058837953")
    э.правая.setCurrentIndex(СТР_ЦЕНА)
    э._нарисовать_цену()
    э._проверить()

    # тупик: закрыть сверку деталей нечем, и отправить сделку нельзя
    assert [x["ключ"] for x in э.обязательное_не_прочитано()] == ["сверка_деталей"]
    assert not э.b_отправить.isEnabled(), "сделку пустили без обязательного"
    assert э.b_ручная_оценка.isVisibleTo(э), "выхода на ручную оценку на экране нет"
    assert "Оценит человек" in э.цена_подпись.text(), э.цена_подпись.text()

    э.b_ручная_оценка.click()
    assert э.отдать_человеку and окно.last["report"]["оценит_человек"]["что"] == \
        ["сверка деталей с экраном телефона"], "в нашу оценку это не записали"
    assert э.b_отправить.isEnabled(), э.почему_нельзя()
    assert э.почему_нельзя() == ""
    assert э.цена_число.text() == "Оценит человек"
    assert "оценщик" in э.цена_подпись.text()
    assert э.b_ручная_оценка.isHidden(), "кнопка нажата — больше её показывать незачем"
    э._шаги_обновить()
    assert э.степпер.готово[3], "шаг «Автооценка» так и остался незакрытым"
    assert not э.степпер.готово[0], "шаг «Проверка» зелёным быть не может: она неполная"

    # посылка боту: автоцены по ней не будет, и сказано почему
    посылка = окно._собрать_посылку(э.данные())
    assert "сотрудник не смог закрыть: сверка деталей с экраном телефона" in посылка["не_прочиталось"]
    # цену касса не спрашивает: обязательное не закрыто
    assert not э.проверки_закрыты()


def test_handing_it_to_a_human_does_not_hit_the_same_wall_one_step_later(окно):
    """Кнопка «Оценит человек» обязана довести сделку до бота, а не до другой стены.

    Посылку собирает `ocenka.проверить_готовность`, и она требует процент батареи и вердикт
    по деталям — те самые величины, которых телефон и не отдал. Без оговорки сотрудник
    нажимал бы кнопку и получал «не хватает: здоровье батареи» вместо сделки.

    Модель, объём и IMEI оговорка не отменяет: без них нет не цены, а самого товара."""
    from pintel_core.external import ocenka
    окно.cfg["point_id"] = 14
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    rep = _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip")
    rep["батарея"]["здоровье_%"] = None               # телефон не отдал процент батареи
    окно.on_done({"report": rep, "client_id": "x"})
    э = окно.s_work
    э.set_привязка("Динара А.")
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    э.имя.setText("Зама")
    э.телефон.setText("+77058837953")
    э._проверить()
    assert [x["ключ"] for x in э.обязательное_не_прочитано()] == ["батарея"]
    with pytest.raises(ocenka.ОшибкаЭкспорта):
        окно._собрать_посылку(э.данные())              # до нажатия — и не должно собираться

    assert э.отдали_человеку() == [{"ключ": "батарея", "что": "здоровье батареи",
                                    "зачем": "это колонка прайса"}]
    посылка = окно._собрать_посылку(э.данные())        # а теперь собирается
    assert "сотрудник не смог закрыть: здоровье батареи" in посылка["не_прочиталось"]
    assert посылка["сделка"]["akb"] == ocenka.АКБ_НЕТ, посылка["сделка"]["akb"]
    assert э.b_отправить.isEnabled(), э.почему_нельзя()

    # а без модели сделки нет вовсе: это не цена, а товар — тут кнопка не помогает
    rep["паспорт"]["модель"] = None
    э.показать(rep)
    э.отдать_человеку = True
    with pytest.raises(ocenka.ОшибкаЭкспорта):
        окно._собрать_посылку(э.данные())


def test_a_client_who_walks_away_is_recorded_even_when_the_phone_hid_its_crash_logs(окно):
    """12.12.2026, живой случай: телефон оборвал связь на чтении отчётов о сбоях (panic full),
    клиент не сдавал — «телефон не подходит». Кнопки «Не сдаёт» и «Подумает» экран даёт
    (прочитанный телефон и привязка есть), а сборка посылки требовала panic full, как для
    «Сдаёт», — 17 раз подряд «задача не выполнилась», сделка не записывалась. С такой сделки
    спрашиваем столько же, сколько бот: модель, объём, IMEI, точку."""
    from pintel_core.external import ocenka
    окно.cfg["point_id"] = 14
    окно.начать_сделку()
    окно.анкета_готова({**АНКЕТА, "имя": "Зама", "телефон": "+77058837953"})
    окно.state = "scanning"
    rep = _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip")
    rep["паника"] = {"проверено": False, "panic_full": None, "чья": "телефон",
                     "ошибка": "связь по кабелю оборвалась — смените кабель или порт"}
    окно.on_done({"report": rep, "client_id": "x"})
    э = окно.s_work
    э.set_привязка("Динара А.")
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    э.имя.setText("Зама")
    э.телефон.setText("+77058837953")
    э._проверить()
    assert [x["ключ"] for x in э.обязательное_не_прочитано()] == ["panic_full"]
    assert not э.b_отправить.isEnabled(), "«Сдаёт» без panic full пускать нельзя"
    assert э.b_не_сдаёт.isEnabled() and э.b_подумает.isEnabled() and not э._без_выкупа_нельзя()
    with pytest.raises(ocenka.ОшибкаЭкспорта):
        окно._собрать_посылку(э.данные())                           # сдаёт — стена, как и была
    for клиент_нужен in (False, True):                             # не сдаёт / подумает
        посылка = окно._собрать_посылку(э.данные(), клиент_нужен=клиент_нужен, без_выкупа=True)
        assert посылка["сделка"]["panic_full"] is None
        assert посылка["сделка"]["model"] and посылка["сделка"]["ddr"] and посылка["imei"]
    assert any("Panic full" in str(x) for x in посылка["не_прочиталось"]), посылка["не_прочиталось"]


def test_the_colour_is_never_handed_to_a_human_it_is_a_button(окно):
    """Цвет сотрудник выбирает кнопками всегда — значит, выходом «оценит человек» он быть
    не может, иначе это не выход, а обход запрета владельца."""
    э = _без_цвета(окно)
    э.set_привязка("Динара А.")
    э.правая.setCurrentIndex(ui_deal.СТР_ЦЕНА)
    э._нарисовать_цену()
    э._проверить()
    assert [x["ключ"] for x in э.обязательное_не_прочитано()] == ["цвет"]
    assert э.b_ручная_оценка.isHidden(), "цвет закрывается кнопкой, а не ручной оценкой"
    assert "Оценит человек" not in э.цена_подпись.text()
    assert э.отдали_человеку() == [] and not э.отдать_человеку
    assert "Выберите цвет" in э.почему_нельзя()


def test_the_red_banner_names_the_parts_check_from_the_very_first_draw(окно):
    """Плашка «не прочитано — сделку создать нельзя» рисуется в момент отчёта, на долю
    секунды раньше, чем блок сверки наполняется вопросами. Пока пустой список вопросов
    считался «ответили», плашка про сверку молчала — и сотрудник не видел главного запрета
    именно тогда, когда смотрел на экран.

    Поэтому здесь отчёт показывается БЕЗ сбора вопросов: ровно тот миг."""
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    э = окно.s_work
    э.показать(_отчёт(СВЕРКА_НУЖНА))      # вопросы ещё не собраны
    assert not э.сверка.спросить
    нет = [x["ключ"] for x in э.обязательное_не_прочитано()]
    assert "сверка_деталей" in нет, нет


def test_a_value_the_cable_must_read_still_asks_to_read_the_phone_again(окно):
    """А вот про то, что обязан отдать кабель, совет прежний и верный: перечитать телефон.
    Разводить их пришлось потому, что совет был один на всех."""
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    rep = _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip")
    rep["батарея"] = {}                                   # кабель не отдал здоровье батареи
    окно.on_done({"report": rep, "client_id": "x"})
    э = окно.s_work
    э.set_привязка("Динара А.")
    кабель, руками = э._обязательное_порознь()
    assert [x["ключ"] for x in кабель] == ["батарея"], кабель
    э._нарисовать_цену()
    assert "перечитайте" in э.цена_подпись.text(), э.цена_подпись.text()
    assert э.b_перепроверить.isVisibleTo(э)

def test_answering_the_first_part_does_not_throw_the_employee_off_the_questions(окно):
    """27.11.2026: за 12 дней сверка деталей не закрылась НИ В ОДНОЙ сделке — при том что в
    режиме обновления МойСклада те же сотрудники закрывали её спокойно (102 раза).

    Причина в одной строчке. Ответ по детали меняет вердикт, поэтому касса пересобирает
    отчёт и показывает его заново, — а всякий показ отчёта переводил правую карточку на
    следующий шаг. Ответить больше чем на одну деталь было нельзя в принципе; то же делал и
    результат теста, пришедший с телефона клиента. Сверка оставалась открытой, значит касса
    не спрашивала цену и не давала отправить сделку: сотрудник ждал сообщения, которого не
    будет, а сделка не уходила никуда.

    Тест идёт боевым путём — со слепком: без него касса отчёт не пересобирает, и прежние
    тесты этой подножки не видели."""
    from pintel_kiosk.ui_deal import СТР_СВЕРКА
    rep, снимок = _с_снимком(СВЕРКА_НУЖНА)
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": rep, "client_id": "x", "snap": снимок})
    э = окно.s_work
    э.set_привязка("Динара А.")
    э.show_prompt(False)                               # шаг Apple кончился
    assert э.правая.currentIndex() == СТР_СВЕРКА
    assert len(э.сверка.спросить) > 1, "тест смотрит не туда: деталь всего одна"

    э.сверка._ответ("absent")                          # ответ по первой детали
    assert э.сверка.осталось(), "ответили сразу на всё — проверять нечего"
    assert э.правая.currentIndex() == СТР_СВЕРКА, "после первого ответа экран ушёл с вопросов"

    _тест_прошёл(окно)                                 # с телефона клиента пришёл результат
    assert э.правая.currentIndex() == СТР_СВЕРКА, "результат теста увёл экран с вопросов"

    while э.сверка.осталось():                         # ответили по всем — ведём дальше сами
        э.сверка._ответ("absent")
    assert э.правая.currentIndex() != СТР_СВЕРКА, "ответили на всё, а экран стоит на вопросах"
    assert "сверка_деталей" not in [x["ключ"] for x in э.обязательное_не_прочитано()]


def test_the_questions_show_up_although_apple_ends_long_before_the_report(окно):
    """30.11.2026: сверка деталей не закрылась НИ В ОДНОЙ сделке — ни на одной точке.

    По базе это видно начисто: за четыре дня число проверок с ответами сотрудника день в
    день совпадает с числом сеансов режима обновления МойСклада («Озен Зиба» 29.11 — 52 и
    52), а у сделок ответов нет вообще. Значит дело не в сотруднике и не в точке, а в том,
    чем сделка отличается от режима обновления.

    Отличие одно — КОГДА появляется отчёт. Вопросы на передний план выводит
    `show_prompt(False)`: он приходит, как только кончился шаг Apple. В сделке после него
    идут ещё база IMEI и РФС — почти минута, — и отчёта в этот миг нет, `self.rep` пуст. А
    решение «показывать ли вопросы» принималось именно по нему: пусто — карточку уводило на
    тест, и вопросы, собранные через минуту, так и оставались на невидимой странице. В
    режиме обновления отчёт кладут раньше, поэтому там всё работало.

    Держит это всю сделку: пока сверка не закрыта, касса не спрашивает у бота цену (бот
    сотруднику ничего не пишет) и не даёт отправить сделку."""
    from pintel_kiosk.ui_deal import СТР_СВЕРКА
    rep, снимок = _с_снимком(СВЕРКА_НУЖНА)
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    э = окно.s_work
    э.show_prompt(True)                                # «откройте раздел на телефоне»
    э.show_prompt(False)                               # шаг Apple кончился, отчёта ещё нет
    окно.on_done({"report": rep, "client_id": "x", "snap": снимок})   # отчёт пришёл позже
    assert э.сверка.осталось(), "тест смотрит не туда: спрашивать нечего"
    assert э.правая.currentIndex() == СТР_СВЕРКА, "вопросы по деталям так и не показали"


def test_a_second_run_of_the_same_phone_keeps_the_answers_of_the_first(окно, tmp_path):
    """Повторный заход берёт папку с диска — и обязан брать её ВМЕСТЕ с ответами сотрудника.

    08.12.2026, Озен Зиба: сотрудник ответил по четырём деталям, через две минуты начал
    проверку заново (цена не пришла), касса взяла папку, записанную до его ответов, и
    запрет «не прочитано обязательное: сверка деталей» встал заново. Его работу выбросило,
    автоцены не было, клиент стоял."""
    from datetime import datetime
    from pintel_core import previous
    rep, снимок = _с_снимком(СВЕРКА_НУЖНА)
    udid = str(rep["паспорт"].get("udid") or rep["паспорт"]["серийник"])
    папка = str(tmp_path / f"20261208_114948_{udid[:12]}")
    os.makedirs(папка)
    with open(os.path.join(папка, "report.json"), "w", encoding="utf-8") as f:
        json.dump(json.loads(snapshot.dumps(rep)), f, ensure_ascii=False)
    with open(os.path.join(папка, "snapshot.json"), "w", encoding="utf-8") as f:
        json.dump(json.loads(snapshot.dumps(снимок)), f, ensure_ascii=False)

    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": rep, "client_id": "x", "snap": снимок, "out": папка})
    assert окно.s_work.сверка.осталось(), "тест смотрит не туда: спрашивать нечего"
    _детали_сверены(окно)
    assert окно.s_work.обязательное_не_прочитано() == []

    # вот что увидит повторный заход через шесть минут
    с_диска = previous.найти(str(tmp_path), udid, 1, datetime(2026, 12, 8, 11, 55, 0))
    assert с_диска, "папку этой проверки повторный заход не нашёл"
    отчёт = с_диска["отчёт"]
    assert отчёт.get("сверка_сотрудником"), "ответы сотрудника на диск не попали"
    from pintel_core.analysis import обязательное as обяз
    assert обяз.не_прочитано(отчёт) == [], обяз.не_прочитано(отчёт)
    from pintel_core.external import ocenka
    assert not [x for x in ocenka.незакрытое(отчёт) if "детал" in x.lower()], \
        "в посылку боту снова уехала бы непрочитанная сверка деталей"


def test_without_the_parts_answered_the_kiosk_never_asks_the_bot_for_a_price(окно):
    """Та же беда с другого конца: пока сверка открыта, сообщения в бот не будет.

    Сотрудник видит пустое место вместо цены и ждёт; на самом деле касса бота НЕ СПРАШИВАЛА
    — запроса нет ни на сервере, ни в журнале. Этот тест держит связь «сверка закрыта →
    цену спрашиваем», чтобы её нельзя было порвать незаметно."""
    rep, снимок = _с_снимком(СВЕРКА_НУЖНА)
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": rep, "client_id": "x", "snap": снимок})
    э = окно.s_work
    э.set_привязка("Динара А.")
    _тест_прошёл(окно)
    _руками_отмечено(окно)
    assert not э.проверки_закрыты(), "сверка открыта, а касса считает проверки закрытыми"
    while э.сверка.осталось():
        э.сверка._ответ("absent")
    # Цвет в эталоне берётся из базы IMEI, которой в слепке нет, а отчёт после каждого
    # ответа пересобирается именно из слепка — на точке цвет при этом остаётся, здесь нет.
    # Закрываем его кнопкой, как это делает сотрудник, и смотрим на сверку.
    if any(x.get("ключ") == "цвет" for x in э.обязательное_не_прочитано()):
        э._цвет_нажат("BLACK")
    assert э.проверки_закрыты(), "ответили по всем деталям, а цену касса всё равно не спросит"


def test_an_unknown_part_on_the_phone_screen_is_a_stop(окно):
    """«Неизвестная запасная часть» на экране телефона — это СТОП, кем бы её ни прочитали.

    И наоборот: ответ сотрудника не отменяет того, что нашёл кабель. Ошибка человека делает
    проверку строже, а не мягче."""
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": _отчёт(СВЕРКА_НУЖНА), "client_id": "x"})
    э = окно.s_work
    ключ = э.сверка.спросить[0][0]
    _детали_сверены(окно, **{ключ: "unknown"})
    assert э.сверка.ответы[ключ] == "unknown"
    # пересборка отчёта идёт по слепку; в этом тесте его нет, поэтому проверяем сам вердикт
    from pintel_core.analysis import parts
    в = parts.verdict({"root": {"ProductType": "iPhone14,5"}, "сверка_деталей": э.сверка.ответы},
                      {}, {}, {"есть_данные": True, "подделка": []}, {}, {})
    assert в["итог"] == "замена" and "экрана телефона" in parts.причина_отказа(в), в


def test_the_colour_the_employee_picked_lands_in_our_own_record(окно, monkeypatch):
    """Цвет, выбранный сотрудником, обязан остаться у НАС, а не только в карточке Оценки.

    01.12.2026: за месяц база IMEI не дала цвета по 161 проверке из 1299. Во всех 161 поле
    цвета в нашей оценке осталось пустым, и в сохранённом отчёте навсегда висело
    «обязательное не прочитано: цвет» — потому что выбор сотрудника жил только в памяти
    кассы и уезжал с посылкой в Оценку. По такой записи нельзя отличить «цвет не спросили»
    от «ответили, а мы не записали»: на этом я сам ошибся, разбирая причины пропавшей
    автооценки, и доложил владельцу, что кнопки цвета не нажимают вовсе."""
    окно.cfg["ocenka_bot"] = окно.cfg.get("ocenka_bot") or "PintelOlxBot"
    окно.начать_сделку()
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip", цвет=None), "client_id": "x"})
    э = окно.s_work
    assert э.цвет_нужен and not э.цвет_блок.isHidden(), "кнопки цвета обязаны быть на экране"
    assert "цвет" in [x.get("ключ") for x in э.обязательное_не_прочитано()]

    окно.client.enabled = True
    окно.last["server"] = {"id": 77}
    дослано = {}
    monkeypatch.setattr(окно.client, "update_evaluation",
                        lambda ev_id, report, snapshot_patch=None: дослано.update(id=ev_id, report=report))
    э._цвет_нажат("BLACK")
    for поток in окно.tasks:
        поток.wait(5000)
    for _ in range(20):
        QApplication.processEvents()

    assert дослано.get("id") == 77, "выбор цвета обязан дойти до нашей оценки"
    assert дослано["report"]["цвет_сотрудником"] == "BLACK"
    # паспорт при этом не подменяем: там слово кабеля и базы IMEI, а здесь слово человека
    assert not (дослано["report"].get("паспорт") or {}).get("цвет")
    # и запрет снят: иначе в записи останется «не прочитано», которого уже нет
    assert "цвет" not in [x.get("ключ") for x in дослано["report"]["обязательное_не_прочитано"]]
    assert "цвет" not in [x.get("ключ") for x in э.обязательное_не_прочитано()]
    # то же нажатие второй раз сервер не беспокоит
    дослано.clear()
    э._цвет_нажат("BLACK")
    assert дослано == {}, дослано


def test_without_an_auto_price_the_kiosk_goes_straight_to_the_photos(окно, monkeypatch):
    """Автоцены нет — окно оценки не показываем, ведём к фото и видео (владелец, 02.12.2026).

    Показывать там нечего: цену назначит оценщик, сделка уйдёт ему в «💸 Новая оценка». А
    экран кассы видит клиент — ему незачем читать «автоцены нет: в прайсе нет цены на эту
    модель». Сотруднику же нужно собрать сделку, а не смотреть на отказ."""
    запросы = _привязанный(окно, monkeypatch)
    э, запрос = окно.s_work, запросы[0]["запрос_цены"]
    assert э.правая.currentIndex() == ui_deal.СТР_ЦЕНА, "пока считаем — стоим на оценке"

    _бот_ответил(окно, запрос, цена=None, почему="в прайсе нет цены на эту модель")
    assert э.правая.currentIndex() == ui_deal.СТР_МЕДИА, "без цены уводим к фото и видео"
    assert э.степпер.готово[3] is True, "шаг оценки закрыт: ждать больше нечего"
    assert э.сумма_клиенту() is None

    # сотрудник вернулся на шаг оценки сам — оттуда его не выдёргиваем
    э.степпер.выбран.emit(3)
    assert э.правая.currentIndex() == ui_deal.СТР_ЦЕНА
    _бот_ответил(окно, запрос, цена=None, почему="в прайсе нет цены на эту модель")
    assert э.правая.currentIndex() == ui_deal.СТР_ЦЕНА, "его выбор, а не подножка"


def test_the_kiosk_does_not_leave_the_price_page_before_the_bot_answers(окно, monkeypatch):
    """Пока бот считает — стоим на оценке. «Ещё не ответил» и «цены нет» — разные вещи.

    Если спутать, касса уводила бы сотрудника с экрана оценки в ту же секунду, как он на
    него попал, и цену, когда она придёт, он бы уже не увидел."""
    запросы = _привязанный(окно, monkeypatch)
    э, запрос = окно.s_work, запросы[0]["запрос_цены"]

    э.set_цена({"считаем": True})
    assert э.правая.currentIndex() == ui_deal.СТР_ЦЕНА and э._автоцены_не_будет() is False

    _бот_ответил(окно, запрос, цена=185000)
    assert э.правая.currentIndex() == ui_deal.СТР_ЦЕНА, "цена есть — её и показываем"
    assert э._автоцены_не_будет() is False


# ─── «Закрыть» на кассе: оценка была, выкупа не будет ────────────────────────────────

def _оценка_без_медиа(окно):
    """Телефон прочитан, сделка привязана к сотруднику, а теста на телефоне и медиа ещё
    нет: ровно то состояние, в котором клиент говорит «не продаю»."""
    окно.cfg["ocenka_bot"] = окно.cfg.get("ocenka_bot") or "PintelOlxBot"
    окно.начать_сделку()
    окно._привязка_готова("Асылбек Н.")
    окно.анкета_готова(АНКЕТА)
    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    _детали_сверены(окно)
    _руками_отмечено(окно)
    окно.s_work.имя.setText("Зама")
    окно.s_work.телефон.setText("+77058837953")


def test_the_ending_is_one_question_with_three_answers(окно):
    """Внизу вместо «Закрыть» и «Отправить на оценку» — вопрос «Что решил клиент?» и три
    ответа (владелец, 10.12.2026). Главная — «Сдаёт телефон»; «Подумает» и «Не сдаёт»
    спокойного вида: на экран смотрит клиент, и кнопка, которой закрывают сделку, главной
    выглядеть не должна. До чтения телефона ответы серые, а «Отменить» живая; телефон
    прочитан — наоборот: диагностика сделана, бросить её нельзя, дальше только ответ."""
    э = окно.s_work
    низ = э.root.itemAt(э.root.count() - 1).layout()
    виджеты = [низ.itemAt(i).widget() for i in range(низ.count())]
    assert виджеты[0] is э.b_отмена
    assert виджеты[-4:] == [э.вопрос, э.b_не_сдаёт, э.b_подумает, э.b_отправить]
    assert (э.b_не_сдаёт.text(), э.b_подумает.text(), э.b_отправить.text()) == \
        ("Не сдаёт", "Подумает", "Сдаёт телефон")
    assert э.вопрос.text() == "Что решил клиент?"
    assert э.b_не_сдаёт.objectName() == э.b_подумает.objectName() == э.b_печать.objectName()
    assert э.b_отправить.objectName() != э.b_подумает.objectName()

    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    окно._привязка_готова("Асылбек Н.")
    окно.анкета_готова(АНКЕТА)
    assert not э.b_отмена.isHidden() and э.вопрос.isHidden()
    assert not э.b_подумает.isEnabled() and not э.b_не_сдаёт.isEnabled(), "телефон не прочитан"

    окно.state = "scanning"
    окно.on_done({"report": _отчёт("эталон_iPhone-14-Pro_iOS26.5.zip"), "client_id": "x"})
    assert э.b_отмена.isHidden(), "прочитанный телефон — это сделанная диагностика"
    assert not э.вопрос.isHidden() and э.b_подумает.isEnabled() and э.b_не_сдаёт.isEnabled()


def test_answers_say_what_is_missing_instead_of_going_quiet(окно):
    """Нажали рано — на экране словами, чего не хватает. Молча ничего не произойти не может:
    сотрудник стоит с телефоном клиента в руках и ждёт."""
    э, видели = окно.s_work, []
    э.исход.connect(видели.append)
    э._не_сдаёт()
    assert not видели and э.правая.currentIndex() != ui_deal.СТР_ИСХОД
    assert "телефон ещё не прочитан" in э.ошибка.text() and "QR" in э.ошибка.text()
    э._подумает()
    assert not видели and "телефон ещё не прочитан" in э.ошибка.text()
    _оценка_без_медиа(окно)
    э._не_сдаёт()
    assert э.правая.currentIndex() == ui_deal.СТР_ИСХОД and э.ошибка.text() == ""
    э.причины["look"].click()
    assert видели and видели[-1]["исход"] == {"решение": "не_сдаёт", "причина": "look"}
    assert видели[-1]["телефон"] == "+77058837953"


def test_a_declining_client_names_the_reason_on_the_kiosk_and_needs_no_contact(окно, monkeypatch):
    """«Не сдаёт» — причина выбирается тут же, словами для экрана, который видит клиент
    («Перекупщик» и «Дешево» с экрана ушли); имени и телефона не нужно: напоминать ему не о
    чём. У «не сошлись в цене» спрашиваем, за сколько хотел. Посылка несёт исход и, для бота
    прежней версии, прежнюю отметку «закрыть». В журнале точки — строка «исход — …»: по
    ним считают, чем кончаются диагностики."""
    import httpx
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _оценка_без_медиа(окно)
    э = окно.s_work
    э.имя.clear()
    э.телефон.clear()
    поймано = _через_сервер(окно, monkeypatch)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("в чат слать было незачем"))
    строки = []
    monkeypatch.setattr(kapp, "log_line", строки.append)
    assert not э.b_отправить.isEnabled(), "теста на телефоне не было — «Сдаёт телефон» заперта"

    э._не_сдаёт()
    assert э.правая.currentIndex() == ui_deal.СТР_ИСХОД
    слова = [b.text() for b in э.причины.values()]
    assert слова == ["Не сошлись в цене", "Хотел только узнать цену", "Телефон не подходит",
                     "Банк не одобрил", "Другое"]
    assert э.сумма_блок.isHidden()
    э.причины["price"].click()
    assert not э.сумма_блок.isHidden(), "у «не сошлись в цене» спрашиваем, за сколько хотел"
    э.сумма_клиента.setText("150 000")
    э._сумма_готово()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()                   # итог приходит сигналом в главный поток

    посылка = поймано.get("посылка") or {}
    assert посылка, "посылка не ушла: " + э.ошибка.text()
    assert посылка["исход"] == {"решение": "не_сдаёт", "причина": "price", "цена_клиента": 150000}
    assert посылка["закрыть"] is True
    assert посылка["клиент"] == {"имя": "", "телефон": ""}
    assert посылка["сделка"]["model"] == "iPhone 14 Pro"
    assert "Закрыто: Не сошлись в цене, хотел 150 000 ₸" in э.итог_текст.text()
    assert э.правая.currentIndex() == ui_deal.СТР_ГОТОВО
    assert э.готово_заголовок.text() == "Сделка закрыта"
    assert э.ошибка.text() == "", "подсказка «впишите клиента» закрытой сделке ни к чему"
    assert э.b_подумает.isHidden() and э.b_не_сдаёт.isHidden() and э.b_отправить.isHidden()
    # номер пришёл с сервера — концовка остаётся на экране, а не заменяется «создана»
    э.сделка_создана(7111)
    assert э.итог_текст.text().startswith("Сделка № 7111 создана")
    assert "Закрыто: Не сошлись в цене" in э.итог_текст.text()
    assert э.b_отмена.text() == "Новая оценка" and not э.b_отмена.isHidden()
    assert any("исход — не сдаёт: Не сошлись в цене, хотел 150 000 ₸" in с for с in строки)
    # обычная отправка решения не несёт — иначе закрылись бы все сделки подряд
    assert "закрыть" not in окно._собрать_посылку(э.данные(), клиент_нужен=False)


def test_a_wrong_sum_is_asked_again_and_an_empty_one_is_fine(окно, monkeypatch):
    """«17» вместо «170 000» — переспрашиваем, а не пишем мусор в прайс. Пустое поле — тоже
    ответ: сумму клиент мог не назвать."""
    _оценка_без_медиа(окно)
    э, видели = окно.s_work, []
    э.исход.connect(видели.append)
    э._не_сдаёт()
    э.причины["price"].click()
    э.сумма_клиента.setText("17")
    э._сумма_готово()
    assert not видели and "Сумма не разобрана" in э.ошибка.text()
    э.сумма_клиента.clear()
    э._сумма_готово()
    assert видели[-1]["исход"] == {"решение": "не_сдаёт", "причина": "price"}


def test_other_reason_leaves_the_question_to_the_bot(окно, monkeypatch):
    """«Другое» на кассе — причину бот спросит у сотрудника в личке своим списком: там есть
    и «Перекупщик», которому на экране кассы не место."""
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _оценка_без_медиа(окно)
    э = окно.s_work
    поймано = _через_сервер(окно, monkeypatch)
    э._не_сдаёт()
    э.причины["other"].click()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    assert поймано["посылка"]["исход"] == {"решение": "не_сдаёт", "причина": "other"}
    assert "Причину бот спросит" in э.итог_текст.text()


def test_a_thinking_client_leaves_a_contact_and_the_kiosk_is_free(окно, monkeypatch):
    """«Подумает» — сделка сохраняется без фото и видео, касса свободна сразу; завтра бот
    сам спросит сотрудника. Имя и телефон нужны: по ним напоминают и звонят."""
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    _оценка_без_медиа(окно)
    э = окно.s_work
    поймано = _через_сервер(окно, monkeypatch)
    видели = []
    э.исход.connect(видели.append)
    э.имя.clear()
    э._подумает()
    assert not видели and "имя и телефон" in э.ошибка.text()
    э.имя.setText("Зама")
    э._подумает()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    assert видели and видели[-1]["исход"] == {"решение": "подумает"}
    посылка = поймано["посылка"]
    assert посылка["исход"] == {"решение": "подумает"} and "закрыть" not in посылка
    assert посылка["клиент"] == {"имя": "Зама", "телефон": "+77058837953"}
    assert "Ждём клиента" in э.итог_текст.text() and "касса свободна" in э.итог_текст.text()
    assert э.правая.currentIndex() == ui_deal.СТР_ГОТОВО
    assert э.готово_заголовок.text() == "Ждём клиента" and э.b_отправить.isHidden()
    э.начать()
    assert э.готово_заголовок.text() == "Сделка отправлена" and not э.b_отправить.isHidden()


def test_an_abandoned_read_phone_is_written_to_the_log(окно, monkeypatch):
    """Телефон прочитан, ответа нет, окно закрывают или уходят домой — в журнале точки строка
    «исход — прервано». Иначе такие сеансы (65 из 191 за два дня) остаются загадкой."""
    строки = []
    monkeypatch.setattr(kapp, "log_line", строки.append)
    _оценка_без_медиа(окно)
    код = окно.код_медиа
    окно.go_home()
    assert any(с.startswith(f"оценка {код}: исход — прервано") for с in строки)
    # сделка ушла — бросать нечего, строки нет
    строки.clear()
    _оценка_без_медиа(окно)
    окно.s_work.ушло(окно.код_медиа, "Закрыто.")
    окно.go_home()
    assert not any("прервано" in с for с in строки)


ЖДЁТ_КЛИЕНТА = {"сделка": 7311, "когда": "08.12.2026", "дней": 2, "точка": "16/38 Pintel",
                "модель": "iPhone 14 Pro 256 ГБ", "акб": "86%", "автоцена": 185000, "выкуп": None,
                "статус": "Оценен", "status_id": 1, "без_медиа": True, "состояние": "Не был в ремонте"}


def test_a_returning_client_continues_the_old_deal_instead_of_a_new_one(окно, monkeypatch):
    """Клиент вернулся: касса узнала телефон по IMEI, в истории — его свежая сделка «ждём
    клиента». Окно истории предлагает «Клиент вернулся по сделке № …»; нажали — дальше один
    ответ «Сдаёт телефон», посылка несёт номер старой сделки, и бот дополнит её фото, видео
    и выкупом, а не заведёт вторую (план 10.12.2026, п. 3.4). Передумал — «Отменить» на
    месте: старая сделка так и останется ждать его."""
    окно.cfg.update({"ocenka_bot": "PintelOlxBot", "ocenka_bot_token": "123:ABC",
                     "ocenka_chat_id": "-1001"})
    строки = []
    monkeypatch.setattr(kapp, "log_line", строки.append)
    _оценка_без_медиа(окно)
    э = окно.s_work
    э.set_история({"почему": [], "заявки": [], "наши": [], "оценки": [ЖДЁТ_КЛИЕНТА]})
    о = э.история_окно
    assert not о.isHidden() and not о.вернулся_рамка.isHidden()
    assert о.b_вернулся.text() == "Клиент вернулся по сделке № 7311"
    assert "досъёмем" in о.вернулся_текст.text() and о.b_закрыть.text() == "Нет, это новая оценка"
    о.b_вернулся.click()
    assert not о.isHidden(), "поспешное нажатие — это нажатие по тому, что было под окном"
    о._открыто_в -= ui_deal.ПАУЗА_ЗАКРЫТИЯ_С + 0.1
    о.b_вернулся.click()
    assert о.isHidden() and э.продолжаем["сделка"] == 7311
    assert э.вопрос.text() == "Клиент вернулся по сделке № 7311"
    assert э.b_подумает.isHidden() and э.b_не_сдаёт.isHidden(), "у продолжения ответ один"
    assert not э.b_отмена.isHidden() and э.b_отмена.text() == "Отменить"
    assert any("клиент вернулся по сделке № 7311" in с for с in строки)
    assert окно._собрать_посылку(э.данные(), клиент_нужен=False)["продолжить"] == 7311
    # то же окно, открытое снова по плашке, — записи те же, кнопка на месте
    э.история_окно.открыть()
    assert not о.вернулся_рамка.isHidden()
    э.история_окно.убрать()

    поймано = _через_сервер(окно, monkeypatch)
    _тест_прошёл(окно)
    # результат теста меняет сделку — касса тут же переспрашивает у бота цену (11.12.2026) и
    # держит отправку до ответа; здесь бота нет, вопрос срывается, и касса отпускает кнопку
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    _медиа_собраны(окно)
    assert э.b_отправить.isEnabled()
    э._отправить()
    окно.tasks[-1].wait(5000)
    QApplication.processEvents()
    assert поймано["посылка"]["продолжить"] == 7311 and "исход" in поймано["посылка"]
    assert any("исход — сдаёт, продолжаем сделку № 7311" in с for с in строки)
    э.сделка_создана(7311)
    assert э.итог_текст.text().startswith("Сделка № 7311 продолжена: фото и видео добавлены")
    э.начать()
    assert э.продолжаем is None and э.вопрос.text() == "Что решил клиент?"
    assert э.данные()["продолжить"] is None


def test_history_offers_no_continuation_for_a_bought_phone_or_an_old_server(окно):
    """Выкупленная сделка — новый оборот аппарата; сервер без статуса и возраста — продолжать
    нечего. Кнопки нет, закрывают как обычно."""
    э = окно.s_work
    э.set_история({"почему": [], "заявки": [], "наши": [],
                   "оценки": [dict(ЖДЁТ_КЛИЕНТА, status_id=6, статус="Выкуплен", выкуп=150000)]})
    о = э.история_окно
    assert not о.isHidden() and о.вернулся_рамка.isHidden() and о.b_закрыть.text() == "Понятно, продолжить"
    _закрыть_окно_истории(э)
    э.set_история({"почему": [], "заявки": [], "наши": [],
                   "оценки": [{k: v for k, v in ЖДЁТ_КЛИЕНТА.items() if k not in ("status_id", "дней")}]})
    assert о.вернулся_рамка.isHidden() and э.продолжаем is None


def test_a_previous_deal_without_an_outcome_does_not_stop_the_next_one(окно):
    """Касса из-за прошлой сделки не встаёт (решение владельца 10.12.2026: за два дня
    остановка дала 20 стоп-кадров на 8 точках, и снимали их первой попавшейся причиной в
    боте). Сервер поле «незакрытая» больше не заполняет, а если старый заполнит — касса его
    не читает: привязка проходит, сделка идёт. Исход собирает бот сам."""
    окно.cfg["ocenka_bot"] = "PintelOlxBot"
    окно.начать_сделку()
    окно._медиа_спросили({"известно": True, "начали": True, "сотрудник": "Асылбек Н.",
                          "незакрытая": {"id": 7311, "статус": "оценена, но не выкуплена и не закрыта"}})
    assert окно.s_link.привязан and "Асылбек Н." in окно.s_link.статус.text()
    assert not hasattr(окно.s_link, "_не_закрыта")
    окно.s_link._уход.stop()
    окно.s_link.готово.emit(окно.s_link.имя)
    assert окно.state == "intake" and окно.привязан


def test_svyaz_proveryaetsya_do_raboty_a_ne_posle_otkaza(окно, monkeypatch):
    """Связь смотрим и чиним ДО работы: при запуске программы и перед каждой проверкой
    телефона. Раньше это делалось только после отказа и только по кнопке — сотрудник
    узнавал, что служба Apple молчит или драйвер iPhone снесён, когда клиент уже стоял у
    кассы, а телефон уже не прочитался."""
    monkeypatch.setattr(kapp.sys, "platform", "win32")
    очередь = []
    monkeypatch.setattr(окно, "_run", lambda fn, ok=None, err=None: очередь.append((fn, ok)) or object())

    окно.начать_сделку()
    assert окно.state == "link", "осмотр связи работу не останавливает"
    осмотры = [(fn, ok) for fn, ok in очередь if fn is kapp.apple_service.осмотр]
    assert len(осмотры) == 1, "перед проверкой телефона связь смотрим — и один раз"

    # ...и то, что осмотр увидел, сотрудник получает кнопкой, а не отказом на чтении
    fn, ok = осмотры[0]
    ok((kapp.apple_service.НЕТ_ДРАЙВЕРА, "нет_драйвера: служба отвечает, драйвера iPhone нет"))
    assert окно.s_work.b_связь.text(), "нет драйвера — нужна кнопка «Починить связь»"

    # второй заход подряд осмотра не повторяет: не чаще раза в полминуты
    очередь.clear()
    окно.go_home()
    окно.начать_сделку()
    assert not [1 for fn, _ in очередь if fn is kapp.apple_service.осмотр]


def test_otkrytyy_razdel_otmechen_na_ekrane(окно):
    """Шаги раздела Apple отмечаются по ходу: сотруднику нужно видеть, что его действие
    дошло до кассы, иначе он делает всё заново."""
    окно.s_work.show_prompt(True)
    номера = [н.text() for н, _т in окно.s_work.apple_шаги]
    assert номера == ["1", "2", "3"], номера

    окно.s_work.apple_раздел_открыт(True)
    номера = [н.text() for н, _т in окно.s_work.apple_шаги]
    assert номера == ["✓", "✓", "3"], f"пройденные шаги не отмечены: {номера}"
    assert "читаем" in окно.s_work.apple_ход.text()

    окно.s_work.show_prompt(True)                       # новый телефон — отметки сброшены
    assert [н.text() for н, _т in окно.s_work.apple_шаги] == ["1", "2", "3"]
    assert окно.s_work.apple_ход.text() == ""


def test_answers_wait_while_the_parcel_is_on_its_way_and_return_on_the_next_deal(окно):
    """Пока посылка едет, ответы молчат: второе нажатие закрывало сделку дважды. Ушедшая
    сделка ответов не возвращает; не создалась — отвечать можно снова; новая сделка — всё на
    месте (09.12.2026 на точках: «Закрыть не нажимается после показа цены» — кнопка гасла
    после ушедшей сделки и не возвращалась к следующей)."""
    _оценка_без_медиа(окно)
    э = окно.s_work
    assert э.b_подумает.isEnabled() and э.b_не_сдаёт.isEnabled()
    э.занято("Записываем…")
    assert not э.b_подумает.isEnabled() and not э.b_не_сдаёт.isEnabled() and э.вопрос.isHidden()
    э.занято("")
    assert э.b_подумает.isEnabled() and э.b_не_сдаёт.isEnabled()
    э.ушло("ABCDEF", "Закрыто.")
    э.занято("")
    assert э.b_подумает.isHidden() and э.b_не_сдаёт.isHidden(), "ушедшую сделку не возвращаем"
    э.сделка_не_вышла("бот молчит")
    assert э.b_подумает.isEnabled() and not э.b_подумает.isHidden(), \
        "сделка не создалась — ответить можно снова"
    э.начать()
    assert not э.b_отмена.isHidden() and not э.b_подумает.isEnabled(), "новая сделка: телефон не прочитан"


# ---------- Android по кабелю ----------
class _AndroidОкружение:
    """Телефон на кабеле сразу «device», ответы — как у Galaxy S23 Ultra, номера вымышленные."""
    IMEI = "490154203237518"

    def __init__(self, props=None, устройства=None):
        self.props = props or {
            "ro.product.manufacturer": "samsung", "ro.product.model": "SM-S918B", "ro.product.name": "dm3qxeea",
            "ro.build.version.release": "17", "ro.build.version.sdk": "37", "ro.product.first_api_level": "33",
            "ro.build.version.security_patch": "2026-11-01", "ro.build.version.oneui": "90000",
            "ro.build.display.id": "BP2A", "ro.serialno": "R5CW10ABCDE", "ro.boot.warranty_bit": "0",
            "ro.boot.flash.locked": "1", "ro.boot.verifiedbootstate": "green",
            "ro.boot.vbmeta.device_state": "locked", "gsm.sim.state": "READY", "gsm.operator.alpha": "Kcell"}
        self.устройства = "R5CW10ABCDE device product:dm3qxeea model:SM_S918B\n" if устройства is None else устройства
        self.вызовы = []

    def платформа(self):
        return "win32"

    def запустить(self, команда, ждать=30):
        self.вызовы.append(" ".join(команда))
        if команда[1:3] == ["devices", "-l"]:
            return 0, "List of devices attached\n" + self.устройства
        if "shell" in команда:
            ш = команда[-1]
            if ш.startswith("getprop "):
                return 0, self.props.get(ш.split(" ", 1)[1], "") + "\n"
            if ш.startswith("service call iphonesubinfo 1 "):
                справа = "........" + ".".join(self.IMEI) + "."
                return 0, "Result: Parcel(\n" + "".join(f"  0x{n:08x}: 00000000 00000000 00000000 00000000 '{справа[n:n+16]}'\n"
                                                      for n in range(0, len(справа), 16)) + ")"
            if ш.startswith("service call iphonesubinfo"):
                return 0, "Result: Parcel(\n  0x00000000: 00000000 00000000 '........')"
            if ш.startswith("df -k /data"):
                return 0, "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/block/dm-59 229437384 1 2 43% /data\n"
            if ш.startswith("dumpsys account"):
                return 0, "User UserInfo{0:Owner:c13}:\n  Accounts: 0\n"
            if ш.startswith("dumpsys device_policy"):
                return 0, "Current Device Policy Manager state:\n  Profile Owner (User 0): null\n"
            return 0, ""
        return 0, ""

    def скачать(self, *a, **k):
        raise AssertionError("в тесте adb не скачивают")

    def распаковать(self, *a, **k):
        raise AssertionError("в тесте adb не распаковывают")

    def папка(self):
        return "C:\\Local\\Pintel\\android"

    def есть(self, путь):
        return путь == "C:\\adb\\adb.exe"

    def который(self, имя):
        return None

    def переменная(self, имя):
        return "C:\\adb\\adb.exe" if имя == "PINTEL_ADB" else None

    def рядом_с_программой(self):
        return None

    def дом(self):
        return "C:\\Users\\kassa"


def _android_прочитан(окно, monkeypatch, окр=None):
    from PySide6.QtWidgets import QApplication
    from pintel_kiosk import worker
    окно.cfg.update({"ocenka_bot": "PintelOlxBot"})
    monkeypatch.setattr(worker.rfs, "проверить", lambda imeis, cache_dir=None, proxy=None, **kw: [
        {"imei": i, "verdict": "verified", "status_text": "Верифицирован", "deadline": None, "text": "ок", "ok": True}
        for i in imeis])
    окно.android_окр = окр or _AndroidОкружение()
    окно.начать_сделку()
    окно.анкета_готова({"состояние": "норма", "платформа": "android", "имя": "Зама",
                        "телефон": "+77058837953", "imei": []})
    assert окно.android is not None and окно.android.wait(8000)
    for _ in range(30):                                         # сигналы из потока — через очередь
        QApplication.processEvents()
        if окно.last or окно.s_work.подсказка.text().startswith("Android не прочитался"):
            break
    return окно.android_окр


def test_android_phone_is_read_by_cable_with_adb_not_the_apple_service(окно, monkeypatch):
    """Android: анкета → поток adb → паспорт, IMEI, объём, замки, реестр РФС → отчёт на экране
    в тех же местах, что у iPhone. Батарею не смотрим, данных Apple нет, базу IMEI не спрашиваем."""
    from pintel_core.devicelink.connect import READY
    окр = _android_прочитан(окно, monkeypatch)
    assert окно.last and окно.last.get("android") and окно.last["report"]["android"]["версия"] == "17"
    rep = окно.last["report"]
    assert rep["паспорт"]["модель"] == "Samsung Galaxy S23 Ultra" and rep["паспорт"]["imei"] == _AndroidОкружение.IMEI
    assert rep["память"]["объём_гб"] == 256 and rep["батарея"]["здоровье_%"] is None
    assert "Galaxy S23 Ultra" in окно.s_work.аппарат.text() and "256 ГБ" in окно.s_work.аппарат.text()
    assert "Android 17" in окно.s_work.аппарат_подробно.text()
    assert окно.s_work.вердикт_подпись.text() == "батарею не смотрим"
    # строки шагов: батарея, Apple, база IMEI и выгрузка спрятаны; реестр и замки — на месте
    assert окно.s_work.шаги["battery"].isHidden() and окно.s_work.шаги["apple"].isHidden()
    assert окно.s_work.шаги["sickw"].isHidden() and окно.s_work.шаги["upload"].isHidden()
    assert not окно.s_work.шаги["rfs"].isHidden() and not окно.s_work.шаги["locks"].isHidden()
    # чистый аппарат: состояние «Не был в ремонте», как у iPhone без находок
    assert окно.статус_сделки == "Не был в ремонте" and окно.код_медиа
    # обязательное: без цвета не пустим (его выбирает сотрудник), остальное прочитано
    assert [x["ключ"] for x in окно.s_work.обязательное_не_прочитано()] == ["цвет"]
    assert not окно.s_work.цвет_блок.isHidden()
    # IMEI в журнал — только маской
    assert not any(_AndroidОкружение.IMEI in в for в in окр.вызовы if "log" in в)
    # iPhone-кабель эту сделку не трогает
    запуски = []
    окно.start_check = lambda: запуски.append(1)
    окно.on_tick(READY, "", 1)
    assert not запуски


def test_android_parcel_goes_to_the_bot_without_battery_and_with_the_platform(окно, monkeypatch):
    """Посылка Android собирается без процента батареи и panic full; платформа записана."""
    _android_прочитан(окно, monkeypatch)
    окно.s_work.цвет_выбран = "BLACK"
    п = окно._собрать_посылку(окно.s_work.данные(), клиент_нужен=False)
    assert п["платформа"] == "android" and п["сделка"]["akb_exact"] is None and п["сделка"]["panic_full"] is None
    assert п["сделка"]["model"] == "Samsung Galaxy S23 Ultra" and п["сделка"]["phone_status"] == "Не был в ремонте"
    assert п["сделка"]["ddr"] == 256 and п["imei"] == [_AndroidОкружение.IMEI]
    assert "Android 17" in п["сделка"]["comment_ocenka"]
    assert "чёрный список (Sickw)" in " ".join(п.get("не_прочиталось") or [])


def test_android_test_page_opens_on_the_phone_by_cable_when_the_link_arrives(окно, monkeypatch):
    """Телефон на кабеле — страницу теста открываем на нём сами, когда адрес известен; QR
    клиенту не нужен. Уборка в конце: отладку выключаем, приложение (если ставили) снимаем."""
    from PySide6.QtWidgets import QApplication
    окр = _android_прочитан(окно, monkeypatch)
    assert окно._android_связь

    def открыто(код):
        for _ in range(60):
            QApplication.processEvents()
            if any("android.intent.action.VIEW" in в and "/t/" + код in в for в in окр.вызовы):
                return True
        return False

    # В тесте сервера нет — адрес теста уже местный (мини-сервер кассы), и он открыт на
    # телефоне сразу после чтения. Местный адрес идёт по кабелю: проброс порта и localhost.
    первый = окно.код_теста
    assert открыто(первый) and окно._android_связь.get("тест_открыт")
    if окно.ссылка_теста.startswith("http://"):
        assert any("reverse tcp:" in в for в in окр.вызовы)
        assert any("http://localhost:" in в and "/t/" + первый in в for в in окр.вызовы)
    assert "уже открыт на телефоне" in окно.s_work.тест_подсказка.text()
    # «Другой код» — новая ссылка открывается на телефоне заново, прежняя не считается
    окно.новый_код_теста()
    assert окно.код_теста != первый
    окно._тест_на_домене(окно.код_теста, "https://kiosk.pintelkz.com/t/" + окно.код_теста)
    assert открыто(окно.код_теста)
    assert any("https://kiosk.pintelkz.com/t/" + окно.код_теста in в for в in окр.вызовы)
    # конец сделки — уборка
    окно.go_home()
    for _ in range(40):
        QApplication.processEvents()
        if any("adb_enabled 0" in в for в in окр.вызовы):
            break
    assert any("adb_enabled 0" in в for в in окр.вызовы) and окно._android_связь is None


class _АндроидСАккаунтом(_AndroidОкружение):
    """Тот же S23, но с одним аккаунтом Google, который в выдаче повторяется трижды."""
    def запустить(self, команда, ждать=30):
        if "shell" in команда and команда[-1].startswith("dumpsys account"):
            return 0, ("User UserInfo{0:Owner:c13}:\n  Accounts: 1\n    Account {name=someone@gmail.com, type=com.google}\n"
                       "\n  Account visibility:\n    Account {name=someone@gmail.com, type=com.google}\n"
                       "  RegisteredServicesCache:\n    ServiceInfo: AuthenticatorDescription {type=com.google}\n")
        return super().запустить(команда, ждать)


def test_the_state_line_is_logged_once_and_counts_the_google_account_honestly(окно, monkeypatch):
    """Проба 11.12.2026: один аккаунт Google читался как «24», а строка состояния писалась в
    журнал при каждой отметке руками — по 9–10 раз за сделку. Теперь: аккаунт один, строка
    одна, пока состояние не сменилось."""
    from pintel_core.external import ocenka
    строки = []
    monkeypatch.setattr(kapp, "log_line", строки.append)
    _android_прочитан(окно, monkeypatch, _АндроидСАккаунтом())
    assert окно.last and окно.статус_сделки == ocenka.СТАТУС_РЕМОНТ
    assert "аккаунт Google (1)" in окно.переклассификация
    состояния = [с for с in строки if с.startswith("состояние: ")]
    assert len(состояния) == 1 and "аккаунт Google (1)" in состояния[0]
    for ключ in ("keys", "vibro", "bio", "charge"):
        окно.s_work.отметить(ключ)
    _тест_прошёл(окно)
    окно.s_work.отметить("glue")
    окно.s_work.отметить("glue")                                # «не работает» — но находка кабеля главнее
    assert окно.статус_сделки == ocenka.СТАТУС_РЕМОНТ
    assert len([с for с in строки if с.startswith("состояние: ")]) == 1, "та же причина — в журнал не пишем"
    # новая сделка, чистый телефон: состояния в журнале нет; отметка «не работает» его меняет
    # на дефект — это перемена, и она в журнале, один раз
    строки.clear()
    _android_прочитан(окно, monkeypatch)
    from PySide6.QtWidgets import QApplication
    for _ in range(10):
        QApplication.processEvents()
    assert окно.статус_сделки == ocenka.СТАТУС_ЧИСТЫЙ and окно.переклассификация is None
    assert not [с for с in строки if с.startswith("состояние: ")]
    окно.s_work.отметить("glue")
    окно.s_work.отметить("glue")
    окно.s_work.отметить("keys")
    assert окно.статус_сделки == ocenka.СТАТУС_ДЕФЕКТ
    assert len([с for с in строки if с.startswith("состояние: ")]) == 1


def test_android_autotests_from_our_app_reach_the_screen_the_status_and_the_parcel(окно, monkeypatch):
    """Телефон проверил себя сам внутри нашего приложения, результат пришёл со страницей теста:
    на экране кассы провалы и «не смог» по строке, остальное одной строкой; провал переводит
    сделку в «Присутствует дефект» (автоцены нет); в посылке боту — словарь автотестов и
    строка словами в комментарии оценщика."""
    from pintel_core import phonetest
    from pintel_core.external import ocenka
    _android_прочитан(окно, monkeypatch)
    assert окно.last and окно.статус_сделки == ocenka.СТАТУС_ЧИСТЫЙ
    res = {**{k: phonetest.ОК for k in phonetest.КЛЮЧИ},
           "автотесты": {"vibration": "fail", "gps": "skip", "wifi": "ok", "bluetooth": "ok", "buttons": "ok"},
           "автотесты_как": {"vibration": "дрожь 0.01 против покоя 0.01", "gps": "спутников не видно"}}
    окно._тест_с_телефона(res)
    строки = [окно.s_work.тест_список.itemAt(i).widget().text() for i in range(окно.s_work.тест_список.count())]
    assert any("Вибромотор — не прошёл (дрожь 0.01" in т for т in строки)
    assert any("GPS — не смог проверить (спутников не видно)" in т for т in строки)
    assert any(т.startswith("✓  в порядке (3): ") and "Wi-Fi" in т and "Кнопки громкости" in т for т in строки)
    assert окно.статус_сделки == ocenka.СТАТУС_ДЕФЕКТ and "Вибромотор" in окно.переклассификация
    assert окно.last["report"]["android"]["автотесты"]["vibration"] == "fail"
    assert "сам телефон не смог проверить: GPS" in окно.last["report"]["не_прочиталось"]
    окно.s_work.цвет_выбран = "BLACK"                        # цвет Android выбирает сотрудник
    п = окно._собрать_посылку(окно.s_work.данные(), клиент_нужен=False)
    assert п["платформа"] == "android" and п["тест_телефона"]["автотесты"]["buttons"] == "ok"
    assert п["сделка"]["phone_status"] == ocenka.СТАТУС_ДЕФЕКТ
    assert "Сам телефон: 3 из 5 в порядке; НЕ ПРОШЛИ: Вибромотор; не смог проверить: GPS" in п["сделка"]["comment_ocenka"]


def test_an_android_older_than_10_is_refused_before_anything_is_read(окно, monkeypatch):
    """Старее Android 10 не принимаем (владелец, 11.12.2026): ворота до IMEI и объёма."""
    окр = _AndroidОкружение()
    окр.props.update({"ro.build.version.release": "9", "ro.build.version.sdk": "28", "ro.build.version.oneui": ""})
    _android_прочитан(окно, monkeypatch, окр)
    assert окно.last is None
    assert "старее 10" in окно.s_work.подсказка.text()
    assert not any("iphonesubinfo" in в for в in окр.вызовы)


def test_intake_screen_switches_between_iphone_and_android():
    """Анкета: iPhone по умолчанию; Android — запечатанного нет (его читают по базе IMEI),
    IMEI с коробки не спрашиваем, в данных стоит платформа."""
    QApplication.instance() or QApplication([])
    а = ui_start.StartScreen("16/38")
    а.начать()
    assert а.данные()["платформа"] == "iphone" and а.кнопки["новый"].isEnabled()
    а.платформа_кнопки["android"].setChecked(True)
    assert а.данные()["платформа"] == "android" and not а.кнопки["новый"].isEnabled()
    а.кнопки["норма"].setChecked(True)
    assert not а._чего_не_хватает() and "Android" in а.подсказка.text()
    а.кнопки["новый"].setEnabled(True)                          # как если бы нажали раньше переключения
    а.кнопки["новый"].setChecked(True)
    assert а._чего_не_хватает() and а.imei_блок.isHidden()
    а.начать()
    assert а.данные()["платформа"] == "iphone"
    а.deleteLater()
