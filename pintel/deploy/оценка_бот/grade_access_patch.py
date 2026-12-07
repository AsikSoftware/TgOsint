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
* У запрещённого сотрудника кнопка «📱 Начать оценку» из меню ИСЧЕЗАЕТ. Остальное меню
  остаётся как было: свои бонусы, «не выкупили», ревизия.
* В выгрузке «👥 Все пользователи» появляется столбец «Доступ к оценке».

Как кнопка исчезает — и почему одного этого мало. Telegram держит у сотрудника ту
клавиатуру, которую бот выдал последней, пока бот не пришлёт новую. Значит в момент запрета
кнопка с чужого экрана сама не пропадёт: она исчезнет, когда бот в следующий раз пришлёт
меню — на `/start`, на «🔙 Вернуться в меню», после оценки, после отчёта по бонусам. А если
сотрудник успеет нажать старую кнопку раньше, оценка не начнётся: бот молча пришлёт свежее
меню, и кнопка исчезнет ровно в этот момент. Выговора нет — доступ закрывается молча.

Чего правка НЕ делает — и почему.

* Начатую оценку не обрывает. Запрет стоит ровно на входе; сделку, которая уже идёт, можно
  довести до конца — иначе клиент у стойки остаётся ни с чем.
* Сам флаг не меняется никогда. Его переключает только админ, руками. Ни одна осечка —
  неотправленное уведомление, сбой МойСклада, обрыв сети — на него не влияет.
* `active` не трогает: это по-прежнему доступ в бота целиком.
* Клавиатуру, которую бот выдаёт из админских мест жёстко как `staff_id=1`, не трогает:
  там кнопка остаётся до первого нажатия, после которого меню приходит уже без неё.

Если колонки в базе ещё нет (забыли шаг с базой), бот не падает и никого не запирает:
отсутствующее значение считается «разрешено». Доступ закрывает только явный запрет.

Правка файлов бота — заменой: каждый кусок обязан найтись ровно один раз (а сквозная замена
вызова меню — хотя бы один раз), иначе скрипт останавливается, не записав НИЧЕГО. Рядом с
каждым изменённым файлом кладётся копия `<файл>.bak_<дата>`. Правка в коде — заработает
после перезапуска службы.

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

# ───────────────────────────── кнопки меню ─────────────────────────────

МЕНЮ_КБ_БЫЛО = '''def menu(lang: str, staff_id: int) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
'''

МЕНЮ_КБ_СТАЛО = '''def menu(lang: str, staff_id: int, grade_access: bool = True) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardBuilder()
'''

КНОПКИ_БЫЛО = '''    kb.add(*staff_buttons.get(staff_id, []))
    kb.adjust(2)
    return kb.as_markup(resize_keyboard=True)
'''

КНОПКИ_СТАЛО = '''    buttons = staff_buttons.get(staff_id, [])
    if grade_access is False:
        # Доступ к оценке закрыт — кнопки просто нет. Остальное меню остаётся: свои бонусы,
        # «не выкупили», ревизия. `is False` — чтобы отсутствие колонки в базе или пустое
        # значение никому кнопку НЕ убирало: прячет только явный запрет.
        начать_оценку = _("📱 Начать оценку\\n(для сотрудников)", lang)
        buttons = [b for b in buttons if b.text != начать_оценку]

    kb.add(*buttons)
    kb.adjust(2)
    return kb.as_markup(resize_keyboard=True)
'''

# ───────────────────────────── запрет на входе ─────────────────────────────

МЕНЮ_БЫЛО = '''    elif message.text == _("📱 Начать оценку\\n(для сотрудников)", lang):
        user = await AsyncOrm.get_user_chat_id(message.chat.id)
        if user.staff_id == 2:
'''

МЕНЮ_СТАЛО = '''    elif message.text == _("📱 Начать оценку\\n(для сотрудников)", lang):
        user = await AsyncOrm.get_user_chat_id(message.chat.id)
        # Кнопки в меню у запрещённого сотрудника уже нет, но Telegram держит выданную
        # ранее клавиатуру, пока бот не пришлёт новую. Нажатие по той, старой, оценку не
        # начинает: молча отдаём свежее меню — и кнопка исчезает ровно в этот момент.
        # `is False` и getattr — чтобы отсутствие колонки или пустое значение никого НЕ
        # запирало: доступ закрывает только явно выставленный запрет.
        if getattr(user, "grade_access", True) is False:
            await message.answer(_("Главное меню", lang),
                                 reply_markup=keyboards.menu(lang, user.staff_id, False))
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
    ("keyboards/keyboards.py", МЕНЮ_КБ_БЫЛО, МЕНЮ_КБ_СТАЛО),
    ("keyboards/keyboards.py", КНОПКИ_БЫЛО, КНОПКИ_СТАЛО),
    ("keyboards/keyboards.py", КНОПКА_БЫЛО, КНОПКА_СТАЛО),
    ("handlers/admin_menu.py", ВЫГРУЗКА_БЫЛО, ВЫГРУЗКА_СТАЛО),
    ("handlers/admin_menu.py", КАРТОЧКА_БЫЛО, КАРТОЧКА_СТАЛО),
    ("handlers/admin_menu.py", ПЕРЕКЛЮЧАТЕЛЬ_БЫЛО, ПЕРЕКЛЮЧАТЕЛЬ_СТАЛО),
]

# Сквозная замена: всюду, где бот выдаёт меню и пользователь уже под рукой, передаём его
# доступ — чтобы кнопка исчезала сама, на `/start`, на «Вернуться в меню», после оценки и
# после отчёта. Это ровно те места, куда сотрудник попадает по ходу работы.
ГЛОБАЛЬНЫЕ = [
    ('keyboards.menu(lang, user.staff_id)',
     'keyboards.menu(lang, user.staff_id, getattr(user, "grade_access", True))'),
    ('keyboards.menu(lang, admin_user.staff_id)',
     'keyboards.menu(lang, admin_user.staff_id, getattr(admin_user, "grade_access", True))'),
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


def _свои_файлы(каталог: pathlib.Path):
    """Живые .py бота: без копий, предыдущих выкладок и кэша."""
    for путь in sorted(каталог.rglob("*.py")):
        если_копия = ".bak" in путь.name or "predeploy" in путь.name
        if если_копия or "__pycache__" in путь.parts:
            continue
        yield путь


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
            готово.append(f"{имя}: уже поправлено ({было.splitlines()[0].strip()[:45]}…)")
            continue
        сколько = т.count(было)
        if сколько != 1:
            sys.exit(f"{путь}: кусок «{было.splitlines()[0].strip()[:60]}» найден "
                     f"{сколько} раз, ожидался 1 — не трогаю НИ ОДИН файл")
        тексты[путь] = т.replace(было, стало, 1)

    сквозных = 0
    for путь in _свои_файлы(каталог):
        т = текст(путь)
        новый = т
        for было, стало in ГЛОБАЛЬНЫЕ:
            if стало in новый:
                continue
            новый = новый.replace(было, стало)
        if новый != т:
            сквозных += sum(новый.count(с) for _б, с in ГЛОБАЛЬНЫЕ)
            тексты[путь] = новый

    уже = sum(1 for путь in _свои_файлы(каталог)
              for _б, с in ГЛОБАЛЬНЫЕ if с in путь.read_text(encoding="utf-8"))
    if сквозных == 0 and уже == 0:
        sys.exit("вызовов меню с пользователем не нашлось — не трогаю НИ ОДИН файл")

    for строка in готово:
        print(строка)

    миграция = каталог / МИГРАЦИЯ_ФАЙЛ
    нужна_миграция = not миграция.exists()

    if только_проверить:
        правленые = sorted(p.relative_to(каталог).as_posix() for p, т in тексты.items()
                           if т != p.read_text(encoding="utf-8"))
        print("правки лягут в:", ", ".join(правленые) if правленые else "— (всё уже стоит)")
        print(f"вызовов меню под замену: {сквозных}")
        print(f"{МИГРАЦИЯ_ФАЙЛ}: " + ("создам" if нужна_миграция else "уже есть"))
        return

    метка = time.strftime("%F_%H%M")
    for путь, т in тексты.items():
        if т == путь.read_text(encoding="utf-8"):
            continue
        копия = путь.with_name(f"{путь.name}.bak_{метка}")
        shutil.copy2(путь, копия)
        путь.write_text(т, encoding="utf-8")
        print(f"{путь.relative_to(каталог).as_posix()}: поправлено, копия {копия.name}")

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
