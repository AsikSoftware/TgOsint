# -*- coding: utf-8 -*-
"""Правка бота Оценки `ishod_patch.py`: бонус за оценку — при оценке, причины — исходы.

Кода бота в репозитории нет — правка ложится заменой на то, что стоит на сервере. Здесь
подменный каталог бота с теми же строками-якорями: проверяем, что правка ложится ровно один
раз, ничего не делает во второй, не трогает НИЧЕГО, если якорь не нашёлся, и что получается
то, что нужно.
"""
import importlib.util
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ПРАВКА = os.path.join(HERE, "..", "deploy", "оценка_бот", "ishod_patch.py")


@pytest.fixture(scope="module")
def правка():
    spec = importlib.util.spec_from_file_location("ishod_patch", ПРАВКА)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture
def бот(tmp_path, правка):
    """Подменный каталог бота: четыре файла с якорями правки, как они стоят на сервере."""
    (tmp_path / "keyboards").mkdir()
    (tmp_path / "handlers" / "ocenka").mkdir(parents=True)
    (tmp_path / "keyboards" / "keyboards.py").write_text(
        "class CauseCallback(CallbackData, prefix=\"cause\"):\n    code: str\n    device_id: int\n\n\n"
        + правка.ПРИЧИНЫ_БЫЛО + "\n\ndef cause(lang, device_id, back_mode=None):\n    pass\n",
        encoding="utf-8")
    (tmp_path / "handlers" / "ocenka" / "post_grade.py").write_text(
        "from keyboards import keyboards\n\n\n" + правка.ПОМОЩНИК_БЫЛО
        + "        call, callback_data, bot, state, lang):\n    code = callback_data.code\n"
        + правка.ВЫБОР_БЫЛО + "\n\n@router_ocenka_post_grade.message(OcenkaState.cause)\n"
        "async def collect_custom_close_reason(message, bot, state, lang):\n" + правка.СВОЯ_БЫЛО,
        encoding="utf-8")
    (tmp_path / "handlers" / "ocenka" / "flow.py").write_text(
        правка.FLOW_ИМПОРТ_БЫЛО + "    create_tex,\n)\n\n\nasync def handle(call, bot, state, lang):\n"
        + правка.FLOW_БЫЛО, encoding="utf-8")
    (tmp_path / "handlers" / "ocenka" / "admin.py").write_text(
        правка.ADMIN_ИМПОРТ_БЫЛО + "\n\nasync def collect(message, bot, state, lang):\n" + правка.ADMIN_БЫЛО,
        encoding="utf-8")
    return tmp_path


def поставить(бот, *ключи):
    return subprocess.run([sys.executable, ПРАВКА, str(бот), *ключи], capture_output=True, text=True)


def test_the_patch_lands_once_in_all_four_files(бот):
    проверка = поставить(бот, "--check")
    assert проверка.returncode == 0, проверка.stderr
    for имя in ("keyboards/keyboards.py", "handlers/ocenka/post_grade.py",
                "handlers/ocenka/flow.py", "handlers/ocenka/admin.py"):
        assert имя in проверка.stdout

    assert поставить(бот).returncode == 0
    кнопки = (бот / "keyboards" / "keyboards.py").read_text(encoding="utf-8")
    # причины — исходы; «Клиент думает» и «Просто оценил» остались только в старых кодах
    новые = кнопки[кнопки.index("CAUSES = {"):кнопки.index("CAUSES_OLD")]
    assert all(x in новые for x in ("Не сошлись в цене", "Хотел только узнать цену",
                                    "Телефон не подходит", "Банк не одобрил", "Перекупщик", "Свой ответ"))
    assert "Клиент думает" not in новые and "Просто оценил" not in новые and "Дешево" not in новые
    assert '"5": "Клиент думает"' in кнопки                 # старые кнопки по-прежнему понимаются
    assert 'CAUSE_PRICE = "price"' in кнопки

    закрытие = (бот / "handlers" / "ocenka" / "post_grade.py").read_text(encoding="utf-8")
    assert "def _сумма_клиента(" in закрытие
    assert "keyboards.CAUSES_OLD.get(code)" in закрытие
    assert "cause_code=code" in закрытие and 'data.get("cause_code") == keyboards.CAUSE_PRICE' in закрытие
    assert закрытие.count('fields={"comment_close": cause_text, "status_id": 5}') == 2

    автоцена = (бот / "handlers" / "ocenka" / "flow.py").read_text(encoding="utf-8")
    assert "    bonus_add_and_send,\n" in автоцена
    assert "await bonus_add_and_send(bonus_price_id=1, user_chat_id=call.message.chat.id," in автоцена
    админ = (бот / "handlers" / "ocenka" / "admin.py").read_text(encoding="utf-8")
    assert "from utils.utils import bonus_add_and_send, create_tex" in админ
    assert "await bonus_add_and_send(bonus_price_id=1, user_chat_id=device.grader.chat_id or message.chat.id" in админ

    # рядом лежат копии прежних файлов: на сервере git нет
    assert len(list((бот / "keyboards").glob("keyboards.py.bak_*"))) == 1
    assert len(list((бот / "handlers" / "ocenka").glob("*.bak_*"))) == 3


def test_running_it_twice_changes_nothing(бот):
    assert поставить(бот).returncode == 0
    первый = (бот / "handlers" / "ocenka" / "post_grade.py").read_text(encoding="utf-8")
    второй = поставить(бот)
    assert второй.returncode == 0 and "уже поправлено" in второй.stdout
    assert (бот / "handlers" / "ocenka" / "post_grade.py").read_text(encoding="utf-8") == первый
    assert len(list((бот / "handlers" / "ocenka").glob("*.bak_*"))) == 3


def test_an_anchor_that_moved_stops_everything(бот):
    """Якорь не нашёлся в одном файле — не меняется ни один: половинная правка хуже никакой."""
    путь = бот / "handlers" / "ocenka" / "admin.py"
    путь.write_text(путь.read_text(encoding="utf-8").replace("if not device or not device.grader:",
                                                             "if device is None:"), encoding="utf-8")
    было = {p: p.read_text(encoding="utf-8") for p in бот.rglob("*.py")}
    итог = поставить(бот)
    assert итог.returncode != 0 and "не трогаю НИЧЕГО" in итог.stderr
    assert {p: p.read_text(encoding="utf-8") for p in бот.rglob("*.py")} == было
    assert not list(бот.rglob("*.bak_*"))


def test_the_client_sum_is_read_the_way_people_write_it(правка):
    """«150000», «150 000», «150к», «150.000 тг» — одна и та же сумма; мусор и опечатка
    («17» вместо «170 000») — не сумма, спросим ещё раз."""
    исходник = правка.ПОМОЩНИК_СТАЛО.split("\n\n\n@router")[0]
    ns = {}
    exec(исходник, ns)                                           # noqa: S102 — свой же текст правки
    сумма = ns["_сумма_клиента"]
    assert сумма("150000") == 150000 and сумма("150 000") == 150000
    assert сумма("150к") == 150000 and сумма("150k") == 150000
    assert сумма("150.000 тг") == 150000 and сумма("150 000 ₸") == 150000 and сумма("150000т") == 150000
    assert сумма("✅ Продолжить") is None and сумма("дорого") is None and сумма("") is None
    assert сумма("17") is None and сумма("999") is None and сумма("99999999999") is None
