# -*- coding: utf-8 -*-
"""Правка бота Оценки `grade_bonus_to_grader_patch.py`: бонус за оценку — оценщику сделки.

Кода бота в репозитории нет — правка ложится заменой на то, что стоит на сервере. Здесь
подменный каталог бота с теми же строками-якорями: проверяем, что правка ложится ровно один
раз, ничего не делает во второй, не трогает НИЧЕГО, если якорь не нашёлся, и что получается
именно то, что нужно: получатель бонуса за оценку — `devices.user_grade`, а бонусы за выкуп
и процент остаются тому, кто выкуп оформил.
"""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ПРАВКА = os.path.join(HERE, "..", "deploy", "оценка_бот", "grade_bonus_to_grader_patch.py")

# тот же кусок utils/utils.py, что стоит в боте: начисление бонусов и сообщение о них
БОНУСЫ = '''async def bonus_add_and_send(
    bonus_price_id: int,
    user_chat_id: int,
    device_id: int,
    bot: Bot,
):
    from database.database import AsyncOrm

    user = await AsyncOrm.get_user_chat_id(user_chat_id)
    device = await AsyncOrm.get_device(device_id)

    if user is None or device is None:
        return

    if bonus_price_id == BonusPrice.BONUS_GRADE_ID:
        grade_bonus = await AsyncOrm.get_bonus_price(BonusPrice.BONUS_GRADE_ID)
        if grade_bonus is None:
            return

        added = await AsyncOrm.add_bonus(
            user_id=user.id,
            device_id=device_id,
            bonus_price=grade_bonus,
            summ=grade_bonus.price,
        )
        if not added:
            return

        text = _(
            "Вам начислен бонус\\n"
            "в размере {price} тг\\n"
            "за первичную регистрацию",
            user.lang
        ).format(price=grade_bonus.price)

        await bot.send_message(chat_id=user_chat_id, text=text)
        return

    if bonus_price_id != BonusPrice.BONUS_BUYOUT_ID:
        return

    text_parts = [_("Вам начислен бонус", user.lang)]

    if device.comment_close:
        added_buyout = await AsyncOrm.add_bonus(
            user_id=user.id,
            device_id=device_id,
            bonus_price=buyout_bonus,
            summ=buyout_bonus.price,
        )
    else:
        added_grade = await AsyncOrm.add_bonus(
            user_id=user.id,
            device_id=device_id,
            bonus_price=grade_bonus,
            summ=grade_bonus.price,
        )
        if added_grade:
            text_parts.append(
                _("в размере {price} тг\\nза первичную регистрацию", user.lang).format(price=grade_bonus.price)
            )

        added_buyout = await AsyncOrm.add_bonus(
            user_id=user.id,
            device_id=device_id,
            bonus_price=buyout_bonus,
            summ=buyout_bonus.price,
        )

    await bot.send_message(chat_id=user_chat_id, text="\\n".join(text_parts))
'''


@pytest.fixture
def бот(tmp_path):
    """Подменный каталог бота: один файл с якорями правки."""
    (tmp_path / "utils").mkdir()
    (tmp_path / "utils" / "utils.py").write_text(БОНУСЫ, encoding="utf-8")
    return tmp_path


def поставить(бот, *ключи):
    готово = subprocess.run([sys.executable, ПРАВКА, str(бот), *ключи],
                            capture_output=True, text=True)
    return готово


def test_the_grade_bonus_goes_to_the_grader_not_to_the_one_who_pressed(бот):
    """Получатель бонуса за оценку — оценщик сделки. Раньше им был нажавший кнопку, а
    закрыть сделку может и администратор: тогда сотня уходила ему, а сотрудник, который
    смотрел телефон, оставался без неё."""
    проверка = поставить(бот, "--check")
    assert проверка.returncode == 0 and "utils/utils.py" in проверка.stdout

    assert поставить(бот).returncode == 0
    стало = (бот / "utils" / "utils.py").read_text(encoding="utf-8")

    # бонус за оценку — оценщику, в обоих местах: и при закрытии с причиной, и при выкупе
    assert стало.count("оценщик = await _оценщик_сделки(device, user)") == 2
    assert стало.count("user_id=оценщик.id,") == 2
    # а за выкуп — по-прежнему тому, кто выкуп оформил: это плата за другое действие
    assert стало.count("bonus_price=buyout_bonus,") == 2
    assert "user_id=user.id,\n            device_id=device_id,\n            " \
           "bonus_price=buyout_bonus," in стало

    # сообщение о бонусе уходит получателю, а не нажавшему, и осечка его не отменяет
    assert "async def _сказать_о_бонусе_за_оценку" in стало
    assert "if not getattr(кому, \"chat_id\", None):" in стало
    assert "logging.exception(error)" in стало
    # подпись больше не врёт: это бонус за оценку, а не «за первичную регистрацию»
    assert "за первичную регистрацию" not in стало
    assert стало.count("за оценку телефона") == 2

    # рядом лежит копия прежнего файла: на сервере git нет
    копии = list((бот / "utils").glob("utils.py.bak_*"))
    assert len(копии) == 1 and копии[0].read_text(encoding="utf-8") == БОНУСЫ


def test_running_it_twice_changes_nothing(бот):
    """Правку ставят руками и могут запустить дважды. Второй раз она должна сказать «уже
    стоит» и не удвоить ни начисление, ни сообщение."""
    assert поставить(бот).returncode == 0
    первый = (бот / "utils" / "utils.py").read_text(encoding="utf-8")
    второй_раз = поставить(бот)
    assert второй_раз.returncode == 0 and "уже поправлено" in второй_раз.stdout
    assert (бот / "utils" / "utils.py").read_text(encoding="utf-8") == первый
    assert len(list((бот / "utils").glob("utils.py.bak_*"))) == 1


def test_an_anchor_that_moved_stops_everything(бот):
    """Бот живёт на сервере и меняется руками. Якорь не нашёлся — правка не ложится вовсе:
    половина правки в начислении денег хуже, чем её отсутствие."""
    файл = бот / "utils" / "utils.py"
    файл.write_text(БОНУСЫ.replace("        if not added:\n            return\n", ""),
                    encoding="utf-8")
    было = файл.read_text(encoding="utf-8")
    отказ = поставить(бот)
    assert отказ.returncode != 0 and "не трогаю НИЧЕГО" in отказ.stderr
    assert файл.read_text(encoding="utf-8") == было
    assert not list((бот / "utils").glob("utils.py.bak_*"))

    # и того же файла нет вовсе — тоже отказ, а не тихое «ничего не сделал»
    файл.unlink()
    нет_файла = поставить(бот)
    assert нет_файла.returncode != 0 and "нет файла" in нет_файла.stderr
