# -*- coding: utf-8 -*-
"""Бот Оценки: бонус за оценку — при оценке; причины закрытия — настоящие исходы.

    python3.13 ishod_patch.py <каталог бота> --check   # проверить
    python3.13 ishod_patch.py <каталог бота>           # поставить

Как было. Бонус за оценку (100 ₸) начислялся только закрытием сделки с причиной или
выкупом. Сделка без исхода бонуса не давала, и сотрудники закрывали сделки сразу, ради
сотни: за 60 дней 55% закрытий — в первый час после создания, у двух третей причина
«Клиент думает» или «Просто оценил» — не исход, а способ получить бонус. 13% сделок так и
висели «Оценен» без бонуса и без причины, каждый восьмой выкуп был сделкой, которую сначала
закрыли, потом подняли. В «Свой ответ» 232 раза писали просто сумму — за сколько клиент
хотел отдать телефон: поля для неё не было.

Как стало (решение владельца 10.12.2026).

* Бонус за оценку начисляется, когда у сделки появилась цена: автоцена (flow.py) или цена
  администратора (admin.py). Сделкам с кассы его начисляет обработчик кассы при создании.
  Закрытие и выкуп бонус по-прежнему пробуют начислить — второй раз не выйдет
  (`UNIQUE (device_id, bonus_price_id)`), так что ничего не задваивается.
* Список причин закрытия — исходы: «Не сошлись в цене» (бот доспрашивает, за сколько хотел
  клиент, и дописывает сумму в причину), «Хотел только узнать цену», «Телефон не подходит»,
  «Банк не одобрил», «Нет телефона на trade-in», «Перекупщик», «Свой ответ». «Клиент думает»
  причиной больше не бывает: это состояние «ждём клиента», бот сам спросит про исход завтра
  (handlers/kiosk_followup.py).
* Старые кнопки причин в переписке живут долго — их коды («1»…«7») по-прежнему понимаются.

Правка трёх файлов — `keyboards/keyboards.py`, `handlers/ocenka/post_grade.py`,
`handlers/ocenka/flow.py`, `handlers/ocenka/admin.py` — заменой: каждый кусок обязан
найтись ровно один раз, иначе скрипт останавливается, не записав НИЧЕГО. Рядом кладётся
копия `<файл>.bak_<дата>`. Шага с базой нет (таблицу deal_followups ставит
deal_followups.sql). Заработает после перезапуска службы.
"""
import pathlib
import shutil
import sys
import time

# ───────────────────────────── причины ─────────────────────────────

ПРИЧИНЫ_БЫЛО = '''CAUSES = {
    "1": "Много дефектов",
    "2": "Дешево",
    "3": "Нет телефона на trade-in",
    "4": "Отказали в одобрении",
    "5": "Клиент думает",
    "6": "Просто оценил",
    "7": "Перекупщик",
    "my": "Свой ответ",
}
'''

ПРИЧИНЫ_СТАЛО = '''# Причины закрытия — настоящие исходы, а не состояния (10.12.2026). «Клиент думает» и
# «Просто оценил» были у двух третей закрытий за 60 дней: сделку закрывали ради бонуса за
# оценку, а не потому, что клиент отказался. Теперь бонус начисляется за саму оценку, а
# «думает» — это состояние «ждём клиента»: бот сам спросит про исход завтра.
CAUSES = {
    "price": "Не сошлись в цене",         # бот доспросит, за сколько хотел клиент
    "look": "Хотел только узнать цену",
    "phone": "Телефон не подходит",       # дефекты, чёрный список, не наш товар
    "bank": "Банк не одобрил",
    "notrade": "Нет телефона на trade-in",
    "resell": "Перекупщик",
    "my": "Свой ответ",
}
# Старые кнопки в переписке живут ещё долго — их нажатия должны пониматься и дальше.
CAUSES_OLD = {
    "1": "Много дефектов", "2": "Дешево", "3": "Нет телефона на trade-in",
    "4": "Отказали в одобрении", "5": "Клиент думает", "6": "Просто оценил", "7": "Перекупщик",
}
CAUSE_PRICE = "price"
CAUSE_ASK_PRICE = ("За сколько клиент хотел отдать телефон?\\n"
                   "Напишите сумму цифрами или нажмите «✅ Продолжить», если не знаете.")
'''

# ───────────────────────────── закрытие: причина и сумма клиента ─────────────────────────────

ВЫБОР_БЫЛО = '''    cause_text = keyboards.CAUSES.get(code, _("Неизвестная причина", lang))
    await AsyncOrm.update_device_fields(device_id=device_id, fields={"comment_close": cause_text, "status_id": 5})
'''

ВЫБОР_СТАЛО = '''    cause_text = (keyboards.CAUSES.get(code) or keyboards.CAUSES_OLD.get(code)
                  or _("Неизвестная причина", lang))
    if code == keyboards.CAUSE_PRICE:
        # «Не сошлись в цене» — самая полезная причина для прайса, если знать, за сколько
        # клиент хотел отдать телефон. Спрашиваем сумму; не знает — пропустит.
        await call.message.answer(_(keyboards.CAUSE_ASK_PRICE, lang),
                                  reply_markup=keyboards.cancel_or_skip(lang))
        await state.update_data(device_id=device_id, cause_code=code)
        await state.set_state(OcenkaState.cause)
        return
    await AsyncOrm.update_device_fields(device_id=device_id, fields={"comment_close": cause_text, "status_id": 5})
'''

СВОЯ_БЫЛО = '''    data = await state.get_data()
    device_id = data["device_id"]
    cause_text = message.text

    if not cause_text:
        await message.answer(_("Отправь свою причину", lang), reply_markup=keyboards.cancel(lang))
        return

    await AsyncOrm.update_device_fields(device_id=device_id, fields={"comment_close": cause_text, "status_id": 5})
'''

СВОЯ_СТАЛО = '''    data = await state.get_data()
    device_id = data["device_id"]
    cause_text = message.text

    if data.get("cause_code") == keyboards.CAUSE_PRICE:
        # ответ на «за сколько хотел клиент»: сумма — дописываем к причине, «Продолжить» — без неё
        cause_text = keyboards.CAUSES[keyboards.CAUSE_PRICE]
        сумма = _сумма_клиента(message.text)
        if сумма:
            cause_text += ", клиент хотел " + f"{сумма:,} ₸".replace(",", " ")
        elif (message.text or "").strip() != _("✅ Продолжить", lang):
            await message.answer(_(keyboards.CAUSE_ASK_PRICE, lang),
                                  reply_markup=keyboards.cancel_or_skip(lang))
            return
    elif not cause_text:
        await message.answer(_("Отправь свою причину", lang), reply_markup=keyboards.cancel(lang))
        return

    await AsyncOrm.update_device_fields(device_id=device_id, fields={"comment_close": cause_text, "status_id": 5})
'''

ПОМОЩНИК_БЫЛО = '''@router_ocenka_post_grade.callback_query(keyboards.CauseCallback.filter())
async def cause_handler(
'''

ПОМОЩНИК_СТАЛО = '''def _сумма_клиента(текст) -> int | None:
    """«150000», «150 000», «150к», «150.000 тг» → 150000; не сумма → None."""
    s = (текст or "").strip().lower().replace(" ", "").replace(".", "").replace(",", "")
    for хвост in ("тенге", "тг", "₸", "т"):
        if s.endswith(хвост):
            s = s[:-len(хвост)]
            break
    множитель = 1
    if s.endswith(("к", "k")):
        s, множитель = s[:-1], 1000
    if not s.isdigit():
        return None
    сумма = int(s) * множитель
    return сумма if 1000 <= сумма <= 50_000_000 else None


@router_ocenka_post_grade.callback_query(keyboards.CauseCallback.filter())
async def cause_handler(
'''

# ───────────────────────────── бонус при цене: автоцена ─────────────────────────────

FLOW_ИМПОРТ_БЫЛО = '''from utils.utils import (
    akb_text,
    build_grade_text,
'''

FLOW_ИМПОРТ_СТАЛО = '''from utils.utils import (
    akb_text,
    bonus_add_and_send,
    build_grade_text,
'''

FLOW_БЫЛО = '''        if data.get("phone_status") == "Не был в ремонте" and price is not None:
            await AsyncOrm.update_device_fields(
                device_id=device.id,
                fields={"price_grade_auto": price, "status_id": 1},
            )
            text = await create_tex(device_id=device.id, lang=lang)
'''

FLOW_СТАЛО = '''        if data.get("phone_status") == "Не был в ремонте" and price is not None:
            await AsyncOrm.update_device_fields(
                device_id=device.id,
                fields={"price_grade_auto": price, "status_id": 1},
            )
            # Бонус за оценку — сейчас, когда цена названа (10.12.2026), а не при закрытии:
            # иначе сделку закрывали ради сотни первой попавшейся причиной.
            await bonus_add_and_send(bonus_price_id=1, user_chat_id=call.message.chat.id,
                                     device_id=device.id, bot=bot)
            text = await create_tex(device_id=device.id, lang=lang)
'''

# ───────────────────────────── бонус при цене: администратор ─────────────────────────────

ADMIN_ИМПОРТ_БЫЛО = '''from utils.utils import create_tex, del_message, send_private_video_with_photos
'''

ADMIN_ИМПОРТ_СТАЛО = '''from utils.utils import bonus_add_and_send, create_tex, del_message, send_private_video_with_photos
'''

ADMIN_БЫЛО = '''        device = await AsyncOrm.update_device_fields(device_id=device_id, fields=fields)

        if not device or not device.grader:
            await message.answer(_("Не удалось получить данные устройства", lang))
            await state.clear()
            return
'''

ADMIN_СТАЛО = '''        device = await AsyncOrm.update_device_fields(device_id=device_id, fields=fields)

        if not device or not device.grader:
            await message.answer(_("Не удалось получить данные устройства", lang))
            await state.clear()
            return

        # Бонус за оценку — оценщику сейчас, когда цена назначена (10.12.2026). Нажал
        # администратор, но `bonus_add_and_send` начисляет оценщику сделки (user_grade).
        await bonus_add_and_send(bonus_price_id=1, user_chat_id=device.grader.chat_id or message.chat.id,
                                 device_id=device_id, bot=bot)
'''

ПРАВКИ = (
    ("keyboards/keyboards.py", ПРИЧИНЫ_БЫЛО, ПРИЧИНЫ_СТАЛО),
    ("handlers/ocenka/post_grade.py", ПОМОЩНИК_БЫЛО, ПОМОЩНИК_СТАЛО),
    ("handlers/ocenka/post_grade.py", ВЫБОР_БЫЛО, ВЫБОР_СТАЛО),
    ("handlers/ocenka/post_grade.py", СВОЯ_БЫЛО, СВОЯ_СТАЛО),
    ("handlers/ocenka/flow.py", FLOW_ИМПОРТ_БЫЛО, FLOW_ИМПОРТ_СТАЛО),
    ("handlers/ocenka/flow.py", FLOW_БЫЛО, FLOW_СТАЛО),
    ("handlers/ocenka/admin.py", ADMIN_ИМПОРТ_БЫЛО, ADMIN_ИМПОРТ_СТАЛО),
    ("handlers/ocenka/admin.py", ADMIN_БЫЛО, ADMIN_СТАЛО),
)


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

    print("Шага с базой здесь нет: таблицу deal_followups ставит deal_followups.sql. "
          "Дальше: перезапуск службы.")


def main() -> None:
    аргументы = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(аргументы) != 1:
        sys.exit(__doc__)
    поставить(pathlib.Path(аргументы[0]), "--check" in sys.argv)


if __name__ == "__main__":
    main()
