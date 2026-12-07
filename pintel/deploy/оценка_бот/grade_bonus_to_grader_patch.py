# -*- coding: utf-8 -*-
"""Бот Оценки: бонус за оценку — всегда оценщику сделки, кто бы её ни закрыл.

    python3.13 grade_bonus_to_grader_patch.py <каталог бота> --check   # проверить
    python3.13 grade_bonus_to_grader_patch.py <каталог бота>           # поставить

Как было. Бонус за оценку (100 ₸) начислялся тому, кто НАЖАЛ кнопку причины или выкупа.
Пока причину выбирал сам оценщик, это одно и то же. Но закрыть сделку может и
администратор — из своей переписки, по карточке, — и тогда сотня уходила ему, а сотрудник,
который смотрел телефон, оставался без неё. За 60 дней так ушёл один бонус из 6165; с
кнопкой «Закрыть» на кассе таких случаев станет больше: касса закрывает сделку сразу, а
причину у сотрудника спрашивают отдельным сообщением, и до него может дотянуться админ.

Как стало. Бонус за оценку начисляется оценщику сделки (`devices.user_grade`), и сообщение
о нём приходит ему же. Бонусы за выкуп и процент не трогаем: это плата за другое действие,
и она остаётся тому, кто выкуп оформил.

Оценщика в сделке нет (49 сделок из 7243 за 60 дней — старые и заведённые без него) —
бонус остаётся нажавшему: потерять его хуже, чем начислить не тому.

Отправка сообщения больше не влияет на начисление. Оценщик может вообще не открывать бота
(тогда у него нет chat_id) или заблокировать его — бонус всё равно в базе. Раньше осечка
на этом месте роняла обработчик причины: в Pay на таком уже горели, там неотправленное
уведомление снимало человеку доступ.

Заодно поправлена подпись в сообщении: было «за первичную регистрацию» (неправда — это
бонус за оценку телефона), стало «за оценку телефона». Казахского перевода у прежней
строки не было вовсе (в таблице пусто), и все 121 сотрудник в боте на русском.

Правка одного файла — `utils/utils.py`, заменой: каждый кусок обязан найтись ровно один
раз, иначе скрипт останавливается, не записав НИЧЕГО. Рядом кладётся копия
`<файл>.bak_<дата>`. Заработает после перезапуска службы.
"""
import pathlib
import shutil
import sys
import time

# ───────────────────────────── кому бонус и как сказать ─────────────────────────────

ПОМОЩНИКИ_БЫЛО = '''async def bonus_add_and_send(
'''

ПОМОЩНИКИ_СТАЛО = '''async def _оценщик_сделки(device, нажавший):
    """Кому бонус за оценку: тому, кто смотрел телефон (`devices.user_grade`).

    Раньше он шёл нажавшему кнопку. Закрыть сделку может и администратор, и тогда сотня
    уходила ему, а сотрудник, делавший диагностику, оставался без неё.

    Оценщика в сделке нет — оставляем нажавшего: потерять бонус хуже, чем начислить его
    не тому.
    """
    from database.database import AsyncOrm

    user_grade = getattr(device, "user_grade", None)
    if not user_grade or user_grade == нажавший.id:
        return нажавший
    return (await AsyncOrm.get_user_id(user_grade)) or нажавший


async def _сказать_о_бонусе_за_оценку(bot: Bot, кому, сумма: int) -> None:
    """Сообщение о бонусе — тому, кому он начислен.

    Осечка отправки ничего не отменяет: бонус уже в базе. Сотрудник может не открывать
    бота вовсе (тогда у него нет chat_id) или заблокировать его — на начисление это не
    влияет, иначе осечка в чате отнимала бы заработанное.
    """
    if not getattr(кому, "chat_id", None):
        return
    try:
        await bot.send_message(chat_id=кому.chat_id, text=_(
            "Вам начислен бонус\\n"
            "в размере {price} тг\\n"
            "за оценку телефона",
            кому.lang
        ).format(price=сумма))
    except Exception as error:
        logging.exception(error)


async def bonus_add_and_send(
'''

# ───────────────────────────── закрытие с причиной ─────────────────────────────

ПРИЧИНА_БЫЛО = '''        added = await AsyncOrm.add_bonus(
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
'''

ПРИЧИНА_СТАЛО = '''        # Бонус за оценку — оценщику сделки, а не нажавшему кнопку: причину может
        # выбрать и администратор, а телефон смотрел сотрудник.
        оценщик = await _оценщик_сделки(device, user)
        added = await AsyncOrm.add_bonus(
            user_id=оценщик.id,
            device_id=device_id,
            bonus_price=grade_bonus,
            summ=grade_bonus.price,
        )
        if not added:
            return

        await _сказать_о_бонусе_за_оценку(bot, оценщик, grade_bonus.price)
        return
'''

# ───────────────────────────── выкуп без прежнего закрытия ─────────────────────────────

ВЫКУП_БЫЛО = '''        added_grade = await AsyncOrm.add_bonus(
            user_id=user.id,
            device_id=device_id,
            bonus_price=grade_bonus,
            summ=grade_bonus.price,
        )
        if added_grade:
            text_parts.append(
                _("в размере {price} тг\\nза первичную регистрацию", user.lang).format(price=grade_bonus.price)
            )
'''

ВЫКУП_СТАЛО = '''        # Бонус за оценку — оценщику, даже если выкуп оформляет другой человек. Бонусы за
        # выкуп и процент ниже остаются оформившему: это плата за другое действие.
        оценщик = await _оценщик_сделки(device, user)
        added_grade = await AsyncOrm.add_bonus(
            user_id=оценщик.id,
            device_id=device_id,
            bonus_price=grade_bonus,
            summ=grade_bonus.price,
        )
        if added_grade and оценщик.id == user.id:
            text_parts.append(
                _("в размере {price} тг\\nза оценку телефона", user.lang).format(price=grade_bonus.price)
            )
        elif added_grade:
            await _сказать_о_бонусе_за_оценку(bot, оценщик, grade_bonus.price)
'''

ПРАВКИ = [
    ("utils/utils.py", ПОМОЩНИКИ_БЫЛО, ПОМОЩНИКИ_СТАЛО),
    ("utils/utils.py", ПРИЧИНА_БЫЛО, ПРИЧИНА_СТАЛО),
    ("utils/utils.py", ВЫКУП_БЫЛО, ВЫКУП_СТАЛО),
]


def поставить(каталог: pathlib.Path, только_проверить: bool) -> None:
    тексты: dict[pathlib.Path, str] = {}
    готово: list[str] = []

    def текст(путь):
        if путь not in тексты:
            тексты[путь] = путь.read_text(encoding="utf-8")
        return тексты[путь]

    for имя, было, стало in ПРАВКИ:
        путь = каталог / имя
        if not путь.exists():
            sys.exit(f"нет файла {путь}")
        т = текст(путь)
        if стало in т:
            готово.append(f"{имя}: уже поправлено ({стало.splitlines()[0].strip()[:45]}…)")
            continue
        сколько = т.count(было)
        if сколько != 1:
            sys.exit(f"{путь}: кусок «{было.splitlines()[0].strip()[:60]}» найден "
                     f"{сколько} раз, ожидался 1 — не трогаю НИЧЕГО")
        тексты[путь] = т.replace(было, стало, 1)

    for строка in готово:
        print(строка)

    if только_проверить:
        правленые = sorted(p.relative_to(каталог).as_posix() for p, т in тексты.items()
                           if т != p.read_text(encoding="utf-8"))
        print("правки лягут в:", ", ".join(правленые) if правленые else "— (всё уже стоит)")
        return

    метка = time.strftime("%F_%H%M")
    for путь, т in тексты.items():
        if т == путь.read_text(encoding="utf-8"):
            continue
        копия = путь.with_name(f"{путь.name}.bak_{метка}")
        shutil.copy2(путь, копия)
        путь.write_text(т, encoding="utf-8")
        print(f"{путь.relative_to(каталог).as_posix()}: поправлено, копия {копия.name}")

    print("Шага с базой нет. Дальше: перезапуск службы.")


def main() -> None:
    аргументы = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(аргументы) != 1:
        sys.exit(__doc__)
    поставить(pathlib.Path(аргументы[0]), "--check" in sys.argv)


if __name__ == "__main__":
    main()
