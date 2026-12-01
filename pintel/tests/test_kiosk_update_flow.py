# -*- coding: utf-8 -*-
"""Обязательное обновление при запуске — и его единственное исключение.

Работать на точке на старой сборке нельзя: исправленная ошибка иначе неделями живёт на
части точек, потому что следить за версиями оценщику некогда. Но и запирать точку, когда
обновиться не вышло, нельзя: пропал интернет или прилёг GitHub — встанет выкуп везде
сразу, а это дороже старой сборки.
"""
import os
import tempfile

import pytest

pytest.importorskip("PySide6")                        # лёгкий job CI ставит Qt не везде
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp())

from PySide6.QtWidgets import QApplication            # noqa: E402

from pintel_kiosk import app as kapp                  # noqa: E402
from pintel_kiosk import config as kconfig            # noqa: E402


@pytest.fixture
def окно(monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(kapp.Poller, "run", lambda self: None)
    monkeypatch.setattr(kapp.NetThread, "run", lambda self: None)
    # update_repo пустой: сам опрос GitHub здесь не проверяется, а его поток роняет прогон
    w = kapp.KioskWindow({**kconfig.УМОЛЧАНИЯ, "server": kconfig.СЕРВЕР, "token": "pk_тест",
                          "point": "16/38", "update_repo": ""})
    yield w
    for поток in (w.poller, w.net):
        поток.stop()
        поток.wait(2000)
    w.close()
    w.deleteLater()


def test_found_update_installs_itself(окно, monkeypatch):
    """Нашлась новая сборка — ставим сразу, не спрашивая и не ожидая нажатия."""
    ставили = []
    monkeypatch.setattr(окно, "обновиться", lambda: ставили.append(True))
    окно._обновление_найдено({"есть": True, "тег": "doctor-50", "url": "u"})
    assert ставили == [True] and окно.обновление_ставится is True


def test_no_deal_is_started_while_updating(окно, monkeypatch):
    """Пока идёт подмена, сделку начинать нельзя: через секунду программа закроется, и
    начатая оценка пропадёт вместе с ней."""
    monkeypatch.setattr(окно, "обновиться", lambda: None)
    окно._обновление_найдено({"есть": True, "тег": "doctor-50", "url": "u"})
    окно.начать_сделку()
    assert окно.state == "idle" and окно.stack.currentWidget() is not окно.s_work


def test_a_failed_update_does_not_lock_the_point(окно, monkeypatch):
    """GitHub недоступен — точка продолжает работать на текущей версии.

    Это важнее свежести: встанет выкуп на всех точках разом."""
    monkeypatch.setattr(окно, "обновиться", lambda: None)
    окно._обновление_найдено({"есть": True, "тег": "doctor-50", "url": "u"})
    окно._обновление_сорвалось("нет связи: ConnectError")

    assert окно.обновление_ставится is False
    окно.начать_сделку()
    assert окно.state == "link" and окно.stack.currentWidget() is окно.s_link   # сделка начинается с привязки


def test_nothing_new_means_nothing_happens(окно, monkeypatch):
    """Обновления нет — экран ожидания не трогаем и сделку не блокируем."""
    monkeypatch.setattr(окно, "обновиться", lambda: pytest.fail("ставить нечего"))
    окно._обновление_найдено({"есть": False, "почему": "уже последняя"})
    assert окно.обновление_ставится is False
    окно.начать_сделку()
    assert окно.state == "link"


# ---------------------------------------------------------------- приказы администратора
#
# 30.11.2026: токен обновления в настройках просрочился, и четырнадцать касс четыре дня
# сидели на старой сборке. Приказ был один — «обновиться», а нужны были «перечитай
# настройки» и «перезапустись»: очищенную настройку работающая программа не применяет.


def test_the_order_to_reread_settings_applies_a_cleared_one(окно, monkeypatch):
    """Настройку, которую на сервере ОЧИСТИЛИ, приказ обязан применить.

    Без этого очищенное значение доходит только со второго запуска программы, и лечится
    это объездом точек по телефону."""
    окно.cfg["update_token"] = "ghp_просрочен"
    окно._настройки_сервера({"настройки": {"update_token": "", "point": "16/38"}}, приказ=True)
    assert окно.cfg["update_token"] == ""


def test_settings_that_came_on_their_own_do_not_wipe_what_is_filled_in(окно):
    """А сами по себе, при запуске, пустые значения по-прежнему не стирают настроенного:
    точка, обновившаяся раньше, чем настройки завели в базе, осталась бы без бота Оценки."""
    окно.cfg["ocenka_bot_token"] = "живой"
    окно._настройки_сервера({"настройки": {"ocenka_bot_token": "", "point": "16/38"}})
    assert окно.cfg["ocenka_bot_token"] == "живой"


def test_the_restart_order_waits_for_a_free_minute(окно, monkeypatch):
    """Перезапуск посреди сделки закрыл бы программу с телефоном клиента на кабеле."""
    перезапуски = []
    from pintel_kiosk import updater
    monkeypatch.setattr(updater, "перезапустить",
                        lambda *a, **k: перезапуски.append(a) or "сценарий")
    monkeypatch.setattr(окно, "close", lambda: None)

    окно.начать_сделку()                       # точка занята
    окно._команда_с_сервера("перезапуститься")
    assert перезапуски == [], "программу закрыли посреди сделки"
    assert окно.перезапуск_велели is True and окно.перезапуск_жду.isActive()

    окно.state = "idle"                        # сделка закончилась
    окно._перезапустить_когда_свободно()
    assert len(перезапуски) == 1
    assert окно.перезапуск_велели is False and not окно.перезапуск_жду.isActive()


def test_an_update_being_installed_wins_over_the_restart_order(окно, monkeypatch):
    """Обновление и так поднимет программу заново — перезапускать её поверх подмены нельзя."""
    from pintel_kiosk import updater
    monkeypatch.setattr(updater, "перезапустить",
                        lambda *a, **k: pytest.fail("перезапуск поверх обновления"))
    monkeypatch.setattr(окно, "обновиться", lambda: None)
    окно._обновление_найдено({"есть": True, "тег": "doctor-121", "url": "u"})
    окно._команда_с_сервера("перезапуститься")
    assert not окно.перезапуск_жду.isActive()


def test_an_unknown_order_is_written_down_and_ignored(окно, monkeypatch):
    """Приказ незнакомого вида — не повод что-то делать. Сервер новее кассы бывает всегда."""
    from pintel_kiosk import updater
    monkeypatch.setattr(updater, "перезапустить", lambda *a, **k: pytest.fail("не тот приказ"))
    monkeypatch.setattr(окно, "_проверить_обновление", lambda: pytest.fail("не тот приказ"))
    окно._команда_с_сервера("станцуй")
    assert окно.перезапуск_велели is False


def test_the_heartbeat_tells_the_server_which_build_is_installed(monkeypatch):
    """Пульс обязан везти метку сборки.

    Версия пакета (`0.9.0`) одна на все кассы, и по ней не видно, доехала ли починка до
    точки. 30.11.2026 ответить на это можно было только копанием в журнале точки."""
    from pintel_kiosk import updater

    monkeypatch.setattr(updater, "свой_тег", lambda: "doctor-121")
    поток = kapp.NetThread(client=None, cfg=dict(kconfig.УМОЛЧАНИЯ))
    assert поток.сборка == "doctor-121"
