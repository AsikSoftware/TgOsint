# -*- coding: utf-8 -*-
"""Настройки точки: их никто не вписывает руками.

Файла `kiosk.toml` больше нет. Программа — внешняя часть: адрес сервера зашит в сборку,
токен точки вводят в самой программе, настройки приходят с сервера и складываются в копию
рядом с данными. Проверяется то, что ломается у клиента: что программа поднимется и без
связи, что токен переживёт обновление и что страница теста попадёт в сборку.
"""
import os
import re

import pytest

from pintel_kiosk import config

HERE = os.path.dirname(os.path.abspath(__file__))
КОРЕНЬ = os.path.dirname(HERE)


def test_the_point_configures_nothing_by_hand():
    """Ни адреса, ни токена, ни настроек в файле у exe: ровно это и просили убрать.
    Адрес один на всю сеть и лежит в сборке."""
    assert config.СЕРВЕР.startswith("https://")
    assert not os.path.exists(os.path.join(КОРЕНЬ, "kiosk.example.toml")), \
        "пример настроек больше не нужен: на точке ничего не заполняют"
    for ключ in ("server", "token", "server_key"):
        assert ключ not in config.УМОЛЧАНИЯ, f"{ключ} приходит не из настроек"


def test_the_kiosk_starts_without_the_server(tmp_path):
    """Первый запуск или нет связи: программа поднимается на умолчаниях и знает, что
    настроек с сервера у неё ещё нет."""
    cfg = config.load(str(tmp_path))
    assert cfg["_настройки_с_сервера"] is False
    assert cfg["server"] == config.СЕРВЕР and cfg["token"] == ""
    assert cfg["fullscreen"] is True and cfg["apple_history_seconds"] == 90
    assert cfg["point"] == ""                      # имя точки говорит сервер, а не файл


def test_the_token_and_the_settings_survive_an_update(tmp_path):
    """Папку программы сносит и обновление, и переустановка распаковкой поверх. Токен и
    настройки лежат рядом с данными, поэтому ехать на точку заново никто не станет."""
    config.запомнить_токен("pk_точка1", 14, str(tmp_path))
    config.сохранить_настройки({"point": "Алматы-1", "staff_name": "Асылбек",
                                "return_seconds": 45, "чужое": "выкинуть"}, str(tmp_path))
    cfg = config.load(str(tmp_path))
    assert cfg["token"] == "pk_точка1" and cfg["_настройки_с_сервера"] is True
    assert cfg["point_id"] == 14, "id точки — это id магазина в Оценке, он нужен для сделки"
    assert cfg["point"] == "Алматы-1" and cfg["return_seconds"] == 45
    assert "чужое" not in cfg                      # храним только то, что умеем читать


def test_a_broken_cache_does_not_kill_the_kiosk(tmp_path):
    """Файл копии побился (точку выключили на записи) — программа всё равно поднимается:
    у стойки нужен работающий киоск, а не окно Windows с traceback."""
    (tmp_path / config.ФАЙЛ_НАСТРОЕК).write_text("{это не json", encoding="utf-8")
    (tmp_path / config.ФАЙЛ_ТОКЕНА).write_text("тоже не json", encoding="utf-8")
    cfg = config.load(str(tmp_path))
    assert cfg["token"] == "" and cfg["point"] == "" and cfg["fullscreen"] is True


def test_build_workflow_stays_parseable():
    """Сломанный workflow не падает — он просто перестаёт запускаться: GitHub не видит
    триггеры и отвечает «Workflow does not have workflow_dispatch». Так и случилось,
    когда в строке запуска оказалось «: » — YAML принял её за пару ключ-значение."""
    yaml = pytest.importorskip("yaml")
    путь = os.path.join(КОРЕНЬ, "..", ".github", "workflows", "build-doctor.yml")
    if not os.path.isfile(путь):
        pytest.skip("рабочий процесс не в этом дереве")
    with open(путь, encoding="utf-8") as f:
        поток = yaml.safe_load(f)
    триггеры = поток.get(True) or поток.get("on") or {}       # «on:» YAML читает как True
    assert "workflow_dispatch" in триггеры, "сборку нельзя будет запустить вручную"
    шаги = [ш.get("name") for ш in поток["jobs"]["build"]["steps"]]
    assert "Метка сборки" in шаги, "без метки программа не узнает о новой версии"


def test_the_build_carries_a_bridge_for_points_on_the_old_name():
    """Программа переименована в PintelDiagnostics (владелец, 10.12.2026), а на точках живут
    сборки с прежним именем: они ищут в релизе `pintel-kiosk_*.zip`, в нём `pintel-kiosk.exe`,
    а касса на маке — `Contents/MacOS/pintel-kiosk`. Без копий под прежними именами ни одна
    точка на новую сборку не переедет, и заметят это не сразу."""
    путь = os.path.join(КОРЕНЬ, "..", ".github", "workflows", "build-doctor.yml")
    if not os.path.isfile(путь):
        pytest.skip("рабочий процесс не в этом дереве")
    текст = open(путь, encoding="utf-8").read()
    assert "PintelDiagnostics.spec" in текст and "pintel-kiosk.spec" not in текст
    # Windows: копия exe под прежним именем, самопроверка через неё, архив под обоими именами
    assert "Copy-Item dist\\PintelDiagnostics\\PintelDiagnostics.exe dist\\PintelDiagnostics\\pintel-kiosk.exe" in текст
    assert "dist\\PintelDiagnostics\\pintel-kiosk.exe -ArgumentList \"--selftest\"" in текст
    assert "Copy-Item PintelDiagnostics_Windows_x64.zip pintel-kiosk_Windows_x64.zip" in текст
    # Релиз создаётся в двух ветках одного шага: тестовая сборка (владелец, 11.12.2026:
    # «собери, но только отдельно, рабочих не должно коснуться») — предрелизом и БЕЗ архивов
    # под прежним именем, чтобы старой сборке обновляться с него было нечем; рабочая — как и
    # раньше, с обоими архивами. Рабочая ветка — последняя.
    ветки = [к.splitlines()[0] for к in текст.split("gh release create")[1:]]
    assert len(ветки) == 2, ветки
    тестовая, рабочая = ветки
    assert "PintelDiagnostics_Windows_x64.zip pintel-kiosk_Windows_x64.zip" in рабочая
    assert "pintel-kiosk_Windows_x64.zip" not in тестовая and "PintelDiagnostics_Windows_x64.zip" in тестовая
    assert "--prerelease" in текст.split("gh release create")[1].splitlines()[1]
    assert 'if ($env:TEST_BUILD -eq "true")' in текст and "doctor-test-{0}" in текст
    # мак: программа внутри .app и архив — под обоими именами
    assert "Contents/MacOS/PintelDiagnostics dist/PintelDiagnostics.app/Contents/MacOS/pintel-kiosk" in текст
    assert 'cp "PintelDiagnostics_macOS_${ARCH}.zip" "pintel-kiosk_macOS_${ARCH}.zip"' in текст
    assert "PintelDiagnostics_macOS_*.zip pintel-kiosk_macOS_*.zip --clobber" in текст
    # то, что программа просит у релиза, в релизе есть
    assert config.УМОЛЧАНИЯ["update_asset"] == "PintelDiagnostics_Windows_x64.zip"


@pytest.mark.parametrize("имя", ["config.example.toml", "server.example.toml"])
def test_other_shipped_examples_parse(имя):
    import tomllib
    with open(os.path.join(КОРЕНЬ, имя), "rb") as f:
        tomllib.load(f)


def test_the_phone_test_ships_with_the_build():
    """Страница теста и мини-сервер должны попасть в exe: без страницы киоск покажет QR,
    по которому телефон клиента увидит «страница не найдена» посреди сделки."""
    спека = open(os.path.join(КОРЕНЬ, "PintelDiagnostics.spec"), encoding="utf-8").read()
    assert "pintel_kiosk.phoneweb" in спека and "pintel_core.phonetest" in спека
    # страница общая: её отдаёт и мини-сервер киоска, и наш сервер на домене
    assert "('pintel_core/assets', 'pintel_core/assets')" in спека, "страница лежит в assets ядра"
    assert os.path.exists(os.path.join(КОРЕНЬ, "pintel_core", "assets", "diag.html"))
    assert config.УМОЛЧАНИЯ["phone_test_port"] == 8765


def test_the_settings_names_match_the_server():
    """Сервер присылает ровно этот набор ключей. Разойдутся — настройка молча не доедет,
    и понять это можно будет только по жалобе с точки."""
    спис = open(os.path.join(КОРЕНЬ, "pintel_server", "services", "kiosk_settings.py"),
                encoding="utf-8").read()
    серверные = set(re.findall(r'^    "([a-z_]+)":', спис, re.M))
    наши = set(config.УМОЛЧАНИЯ) - {"point", "staff_name"}     # их сервер добавляет отдельно
    assert наши <= серверные, "эти ключи программа ждёт, а сервер не присылает: " + \
        ", ".join(sorted(наши - серверные))


def test_the_old_file_is_not_read_at_all(tmp_path, monkeypatch):
    """Старый `kiosk.toml` мог остаться рядом с exe — и программа не смеет взять из него ничего.

    Иначе на точке тихо работает одно, а в кассе написано другое: самая дорогая поломка из
    всех, потому что увидеть её можно только съездив к этому компьютеру."""
    программа = tmp_path / "Pintel"
    программа.mkdir()
    (программа / "kiosk.toml").write_text(
        'ocenka_bot = "СтарыйБот"\nocenka_bot_token = "123:ABC"\nocenka_chat_id = "-1001"\n'
        'staff_name = "кто-то давний"\nupdate_token = "ghp_старый"\n', encoding="utf-8")
    monkeypatch.setattr(config, "app_dir", lambda: str(программа))

    cfg = config.load(str(tmp_path))
    assert cfg["ocenka_bot"] == "" and cfg["ocenka_chat_id"] == ""
    assert cfg["ocenka_bot_token"] == "" and cfg["update_token"] == ""
    assert cfg["staff_name"] == "", "кто у кассы — только из карточки точки в базе"

    config.сохранить_настройки({"ocenka_bot": "ПравильныйБот"}, str(tmp_path))
    assert config.load(str(tmp_path))["ocenka_bot"] == "ПравильныйБот"   # источник один: сервер


def test_the_mac_build_is_signed_after_the_last_file_goes_into_the_app():
    """Мак говорил «программа повреждена» на каждой ручной установке (владелец, 15.12.2026):
    PyInstaller подписывает .app, а сборка потом кладёт внутрь build_info.json и копию
    pintel-kiosk — печать подписи ломается, и Gatekeeper отвергает скачанный архив.
    Подпись обязана идти последней, после всех добавлений, с проверкой печати, и только
    потом — упаковка; нотаризация — после подписи и до упаковки, иначе печать Apple в архив
    не попадёт."""
    путь = os.path.join(КОРЕНЬ, "..", ".github", "workflows", "build-doctor.yml")
    if not os.path.isfile(путь):
        pytest.skip("рабочий процесс не в этом дереве")
    текст = open(путь, encoding="utf-8").read()
    мак = текст[текст.index("build-macos:"):]
    метка = мак.index("Contents/MacOS/build_info.json")
    мост = мак.index("Contents/MacOS/PintelDiagnostics dist/PintelDiagnostics.app/Contents/MacOS/pintel-kiosk")
    подпись = мак.index("codesign --force --deep --sign - dist/PintelDiagnostics.app")
    настоящая = мак.index("--options runtime --timestamp --entitlements entitlements.plist")
    проверка = мак.index("codesign --verify --deep --strict")
    нотаризация = мак.index("xcrun notarytool submit")
    упаковка = мак.index('ditto -c -k --sequesterRsrc --keepParent dist/PintelDiagnostics.app "PintelDiagnostics_macOS_')
    assert max(метка, мост) < min(подпись, настоящая) < проверка < нотаризация < упаковка
    assert os.path.isfile(os.path.join(КОРЕНЬ, "entitlements.plist")), "без файла разрешений настоящая подпись не соберётся"
