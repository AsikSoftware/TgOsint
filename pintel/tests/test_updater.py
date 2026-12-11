# -*- coding: utf-8 -*-
"""Обновление по интернету: ездить по точкам с флешкой никто не станет.

Подмену папки проверить здесь нечем — она только под Windows и только на живой машине.
Поэтому проверяем всё, что можно проверить до неё: решение «обновляться или нет», защиту
распаковки и текст сценария, который и делает подмену.
"""
import glob
import os
import sys
import zipfile

import httpx
import pytest

from pintel_kiosk import updater

АРХИВ = "PintelDiagnostics_Windows_x64.zip"


@pytest.fixture(autouse=True)
def _точка_на_windows(monkeypatch):
    """Этот файл — про windows-точку, и решения, зависящие от системы, проверяются на ней.

    Без этого на маке разработчика те же проверки уходят в маковские ветки и показывают
    поломку там, где её нет: касса для мака проверяется отдельно, в tests/test_kiosk_mac.py."""
    monkeypatch.setattr(sys, "platform", "win32")


def релиз(тег="doctor-46", имя=АРХИВ):
    return {"tag_name": тег, "name": f"Pintel — сборка #{тег[-2:]}",
            "assets": [{"name": имя, "url": "https://api.github.com/a/1", "size": 55_000_000}]}


@pytest.mark.parametrize("свой,ждём,почему", [
    ("doctor-45", True, ""),
    ("doctor-46", False, "уже последняя"),
    ("", False, "сборка без метки"),          # запущено из исходников — не трогаем
])
def test_decides_by_the_release_tag(свой, ждём, почему):
    итог = updater.разобрать_релиз(релиз(), АРХИВ, свой)
    assert итог["есть"] is ждём and почему in итог["почему"]


@pytest.mark.parametrize("свой", ["doctor-47", "doctor-46"])
def test_update_never_goes_backwards(свой):
    """Откатиться назад касса не имеет права.

    Плохой релиз откатывают его удалением — и тогда GitHub отдаёт в «latest» предыдущий.
    Сравнение тегов «не равно» молча съехало бы на старую сборку на всех точках сразу, да
    ещё и предлагало бы это при каждой проверке."""
    итог = updater.разобрать_релиз(релиз("doctor-46"), АРХИВ, свой)
    assert итог["есть"] is False, итог
    assert "уже последняя" in итог["почему"] or "свежее релиза" in итог["почему"], итог


def test_versions_are_compared_as_numbers_not_text():
    """«doctor-9» как текст больше «doctor-46» — сравнение строк дало бы «обновление не
    нужно» и точка осталась бы на девятой сборке навсегда."""
    assert updater.разобрать_релиз(релиз("doctor-46"), АРХИВ, "doctor-9")["есть"] is True


def test_unknown_tag_shape_does_not_install_anything():
    """Тег не нашего вида сравнить нельзя. Тогда лучше ничего не ставить и сказать это
    вслух, чем наугад подменить рабочую программу на точке."""
    итог = updater.разобрать_релиз(релиз("v2.0-beta"), АРХИВ, "doctor-46")
    assert итог["есть"] is False and "вручную" in итог["почему"]


def test_a_test_build_never_updates_itself_and_says_so_on_screen():
    """Тестовая сборка (предрелиз doctor-test-N) стоит на машине для проверки: рабочий релиз —
    и старше, и новее — её не трогает, иначе посреди отладки проверяли бы другую программу.
    Точки её не видят и так: они спрашивают только /releases/latest, предрелизов там нет."""
    for релиз_тег in ("doctor-133", "doctor-150"):
        итог = updater.разобрать_релиз(релиз(релиз_тег), АРХИВ, "doctor-test-140")
        assert итог["есть"] is False and "тестовая сборка" in итог["почему"], итог
    assert updater.тестовая("doctor-test-140") and not updater.тестовая("doctor-140")
    assert "ТЕСТОВАЯ сборка 140" in updater.версия_словами("doctor-test-140")
    assert updater.версия_словами("doctor-140").endswith("(сборка 140)")


def test_release_without_our_archive_is_not_an_update():
    """В релизе лежат три архива; если нашего нет — обновляться нечем."""
    итог = updater.разобрать_релиз(релиз(имя="pintel-server_Windows_x64.zip"), АРХИВ, "doctor-45")
    assert итог["есть"] is False and "нет нужного архива" in итог["почему"]


def test_no_network_is_not_an_update(monkeypatch):
    """Точка без интернета не должна видеть ошибок на экране — просто нет обновления."""
    def рвётся(*a, **k):
        raise httpx.ConnectError("нет сети")
    monkeypatch.setattr(httpx, "get", рвётся)
    итог = updater.проверить("AsikSoftware/TgOsint", "ghp_x", АРХИВ, свой="doctor-45")
    assert итог["есть"] is False and "нет связи" in итог["почему"]


def test_github_refusal_is_reported_not_swallowed(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(401, json={}))
    итог = updater.проверить("AsikSoftware/TgOsint", "ghp_x", АРХИВ, свой="doctor-45")
    assert итог["есть"] is False and "401" in итог["почему"]


def test_check_works_without_a_token(monkeypatch):
    """Репозиторий открыт, и точка без токена в настройках обязана узнавать о сборке.

    Раньше проверка не делалась вовсе и молча: на 16/38 за всё время работы — ни одной
    строки об обновлении, то есть исправления до этой точки не доезжали никогда."""
    поймали = {}

    def отдать(url, headers=None, **k):
        поймали["заголовки"] = dict(headers or {})
        return httpx.Response(200, json=релиз())

    monkeypatch.setattr(httpx, "get", отдать)
    итог = updater.проверить("AsikSoftware/TgOsint", "", АРХИВ, свой="doctor-45")
    assert итог["есть"] is True
    assert "Authorization" not in поймали["заголовки"]


def test_check_is_skipped_without_a_repo():
    assert updater.проверить("", "ghp_x", АРХИВ)["есть"] is False


def test_unpack_refuses_to_write_outside_its_folder(tmp_path):
    """Архив скачан из сети: путь вида ../../ не должен вынести файл мимо папки."""
    злой = tmp_path / "злой.zip"
    with zipfile.ZipFile(злой, "w") as z:
        z.writestr("../сбежал.txt", "ой")
    with pytest.raises(RuntimeError, match="мимо папки"):
        updater.распаковать(str(злой), str(tmp_path / "куда"))
    assert not (tmp_path / "сбежал.txt").exists()


def test_unpack_finds_the_program_folder(tmp_path):
    архив = tmp_path / "ok.zip"
    with zipfile.ZipFile(архив, "w") as z:
        z.writestr("PintelDiagnostics/PintelDiagnostics.exe", "MZ")
        z.writestr("PintelDiagnostics/_internal/что-то.dll", "...")
    папка = updater.распаковать(str(архив), str(tmp_path / "новая"))
    assert os.path.isfile(os.path.join(папка, "PintelDiagnostics.exe"))


def test_unpack_without_the_exe_is_an_error(tmp_path):
    архив = tmp_path / "пусто.zip"
    with zipfile.ZipFile(архив, "w") as z:
        z.writestr("readme.txt", "ничего")
    with pytest.raises(RuntimeError, match="нет PintelDiagnostics.exe"):
        updater.распаковать(str(архив), str(tmp_path / "н"))


def test_update_keeps_what_the_point_put_next_to_the_exe(tmp_path):
    """Подмена уносит папку программы целиком.

    Токен точки и настройки лежат не здесь, а рядом с данными, и обновление им не страшно.
    Но на точке могли положить что-то своё рядом с exe — его переносим: правило простое и
    не требует списка имён, своё это всё, чего в новой сборке нет."""
    установлена, новая = tmp_path / "Pintel", tmp_path / "new"
    установлена.mkdir(), новая.mkdir()
    (установлена / "PintelDiagnostics.exe").write_text("старая", encoding="utf-8")
    (установлена / "принтер.ini").write_text("своё", encoding="utf-8")   # что угодно своё
    (новая / "PintelDiagnostics.exe").write_text("новая", encoding="utf-8")
    (новая / "ПРОЧТИ.txt").write_text("из сборки", encoding="utf-8")

    перенесли = updater.перенести_своё(str(установлена), str(новая))

    assert "принтер.ini" in перенесли
    assert (новая / "принтер.ini").read_text(encoding="utf-8") == "своё"
    assert (новая / "PintelDiagnostics.exe").read_text(encoding="utf-8") == "новая"  # exe не трогаем
    assert "PintelDiagnostics.exe" not in перенесли


def test_update_does_not_drag_old_libraries_along(tmp_path):
    """Переносим только то, что лежит рядом с exe. Внутрь _internal не лезем: иначе
    обновление тащило бы за собой библиотеки от прошлой версии."""
    установлена, новая = tmp_path / "Pintel", tmp_path / "new"
    (установлена / "_internal").mkdir(parents=True)
    (установлена / "_internal" / "старая.pyd").write_text("хлам", encoding="utf-8")
    новая.mkdir()
    (новая / "_internal").mkdir()

    updater.перенести_своё(str(установлена), str(новая))

    assert not (новая / "_internal" / "старая.pyd").exists()


def test_script_waits_backs_up_and_can_roll_back():
    """Сценарий подменяет папку, пока программа закрыта. Старая версия уезжает рядом:
    не поднимется новая — вернуть прежнюю можно руками."""
    текст = updater.сценарий(r"C:\\u\\upd\\doctor-46\\PintelDiagnostics", r"C:\\Pintel",
                             r"C:\\Pintel\\PintelDiagnostics.exe")
    assert "tasklist" in текст and "goto ожидание" in текст        # ждёт, пока exe закроется
    assert "C:\\\\Pintel.bak" in текст                             # старая версия сохранена
    assert текст.count("robocopy") == 3                            # в резерв, новая, откат
    assert текст.rstrip().endswith('start "" "C:\\\\Pintel\\\\PintelDiagnostics.exe"')
    assert "\r\n" in текст                                         # .cmd читается только с CRLF


def test_build_tag_is_absent_in_sources():
    """Из исходников программа не обновляется: метки релиза у неё нет."""
    assert updater.свой_тег() == ""
    assert updater.версия_словами("doctor-46").endswith("(сборка 46)")


def test_the_exe_icon_is_in_the_form_windows_shows():
    """Значок программы: мелкие кадры без сжатия, PNG только у 256×256.

    Pillow по умолчанию сжимает PNG-ом все кадры, а Windows надёжно понимает PNG внутри
    значка лишь у самого крупного: с таким файлом у exe в Проводнике стояла заглушка.
    Файл собирает `tools/значок.py`; здесь проверяем, что в репозитории лежит именно он."""
    import importlib.util
    путь = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "exe_icon.py")
    spec = importlib.util.spec_from_file_location("exe_icon", путь)
    exe_icon = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(exe_icon)
    кадры = dict(exe_icon.кадры_ico())
    assert {16, 24, 32, 48, 256} <= set(кадры), sorted(кадры)
    for сторона, данные in кадры.items():
        png = данные[:8] == b"\x89PNG\r\n\x1a\n"
        assert png == (сторона == 256), f"кадр {сторона}: {'PNG' if png else 'без сжатия'}"
        if not png:
            assert данные[:4] == (40).to_bytes(4, "little"), f"кадр {сторона}: нет заголовка BMP"
            assert len(данные) == 40 + сторона * сторона * 4 + ((сторона + 31) // 32) * 4 * сторона


def test_a_dead_token_does_not_lock_the_point_on_an_old_build(monkeypatch):
    """Токен в настройках не принят — спрашиваем без него, а не замираем.

    27–30.11.2026: токен обновления в настройках просрочился, и ВСЕ четырнадцать касс четыре
    дня отвечали «GitHub ответил 401». Вылечить это обновлением нельзя — обновление и есть
    то, что токен не даёт забрать. Релизы лежат в открытом репозитории, спросить их можно и
    без ключа, поэтому негодный токен обязан просто отбрасываться."""
    спросили = []

    def отдать(url, headers=None, **k):
        спросили.append(dict(headers or {}))
        if "Authorization" in (headers or {}):
            return httpx.Response(401, json={"message": "Bad credentials"})
        return httpx.Response(200, json=релиз())

    monkeypatch.setattr(httpx, "get", отдать)
    итог = updater.проверить("AsikSoftware/TgOsint", "ghp_просрочен", АРХИВ, свой="doctor-45")
    assert итог["есть"] is True, итог
    assert итог.get("токен_не_принят") is True, "касса должна сказать это в журнал"
    assert len(спросили) == 2 and "Authorization" not in спросили[1]


def test_a_good_token_is_not_thrown_away(monkeypatch):
    """Отказ от токена — только на 401. Иначе закрытый репозиторий перестал бы читаться
    вовсе, а про настоящую беду с доступом никто бы не узнал."""
    спросили = []

    def отдать(url, headers=None, **k):
        спросили.append(dict(headers or {}))
        return httpx.Response(200, json=релиз())

    monkeypatch.setattr(httpx, "get", отдать)
    итог = updater.проверить("AsikSoftware/TgOsint", "ghp_живой", АРХИВ, свой="doctor-45")
    assert итог["есть"] is True and "токен_не_принят" not in итог
    assert len(спросили) == 1 and спросили[0]["Authorization"] == "Bearer ghp_живой"


def test_the_archive_is_downloaded_without_the_dead_token_too(tmp_path, monkeypatch):
    """Проверка обошлась без токена — скачивание обязано тоже. Иначе точка увидит новую
    сборку, напишет «ставим» и сорвётся на 401 при скачивании, каждые 15 минут."""
    спросили = []

    class Поток:
        def __init__(self, код, тело=b""):
            self.status_code, self._тело = код, тело

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("отказ", request=None, response=None)

        def iter_bytes(self, _=None):
            yield self._тело

    def поток(метод, url, headers=None, **k):
        спросили.append(dict(headers or {}))
        if "Authorization" in (headers or {}):
            return Поток(401)
        return Поток(200, "тут был бы архив".encode("utf-8"))

    monkeypatch.setattr(httpx, "stream", поток)
    куда = str(tmp_path / "update" / "doctor-46.zip")
    assert updater.скачать("https://api.github.com/a/1", "ghp_просрочен", куда) == куда
    assert open(куда, "rb").read() == "тут был бы архив".encode("utf-8")
    assert len(спросили) == 2 and "Authorization" not in спросили[1]


def test_two_programs_on_one_machine_do_not_fight_over_the_download(monkeypatch, tmp_path):
    """Черновик скачивания — со своим номером процесса, и после срыва он не остаётся.

    02.12.2026 по журналам точек: обновление падало «WinError 32: файл занят другим
    процессом» на `update\\doctor-N.zip.part`, и так каждые 15 минут. Сценарий подмены
    запускает новую программу, пока старая ещё жива, — и обе писали в один и тот же
    черновик. Точка оставалась на прошлой сборке навсегда: вылечить это обновлением
    нельзя, обновление и есть то, что ломалось."""
    import httpx
    from pintel_kiosk import updater

    class Поток:
        def __init__(self, код, тело=b""):
            self.status_code, self._тело = код, тело

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("отказ", request=None, response=None)

        def iter_bytes(self, _=None):
            yield self._тело

    куда = str(tmp_path / "update" / "doctor-77.zip")

    # имя черновика принадлежит этому процессу, а не всем сразу
    черновики = []

    def поток(метод, url, headers=None, **k):
        черновики.append(sorted(os.path.basename(f) for f in glob.glob(куда + ".part*")))
        return Поток(200, b"archive")

    monkeypatch.setattr(httpx, "stream", поток)
    assert updater.скачать("https://api.github.com/a/1", "", куда) == куда
    assert glob.glob(куда + ".part*") == [], "черновик после удачи не остаётся"

    # сорвалось — черновик убран, в папке не копится
    def упасть(метод, url, headers=None, **k):
        return Поток(500)

    monkeypatch.setattr(httpx, "stream", упасть)
    with pytest.raises(Exception):
        updater.скачать("https://api.github.com/a/1", "", куда)
    assert glob.glob(куда + ".part*") == [], "после срыва черновик обязан исчезнуть"


# ───────────── переименование: pintel-kiosk → PintelDiagnostics (владелец, 10.12.2026) ─────────────

def _путь(п: str) -> str:
    return str(п).replace("\\", "/")


def test_a_point_started_under_the_old_name_hands_over_to_the_new_one():
    """Прежняя сборка после подмены папки запускает pintel-kiosk.exe — имя зашито в её сценарии, —
    и ярлыки на точках ведут на него же. В новой сборке это копия программы, и дело у неё одно:
    передать работу PintelDiagnostics.exe рядом."""
    есть = lambda п: _путь(п).endswith("/Pintel/PintelDiagnostics.exe")   # noqa: E731
    assert _путь(updater.новое_имя_рядом("C:/Pintel/pintel-kiosk.exe", есть=есть)) == "C:/Pintel/PintelDiagnostics.exe"
    assert updater.новое_имя_рядом("C:/Pintel/PINTEL-KIOSK.EXE", есть=есть), "регистр имени Windows не различает"
    # под своим именем передавать нечего; как и когда новой программы рядом нет
    assert updater.новое_имя_рядом("C:/Pintel/PintelDiagnostics.exe", есть=есть) == ""
    assert updater.новое_имя_рядом("C:/Pintel/pintel-kiosk.exe", есть=lambda п: False) == ""


def test_handover_runs_the_new_exe_with_the_same_arguments(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "C:/Pintel/pintel-kiosk.exe")
    monkeypatch.setattr(updater, "новое_имя_рядом", lambda exe, **_: "C:/Pintel/PintelDiagnostics.exe")
    запуски = []

    class Процесс:
        def __init__(self, команда, **_):
            запуски.append(команда)

        def wait(self):
            return 3

    monkeypatch.setattr(updater.subprocess, "Popen", Процесс)
    # касса: новая программа живёт дальше сама, а мы выходим сразу — иначе рядом висел бы
    # процесс под прежним именем, и следующее обновление не смогло бы его подменить
    assert updater.передать_новому_имени([]) == 0
    assert запуски[-1] == ["C:/Pintel/PintelDiagnostics.exe"]
    # служебный запуск: дождаться итога и вернуть его — код выхода читает сборка
    assert updater.передать_новому_имени(["--selftest", "итог.txt"]) == 3
    assert запуски[-1] == ["C:/Pintel/PintelDiagnostics.exe", "--selftest", "итог.txt"]


def test_no_handover_from_sources_or_under_the_new_name(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "executable", "C:/Pintel/pintel-kiosk.exe")
    assert updater.передать_новому_имени([]) is None, "из исходников — передавать нечего"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "C:/Pintel/PintelDiagnostics.exe")
    assert updater.передать_новому_имени([]) is None, "уже под своим именем"


def test_the_program_asks_the_release_for_its_new_archive():
    assert updater.архив_этой_системы("что угодно") == "PintelDiagnostics_Windows_x64.zip"
    assert updater.EXE == "PintelDiagnostics.exe" and updater.СТАРЫЙ_EXE == "pintel-kiosk.exe"
