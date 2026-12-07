# -*- coding: utf-8 -*-
"""Бот Оценки: переключатель доступа к началу оценки, по каждому сотруднику.

    python3.13 grade_access_patch.py <каталог бота> --check   # только проверить, ляжет ли
    python3.13 grade_access_patch.py <каталог бота>           # поставить

Зачем. Запретить сотруднику начинать оценку было нечем. Единственный рычаг — `users.active`,
но это доступ в бота ЦЕЛИКОМ: сняв его, человек теряет и свои бонусы, и «не выкупили», и
ревизию, и вообще перестаёт отвечать боту. В Pay на этом уже погорели — там осечка отправки
уведомления снимала `active` и запирала человека в боте насовсем.

Что появляется.

* Колонка `users.grade_access` — «можно начинать оценку». По умолчанию разрешено всем, то
  есть у всех, кто работает сегодня, ничего не меняется.
* В «⚙ Меню администратора → 😎 Пользователи → 😎 Изменить пользователя» к пяти строкам
  карточки добавляется шестая: «Доступ к оценке: разрешён/запрещён» и кнопка
  «Запретить»/«Разрешить». Переключается одним нажатием, без ввода текста, и строка сразу
  показывает новое состояние.
* Кнопку «📱 Начать оценку» у запрещённого сотрудника бот больше не выполняет: отвечает
  «Начинать оценку тебе сейчас нельзя. Доступ открывает администратор.»
* В выгрузке «👥 Все пользователи» появляется столбец «Доступ к оценке».

Чего правка НЕ делает — и почему.

* Кнопку с экрана не убирает. Telegram держит выданную клавиатуру у сотрудника до тех пор,
  пока бот не пришлёт новую, так что спрятанная кнопка всё равно нажимается — надёжен
  только запрет на самом нажатии. И запрет честнее: человек видит, почему не пускают, а не
  думает, что бот сломался.
* Начатую оценку не обрывает. Запрет стоит ровно на входе; сделку, которая уже идёт, можно
  довести до конца — иначе клиент у стойки остаётся ни с чем.
* Сам флаг не меняется никогда. Его переключает только админ, руками. Ни одна осечка —
  неотправленное уведомление, сбой МойСклада, обрыв сети — на него не влияет.
* `active` не трогает: это по-прежнему доступ в бота целиком.

Если колонки в базе ещё нет (забыли шаг с базой), бот не падает и никого не запирает:
отсутствующее значение считается «разрешено».

Правка файлов бота — заменой: каждый кусок обязан найтись ровно один раз, иначе скрипт
останавливается, не записав НИЧЕГО. Рядом с каждым изменённым файлом кладётся копия
`<файл>.bak_<дата>`. Правка в коде — заработает после перезапуска службы.

Шаг с базой отдельно, после правки файлов:

    cd <каталог бота> && <питон бота> -m database.apply_grade_access_field
"""
import pathlib
import shutil
import sys
import time

# ───────────────────────────── модель ─────────────────────────────

МОДЕЛЬ_БЫЛО = '''    active: Mapped[bool] = mapped_column(insert_default=True)
    lang: Mapped[str] = mapped_column(String(2), insert_default='ru')
'''

МОДЕЛЬ_СТАЛО = '''    active: Mapped[bool] = mapped_column(insert_default=True)
    # Можно ли начинать оценку. Отдельно от `active`: `active` — это доступ в бота целиком,
    # и снимать его, чтобы закрыть одну кнопку, нельзя — человек останется и без бонусов, и
    # без ревизии. Переключает только админ, руками: сам по себе флаг не меняется никогда,
    # иначе осечка в стороннем месте запрёт сотруднику работу (в Pay так и вышло).
    grade_access: Mapped[bool] = mapped_column(insert_default=True, server_default="true")
    lang: Mapped[str] = mapped_column(String(2), insert_default='ru')
'''

# ───────────────────────────── запрет на входе ─────────────────────────────

МЕНЮ_БЫЛО = '''    elif message.text == _("📱 Начать оценку\\n(для сотрудников)", lang):
        user = await AsyncOrm.get_user_chat_id(message.chat.id)
        if user.staff_id == 2:
'''

МЕНЮ_СТАЛО = '''    elif message.text == _("📱 Начать оценку\\n(для сотрудников)", lang):
        user = await AsyncOrm.get_user_chat_id(message.chat.id)
        # Запрет, а не тихий пропуск: кнопка у сотрудника остаётся на экране (Telegram
        # держит старую клавиатуру), и без ответа он будет жать её и решит, что бот сломался.
        # Начатую оценку это не трогает — запрет стоит только на входе.
        # `is False` и getattr — чтобы отсутствие колонки или пустое значение никого НЕ
        # запирало: доступ закрывает только явно выставленный запрет.
        if getattr(user, "grade_access", True) is False:
            await message.answer(_("Начинать оценку тебе сейчас нельзя. "
                                   "Доступ открывает администратор.", lang))
            return
        if user.staff_id == 2:
'''

# ───────────────────────────── кнопка карточки ─────────────────────────────

КНОПКА_БЫЛО = '''def update(col: str, lang: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=_("Изменить", lang),
            callback_data=UpdateCallback(col=col).pack()
        ),
        width=1
    )
    return builder.as_markup()
'''

КНОПКА_СТАЛО = '''def update(col: str, lang: str, text: str = "Изменить") -> InlineKeyboardMarkup:
    # `text` — для строк, которые не «меняют», а переключают: у доступа к оценке на кнопке
    # стоит «Запретить» или «Разрешить», чтобы админ видел, что произойдёт от нажатия.
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=_(text, lang),
            callback_data=UpdateCallback(col=col).pack()
        ),
        width=1
    )
    return builder.as_markup()
'''

# ───────────────────────────── выгрузка пользователей ─────────────────────────────

ВЫГРУЗКА_БЫЛО = '''            "Статус": _("Активный", lang) if user.active else _("Неактивный", lang),
'''

ВЫГРУЗКА_СТАЛО = '''            "Статус": _("Активный", lang) if user.active else _("Неактивный", lang),
            "Доступ к оценке": (_("Запрещён", lang)
                                if getattr(user, "grade_access", True) is False
                                else _("Разрешён", lang)),
'''

# ───────────────────────────── строка в карточке ─────────────────────────────

КАРТОЧКА_БЫЛО = '''    m6 = await message.answer(
        _("<b>Магазин</b> : {shop_name}", lang).format(shop_name=shop_name),
        reply_markup=keyboards.update("shop_id", lang)
    )

    msg_ids += [m2.message_id, m3.message_id, m4.message_id, m5.message_id, m6.message_id]
'''

КАРТОЧКА_СТАЛО = '''    m6 = await message.answer(
        _("<b>Магазин</b> : {shop_name}", lang).format(shop_name=shop_name),
        reply_markup=keyboards.update("shop_id", lang)
    )

    # Доступ к началу оценки — одним нажатием, без ввода текста: админ видит, как сейчас, и
    # сразу переключает. На кнопке написано, что произойдёт, а не «Изменить».
    разрешено = getattr(user, "grade_access", True) is not False
    m7 = await message.answer(
        _("<b>Доступ к оценке</b> : {state}", lang).format(
            state=_("разрешён", lang) if разрешено else _("запрещён", lang)),
        reply_markup=keyboards.update("grade_access", lang,
                                      "Запретить" if разрешено else "Разрешить")
    )

    msg_ids += [m2.message_id, m3.message_id, m4.message_id, m5.message_id, m6.message_id,
                m7.message_id]
'''

# ───────────────────────────── переключение ─────────────────────────────

ПЕРЕКЛЮЧАТЕЛЬ_БЫЛО = '''    await call.answer()
    col = callback_data.col

    valid_fields = {
'''

ПЕРЕКЛЮЧАТЕЛЬ_СТАЛО = '''    await call.answer()
    col = callback_data.col

    if col == "grade_access":
        # Единственное место, где флаг меняется. Состояние берём из базы, а не из сообщения:
        # карточка могла висеть в чате с утра, а доступ за это время уже переключил другой
        # админ — иначе нажатие вернуло бы устаревшее значение.
        phone = (await state.get_data()).get("phone")
        user = await AsyncOrm.get_user_phone(phone) if phone else None
        if not user:
            await call.message.answer(_("Пользователь не найден", lang))
            return
        стало = getattr(user, "grade_access", True) is False      # было запрещено → разрешаем
        if not await AsyncOrm.update_user(phone, "grade_access", стало):
            await call.message.answer(_("Произошла ошибка, попробуйте еще раз", lang))
            return
        await call.message.edit_text(
            _("<b>Доступ к оценке</b> : {state}", lang).format(
                state=_("разрешён", lang) if стало else _("запрещён", lang)),
            reply_markup=keyboards.update("grade_access", lang,
                                          "Запретить" if стало else "Разрешить"))
        return

    valid_fields = {
'''

ПРАВКИ = [
    ("database/models.py", МОДЕЛЬ_БЫЛО, МОДЕЛЬ_СТАЛО),
    ("handlers/menu.py", МЕНЮ_БЫЛО, МЕНЮ_СТАЛО),
    ("keyboards/keyboards.py", КНОПКА_БЫЛО, КНОПКА_СТАЛО),
    ("handlers/admin_menu.py", ВЫГРУЗКА_БЫЛО, ВЫГРУЗКА_СТАЛО),
    ("handlers/admin_menu.py", КАРТОЧКА_БЫЛО, КАРТОЧКА_СТАЛО),
    ("handlers/admin_menu.py", ПЕРЕКЛЮЧАТЕЛЬ_БЫЛО, ПЕРЕКЛЮЧАТЕЛЬ_СТАЛО),
]

МИГРАЦИЯ_ФАЙЛ = "database/apply_grade_access_field.py"
МИГРАЦИЯ = '''import asyncio

from sqlalchemy import text

from database.engine import async_engine


ALTER_STATEMENTS = [
    # можно ли сотруднику начинать оценку; по умолчанию можно всем, как было до флага
    'ALTER TABLE "users" ADD COLUMN IF NOT EXISTS "grade_access" BOOLEAN NOT NULL DEFAULT TRUE',
]


async def ensure_grade_access_field() -> None:
    async with async_engine.begin() as conn:
        for statement in ALTER_STATEMENTS:
            await conn.execute(text(statement))


if __name__ == "__main__":
    asyncio.run(ensure_grade_access_field())
'''


def поставить(каталог: pathlib.Path, только_проверить: bool) -> None:
    тексты: dict[pathlib.Path, str] = {}
    готово: list[str] = []

    for имя, было, стало in ПРАВКИ:
        путь = каталог / имя
        if not путь.exists():
            sys.exit(f"нет файла {путь}")
        текст = тексты.get(путь, путь.read_text(encoding="utf-8"))
        if стало in текст:
            готово.append(f"{имя}: уже поправлено")
            тексты[путь] = текст
            continue
        сколько = текст.count(было)
        if сколько != 1:
            sys.exit(f"{путь}: кусок «{было.splitlines()[0].strip()[:60]}» найден "
                     f"{сколько} раз, ожидался 1 — не трогаю НИ ОДИН файл")
        тексты[путь] = текст.replace(было, стало, 1)

    for строка in готово:
        print(строка)

    миграция = каталог / МИГРАЦИЯ_ФАЙЛ
    нужна_миграция = not миграция.exists()

    if только_проверить:
        print("правки лягут:", ", ".join(sorted({и for и, _б, _с in ПРАВКИ})))
        print(f"{МИГРАЦИЯ_ФАЙЛ}: " + ("создам" if нужна_миграция else "уже есть"))
        return

    метка = time.strftime("%F_%H%M")
    for путь, текст in тексты.items():
        if текст == путь.read_text(encoding="utf-8"):
            continue
        копия = путь.with_name(f"{путь.name}.bak_{метка}")
        shutil.copy2(путь, копия)
        путь.write_text(текст, encoding="utf-8")
        print(f"{путь.name}: поправлено, копия {копия.name}")

    if нужна_миграция:
        миграция.write_text(МИГРАЦИЯ, encoding="utf-8")
        print(f"{МИГРАЦИЯ_ФАЙЛ}: создан")

    print("Дальше: шаг с базой, затем перезапуск службы —")
    print(f"  cd {каталог} && <питон бота> -m database.apply_grade_access_field")


def main() -> None:
    аргументы = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(аргументы) != 1:
        sys.exit(__doc__)
    поставить(pathlib.Path(аргументы[0]), "--check" in sys.argv)


if __name__ == "__main__":
    main()
