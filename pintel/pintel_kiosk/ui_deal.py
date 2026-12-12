# -*- coding: utf-8 -*-
"""Рабочий экран сделки: телефон слева, текущий шаг в центре, клиент справа.

За экраном работает сотрудник, но смотрит на него и клиент — поэтому главное правило одно:
**на экране один главный шаг**. Он стоит в центре, крупно и в светящейся рамке; всё
остальное приглушено и лежит по бокам как справка.

* **Сверху — шаги сделки** одной строкой: проверка → тест на телефоне → проверка руками →
  фото и видео → отправка. Это и карта, и навигация: по шагу можно нажать. Раньше ради этого
  в каждой карточке стояли кнопки «К тесту», «К фото» — их больше нет.
* **Слева — телефон**: пока он читается, идут шаги проверки; когда прочитан — кольцо батареи,
  вердикт одним словом и список деталей.
* **В центре — то, что нужно сделать прямо сейчас**: QR теста, отметки руками, QR для медиа.
* **Справа — клиент и комплект**: имя и телефон уже вписаны на анкете, здесь их можно поправить.

Поля сделки — ровно те, что хранит Оценка. Фото и видео программа не видит вовсе: их
принимает бот по коду с этого экрана, он же проверяет видео и создаёт сделку.
"""
import html
import re
import time

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                               QTextEdit, QVBoxLayout, QWidget)

from pintel_core import colours
from pintel_core import history as история_мод
from pintel_core import phonetest
from pintel_core.external import ocenka_media

from .ui_parts_check import СверкаДеталей
from .ui import (C, FONT_HEAD, FONT_NUM, FONT_TEXT, ПАЛИТРА_QSS, QrBlock, Ring, Screen,
                 SheenButton, StepRow, STEPS, Stepper, W, font, kicker, label, logo_label,
                 point_text, qr_pixmap, стеклянная_тень, Успех)

QSS_DEAL_ИСХОДНИК = """
QLineEdit, QComboBox, QTextEdit { background: %(м_поле)s; border: 1px solid %(м_поле_край)s;
    border-radius: %(р_поле)s;
    padding: 11px 15px; font-size: 21px; color: %(ink)s; selection-background-color: %(action)s; }
QLineEdit:focus, QComboBox:focus, QTextEdit:focus { border-color: %(action)s; }
QLineEdit[плохо="да"] { border-color: %(bad)s; }
QComboBox::drop-down { border: none; width: 38px; }
QComboBox QAbstractItemView { background: %(card_hi)s; color: %(ink)s; border: 1px solid %(line)s;
    selection-background-color: %(tint)s; selection-color: %(ink)s; outline: none; }
QCheckBox { font-size: 21px; font-weight: 600; spacing: 12px; color: %(ink)s; }
QCheckBox::indicator { width: 26px; height: 26px; border: 2px solid %(ring)s; border-radius: 8px;
    background: %(м_поле)s; }
QCheckBox::indicator:checked { background: %(action)s; border-color: %(cyan)s; }
QPushButton#ghost { background: %(м_призрак)s; color: %(body)s; border: 1px solid %(м_призрак_край)s;
    border-radius: %(р_кнопка)s; font-size: 21px; font-weight: 700; min-height: 56px; padding: 0 28px; }
QPushButton#ghost:pressed { background: %(м_призрак_нажат)s; }
QPushButton#ghost:disabled { color: %(ghost)s; border-color: %(border)s; }
QPushButton#small { background: %(tint)s; color: %(brand)s; border: none; border-radius: 12px;
    font-size: 19px; font-weight: 700; min-height: 48px; padding: 0 22px; }
QPushButton#small:pressed { background: %(tint_border)s; }
QPushButton#small:checked { background: %(brand)s; color: #ffffff; }
QFrame#карточка { background: %(м_карточка)s; border: 1px solid %(м_карточка_край)s;
    border-radius: %(р_карточка)s; }
QFrame#фокус { background: %(м_фокус)s; border: %(м_фокус_край_px)s solid %(м_фокус_край)s;
    border-radius: %(р_фокус)s; }
QFrame#всплывашка { background: %(м_окно)s; border: 1px solid %(м_фокус_край)s;
    border-radius: %(р_фокус)s; }
QFrame#плашка_истории { background: %(м_карточка)s; border: 1px solid %(м_карточка_край)s;
    border-radius: 19px; }
QFrame#окно_истории { background: %(м_окно)s; border: 1px solid %(м_фокус_край)s;
    border-radius: %(р_фокус)s; }
QFrame#запись { background: %(м_карточка)s; border: 1px solid %(м_карточка_край)s;
    border-radius: 18px; }
QFrame#беда_истории { background: %(warnbg)s; border: none; border-radius: 14px; }
QFrame#вернулся { background: %(tint)s; border: 1px solid %(tint_border)s; border-radius: 14px; }
QFrame#окно_истории QScrollBar:vertical { background: %(screen)s; width: 12px; border-radius: 6px;
    margin: 0; }
QFrame#окно_истории QScrollBar::handle:vertical { background: %(ring)s; border-radius: 6px;
    min-height: 56px; }
QFrame#окно_истории QScrollBar::add-line:vertical, QFrame#окно_истории QScrollBar::sub-line:vertical {
    height: 0; }
QFrame#окно_истории QScrollBar::add-page:vertical, QFrame#окно_истории QScrollBar::sub-page:vertical {
    background: transparent; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
"""
QSS_DEAL = QSS_DEAL_ИСХОДНИК % ПАЛИТРА_QSS

СОСТОЯНИЕ = {"ok": ("оригинальная", C["ok"]), "repaired": ("меняли, оригинал Apple", C["warntext"]),
             "used": ("б/у деталь", C["warntext"]), "bad": ("не подтверждена", C["badtext"]),
             "errors": ("оригинальная, с ошибками", C["warntext"])}

# Итога одним словом («Идеальный», «Хороший», «Есть проблемы») на экране нет: владелец убрал
# его 17.11.2026 — пока что, отовсюду. Отчёт его по-прежнему считает (`итог.вердикт`), на
# нём держатся тесты ядра; показывать его нельзя ни здесь, ни в истории, ни на сервере.

# Страницы центральной карточки. Раньше индексы стояли числами в семи местах, и добавить
# между ними ещё одну страницу было нельзя, не переставив все.
СТР_APPLE, СТР_ТЕСТ, СТР_РУЧНАЯ, СТР_ЦЕНА, СТР_МЕДИА, СТР_ГОТОВО = 0, 1, 2, 3, 4, 5
# Сверка деталей с экраном телефона. Стоит последней в стопке, а в жизни — сразу после
# шага Apple: это его же вопрос, только отвечает на него человек (владелец, 24.11.2026).
СТР_СВЕРКА = 6
# Клиент не сдаёт — почему. Своя страница в стопке: вопрос один, и он последний.
СТР_ИСХОД = 7
# Android: клиент включает на телефоне отладку по USB — шаги ему, на экране кассы. Здесь
# действует клиент, а не сотрудник, поэтому показывать их на кассе можно.
СТР_ANDROID = 8
# Шаги сверху и страница, на которую ведёт нажатие по каждому («Проверка» — не страница,
# по ней не нажимают).
#
# Порядок с 12.11.2026: цена — ДО медиа. Сотрудник привязал сделку к себе ещё до анкеты
# (экран привязки), поэтому после проверок касса сразу показывает автооценку, а фото и
# видео бот просит у него сам — после «Отправить на оценку». QR для медиа остался только у
# сделки без привязки (сервер не видел бота): там порядок прежний, медиа перед отправкой.
ШАГИ_СДЕЛКИ = ("Проверка", "Тест на телефоне", "Проверка руками", "Автооценка", "Фото и видео")
# строка итога длиннее этого в одну линию рядом с подписью не помещается — её переносим
ДЛИННАЯ_СТРОКА_ИТОГА = 40
СТРАНИЦА_ШАГА = {1: СТР_ТЕСТ, 2: СТР_РУЧНАЯ, 3: СТР_ЦЕНА, 4: СТР_МЕДИА}
ШАГ_СТРАНИЦЫ = {СТР_APPLE: 0, СТР_ТЕСТ: 1, СТР_РУЧНАЯ: 2, СТР_ЦЕНА: 3, СТР_МЕДИА: 4,
                СТР_ГОТОВО: 4, СТР_СВЕРКА: 0, СТР_ИСХОД: 3, СТР_ANDROID: 0}
# Диагностика кончается одним вопросом — «Что решил клиент?» — и тремя ответами (решение
# владельца 10.12.2026). До этого внизу стояли «Закрыть» и «Отправить на оценку»: закрытие
# означало «выбери причину в боте ради бонуса», и две трети закрытий были «Клиент думает» —
# не исход, а способ получить сотню. Теперь бонус за оценку начисляется при создании сделки,
# «подумает» — отдельный ответ (сделка ждёт, бот спросит завтра), а причина отказа
# выбирается тут же, словами, которые можно показать клиенту.
ВОПРОС = "Что решил клиент?"
ОТПРАВИТЬ = "Сдаёт телефон"           # дальше фото, видео и выкуп в боте — как раньше
ПОДУМАЕТ = "Подумает"                 # сделка сохранена, касса свободна; бот напомнит завтра
НЕ_СДАЁТ = "Не сдаёт"                 # причина тут же, нейтральными словами
ЗАГОЛОВОК_ПРИЧИНЫ = "Не сдаёт — почему?"
# Пока считается цена и пока сотрудник называет сумму в боте, экран говорит только это:
# на него смотрит и клиент, а цена из прайса — подсказка сотруднику, не ему (13.11.2026).
ПОДОЖДИТЕ = "Пожалуйста, подождите"


def деньги(сумма) -> str:
    """185000 → «185 000 ₸»."""
    return f"{int(сумма):,}".replace(",", " ") + " ₸"
# как показываем ответ теста: значок, цвет, подпись
ВИД_ОТВЕТА = {phonetest.ОК: ("✓", C["ok"], "в порядке"),
              phonetest.ПЛОХО: ("✗", C["badtext"], "не прошёл"),
              phonetest.ПРОПУСК: ("—", C["warntext"], "не проверили"),
              None: ("·", C["ghost"], "ждём")}


def нормальный_телефон(текст):
    """«8 705 883 79 53» → «+77058837953». Пусто — значит не разобрали."""
    цифры = re.sub(r"\D", "", str(текст or ""))
    if len(цифры) == 11 and цифры[0] in "78":
        цифры = "7" + цифры[1:]
    elif len(цифры) == 10:
        цифры = "7" + цифры
    else:
        return ""
    return "+" + цифры


def без_значка(текст) -> str:
    """Надпись кнопки Оценки без эмодзи в начале: «📱 Б/у телефон…» → «Б/у телефон…».

    В боте значок помогает найти кнопку, а на экране кассы эмодзи выглядят чужими — у них
    своя палитра и своя насечка, и на Windows шрифт с ними может оказаться другим."""
    return re.sub(r"^[^\wА-Яа-яЁё«(]+", "", str(текст or "")).strip()


def циклов(n) -> str:
    """«1 цикл», «3 цикла», «1064 цикла», «25 циклов»."""
    n = int(n)
    хвост = n % 100
    if 11 <= хвост <= 14:
        слово = "циклов"
    elif хвост % 10 == 1:
        слово = "цикл"
    elif хвост % 10 in (2, 3, 4):
        слово = "цикла"
    else:
        слово = "циклов"
    return f"{n} {слово}"


# Размеры надписей кнопок. Те же числа стоят в QSS (там они красят), но ширину кнопки Qt
# считает по шрифту самого виджета: пока он оставался шрифтом приложения, «Отправить в
# Оценку» не помещалась в кнопку и вылезала за её край.
РАЗМЕР_КНОПКИ = {"primary": 26, "ghost": 21, "small": 19}


def _кнопка(текст, вид="primary"):
    b = SheenButton(текст) if вид == "primary" else QPushButton(текст)
    b.setObjectName(вид)
    b.setCursor(Qt.PointingHandCursor)
    b.setFont(font(FONT_TEXT, РАЗМЕР_КНОПКИ.get(вид, 21), W.Bold))
    return b


# Кнопки выбора цвета: слово из словаря и кружок-образец. Выбранная — рамкой и фоном, как
# активный ряд на остальных экранах.
QSS_ЦВЕТА = f"""
QPushButton#chip {{ background: {C['field']}; border: 1px solid {C['line']}; border-radius: 12px;
                    padding: 9px 12px; text-align: left; color: {C['ink']}; }}
QPushButton#chip:hover {{ border: 1px solid {C['pale']}; }}
QPushButton#chip:checked {{ background: {C['tint']}; border: 2px solid {C['action']};
                            padding: 8px 11px; color: {C['brand']}; }}
QPushButton#chip_more {{ background: transparent; border: 1px dashed {C['ring']}; border-radius: 12px;
                         padding: 9px 12px; text-align: left; color: {C['muted']}; }}
"""


def _образец(имя, размер=18):
    """Кружок цвета на кнопке. Слово главное, кружок — подсказка глазу."""
    pm = QPixmap(размер * 2, размер * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(C["ring"]), 1))
    p.setBrush(QColor(colours.ОБРАЗЦЫ.get(имя, C["ground"])))
    p.drawEllipse(QRectF(1, 1, размер - 2, размер - 2))
    p.end()
    return QIcon(pm)


# Объём памяти запечатанного — с коробки. Кабеля нет, а база IMEI комплектацию знает не
# всегда: 12.12.2026 на точке 7/12 по новому iPhone 17 она ответила «iPhone 17» без объёма
# и цвета, и сделку было не собрать — объём касса ждала только от базы. Кнопки, как у цвета:
# клавиатуры на кассе нет. 16 и 32 ГБ не нужны — новых телефонов с ними давно не бывает.
ОБЪЁМЫ_С_КОРОБКИ = (64, 128, 256, 512, 1024, 2048)


def объём_словами(гб) -> str:
    гб = int(гб or 0)
    return f"{гб // 1024} ТБ" if гб >= 1024 and гб % 1024 == 0 else f"{гб} ГБ"


def _кнопка_цвета(имя, размер=15, модель=None):
    """На кнопке — название Apple для этой модели («Natural Titanium»): по нему сотрудник
    узнаёт телефон. В сделку уходит слово словаря (`слово` — NATURAL)."""
    b = QPushButton(colours.название(имя, модель))
    b.setProperty("слово", имя)
    b.setObjectName("chip")
    b.setCheckable(True)
    b.setCursor(Qt.PointingHandCursor)
    b.setFont(font(FONT_TEXT, размер, W.DemiBold))
    b.setIcon(_образец(имя))
    b.setIconSize(QSize(18, 18))
    return b


class ВыборЦвета(QDialog):
    """Весь словарь цветов — когда модели нет в нашем списке или нужного цвета нет среди её
    кнопок. Тоже кнопками: клавиатуры в выборе цвета нет нигде."""

    def __init__(self, parent=None, выбран=None):
        super().__init__(parent)
        self.setWindowTitle("Цвет телефона")
        self.setModal(True)
        self.выбран = None
        self.setStyleSheet(f"QDialog {{ background: {C['ground']}; }}" + QSS_ЦВЕТА)
        л = QVBoxLayout(self)
        л.setContentsMargins(32, 28, 32, 28)
        л.setSpacing(14)
        л.addWidget(label("Цвет телефона", font_=font(FONT_HEAD, 26, W.Bold)))
        л.addWidget(label("Выберите цвет корпуса. Так он будет записан в сделке и в названии товара.",
                          wrap=True, font_=font(FONT_TEXT, 16), color=C["muted"]))
        сетка = QGridLayout()
        сетка.setSpacing(10)
        for n, имя in enumerate(colours.ВСЕ_ЦВЕТА):
            b = _кнопка_цвета(имя, 16)
            b.setMinimumWidth(214)
            b.setChecked(имя == выбран)
            b.clicked.connect(lambda _=False, имя=имя: self._взять(имя))
            сетка.addWidget(b, n // 4, n % 4)
        л.addLayout(сетка)
        низ = QHBoxLayout()
        низ.addStretch(1)
        отмена = _кнопка("Отмена", "small")
        отмена.clicked.connect(self.reject)
        низ.addWidget(отмена)
        л.addLayout(низ)

    def _взять(self, имя):
        self.выбран = имя
        self.accept()


ПОЧИНИТЬ_СВЯЗЬ = "Телефон не виден? Починить связь"
НАПОМНИТЬ = "Напомнить в боте"
ПАУЗА_НАПОМНИТЬ_МС = 20_000           # столько же держит паузу сервер


def _плашка(текст, фон, цвет):
    l = label(текст, font_=font(FONT_TEXT, 18, W.Bold))
    l.setStyleSheet(f"background: {фон}; color: {цвет}; border-radius: 14px; padding: 6px 16px;")
    return l


# Подсказки под заголовками карточек. Короткие намеренно: длинный текст на этом экране никто
# не читает, а место он отнимает у QR и у строк результата.
ПОДСКАЗКА_МЕДИА = "Сотрудник сканирует код своим телефоном — бот проведёт по шагам."
ПОДСКАЗКА_ТЕСТА = "Клиент сканирует код телефоном, который сдаёт."

# Вид пункта по ответу: подпись состояния, цвет текста, фон и рамка ряда.
ВИД_ПУНКТА = {None: ("не отмечено", C["muted"], C["field"], C["line"]),
              True: ("работает", C["ok"], C["okbg"], "#8FD3B7"),
              False: ("НЕ работает", C["badtext"], C["badbg"], "#F0A29C")}


class Отметка(QWidget):
    """Квадратик состояния: пусто · галочка · крест. Рисуется, а не набирается значком.

    Эмодзи ⬜✅❌ выглядели на экране точки чужеродно — у них своя палитра, свой размер и
    своя насечка. Здесь те же три состояния нарисованы цветами остального окна и одинаково
    на любой машине: шрифт с эмодзи на Windows может оказаться другим, а рисунок — нет.
    """

    def __init__(self, сторона=30):
        super().__init__()
        self.сторона = int(сторона)
        self.ответ = None
        self.setFixedSize(self.сторона, self.сторона)

    def set(self, ответ):
        self.ответ = ответ
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        с = self.сторона
        поле = QRectF(1, 1, с - 2, с - 2)
        цвет = {True: C["okdot"], False: C["bad"]}.get(self.ответ)
        p.setPen(QPen(QColor(цвет or C["ring"]), 2))
        p.setBrush(QColor(цвет) if цвет else QColor(C["field"]))
        p.drawRoundedRect(поле, 8, 8)
        if self.ответ is None:
            return
        p.setPen(QPen(QColor(C["на_цвете"]), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if self.ответ:                       # галочка
            p.drawPolyline([поле.topLeft() + QPointF(6, с * 0.52),
                            поле.topLeft() + QPointF(с * 0.40, с * 0.72),
                            поле.topLeft() + QPointF(с - 10, с * 0.28)])
        else:                                # крест
            k = с * 0.30
            p.drawLine(поле.topLeft() + QPointF(k, k), поле.bottomRight() - QPointF(k, k))
            p.drawLine(поле.topRight() + QPointF(-k, k), поле.bottomLeft() + QPointF(k, -k))


class ПунктРяд(QFrame):
    """Один пункт ручной проверки: квадратик состояния, название и чем его проверить.

    Нажатие по всей плитке, а не по маленькому квадратику: сотрудник держит телефон клиента
    в одной руке. Состояний три — не отмечено, работает, не работает, — и «не проверял»
    среди них нет намеренно: нечем проверить значит «не работает», и сделку смотрит человек.
    Состояние говорится и словами: по одному цвету его читать нельзя.
    """

    нажали = Signal(str)

    def __init__(self, ключ, имя, подробно, плотно=False):
        super().__init__()
        self.ключ = ключ
        # `плотно` — для узкой колонки (режим обновления МойСклада): состояние встаёт под
        # названием, а чем проверять — не пишем вовсе. В одну строку «Кнопки работает» на
        # 230 px не помещается и обрывается на полуслове, а подпись снизу режется посередине.
        self.плотно = bool(плотно)
        # имя объекта и селектор по нему: иначе рамка и фон достаются и подписям внутри —
        # стиль QFrame без селектора наследуется всеми детьми
        self.setObjectName("checkrow")
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.MinimumExpanding)
        self.setMinimumHeight(62 if плотно else 72)
        ряд = QHBoxLayout(self)
        ряд.setContentsMargins(16, 8, 14, 8)
        ряд.setSpacing(14)
        self.значок = Отметка()
        текст = QVBoxLayout()
        текст.setContentsMargins(0, 0, 0, 0)
        текст.setSpacing(2)
        текст.addStretch(1)
        # Состояние словами — в одну строку с названием, а не отдельной колонкой справа:
        # колонка съедала ширину у подписи, и та обрывалась на полуслове.
        верх = QVBoxLayout() if плотно else QHBoxLayout()
        верх.setContentsMargins(0, 0, 0, 0)
        верх.setSpacing(1 if плотно else 10)
        self.имя = label(имя, font_=font(FONT_TEXT, 21, W.Bold))
        self.состояние = label("", font_=font(FONT_TEXT, 16, W.Bold))
        верх.addWidget(self.имя)
        верх.addWidget(self.состояние)
        if not плотно:
            верх.addStretch(1)
        текст.addLayout(верх)
        self.подробно = label(подробно, wrap=True, font_=font(FONT_TEXT, 15), color=C["muted"])
        if плотно:
            self.подробно.hide()           # место под название: на узкой плитке его и так впритык
        текст.addWidget(self.подробно)
        текст.addStretch(1)
        ряд.addWidget(self.значок, 0, Qt.AlignVCenter)
        ряд.addLayout(текст, 1)
        # Нажимают по всей плитке, поэтому её содержимое мышь не ловит вовсе
        for внутри in (self.значок, self.имя, self.состояние, self.подробно):
            внутри.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.set(None)

    def set(self, ответ):
        подпись, цвет, фон, рамка = ВИД_ПУНКТА.get(ответ, ВИД_ПУНКТА[None])
        self.значок.set(ответ)
        self.setStyleSheet(f"QFrame#checkrow {{ background: {фон}; border: 1px solid {рамка}; "
                           "border-radius: 16px; }")
        self.имя.setStyleSheet(f"color: {цвет if ответ is not None else C['ink']}")
        self.состояние.setText(подпись if ответ is not None else "")
        self.состояние.setStyleSheet(f"color: {цвет}")

    def mousePressEvent(self, e):
        """Принять нажатие обязательно, иначе отметки не ставятся вовсе.

        Qt отдаёт `mouseReleaseEvent` только тому виджету, который принял нажатие, а
        `QWidget.mousePressEvent` по умолчанию его отклоняет — нажатие уходило родителю, и
        отпускание до ряда уже не доходило. На экране это выглядело так, будто строки
        мёртвые."""
        if e.button() == Qt.LeftButton:
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        # Палец увели с плитки, не отпуская, — это не нажатие, а передумали
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.нажали.emit(self.ключ)
            e.accept()
            return
        super().mouseReleaseEvent(e)


def _карточка(заголовок):
    """Боковая карточка с надзаголовком: внутрь кладут содержимое."""
    рамка = QFrame()
    рамка.setObjectName("карточка")
    стеклянная_тень(рамка)                   # на маке: без тени прозрачная карточка не видна
    рамка.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
    внутри = QVBoxLayout(рамка)
    внутри.setContentsMargins(24, 20, 24, 20)
    внутри.setSpacing(12)
    внутри.addWidget(kicker(заголовок, 14, 2.4, C["brand"]))
    return рамка, внутри


def _фокус(заголовок):
    """Центральная карточка шага: крупный заголовок и светящаяся рамка — это главное на
    экране, и глаз должен находить её первой."""
    рамка = QFrame()
    рамка.setObjectName("фокус")
    стеклянная_тень(рамка, размытие=44, вниз=10, альфа=46)   # главное на экране — тень глубже
    рамка.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
    внутри = QVBoxLayout(рамка)
    внутри.setContentsMargins(34, 26, 34, 26)
    внутри.setSpacing(12)
    внутри.addWidget(label(заголовок, wrap=True, font_=font(FONT_HEAD, 30, W.Bold)))
    return рамка, внутри



def _включить_живые(кнопки):
    """Включить кнопки обратно — если они ещё существуют.

    Отложенный вызов переживает закрытие окна: через две минуты кнопок уже может не быть, и
    обращение к разрушенному виджету для PySide это необработанная ошибка — программа падает
    целиком. Под Windows это роняло всю сборку (25.11.2026), на маке не воспроизводилось.
    """
    for b in кнопки:
        try:
            b.setEnabled(True)
        except RuntimeError:                     # виджет уже разрушен — включать нечего
            return


class ПлашкаИстории(QFrame):
    """Окошко в углу: сколько мы уже знаем про этот телефон.

    Стоит всегда — и когда истории нет, и когда её не удалось спросить: «ничего не нашли» и
    «Оценка не ответила» сотрудник обязан различать, иначе второе он примет за первое и
    назовёт цену с нуля. По нажатию разворачивается список, по второму нажатию угол снова
    пустой: список длинный, а нужен он ровно в ту минуту, когда называют цену.
    """

    нажали = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("плашка_истории")
        self.setCursor(Qt.PointingHandCursor)
        сл = QHBoxLayout(self)
        сл.setContentsMargins(16, 7, 16, 7)
        сл.setSpacing(10)
        self.текст = label("История телефона", font_=font(FONT_TEXT, 17, W.Bold))
        self.значок = label("·", font_=font(FONT_TEXT, 17, W.Bold), color=C["muted"])
        сл.addWidget(self.текст)
        сл.addWidget(self.значок)

    def set(self, вид, открыто=False):
        self.текст.setText(вид["подпись"])
        if вид["беда"] and not вид["строки"]:
            цвет = C["badtext"]
        elif вид["беда"]:
            цвет = C["warntext"]
        elif вид["строки"]:
            цвет = C["brand"]
        else:
            цвет = C["muted"]
        self.текст.setStyleSheet(f"color: {цвет}")
        self.значок.setText("▾" if открыто else ("▸" if вид["строки"] else "·"))

    def mousePressEvent(self, e):                                # noqa: N802 — имя от Qt
        self.нажали.emit()


class ПанельИстории(QFrame):
    """Сам список: заявки с сайта, сделки Оценки, наши прошлые проверки.

    Лежит поверх экрана, а не в разметке: развёрнутый список иначе двигал бы колонки и
    выталкивал кнопки отправки за край.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("всплывашка")
        self.setAutoFillBackground(True)
        сл = QVBoxLayout(self)
        сл.setContentsMargins(24, 18, 24, 20)
        сл.setSpacing(10)
        сл.addWidget(kicker("ИСТОРИЯ ЭТОГО ТЕЛЕФОНА", 14, 2.2, C["brand"]))
        self.текст = label("", wrap=True, font_=font(FONT_TEXT, 18))
        self.текст.setTextFormat(Qt.RichText)
        сл.addWidget(self.текст)
        self.беда = label("", wrap=True, font_=font(FONT_TEXT, 16), color=C["badtext"])
        self.беда.hide()
        сл.addWidget(self.беда)

    def наполнить(self, вид):
        """Первая строка записи — крупно и светлым, подробности — под ней приглушённо."""
        куски = []
        for первая, второе in вид["строки"]:
            кусок = f"<b>{html.escape(первая)}</b>"
            if второе:
                кусок += f"<br><span style='color:{C['muted']}'>{html.escape(второе)}</span>"
            куски.append(кусок)
        self.текст.setText("<br><br>".join(куски))
        self.беда.setText(вид["беда"])
        self.беда.setVisible(bool(вид["беда"]))

    def высота_для(self, ширина) -> int:
        """Сколько высоты нужно при такой ширине. `adjustSize` этого не умеет: у подписи с
        переносом высота зависит от ширины, и без явного счёта панель выходила ниже своего
        текста — первая и последняя строки истории обрезались."""
        return self.layout().totalHeightForWidth(int(ширина))


# ---------- история телефона окном по центру ----------

# Вид записи сказан словом на ярлыке; цвет полосы и ярлыка — только подсказка глазу.
ЦВЕТ_ЗАПИСИ = {"заявка": (C["brand"], C["tint"]), "оценка": (C["ok"], C["okbg"]),
               "проверка": (C["body"], "#E9EEF6")}
ОКНО_ИСТОРИИ_ШИРИНА = 1080
ОКНО_ИСТОРИИ_ПОЛЯ = 56                # от края экрана до окна, не меньше
ПОЛОСА_ПРОКРУТКИ = 12 + 14            # сама полоса и зазор между ней и записями
ЗАГОЛОВОК_ИСТОРИИ = "Мы уже знаем этот телефон"
ЗАКРЫТЬ_ИСТОРИЮ = "Понятно, продолжить"
# Когда окно предлагает «Клиент вернулся по сделке № …», вторая кнопка обязана быть
# противоположностью, а не «продолжить»: иначе два «продолжить» рядом.
ЭТО_НОВАЯ_ОЦЕНКА = "Нет, это новая оценка"
# Окно появляется само — в ту секунду, когда сотрудник может что-то нажимать посреди экрана.
# Нажатие, начатое до окна, закрыть его не должно: первые полсекунды кнопка молчит.
ПАУЗА_ЗАКРЫТИЯ_С = 0.6


def _ярлык(текст, цвет, фон, размер=13):
    l = label(текст, font_=font(FONT_TEXT, размер, W.Bold, 0.8))
    l.setStyleSheet(f"background: {фон}; color: {цвет}; border-radius: 10px; padding: 5px 12px;")
    return l


class ЗаписьИстории(QFrame):
    """Одна запись в окне истории: что это и когда — сверху, деньги — крупно, остальное —
    строкой ниже. Цену в записи ищут первой, поэтому у неё своя строка, а не место в общей."""

    def __init__(self, запись):
        super().__init__()
        self.setObjectName("запись")
        цвет, фон = ЦВЕТ_ЗАПИСИ.get(запись["вид"], (C["body"], C["screen"]))
        ряд = QHBoxLayout(self)
        ряд.setContentsMargins(16, 16, 24, 17)
        ряд.setSpacing(18)
        полоса = QFrame()
        полоса.setFixedWidth(6)
        полоса.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        полоса.setStyleSheet(f"background: {цвет}; border: none; border-radius: 3px;")
        ряд.addWidget(полоса)
        текст = QVBoxLayout()
        текст.setContentsMargins(0, 0, 0, 0)
        текст.setSpacing(7)
        верх = QHBoxLayout()
        верх.setSpacing(14)
        верх.addWidget(_ярлык(история_мод.ВИДЫ[запись["вид"]][0].upper(), цвет, фон))
        self.название = label(запись["название"], font_=font(FONT_TEXT, 22, W.Bold))
        верх.addWidget(self.название)
        верх.addStretch(1)
        self.когда = label(запись["когда"], font_=font(FONT_TEXT, 18, W.Medium), color=C["muted"])
        верх.addWidget(self.когда)
        текст.addLayout(верх)
        self.деньги = label("", wrap=True, font_=font(FONT_TEXT, 21, W.Medium))
        self.деньги.setTextFormat(Qt.RichText)
        self.деньги.setText("&nbsp;&nbsp;·&nbsp;&nbsp;".join(
            f"<span style='color:{C['muted']}'>{html.escape(подпись)}</span>&nbsp;"
            f"<b>{html.escape(сумма).replace(' ', '&nbsp;')}</b>" for подпись, сумма in запись["деньги"]))
        self.деньги.setVisible(bool(запись["деньги"]))
        текст.addWidget(self.деньги)
        self.подробно = label(" · ".join(запись["подробно"]), wrap=True,
                              font_=font(FONT_TEXT, 17), color=C["body"])
        self.подробно.setVisible(bool(запись["подробно"]))
        текст.addWidget(self.подробно)
        ряд.addLayout(текст, 1)


class _Лента(QScrollArea):
    """Список записей, который можно тянуть пальцем или мышью.

    Полоса прокрутки на экране точки узкая, и пальцем в неё попадают со второго раза.
    Нажимать в списке нечего, поэтому любое движение по нему — это прокрутка."""

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._тянем = None

    def mousePressEvent(self, e):                                # noqa: N802 — имя от Qt
        self._тянем = (e.position().y(), self.verticalScrollBar().value())
        e.accept()

    def mouseMoveEvent(self, e):                                 # noqa: N802
        if self._тянем is not None:
            откуда, было = self._тянем
            self.verticalScrollBar().setValue(int(было - (e.position().y() - откуда)))
        e.accept()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        self._тянем = None
        e.accept()


class ОкноИстории(QWidget):
    """История телефона окном по центру экрана — поверх всего, пока сотрудник её не закроет.

    Зачем, если есть плашка наверху. Плашку надо заметить и нажать, а нажимали её редко:
    цену называли, не зная, что аппарат у нас уже оценивали. Поэтому, когда кабель дочитал
    телефон и записи нашлись, они встают посреди экрана сами, и дальше работать нельзя,
    пока окно не закрыто кнопкой. Плашка остаётся как была — по ней список открывают снова.

    Это не диалог Qt, а виджет поверх рабочего экрана: экраны живут внутри сцены и
    масштабируются под монитор целиком (`ScaledHost`), а отдельное окно системы встало бы
    мимо масштаба и поверх чужих программ. Сам виджет — затемнение на весь экран: оно и
    гасит то, что под ним, и ловит нажатия мимо окна.
    """

    закрыли = Signal()
    продолжить = Signal(int)            # клиент вернулся: номер сделки, в которую продолжаем

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self._проявлено, self._открыто_в, self._фокус_был = 1.0, 0.0, None
        self.продолжаемая = None
        self._появление = QVariantAnimation(self)
        self._появление.setStartValue(0.0)
        self._появление.setEndValue(1.0)
        self._появление.setDuration(200)
        self._появление.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._появление.valueChanged.connect(self._шаг_появления)

        self.окно = QFrame(self)
        self.окно.setObjectName("окно_истории")
        сл = QVBoxLayout(self.окно)
        сл.setContentsMargins(44, 34, 44, 34)
        сл.setSpacing(0)
        сл.addWidget(kicker("ИСТОРИЯ ЭТОГО ТЕЛЕФОНА", 14, 2.2, C["brand"]))
        сл.addSpacing(8)
        self.заголовок = label(ЗАГОЛОВОК_ИСТОРИИ, font_=font(FONT_HEAD, 34, W.Bold))
        сл.addWidget(self.заголовок)
        сл.addSpacing(4)
        self.аппарат = label("", wrap=True, font_=font(FONT_TEXT, 19, W.Medium), color=C["muted"])
        сл.addWidget(self.аппарат)
        сл.addSpacing(16)
        # сколько записей какого вида — и заодно легенда к цветам записей ниже
        self.сводка = QHBoxLayout()
        self.сводка.setSpacing(10)
        сл.addLayout(self.сводка)
        сл.addSpacing(18)
        self.прокрутка = _Лента()
        self.список = QWidget()
        лента = QVBoxLayout(self.список)
        лента.setContentsMargins(0, 0, 0, 0)
        лента.setSpacing(12)
        self.прокрутка.setWidget(self.список)
        сл.addWidget(self.прокрутка)
        # Источник, который не ответил, говорит об этом и здесь: «две записи» при молчащей
        # Оценке — не вся история.
        self.беда_рамка = QFrame()
        self.беда_рамка.setObjectName("беда_истории")
        в_беде = QVBoxLayout(self.беда_рамка)
        в_беде.setContentsMargins(18, 12, 18, 12)
        self.беда = label("", wrap=True, font_=font(FONT_TEXT, 17, W.Medium), color=C["warntext"])
        в_беде.addWidget(self.беда)
        self.беда_отступ = QWidget()
        self.беда_отступ.setFixedHeight(14)
        сл.addWidget(self.беда_отступ)
        сл.addWidget(self.беда_рамка)
        # Клиент вернулся: свежая сделка этого IMEI ждёт его («подумает», «не сдал»,
        # «ожидает оценку»). Продолжаем её — фото, видео и выкуп в неё, а не вторая сделка.
        self.вернулся_рамка = QFrame()
        self.вернулся_рамка.setObjectName("вернулся")
        вр = QHBoxLayout(self.вернулся_рамка)
        вр.setContentsMargins(18, 14, 18, 14)
        вр.setSpacing(20)
        self.вернулся_текст = label("", wrap=True, font_=font(FONT_TEXT, 17, W.Medium), color=C["body"])
        вр.addWidget(self.вернулся_текст, 1)
        self.b_вернулся = _кнопка("", "primary")
        self.b_вернулся.setFocusPolicy(Qt.NoFocus)
        self.b_вернулся.clicked.connect(self._нажали_вернулся)
        вр.addWidget(self.b_вернулся)
        self.вернулся_отступ = QWidget()
        self.вернулся_отступ.setFixedHeight(14)
        сл.addWidget(self.вернулся_отступ)
        сл.addWidget(self.вернулся_рамка)
        self.вернулся_рамка.hide()
        self.вернулся_отступ.hide()
        сл.addSpacing(24)
        низ = QHBoxLayout()
        низ.setSpacing(24)
        self.подсказка = label("Список останется наверху: плашка «История телефона».", wrap=True,
                               font_=font(FONT_TEXT, 17), color=C["muted"])
        низ.addWidget(self.подсказка, 1)
        self.b_закрыть = _кнопка(ЗАКРЫТЬ_ИСТОРИЮ)
        self.b_закрыть.setFocusPolicy(Qt.NoFocus)      # пробел и Enter окно не закрывают
        self.b_закрыть.setMinimumWidth(400)
        self.b_закрыть.clicked.connect(self._нажали_закрыть)
        низ.addWidget(self.b_закрыть)
        сл.addLayout(низ)

    # ---------- содержимое ----------
    def наполнить(self, данные, аппарат=""):
        """Ответ сервера → записи в окне. `аппарат` — что за телефон, строкой из шапки."""
        лента = self.список.layout()
        while лента.count():
            старое = лента.takeAt(0).widget()
            if старое is not None:
                # убрать сразу, а не «когда-нибудь»: отложенное удаление до следующего круга
                # событий оставляет прошлую запись лежать под новой
                старое.setParent(None)
                старое.deleteLater()
        while self.сводка.count():
            старое = self.сводка.takeAt(0).widget()
            if старое is not None:
                старое.setParent(None)
                старое.deleteLater()
        # `show()` у каждого нового виджета — не лишний. Положенный в раскладку видимого
        # окна, виджет остаётся скрытым до следующего круга событий, а скрытого раскладка
        # не считает: высота списка выходила нулевой, и окно, обновлённое открытым,
        # оставалось размером под прошлый ответ.
        for запись in история_мод.записи(данные):
            карточка = ЗаписьИстории(запись)
            лента.addWidget(карточка)
            карточка.show()
        for вид, сколько in история_мод.сводка(данные):
            цвет, фон = ЦВЕТ_ЗАПИСИ[вид]
            ярлык = _ярлык(сколько, цвет, фон, 16)
            self.сводка.addWidget(ярлык)
            ярлык.show()
        self.сводка.addStretch(1)
        self.аппарат.setText(str(аппарат or ""))
        self.аппарат.setVisible(bool(аппарат))
        беда = история_мод.словами(данные)["беда"]
        self.беда.setText(("Часть истории не спросилась: " + беда) if беда else "")
        self.беда_рамка.setVisible(bool(беда))
        self.беда_отступ.setVisible(bool(беда))
        # Продолжить можно одну сделку — самую свежую из тех, что ждут клиента
        self.продолжаемая = (история_мод.можно_продолжить(данные) or [None])[0]
        if self.продолжаемая:
            кнопка, пояснение = история_мод.продолжение_словами(self.продолжаемая)
            self.b_вернулся.setText(кнопка)
            self.вернулся_текст.setText(пояснение)
            self.b_закрыть.setText(ЭТО_НОВАЯ_ОЦЕНКА)
        else:
            self.b_закрыть.setText(ЗАКРЫТЬ_ИСТОРИЮ)
        self.вернулся_рамка.setVisible(bool(self.продолжаемая))
        self.вернулся_отступ.setVisible(bool(self.продолжаемая))
        self.прокрутка.verticalScrollBar().setValue(0)
        if not self.isHidden():
            self.разложить()

    def записей(self) -> int:
        return self.список.layout().count()

    # ---------- место на экране ----------
    def разложить(self):
        """Затемнение — на весь экран, окно — по центру. Список занимает столько, сколько
        просят записи, но окно не выше экрана: что не поместилось, прокручивается."""
        экран = self.parentWidget()
        if экран is None:
            return
        self.setGeometry(экран.rect())
        ширина = max(560, min(ОКНО_ИСТОРИИ_ШИРИНА, self.width() - 2 * ОКНО_ИСТОРИИ_ПОЛЯ))
        поля, рамка = self.окно.layout().contentsMargins(), self.окно.contentsMargins()
        внутри = ширина - поля.left() - поля.right() - рамка.left() - рамка.right()
        self.прокрутка.setFixedHeight(0)                  # сколько просит всё, кроме списка
        остальное = self.окно.layout().totalHeightForWidth(ширина)
        предел = max(200, self.height() - 2 * ОКНО_ИСТОРИИ_ПОЛЯ - остальное)
        нужно = max(0, self.список.layout().totalHeightForWidth(внутри))
        длинный = нужно > предел
        if длинный:                                       # место под полосу прокрутки
            внутри -= ПОЛОСА_ПРОКРУТКИ
            нужно = max(0, self.список.layout().totalHeightForWidth(внутри))
        self.прокрутка.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn if длинный
                                                  else Qt.ScrollBarAlwaysOff)
        self.список.setFixedSize(внутри, нужно)
        self.прокрутка.setFixedHeight(min(нужно, предел))
        self.окно.setFixedSize(ширина, остальное + min(нужно, предел))
        self._поставить()

    def _поставить(self):
        """Окно по центру; пока оно появляется — чуть ниже своего места."""
        сдвиг = round((1.0 - self._проявлено) * 18)
        self.окно.move((self.width() - self.окно.width()) // 2,
                       (self.height() - self.окно.height()) // 2 + сдвиг)

    def _шаг_появления(self, v):
        self._проявлено = float(v)
        self._поставить()
        self.update()

    def paintEvent(self, e):                                     # noqa: N802 — имя от Qt
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        k = self._проявлено
        p.fillRect(self.rect(), QColor(11, 27, 51, int(132 * k)))
        # Тень окна — несколько расходящихся полупрозрачных контуров. Эффект тени Qt здесь
        # не годится: экран живёт в сцене, и эффект перерисовывал бы всё окно на каждый
        # блик кнопки.
        место = QRectF(self.окно.geometry())
        p.setPen(Qt.NoPen)
        for шаг in range(1, 10):
            p.setBrush(QColor(11, 27, 51, int(7 * k)))
            p.drawRoundedRect(место.adjusted(-шаг * 2.2, 8 - шаг * 1.2, шаг * 2.2, 8 + шаг * 2.6),
                              28 + шаг * 2.2, 28 + шаг * 2.2)

    # ---------- открыть и закрыть ----------
    def открыть(self):
        if not self.isHidden():
            self.разложить()
            return
        экран = self.parentWidget()
        self._фокус_был = экран.focusWidget() if экран is not None else None
        self._открыто_в = time.monotonic()
        self._проявлено = 0.0
        self.show()
        self.raise_()
        self.разложить()                 # после show: стили уже приложены, размеры настоящие
        self.setFocus(Qt.OtherFocusReason)
        self._появление.start()

    def _нажали_закрыть(self):
        if time.monotonic() - self._открыто_в < ПАУЗА_ЗАКРЫТИЯ_С:
            return
        self.закрыть()

    def _нажали_вернулся(self):
        """Клиент вернулся: окно закрыто как прочитанное, а сделка продолжает старую."""
        if time.monotonic() - self._открыто_в < ПАУЗА_ЗАКРЫТИЯ_С or not self.продолжаемая:
            return
        номер = int(self.продолжаемая["сделка"])
        self.закрыть()
        self.продолжить.emit(номер)

    def закрыть(self):
        """Сотрудник прочитал и закрыл."""
        if self.убрать():
            self.закрыли.emit()

    def убрать(self) -> bool:
        """Спрятать без «прочитано»: сделку отменили или записей больше нет. → было ли открыто."""
        if self.isHidden():
            return False
        self._появление.stop()
        self._проявлено = 1.0
        self.hide()
        было, self._фокус_был = self._фокус_был, None
        try:
            if было is not None and было.isVisible():
                было.setFocus(Qt.OtherFocusReason)       # курсор — в то поле, где стоял
        except RuntimeError:                              # поля уже нет — и не надо
            pass
        return True

    # Пока окно открыто, до экрана под ним не доходит ничего: ни нажатия, ни клавиши. И
    # клавишами оно не закрывается: окно встаёт, пока сотрудник печатает имя клиента, и
    # пробел или Enter закрыли бы его раньше, чем он его увидит.
    def keyPressEvent(self, e):                                  # noqa: N802
        e.accept()

    def focusNextPrevChild(self, вперёд):                        # noqa: N802
        return True

    def mousePressEvent(self, e):                                # noqa: N802
        e.accept()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        e.accept()

    def mouseDoubleClickEvent(self, e):                          # noqa: N802
        e.accept()

    def wheelEvent(self, e):                                     # noqa: N802
        e.accept()


class WorkScreen(Screen):
    """Всё, что делает сотрудник после анкеты."""

    отправить = Signal(dict)
    исход = Signal(dict)                # «подумает» / «не сдаёт»: данные сделки + решение клиента
    продолжить_сделку = Signal(dict)    # клиент вернулся: сделка из истории, которую продолжаем
    печать = Signal()
    заново = Signal()
    пропустить_apple = Signal()
    сверка_деталей = Signal(dict)         # ответ сотрудника по детали с экрана телефона
    новый_код = Signal()
    новый_тест = Signal()                 # другой одноразовый код для теста на телефоне
    перепроверить = Signal()              # прочитать телефон заново, не брать прошлую проверку
    починить_связь = Signal()             # телефон не виден — перезапустить службу Apple
    напомнить = Signal()                  # бот ждёт фото и видео, а сотрудник потерял запрос
    проверки_руками = Signal()            # отметку руками поменяли — пересчитать состояние
    цвет_выбрали = Signal(str)            # база IMEI цвета не дала — сотрудник выбрал кнопкой
    объём_выбрали = Signal(int)           # запечатанный: база IMEI объёма не дала — взят с коробки
    ручная_оценка = Signal()              # закрыть обязательное нечем — отдать оценку человеку

    def __init__(self, point=""):
        super().__init__(gray=True)
        self.setStyleSheet(QSS_DEAL)
        self.rep, self.готово, self.отправлено = {}, False, False
        # сотрудник нажал «Оценит человек»: обязательное закрыть нечем, и сделка идёт на
        # ручную оценку вместо автоцены. Без этого выхода экран упирался в тупик.
        self.отдать_человеку = False
        # результат теста на телефоне клиента: пока его нет, сделку отправить нельзя
        self.тест, self.тест_пропущен = {}, ""
        # ручные проверки сотрудника: отмечаются здесь, на экране, и едут в сделку посылкой
        self.ручная = {}
        # что дошло до бота: фото, видео, отметки диагностики. Пустой словарь — ещё не
        # спрашивали; {"известно": False} — спросили, но сервер не смог посмотреть
        self.медиа_состояние = {}
        # к кому привязана сделка (имя из бота); None — привязки нет, медиа идут по-старому
        self.привязка = None
        # автооценка от бота: {} — не спрашивали, {"считаем": True}, {"цена": …, "почему": …}
        self.цена = {}
        self.root.setContentsMargins(48, 26, 48, 28)
        self.root.setSpacing(0)

        шапка = QHBoxLayout()
        шапка.setSpacing(16)
        шапка.addWidget(logo_label(42))
        self.аппарат = label("Подключите телефон кабелем", font_=font(FONT_HEAD, 26, W.DemiBold))
        # состояние, выбранное сотрудником до диагностики — кнопка Оценки; проверка может его
        # изменить, и тогда здесь же видно, на что и почему
        self.состояние = _плашка("", C["tint"], C["brand"])
        self.состояние.setWordWrap(True)
        self.состояние.hide()
        self.точка = label(point_text(point), font_=font(FONT_TEXT, 17, W.Medium), color=C["muted"])
        # Угол экрана: история этого телефона. Плашка в шапке, список — поверх экрана.
        self.история = {}
        self.история_плашка = ПлашкаИстории()
        self.история_плашка.нажали.connect(self.история_переключить)
        self.история_панель = ПанельИстории(self)
        self.история_панель.hide()
        # И она же окном по центру: открывается сама, когда записи нашлись, и ждёт, пока
        # её закроют. `история_прочитана` — какие записи сотрудник уже закрыл в этой сделке.
        self.история_прочитана = None
        self.история_окно = ОкноИстории(self)
        self.история_окно.hide()
        self.история_окно.закрыли.connect(self._историю_прочли)
        self.история_окно.продолжить.connect(self._продолжаем)
        # Клиент вернулся: запись сделки из истории, в которую едут фото, видео и выкуп.
        # None — обычная сделка.
        self.продолжаем = None
        # Модель и память — крупно, это и есть «какой телефон». iOS и IMEI нужны для сверки,
        # а не для чтения с двух метров, поэтому они мелкой строкой ниже.
        self.аппарат_подробно = label("", font_=font(FONT_TEXT, 16, W.Medium), color=C["muted"])
        имя_аппарата = QVBoxLayout()
        имя_аппарата.setSpacing(0)
        имя_аппарата.addWidget(self.аппарат)
        имя_аппарата.addWidget(self.аппарат_подробно)
        шапка.addLayout(имя_аппарата, 2)
        шапка.addWidget(self.состояние, 3)
        шапка.addWidget(self.история_плашка)
        шапка.addWidget(self.точка)
        self.root.addLayout(шапка)
        self.root.addSpacing(12)

        # Шаги сделки: карта и навигация одной строкой
        self.степпер = Stepper(ШАГИ_СДЕЛКИ)
        self.степпер.выбран.connect(self._к_шагу)
        self.root.addWidget(self.степпер)
        self.root.addSpacing(6)

        # Второстепенные факты проверки: взята прошлая, Apple подтвердила, отчёт о панике
        self.плашки = QHBoxLayout()
        self.плашки.setSpacing(10)
        self.плашки.addStretch(1)
        self.root.addLayout(self.плашки)
        self.root.addSpacing(10)

        тело = QHBoxLayout()
        тело.setSpacing(20)
        тело.addWidget(self._проверка(), 52)
        тело.addWidget(self._справа(), 84)
        тело.addWidget(self._сделка(), 46)
        self.root.addLayout(тело, 1)
        self.root.addSpacing(16)

        низ = QHBoxLayout()
        низ.setSpacing(16)
        # «Отменить» живёт, пока телефон не прочитан. Прочитанный телефон — сделанная
        # диагностика: бросить её нельзя, дальше только ответ на вопрос внизу.
        self.b_отмена = _кнопка("Отменить", "ghost")
        self.b_отмена.clicked.connect(self.заново.emit)
        # Что мешает — здесь же, между кнопками: рядом с той, которой не нажать
        self.ошибка = label("", wrap=True, font_=font(FONT_TEXT, 18, W.Medium), color=C["badtext"])
        self.ошибка.setAlignment(Qt.AlignCenter)
        self.b_печать = _кнопка("Печать сертификата", "ghost")
        self.b_печать.clicked.connect(self.печать.emit)
        # Один вопрос и три ответа. Главная — «Сдаёт телефон»; две другие спокойного вида:
        # клиент стоит у экрана, и кнопка, которой закрывают сделку, главной выглядеть не должна.
        self.вопрос = label(ВОПРОС, font_=font(FONT_TEXT, 21, W.Bold), color=C["brand"])
        self.b_не_сдаёт = _кнопка(НЕ_СДАЁТ, "ghost")
        self.b_не_сдаёт.clicked.connect(self._не_сдаёт)
        self.b_подумает = _кнопка(ПОДУМАЕТ, "ghost")
        self.b_подумает.clicked.connect(self._подумает)
        self.b_отправить = _кнопка(ОТПРАВИТЬ)
        self.b_отправить.clicked.connect(self._отправить)
        низ.addWidget(self.b_отмена)
        низ.addWidget(self.ошибка, 1)
        низ.addWidget(self.b_печать)
        низ.addWidget(self.вопрос)
        низ.addWidget(self.b_не_сдаёт)
        низ.addWidget(self.b_подумает)
        низ.addWidget(self.b_отправить)
        self.root.addLayout(низ)
        self.начать()

    # ---------- колонки ----------
    def _проверка(self):
        """Слева — телефон: пока читается, шаги проверки; прочитан — кольцо, вердикт, детали."""
        рамка, внутри = _карточка("ТЕЛЕФОН")
        self.стопка = QStackedWidget()
        шаги = QWidget()
        сл = QVBoxLayout(шаги)
        сл.setContentsMargins(0, 0, 0, 0)
        сл.setSpacing(4)
        self.шаги = {}
        for ключ, имя in STEPS:
            r = StepRow(имя)
            self.шаги[ключ] = r
            сл.addWidget(r)
        self.подсказка = label("Не отключайте кабель. Обычно это занимает около минуты.", "muted", wrap=True)
        сл.addSpacing(8)
        сл.addWidget(self.подсказка)
        сл.addStretch(1)
        # Телефон подключён, а программа его не видит — сотрудник чинит связь сам, одной кнопкой,
        # не уходя со сделки. Показывает её приложение (только на Windows: служба Apple там).
        self.b_связь = _кнопка(ПОЧИНИТЬ_СВЯЗЬ, "small")
        self.b_связь.clicked.connect(self.починить_связь.emit)
        self.b_связь.hide()
        сл.addWidget(self.b_связь, 0, Qt.AlignLeft)

        итог = QWidget()
        ил = QVBoxLayout(итог)
        ил.setContentsMargins(0, 0, 0, 0)
        ил.setSpacing(0)
        верх = QHBoxLayout()
        верх.setSpacing(20)
        self.кольцо = Ring(136)
        слова = QVBoxLayout()
        слова.setSpacing(4)
        слова.addStretch(1)
        слова.addWidget(kicker("БАТАРЕЯ", 13, 2.0))
        self.вердикт_подпись = label("", wrap=True, font_=font(FONT_TEXT, 18, W.Medium), color=C["body"])
        слова.addWidget(self.вердикт_подпись)
        слова.addStretch(1)
        верх.addWidget(self.кольцо, 0, Qt.AlignVCenter)
        верх.addLayout(слова, 1)
        ил.addLayout(верх)
        ил.addSpacing(16)
        self.итоги = QGridLayout()
        self.итоги.setHorizontalSpacing(14)
        self.итоги.setVerticalSpacing(3)
        self.итоги.setColumnStretch(0, 1)
        ил.addLayout(self.итоги)
        ил.addStretch(1)
        # Проверку могли взять готовой, прошлую (этот же телефон приносили час назад). Словами
        # об этом говорит плашка над карточкой, а выход рядом: кнопка читает телефон заново.
        self.b_перепроверить = _кнопка("Проверить телефон заново", "small")
        self.b_перепроверить.clicked.connect(self.перепроверить.emit)
        self.b_перепроверить.hide()
        ил.addSpacing(8)
        ил.addWidget(self.b_перепроверить, 0, Qt.AlignLeft)
        self.стопка.addWidget(шаги)
        self.стопка.addWidget(итог)
        внутри.addWidget(self.стопка, 1)
        return рамка

    def _сделка(self):
        """Справа — клиент и комплект. Имя и телефон пришли с анкеты; здесь их можно поправить."""
        рамка, внутри = _карточка("КЛИЕНТ")
        self.имя = QLineEdit()
        self.имя.setPlaceholderText("Имя клиента")
        self.телефон = QLineEdit()
        self.телефон.setPlaceholderText("+7 7XX XXX XX XX")
        for поле in (self.имя, self.телефон):
            поле.textChanged.connect(self._проверить)
            внутри.addWidget(поле)

        внутри.addSpacing(8)
        внутри.addWidget(kicker("КОМПЛЕКТ", 14, 2.4, C["brand"]))
        ряд = QHBoxLayout()
        ряд.setSpacing(22)
        self.коробка = QCheckBox("Коробка")
        self.шнур = QCheckBox("Шнур")
        # Тип SIM не выбирают: вопрос один — есть ли SIM-лоток. Лотка нет — в Оценке это
        # строка прайса «(Esim)», другая цена.
        self.лоток = QCheckBox("SIM-лоток")
        self.лоток.setChecked(True)
        ряд.addWidget(self.коробка)
        ряд.addWidget(self.шнур)
        ряд.addWidget(self.лоток)
        ряд.addStretch(1)
        внутри.addLayout(ряд)
        # Про лоток кассе спрашивать не надо: его видно по кабелю (SIMTrayStatus, профиль
        # eSIM, второй IMEI). Подпись появляется, только когда по кабелю не вышло и отметить
        # должен сотрудник; когда определилось само — молчим, галочка и так стоит как надо.
        self.sim_подпись = label("", wrap=True, font_=font(FONT_TEXT, 15), color=C["muted"])
        self.sim_подпись.hide()
        внутри.addWidget(self.sim_подпись)

        # Цвет касса берёт из базы IMEI. Блок появляется, только когда база цвета не дала:
        # тогда его выбирает сотрудник — кнопкой из словаря (pintel_core.colours), без ввода.
        self.цвет_нужен, self.цвет_выбран, self.цвет_кнопки, self.цвет_модель = False, None, {}, None
        self.цвет_блок = QWidget()
        self.цвет_блок.setStyleSheet(QSS_ЦВЕТА)
        цл = QVBoxLayout(self.цвет_блок)
        цл.setContentsMargins(0, 8, 0, 0)
        цл.setSpacing(8)
        цл.addWidget(kicker("ЦВЕТ", 14, 2.4, C["brand"]))
        self.цвет_подпись = label("", wrap=True, font_=font(FONT_TEXT, 15), color=C["muted"])
        цл.addWidget(self.цвет_подпись)
        self.цвет_сетка = QGridLayout()
        self.цвет_сетка.setSpacing(8)
        цл.addLayout(self.цвет_сетка)
        self.цвет_блок.hide()
        внутри.addWidget(self.цвет_блок)

        # Объём памяти — только у запечатанного и только когда база IMEI его не назвала:
        # сотрудник берёт его с коробки кнопкой (ОБЪЁМЫ_С_КОРОБКИ). У аппарата на кабеле
        # объём читается с контроллера, и этого блока нет.
        self.объём_нужен, self.объём_выбран, self.объём_кнопки = False, None, {}
        self.объём_блок = QWidget()
        self.объём_блок.setStyleSheet(QSS_ЦВЕТА)
        ол = QVBoxLayout(self.объём_блок)
        ол.setContentsMargins(0, 8, 0, 0)
        ол.setSpacing(8)
        ол.addWidget(kicker("ОБЪЁМ ПАМЯТИ", 14, 2.4, C["brand"]))
        self.объём_подпись = label("", wrap=True, font_=font(FONT_TEXT, 15), color=C["muted"])
        ол.addWidget(self.объём_подпись)
        self.объём_сетка = QGridLayout()
        self.объём_сетка.setSpacing(8)
        for n, гб in enumerate(ОБЪЁМЫ_С_КОРОБКИ):
            b = QPushButton(объём_словами(гб))
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFont(font(FONT_TEXT, 15, W.DemiBold))
            b.clicked.connect(lambda _=False, гб=гб: self._объём_нажат(гб))
            self.объём_сетка.addWidget(b, n // 3, n % 3)
            self.объём_кнопки[гб] = b
        ол.addLayout(self.объём_сетка)
        self.объём_блок.hide()
        внутри.addWidget(self.объём_блок)

        внутри.addSpacing(8)
        внутри.addWidget(kicker("ЗАМЕТКА", 14, 2.4, C["brand"]))
        self.комментарий = QTextEdit()
        self.комментарий.setPlaceholderText("Сколы, состояние корпуса")
        внутри.addWidget(self.комментарий, 1)
        return рамка

    def _справа(self):
        """В центре — что нужно сделать прямо сейчас. Одна страница на шаг."""
        self.правая = QStackedWidget()
        self.правая.currentChanged.connect(lambda _=0: self._шаги_обновить())

        # --- шаг Apple: один раздел на телефоне
        apple, ал = _фокус("Откройте на телефоне «Об этом устройстве»")
        ал.addWidget(label("Apple сама скажет, что менялось.", "muted", wrap=True))
        ал.addSpacing(10)
        # Шаги нумерованы, и по ходу они отмечаются: телефон сам говорит журналом, что
        # раздел открыли. Без отметки сотрудник не знает, дошло ли его действие до кассы, и
        # делает всё заново — а раздел на втором заходе печатает кусок без вердикта.
        self.apple_шаги = []
        for i, t in enumerate(("Настройки → Основные", "Об этом устройстве",
                               "«Детали и обслуживание» — если она есть"), 1):
            строка = QHBoxLayout()
            строка.setSpacing(16)
            номер = label(str(i), font_=font(FONT_NUM, 22, W.Bold), color=C["cyan"])
            номер.setFixedWidth(26)
            строка.addWidget(номер)
            текст = label(t, wrap=True, font_=font(FONT_TEXT, 24, W.DemiBold))
            строка.addWidget(текст, 1)
            ал.addLayout(строка)
            self.apple_шаги.append((номер, текст))
        ал.addSpacing(8)
        self.apple_ход = label("", wrap=True, font_=font(FONT_TEXT, 20, W.Medium), color=C["cyan"])
        ал.addWidget(self.apple_ход)
        ал.addStretch(1)
        ал.addWidget(label("Строки может не быть: Apple показывает её, только если деталь меняли.",
                           "muted", wrap=True))
        b_пропуск = _кнопка("Сделает сотрудник", "small")
        b_пропуск.clicked.connect(self.пропустить_apple.emit)
        ал.addWidget(b_пропуск, 0, Qt.AlignLeft)

        # --- тест на телефоне клиента: QR слева, результат справа
        тест, тл = _фокус("Тест на телефоне клиента")
        self.тест_подсказка = label(ПОДСКАЗКА_ТЕСТА, "muted", wrap=True)
        тл.addWidget(self.тест_подсказка)
        тл.addSpacing(6)
        пара = QHBoxLayout()
        пара.setSpacing(34)
        код_теста = QVBoxLayout()
        код_теста.setSpacing(8)
        self.qr_тест = QrBlock(230)
        код_теста.addWidget(self.qr_тест, 0, Qt.AlignHCenter)
        self.тест_ссылка = label("", wrap=True, font_=font(FONT_TEXT, 15), color=C["muted"])
        self.тест_ссылка.setAlignment(Qt.AlignHCenter)
        код_теста.addWidget(self.тест_ссылка)
        код_теста.addStretch(1)
        пара.addLayout(код_теста, 5)
        результат = QVBoxLayout()
        результат.setSpacing(0)
        результат.addWidget(kicker("РЕЗУЛЬТАТ", 13, 2.0))
        результат.addSpacing(8)
        self.тест_список = QVBoxLayout()
        self.тест_список.setSpacing(5)
        результат.addLayout(self.тест_список)
        результат.addStretch(1)
        пара.addLayout(результат, 6)
        тл.addLayout(пара, 1)
        ряд_теста = QHBoxLayout()
        ряд_теста.setSpacing(10)
        # Пропустить тест нельзя: кнопку «Нет в нашей сети» владелец убрал. Страница теста
        # открывается с любого интернета, и без результата сделка не уходит.
        b_код = _кнопка("Другой код", "small")
        b_код.clicked.connect(self.новый_тест.emit)
        ряд_теста.addWidget(b_код)
        ряд_теста.addStretch(1)
        тл.addLayout(ряд_теста)

        # --- проверки руками: восемь плиток в две колонки
        ручная, рл = _фокус("Проверьте руками")
        рл.addWidget(label("Нажмите по плитке — «работает». Ещё раз — «не работает».",
                           "muted", wrap=True))
        рл.addSpacing(4)
        сетка = QGridLayout()
        сетка.setContentsMargins(0, 0, 0, 0)
        сетка.setHorizontalSpacing(12)
        сетка.setVerticalSpacing(10)
        self.пункты_ряды = {}
        for n, (ключ, имя, подробно) in enumerate(ocenka_media.ПУНКТЫ):
            r = ПунктРяд(ключ, имя, подробно)
            r.нажали.connect(self.отметить)
            self.пункты_ряды[ключ] = r
            сетка.addWidget(r, n // 2, n % 2)
        сетка.setColumnStretch(0, 1)
        сетка.setColumnStretch(1, 1)
        рл.addLayout(сетка, 1)
        self.ручная_итог = label("", wrap=True, font_=font(FONT_TEXT, 18, W.Bold))
        self.ручная_итог.setAlignment(Qt.AlignHCenter)
        рл.addWidget(self.ручная_итог)

        # --- автооценка: прайс подсказывает сотруднику в боте, касса показывает его сумму
        # До 13.11.2026 касса показывала цену из прайса крупно, как готовое предложение. Теперь
        # цена из прайса уходит подсказкой в бот — тому, кто оценивает, на его телефон; он
        # там же пишет, какую сумму показать клиенту. Касса всё это время говорит одно:
        # «Пожалуйста, подождите», — и потом показывает сумму сотрудника. Самой автоцены на
        # экране нет: на него смотрит и клиент.
        цена, цл = _фокус("Автооценка")
        цл.addStretch(2)
        self.цена_число = label("—", font_=font(FONT_NUM, 92, W.Bold))
        self.цена_число.setAlignment(Qt.AlignHCenter)
        цл.addWidget(self.цена_число)
        цл.addSpacing(4)
        self.цена_подпись = label("", wrap=True, font_=font(FONT_TEXT, 21, W.Medium),
                                  color=C["muted"])
        self.цена_подпись.setAlignment(Qt.AlignHCenter)
        цл.addWidget(self.цена_подпись)
        # Сотрудник не заметил вопрос бота — по кнопке бот напишет ему ещё раз.
        self.b_напомнить_сумму = _кнопка(НАПОМНИТЬ, "small")
        self.b_напомнить_сумму.clicked.connect(self.напомнить.emit)
        self.b_напомнить_сумму.hide()
        цл.addSpacing(10)
        цл.addWidget(self.b_напомнить_сумму, 0, Qt.AlignHCenter)
        # Единственная дорога назад к вопросам по деталям. Страница сверки стоит в этой же
        # стопке, но ни один шаг сверху на неё не ведёт: ответил сотрудник или нет, после неё
        # касса уходит вперёд и вернуться было нельзя. 27.11.2026 на точке это кончилось
        # тупиком — см. `_нарисовать_цену`.
        self.b_к_сверке = _кнопка("Ответить по деталям", "small")
        self.b_к_сверке.clicked.connect(self.к_сверке)
        self.b_к_сверке.hide()
        цл.addWidget(self.b_к_сверке, 0, Qt.AlignHCenter)
        # Выход из тупика. Обязательное закрыть бывает нечем: телефон не отдаёт величину
        # сколько ни перечитывай, раздела «Детали и обслуживание» у модели нет, база IMEI
        # молчит. До 08.12.2026 в этом месте не было никакой дороги вперёд: кнопка
        # «Отправить в Оценку» оставалась серой, сделки не возникало, и клиент уходил ни с
        # чем. Запрет на АВТОцену от этой кнопки не слабеет — она его и исполняет: цену по
        # неполной проверке называет человек, а в сделку уезжает список незакрытого.
        # Та же беда, что у «Ответить по деталям», но раньше по ходу: на карточке цены
        # сотрудник оказывался, когда тест или проверки руками ещё не отмечены. Теперь
        # касса сюда не уводит (`_стр_после_проверок`), но попасть можно и шагами сверху —
        # поэтому дорога назад есть и здесь, а не только мелкая строка «Осталось».
        self.b_к_осталось = _кнопка("Отметить проверки руками", "small")
        self.b_к_осталось.clicked.connect(self._уйти_к_незакрытому)
        self.b_к_осталось.hide()
        цл.addWidget(self.b_к_осталось, 0, Qt.AlignHCenter)
        self.b_ручная_оценка = _кнопка("Оценит человек", "small")
        self.b_ручная_оценка.clicked.connect(self.ручная_оценка.emit)
        self.b_ручная_оценка.hide()
        цл.addWidget(self.b_ручная_оценка, 0, Qt.AlignHCenter)
        self.напомнить_сумму_итог = label("", wrap=True, font_=font(FONT_TEXT, 16), color=C["muted"])
        self.напомнить_сумму_итог.setAlignment(Qt.AlignHCenter)
        self.напомнить_сумму_итог.hide()
        цл.addWidget(self.напомнить_сумму_итог)
        цл.addStretch(3)
        self.цена_дальше = label("", wrap=True, font_=font(FONT_TEXT, 20, W.Medium))
        цл.addWidget(self.цена_дальше)
        # «Пожалуйста, подождите…» с бегущими точками: видно, что программа жива
        self._точки, self._точек = QTimer(self), 0
        self._точки.setInterval(450)
        self._точки.timeout.connect(self._шаг_точек)

        # --- фото и видео: QR слева (только без привязки), что уже дошло до бота — справа
        медиа, мл = _фокус("Фото и видео — через бота")
        self.медиа = label(ПОДСКАЗКА_МЕДИА, "muted", wrap=True)
        мл.addWidget(self.медиа)
        мл.addSpacing(6)
        пара_м = QHBoxLayout()
        пара_м.setSpacing(34)
        # QR для медиа нужен только сделке без привязки. Привязанной бот пишет сам, и на
        # месте кода стоит то, что сотруднику делать: открыть бота.
        self.медиа_код = QWidget()
        код_медиа = QVBoxLayout(self.медиа_код)
        код_медиа.setContentsMargins(0, 0, 0, 0)
        код_медиа.setSpacing(6)
        self.qr = QrBlock(230)
        код_медиа.addWidget(self.qr, 0, Qt.AlignHCenter)
        self.код = label("—", font_=font(FONT_NUM, 34, W.Bold))
        self.код.setAlignment(Qt.AlignHCenter)
        код_медиа.addWidget(self.код)
        # Адреса бота под кодом нет: если QR не считался, сотрудник вводит боту сам код
        self.адрес_бота = ""
        код_медиа.addStretch(1)
        пара_м.addWidget(self.медиа_код, 5)
        self.медиа_бот = QWidget()
        бот_сл = QVBoxLayout(self.медиа_бот)
        бот_сл.setContentsMargins(0, 0, 0, 0)
        бот_сл.setSpacing(8)
        бот_сл.addWidget(kicker("НА ВАШЕМ ТЕЛЕФОНЕ", 13, 2.0))
        self.медиа_бот_заголовок = label("Откройте бота Оценки", wrap=True,
                                         font_=font(FONT_HEAD, 30, W.Bold))
        бот_сл.addWidget(self.медиа_бот_заголовок)
        self.медиа_бот_текст = label("", wrap=True, font_=font(FONT_TEXT, 20, W.Medium),
                                     color=C["body"])
        бот_сл.addWidget(self.медиа_бот_текст)
        # Сотрудник нажал в боте что-то другое, и запрос фото и видео уехал вверх по чату.
        # Сделка цела, но ему это неоткуда узнать: по кнопке бот пишет ему ещё раз.
        self.b_напомнить = _кнопка(НАПОМНИТЬ, "small")
        self.b_напомнить.clicked.connect(self.напомнить.emit)
        self.b_напомнить.hide()
        бот_сл.addSpacing(6)
        бот_сл.addWidget(self.b_напомнить, 0, Qt.AlignLeft)
        self.напомнить_итог = label("", wrap=True, font_=font(FONT_TEXT, 16), color=C["muted"])
        self.напомнить_итог.hide()
        бот_сл.addWidget(self.напомнить_итог)
        бот_сл.addStretch(1)
        пара_м.addWidget(self.медиа_бот, 5)
        self.медиа_бот.hide()
        дошло = QVBoxLayout()
        дошло.setSpacing(0)
        дошло.addWidget(kicker("ЧТО УЖЕ ДОШЛО", 13, 2.0))
        дошло.addSpacing(8)
        # Что уже дошло до бота — живьём. Касса спрашивает об этом сервер (он читает базу
        # Оценки), и пока фото, видео и отметки не собраны, «Отправить в Оценку» не
        # нажимается: иначе карточка уходит в группу без медиа, а отказ прилетает минутой
        # позже, когда телефон клиента уже в руках.
        self.медиа_список = QVBoxLayout()
        self.медиа_список.setSpacing(8)
        дошло.addLayout(self.медиа_список)
        дошло.addStretch(1)
        пара_м.addLayout(дошло, 6)
        мл.addLayout(пара_м, 1)
        ряд_медиа = QHBoxLayout()
        self.b_другой_код = _кнопка("Другой код", "small")
        self.b_другой_код.clicked.connect(self.новый_код.emit)
        ряд_медиа.addWidget(self.b_другой_код)
        ряд_медиа.addStretch(1)
        мл.addLayout(ряд_медиа)

        # --- отправлено
        готово, гл = _фокус("Сделка отправлена")
        self.готово_заголовок = гл.itemAt(0).widget()   # «Сделка закрыта» / «Ждём клиента»
        гл.addStretch(1)
        self.успех = Успех()
        гл.addWidget(self.успех, 0, Qt.AlignHCenter)
        гл.addSpacing(10)
        self.номер = label("—", font_=font(FONT_NUM, 52, W.Bold))
        self.номер.setAlignment(Qt.AlignHCenter)
        гл.addWidget(self.номер)
        self.итог_текст = label("", "muted", wrap=True)
        self.итог_текст.setAlignment(Qt.AlignHCenter)
        гл.addWidget(self.итог_текст)
        гл.addStretch(1)

        # --- сверка деталей с экраном телефона: вопрос по каждой детали без ответа
        сверка, сл = _фокус("Что написано на телефоне")
        self.сверка = СверкаДеталей(свой_заголовок=False)
        self.сверка.ответили.connect(self.сверка_деталей.emit)
        self.сверка.закончили.connect(self._сверка_закончена)
        сл.addWidget(self.сверка, 1)

        # --- не сдаёт: почему. Слова — такие, чтобы их мог видеть клиент. У «Не сошлись в
        # цене» есть поле «за сколько хотел»: прайсу это нужнее всего, а раньше сумму 232 раза
        # писали в «Свой ответ» бота просто числом. «Другое» — бот доспросит сотрудника в
        # личке своим списком (там есть и «Перекупщик» — на экран кассы ему нельзя).
        исход, ил = _фокус(ЗАГОЛОВОК_ПРИЧИНЫ)
        ил.addWidget(label("Выберите причину — сделка закроется с ней, касса освободится.",
                           "muted", wrap=True))
        ил.addSpacing(6)
        сетка_причин = QGridLayout()
        сетка_причин.setContentsMargins(0, 0, 0, 0)
        сетка_причин.setHorizontalSpacing(12)
        сетка_причин.setVerticalSpacing(10)
        self.причины = {}
        for n, (код, слова) in enumerate(ocenka_media.ПРИЧИНЫ_КАССЫ):
            b = _кнопка(слова, "ghost")
            b.clicked.connect(lambda _=False, к=код: self._причина_нажата(к))
            self.причины[код] = b
            сетка_причин.addWidget(b, n // 2, n % 2)
        сетка_причин.setColumnStretch(0, 1)
        сетка_причин.setColumnStretch(1, 1)
        ил.addLayout(сетка_причин)
        self.сумма_блок = QWidget()
        сб = QVBoxLayout(self.сумма_блок)
        сб.setContentsMargins(0, 14, 0, 0)
        сб.setSpacing(8)
        сб.addWidget(label("За сколько клиент хотел отдать телефон? Можно не указывать.",
                           wrap=True, font_=font(FONT_TEXT, 19, W.Medium)))
        ряд_суммы = QHBoxLayout()
        ряд_суммы.setSpacing(12)
        self.сумма_клиента = QLineEdit()
        self.сумма_клиента.setPlaceholderText("Сколько хотел клиент")
        self.сумма_клиента.setMaxLength(12)
        self.сумма_клиента.returnPressed.connect(self._сумма_готово)
        ряд_суммы.addWidget(self.сумма_клиента, 1)
        self.b_сумма_готово = _кнопка("Готово", "small")
        self.b_сумма_готово.clicked.connect(self._сумма_готово)
        ряд_суммы.addWidget(self.b_сумма_готово)
        сб.addLayout(ряд_суммы)
        self.сумма_блок.hide()
        ил.addWidget(self.сумма_блок)
        ил.addStretch(1)
        self.b_исход_назад = _кнопка("Назад", "small")
        self.b_исход_назад.clicked.connect(self._исход_назад)
        ил.addWidget(self.b_исход_назад, 0, Qt.AlignLeft)

        # --- Android: отладка по USB. Делает клиент на своём телефоне, по шагам с экрана
        андроид, анл = _фокус("Включите на телефоне «Отладка по USB»")
        анл.addWidget(label("Касса читает Android по кабелю. Эти шаги клиент делает сам на своём телефоне.",
                            "muted", wrap=True))
        анл.addSpacing(10)
        self.android_шаги = []
        for i in range(4):
            строка = QHBoxLayout()
            строка.setSpacing(16)
            номер = label(str(i + 1), font_=font(FONT_NUM, 22, W.Bold), color=C["cyan"])
            номер.setFixedWidth(26)
            текст = label("", wrap=True, font_=font(FONT_TEXT, 22, W.DemiBold))
            строка.addWidget(номер)
            строка.addWidget(текст, 1)
            анл.addLayout(строка)
            номер.hide()
            текст.hide()
            self.android_шаги.append((номер, текст))
        анл.addSpacing(8)
        self.android_ход = label("", wrap=True, font_=font(FONT_TEXT, 20, W.Medium), color=C["cyan"])
        анл.addWidget(self.android_ход)
        анл.addStretch(1)
        анл.addWidget(label("Samsung: переключатель отладки серый, пока включён Auto Blocker.",
                            "muted", wrap=True))

        for w in (apple, тест, ручная, цена, медиа, готово, сверка, исход, андроид):   # порядок — СТР_APPLE…СТР_ANDROID
            self.правая.addWidget(w)
        return self.правая

    # ---------- шаги сделки ----------
    def _к_шагу(self, шаг):
        """Нажали по шагу сверху — показываем его страницу.

        У шага «Проверка» своей страницы нет: проверка идёт в левой колонке. Но пока по
        деталям не отвечено, он ведёт на вопросы сверки — иначе к ним не вернуться вовсе."""
        if self.отправлено:
            return
        if шаг == 0:
            self.к_сверке()
            return
        if шаг in СТРАНИЦА_ШАГА:
            self.правая.setCurrentIndex(СТРАНИЦА_ШАГА[шаг])

    def _шаги_обновить(self):
        """Строка шагов: что сделано, что идёт, где мы сейчас."""
        if not hasattr(self, "степпер") or not hasattr(self, "правая"):
            return
        с = self.медиа_состояние or {}
        # «Автооценка» закрыта, когда бот ответил, почему цены нет, — или сотрудник назвал
        # в боте сумму клиенту. У сделки без привязки цены на кассе нет: её назовёт бот,
        # когда создаст сделку, — поэтому шаг зеленеет только после отправки. Зелёный без
        # цены был бы неправдой.
        цена_есть = bool(self.цена.get("готово")) if self.привязка is not None else False
        # «Оценит человек» — это тоже закрытый шаг автооценки: решение принято, цену
        # назовёт оценщик. Иначе шаг горел бы серым до конца сделки, и сотрудник видел бы
        # ровно то, на что жаловались с точек: «дошло до автооценки и там застряло».
        цена_есть = цена_есть or self.отдать_человеку
        # «Проверка» зеленеет, только когда закрыто и обязательное. Зелёная галочка над
        # непрочитанной сверкой деталей — неправда: по такой проверке касса сделку не
        # пустит, а сотрудник, глядя на три зелёных шага, ищет беду где угодно, кроме неё.
        проверка_готова = bool(self.готово) and not self.обязательное_не_прочитано()
        сделано = [проверка_готова, self._тест_закрыт(), ocenka_media.готова(self.ручная),
                   bool(цена_есть or self.отправлено),
                   bool(с.get("известно") and с.get("готово"))]
        текущий = ШАГ_СТРАНИЦЫ.get(self.правая.currentIndex(), 0)
        if self.отправлено and getattr(self, "без_выкупа", False):
            текущий = 3     # без выкупа фото и видео не будет: дальше автооценки не идём
        доступны = () if self.отправлено else tuple(СТРАНИЦА_ШАГА)
        if доступны and any(x.get("ключ") == "сверка_деталей"
                            for x in self.обязательное_не_прочитано()):
            доступны = (0,) + доступны          # назад к вопросам по деталям
        self.степпер.set(сделано, текущий, доступны=доступны,
                         идут=() if self.готово else (0,))

    # ---------- состояния ----------
    def начать(self):
        """Новая сделка: поля пустые, проверка с нуля."""
        self.rep, self.готово, self.отправлено = {}, False, False
        self.отдать_человеку = False
        self.тест, self.тест_пропущен = {}, ""
        self.ручная = {}
        self.медиа_состояние, self._подсказка = {}, ""
        self.цена = {}
        self.set_привязка(None)
        self.история = {}                              # угол чистый: это другой телефон
        self.история_панель.hide()
        self.история_прочитана = None
        self.история_окно.убрать()
        self.история_плашка.set(история_мод.словами({}), False)
        self._нарисовать_ручную()
        self._нарисовать_тест()
        self._нарисовать_медиа()
        self.имя.clear()
        self.телефон.clear()
        self.комментарий.clear()
        self.коробка.setChecked(False)
        self.шнур.setChecked(False)
        self.лоток.setChecked(True)
        self.sim_подпись.setText("")
        self.sim_подпись.hide()
        self.цвет_нужен, self.цвет_выбран = False, None
        self.цвет_блок.hide()
        self.объём_нужен, self.объём_выбран = False, None
        self.объём_блок.hide()
        self.b_напомнить.hide()
        self.b_напомнить.setEnabled(True)
        self.напомнить_итог.hide()
        self.аппарат.setText("Подключите телефон кабелем")
        self.аппарат_подробно.setText("")
        self.ошибка.setText("")
        self._нарисовать_повтор({})
        self.подсказка.setText("Не отключайте кабель. Обычно это занимает около минуты.")
        for r in self.шаги.values():
            r.set("wait", "")
        self.кольцо.set(None)
        self.вердикт_подпись.setText("")
        self.set_состояние("")
        self.режим(False)
        self.стопка.setCurrentIndex(0)
        self.правая.setCurrentIndex(СТР_ТЕСТ)
        self._очистить_итоги()
        self._нарисовать_цену()
        self.b_отправить.setText(ОТПРАВИТЬ)
        self.b_отмена.setText("Отменить")
        self.b_печать.setEnabled(False)
        self._занято, self._исход_откуда = False, СТР_ЦЕНА
        self.без_выкупа, self.концовка = False, ""
        self.продолжаем = None
        self.вопрос.setText(ВОПРОС)
        self.готово_заголовок.setText("Сделка отправлена")
        self.сумма_блок.hide()
        self.сумма_клиента.clear()
        self.имя.setFocus()
        self._проверить()

    def set_point(self, point):
        self.точка.setText(point_text(point))

    def set_клиент(self, имя, телефон):
        """Клиента записали на анкете, до кабеля; здесь поля остаются правимыми."""
        self.имя.setText(str(имя or ""))
        self.телефон.setText(str(телефон or ""))
        self._проверить()

    def set_состояние(self, текст, причина=""):
        """Плашка состояния: выбор сотрудника, а если проверка его изменила — новое состояние
        цветом внимания. Причину на экран не пишем: строка выходила длиннее самой плашки, а
        оценщику она и так уходит в карточку сделки."""
        if not текст:
            self.состояние.hide()
            return
        текст = без_значка(текст)
        if причина:
            self.состояние.setText(str(текст))
            self.состояние.setStyleSheet(f"background: {C['warnbg']}; color: {C['warntext']}; "
                                         "border-radius: 14px; padding: 6px 16px;")
        else:
            self.состояние.setText(str(текст))
            self.состояние.setStyleSheet(f"background: {C['tint']}; color: {C['brand']}; "
                                         "border-radius: 14px; padding: 6px 16px;")
        self.состояние.show()

    # ---------- история телефона ----------
    def set_история(self, данные):
        """Ответ сервера (или None, пока спрашиваем) → плашка в углу и список под ней."""
        self.история = данные
        вид = история_мод.словами(данные)
        if not вид["строки"]:
            self.история_панель.hide()
        self.история_плашка.set(вид, not self.история_панель.isHidden())
        self.история_панель.наполнить(вид)
        if not self.история_панель.isHidden():
            self._историю_положить()
        self._историю_окном(вид)

    def _историю_окном(self, вид):
        """Записи нашлись — они встают окном посреди экрана сами, и сделка ждёт, пока
        сотрудник его закроет. Плашку наверху это не меняет: по ней список смотрят снова.

        Одни и те же записи второй раз не выскакивают: телефон в одной сделке читают и
        дважды (переподключили кабель, «Проверить заново»), и история спрашивается каждый
        раз. Показываем снова, только если ответ стал другим."""
        if вид["ждём"]:
            return                                       # спрашиваем — что открыто, пусть стоит
        записи = tuple(вид["строки"])
        if not записи:
            self.история_окно.убрать()
            return
        if self.история_окно.isHidden() and (записи == self.история_прочитана or self.отправлено):
            return
        self.история_окно.наполнить(self.история, self.аппарат.text())
        self.история_окно.открыть()

    def _историю_прочли(self):
        self.история_прочитана = tuple(история_мод.словами(self.история)["строки"])

    def _продолжаем(self, номер):
        """«Клиент вернулся по сделке № …» в окне истории: дальше — только «Сдаёт телефон»,
        и посылка понесёт номер старой сделки."""
        сделка = next((о for о in история_мод.можно_продолжить(self.история)
                       if int(о.get("сделка") or 0) == int(номер)), None)
        if сделка is None or self.отправлено:
            return
        self.продолжаем = dict(сделка)
        self.вопрос.setText(f"Клиент вернулся по сделке № {номер}")
        self.ошибка.setText("")
        self._нарисовать_низ()
        self._проверить()
        self.продолжить_сделку.emit(dict(сделка))

    def история_переключить(self):
        """Нажали по плашке: список развернулся. Нажали снова — угол опять пустой."""
        вид = история_мод.словами(self.история)
        открыть = bool(вид["строки"]) and self.история_панель.isHidden()
        if открыть:
            self.история_панель.наполнить(вид)
            self._историю_положить()
            self.история_панель.show()
            self.история_панель.raise_()
        else:
            self.история_панель.hide()
        self.история_плашка.set(вид, открыть)

    def _историю_положить(self):
        """Панель — под плашкой, у правого края экрана."""
        ширина = min(820, max(420, int(self.width() * 0.42)))
        self.история_панель.setFixedSize(ширина, self.история_панель.высота_для(ширина))
        угол = self.история_плашка.mapTo(self, self.история_плашка.rect().bottomRight())
        self.история_панель.move(max(16, угол.x() - ширина), угол.y() + 10)

    def resizeEvent(self, e):                                    # noqa: N802 — имя от Qt
        super().resizeEvent(e)
        if not self.история_панель.isHidden():
            self._историю_положить()
        if not self.история_окно.isHidden():
            self.история_окно.разложить()

    СТРОКИ_КАБЕЛЯ = ("connect", "battery", "locks", "apple", "upload")

    def режим(self, запечатанный, имеи=()):
        """Запечатанный: кабеля нет, остаются шаги по базе IMEI и реестру; коробка и шнур
        на месте по определению. Обычный аппарат — все шаги."""
        for ключ, r in self.шаги.items():
            r.setVisible(not (запечатанный and ключ in self.СТРОКИ_КАБЕЛЯ))
        if запечатанный:
            self.аппарат.setText("Запечатанный · IMEI " + " · ".join(x for x in имеи if x))
            self.подсказка.setText("Кабель не нужен: проверяем IMEI с коробки по базе и реестру РФС.")
            self.шаги["passport"].set("run", "по базе IMEI")
            self.коробка.setChecked(True)
            self.шнур.setChecked(True)
            # Теста на телефоне у запечатанного быть не может — коробку не вскрывают. Это не
            # «всё в порядке», а записанный пропуск: автоцены у такой сделки нет в любом
            # случае, и оценщик видит причину словами.
            if not self.тест_пропущен:
                self.тест_пропущен = "запечатанный — коробку не вскрывали"
                self._нарисовать_тест()
            # и руками проверять нечего по той же причине: отметка записана, а не выдумана
            self.ручная = {ocenka_media.ЗАПЕЧАТАН: True}
            self._нарисовать_ручную()
            self.правая.setCurrentIndex(self._стр_после_проверок())
        else:
            self.шаги["connect"].set("run", "ждём «Доверять»")

    # Чего у Android не бывает: батареи не смотрим, данных Apple нет, базу IMEI пока не
    # спрашиваем, на сервер кассы слепка не шлём (отчёт лежит в out/ на точке).
    СТРОКИ_ANDROID_НЕТ = ("battery", "apple", "sickw", "upload")

    def режим_android(self):
        """Android по кабелю: свои шаги, справа — что сделать клиенту на телефоне."""
        for ключ, r in self.шаги.items():
            r.setVisible(ключ not in self.СТРОКИ_ANDROID_НЕТ)
        self.аппарат.setText("Android · подключите телефон кабелем")
        self.подсказка.setText("Клиент включает на телефоне «Отладка по USB» — шаги справа. "
                               "Старее Android 10 не принимаем.")
        self.шаги["connect"].set("run", "ждём телефон")
        self.правая.setCurrentIndex(СТР_ANDROID)

    def подсказка_android(self, шаги, состояние=""):
        """Шаги клиенту и строка состояния (что касса видит на кабеле сейчас)."""
        шаги = list(шаги or [])
        for i, (номер, текст) in enumerate(self.android_шаги):
            есть = i < len(шаги)
            номер.setVisible(есть)
            текст.setVisible(есть)
            if есть:
                текст.setText(str(шаги[i]))
        self.android_ход.setText(str(состояние or ""))
        if not self.готово and not self.отправлено:
            self.правая.setCurrentIndex(СТР_ANDROID)

    def set_step(self, key, state, text):
        if key in self.шаги:
            self.шаги[key].set(state, text)

    def set_trouble(self, text):
        self.подсказка.setText(text)

    def apple_раздел_открыт(self, открыт):
        """Телефон сказал журналом, что раздел открыли: отмечаем пройденные шаги.

        Это единственная обратная связь сотруднику о том, что его действие дошло. Пока её
        не было, он видел один и тот же текст и начинал сначала — а «Настройки» на втором
        заходе печатают короткий кусок без вердикта, и вердикта не было уже наверняка."""
        for i, (номер, текст) in enumerate(self.apple_шаги):
            пройден = открыт and i < 2
            номер.setText("✓" if пройден else str(i + 1))
            номер.setStyleSheet(f"color: {C['okdot'] if пройден else C['cyan']}")
            текст.setStyleSheet(f"color: {C['muted'] if пройден else C['ink']}")
        self.apple_ход.setText("Телефон открыл раздел — читаем. Не закрывайте его." if открыт else "")

    def show_prompt(self, on):
        """Шаг с разделом Apple занимает правую колонку, пока он нужен."""
        if self.отправлено:
            return
        if on:
            self.apple_раздел_открыт(False)
            self.правая.setCurrentIndex(СТР_APPLE)
            return
        # Apple своё сказала (или промолчала) — теперь по каждой несверенной детали
        # спрашиваем сотрудника: пока не ответит, дальше не идём.
        нужна = bool(self.rep) and self.сверка.нужна(self.rep)
        self.правая.setCurrentIndex(СТР_СВЕРКА if нужна else СТР_ТЕСТ)

    def показать_код(self, код, ссылка):
        self.код.setText(код or "—")
        self.адрес_бота = str(ссылка or "")
        self.qr.set(qr_pixmap(ссылка) if ссылка else None, "СКАНИРУЙТЕ", rise=False)

    # ---------- тест на телефоне клиента ----------
    def показать_тест(self, ссылка, почему=""):
        """QR на страницу теста. Пустая ссылка — сети нет, и это надо сказать словами.

        `почему` — что сказать вместо обычной подсказки: «готовим код», «порт занят» или
        «код откроется только с Wi-Fi точки», когда страницу отдаёт сама касса."""
        self.тест_ссылка.setText(str(ссылка or "").replace("http://", ""))
        self.qr_тест.set(qr_pixmap(ссылка) if ссылка else None, "СКАНИРУЙТЕ", rise=False)
        self.тест_подсказка.setText(
            почему or (ПОДСКАЗКА_ТЕСТА if ссылка else
                       "Касса не в сети — тест на телефоне не открыть. Проверьте интернет "
                       "на кассе и нажмите «Другой код»."))
        self._нарисовать_тест()

    def set_тест(self, res, пропущен=""):
        """Результат теста пришёл с телефона (или сотрудник отметил, что теста не будет)."""
        self.тест = dict(res or {})
        self.тест_пропущен = str(пропущен or "")
        self._нарисовать_тест()
        # Тест закончился — следующий шаг показываем сами: сотрудник не обязан догадываться,
        # что надо переключить карточку справа. Сначала ручные проверки (телефон ещё в
        # руках), и только когда они отмечены — фото и видео.
        if self._тест_закрыт() and not self.отправлено:
            self._увести(self._стр_после_проверок()
                         if ocenka_media.готова(self.ручная) else СТР_РУЧНАЯ)
        self._проверить()

    def _тест_закрыт(self) -> bool:
        return bool(self.тест_пропущен) or phonetest.готов(self.тест)

    def _нарисовать_тест(self):
        while self.тест_список.count():
            w = self.тест_список.takeAt(0).widget()
            if w:
                # setParent(None) обязателен: deleteLater откладывает удаление до
                # следующего круга цикла событий, и до тех пор старые строки остаются
                # детьми карточки — то есть лежат поверх новых, на своих прежних местах
                w.setParent(None)
                w.deleteLater()
        if self.тест_пропущен:
            self.тест_список.addWidget(label("Тест на телефоне пропущен: " + self.тест_пропущен,
                                             wrap=True, color=C["warntext"]))
            return
        for имя, ответ in phonetest.коротко(self.тест):
            значок, цвет, подпись = ВИД_ОТВЕТА.get(ответ, ВИД_ОТВЕТА[None])
            self.тест_список.addWidget(label(f"{значок}  {имя} — {подпись}", color=цвет,
                                             font_=font(FONT_TEXT, 20, W.Medium)))
        # Что телефон проверил сам (Android, внутри нашего приложения): провалы и «не смог»
        # по строке каждый, а всё, что в порядке, — одной строкой, иначе два десятка
        # зелёных строк вытолкнут с карточки то, ради чего на неё смотрят.
        авто = phonetest.коротко_авто(self.тест)
        if not авто:
            return
        self.тест_список.addWidget(label("Телефон проверил сам", "muted",
                                         font_=font(FONT_TEXT, 15, W.DemiBold)))
        в_порядке = []
        for ключ, имя, ответ in авто:
            if ответ == phonetest.ОК:
                в_порядке.append(имя)
                continue
            значок, цвет, подпись = ВИД_ОТВЕТА.get(ответ, ВИД_ОТВЕТА[None])
            подпись = "не смог проверить" if ответ == phonetest.ПРОПУСК else подпись
            как = phonetest.авто_как(self.тест, ключ)
            self.тест_список.addWidget(label(f"{значок}  {имя} — {подпись}" + (f" ({как})" if как else ""),
                                             color=цвет, wrap=True, font_=font(FONT_TEXT, 17, W.Medium)))
        if в_порядке:
            self.тест_список.addWidget(label(f"✓  в порядке ({len(в_порядке)}): " + ", ".join(в_порядке),
                                             color=C["ok"], wrap=True, font_=font(FONT_TEXT, 15)))

    # ---------- сверка деталей с экраном телефона ----------
    def сверить_детали(self, rep=None, ответы=None):
        """Показать вопросы по деталям, на которые ответа нет. Нечего спрашивать — молчим."""
        rep = rep if rep is not None else self.rep
        if not rep or not self.сверка.нужна(rep):
            if self.правая.currentIndex() == СТР_СВЕРКА:
                self.правая.setCurrentIndex(СТР_ТЕСТ)
            return False
        self.сверка.показать(rep, ответы)
        # Собрать вопросы мало — их надо ПОКАЗАТЬ. Сами они на передний план не выходили
        # никогда: решал это `show_prompt(False)`, а он приходит, когда кончился шаг Apple —
        # почти за минуту до готового отчёта (после Apple идут ещё база IMEI и РФС). Отчёта
        # в этот миг нет, `self.rep` пуст, и касса уводила карточку на тест; вопросы,
        # собранные минутой позже, так и оставались на невидимой странице. В режиме
        # обновления МойСклада отчёт кладут раньше — там сверка закрывалась.
        #
        # 30.11.2026 по базе: за четыре дня число проверок с ответами сотрудника день в день
        # совпадает с числом сеансов режима обновления («Озен Зиба» 29.11 — 52 и 52), а у
        # сделок ответов нет НИ ОДНОГО, ни на одной точке. Держало это всю сделку: пока
        # сверка открыта, касса не спрашивает у бота цену (сотруднику в бот ничего не
        # приходит) и не даёт отправить сделку.
        if not self.отправлено and self.сверка.осталось():
            self.правая.setCurrentIndex(СТР_СВЕРКА)
        return True

    def к_сверке(self):
        """Вернуться к вопросам по деталям — с шага «Проверка» или с карточки автооценки.

        Уже данные ответы сохраняем: `сверить_детали` собирает вопросы заново, и пустой
        список ответов стёр бы их. Возвращать на страницу, где отвечать уже не на что, тоже
        незачем — там нет ни одной кнопки, и это был бы новый тупик вместо прежнего.

        → увели ли экран к вопросам (по этому `_увести` решает, уводить ли дальше)."""
        if self.отправлено or not self.rep:
            return False
        if not self.сверка.спросить:
            self.сверить_детали(ответы=dict(self.сверка.ответы))
        if not self.сверка.осталось():
            return False
        self.правая.setCurrentIndex(СТР_СВЕРКА)
        return True

    def _сверка_закончена(self):
        """Ответили по всем деталям — дальше по ходу сделки.

        Куда именно, решает ход сделки, а не порядок страниц: пока сотрудник отвечал по
        деталям, тест на телефоне клиента успевал закончиться, и карточка теста с готовым
        «всё прошло» была для него ещё одним шагом в никуда."""
        if self.правая.currentIndex() == СТР_СВЕРКА:
            self.правая.setCurrentIndex(self._стр_после_проверок() if self._тест_закрыт()
                                        else СТР_ТЕСТ)
        self._проверить()

    def _увести(self, страница):
        """Перевести правую карточку на следующий шаг — но не поверх неотвеченных вопросов.

        27.11.2026 на точке: касса вывела вопросы по деталям, сотрудник ответил по первой —
        и карточка сменилась сама. Отчёт после каждого ответа пересобирается (от ответа
        зависит вердикт), а всякая перерисовка отчёта переводила экран на следующий шаг.
        Ответить больше чем на одну деталь было нельзя в принципе; то же делал и результат
        теста, пришедший с телефона клиента. Сверка оставалась незакрытой, а значит касса не
        спрашивала цену и не давала отправить сделку: сотрудник ждал сообщения, которого не
        будет. Уйти со сверки сам он по-прежнему может — шагами сверху: это его выбор, а не
        подножка."""
        if (not self.отправлено and self.правая.currentIndex() == СТР_СВЕРКА
                and self.сверка.осталось()):
            return
        self.правая.setCurrentIndex(страница)

    # ---------- ручные проверки ----------
    def отметить(self, ключ):
        """Нажали по пункту (или по «Запечатан»): ⬜ → ✅ → ❌ → ⬜.

        Когда отмечены все, сами переводим на фото и видео: это следующий шаг, и искать
        его на экране сотрудник не должен."""
        if self.отправлено:
            return
        было_готово = ocenka_media.готова(self.ручная)
        self.ручная = ocenka_media.переключить(self.ручная, ключ)
        self._нарисовать_ручную()
        if (not было_готово and ocenka_media.готова(self.ручная)
                and self.правая.currentIndex() == СТР_РУЧНАЯ):
            self.правая.setCurrentIndex(self._стр_после_проверок())
        self._проверить()
        # Отказ по пункту — это «Есть видимые дефекты», и плашка состояния обязана
        # измениться сразу, пока сотрудник смотрит на экран.
        self.проверки_руками.emit()

    def _нарисовать_ручную(self):
        d = ocenka_media.разобрать(self.ручная)
        запечатан = bool(d.get(ocenka_media.ЗАПЕЧАТАН))
        for ключ, ряд in self.пункты_ряды.items():
            ряд.set(None if запечатан else d.get(ключ))
            ряд.setEnabled(not запечатан)
        осталось = ocenka_media.не_отмечено(d)
        плох = [имя for _, имя in ocenka_media.плохие(d)]
        if запечатан:
            текст, цвет = "Коробку не вскрывали — проверять руками нечего", C["warntext"]
        elif осталось:
            # Перечислять, чего не хватает, не нужно: неотмеченные пункты и так видны
            # строкой выше — а длинный список отнимал у них высоту и наезжал на кнопки.
            текст, цвет = (f"Осталось отметить {len(осталось)} из {len(self.пункты_ряды)}",
                           C["warntext"])
        elif плох:
            текст, цвет = ("НЕ работает: " + ", ".join(плох)
                           + ". Сделку оценит человек — автоцены не будет.", C["badtext"])
        else:
            текст, цвет = "Все пункты отмечены — всё работает", C["ok"]
        self.ручная_итог.setText(текст)
        self.ручная_итог.setStyleSheet(f"color: {цвет}")
        # чек-лист отправки живёт на карточке медиа, и строка про проверки руками — в нём:
        # перерисовываем здесь, иначе он остаётся с прошлым числом отмеченных
        self._нарисовать_медиа()

    # ---------- фото и видео в боте ----------
    # ---------- привязка и автооценка ----------
    def set_привязка(self, имя):
        """К кому привязана сделка. None — привязки нет: медиа собираем по QR, как раньше,
        и цену касса не показывает (её назовёт бот после создания сделки)."""
        self.привязка = None if имя is None else str(имя or "").strip()
        привязана = self.привязка is not None
        if hasattr(self, "медиа_код"):
            self.медиа_код.setVisible(not привязана)
            self.медиа_бот.setVisible(привязана)
            self.b_другой_код.setVisible(not привязана)
            # привязанной сделке подсказка про код не нужна: что делать, сказано ниже
            self.медиа.setText("" if привязана else ПОДСКАЗКА_МЕДИА)
            self.медиа.setVisible(not привязана)
            self._нарисовать_медиа()
            self._нарисовать_цену()

    def _имя_с_точкой(self) -> str:
        """Имя сотрудника в конце фразы. Бот отдаёт его как «Данияр К.» — своя точка у
        имени уже есть, и вторая после неё читается опечаткой."""
        return (self.привязка or "").rstrip(". ") + "."

    def обязательное_не_прочитано(self) -> list:
        """Величины, без которых оценка — выдумка, и телефон их не отдал.
        Список и причины — `pintel_core/analysis/обязательное.py`.

        Считаем здесь, а не берём готовое из отчёта: цвет закрывает сотрудник кнопкой на
        этом же экране, и отчёт об этом не знает."""
        if not self.rep:
            return []
        from pintel_core.analysis import обязательное as обяз_mod
        закрыто = {"цвет"} if (self.цвет_выбран or not self.цвет_нужен) else set()
        # Сверку деталей сотрудник тоже закрывает на этом экране, и отчёт об этом знает не
        # всегда: вердикт пересобирается по слепку, а он есть не в каждом состоянии кассы.
        #
        # «Вопросов не осталось» засчитываем, только когда они вообще были собраны. Пустой
        # список вопросов — это «ещё не спрашивали», а не «ответили»: плашка «не прочитано»
        # рисуется в момент отчёта, на долю секунды раньше, чем блок сверки наполняется, и
        # без этой оговорки она про сверку молчала — сотрудник не видел главного запрета.
        if self.сверка.спросить and not self.сверка.осталось():
            закрыто.add("сверка_деталей")
        return [{"ключ": к, "что": н, "зачем": з}
                for к, н, з in обяз_mod.не_прочитано(self.rep, закрыто=закрыто)]

    def _обязательное_порознь(self):
        """Непрочитанное обязательное двумя списками: что должен отдать телефон и что
        закрывает сам сотрудник. → (кабель, руками).

        Совет у них разный, а был один — «перечитайте телефон». Цвет и сверку деталей
        перечитывание не закрывает НИКОГДА: цвет берётся не из кабеля, а сверка — это
        вопросы человеку. Сотрудник читал телефон второй и третий раз, и ничего не
        менялось."""
        from pintel_core.analysis import обязательное as обяз_mod
        нет = self.обязательное_не_прочитано()
        return ([x for x in нет if x.get("ключ") not in обяз_mod.НЕ_ИЗ_КАБЕЛЯ],
                [x for x in нет if x.get("ключ") in обяз_mod.НЕ_ИЗ_КАБЕЛЯ])

    def проверки_закрыты(self) -> bool:
        """Кабель, тест на телефоне и проверки руками — всё, от чего зависит цена."""
        return bool(self.готово and not self.обязательное_не_прочитано() and self._объём_есть()
                    and self._тест_закрыт() and ocenka_media.готова(self.ручная))

    def _стр_после_проверок(self) -> int:
        """Куда вести после проверок: привязанную сделку — к цене, без привязки — к QR.

        Автоцены уже не будет — ведём прямо к фото и видео: показывать нечего, оценку
        назначит человек (владелец, 02.12.2026).

        Сначала — то, на что ещё не ответили. 08.12.2026 на Озен Зибе так встали два
        аппарата подряд: сотрудница отвечала по деталям, пока шёл тест на телефоне; тест
        заканчивался первым, а ответ по деталям уводил карточку СЮДА — на цену. Цены при
        неотмеченных проверках руками не бывает (`проверки_закрыты`), и посреди экрана
        стоял прочерк с мелкой строкой «Осталось: проверки руками». Сотрудница ждала
        сообщения от бота, которого не будет: один аппарат она перечитала заново, второй
        закрыла без выкупа. Цена — последний шаг, и вести к ней раньше времени нельзя."""
        if not self._тест_закрыт():
            return СТР_ТЕСТ
        if not ocenka_media.готова(self.ручная):
            return СТР_РУЧНАЯ
        if self.привязка is None or self._автоцены_не_будет() or self.отдать_человеку:
            return СТР_МЕДИА
        return СТР_ЦЕНА

    def _стр_незакрытого(self):
        """Страница с незакрытым шагом — тест или проверки руками. Всё закрыто — None."""
        if not self._тест_закрыт():
            return СТР_ТЕСТ
        if not ocenka_media.готова(self.ручная):
            return СТР_РУЧНАЯ
        return None

    def _уйти_к_незакрытому(self):
        """Кнопка с карточки цены: перейти туда, где ещё не ответили."""
        стр = self._стр_незакрытого()
        if стр is not None and not self.отправлено:
            self.правая.setCurrentIndex(стр)

    def _автоцены_не_будет(self) -> bool:
        """Бот ответил, и цены нет: ни автоцены, ни суммы от сотрудника.

        Пока бот не ответил (`готово` не стоит) — это не «нет цены», а «ещё считаем»:
        уводить рано. Непрочитанное обязательное сюда тоже не попадает — там касса цену не
        спрашивает вовсе, и на этом экране сотруднику сказано, что именно закрыть."""
        return bool(self.цена.get("готово")) and not (self.цена.get("цена")
                                                      or self.цена.get("сумма"))

    def отдали_человеку(self) -> list:
        """Сотрудник нажал «Оценит человек». → что осталось незакрытым (пусто — нажали зря).

        Дальше сделка собирается как обычная, но автоцены у неё не будет: касса её не
        спрашивает (обязательное не закрыто), а бот по списку незакрытого поставит статус
        «Ожидает оценку» и позовёт администратора. Список возвращаем наружу — его пишут
        в журнал точки и в нашу оценку на сервере, иначе потом не узнать, что человек
        оценивал вслепую и почему."""
        нет = self.обязательное_не_прочитано()
        if self.отправлено or not any(x.get("ключ") != "цвет" for x in нет):
            return []                            # цвет закрывается кнопкой, а не этим
        self.отдать_человеку = True
        self._нарисовать_цену()
        self._шаги_обновить()
        self._проверить()
        return нет

    def set_цена(self, цена):
        """Что бот ответил о цене.

        {} — ещё не спрашивали; {"считаем": True} — ждём ответа бота;
        {"ждём_сумму": True, "цена": 185000} — бот посчитал и спросил сотрудника, какую сумму
        показать клиенту (в `беда` — почему он не смог ему написать);
        {"готово": True, "цена": 185000, "сумма": 170000} — сотрудник назвал сумму;
        {"готово": True, "цена": None, "почему": …} — автоцены нет, оценит человек;
        {"готово": True, "цена": 185000} без суммы — бот прежней версии: он сумму не
        спрашивает, показываем цену из прайса, как раньше."""
        было = self.цена
        self.цена = dict(цена or {})
        self._нарисовать_цену()
        # Автоцены нет — на этом окне держать сотрудника нечем: цену назначит оценщик, а
        # сделку ещё надо собрать. Уводим сразу к фото и видео, и только в тот момент,
        # когда ответ бота пришёл, — иначе касса выдёргивала бы сотрудника со страницы
        # цены, открытой им самим шагами сверху.
        if (not self.отправлено and not было.get("готово") and self._автоцены_не_будет()
                and self.правая.currentIndex() == СТР_ЦЕНА):
            self._увести(СТР_МЕДИА)
        self._проверить()

    def _автоцена(self):
        """Цена из прайса, которую назвал бот. None — её нет или бот ещё не ответил."""
        цена = self.цена.get("цена") if (self.цена.get("готово") or self.цена.get("ждём_сумму")) else None
        return int(цена) if цена else None

    def сумма_клиенту(self):
        """Сумма, которую сотрудник назвал в боте и которую показываем клиенту. → число/None."""
        сумма = self.цена.get("сумма") if self.цена.get("готово") else None
        return int(сумма) if сумма else None

    def _ждём_цену(self) -> bool:
        """Бот считает цену или сотрудник ещё не назвал сумму — экран просит подождать."""
        return bool(self.цена.get("считаем") or self.цена.get("ждём_сумму"))

    def _шаг_точек(self):
        self._точек = (self._точек + 1) % 4
        if self._ждём_цену() and self.цена_число.text().startswith(ПОДОЖДИТЕ):
            self.цена_число.setText(ПОДОЖДИТЕ + "." * self._точек)

    def _чего_ждём_для_цены(self) -> str:
        """Чего не хватает для цены — делом, а не ожиданием.

        20.11.2026 на точке: клиент нажал «Не доверять», потом отвалилась служба Apple.
        Слева было написано, что делать, а посреди экрана висело «Появится, когда
        закончатся проверка, тест и проверки руками» — и сотрудник прочитал это как
        зависание. Теперь посередине стоит ближайшее действие, а не ожидание."""
        if not self.готово:
            # кабель ещё не дочитал: что именно случилось и что делать, знает подсказка
            # под шагами — её и повторяем, чтобы это было видно в середине экрана
            return (self.подсказка.text().strip()
                    or "Подключите телефон кабелем — проверка начнётся сама.")
        if not self._тест_закрыт():
            return ("Сначала тест на телефоне клиента — кнопка ниже. "
                    "Цена появится, когда проверки закончатся.")
        if not self._объём_есть():
            return ("База IMEI объём памяти не назвала — выберите его с коробки, кнопки "
                    "слева. Без объёма сделку не собрать.")
        if not ocenka_media.готова(self.ручная):
            осталось = ocenka_media.не_отмечено(self.ручная)
            что = ((": " + ", ".join(str(x) for x in осталось[:3])
                    + ("…" if len(осталось) > 3 else "")) if осталось else "")
            return (f"Отметьте проверки руками{что} — кнопка ниже. "
                    "Цены до них не бывает.")
        return ""

    def _нарисовать_цену(self):
        if not hasattr(self, "цена_число"):
            return
        # внизу страницы — только к кому привязана сделка; имя не склоняем, пишем отдельно
        дальше = f"Сделка привязана к: {self._имя_с_точкой()}" if self.привязка else ""
        ждём, напомнить, к_сверке, человеку = False, False, False, False
        осталось = None
        if self.привязка is None:
            число, цвет = "—", C["ghost"]
            подпись = "Сделка не привязана к сотруднику — цену назовёт бот после отправки."
            дальше = "Пришлите боту фото и видео по коду на следующем шаге, затем отправьте оценку."
        elif self.обязательное_не_прочитано():
            # 27.11.2026 на точке: сделка привязана, телефон прочитан, тест пройден — а
            # сверка деталей осталась без ответа. Цену касса не спрашивает (обязательное не
            # закрыто), бот сотруднику ничего не пишет, а посреди экрана стояло «Перечитайте
            # телефон» — совет, который этого не закроет. Сотрудник ждал сообщения, которого
            # не будет. Теперь здесь сказано, что именно осталось и где это закрыть.
            нет = self.обязательное_не_прочитано()
            кабель, руками = self._обязательное_порознь()
            к_сверке = any(x.get("ключ") == "сверка_деталей" for x in руками)
            число, цвет = "—", C["ghost"]
            куски = []
            if кабель:
                куски.append("телефон не отдал " + ", ".join(str(x.get("что")) for x in кабель)
                             + " — перечитайте его кнопкой слева")
            # Про каждую свою величину говорим, ЧТО сделать и ГДЕ: «не прочитано: цвет» —
            # это название беды, а не действие, и сотрудник с ним опять ждёт.
            for x in руками:
                if x.get("ключ") == "сверка_деталей":
                    куски.append("ответьте по деталям с экрана телефона — кнопка ниже")
                elif x.get("ключ") == "цвет":
                    куски.append("выберите цвет телефона — кнопки слева")
                else:
                    куски.append("закройте на кассе: " + str(x.get("что")))
            if self.отдать_человеку:
                # Сотрудник уже сказал, что закрыть это нечем: больше не требуем, а
                # объясняем, что будет дальше. Сделка уйдёт оценщику со списком незакрытого.
                число, цвет = "Оценит человек", C["warntext"]
                подпись = ("Автоцены не будет: " + "; ".join(str(x.get("что")) for x in нет)
                           + ". Цену назовёт оценщик — заполните клиента и отправьте сделку.")
            else:
                # Цвет сотрудник закрывает кнопками ВСЕГДА — в тупик он завести не может, и
                # кнопка «Оценит человек» была бы для него не выходом, а обходом.
                человеку = any(x.get("ключ") != "цвет" for x in нет)
                подпись = ("Цены не будет: " + "; ".join(куски)
                           + (". Если закрыть нечем — нажмите «Оценит человек»." if человеку
                              else "."))
        elif not self.проверки_закрыты():
            число, цвет = "—", C["ghost"]
            подпись = self._чего_ждём_для_цены()
            осталось = self._стр_незакрытого()
        elif self.цена.get("готово") and self.сумма_клиенту():
            число, цвет = деньги(self.сумма_клиенту()), C["ok"]
            подпись = ""                               # сумма говорит сама за себя
        elif self.цена.get("готово") and self.цена.get("цена"):
            число, цвет = деньги(self.цена["цена"]), C["ok"]     # бот прежней версии
            подпись = ""
        elif self.цена.get("готово"):
            число, цвет = "Оценит человек", C["warntext"]
            подпись = ("Автоцены нет: " + str(self.цена.get("почему") or "причина не названа")
                       + ". Сделка уйдёт оценщику.")
        elif self.цена.get("ждём_сумму"):
            число, цвет, ждём, напомнить = ПОДОЖДИТЕ, C["muted"], True, True
            подпись = str(self.цена.get("беда") or "")          # бот не смог написать сотруднику
        else:
            число, цвет, ждём = ПОДОЖДИТЕ, C["muted"], True
            подпись = ""
        # длинные «Оценит человек» и «Пожалуйста, подождите» в размер цены не помещаются
        self.цена_число.setFont(font(FONT_NUM if число[:1].isdigit() else FONT_HEAD,
                                     92 if число[:1].isdigit() else 56, W.Bold))
        if not (ждём and self.цена_число.text().startswith(ПОДОЖДИТЕ)):
            self.цена_число.setText(число)             # точки бегут сами — не сбрасываем их
        self.цена_число.setStyleSheet(f"color: {цвет}")
        self.цена_подпись.setText(подпись)
        self.цена_подпись.setStyleSheet(
            f"color: {C['warntext'] if (ждём and подпись) else C['muted']}")
        self.цена_дальше.setText(дальше)
        self.b_напомнить_сумму.setVisible(напомнить and not self.отправлено)
        self.b_к_сверке.setVisible(bool(к_сверке) and not self.отправлено)
        if осталось is not None:
            self.b_к_осталось.setText("Отметить проверки руками" if осталось == СТР_РУЧНАЯ
                                      else "К тесту на телефоне")
        self.b_к_осталось.setVisible(осталось is not None and not self.отправлено)
        self.b_ручная_оценка.setVisible(человеку and not self.отправлено)
        if not напомнить:
            self.напомнить_сумму_итог.hide()
        if ждём and not self._точки.isActive():
            self._точки.start()
        elif not ждём:
            self._точки.stop()

    def set_медиа(self, состояние):
        """Сервер ответил, что дошло до бота по коду обмена. Пустой ответ — не трогаем."""
        if not isinstance(состояние, dict):
            return
        self.медиа_состояние = dict(состояние)
        self._нарисовать_медиа()
        self._проверить()

    def _медиа_готовы(self) -> bool:
        """Собраны ли фото, видео и отметки. Сервер не смог посмотреть — не держим сделку:
        отказать из-за своей же слепоты хуже, чем пропустить карточку, которую бот всё
        равно не примет без видео. На экране при этом прямо написано, что мы не видим."""
        с = self.медиа_состояние
        if not с:
            return False                       # ещё не спрашивали — значит и не дошло
        if not с.get("известно"):
            return True
        return bool(с.get("готово"))

    def _нарисовать_медиа(self):
        """Чек-лист отправки: фото и видео (их видит сервер) и ручные проверки (наши же).

        Один список на всё, и он висит там, где стоит кнопка «Отправить в Оценку»: иначе
        сотрудник ищет, чего не хватает, по трём карточкам."""
        while self.медиа_список.count():
            w = self.медиа_список.takeAt(0).widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        с = self.медиа_состояние
        строки = []
        if self.привязка is not None and hasattr(self, "медиа_бот_текст"):
            # имя не склоняем — ставим его отдельной фразой
            кому = f"Привязано: {self._имя_с_точкой()}" if self.привязка else ""
            if not self.отправлено:
                self.медиа_бот_заголовок.setText("Сначала — отправка")
                текст = (f"Нажмите «{ОТПРАВИТЬ}» внизу. Бот сразу напишет вам и попросит фото и "
                         "видео. " + кому)
            elif с.get("медиа_просили") or с.get("фото") or с.get("видео"):
                self.b_напомнить.setVisible(not с.get("сделка") and not с.get("готово"))
                self.медиа_бот_заголовок.setText("Откройте бота Оценки")
                текст = кому                   # что прислать, бот говорит сам — здесь не повторяем
            else:
                self.медиа_бот_заголовок.setText("Бот пишет вам…")
                текст = "Сообщение придёт в бот Оценки через пару секунд. " + кому
            self.медиа_бот_текст.setText(текст.strip())
            self.медиа_бот_текст.setVisible(bool(текст.strip()))
        if not с:
            pass                               # ещё не спрашивали сервер — и сказать нечего
        elif not с.get("известно"):
            self.медиа_список.addWidget(label(
                "Касса не видит бота: " + str(с.get("почему") or "сервер не ответил")
                + ". Проверьте сами, что фото и видео отправлены, — без них бот сделку не создаст.",
                wrap=True, color=C["warntext"]))
        else:
            фото = int(с.get("фото") or 0)
            строки += [(f"Фото {фото} из {ocenka_media.НУЖНО_ФОТО}",
                        фото >= ocenka_media.НУЖНО_ФОТО),
                       ("Видео телефона", bool(с.get("видео")))]
        # Ручные проверки спрашивать не у кого: их отмечают здесь, на экране, и мы про них
        # знаем всё. Строка остаётся на месте и когда сервера нет вовсе.
        осталось = ocenka_media.не_отмечено(self.ручная)
        строки.append((f"Проверки руками — осталось {len(осталось)}" if осталось
                       else ("Проверки руками — коробку не вскрывали"
                             if ocenka_media.разобрать(self.ручная).get(ocenka_media.ЗАПЕЧАТАН)
                             else f"Проверки руками — все {len(ocenka_media.КЛЮЧИ)}"),
                      ocenka_media.готова(self.ручная)))
        for текст, есть in строки:
            значок, цвет = ("✓", C["ok"]) if есть else ("○", C["warntext"])
            строка = label(f"{значок}  {текст}", wrap=True, color=цвет,
                           font_=font(FONT_TEXT, 21, W.Bold if not есть else W.Medium))
            self.медиа_список.addWidget(строка)

    def _очистить_итоги(self):
        """Убрать прошлый итог проверки — так, чтобы его не осталось на экране.

        `setParent(None)` обязателен: `deleteLater` откладывает удаление до следующего
        круга цикла событий, и до тех пор старые подписи остаются детьми карточки, то есть
        лежат поверх новых, на своих прежних местах. Видно это было не сразу: `показать`
        вызывается второй раз, когда с телефона приходит журнал Apple (и теперь — когда
        берётся прошлая проверка), и именно тогда текст наезжал на текст."""
        for список in (self.итоги, self.плашки):
            while список.count() > (1 if список is self.плашки else 0):
                w = список.takeAt(0).widget()
                if w:
                    w.setParent(None)
                    w.deleteLater()

    def _строка_итога(self, ключ, значение, цвет=None):
        n = self.итоги.rowCount()
        self.итоги.addWidget(label(ключ, font_=font(FONT_TEXT, 18), color=C["muted"]), n, 0,
                             Qt.AlignLeft | Qt.AlignTop)
        текст = label(значение, font_=font(FONT_TEXT, 18, W.DemiBold), color=цвет)
        if len(str(значение or "")) > ДЛИННАЯ_СТРОКА_ИТОГА:
            # Длинное («Apple: аккумулятор требует обслуживания (износ, деталь родная)»)
            # край карточки обрезал на полуслове. Такая строка занимает весь ряд и
            # переносится; короткие стоят как стояли — справа, в одну строку.
            текст.setWordWrap(True)
            текст.setAlignment(Qt.AlignRight | Qt.AlignTop)
            self.итоги.addWidget(текст, n, 0 if not ключ else 1, 1, 2 if not ключ else 1)
        else:
            self.итоги.addWidget(текст, n, 1, Qt.AlignRight)

    def показать(self, rep):
        """Проверка закончилась: плашки наверху, подробности слева, QR справа."""
        self.rep = rep or {}
        пас = self.rep.get("паспорт") or {}
        пам = self.rep.get("память") or {}
        бат = self.rep.get("батарея") or {}
        вердикт = self.rep.get("детали_вердикт") or {}
        self.готово = True
        self.аппарат.setText(" · ".join(x for x in (
            пас.get("модель"), f"{пам.get('объём_гб')} ГБ" if пам.get("объём_гб") else None) if x))
        андроид = self.rep.get("android") or {}
        self.аппарат_подробно.setText(" · ".join(x for x in (
            f"Android {андроид.get('версия')}" if андроид.get("версия") else
            (f"iOS {пас.get('ios')}" if пас.get("ios") else None),
            f"One UI {андроид['oneui']}" if андроид.get("oneui") else None,
            f"IMEI {пас.get('imei')}" if пас.get("imei") else None) if x))
        self._очистить_итоги()

        # Крупно в паспорте — кольцо батареи. Итога одним словом рядом с ним больше нет.
        здоровье = бат.get("здоровье_%")
        self.кольцо.set(здоровье)
        if здоровье is None:
            # у Android батарею не смотрим — это не «не прочиталась», и писать так нельзя
            self.вердикт_подпись.setText("батарею не смотрим" if андроид else "не прочиталась")
        else:
            self.вердикт_подпись.setText(циклов(бат["циклы"]) if бат.get("циклы") is not None
                                         else "циклы не прочитались")
        плашки = []
        # Обязательное не прочитано — это первое, что должен увидеть сотрудник: сделку по
        # такой проверке касса не пустит (см. `можно_отправить`).
        нет_обяз = self.обязательное_не_прочитано()
        if нет_обяз:
            плашки.append(("Не прочитано: " + ", ".join(str(x.get("что")) for x in нет_обяз)
                           + " — сделку создать нельзя", C["badbg"], C["badtext"]))
        повтор = self.rep.get("повторная_проверка") or {}
        if повтор:
            # Сверка с живым телефоном не вышла (он не ответил) — это сомнение, и оно стоит
            # тут же, в плашке: отдельного текста под итогом больше нет.
            не_сверена = "" if str(повтор.get("сверка") or "") == "сошлась" else " · с телефоном не сверена"
            плашки.append(("Проверка прошлая · " + str(повтор.get("словами") or "") + не_сверена,
                           C["warnbg"], C["warntext"]))
        self._нарисовать_повтор(повтор)
        if вердикт.get("apple_подтверждено"):
            плашки.append(("Apple подтвердила детали", C["tint"], C["brand"]))
        пан = self.rep.get("паника") or {}
        if пан.get("panic_full"):
            плашки.append(("Сбои ядра: есть отчёт", C["badbg"], C["badtext"]))
        for n, (текст, фон, кр) in enumerate(плашки):
            self.плашки.insertWidget(n, _плашка(текст, фон, кр))

        for d in (вердикт.get("детали") or [])[:7]:
            имя = str(d.get("деталь") or "")
            if имя.startswith("Записи"):
                continue
            текст, кр = СОСТОЯНИЕ.get(d.get("статус"), (d.get("почему") or "—", C["muted"]))
            self._строка_итога(имя, текст, кр)
        прав = self.rep.get("правовой") or {}
        sk = self.rep.get("sickw") or {}
        if прав.get("найти_iphone"):
            включён = прав["найти_iphone"] == "включён"
            self._строка_итога("Найти iPhone", прав["найти_iphone"],
                               C["badtext"] if включён else C["ok"])
        if sk.get("в_чёрном_списке") is not None:
            плохо = sk["в_чёрном_списке"] is True
            self._строка_итога("Чёрный список", "числится" if плохо else "чисто",
                               C["badtext"] if плохо else C["ok"])
        from pintel_core.external import rfs as rfs_mod
        for r in (self.rep.get("рфс") or []):                  # реестр РК — по каждому IMEI
            цвет_рфс = (C["muted"] if not r.get("ok") else
                        {rfs_mod.VERIFIED: C["ok"], rfs_mod.BLOCKED: C["badtext"]}.get(r.get("verdict"), C["warntext"]))
            self._строка_итога(f"РФС · {r.get('imei')}", rfs_mod.словами(r), цвет_рфс)
        if андроид:                                              # замки и прошивка Android
            взлом = андроид.get("взлом") or []
            self._строка_итога("Прошивка", "; ".join(взлом) if взлом else "родная, загрузчик закрыт",
                               C["badtext"] if взлом else C["ok"])
            акк = андроид.get("аккаунты_google")
            self._строка_итога("Аккаунт Google",
                               "не прочитался" if акк is None else (f"остался ({акк}) — выйти" if акк else "нет"),
                               C["muted"] if акк is None else (C["badtext"] if акк else C["ok"]))
            if андроид.get("управление") is True:
                self._строка_итога("Управление", "корпоративный (device owner)", C["badtext"])
        if self.rep.get("запечатанный"):                       # что знаем о коробке из базы IMEI
            for имя, ключ in (("Активация", "активация"), ("Гарантия", "гарантия"),
                              ("Куплен", "дата_покупки"), ("Страна покупки", "страна_покупки")):
                if sk.get(ключ):
                    self._строка_итога(имя, str(sk[ключ]))
            if пас.get("цвет"):
                self._строка_итога("Цвет (по базе)", str(пас["цвет"]))
        if пам.get("объём_гб"):
            # только объём: сколько занято, владелец с экрана убрал (и телефон про это больше не ждём)
            self._строка_итога("Память", f"{пам['объём_гб']} ГБ")
        for n, x in enumerate((self.rep.get("внимание") or [])[:3]):
            self._строка_итога("Внимание" if not n else "", x, C["warntext"])
        self.стопка.setCurrentIndex(1)

        from pintel_core.external import ocenka
        self.лоток.setChecked(ocenka.sim_для_оценки(пас) == ocenka.SIM_ЛОТОК)
        self._сказать_про_sim(пас)
        self._спросить_цвет(пас)
        self._спросить_объём(self.rep)
        if not self.отправлено:
            # проверка кабелем кончилась — теперь тест на телефоне, он идёт перед медиа
            self._увести(self._стр_после_проверок() if self._тест_закрыт() else СТР_ТЕСТ)
        self._проверить()

    def _нарисовать_повтор(self, повтор):
        """Проверку взяли готовой — рядом с итогом стоит выход: «Проверить телефон заново».

        Что проверка прошлая и когда её делали, говорит плашка над карточкой: без неё
        отчёт получасовой давности не отличить от сделанного минуту назад. Та же кнопка —
        единственный выход, когда телефон не отдал обязательное: сделки по такой проверке
        не будет, и сотруднику нужно перечитать аппарат."""
        # Кнопку показываем, только когда перечитывание может что-то изменить: цвет и сверку
        # деталей оно не закроет никогда, а кнопка рядом с ними звала читать телефон ещё раз.
        self.b_перепроверить.setVisible(bool(повтор) or bool(self._обязательное_порознь()[0]))

    def снова_проверка(self):
        """Телефон читают заново: шаги с нуля, прошлый итог с экрана убираем.

        Клиента и уже собранное — тест, отметки руками, медиа — не трогаем: заново читается
        аппарат, а не сделка. Иначе кнопка «Проверить заново» стоила бы сотруднику всего,
        что он успел сделать."""
        self.rep, self.готово = {}, False
        self._нарисовать_повтор({})
        self._очистить_итоги()
        for r in self.шаги.values():
            r.set("wait", "")
        self.стопка.setCurrentIndex(0)
        self.аппарат.setText("Читаем телефон заново")
        self.аппарат_подробно.setText("")
        self.подсказка.setText("Не отключайте кабель. Обычно это занимает около минуты.")
        self.сказать("", беда=False)
        self._проверить()

    def _сказать_про_sim(self, пас):
        """Есть ли SIM-лоток, читается по кабелю, а не спрашивается у сотрудника. Подпись —
        только когда прочитать не вышло и галочку надо поставить самому."""
        from pintel_core.external import ocenka
        if self.rep.get("запечатанный"):
            подпись = "Запечатанный: SIM-лоток по кабелю не читается — отметьте сами."
        elif self.rep.get("android") and not пас.get("sim"):
            подпись = "Android: SIM в телефоне нет — есть ли лоток, отметьте сами."
        elif ocenka.лоток_определён(пас):
            подпись = ""
        else:
            подпись = "SIM-лоток по телефону не определился — отметьте сами."
        self.sim_подпись.setText(подпись)
        self.sim_подпись.setVisible(bool(подпись))

    # ---------- цвет ----------
    def _объём_есть(self) -> bool:
        """Объём известен: назвала база IMEI (или кабель) либо сотрудник взял его с коробки."""
        return bool(self.объём_выбран) or not self.объём_нужен

    def _спросить_объём(self, rep):
        """Кнопки объёма — только у запечатанного и только когда база IMEI объёма не дала.
        Отчёт перерисовывается не раз, и сделанный выбор здесь не сбрасывается: его
        снимает только новая сделка (как и цвет)."""
        rep = rep or {}
        self.объём_нужен = bool(rep.get("запечатанный")) and not (rep.get("память") or {}).get("объём_гб")
        self.объём_блок.setVisible(self.объём_нужен)
        if not self.объём_нужен:
            self.объём_выбран = None                   # объём известен и так — выбирать нечего
            return
        self._показать_объём()

    def _показать_объём(self):
        for гб, b in self.объём_кнопки.items():
            b.setChecked(гб == self.объём_выбран)
        self.объём_подпись.setText("" if self.объём_выбран
                                   else "База IMEI объём не назвала — выберите его с коробки.")
        self.объём_подпись.setVisible(not self.объём_выбран)

    def _объём_нажат(self, гб):
        """Сотрудник взял объём с коробки. О выборе говорим наружу — касса записывает его в
        нашу оценку отдельным полем, как цвет: иначе по записи не отличить «база не
        назвала» от «сотрудник назвал, а мы не записали»."""
        if гб not in self.объём_кнопки or гб == self.объём_выбран:
            return
        self.объём_выбран = int(гб)
        self._показать_объём()
        self._проверить()
        if not self.отправлено:
            self.объём_выбрали.emit(int(гб))

    def _спросить_цвет(self, пас):
        """Кнопки цвета — только когда цвет не определился сам. Определился — блока нет, и
        спрашивать сотрудника не о чем.

        Отчёт на экране перерисовывается не раз (поздний вердикт Apple, ответ базы IMEI),
        поэтому уже сделанный выбор здесь не сбрасывается: его снимает только новая сделка."""
        self.цвет_нужен = not colours.цвет(пас.get("цвет"))
        self.цвет_модель = пас.get("модель")
        self.цвет_блок.setVisible(self.цвет_нужен)
        if not self.цвет_нужен:
            self.цвет_выбран = None                    # база ответила — берём её слово
            return
        имена = colours.цвета_модели(пас.get("модель"))
        if self.цвет_выбран and self.цвет_выбран not in имена:
            имена = имена + (self.цвет_выбран,)        # взят из полного списка — остаётся кнопкой
        self._кнопки_цвета(имена)
        self._показать_выбор()

    def _кнопки_цвета(self, имена):
        """Кнопки цветов модели в два столбца и «Другой цвет» последней. Модели нет в списке —
        остаётся одна кнопка, она открывает весь словарь."""
        while self.цвет_сетка.count():
            w = self.цвет_сетка.takeAt(0).widget()
            if w is not None:
                w.setParent(None)                     # сразу с экрана: deleteLater уберёт позже,
                w.deleteLater()                       # и прежние кнопки рисовались бы под новыми
        self.цвет_кнопки = {}
        for n, имя in enumerate(имена):
            b = _кнопка_цвета(имя, модель=self.цвет_модель)
            b.clicked.connect(lambda _=False, имя=имя: self._цвет_нажат(имя))
            self.цвет_сетка.addWidget(b, n // 2, n % 2)
            self.цвет_кнопки[имя] = b
        self.цвет_другой = QPushButton("Другой цвет…" if имена else "Выбрать цвет…")
        self.цвет_другой.setObjectName("chip_more")
        self.цвет_другой.setCursor(Qt.PointingHandCursor)
        self.цвет_другой.setFont(font(FONT_TEXT, 15, W.DemiBold))
        self.цвет_другой.clicked.connect(self._другой_цвет)
        self.цвет_сетка.addWidget(self.цвет_другой, len(имена) // 2, len(имена) % 2)

    def _показать_выбор(self):
        for k, b in self.цвет_кнопки.items():
            b.setChecked(k == self.цвет_выбран)
        # Подсказка — пока цвет не выбран. Выбран — её нет: какое слово уйдёт в сделку, на
        # экране не пишем (так решил владелец), выбор видно по самой кнопке.
        self.цвет_подпись.setText("" if self.цвет_выбран else "По базе цвет не определился — выберите.")
        self.цвет_подпись.setVisible(not self.цвет_выбран)

    def _цвет_нажат(self, имя):
        """Сотрудник выбрал цвет — кнопкой модели или в полном списке.

        О выборе говорим наружу: до 01.12.2026 он жил только здесь, в памяти кассы, и уезжал
        с посылкой сделки в Оценку. В нашей оценке на сервере поле цвета оставалось пустым, а
        в сохранённом отчёте навсегда висело «обязательное не прочитано: цвет» — у 161
        проверки из 1299 за месяц. По таким записям нельзя было отличить «цвет не спросили» от
        «сотрудник ответил, и мы это не записали»."""
        if имя not in colours.КАНОН:
            return                                    # в сделку идёт только слово словаря
        if имя == self.цвет_выбран:
            return                                    # то же нажатие второй раз — молчим
        self.цвет_выбран = имя
        if имя not in self.цвет_кнопки:               # взят из полного списка — ставим кнопкой
            self._кнопки_цвета(tuple(self.цвет_кнопки) + (имя,))
        self._показать_выбор()
        self._проверить()
        if not self.отправлено:
            self.цвет_выбрали.emit(имя)

    def _другой_цвет(self):
        окно = ВыборЦвета(self, self.цвет_выбран)
        if окно.exec() and окно.выбран:
            self._цвет_нажат(окно.выбран)

    def напоминание(self, итог):
        """Что вышло с напоминанием в боте. `None` — запрос ушёл, ждём ответа сервера.

        Кнопок две, дело одно: на шаге «Автооценка» бот повторяет вопрос о сумме клиенту, на
        шаге «Фото и видео» — просьбу о медиа. Что именно напомнить, решает сервер по тому,
        чего сделка ждёт; здесь итог пишется под той кнопкой, которая сейчас на экране."""
        кнопки = (self.b_напомнить, self.b_напомнить_сумму)
        подпись = self.напомнить_сумму_итог if self.цена.get("ждём_сумму") else self.напомнить_итог
        if итог is None:
            for b in кнопки:
                b.setEnabled(False)
            подпись.setText("Пишем вам в бот…")
            подпись.setStyleSheet(f"color: {C['muted']}")
            подпись.show()
            return
        ок = bool((итог or {}).get("отправлено"))
        подпись.setText("Бот написал вам ещё раз — откройте его." if ок else
                        "Не вышло: " + str((итог or {}).get("почему") or "сервер не ответил"))
        подпись.setStyleSheet(f"color: {C['ok'] if ок else C['warntext']}")
        подпись.show()
        # подряд не жмём: бот не должен засыпать сотрудника одинаковыми сообщениями
        QTimer.singleShot(ПАУЗА_НАПОМНИТЬ_МС if ок else 3000,
                          lambda: _включить_живые(кнопки))

    def показать_починку(self, видно, занято=False, текст=""):
        """Кнопка «Починить связь» в карточке телефона: видна, пока телефон не прочитан."""
        self.b_связь.setVisible(bool(видно))
        self.b_связь.setEnabled(not занято)
        self.b_связь.setText(текст or ПОЧИНИТЬ_СВЯЗЬ)

    def сказать(self, текст, беда=True):
        """Одна строка под колонками. Беда — красным, ожидание — цветом внимания: «ждём
        фото» не ошибка, а нормальный ход сделки, и пугать им сотрудника незачем."""
        self.ошибка.setText(текст)
        self.ошибка.setStyleSheet(f"color: {C['badtext'] if беда else C['warntext']}")

    def отказ(self, текст):
        """Телефон с заменой: сделку не оформляем, слепок уже сохранён."""
        self.готово = False
        self.ошибка.setText(текст)
        self.b_отправить.setEnabled(False)
        self.b_отмена.setText("Новая оценка")

    def ушло(self, код, текст="", ждём_медиа=False, исход=None):
        """Оценка отправлена. `ждём_медиа` — сделка привязана, и бот сейчас попросит у
        сотрудника фото и видео: показываем их приход, а «готово» — когда сделка создана.

        `исход` — решение клиента (ocenka_media.ПОДУМАЕТ / НЕ_СДАЁТ): у такой сделки ни фото,
        ни выкупа не будет, и экран говорит об этом заголовком, а не «Сделка отправлена»."""
        self.отправлено = True
        решение = (исход or {}).get("решение")
        self.без_выкупа = решение in (ocenka_media.ПОДУМАЕТ, ocenka_media.НЕ_СДАЁТ)
        self.концовка = текст if self.без_выкупа else ""
        self.готово_заголовок.setText("Сделка закрыта" if решение == ocenka_media.НЕ_СДАЁТ
                                      else "Ждём клиента" if решение == ocenka_media.ПОДУМАЕТ
                                      else "Сделка отправлена")
        self.номер.setText(str(код or "—"))
        self.итог_текст.setText(текст or "Сделка создаётся. Номер появится здесь.")
        if self.ошибка.text() == getattr(self, "_подсказка", ""):
            self.ошибка.setText("")      # «впишите клиента» ушедшей сделке уже ни к чему
        self.правая.setCurrentIndex(СТР_МЕДИА if ждём_медиа else СТР_ГОТОВО)
        self.b_печать.setEnabled(True)
        self.b_отправить.setEnabled(False)
        self.b_отправить.setText("Отправлено" if ждём_медиа else ОТПРАВИТЬ)
        self.b_отмена.setText("Новая оценка")
        self._нарисовать_низ()
        self._нарисовать_цену()
        self._нарисовать_медиа()
        self._шаги_обновить()

    def сделка_создана(self, номер):
        """Номер сделки из Оценки. Приходит через сервер: сделку создаёт бот — сразу после
        отправки, а у привязанной сделки — как только сотрудник прислал последнее медиа."""
        # На экране — только то, что назвали клиенту. Цена из прайса сюда не идёт: она была
        # подсказкой сотруднику. Бот прежней версии суммы не спрашивал — тогда цена из прайса.
        цена, сумма = self._автоцена(), self.сумма_клиенту()
        деньгами = (f"\nСумма: {деньги(сумма)}" if сумма
                    else f"\nАвтооценка: {деньги(цена)}" if цена else "")
        # у сделки без выкупа концовка («Закрыто: …», «Ждём клиента…») остаётся на экране
        начало = (f"Сделка № {номер} продолжена: фото и видео добавлены" if self.продолжаем
                  else f"Сделка № {номер} создана")
        self.итог_текст.setText(начало + деньгами
                                + (("\n" + self.концовка) if self.концовка else ""))
        self.правая.setCurrentIndex(СТР_ГОТОВО)
        self._шаги_обновить()

    def сделка_не_вышла(self, почему):
        """Бот не смог создать сделку. Говорим словами и даём отправить заново.

        Молчать тут нельзя: на экране написано «отправлено», сотрудник ждёт номера, а
        его не будет — и узнает он об этом, только когда клиент уже ушёл."""
        self.отправлено = False
        self.итог_текст.setText("Сделка не создалась: " + str(почему or "причина неизвестна")
                                + "\nИсправьте и отправьте ещё раз.")
        self.b_отправить.setEnabled(self._годно())
        self.b_отправить.setText(ОТПРАВИТЬ)
        self._нарисовать_низ()
        if self.привязка is not None:
            # причина видна там, где сотрудник ждал сообщение бота, а не на пустом «готово»
            self.правая.setCurrentIndex(СТР_ЦЕНА)
            self.сказать("Сделка не создалась: " + str(почему or "причина неизвестна"))
        self._нарисовать_цену()
        self._нарисовать_медиа()
        self._шаги_обновить()

    def занято(self, текст=""):
        self._занято = bool(текст)
        self.b_отправить.setEnabled(not текст and self._годно())
        self.b_отправить.setText(текст or ОТПРАВИТЬ)
        # Ответы на время отправки молчат: второе нажатие, пока посылка едет, закрывало
        # сделку дважды. Ушедшую сделку не возвращаем.
        self._нарисовать_низ()

    # ---------- данные ----------
    def данные(self):
        """Автоцену считает бот Оценки по своему прайсу (google_price) — здесь она только
        пересказана. Сумму клиенту сотрудник называет в боте, касса её показывает."""
        return {"имя": self.имя.text().strip(), "телефон": нормальный_телефон(self.телефон.text()),
                # клиент вернулся: номер его прежней сделки — бот дополнит её, а не создаст вторую
                "продолжить": (self.продолжаем or {}).get("сделка"),
                "коробка": self.коробка.isChecked(), "шнур": self.шнур.isChecked(),
                "sim": "Стандарт" if self.лоток.isChecked() else "E-sim",   # есть лоток / нет
                "цвет": self.цвет_выбран,                # только когда выбирал сотрудник
                "объём": self.объём_выбран,              # запечатанный: с коробки, когда база молчит
                # что сотрудник назвал клиенту (в боте) и что ему подсказал прайс
                "сумма_клиенту": self.сумма_клиенту(), "автоцена": self._автоцена(),
                "комментарий": self.комментарий.toPlainText().strip(),
                "тест": dict(self.тест), "тест_пропущен": self.тест_пропущен,
                "ручная": ocenka_media.разобрать(self.ручная),
                # Сотрудник нажал «Оценит человек»: чего он закрыть не смог. Едет в посылку
                # и снимает автоцену — иначе телефон, у которого раздела «Детали и
                # обслуживание» нет вовсе, получил бы цену по неполной проверке.
                "оценит_человек": ([str(x.get("что")) for x in self.обязательное_не_прочитано()]
                                   if self.отдать_человеку else [])}

    def _годно(self):
        """Чего ждём перед отправкой. Порядок на экране такой же, как в жизни: проверка
        кабелем → тест на телефоне клиента → проверки руками → фото и видео в боте →
        чек клиенту → отправка.

        Тест на телефоне обязателен: кабель не нажмёт на экран, не послушает динамик и не
        посмотрит в камеру, а узнать об этом после выкупа дороже, чем задержать сделку на
        две минуты. Пропустить его нельзя: кнопки «Нет в нашей сети» больше нет, страница
        теста открывается с любого интернета. Без теста идёт только запечатанный.

        Фото и видео тоже обязательны, и ждать их надо здесь: бот без видео сделку не
        создаёт, и карточка, ушедшая в группу раньше медиа, означает только одно — её
        придётся собирать заново, уже отдав телефон клиенту.

        Проверки руками — третье обязательное: кнопки, вибрацию, SIM и целость проклейки
        не видит ни кабель, ни браузер на телефоне клиента. Отмечают их здесь же, на
        экране, и без всех отметок сделки нет — ровно как раньше в боте."""
        d = self.данные()
        # Привязанной сделке медиа перед отправкой не нужны: бот попросит их сам, после неё.
        медиа = True if self.привязка is not None else self._медиа_готовы()
        # Цвет, которого не дала база, сотрудник выбирает здесь: в боте его больше не спросят.
        цвет = bool(self.цвет_выбран) or not self.цвет_нужен
        # Объём запечатанного, которого не дала база, — тоже здесь, с коробки.
        объём = self._объём_есть()
        # Обязательное закрыть бывает нечем, и тогда сделку всё равно надо создать —
        # оценит человек (кнопка «Оценит человек», она же `отдать_человеку`). Запрет
        # остаётся там, где он и был: на АВТОцене. Тест на телефоне и отметки руками
        # кнопка не отменяет — это работа сотрудника, и она закрывается всегда.
        обязательное = self.отдать_человеку or not self.обязательное_не_прочитано()
        return bool(self.готово and not self.отправлено and d["имя"] and d["телефон"]
                    and цвет and объём and обязательное
                    and self._тест_закрыт() and ocenka_media.готова(self.ручная) and медиа
                    and self._цена_не_держит())

    def _цена_не_держит(self) -> bool:
        """Привязанная сделка ждёт, пока бот считает цену и пока сотрудник называет сумму.

        Не спрашивали вовсе (сервер не видит бота, посылку не собрать) — не держим: цену
        такой сделке назовёт оценщик, как и раньше. Молчит сам бот — тоже не держим: через
        полминуты касса запишет «бот не ответил». А вот сотрудника ждём, сколько нужно:
        сумму клиенту, кроме него, назвать некому."""
        return self.привязка is None or not self._ждём_цену()

    def почему_нельзя(self) -> str:
        """Что мешает отправить — словами. На экран из этого идёт только «впишите клиента»
        (см. _проверить): остальное уже сказано шагами сверху и карточкой шага."""
        if self.отправлено or not self.готово:
            return ""
        d = self.данные()
        if not (d["имя"] and d["телефон"]):
            return "Впишите имя и телефон клиента — для «Сдаёт телефон» и «Подумает»."
        if self.цвет_нужен and not self.цвет_выбран:
            return "Выберите цвет телефона."      # короче и понятнее общей фразы ниже
        if not self._объём_есть():
            return "Выберите объём памяти с коробки."
        if self.обязательное_не_прочитано() and not self.отдать_человеку:
            from pintel_core.analysis import обязательное as обяз_mod
            закрыто = {"цвет"} if (self.цвет_выбран or not self.цвет_нужен) else set()
            return обяз_mod.почему_не_пустить(self.rep, закрыто=закрыто)
        if not self._тест_закрыт():
            осталось = [имя for _, имя in phonetest.пропущенные(self.тест)]
            return ("Нужен тест на телефоне клиента: " + ", ".join(осталось[:4])
                    + (f" и ещё {len(осталось) - 4}" if len(осталось) > 4 else "") + ".")
        if not ocenka_media.готова(self.ручная):
            осталось = ocenka_media.не_отмечено(self.ручная)
            return ("Отметьте проверки руками: "
                    + ", ".join(осталось[:4])
                    + (f" и ещё {len(осталось) - 4}" if len(осталось) > 4 else "") + ".")
        if not self._цена_не_держит():
            return ("Ждём ответа бота Оценки." if self.цена.get("считаем")
                    else "Ждём сумму: её называет сотрудник в боте Оценки.")
        if self.привязка is None and not self._медиа_готовы():
            нет = ocenka_media.чего_нет(self.медиа_состояние)
            если = ("Сканируйте QR и пришлите боту фото и видео. " if not self.медиа_состояние
                    or not self.медиа_состояние.get("начали") else "")
            return (если + "Ждём в боте: " + ", ".join(нет) if нет
                    else если + "Ждём фото и видео в боте.")
        return ""

    def _печать_можно(self) -> bool:
        """Чек печатаем, как только фото и видео дошли до бота, — не дожидаясь отправки.

        Клиент стоит у кассы и уходит с бумагой; раньше кнопка оживала только после
        «Отправить в Оценку», и на этот один шаг его держали зря. В чеке нет ничего, что
        появляется при создании сделки: номер в нём — код обмена с этого же экрана.
        """
        if self.привязка is not None:
            # у привязанной сделки медиа идут после отправки: чек — как только всё проверено
            return bool(self.отправлено or self.проверки_закрыты()
                        or (self.отдать_человеку and self._тест_закрыт()
                            and ocenka_media.готова(self.ручная)))
        return bool(self.готово and (self.отправлено or self._медиа_готовы()))

    def _проверить(self):
        d = self.данные()
        плохой = bool(self.телефон.text().strip() and not d["телефон"])
        self.телефон.setProperty("плохо", "да" if плохой else "нет")
        self.телефон.style().unpolish(self.телефон)
        self.телефон.style().polish(self.телефон)
        self.b_отправить.setEnabled(self._годно())
        self.b_печать.setEnabled(self._печать_можно())
        if not self.отправлено:
            # Что осталось на шаге, видно по шагам сверху и в карточке шага («Осталось
            # отметить 8 из 8», «Что уже дошло»). Третий раз, строкой внизу, это был шум.
            # Внизу говорим только то, чего на экране больше нет: не вписан клиент.
            d = self.данные()
            цвет_есть = bool(self.цвет_выбран) or not self.цвет_нужен
            # Про обязательное говорим и внизу, но только там, где об этом больше негде
            # прочитать: на шаге «Автооценка» то же самое стоит посреди экрана крупно. Без
            # этого у сделки без привязки «Отправить» просто не нажималась и молчала.
            обяз_молчит = (self.правая.currentIndex() != СТР_ЦЕНА
                           and bool(self.обязательное_не_прочитано()))
            мешает = ("" if (d["имя"] and d["телефон"] and цвет_есть and self._объём_есть()
                             and not обяз_молчит)
                      else self.почему_нельзя())
            # Затираем только свою же подсказку: на этой строке живут и сообщения о беде
            # («тест не прошёл», «телефон с заменой»), и потерять их нельзя.
            if мешает or self.ошибка.text() == getattr(self, "_подсказка", ""):
                self.сказать(мешает, беда=False)
                self._подсказка = мешает
        self._нарисовать_низ()
        self._шаги_обновить()
        return self._годно()

    def _отправить(self):
        d = self.данные()
        # Обязательное идёт первым и своими словами: «цвет телефона» здесь отдельной
        # строкой больше нет — он один из пунктов обязательного и закрывается кнопкой.
        нет = [str(x.get("что")) for x in self.обязательное_не_прочитано()]
        нет += [имя for имя, есть in (
            ("имя клиента", d["имя"]), ("телефон клиента", d["телефон"]),
            ("результат проверки", self.готово),
            ("тест на телефоне", self._тест_закрыт()),
            ("проверки руками", ocenka_media.готова(self.ручная)),
            ("сумма клиенту — назовите её в боте Оценки", self._цена_не_держит()),
            ("фото и видео в боте", self.привязка is not None or self._медиа_готовы()))
            if not есть]
        if нет:
            self.сказать("Не хватает: " + ", ".join(нет))
            return
        self.ошибка.setText("")
        self.отправить.emit(d)

    # ---------- что решил клиент ----------
    def _нарисовать_низ(self):
        """Нижний ряд по состоянию сделки.

        До чтения телефона — «Отменить» и серые ответы: отвечать пока нечего. Телефон
        прочитан — «Отменить» уходит (диагностика сделана, бросить её нельзя), встаёт вопрос
        «Что решил клиент?» с тремя ответами. Сделка ушла — ответов нет, вместо «Отменить»
        стоит «Новая оценка»."""
        if not hasattr(self, "b_подумает"):
            return
        читан, ушла = bool(self.готово), bool(self.отправлено)
        продолжаем = bool(getattr(self, "продолжаем", None))
        # у продолжения ответ один — «Сдаёт телефон», остальное у старой сделки уже есть;
        # передумал — «Отменить», старая сделка так и останется ждать его
        self.b_отмена.setVisible(not читан or ушла or продолжаем)
        можно = читан and not ушла and not getattr(self, "_занято", False)
        self.вопрос.setVisible(можно)
        for b in (self.b_не_сдаёт, self.b_подумает):
            b.setVisible(not ушла and not продолжаем)
            b.setEnabled(можно)
        # сделка без выкупа ушла — «Сдаёт телефон» ей уже ни к чему, даже серая
        self.b_отправить.setVisible(not (ушла and getattr(self, "без_выкупа", False)))

    def _без_выкупа_нельзя(self) -> str:
        """Что мешает ответу «подумает» или «не сдаёт» — словами. Пусто — можно.

        Спрашиваем меньше, чем при «Сдаёт телефон», и нарочно: такую сделку никто не
        открывает карточкой и никто не выкупает, поэтому ни фото с видео, ни суммы клиенту
        ей не нужно. Нужен прочитанный телефон (иначе записывать нечего) и привязка — без
        неё боту некому отдать сделку и некому начислить бонус за оценку."""
        if self.отправлено:
            return "Сделка уже ушла."
        нет = [имя for имя, есть in (
            ("результат проверки — телефон ещё не прочитан", self.готово),
            ("QR: сканируйте его телефоном сотрудника", self.привязка is not None)) if not есть]
        return ("Не хватает: " + ", ".join(нет)) if нет else ""

    def _подумает(self):
        """Клиент подумает: сделка сохраняется, касса свободна, завтра бот спросит
        сотрудника, вернулся ли он. Имя и телефон нужны — по ним напоминают и звонят."""
        мешает = self._без_выкупа_нельзя()
        d = self.данные()
        if not мешает and not (d["имя"] and d["телефон"]):
            мешает = "Впишите имя и телефон клиента — чтобы напомнить ему и позвонить."
        if мешает:
            self.сказать(мешает)
            return
        self.ошибка.setText("")
        self.исход.emit({**d, "исход": {"решение": ocenka_media.ПОДУМАЕТ}})

    def _не_сдаёт(self):
        """Клиент не сдаёт: причину выбираем тут же, на своей карточке. Контакт не нужен."""
        мешает = self._без_выкупа_нельзя()
        if мешает:
            self.сказать(мешает)
            return
        self.ошибка.setText("")
        if self.правая.currentIndex() != СТР_ИСХОД:
            self._исход_откуда = self.правая.currentIndex()
        self.сумма_блок.hide()
        self.сумма_клиента.clear()
        self.правая.setCurrentIndex(СТР_ИСХОД)

    def _причина_нажата(self, код):
        if код == ocenka_media.ПРИЧИНА_ЦЕНА:
            # самое полезное для прайса — за сколько клиент хотел отдать; но это не обязательно
            self.сумма_блок.show()
            self.сумма_клиента.setFocus()
            return
        self._не_сдаёт_с({"решение": ocenka_media.НЕ_СДАЁТ, "причина": код})

    def _сумма_готово(self):
        сумма = ocenka_media.сумма_из_текста(self.сумма_клиента.text())
        if self.сумма_клиента.text().strip() and сумма is None:
            self.сказать("Сумма не разобрана: напишите её цифрами, например 150000, "
                         "или оставьте поле пустым.")
            return
        self.ошибка.setText("")
        исход = {"решение": ocenka_media.НЕ_СДАЁТ, "причина": ocenka_media.ПРИЧИНА_ЦЕНА}
        if сумма:
            исход["цена_клиента"] = сумма
        self._не_сдаёт_с(исход)

    def _не_сдаёт_с(self, исход):
        мешает = self._без_выкупа_нельзя()
        if мешает:
            self.сказать(мешает)
            return
        self.исход.emit({**self.данные(), "исход": исход})

    def _исход_назад(self):
        self.сумма_блок.hide()
        куда = self._исход_откуда if self._исход_откуда != СТР_ИСХОД else СТР_ЦЕНА
        self.правая.setCurrentIndex(куда)
