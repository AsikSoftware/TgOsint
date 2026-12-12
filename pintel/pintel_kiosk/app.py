# -*- coding: utf-8 -*-
"""Окно киоска: состояния «ожидание → проверка → результат», опрос кабеля,
связь с сервером в фоне. Запуск: PintelDiagnostics (настройки приходят с сервера)."""
import asyncio
import os
import sys
import hashlib
import json
import time
import traceback
import uuid
from datetime import datetime

from PySide6.QtCore import QEasingCurve, QRectF, QThread, QTimer, QVariantAnimation, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPalette, QShortcut
from PySide6.QtWidgets import QApplication, QFrame, QGraphicsScene, QGraphicsView, QMainWindow, QStackedWidget

from pintel_core import phonetest, previous
from pintel_core.analysis import android as android_mod
from pintel_core.devicelink import android_adb, apple_service, connect, tether
from pintel_core.devicelink.connect import NO_DEVICE, NO_DRIVER, READY
from pintel_core.external import ms_update, ocenka

from . import phoneweb

from . import __version__, config, ui, ui_admin, ui_deal, ui_link, ui_start, ui_update
from .client import Client, ServerError
from .config import data_dir
from .worker import AndroidPipeline, Pipeline, SealedPipeline, log_line, забрать_логи, убрать_старое
from pintel_core.external import ocenka_media as _ом

# Режим обновления МойСклада: сколько секунд ждать ответ бота (он ходит в МойСклад несколькими
# запросами), прежде чем сказать сотруднику, что ответа нет.
МС_ЖДАТЬ_БОТА = 40

# Автоцена: через сколько секунд спросить её заново, если вопрос не дошёл, и сколько раз.
# Один обрыв связи не должен оставлять сделку без цены: 08.12.2026 на Озен Зиба проверка была
# полной, вопрос о цене утонул в ConnectTimeout — и больше касса его не задавала, потому что
# «данные не менялись». Клиент стоял у стойки, в бот не пришло ничего.
ПОВТОР_ЦЕНЫ_С = 15.0
ПОВТОРОВ_ЦЕНЫ = 5


class Poller(QThread):
    """Раз в полторы секунды: есть ли телефон на кабеле и жив ли драйвер."""
    tick = Signal(str, str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False

    def run(self):
        while not self._stop:
            try:
                st, detail, devs = asyncio.run(connect.list_usb())
                self.tick.emit(st, detail or "", len(devs or []))
            except Exception as e:                               # noqa: BLE001
                self.tick.emit(NO_DRIVER, str(e), 0)
            for _ in range(15):
                if self._stop:
                    return
                time.sleep(0.1)

    def stop(self):
        self._stop = True


class NetThread(QThread):
    """Фон: пульс на сервер и досылка очереди. Прайс киоску не нужен — цену считает бот.

    Ответом на пульс приходит команда от администратора («обновись сейчас»): отдельный
    канал пришлось бы держать живым на всех машинах, а этот и так стучится раз в минуту."""
    status = Signal(bool, str)
    команда = Signal(str)

    def __init__(self, client, cfg, parent=None):
        super().__init__(parent)
        self.client, self.cfg = client, cfg
        self._stop = False
        self.device_state = "?"
        # Какая СБОРКА стоит на точке. Версия пакета (0.9.0) одна на все кассы и о свежести
        # ничего не говорит; метку релиза до 30.11.2026 сервер не знал вовсе, и ответить
        # «доехала ли починка до точек» можно было только копанием в журнале.
        from . import updater
        self.сборка = updater.свой_тег()

    def run(self):
        while not self._stop:
            if self.client.enabled:
                try:
                    sent = self.client.flush_queue()
                    ответ = self.client.heartbeat(
                        {"драйвер": self.device_state != NO_DRIVER, "телефон": self.device_state,
                         "в_очереди": self.client.queued(),
                         "отвергнуто": self.client.rejected(), "версия": __version__,
                         "сборка": self.сборка})
                    приказ = str((ответ or {}).get("команда") or "")
                    if приказ:
                        self.команда.emit(приказ)
                    # журнал и эталоны — туда же: раньше они лежали только на этой машине
                    строк = self.client.отправить_логи(забрать_логи())
                    эталоны = self.client.отправить_эталоны(
                        os.path.join(data_dir(), "эталоны"),
                        os.path.join(data_dir(), "cache", "эталоны_на_сервер.json"))
                    хвост = "".join([f", дослано {sent}" if sent else "",
                                     f", журнала {строк}" if строк else "",
                                     f", эталонов {эталоны['ушло']}" if эталоны["ушло"] else ""])
                    self.status.emit(True, "сервер на связи" + хвост)
                except ServerError as e:
                    self.status.emit(False, str(e))
                except Exception as e:                           # noqa: BLE001
                    self.status.emit(False, f"{type(e).__name__}: {e}")
            for _ in range(600):
                if self._stop:
                    return
                time.sleep(0.1)

    def stop(self):
        self._stop = True


class Task(QThread):
    """Одноразовое сетевое действие вне UI-потока.

    Результат и ошибку отдаёт сигналами: сотруднику нужно видеть, чем кончилась
    отправка сделки, а не гадать, почему ничего не произошло."""
    ok = Signal(object)
    err = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    # Обрыв связи с сервером — не поломка программы, а обычная жизнь точки: интернет моргнул.
    # Трассировка на него засоряет журнал, по которому мы ищем настоящие беды: за 10 дней
    # таких трассировок 571 на восьми точках, и в них тонуло всё остальное (24.11.2026).
    СЕТЬ = ("ServerError", "ConnectError", "ConnectTimeout", "ReadTimeout", "WriteTimeout",
            "PoolTimeout", "RemoteProtocolError", "ReadError", "WriteError", "ProxyError",
            "ConnectionError", "TimeoutError", "OSError")

    def run(self):
        try:
            self.ok.emit(self.fn())
        except Exception as e:                                   # noqa: BLE001
            имя = type(e).__name__
            if имя in self.СЕТЬ:
                log_line(f"задача не выполнилась (связь): {имя}: {str(e)[:120]}")
            else:
                log_line("задача не выполнилась: " + traceback.format_exc())
            self.err.emit(f"{имя}: {e}")



DESIGN_W, DESIGN_H = 1920, 1080


class ScaledHost(QGraphicsView):
    """Экраны свёрстаны на 1920×1080 и масштабируются целиком под любой монитор
    (как вектор), ничего не съезжает. Поля по краям — в цвет текущего экрана."""

    def __init__(self, inner):
        super().__init__()
        self._затемнение = 0.0
        self._переход = QVariantAnimation(self)
        self._переход.setStartValue(1.0)
        self._переход.setEndValue(0.0)
        self._переход.setDuration(340)
        self._переход.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._переход.valueChanged.connect(self._шаг_перехода)
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        inner.setFixedSize(DESIGN_W, DESIGN_H)
        self.proxy = self.scene_.addWidget(inner)
        self.scene_.setSceneRect(QRectF(0, 0, DESIGN_W, DESIGN_H))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setAlignment(Qt.AlignCenter)
        self.set_bg(ui.C["ground"])

    def set_bg(self, color):
        self.setBackgroundBrush(QColor(color))

    # Смена экрана — не щелчок, а короткое проявление из белого. Рисуется на переднем плане
    # самой сцены, а не отдельным виджетом поверх экранов: виджет-занавес был бы соседом
    # всего остального и мешал бы и мыши, и раскладке.
    def проявить(self):
        self._переход.stop()
        self._затемнение = 1.0
        self._переход.start()

    def _шаг_перехода(self, v):
        self._затемнение = float(v)
        self.viewport().update()

    def drawForeground(self, painter, rect):
        if self._затемнение <= 0.004:
            return
        цвет = QColor(ui.C["ground"])
        цвет.setAlphaF(min(1.0, self._затемнение))
        painter.fillRect(rect, цвет)

    def _fit(self):
        if self.width() < 10 or self.height() < 10:
            return
        k = min(self.width() / DESIGN_W, self.height() / DESIGN_H)
        self.resetTransform()
        self.scale(k, k)
        self.centerOn(DESIGN_W / 2, DESIGN_H / 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e):
        super().showEvent(e)
        self._fit()


class KioskWindow(QMainWindow):
    # результат теста с телефона клиента: приходит из потока мини-сервера
    тест_приехал = Signal(dict)
    связь_сказала = Signal(str)                 # ход починки службы Apple, из потока
    модем_сказал = Signal(str)                  # режим модема iPhone: что делаем, из потока

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.client = Client(cfg)
        self.client.log = log_line             # что стало с очередью досылки — в журнал точки
        self.state = "idle"
        self.wait_unplug = False
        self.pipeline = None
        self.last = None
        self._вопрос_истории = 0                # номер последнего вопроса об истории телефона
        self.tasks = []
        # служба Apple: пробовали ли поднять её молча, идёт ли починка, наша ли это забота
        self._связь_пробовали = self._чиним_связь = self._связь_не_чиним = False
        # Осмотр связи перед работой идёт сам и своим флагом: нажатие человека он
        # перебивать не должен (и наоборот — см. `связь_до_работы`).
        self._осматриваем_связь = False
        self._связь_осмотрена_в = 0.0            # когда последний раз смотрели связь до работы
        # Кнопка «Починить связь» есть всегда, а не только когда служба Apple молчит: её жмут
        # как раз тогда, когда служба отвечает, а телефон не виден. Только на Windows — на
        # маке и линуксе службы Apple нет, и кнопка там была бы обманом.
        self._связь_всегда = sys.platform == "win32"
        # режим модема iPhone: идёт ли отключение драйвера, спрашивали ли права в этот запуск,
        # видели ли телефон сетью этого компьютера
        self._модем_идёт = self._модем_спрашивали = self._модем_замечен = False
        self.setWindowTitle(ui.НАЗВАНИЕ)
        self.stack = QStackedWidget()
        self.host = ScaledHost(self.stack)
        self.setCentralWidget(self.host)
        точка = cfg.get("point") or ""
        # Три экрана на всю программу: ожидание, анкета (состояние и клиент — до кабеля, как
        # у продавца в боте Оценки) и рабочее окно. Проверка, сделка и медиа живут в одном
        # окне — за ним работает сотрудник, а не клиент.
        self.s_main = ui.MainScreen(точка)
        # Привязка — сразу после ожидания: сотрудник сканирует QR, и бот Оценки запоминает,
        # чья сделка. Дальше бот сам попросит у него фото и видео, второго QR нет.
        self.s_link = ui_link.LinkScreen(точка)
        self.s_start = ui_start.StartScreen(точка)
        self.s_work = ui_deal.WorkScreen(точка)
        # Токен точки вводят здесь, а не в файле настроек: программа — внешняя часть, всё
        # остальное приходит с сервера. Меню администратора скрыто от клиента сочетанием клавиш.
        self.s_token = ui_admin.TokenScreen()
        self.s_admin = ui_admin.AdminScreen()
        # Скрытый режим обновления МойСклада: включается из меню администратора, сделок в нём
        # нет — касса читает телефоны со склада и обновляет их карточки товаров по IMEI.
        self.s_ms = ui_update.UpdateScreen(точка)
        for s in (self.s_main, self.s_link, self.s_start, self.s_work, self.s_token, self.s_admin,
                  self.s_ms):
            self.stack.addWidget(s)
        self.мс_режим = False
        self._мс_запрос, self._мс_что, self._мс_товар, self._мс_спросили_в = "", "", {}, 0.0
        # идёт параллельный поиск товара (пока телефон читается и идут проверки)
        self._мс_предпросмотр = False
        # ответы сотрудника по деталям с экрана телефона: {ключ детали: состояние Apple}
        self.сверка_ответы = {}
        # какой из трёх шагов режима обновления идёт сейчас (см. ui_update.этап)
        self._мс_этап = ui_update.ЭТАП_ДИАГНОСТИКА
        self.s_admin.режим_мс.connect(self.мс_переключить)
        self.s_ms.записать.connect(self.мс_записать)
        self.s_ms.дальше.connect(self.мс_дальше)
        self.s_ms.заново.connect(self.мс_заново)
        self.s_ms.сверка_деталей.connect(self._сверка_изменилась)
        self.s_ms.выйти.connect(self.мс_выключить)
        self.s_ms.пропустить_apple.connect(self.on_skip_apple)
        self.s_ms.починить_связь.connect(self.починить_связь)
        self.s_ms.новый_тест.connect(self.новый_код_теста)
        self.s_ms.проверки_готовы.connect(self.мс_проверки_готовы)
        self.s_link.готово.connect(self._привязка_готова)
        self.s_link.отмена.connect(self.go_home)
        self.s_link.новый_код.connect(self.новый_код_медиа)
        # привязан ли сотрудник к этой сделке и как его зовут в боте Оценки
        self.привязан, self.сотрудник = False, ""
        # автоцена: отпечаток данных, по которым её уже спросили, метка вопроса и когда
        self._цена_подпись = self._цена_запрос = self._цена_сорвалось = ""
        self._цена_спросили_в = self._цена_повтор_с = 0.0
        self._цена_попыток = 0                   # сколько раз переспросили после обрыва
        self.s_token.принят.connect(self.новый_токен)
        self.s_token.обновить_список.connect(self.спросить_точки)
        self.s_admin.закрыть.connect(self.закрыть_меню)
        self.s_admin.сменить_токен.connect(self.новый_токен)
        self.s_admin.обновить.connect(self._проверить_обновление)
        self.s_main.начать.connect(self.начать_сделку)
        self.s_main.обновить.connect(self.обновиться)
        self.s_main.починить_связь.connect(self.починить_связь)
        self.s_work.починить_связь.connect(self.починить_связь)
        self.s_work.напомнить.connect(self.напомнить_о_медиа)
        self.связь_сказала.connect(self._связь_идёт)
        self.модем_сказал.connect(self._модем_идёт_текст)
        self.s_admin.модем_отключить.connect(lambda: self.модем_проверить(сам=False))
        if sys.platform == "win32":
            # сначала связь (её чинить без прав), потом режим модема (ему нужно окно прав)
            QTimer.singleShot(2500, lambda: self.связь_до_работы("запуск"))
            QTimer.singleShot(6000, self.модем_проверить)       # окно уже на экране, клиента ещё нет
        self._кнопки_связи()
        self.s_start.далее.connect(self.анкета_готова)
        self.s_start.отмена.connect(self.go_home)
        self.анкета, self.статус_сделки, self.переклассификация = {}, None, None
        self.sealed = None
        # Android по кабелю: поток чтения, подменяемое в тестах окружение (adb, телефон),
        # связь с телефоном после чтения (для теста на нём и уборки) и адрес страницы теста
        self.android, self.android_окр, self._android_связь = None, None, None
        self.ссылка_теста = ""
        self.обновление = None
        self.обновление_ставится = False
        self.закрыты = False                     # сервер закрыл эту машину или точку
        # Установка уже идёт — второй раз начинать нельзя. Скачивание и подмену папки
        # запускают два разных места: опрос раз в 15 минут и кнопка «повторить» после
        # неудачи. Без этой отметки два потока пишут в один и тот же архив и дважды
        # подменяют папку программы — проверено на пробе, оба скачивания стартуют.
        self.обновление_идёт = False
        # Ожидание свободной минуты: свой таймер, а не QTimer.singleShot. Отложенный вызов
        # переживает закрытие окна и лезет в разрушенные экраны — именно так на точке
        # выскакивает «Internal C++ object already deleted» в момент закрытия смены.
        #
        # Таймер ПОВТОРЯЮЩИЙСЯ, и это не мелочь. Одноразовый нельзя перезапустить из его же
        # обработчика: Qt останавливает его уже после возврата из слота и перезапуск
        # отменяет. На пробе это выглядело так: касса один раз посмотрела, занята ли точка,
        # и больше не возвращалась — а отметка «ставим обновление» осталась. Сделки она
        # после этого не давала начать совсем, и обновление не ставила тоже: точка стояла
        # мёртвой до перезапуска.
        self.перезапуск_жду = QTimer(self)
        self.перезапуск_жду.setInterval(5000)
        self.перезапуск_жду.timeout.connect(self._перезапустить_когда_свободно)
        self.обновление_жду = QTimer(self)
        self.обновление_жду.setInterval(5000)
        self.обновление_жду.timeout.connect(self._ставить_обновление_когда_свободно)
        self.обновление_молчок = ""          # о какой беде со связью уже писали в журнал
        self.токен_обновления_ругали = False   # про негодный токен — одна строка за запуск
        self.перезапуск_велели = False       # администратор велел перезапуститься
        self.s_work.отправить.connect(self.отправить_в_оценку)
        self.s_work.исход.connect(self.исход_сделки)
        self.s_work.продолжить_сделку.connect(self._клиент_вернулся)
        self.s_work.заново.connect(self.go_home)
        self.s_work.печать.connect(self.напечатать_чек)
        self.s_work.пропустить_apple.connect(self.on_skip_apple)
        self.s_work.новый_код.connect(self.новый_код_медиа)
        self.s_work.новый_тест.connect(self.новый_код_теста)
        self.s_work.перепроверить.connect(self.перепроверить_телефон)
        self.s_work.проверки_руками.connect(self._руками_отметили)
        self.s_work.сверка_деталей.connect(self._сверка_изменилась)
        self.s_work.цвет_выбрали.connect(self._цвет_выбрали)
        self.s_work.объём_выбрали.connect(self._объём_выбрали)
        self.s_work.ручная_оценка.connect(self._отдать_человеку)
        # лоток — другая строка прайса («(Esim)»): сняли галочку — цену спрашиваем заново
        self.s_work.лоток.toggled.connect(lambda _=False: self._цена_пересчитать())
        # Результат теста приходит из потока мини-сервера, а не из потока окна: сигнал
        # переносит его в поток Qt сам, трогать виджеты из чужого потока нельзя.
        self.тест_приехал.connect(self._тест_с_телефона)
        self.код_медиа = ""
        self.код_теста = ""
        # Коды теста этой сделки. «Другой код» прежние не отменяет, пока результата нет:
        # клиент мог открыть страницу по прошлому QR, и пройденный на ней тест терять нельзя.
        self.коды_теста = []
        self.тест_телефона = {}
        self.тест_через_сервер = False
        self._тест_спрашиваем = False
        self._закрываемся = False            # окно закрывают: ответы потоков уже не нужны
        self.тест_опрос = QTimer(self)
        self.тест_опрос.timeout.connect(self._спросить_тест)
        # Фото и видео сотрудник шлёт боту, а не нам: в базу Оценки с точки хода нет.
        # Поэтому про них спрашиваем сервер — он стоит рядом с ней и видит их.
        self._медиа_спрашиваем = False
        self.медиа_опрос = QTimer(self)
        self.медиа_опрос.timeout.connect(self._спросить_медиа)
        self.веб_телефона = phoneweb.запустить(int(cfg.get("phone_test_port") or phoneweb.ПОРТ))
        if self.веб_телефона is None:
            log_line(f"тест на телефоне: порт {cfg.get('phone_test_port') or phoneweb.ПОРТ} "
                     "и четыре следующих заняты — теста на телефоне не будет")
        elif phoneweb.текущий_порт() != int(cfg.get("phone_test_port") or phoneweb.ПОРТ):
            log_line(f"тест на телефоне: порт занят, взяли {phoneweb.текущий_порт()}")
        self.сделка, self.кабель = {}, NO_DEVICE
        self._ждём_сделку = False        # посылка у бота, ждём от него номер сделки
        self.return_timer = QTimer(self)
        self.return_timer.setSingleShot(True)
        self.return_timer.timeout.connect(self.go_home)
        self.poller = Poller(self)
        self.poller.tick.connect(self.on_tick)
        self.poller.start()
        self.net = NetThread(self.client, cfg, self)
        self.net.status.connect(self.on_net)
        self.net.команда.connect(self._команда_с_сервера)
        self.net.start()
        QShortcut(QKeySequence("Escape"), self, activated=self.toggle_fullscreen)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)
        QShortcut(QKeySequence("Ctrl+Shift+A"), self, activated=self.открыть_меню)
        if not self.client.enabled:
            # первый запуск: токена нет, и спрашиваем сразу — без него программа пустая
            self.show_screen(self.s_token)
            self.спросить_точки()
            log_line("токен точки не задан — ждём выбора точки на экране")
        elif not cfg.get("_настройки_с_сервера"):
            self.s_main.set_status("Настройки с сервера ещё не получены", ok=False)
        self._try_server_config()
        self._убрать_старое()
        self._выгрузить_архив()
        self._проверить_обновление()
        # Спрашиваем про новую сборку не только при запуске. Кассу на точке не
        # перезапускают неделями, и всё это время она работает на старой: именно так
        # исправленная ошибка жила на части точек (владелец, 25.11.2026 — «пусть сама
        # обновится, независимо от того, перезапускали ли софт»).
        минут = max(3, int(cfg.get("update_check_minutes") or 15))
        self.обновление_опрос = QTimer(self)
        self.обновление_опрос.timeout.connect(self._проверить_обновление)
        self.обновление_опрос.start(минут * 60_000)

    # ---------- служебное ----------
    def show_screen(self, w):
        сменился = self.stack.currentWidget() is not w
        self.stack.setCurrentWidget(w)
        self.host.set_bg(ui.C["ground"])
        if сменился and self.isVisible():
            self.host.проявить()

    def _убрать_старое(self):
        """Старые оценки с диска — при запуске и в фоне: их бывает много, а экран ждать
        не должен. Кончившийся диск на точке останавливает приём совсем."""
        дней = self.cfg.get("keep_days", 90)

        def job():
            убрано = убрать_старое(дней)
            if убрано:
                log_line(f"уборка: удалено {убрано} старше {дней} дней")
            return убрано
        self._run(job)

    def _выгрузить_архив(self):
        """Слепки — в закрытый чат Telegram: объезжать точки и собирать папки руками никто
        не станет. Уходят эталоны, полные слепки — только если включили."""
        from pintel_core.external import tg_upload
        cfg = self.cfg
        токен, чат = cfg.get("ocenka_bot_token"), cfg.get("archive_chat_id")
        if not (токен and чат):
            return
        точка = cfg.get("point") or ""

        def job():
            итог = tg_upload.догнать(токен, чат, os.path.join(data_dir(), "эталоны"),
                                     os.path.join(data_dir(), "cache", "архив_эталоны.json"),
                                     "эталон_*.zip", подпись=точка)
            if cfg.get("archive_snapshots"):
                полные = tg_upload.догнать(токен, чат, os.path.join(data_dir(), "out"),
                                           os.path.join(data_dir(), "cache", "архив_слепки.json"),
                                           os.path.join("*", "snapshot.json"), подпись=точка)
                итог["ушло"] += полные["ушло"]
                итог["ошибка"] = итог["ошибка"] or полные["ошибка"]
            if итог["ушло"] or итог["ошибка"]:
                log_line(f"архив: ушло {итог['ушло']}, осталось {итог['осталось']}"
                         + (f", {итог['ошибка']}" if итог["ошибка"] else ""))
            return итог
        self._run(job)

    def _проверить_обновление(self):
        """Есть ли свежая сборка. Спрашиваем при запуске и дальше по кругу.

        Подменять программу посреди сделки нельзя, поэтому найденное обновление сначала
        закрывает НОВУЮ работу, а ставится в первую же свободную минуту."""
        from . import updater
        cfg = self.cfg
        if not cfg.get("update_repo") or self.обновление_ставится or self.обновление_идёт:
            return
        # Имя архива выбирает сама программа: настройка на сервере одна на все точки, а
        # касса бывает windows-овая и маковская — чужой архив поставить нельзя.
        self._run(lambda: updater.проверить(cfg["update_repo"], cfg["update_token"],
                                            updater.архив_этой_системы(cfg.get("update_asset"))),
                  ok=self._обновление_найдено, err=self._обновление_не_спросилось)

    def _обновление_не_спросилось(self, текст):
        self._обновление_молча("обновление: не спросили у GitHub — " + текст)

    def _обновление_молча(self, строка):
        """Одна строка на причину, а не на проверку.

        Спрашиваем GitHub каждые 15 минут, и ответ почти всегда один и тот же: «уже
        последняя». В журнал точки это легло бы 96 строками в сутки с каждой кассы, а
        журнал читают глазами — ровно в таком шуме и тонет настоящая беда (24.11.2026,
        571 трассировка за 10 дней). Пишем только смену причины."""
        if строка != self.обновление_молчок:
            self.обновление_молчок = строка
            log_line(строка)

    def _обновление_найдено(self, итог):
        """Нашлась новая сборка — ставим сами, не спрашивая и не дожидаясь перезапуска.

        Оценщику некогда следить за версиями, а работать на точке на старой сборке нельзя:
        именно из-за этого исправленная ошибка неделями жила на части точек. Поэтому с этой
        секунды касса не берёт новую работу, а подменяется в первую же свободную минуту —
        посреди сделки программу менять нельзя, телефон клиента уже на кабеле."""
        if self.обновление_ставится or self.обновление_идёт:
            return          # уже нашли и ставим: запоздавший ответ прошлой проверки ничего
                            # не меняет. Раньше он стирал найденную сборку, а отметка
                            # «ставим» оставалась — и точка замирала совсем (проба).
        if (итог or {}).get("токен_не_принят") and not self.токен_обновления_ругали:
            # Своя отметка, а не `_обновление_молча`: там одна строка на ПОСЛЕДНЮЮ причину, и
            # эта с «уже последняя» ходили бы по кругу — две строки в журнал каждые 15 минут.
            self.токен_обновления_ругали = True
            log_line("обновление: токен в настройках не принят — спросили GitHub без него, "
                     "сборки берём и так; токен из настроек точки пора убрать")
        self.обновление = итог if (итог or {}).get("есть") else None
        if self.обновление:
            log_line("обновление: доступно " + str(итог.get("тег")) + " — ставим сами")
            self.обновление_ставится = True
            self.обновление_молчок = ""
            self.s_main.set_status(f"Обновление {итог.get('тег')} — программа перезапустится",
                                   ok=True)
            self._ставить_обновление_когда_свободно()
        elif (итог or {}).get("почему"):
            self._обновление_молча("обновление: " + str(итог["почему"]))

    def _свободны_для_обновления(self) -> bool:
        """Можно ли подменить программу прямо сейчас: никого не держим.

        Сделка, чтение телефона и режим обновления с аппаратом на кабеле — не время:
        подмена закрывает программу, и работа сотрудника пропала бы вместе с ней."""
        if self.state == "idle":
            return True
        if self.state in ("ms_wait", "ms_link"):
            return self.кабель != READY            # телефона на кабеле нет
        return False

    def _ставить_обновление_когда_свободно(self):
        """Ждём свободную минуту и ставим. Новую работу в это время не начинаем."""
        if not self.обновление:
            # Ставить нечего — и держать точку не за что. Отметку снимаем сами: касса,
            # которая не берёт работу и не обновляется, хуже старой сборки.
            self.обновление_жду.stop()
            self.обновление_ставится = False
            return
        if not self.обновление_ставится or self.обновление_идёт:
            self.обновление_жду.stop()
            return
        if self._свободны_для_обновления():
            self.обновление_жду.stop()
            if self.stack.currentWidget() is not self.s_main:
                self.show_screen(self.s_main)      # экран обновления видно всем
            self.обновиться()
            return
        self.s_main.set_status("Есть новая версия — поставим, как только закончите сделку",
                               ok=False)
        if not self.обновление_жду.isActive():     # один таймер, сколько бы раз ни позвали
            self.обновление_жду.start()

    def обновиться(self):
        """Скачать и подменить папку. Программа после этого закрывается — её запустит
        обратно сам сценарий подмены."""
        from . import updater
        if not self.обновление or self.обновление_идёт or not self._свободны_для_обновления():
            return
        self.обновление_идёт = True
        тег, cfg = self.обновление["тег"], self.cfg
        self.s_main.показать_обновление("Скачиваем…", занято=True)

        def job():
            архив = os.path.join(data_dir(), "update", f"{тег}.zip")
            updater.скачать(self.обновление["url"], cfg["update_token"], архив)
            новая = updater.распаковать(архив, os.path.join(data_dir(), "update", тег))
            установлена = updater.папка_программы(config.app_dir())   # на маке это весь .app
            updater.перенести_своё(установлена, новая)   # чужое рядом с exe не теряем
            exe = sys.executable if getattr(sys, "frozen", False) else os.path.join(
                установлена, updater.EXE)
            return updater.применить(новая, установлена, exe, os.path.join(data_dir(), "update"))

        self._run(job, ok=self._обновление_готово, err=self._обновление_сорвалось)

    def _обновление_готово(self, путь):
        log_line("обновление: запущен сценарий подмены " + str(путь))
        self.s_main.показать_обновление("Перезапуск…", занято=True)
        QTimer.singleShot(1200, self.close)        # дать сценарию стартовать

    def _обновление_сорвалось(self, текст):
        """Сорвалось — работаем на текущей версии.

        Запирать точку нельзя: пропал интернет или прилёг GitHub — выкуп на всех точках
        встанет, а это дороже старой сборки. Кнопка остаётся: повторить можно руками."""
        self.обновление_ставится = self.обновление_идёт = False
        log_line("обновление не удалось: " + текст)
        self.s_main.показать_обновление("Обновить программу — не вышло, повторить")
        self.s_main.b_обновить.setEnabled(True)
        self.s_main.set_status("Обновиться не вышло — работаем на этой версии", ok=False)

    def _try_server_config(self, приказ: bool = False):
        """Спросить сервер про точку и сроки. Заодно это первый выход на связь: если токена
        ещё нет, киоск здесь же привяжется сам.

        Виджеты трогаем только в слоте: раньше настройки сервера раскладывались прямо в
        рабочем потоке, а Qt этого не прощает. Пока сервер не был настроен ни на одной
        точке, ветка не выполнялась вовсе — теперь она выполняется при каждом запуске."""
        self._run(self.client.config, ok=lambda c: self._настройки_сервера(c, приказ=приказ),
                  err=lambda e: log_line(f"сервер не ответил на запрос настроек: {e}"))

    def _настройки_сервера(self, c, приказ: bool = False):
        """Сервер прислал настройки: кладём их в копию и раскладываем по экранам.

        Надпись в углу берётся отсюда же, из имени точки в базе: раньше её писали в файле
        на каждой машине, и совпадала она с базой только на честном слове."""
        c = c or {}
        новые = config.сохранить_настройки(c.get("настройки") or {})
        if c.get("точка_id"):
            # сервер говорит, какой точке принадлежит токен: это и есть id магазина в Оценке
            self.cfg["point_id"] = c["точка_id"]
            config.запомнить_токен(self.client.token, c["точка_id"])
        # Пустое значение с сервера — это «ещё не заполнили», а не «сотри то, что есть».
        # Иначе первая же точка, обновившись раньше, чем настройки завели в базе, осталась
        # бы без бота Оценки и не смогла отправить сделку.
        #
        # Но если настройки перечитать ВЕЛЕЛИ из административной программы, пустое — это
        # решение человека, и применить его надо сразу. 30.11.2026 очищенный токен
        # обновления доходил только со второго запуска программы, и четырнадцать точек
        # просили закрыть-открыть кассу дважды по телефону.
        self.cfg.update(новые if приказ else
                        {k: v for k, v in новые.items() if v not in ("", None)})
        точка = новые.get("point") or c.get("точка") or ""
        for экран in (self.s_main, self.s_start, self.s_work):
            экран.set_point(точка)
        self.s_main.set_status(f"Готов к работе · {точка}" if точка else "Готов к работе", ok=True)
        if self.stack.currentWidget() is self.s_token:
            self.show_screen(self.s_main)

    # ---------- токен точки и меню администратора ----------
    def спросить_точки(self):
        """Список точек для первого экрана. Точка — это магазин Оценки, список приходит с
        сервера с теми же id, поэтому сотрудник выбирает знакомое название."""
        self._run(self.client.точки, ok=self.s_token.показать_точки,
                  err=lambda e: (self.s_token.показать_точки([]), log_line(f"точки не пришли: {e}")))

    def новый_токен(self, point_id, токен=None):
        """Точку выбрали, токен ввели. Проверяем сразу: сказать «не подошёл» надо здесь, а
        не молчанием на первом же аппарате.

        Из меню администратора приходит только токен — точку там не меняют, она определяется
        самим токеном."""
        if токен is None:
            point_id, токен = self.cfg.get("point_id"), point_id
        токен = str(токен or "").strip()
        if not токен:
            return
        config.запомнить_токен(токен, point_id)
        self.client.сменить_токен(токен)
        self.cfg["token"], self.cfg["point_id"] = токен, point_id
        self._run(self.client.config, ok=self._токен_подошёл, err=self._токен_не_подошёл)

    def _токен_подошёл(self, c):
        log_line(f"токен принят, точка «{(c or {}).get('точка') or '—'}»")
        self._настройки_сервера(c)
        if self.stack.currentWidget() is self.s_admin:
            self.s_admin.ответ.setText("Токен принят: " + ((c or {}).get("точка") or "точка без имени"))
            self.s_admin.показать(self._сведения())

    def _токен_не_подошёл(self, текст):
        log_line(f"токен не подошёл: {текст}")
        if self.stack.currentWidget() is self.s_admin:
            self.s_admin.ответ.setText("Не подошёл: " + str(текст))
        else:
            self.s_token.сказать("Не подошёл: " + str(текст))

    def _сведения(self) -> dict:
        return {"Сервер": self.client.base or "—",
                "Точка": f"{self.cfg.get('point') or 'сервер ещё не ответил'}"
                         + (f" (id {self.cfg['point_id']})" if self.cfg.get("point_id") else ""),
                "Этот компьютер": self.client.машина(),
                "Токен": (self.client.token[:6] + "…") if self.client.token else "не задан",
                "Версия": __version__,
                "Оценок в очереди": self.client.queued(),
                "Не принято сервером": self.client.rejected(),
                "Бот Оценки": self.cfg.get("ocenka_bot") or "не задан",
                **({"Режим модема iPhone": {tether.НЕТ: "драйвера нет",
                                            tether.ВКЛЮЧЁН: "включён — отключите",
                                            tether.ОТКЛЮЧЁН: "отключён"}.get(tether.драйвер(),
                                                                             "не прочитан")}
                   if sys.platform == "win32" else {})}

    def открыть_меню(self):
        if self.stack.currentWidget() is self.s_token:
            return                                   # сначала токен, меню потом
        self.s_admin.показать(self._сведения())
        self._экран_до_меню = self.stack.currentWidget()
        self.show_screen(self.s_admin)

    def закрыть_меню(self):
        назад = getattr(self, "_экран_до_меню", None) or self.s_main
        self.show_screen(назад if назад is not self.s_admin else self.s_main)

    def _run(self, fn, ok=None, err=None):
        """Сетевое действие в отдельном потоке.

        `ok` и `err` подключаются ДО запуска: быстрая задача успевает закончиться раньше,
        чем вызывающий успеет подписаться, и тогда результат теряется вовсе. На опросе
        теста это ловится сразу, на медленной отправке сделки — раз в сто прогонов."""
        t = Task(fn, self)
        if ok is not None:
            t.ok.connect(self._если_живы(ok))
        if err is not None:
            t.err.connect(self._если_живы(err))
        self.tasks = [x for x in self.tasks if x.isRunning()] + [t]
        t.start()
        return t

    def _если_живы(self, вызвать):
        """Обёртка ответа из потока: после закрытия окна его не зовём.

        Поток мог ответить ровно тогда, когда экраны уже разрушаются. Тогда обработчик
        лезет в удалённый слой Qt и падает: «Internal C++ object (QVBoxLayout) already
        deleted». Для PySide это необработанная ошибка в слоте, и на точке она выскакивает
        окном в момент закрытия смены. Ответ в такую минуту никому не нужен — его и роняем.
        """
        def дошло(*аргументы):
            if self._закрываемся:
                return
            вызвать(*аргументы)
        return дошло

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def closeEvent(self, e):
        # Сначала флаг, потом всё остальное: ответы потоков, пришедшие во время закрытия,
        # до экранов уже не доходят (см. `_если_живы`).
        self._закрываемся = True
        self._прервано()
        for часы in (self.медиа_опрос, self.тест_опрос):
            часы.stop()
        self.poller.stop()
        self.net.stop()
        if self.pipeline and self.pipeline.isRunning():
            self.pipeline.cancel.set()
            self.pipeline.остановить_слушателя()
        for t in (self.poller, self.net, self.pipeline, self.sealed, *self.tasks):
            if t is not None and t.isRunning():
                t.wait(3000)                     # иначе Qt ругается «Destroyed while thread is still running»
        super().closeEvent(e)

    # ---------- события ----------
    def on_net(self, ok, text):
        # «Отключён администратором» — не обрыв связи, а решение человека, и на экране это
        # должно читаться именно так: сотрудник иначе будет перетыкать кабель и звонить в
        # поддержку, пока точка стоит.
        self.закрыты = (not ok) and ("отключ" in text.lower())
        if self.закрыты:
            self.s_main.set_status(text, ok=False)
            return
        if self.state == "idle" and self.client.enabled:
            self.s_main.set_status("Готов к работе" if ok else f"Автономно: {text}", ok=ok)

    def _команда_с_сервера(self, команда):
        """Что велел администратор из своей программы."""
        log_line("команда с сервера: " + str(команда))
        if команда == "обновиться":
            self.обновление_молчок = ""      # про эту проверку в журнал написать стоит
            self._проверить_обновление()
        elif команда == "настройки":
            self._try_server_config(приказ=True)
        elif команда == "перезапуститься":
            self.перезапуск_велели = True
            self._перезапустить_когда_свободно()

    def _перезапустить_когда_свободно(self):
        """Перезапуск по приказу — в первую свободную минуту, как и обновление.

        Посреди сделки программу закрывать нельзя: телефон клиента на кабеле, а работа
        сотрудника пропала бы вместе с окном."""
        if not self.перезапуск_велели or self.обновление_идёт or self.обновление_ставится:
            self.перезапуск_жду.stop()       # обновление и так поднимет программу заново
            return
        if not self._свободны_для_обновления():
            self.s_main.set_status("Перезапуск по команде — как только закончите сделку",
                                   ok=False)
            if not self.перезапуск_жду.isActive():
                self.перезапуск_жду.start()   # один таймер, сколько бы раз ни позвали
            return
        self.перезапуск_жду.stop()
        self.перезапуск_велели = False
        from . import updater
        установлена = updater.папка_программы(config.app_dir())
        exe = sys.executable if getattr(sys, "frozen", False) else os.path.join(
            установлена, updater.EXE)
        try:
            updater.перезапустить(exe, установлена, os.path.join(data_dir(), "update"))
        except Exception as беда:                                # noqa: BLE001
            log_line(f"перезапуск не вышел: {type(беда).__name__}: {беда}")
            self.s_main.set_status("Перезапуск не вышел — работаем дальше", ok=False)
            return
        log_line("перезапуск по команде администратора")
        if self.stack.currentWidget() is not self.s_main:
            self.show_screen(self.s_main)
        self.s_main.показать_обновление("Перезапуск…", занято=True)
        QTimer.singleShot(1200, self.close)   # дать сценарию стартовать

    # ---------- связь с iPhone: служба Apple ----------
    ОСМОТР_НЕ_ЧАЩЕ_С = 30.0

    def связь_до_работы(self, повод):
        """Посмотреть на связь и, что можно, починить ДО работы — при запуске программы и
        перед каждой проверкой телефона.

        Раньше связь чинилась только после отказа и только по кнопке: сотрудник узнавал, что
        служба Apple молчит или драйвер iPhone снесён, когда клиент уже стоял у кассы, а
        телефон уже не прочитался. Здесь прав администратора и окон Windows нет — что своими
        силами не вышло, показываем кнопкой. Работу не останавливаем: ошибка проверки хуже
        ошибки чтения, а шаг подключения всё равно скажет правду."""
        if sys.platform != "win32" or self._связь_не_чиним:
            return
        if self._осматриваем_связь or self._чиним_связь:
            return                               # уже смотрим или человек чинит сам
        сейчас = time.monotonic()
        if сейчас - self._связь_осмотрена_в < self.ОСМОТР_НЕ_ЧАЩЕ_С:
            return
        self._связь_осмотрена_в = сейчас
        self._осматриваем_связь = True
        self._run(apple_service.осмотр,
                  ok=lambda пара: self._связь_осмотрели(повод, пара),
                  err=lambda текст: self._связь_осмотрели(повод, (apple_service.НЕ_ВЫШЛО, str(текст))))

    def _связь_осмотрели(self, повод, пара):
        итог, строка = пара
        self._осматриваем_связь = False
        log_line(f"связь до работы ({повод}): {строка}")
        if self._чиним_связь:
            # Пока мы смотрели, сотрудник нажал «Починить связь» — экран и кнопки теперь за
            # починкой. Свой итог дописываем только в журнал: он уже устарел.
            return
        self._связь_не_чиним = итог == apple_service.НЕ_WINDOWS
        if self._связь_не_чиним:
            self._кнопки_связи()                       # не Windows — кнопке здесь не место
            return
        if итог == apple_service.ГОТОВО:
            self._связь_вернулась()
            return
        # дальше только с правами: это окно Windows, и жать его человеку, а не нам
        self._связь_пробовали = True
        self._кнопки_связи("Починить связь с iPhone")
        if self.state == "idle":
            self.s_main.set_status(apple_service.ЧЕЛОВЕКУ.get(итог, итог), ok=False)

    def _связь_пропала(self):
        """Служба Apple молчит. Первый раз за сбой поднимаем её сами и молча — на запуск
        остановленной службы прав не нужно. Не вышло — показываем кнопку: дальше идёт
        установка или перезапуск, а это уже окно Windows «Разрешить?»."""
        if self._чиним_связь or self._осматриваем_связь or self._связь_не_чиним:
            return                               # уже чиним или смотрим — второй раз незачем
        if not self._связь_пробовали:
            self._связь_пробовали = True
            self._чиним_связь = True
            self._run(apple_service.починить, ok=self._связь_молча,
                      err=lambda текст: self._связь_молча(apple_service.НЕ_ВЫШЛО))
            return
        self._кнопки_связи("Починить связь с iPhone")

    def _связь_молча(self, итог):
        self._чиним_связь = False
        self._связь_не_чиним = итог == apple_service.НЕ_WINDOWS
        if self._связь_не_чиним:
            self._кнопки_связи()                       # не Windows — кнопке здесь не место
        log_line(f"связь: служба Apple молчит, попытка без прав — {итог}")

    def _связь_вернулась(self):
        if self._связь_пробовали and not self._чиним_связь:
            self._связь_пробовали = False
            self._кнопки_связи()

    def _кнопки_связи(self, текст="", занято=False):
        """Кнопка «Починить связь» на экране ожидания и на экране сделки. Без текста — её
        обычный вид: на Windows она есть всегда, в остальных случаях спрятана."""
        if not текст and self._связь_всегда and not self._связь_не_чиним:
            текст = "Починить связь с iPhone"
        self.s_main.показать_починку(текст, занято=занято)
        # на экране сделки кнопка стоит на странице шагов проверки: телефон прочитан — страница
        # сменилась, и кнопка ушла вместе с ней
        # и кнопка там узкая: в ней короткое «Чиним связь…», а что именно происходит —
        # строкой под колонками (см. _связь_идёт)
        self.s_work.показать_починку(bool(текст), занято=занято, текст="Чиним связь…" if занято else "")

    def _связь_идёт(self, текст):
        """Ход починки из потока: что происходит, сотрудник видит там, где нажал."""
        self._кнопки_связи(текст, занято=True)
        if self.state != "idle":
            self.s_work.сказать(текст, беда=False)

    def починить_связь(self):
        """Кнопка «Починить связь»: запустить службу Apple, нет её — скачать и поставить,
        отвечает, а телефон не виден — перезапустить. По кнопке служба перезапускается
        всегда: ответ «связь работает» человеку, у которого телефон не читается, — отказ."""
        if self._чиним_связь:
            return
        self._чиним_связь = True
        self._кнопки_связи("Чиним связь…", занято=True)
        self._run(lambda: apple_service.обеспечить(сказать=self.связь_сказала.emit, принудительно=True),
                  ok=self._связь_починили,
                  err=lambda текст: self._связь_починили((apple_service.НЕ_ВЫШЛО, текст)))

    def _связь_починили(self, пара):
        итог, текст = пара
        self._чиним_связь = False
        log_line(f"связь: починка по кнопке — {итог}: {текст}")
        готово = итог == apple_service.ГОТОВО
        self.s_main.set_status(текст, ok=готово)
        if self.state != "idle":
            self.s_work.сказать(текст, беда=not готово)
        self._кнопки_связи("" if готово else "Починить связь с iPhone — повторить")

    # ---------- режим модема iPhone ----------
    МОДЕМ_ПОСЛЕ_ОТКАЗА_ДНЕЙ = 7

    def _модем_отметка(self) -> str:
        return os.path.join(data_dir(), "cache", "режим_модема_отказ.txt")

    def модем_проверить(self, сам=True):
        """Драйвер режима модема iPhone на этом компьютере включён — отключаем его: одно окно
        Windows «Разрешить?». Телефон клиента с включённым режимом модема иначе становится
        сетью кассы (см. `tether`).

        `сам` — касса спрашивает сама: при запуске и после сделки, в которой увидела телефон
        сетью. Тогда только в простое, раз за запуск, а после отказа — не раньше чем через
        неделю. По кнопке в меню администратора — всегда и сразу."""
        if self._модем_идёт or sys.platform != "win32":
            return
        if сам:
            if not self.cfg.get("modem_off", True) or self._модем_спрашивали:
                return
            if self.state != "idle" or self.stack.currentWidget() is not self.s_main:
                QTimer.singleShot(60_000, self.модем_проверить)  # идёт сделка — позже
                return
        self._модем_идёт = True
        self._run(lambda: self._модем_работа(сам), ok=self._модем_итог,
                  err=lambda текст: self._модем_итог((tether.НЕ_ВЫШЛО, str(текст))))

    def _модем_работа(self, сам):
        """В потоке: посмотреть на драйвер и, если он включён, отключить. → (итог, текст)."""
        что = tether.драйвер()
        if что not in (tether.ВКЛЮЧЁН, tether.НЕ_ЗНАЕМ):
            return "тихо", что
        if сам:
            try:
                дней = (time.time() - os.path.getmtime(self._модем_отметка())) / 86400
                if дней < self.МОДЕМ_ПОСЛЕ_ОТКАЗА_ДНЕЙ:
                    return "тихо", "включён, в правах недавно отказали"
            except OSError:
                pass
        self.модем_сказал.emit("Отключаем режим модема iPhone на этом компьютере — "
                               "Windows спросит разрешение, нажмите «Да»")
        return tether.обеспечить()

    def _модем_идёт_текст(self, текст):
        if self.state == "idle":
            self.s_main.set_status(текст, ok=True)
        if self.stack.currentWidget() is self.s_admin:
            self.s_admin.ответ.setText(текст)

    def _модем_итог(self, пара):
        итог, текст = пара
        self._модем_идёт = False
        if итог == "тихо":
            log_line(f"режим модема: драйвер {текст}")
            текст = {tether.НЕТ: "Драйвера режима модема на этом компьютере нет — отключать нечего.",
                     tether.ОТКЛЮЧЁН: tether.ЧЕЛОВЕКУ[tether.ГОТОВО],
                     tether.НЕ_ЗНАЕМ: tether.ЧЕЛОВЕКУ[tether.НЕ_ЗНАЕМ]}.get(текст, "")
        else:
            self._модем_спрашивали = True
            log_line(f"режим модема: {итог} — {текст}")
            try:
                if итог == tether.НУЖНЫ_ПРАВА:
                    os.makedirs(os.path.dirname(self._модем_отметка()), exist_ok=True)
                    open(self._модем_отметка(), "w", encoding="utf-8").write(datetime.now().isoformat())
                elif итог == tether.ГОТОВО and os.path.isfile(self._модем_отметка()):
                    os.remove(self._модем_отметка())
            except OSError:
                pass
            if self.state == "idle":
                self.s_main.set_status(текст, ok=итог == tether.ГОТОВО)
        if текст and self.stack.currentWidget() is self.s_admin:
            self.s_admin.ответ.setText(текст)
            self.s_admin.показать(self._сведения())

    def _модем_замечен_у_телефона(self, адрес):
        """Телефон в этой сделке стал сетью кассы: после сделки спросим права и отключим."""
        self._модем_замечен = True
        self._модем_спрашивали = False

    def on_tick(self, state, detail, count):
        self.net.device_state = state
        self.кабель = state
        if state == NO_DRIVER:
            self._связь_пропала()
        else:
            self._связь_вернулась()
        if self.state == "idle":
            if state == NO_DRIVER:
                if not self._чиним_связь:
                    self.s_main.set_status("Нет связи с iPhone — служба Apple не отвечает", ok=False)
                self.s_main.set_device("nodriver")
            elif state == READY and count:
                self.s_main.set_device("found")
            elif state == NO_DEVICE:
                self.wait_unplug = False
                self.s_main.set_device("wait")
                if self.client.enabled and self.client.online:
                    self.s_main.set_status("Готов к работе", ok=True)
        elif self.state in ("link", "intake", "ms_link"):
            # привязка и анкета ещё не пройдены: кабель подключили — ждём, читать телефон рано
            if state == NO_DEVICE:
                self.wait_unplug = False
        elif self.state == "ms_wait":
            # режим обновления: телефон со склада подключили — читаем
            if state == NO_DEVICE:
                self.wait_unplug = False
            elif state == READY and count and not self.wait_unplug:
                self.мс_читать()
        elif self.state == "ms_scan":
            if state == NO_DEVICE and self.pipeline:
                self.pipeline.cancel.set()
                self.pipeline.остановить_слушателя()
                self.wait_unplug = False
                self.мс_ждать("Телефон отключили. Подключите снова — проверка начнётся заново.")
        elif self.state == "ms_view":
            # товар показан, но не подтверждён — экран остаётся: подтвердить можно и без кабеля.
            # Записано или не получилось — телефон отключили, значит, ждём следующий.
            if state == NO_DEVICE:
                self.wait_unplug = False
                if self.s_ms.состояние in ("записано", "беда") and not self._мс_запрос:
                    self.мс_ждать()
        elif self.state == "work":
            # окно уже открыто: телефон подключили — начинаем читать, отключили — ждём следующий.
            # Запечатанный кабелем не читается вовсе.
            if state == NO_DEVICE:
                self.wait_unplug = False
            elif (state == READY and count and not self.wait_unplug and not self.last
                  and self.анкета.get("состояние") != "новый"
                  and self.анкета.get("платформа") != "android"):
                self.start_check()
        elif self.state == "scanning":
            if state == NO_DEVICE and self.pipeline:
                self.pipeline.cancel.set()
                self.pipeline.остановить_слушателя()   # телефона нет — ломиться к нему незачем
                self.s_work.set_trouble("Телефон отключили. Подключите снова — проверка начнётся заново.")
                self.state = "work"

    def start_check(self, заново=False):
        if self.pipeline and self.pipeline.isRunning():
            self.pipeline.cancel.set()
            self.pipeline.остановить_слушателя()       # канал к телефону освобождаем сразу
            self.pipeline.wait(3000)
        self.state = "scanning"
        self.wait_unplug = True
        self.s_work.set_trouble("Не отключайте кабель. Обычно это занимает около минуты."
                                if заново else
                                "Не отключайте кабель. Смотрим, не проверяли ли этот телефон "
                                "только что.")
        self.pipeline = Pipeline(self.cfg, self.client, self, заново=заново)
        self.pipeline.status.connect(self.on_link_status)
        self.pipeline.step.connect(self.s_work.set_step)
        self.pipeline.apple_prompt.connect(self.s_work.show_prompt)
        self.pipeline.apple_открыт.connect(self.s_work.apple_раздел_открыт)
        self.pipeline.прошлая.connect(self.прошлая_проверка)
        self.pipeline.done.connect(self.on_done)
        self.pipeline.history.connect(self.on_history)
        self.pipeline.failed.connect(self.on_failed)
        self.pipeline.модем.connect(self._модем_замечен_у_телефона)
        self.pipeline.start()

    def on_history(self, result):
        """История Apple пришла после результата — обновляем то, что уже на экране. Вердикт
        мог измениться, значит и состояние сделки пересчитываем."""
        if self.last and result.get("client_id") == self.last.get("client_id"):
            self.last = result
            if self.state == "work":
                self.s_work.показать(result["report"])
                self._классифицировать(result["report"])

    def прошлая_проверка(self, отметка):
        """Проверку взяли готовой: телефон кабелем не перечитывали.

        Писать об этом в журнал обязательно: по нему потом разбирают, почему у сделки
        отчёт получасовой давности, и была ли сверка с живым телефоном."""
        log_line("прошлая проверка: " + str(отметка.get("словами") or "")
                 + "; сверка: " + str(отметка.get("сверка") or "—"))
        self.s_work.set_trouble("Эту модель проверяли " + str(отметка.get("словами") or "недавно")
                                + " — взяли готовую проверку. Нужно перечитать — кнопка слева.")

    def перепроверить_телефон(self):
        """«Проверить телефон заново»: прошлой проверке не верим, читаем аппарат с нуля."""
        if self.state not in ("work", "scanning") or self.анкета.get("состояние") == "новый":
            return
        if self.кабель != READY:
            self.s_work.сказать("Телефона нет на кабеле — перечитывать нечего. Подключите его.")
            return
        log_line("сотрудник просит перечитать телефон заново")
        self.last = None
        self.s_work.снова_проверка()
        self.start_check(заново=True)

    def on_link_status(self, state, human):
        if state != READY:
            self.s_work.set_step("connect", "run", human)
            self.s_work.set_trouble(human)
        else:
            self.s_work.set_trouble("Не отключайте кабель. Обычно это занимает около минуты.")

    def on_skip_apple(self):
        if self.pipeline:
            self.pipeline.skip_apple.set()

    def on_done(self, result):
        if self.state != "scanning":
            return
        self.last = result
        rep = result["report"]
        self.state = "work"
        self.s_work.показать(rep)
        # Детали, про которые Apple смолчала, сверяет сотрудник — по каждой отдельно.
        self.сверка_ответы = {}
        self.s_work.сверить_детали(rep, {})
        self._выгрузить_архив()                    # свежий эталон уедет в архив сам
        # Сделка оформляется при любом вердикте: замена или дефект не отказ, а другое
        # состояние — как у продавца в боте. Что нашёл кабель, видно на плашке и уйдёт
        # админу на ручную оценку вместо автоцены.
        self._классифицировать(rep)
        self._спросить_историю(rep, (result.get("server") or {}).get("id"))
        if not self.код_медиа:                  # код обмена заведён ещё на экране привязки
            self.новый_код_медиа()
        self._цена_пересчитать()
        # С этой секунды клиенту показывают QR теста. Опрос результата обязан идти, что бы
        # ни было с ним до сих пор: заглохший опрос — это тест, пройденный впустую.
        if self.тест_через_сервер and not self.s_work._тест_закрыт() and not self.тест_опрос.isActive():
            self.тест_опрос.start(3000)

    def _руками_отметили(self):
        """Отметку руками поменяли — состояние сделки пересчитываем сразу.

        Отказ по любому пункту (герметик, кнопки, вибрация) — это «Есть видимые дефекты», и
        видеть это сотрудник должен на плашке до отправки, а не узнавать из карточки бота."""
        if self.state == "work":
            self._классифицировать((self.last or {}).get("report") or {})
            self._цена_пересчитать()

    def _спросить_историю(self, rep, ev_id=None):
        """История по IMEI: сделки Оценки, заявки с сайта, наши прошлые проверки.

        Спрашиваем сразу после чтения телефона и в отдельном потоке: это подсказка у стойки,
        и ни ждать её, ни падать из-за неё проверка не должна. Молчание называем словами —
        пустой угол сотрудник прочитает как «аппарат у нас впервые»."""
        пас = (rep or {}).get("паспорт") or {}
        имеи = [x for x in (пас.get("imei"), пас.get("imei2")) if str(x or "").strip()]
        if not имеи:                                   # запечатанный: IMEI взяли с коробки
            имеи = [x for x in (self.анкета.get("imei") or []) if str(x or "").strip()]
        if not имеи:
            self.s_work.set_история({"почему": ["IMEI не прочитался — историю не искали"]})
            return
        if not self.client.enabled:
            self.s_work.set_история({"почему": ["нет токена точки — историю не спросили"]})
            return
        self.s_work.set_история(None)
        # Ответ принимаем только на последний вопрос. Раньше опоздавший ответ менял одну
        # плашку в углу; теперь записи встают окном посреди экрана, и история прошлого
        # телефона, пришедшая в новую сделку, остановила бы её чужими записями.
        self._вопрос_истории += 1
        вопрос = self._вопрос_истории

        def принять(данные, вопрос=вопрос):
            if вопрос == self._вопрос_истории:
                self.s_work.set_история(данные)

        self._run(lambda: self.client.история(имеи, ev_id),
                  ok=принять,
                  err=lambda текст: принять({"почему": [str(текст)]}))

    def _классифицировать(self, rep):
        """Выбор сотрудника до диагностики + отчёт → состояние сделки (phone_status Оценки)."""
        состояние = self.анкета.get("состояние") or "норма"
        было = (self.статус_сделки, self.переклассификация)
        статус, почему = ocenka.переклассифицировать(состояние, rep, self.s_work.ручная)
        self.статус_сделки, self.переклассификация = статус, почему
        кнопка = ocenka.состояние_словами(состояние)
        if почему:
            итог = {ocenka.СТАТУС_РЕМОНТ: "ремонт", ocenka.СТАТУС_ДЕФЕКТ: "дефект"}.get(статус)
            кнопка = ocenka.состояние_словами(итог) if итог else кнопка
            # Пересчёт идёт после каждой отметки руками и каждого ответа теста; в журнал —
            # только перемена, иначе одна причина писалась по 9–10 раз за сделку (11.12.2026).
            if (статус, почему) != было:
                log_line(f"состояние: {состояние} → {статус}: {почему}")
        self.s_work.set_состояние(кнопка, почему or "")

    def on_failed(self, text):
        if self.state != "scanning":
            return
        self.state = "work"
        self.s_work.set_step("connect", "fail", "не удалось")
        self.s_work.set_trouble("Не получилось прочитать телефон: " + text
                                + ". Отключите и подключите кабель заново.")

    # ---------- сделка ----------
    def начать_сделку(self):
        """Сделка начинается с анкеты — состояние и клиент до кабеля, как у продавца в боте
        Оценки. Телефон, подключённый раньше времени, ждёт."""
        if getattr(self, "закрыты", False):
            # Сервер не пускает эту машину: сделка всё равно не создастся, и лучше сказать
            # это сразу, чем после прочитанного телефона и заполненной анкеты.
            self.s_main.set_status("Касса закрыта администратором", ok=False)
            return
        if self.обновление_ставится:            # на старой сборке сделку не начинаем
            self.s_main.set_status("Идёт обновление — подождите, программа перезапустится",
                                   ok=False)
            return
        self.связь_до_работы("перед проверкой")   # чинить связь после отказа — поздно
        self.last = None
        self.сделка, self.анкета = {}, {}
        self._ждём_сделку = False
        self._вопрос_истории += 1               # ответ про прошлый телефон сюда не придёт
        self.статус_сделки = self.переклассификация = None
        self.коды_теста = []                    # коды прошлой сделки в эту не идут
        self.новый_код_теста()                  # свой одноразовый код теста на каждую сделку
        self.s_start.начать()
        self.s_work.начать()
        # Первым делом — чья сделка: QR на экране привязки. Код обмена заводим здесь же, он
        # один на всю сделку: по нему бот узнаёт сотрудника, называет цену и создаёт сделку.
        self.s_link.начать()
        self.state = "link"
        self.новый_код_медиа()
        self.show_screen(self.s_link)

    def _привязка_готова(self, имя):
        """Сотрудник отсканировал QR — сделка его. Идём на анкету."""
        if self.state == "ms_link":
            # режим обновления: привязка одна на весь заход, дальше телефоны идут подряд
            self.привязан, self.сотрудник = True, str(имя or "").strip()
            log_line(f"режим обновления МойСклада: обновляет {self.сотрудник or '(без имени)'}, код {self.код_медиа}")
            self.мс_ждать()
            return
        if self.state != "link":
            return
        self.привязан, self.сотрудник = True, str(имя or "").strip()
        self.s_work.set_привязка(self.сотрудник)
        log_line(f"оценка {self.код_медиа}: привязана к сотруднику {self.сотрудник or '(без имени)'}")
        self.state = "intake"
        self.show_screen(self.s_start)

    # ---------- скрытый режим: обновление товаров МойСклада ----------
    # Телефон лежит на складе, его товар в МойСкладе уже есть, а данных диагностики в карточке
    # нет. В этом режиме касса читает телефон по кабелю, бот Оценки находит товар по IMEI
    # (штрихкод товара — это IMEI) и показывает, что изменится; запись — после подтверждения.
    # Сделок, клиента, теста на телефоне и медиа здесь нет. В МойСклад ходит бот: ключ у него.
    # Запросы идут тем же путём, что и запрос автоцены, ответ приходит тем же опросом.

    def мс_переключить(self):
        """Кнопка в меню администратора: включить режим (выход — на экране самого режима)."""
        if self.мс_режим:
            self.мс_выключить()
            return
        if not self.client.enabled:
            self.s_admin.ответ.setText("Режим обновления работает только через сервер: сначала задайте токен точки.")
            return
        if not self.cfg.get("ocenka_bot"):
            self.s_admin.ответ.setText("В настройках точки не задан бот Оценки — обновлять карточки некому.")
            return
        if self.обновление_ставится:
            # Новую работу на старой сборке не начинаем: программа сейчас подменится.
            self.s_admin.ответ.setText("Идёт обновление программы — она вот-вот перезапустится.")
            return
        if self.pipeline and self.pipeline.isRunning():
            self.pipeline.cancel.set()
            self.pipeline.остановить_слушателя()
        self.мс_режим = True
        log_line("режим обновления МойСклада: включён")
        self.мс_начать()

    def мс_начать(self):
        """Привязка сотрудника — одна на весь заход: карточки обновляются от его имени."""
        from pintel_core.external import ocenka_media
        self.last, self.привязан, self.сотрудник = None, False, ""
        self._мс_запрос, self._мс_товар = "", {}
        self.код_медиа = ocenka_media.новый_код()
        self.state = "ms_link"
        self.s_link.режим("обновление")
        self.s_link.начать()
        self.s_link.показать_код(self.код_медиа,
                                 ocenka_media.ссылка_обновления(self.cfg["ocenka_bot"], self.код_медиа))
        self._медиа_спрашиваем = False
        self.медиа_опрос.start(1500)
        # Код теста заводится не здесь, а когда телефон дочитан (владелец, 19.11.2026):
        # «пока не генерит кьюар для тестов». До диагностики его и показать негде — блок
        # проверок размыт, — а заведённый заранее код прочёл бы не тот аппарат: сотрудник
        # сканирует его телефоном со склада, и результат лёг бы в соседнюю карточку.
        self.коды_теста, self.тест_телефона, self.код_теста = [], {}, ""
        self.тест_через_сервер = False
        self.тест_опрос.stop()                       # тест прошлой сделки в этот режим не идёт
        self.show_screen(self.s_link)

    def мс_ждать(self, почему=""):
        """Ждём следующий телефон со склада."""
        self.state = "ms_wait"
        self.last = None
        self._мс_запрос, self._мс_товар, self._мс_предпросмотр = "", {}, False
        self.медиа_опрос.stop()
        # Отметки прошлого телефона в этот не идут: иначе его тест уедет в чужую карточку.
        # Коды тоже: новый заведём после того, как дочитаем следующий аппарат.
        self._мс_этап = ui_update.ЭТАП_ДИАГНОСТИКА
        self.тест_телефона, self.коды_теста, self.код_теста = {}, [], ""
        self.тест_опрос.stop()
        self.s_ms.сбросить_проверки()
        self.s_ms.set_сотрудник(self.сотрудник)
        self.s_ms.ждать(почему)
        self.show_screen(self.s_ms)
        if self.кабель == READY and not self.wait_unplug:
            self.мс_читать()

    def мс_читать(self):
        """Телефон на кабеле — читаем его так же, как в сделке, всегда заново."""
        if self.pipeline and self.pipeline.isRunning():
            self.pipeline.cancel.set()
            self.pipeline.остановить_слушателя()
            self.pipeline.wait(3000)
        self.state = "ms_scan"
        self.wait_unplug = True
        self.s_ms.читаем()
        self.pipeline = Pipeline(self.cfg, self.client, self, заново=True, отложить_отправку=True)
        self.pipeline.status.connect(self._мс_связь)
        self.pipeline.step.connect(self.s_ms.set_step)
        self.pipeline.done.connect(self._мс_прочитано)
        self.pipeline.failed.connect(self._мс_не_прочитано)
        self.pipeline.модем.connect(self._модем_замечен_у_телефона)
        # Журнал Apple: до 18.11.2026 в этом режиме его не просили и не ждали вовсе — отсюда
        # пустые «Деталь: Плата», «Корпус», «Заднее стекло», «Верхний модуль», «LiDAR» у
        # телефонов со склада: их не знает никто, кроме этого журнала. Теперь просим так же,
        # как в сделке, и дожидаемся: при полной замене неоткрытый раздел означал бы, что мы
        # стираем то, что записали при выкупе.
        self.pipeline.apple_prompt.connect(self.s_ms.show_prompt)
        self.pipeline.apple_открыт.connect(self.s_ms.apple_раздел_открыт)
        self.pipeline.history.connect(self._мс_история)
        # IMEI известен через секунды после подключения, а диагностика идёт ещё около минуты
        # (журнал Apple, база IMEI, реестр). Товар в МойСкладе ищем сразу — параллельно.
        self.pipeline.паспорт.connect(self._мс_паспорт)
        self.pipeline.start()

    def _мс_паспорт(self, rep):
        """Паспорт прочитан — ищем товар, не дожидаясь конца диагностики и проверок.

        Владелец, 24.11.2026: «пусть пока читается телефон, проходится диагностика, тесты —
        софт параллельно чекает МойСклад». Выигрыш не только в секундах: если карточки по
        этому IMEI нет или их две, сотрудник узнаёт это сразу, а не после трёх минут
        проверок. Ответ придёт в подпись над закрытым блоком товара; сам блок, как и
        прежде, откроется только на третьем шаге."""
        if not self.мс_режим or self.state not in ("ms_scan", "ms_view"):
            return
        if self._мс_запрос or self._мс_товар:
            return                                   # уже спрашиваем или уже знаем
        if not ((rep or {}).get("паспорт") or {}).get("imei"):
            return                                   # искать нечего: IMEI не прочитался
        self._мс_предпросмотр = True
        self._мс_спросить(ms_update.НАЙТИ, rep=rep, тихо=True)

    def _мс_история(self, result):
        """Журнал Apple пришёл после чтения — обновляем отчёт, с которым пойдём в МойСклад."""
        if not self.мс_режим or not self.last:
            return
        if result.get("client_id") != self.last.get("client_id"):
            return
        self.last = result
        self.s_ms.set_телефон(result.get("report") or {})
        self.s_ms.show_prompt(False)
        log_line("режим обновления: журнал Apple пришёл, отчёт обновлён")
        if (self.state == "ms_view" and self._мс_этап == ui_update.ЭТАП_ИЗМЕНЕНИЯ
                and not self._мс_запрос and self._мс_товар):
            self._мс_спросить(ms_update.НАЙТИ)       # пересчитать «было → станет» с журналом

    def _мс_связь(self, state, human):
        if self.state == "ms_scan" and state != READY:
            self.s_ms.set_step("connect", "run", human)
            self.s_ms.set_trouble(human)

    def _мс_не_прочитано(self, text):
        if self.state != "ms_scan":
            return
        self.state = "ms_view"
        self.s_ms.set_step("connect", "fail", "не удалось")
        self._мс_беда("Не получилось прочитать телефон: " + str(text)
                      + ". Отключите и подключите кабель заново.")

    def _мс_прочитано(self, result):
        """Телефон прочитан — открываем проверки. Товар и заключение будут после них.

        Владелец, 19.11.2026: сначала вся диагностика, потом тест и проверки руками, и
        только потом заключение и список изменений. Раньше касса спрашивала товар прямо
        здесь — и «станет» считалось без теста с анкетой, то есть показывало не то, что
        уедет в карточку на самом деле."""
        if self.state != "ms_scan":
            return
        self.last = result
        self.state = "ms_view"
        self._мс_этап = ui_update.ЭТАП_ПРОВЕРКИ
        self.s_ms.set_телефон(result.get("report") or {})
        self.s_ms.проверки_идут()
        # Детали, про которые Apple смолчала, сверяет сотрудник — вопрос по каждой.
        self.сверка_ответы = {}
        self.s_ms.сверить_детали(result.get("report") or {}, {})
        self.новый_код_теста()                       # код теста — только теперь

    def мс_проверки_готовы(self):
        """Сотрудник нажал «Проверки закончены» — третий шаг: заключение и изменения.

        Сам по себе второй шаг больше не заканчивается: последняя отметка открывала третий
        шаг в ту же секунду, и исправить её было уже нельзя (владелец, 24.11.2026)."""
        if not self.мс_режим or self.state != "ms_view":
            return
        if self._мс_этап != ui_update.ЭТАП_ПРОВЕРКИ:
            return
        if self._мс_запрос and self._мс_предпросмотр:
            # Идёт параллельный поиск товара. Ждём его, но НЕ бесконечно: он всего лишь
            # ускорение, и держать из-за него сотрудника нельзя. Нажатие при этом обязано
            # быть видно — иначе кнопка выглядит сломанной (так и вышло 24.11.2026).
            if time.monotonic() - self._мс_спросили_в < МС_ЖДАТЬ_БОТА:
                self.s_ms.предпросмотр("Ждём ответ по товару, потом создадим заключение…")
                QTimer.singleShot(1000, self.мс_проверки_готовы)
                return
            log_line("режим обновления: параллельный поиск товара не ответил — "
                     "идём дальше, товар спросим заново")
            self._мс_запрос, self._мс_предпросмотр = "", False
        if self._мс_запрос:
            return                               # идёт наш же вопрос боту — ответ придёт сам
        self._мс_этап = ui_update.ЭТАП_ИЗМЕНЕНИЯ
        self._мс_заключение()

    def _мс_заключение(self):
        """Оценка этого телефона на нашем сервере — она же «Заключение» в карточке товара.

        Создаётся ПОСЛЕ проверок и сразу целой: с тестом, анкетой и журналом Apple. Оценка,
        созданная до них (так было до 19.11.2026), уходила на сервер без отметок, и её
        страница-сертификат не открывалась вовсе — она ждёт пройденных этапов.

        Слепок берём с диска: пока телефон лежал на кабеле, касса дописывала в него то, что
        он додумал позже, и в папке `out` лежит самый свежий."""
        from .worker import _прочитать_слепок
        from pintel_core.devicelink import snapshot as _snap
        from pintel_core.external import ocenka_media as _ом
        rep = dict((self.last or {}).get("report") or {})
        тест, ручная = self.s_ms.проверки()
        if тест:
            rep["тест_телефона"] = dict(тест)
        if ручная:
            rep["ручная_диагностика"] = dict(ручная)
            rep["ручная_словами"] = _ом.словами(ручная)
        self.last["report"] = rep
        self.s_ms.set_step("upload", "run", "")
        cid = (self.last or {}).get("client_id") or uuid.uuid4().hex[:16]
        папка = (self.last or {}).get("out") or ""
        тело = json.loads(_snap.dumps(rep))

        def отправить():
            return self.client.upload({"client_id": cid, "report": тело,
                                       "snapshot": _прочитать_слепок(папка) if папка else None})

        log_line("режим обновления: проверки сделаны — создаём заключение")
        self._run(отправить, ok=self._мс_заключение_готово,
                  err=lambda e: self._мс_заключение_готово(None, str(e)[:120]))

    def _мс_заключение_готово(self, сервер, почему=""):
        """Заключение создано — считаем изменения. Не создано — товар не трогаем вовсе.

        Без ссылки на сертификат запись стёрла бы «Заключение» в карточке: поля диагностики
        заменяются целиком, и пустая ссылка значила бы «заключения нет». Поэтому без неё
        третьего шага не будет — лучше перечитать телефон, чем затереть прежнюю ссылку."""
        if not self.мс_режим or self.state != "ms_view":
            return
        if not (сервер or {}).get("ссылка_чека"):
            self._мс_этап = ui_update.ЭТАП_ПРОВЕРКИ
            отказ = self.client.отвергнуто or почему or "сервер не ответил"
            self._мс_беда("Заключение не создалось (" + отказ + "). Без него карточку обновлять "
                          "нельзя: ссылка на сертификат в ней стёрлась бы. Проверьте связь, "
                          "нажмите «Следующий телефон» и подключите этот же аппарат заново.")
            self.s_ms.set_step("upload", "fail", "не ушло")
            return
        self.last["server"] = dict(сервер)
        self.s_ms.set_step("upload", "done", "отправлено")
        self._мс_спросить(ms_update.НАЙТИ)

    def _мс_спросить(self, что, rep=None, тихо=False):
        """Спросить бота Оценки про товар.

        `тихо` — параллельный поиск: экран не трогаем, он занят вторым шагом, а ответ
        придёт тем же опросом и ляжет в подпись над закрытым блоком товара."""
        rep = dict(rep or (self.last or {}).get("report") or {})
        self._мс_запрос, self._мс_что = uuid.uuid4().hex[:10], что
        self._мс_спросили_в = time.monotonic()
        тест, ручная = self.s_ms.проверки()
        посылка = ms_update.запрос(
            rep, self.код_медиа, что=что, номер=self._мс_запрос,
            товар=str((self._мс_товар or {}).get("id") or ""), точка=self.cfg.get("point") or "",
            ссылка_чека=((self.last or {}).get("server") or {}).get("ссылка_чека") or "",
            тест=тест, ручная=ручная, сотрудник=self.сотрудник or "")
        if тихо:
            self.s_ms.предпросмотр("Ищем товар в МойСкладе…")
        elif что == ms_update.ЗАПИСАТЬ:
            self.s_ms.пишем()
        else:
            self.s_ms.ищем()
        код, запрос = self.код_медиа, self._мс_запрос

        def ответили(res):
            if запрос != self._мс_запрос:            # уже спросили заново — этот ответ устарел
                return
            if not (res or {}).get("принято"):
                self._мс_запрос = ""
                self.медиа_опрос.stop()
                self._мс_беда(str((res or {}).get("почему") or "сервер не ответил"))

        self._run(lambda: self.client.спросить_цену(код, посылка), ok=ответили,
                  err=lambda e: ответили({"принято": False, "почему": str(e)[:120]}))
        self._медиа_спрашиваем = False
        self.медиа_опрос.start(1200)                 # ответ бота придёт тем же опросом

    def _мс_ответ(self, состояние):
        """Опрос принёс ответ бота про товар — если он на НАШ последний вопрос."""
        if not self._мс_запрос:
            return
        мс = (состояние or {}).get("мойсклад")
        if not (isinstance(мс, dict) and мс.get("запрос") == self._мс_запрос):
            if time.monotonic() - self._мс_спросили_в > МС_ЖДАТЬ_БОТА:
                предпросмотр, self._мс_предпросмотр = self._мс_предпросмотр, False
                self._мс_запрос = ""
                self.медиа_опрос.stop()
                молчит = f"бот Оценки не ответил за {МС_ЖДАТЬ_БОТА} секунд"
                if предпросмотр:
                    # Параллельный поиск молчит — это ещё не беда: проверки идут, а товар
                    # спросят заново после них. Сказать всё равно обязаны.
                    self.s_ms.предпросмотр(молчит + " — товар поищем ещё раз после проверок", плохо=True)
                    log_line("МойСклад (параллельно): " + молчит)
                else:
                    self._мс_беда(молчит + " — попробуйте ещё раз")
            return
        предпросмотр, self._мс_предпросмотр = self._мс_предпросмотр, False
        self._мс_запрос = ""
        self.медиа_опрос.stop()
        товар = мс.get("товар") or {}
        if self._мс_что == ms_update.НАЙТИ:
            if not мс.get("найден"):
                почему = мс.get("почему") or "товар не найден"
                if предпросмотр:
                    # Знать это надо СРАЗУ: иначе сотрудник делает тест и восемь отметок
                    # телефона, которого в МойСкладе нет.
                    self.s_ms.предпросмотр("Товар по этому IMEI не найден: " + почему, плохо=True)
                    log_line("МойСклад (параллельно): " + почему)
                    return
                self._мс_беда(почему)
                return
            self._мс_товар = dict(товар)
            if предпросмотр:
                # Блок товара не открываем: «станет» без теста и отметок считать нельзя,
                # а вот что карточка есть — говорим сразу.
                self.s_ms.предпросмотр(f"Товар найден: {товар.get('код') or '?'} · "
                                       f"{str(товар.get('название') or '')[:40]}")
                log_line(f"МойСклад (параллельно): найден товар {товар.get('код') or '?'}")
                return
            self.s_ms.показать_товар(мс)
            log_line(f"МойСклад: найден товар {товар.get('код') or '?'}, к изменению полей: "
                     f"{len(мс.get('изменения') or [])}")
            return
        if not мс.get("записано"):
            self._мс_беда(мс.get("почему") or "МойСклад запись не подтвердил")
            return
        self.s_ms.записано(мс)
        поля = ", ".join(str(и.get("поле")) for и in (мс.get("изменения") or []))
        log_line(f"МойСклад: товар {товар.get('код') or '?'} обновлён ({поля or 'без изменений'}), "
                 f"сотрудник {self.сотрудник or '—'}")
        # что и кем записано — в оценку на нашем сервере: там это видно и через год
        # и сертификат этой проверки — тот, на который ведёт «Заключение» товара: номером
        # в нём стоит код товара, клиента у телефона со склада нет
        self._дослать_на_сервер({
            "мойсклад": {"товар": товар.get("код"), "изменения": list(мс.get("изменения") or []),
                         "сотрудник": self.сотрудник, "когда": datetime.now().isoformat(timespec="seconds")},
            "чек": {"номер": f"товар {товар.get('код') or ''}".strip(), "клиент": "", "телефон": "",
                    "сотрудник": self.сотрудник, "точка": self.cfg.get("point") or ""}})

    def _мс_беда(self, текст):
        log_line(f"МойСклад: {текст}")
        self.s_ms.беда(текст)

    def мс_записать(self):
        """Сотрудник подтвердил «было → станет» — просим бота записать.

        Перед записью досылаем отметки в оценку на сервере. Без этого сертификат телефона со
        склада оставался бы без блока проверок (его собирают из отчёта оценки), а с запретом
        от 19.11.2026 — и вовсе не открывался бы: «Заключение» в карточке ведёт на страницу,
        которая ждёт пройденных этапов. В сделке эта досылка идёт своим путём, в этом режиме
        её не было вовсе."""
        if self.state == "ms_view" and (self._мс_товар or {}).get("id") and not self._мс_запрос:
            from pintel_core.external import ocenka_media as _ом
            тест, ручная = self.s_ms.проверки()
            добавка = {}
            if тест:
                добавка["тест_телефона"] = dict(тест)
            if ручная:
                добавка["ручная_диагностика"] = dict(ручная)
                добавка["ручная_словами"] = _ом.словами(ручная)
            if добавка:
                self._дослать_на_сервер(добавка)
            self._мс_спросить(ms_update.ЗАПИСАТЬ)

    def мс_заново(self):
        """Перечитать ЭТОТ телефон с начала, не отключая кабель.

        Нужна отдельная кнопка: «Следующий телефон» ждёт, пока кабель отключат, а здесь
        аппарат тот же. Поводы обычные — промахнулись в отметках (после третьего шага их
        уже не поправить), раздел Apple открыли поздно, телефон ответил не всё.

        Пока идёт запись в МойСклад — не трогаем: карточка в этот момент меняется."""
        if not self.мс_режим or not self.state.startswith("ms_"):
            return
        if self._мс_что == ms_update.ЗАПИСАТЬ and self._мс_запрос:
            return
        if self.pipeline and self.pipeline.isRunning():
            self.pipeline.cancel.set()               # слушатель истории Apple больше не нужен
            self.pipeline.остановить_слушателя()
        log_line("режим обновления: читаем этот телефон заново (кнопка «Заново»)")
        self.wait_unplug = False                     # кабель не трогают — читаем сразу
        self.мс_ждать()

    def мс_дальше(self):
        """Этот телефон закончен. Тот же аппарат на кабеле второй раз не читаем."""
        if not self.state.startswith("ms_") or self._мс_запрос:
            return
        if self.pipeline and self.pipeline.isRunning():
            self.pipeline.cancel.set()               # слушатель истории Apple больше не нужен
            self.pipeline.остановить_слушателя()
        self.wait_unplug = self.кабель == READY
        self.мс_ждать("Отключите этот телефон и подключите следующий." if self.wait_unplug else "")

    def мс_выключить(self):
        """Выход из режима — обратно к обычной работе кассы."""
        self.go_home()

    def анкета_готова(self, данные):
        """Состояние выбрано, клиент записан. Запечатанный — по IMEI с коробки, без кабеля;
        остальные — читаем телефон, имя уже стоит в окне сделки."""
        self.анкета = dict(данные or {})
        self.s_work.set_клиент(self.анкета.get("имя"), self.анкета.get("телефон"))
        self.s_work.set_состояние(ocenka.состояние_словами(self.анкета.get("состояние")))
        self.show_screen(self.s_work)
        if self.анкета.get("платформа") == "android":
            # Android: не служба Apple, а командная строка по кабелю; телефон появляется,
            # когда клиент включит на нём отладку — поток ждёт его сам
            self.s_work.режим(False)
            self.s_work.режим_android()
            self.state = "work"
            self.start_android()
            return
        if self.анкета.get("состояние") == "новый":
            self.s_work.режим(True, self.анкета.get("imei") or [])
            self.state = "work"
            self.start_sealed(self.анкета.get("imei") or [])
            return
        self.s_work.режим(False)
        self.state = "work"
        if self.кабель == READY and not self.wait_unplug:
            self.start_check()

    def start_sealed(self, имеи):
        """Запечатанный: Sickw (служба для запечатанных) и реестр РФС по IMEI с коробки."""
        if self.sealed and self.sealed.isRunning():
            self.sealed.wait(3000)
        self.last = None
        self.sealed = SealedPipeline(self.cfg, self.client, имеи, self)
        self.sealed.step.connect(self.s_work.set_step)
        self.sealed.done.connect(self.on_sealed_done)
        self.sealed.failed.connect(self.on_sealed_failed)
        self.sealed.start()

    def on_sealed_done(self, result):
        if self.state != "work" or self.анкета.get("состояние") != "новый":
            return
        self.last = result
        rep = result["report"]
        self.s_work.показать(rep)
        self.s_work.аппарат.setText("Запечатанный · " + self.s_work.аппарат.text())
        self._классифицировать(rep)
        # Запечатанный тоже бывает не впервые: IMEI с коробки, а заявку по нему могли
        # оставить на сайте, и цену ему уже называли.
        self._спросить_историю(rep, (result.get("server") or {}).get("id"))
        if not self.код_медиа:                  # код обмена заведён ещё на экране привязки
            self.новый_код_медиа()
        self._цена_пересчитать()
        sk = rep.get("sickw") or {}
        if not sk.get("модель"):
            self.s_work.сказать("База IMEI не назвала модель — без неё сделку не собрать. "
                                       "Проверьте IMEI с коробки и службу sickw_services_sealed.")
        elif not (rep.get("память") or {}).get("объём_гб"):
            # 12.12.2026, точка 7/12: по новому iPhone 17 база ответила без объёма и цвета.
            # Объём — на коробке, его выбирает сотрудник кнопками в правой карточке.
            self.s_work.сказать("База IMEI объём памяти не назвала — выберите его с коробки "
                                       "кнопками в правой карточке.", беда=False)

    def on_sealed_failed(self, text):
        if self.state != "work":
            return
        self.s_work.set_step("passport", "fail", "не удалось")
        self.s_work.set_trouble("Не получилось проверить по базе: " + text)

    # ---------- Android по кабелю ----------
    def start_android(self):
        """Android: adb → ждём телефон → паспорт, IMEI, объём, замки → реестр РФС → отчёт."""
        if self.android and self.android.isRunning():
            self.android.cancel.set()
            self.android.wait(3000)
        self.last, self._android_связь = None, None
        self.android = AndroidPipeline(self.cfg, self.client, окр=self.android_окр, parent=self)
        self.android.step.connect(self.s_work.set_step)
        self.android.подсказка.connect(self.s_work.подсказка_android)
        self.android.done.connect(self.on_android_done)
        self.android.failed.connect(self.on_android_failed)
        self.android.start()

    def on_android_done(self, result):
        if self.state != "work" or self.анкета.get("платформа") != "android":
            return
        self.last = result
        rep = result["report"]
        self._android_связь = dict(result.get("android") or {})
        self.s_work.показать(rep)
        self._классифицировать(rep)
        self._спросить_историю(rep, None)
        if not self.код_медиа:
            self.новый_код_медиа()
        self._цена_пересчитать()
        # телефон на кабеле — страницу теста открываем на нём сами, QR клиенту не нужен
        self._android_тест()

    def on_android_failed(self, text):
        if self.state != "work":
            return
        self.s_work.set_step("connect", "fail", "не удалось")
        self.s_work.set_trouble("Android не прочитался: " + text)

    def _android_тест(self):
        """Открыть тест на телефоне клиента по кабелю — когда и телефон прочитан, и адрес
        страницы известен (он приходит с сервера отдельно и может опоздать)."""
        св = self._android_связь
        if not св or св.get("тест_открыт") or not self.ссылка_теста or self.s_work._тест_закрыт():
            return
        св["тест_открыт"] = True
        окр = self.android_окр or android_adb.Система()
        adb, сер, apk, ссылка = св["adb"], св["серийник"], св.get("apk"), self.ссылка_теста
        self._run(lambda: android_adb.тест_на_телефоне(окр, adb, сер, ссылка, apk),
                  ok=self._android_тест_открыт,
                  err=lambda e: self._android_тест_открыт({"ошибка": str(e)}))

    def _android_тест_открыт(self, итог):
        итог = dict(итог or {})
        if self._android_связь is not None and итог.get("пакет"):
            self._android_связь["пакет"] = итог["пакет"]       # снять при уборке
        if итог.get("ошибка"):
            log_line("android: тест на телефоне не открылся — " + str(итог["ошибка"]))
            self.s_work.показать_тест(self.ссылка_теста,
                                      "По кабелю тест не открылся — пусть клиент отсканирует код.")
            return
        log_line(f"android: тест открыт на телефоне ({итог.get('как')})"
                 + (f"; {итог['заметка']}" if итог.get("заметка") else ""))
        self.s_work.показать_тест(self.ссылка_теста,
                                  "Тест уже открыт на телефоне клиента по кабелю — код сканировать не нужно.")

    def _android_убрать(self):
        """Конец сделки: снять своё приложение, убрать проброс порта, выключить отладку.
        Что вернуть на телефоне руками (Auto Blocker) — сказано сотруднику на экране итога."""
        св, self._android_связь = self._android_связь, None
        if not св:
            return
        окр = self.android_окр or android_adb.Система()
        adb, сер, пакет = св["adb"], св["серийник"], св.get("пакет")
        log_line("android: уборка — " + ("снимаем приложение, " if пакет else "") + "выключаем отладку")
        self._run(lambda: android_adb.убрать(окр, adb, сер, пакет),
                  err=lambda e: log_line(f"android: уборка не удалась — {e}"))

    def _клиент_вернулся(self, сделка):
        """Сотрудник нажал «Клиент вернулся по сделке № …»: в журнал, остальное — посылкой."""
        log_line(f"оценка {self.код_медиа}: клиент вернулся по сделке № {сделка.get('сделка')} "
                 f"от {сделка.get('когда') or '—'} — фото, видео и выкуп пойдут в неё")

    def исход_сделки(self, поля):
        """«Подумает» или «Не сдаёт» на кассе. Едет той же посылкой и теми же рельсами, что
        и обычная отправка, — отличает её словарь `исход` внутри. Так и запасной путь
        (карточка в чат) доносит решение клиента правильно: оно лежит в посылке, а не в
        способе доставки."""
        self.отправить_в_оценку(поля, исход=dict(поля.get("исход") or {}))

    def отправить_в_оценку(self, поля, закрыть=False, исход=None):
        """Сделку отправляем боту Оценки — создаёт её он. Сеть в отдельном потоке.

        `исход` — что решил клиент (pintel_core.external.ocenka_media: СДАЁТ / ПОДУМАЕТ /
        НЕ_СДАЁТ с причиной). Без него — «сдаёт», как и было; `закрыть=True` — прежнее
        «Закрыть»: не сдаёт, причину спросит бот."""
        from pintel_core.external import ocenka_media as _ом
        from pintel_core.external import ocenka_tg
        rep = (self.last or {}).get("report") or {}
        cfg = self.cfg
        if not (cfg.get("ocenka_bot_token") and cfg.get("ocenka_chat_id")):
            self.s_work.сказать("В настройках точки не заданы ocenka_bot_token и "
                                       "ocenka_chat_id — отправлять некуда")
            return
        if not self.код_медиа:
            self.s_work.сказать("Нет кода для медиа — нажмите «Другой код»")
            return
        код = self.код_медиа
        if self.статус_сделки is None:
            self._классифицировать(rep)
        исход = dict(исход or {})
        if закрыть and not исход:
            исход = {"решение": _ом.НЕ_СДАЁТ}
        исход.setdefault("решение", _ом.СДАЁТ)
        self._исход = исход
        без_выкупа = исход["решение"] != _ом.СДАЁТ
        self.s_work.занято("Записываем…" if без_выкупа else "Отправляем…")

        def job():
            # Клиент без контакта бывает только у того, кто не сдаёт: напоминать ему не о чём
            посылка = self._собрать_посылку(поля, клиент_нужен=исход["решение"] != _ом.НЕ_СДАЁТ,
                                            без_выкупа=без_выкупа)
            # Решение клиента — внутри посылки, а не рядом: по нему бот и выбирает путь. В
            # запросе автоцены (`_собрать_посылку` зовут и для него) его нет.
            посылка["исход"] = dict(исход)
            if исход["решение"] == _ом.НЕ_СДАЁТ:
                посылка["закрыть"] = True        # бот прежней версии знает только эту отметку
            # Главный путь — через наш сервер: он кладёт посылку в таблицу обмена, бот
            # забирает её оттуда сам и сразу создаёт сделку. Подтверждать нечего, и чат
            # Telegram ни при чём — а он отказывал по-разному («bot was blocked by the
            # user», «chat not found»), и тогда сделку нельзя было создать вовсе.
            ответ = (self.client.отправить_посылку(код, посылка) if self.client.enabled
                     else {"принято": False, "почему": "касса не связана с сервером"})
            if ответ.get("принято"):
                return {"код": код, "через": "сервер", "сделка": ответ.get("сделка")}
            # Запасной путь — карточка с кнопкой в чат, как раньше. Им живут точки без
            # связи с сервером; подтверждает её оценщик нажатием.
            отказ = str(ответ.get("почему") or "сервер не принял посылку")
            try:
                итог = ocenka_tg.отправить(cfg["ocenka_bot_token"], cfg["ocenka_chat_id"],
                                           посылка)
            except ocenka_tg.ОшибкаОтправки as exc:
                raise ocenka_tg.ОшибкаОтправки(
                    f"через сервер — {отказ}; через бота — {exc}") from None
            итог["через"] = "бота"
            return итог

        self._run(job, ok=self.сделка_ушла, err=self.отправка_не_удалась)

    def _собрать_посылку(self, поля, клиент_нужен=True, без_выкупа=False) -> dict:
        """Сделка так, как её получит бот. Одна сборка на два дела: по этой посылке бот
        называет цену ДО сделки и из неё же потом создаёт сделку — разойтись им нельзя.

        `клиент_нужен=False` — имя и телефон не обязательны: запросу цены они не нужны, а
        тот, кто телефон не сдаёт, контакта может не оставить."""
        rep = (self.last or {}).get("report") or {}
        пас, cfg = rep.get("паспорт") or {}, self.cfg
        клиент, код = {"имя": поля["имя"], "телефон": поля["телефон"]}, self.код_медиа
        магазин = self.cfg.get("point_id")        # он же id магазина в Оценке
        тест = поля.get("тест") or self.тест_телефона
        тест_пропущен = поля.get("тест_пропущен") or ""
        ручная = поля.get("ручная") or {}
        тест_строкой = (f"Тест на телефоне пропущен: {тест_пропущен}" if тест_пропущен
                        else phonetest.словами(тест))
        состояние = self.анкета.get("состояние") or "норма"
        статус, почему = self.статус_сделки, self.переклассификация
        откуда = f"Киоск {cfg.get('point') or ''} от {datetime.now():%Y-%m-%d}"
        if состояние == "новый":
            данные = ocenka.данные_запечатанного(
                rep.get("sickw") or {}, [пас.get("imei"), пас.get("imei2")], клиент,
                sim=поля["sim"], коробка=поля["коробка"], шнур=поля["шнур"],
                комментарий=поля["комментарий"], откуда=откуда, рфс=rep.get("рфс"),
                отчёт=rep, объём=поля.get("объём"))
            данные["shop_id"] = магазин
            # база IMEI цвета не дала — тот, что сотрудник выбрал кнопкой
            данные["цвет"] = данные.get("цвет") or поля.get("цвет")
        else:
            данные = {
                "модель": пас.get("модель"), "код_модели": пас.get("код_модели"),
                "номер_a": ocenka.номер_модели(rep),
                "память": (rep.get("память") or {}).get("объём_гб"),
                "акб": (rep.get("батарея") or {}).get("здоровье_%"),
                "циклы": (rep.get("батарея") or {}).get("циклы"),
                # цвет из базы IMEI; не дала — тот, что сотрудник выбрал кнопкой
                "цвет": пас.get("цвет") or поля.get("цвет"), "sim": поля["sim"],
                "коробка": поля["коробка"], "шнур": поля["шнур"],
                # «Есть ли ошибка Panic full?» — тот же вопрос, что бот задаёт продавцу.
                # Читаем сами из crash-логов; не прочитали — отдаём пусто, а не «нет».
                "panic_full": (rep.get("паника") or {}).get("panic_full"),
                # состояние — кнопка Оценки, выбранная до диагностики, с поправкой кабеля
                "статус_ремонта": статус, "состояние": состояние, "переклассификация": почему,
                "комментарий": поля["комментарий"],
                "комментарий_оценщика": ocenka.комментарий_оценщика(
                    rep, откуда=откуда, состояние=ocenka.состояние_словами(состояние),
                    почему=почему or "", тест=тест_строкой),
                "имя_клиента": клиент.get("имя"), "телефон_клиента": клиент.get("телефон"),
                "imei": пас.get("imei"), "imei_все": [пас.get("imei2")],
                "замки": ocenka.замки(rep), "рфс": rep.get("рфс"),
                # что закрыть нечем — по этому списку бот не даёт автоцену; сверку
                # деталей глазами закрывает пункт ручной диагностики в боте
                "не_прочиталось": ocenka.незакрытое(rep),
                "сверка_нужна": ocenka.сверка_нужна(rep),
                "shop_id": магазин,
                # iPhone или Android: у Android нет процента батареи и panic full, и посылка
                # собирается без них (ocenka.проверить_готовность)
                "платформа": self.анкета.get("платформа") or "iphone",
                # клиент не сдаёт или подумает: с такой сделки спрашивают столько же, сколько
                # бот (ocenka.проверить_готовность) — иначе экран пускал ответ, а сборка нет
                "без_выкупа": bool(без_выкупа),
            }
        # Сотрудник сказал «закрыть нечем» (кнопка «Оценит человек») — список незакрытого
        # едет боту своими словами. По нему бот снимает автоцену и зовёт администратора:
        # оценку поставит человек. Без этой строки телефон, у которого раздела «Детали и
        # обслуживание» нет вовсе, получил бы цену по проверке, которой не было.
        нечем = [str(x) for x in (поля.get("оценит_человек") or []) if x]
        if нечем:
            данные["не_прочиталось"] = (list(данные.get("не_прочиталось") or [])
                                        + ["сотрудник не смог закрыть: " + x for x in нечем])
            # ...и сборке посылки: без этого она упёрлась бы в ту же стену на шаг позже —
            # `проверить_готовность` требует процент батареи и вердикт по деталям.
            данные["оценит_человек"] = нечем
        # Клиент не сдаёт или подумает, а обязательное телефон не отдал: сделку всё равно
        # записываем (посылка собирается без него), но причину — в список незакрытого,
        # чтобы в карточке и в записи о проверке было видно, чего у этой сделки нет.
        if без_выкупа:
            from pintel_core.analysis import обязательное as обяз_mod
            закрыто = {"цвет"} if данные.get("цвет") else set()
            данные["не_прочиталось"] = (list(данные.get("не_прочиталось") or [])
                                        + ["не прочитано: " + н for _к, н, _з
                                           in обяз_mod.не_прочитано(rep, закрыто=закрыто)])
        # тест на телефоне клиента: отметки едут в сделку как есть, их читает бот
        данные["тест_телефона"] = dict(тест)
        данные["тест_пропущен"] = тест_пропущен
        # ручные проверки сотрудника — оттуда же, с экрана кассы. Бот больше не
        # спрашивает их кнопками: он кладёт в карточку то, что отмечено здесь.
        данные["ручная_диагностика"] = dict(ручная)
        # ...и они же — в базу диагностики. До 18.11.2026 отметки руками уходили ТОЛЬКО в бот
        # Оценки, и в общей базе этого телефона их не было вовсе (0 оценок из 131). А кабель
        # их не повторит: разбитый тачскрин, глухой динамик и зазор по герметику видно только
        # руками, и через год спорить будет нечем.
        from pintel_core.external import ocenka_media as _ом
        self._дослать_на_сервер({"ручная_диагностика": dict(ручная),
                                 "ручная_словами": _ом.словами(ручная)})
        # сумма, которую сотрудник назвал клиенту (автоцена — подсказка), и чек на домене:
        # бот кладёт сумму в сделку, а ссылку — в поле «Заключение» товара МойСклада
        данные["цена_клиенту"] = поля.get("сумма_клиенту")
        данные["ссылка_чека"] = ((self.last or {}).get("server") or {}).get("ссылка_чека")
        посылка = ocenka.посылка(данные, код, точка=cfg.get("point") or "", клиент=клиент_нужен)
        if поля.get("продолжить"):
            # клиент вернулся: бот дополнит его прежнюю сделку, а не заведёт вторую
            посылка["продолжить"] = int(поля["продолжить"])
        return посылка

    # ---------- автооценка до сделки ----------
    def _цена_пересчитать(self):
        """Спросить у бота автоцену — когда проверки закрыты и данные с прошлого вопроса
        изменились. Цену считает только бот Оценки, своим прайсом: касса отдаёт ему ту же
        посылку, что потом станет сделкой, и показывает ответ."""
        if not (self.привязан and self.state == "work" and self.client.enabled and self.код_медиа):
            return
        if self.s_work.отправлено or not self.s_work.проверки_закрыты():
            return
        try:
            # цене клиент не нужен — его могут вписать позже, когда он решит, что делает
            посылка = self._собрать_посылку(self.s_work.данные(), клиент_нужен=False)
        except Exception as exc:                                 # noqa: BLE001
            # Не хватает модели или объёма — посылку не собрать, спрашивать нечем.
            # Сказать об этом обязаны на экране: молчание оставляло посреди карточки
            # «Пожалуйста, подождите» с бегущими точками — то есть программа выглядела
            # живой и занятой, а не ждала от сотрудника ничего. Это последняя дорога, на
            # которой цена могла не появиться никогда и без объяснения (08.12.2026).
            # Одну причину в журнал пишем один раз: пересчёт идёт каждым кругом опроса медиа,
            # и 12.12.2026 на точке 7/12 эта строка повторилась 131 раз за девять минут.
            if str(exc) != getattr(self, "_автоцена_не_собрать", None):
                log_line(f"автоцена: посылку не собрать ({exc})")
            self._автоцена_не_собрать = str(exc)
            self.s_work.set_цена({"готово": True, "цена": None,
                                  "почему": str(exc)[:120] or "не хватает данных для цены"})
            return
        self._автоцена_не_собрать = None
        # От чего зависит цена. Заметка, коробка и шнур в неё не входят — иначе каждый
        # набранный в заметке символ спрашивал бы бота заново.
        важное = {k: посылка.get(k) for k in ("ручная_диагностика", "тест_телефона", "тест_пропущен",
                                              "не_прочиталось", "shop_id", "переклассификация")}
        важное["сделка"] = {k: v for k, v in (посылка.get("сделка") or {}).items()
                            if k in ("model", "ddr", "akb", "akb_exact", "sim", "phone_status")}
        подпись = hashlib.sha1(json.dumps(важное, sort_keys=True, ensure_ascii=False,
                                          default=str).encode("utf-8")).hexdigest()
        if подпись == self._цена_подпись:
            # Данные те же — обычно спрашивать нечего. Но если ПРОШЛЫЙ вопрос не дошёл,
            # спрашиваем заново: иначе один обрыв связи оставлял сделку без автоцены
            # навсегда, и ни касса, ни бот об этом больше не вспоминали.
            if (self._цена_сорвалось != подпись or time.monotonic() < self._цена_повтор_с
                    or self._цена_попыток >= ПОВТОРОВ_ЦЕНЫ):
                return
            self._цена_попыток += 1
            log_line(f"автоцена {self.код_медиа}: спрашиваем заново "
                     f"(попытка {self._цена_попыток} из {ПОВТОРОВ_ЦЕНЫ})")
        else:
            self._цена_попыток = 0                   # другие данные — другой вопрос
        self._цена_сорвалось = ""
        self._цена_подпись, self._цена_запрос = подпись, uuid.uuid4().hex[:10]
        self._цена_спросили_в = time.monotonic()
        посылка["запрос_цены"] = self._цена_запрос
        # Эта касса цену из прайса клиенту не показывает: бот шлёт её подсказкой сотруднику и
        # спрашивает у него сумму. Бот прежней версии ключа не знает и отвечает как раньше.
        посылка["сумму_назовёт_сотрудник"] = True
        self.s_work.set_цена({"считаем": True})
        код, запрос = self.код_медиа, self._цена_запрос

        def ответили(res):
            if запрос != self._цена_запрос:          # уже спросили заново — этот ответ устарел
                return
            if not (res or {}).get("принято"):
                почему = str((res or {}).get("почему") or "сервер не ответил")
                self.s_work.set_цена({"готово": True, "цена": None, "почему": почему})
                log_line(f"автоцена {код}: спросить не вышло — {почему}")
                # Вопрос не дошёл — повторим его сами (`_цена_пересчитать`, тот же опрос).
                self._цена_сорвалось = подпись
                self._цена_повтор_с = time.monotonic() + ПОВТОР_ЦЕНЫ_С

        self._run(lambda: self.client.спросить_цену(код, посылка), ok=ответили,
                  err=lambda e: ответили({"принято": False, "почему": str(e)[:120]}))
        self.медиа_опрос.start(1200)             # ответ бота придёт тем же опросом, что и медиа

    def _цена_пришла(self, состояние):
        """Опрос принёс ответ бота о цене — показываем, если он на НАШ последний вопрос.

        Ответов по одному вопросу бывает два: сначала «посчитал, спросил сотрудника о сумме»
        (`ждём_сумму`), потом сама сумма. Пока сделка не отправлена, сотрудник может назвать
        в боте другую сумму — поэтому за ответом следим и после первой."""
        if not self._цена_запрос or self.s_work.отправлено:
            return
        было = self.s_work.цена
        оценка = (состояние or {}).get("оценка")
        if isinstance(оценка, dict) and оценка.get("запрос") == self._цена_запрос:
            if оценка.get("цена") and оценка.get("ждём_сумму") and not оценка.get("сумма"):
                стало = {"ждём_сумму": True, "цена": оценка["цена"],
                         "беда": str(оценка.get("беда") or "")}
            else:
                стало = {"готово": True, "цена": оценка.get("цена"),
                         "почему": оценка.get("почему") or ""}
                if оценка.get("цена") and оценка.get("сумма"):
                    стало["сумма"] = int(оценка["сумма"])
            if стало == было:
                return
            self.s_work.set_цена(стало)
            if стало.get("ждём_сумму"):
                if not было.get("ждём_сумму"):
                    log_line(f"автоцена {self.код_медиа}: {оценка['цена']} ₸ — ждём сумму от сотрудника в боте")
            elif стало.get("сумма"):
                log_line(f"автоцена {self.код_медиа}: {оценка['цена']} ₸, сумма клиенту {стало['сумма']} ₸")
            else:
                log_line(f"автоцена {self.код_медиа}: "
                         + (f"{оценка['цена']} ₸" if оценка.get("цена") else f"нет — {оценка.get('почему')}"))
        elif было.get("готово") or было.get("ждём_сумму"):
            return                               # ответ уже есть; молчание бота — не про него
        elif time.monotonic() - self._цена_спросили_в > 30:
            # Бот молчит полминуты: он выключен или ещё не умеет называть цену до сделки.
            # Сделку это не держит — цену назовёт оценщик, как и раньше.
            self.s_work.set_цена({"готово": True, "цена": None,
                                  "почему": "бот Оценки не ответил о цене"})
            log_line(f"автоцена {self.код_медиа}: бот не ответил за 30 с")
            # Бот мог перезапускаться — спросим ещё несколько раз, пока сделка открыта.
            self._цена_сорвалось = self._цена_подпись
            self._цена_повтор_с = time.monotonic() + ПОВТОР_ЦЕНЫ_С

    def новый_код_медиа(self):
        """Новый код обмена и ссылки на бота. С кода начинается сделка: он показан на экране
        привязки, по нему бот узнаёт сотрудника, называет цену и создаёт сделку. Придумываем
        его на месте: в базу Оценки с точки хода нет, строку по коду заведёт сам бот."""
        from pintel_core.external import ocenka_media
        if self.state == "ms_link":               # «Другой код» на привязке режима обновления
            self.мс_начать()
            return
        self.привязан, self.сотрудник = False, ""
        self._цена_подпись = self._цена_запрос = self._цена_сорвалось = ""
        self._цена_попыток = 0
        self.s_work.set_привязка(None)
        self.s_work.set_цена({})
        if not self.cfg.get("ocenka_bot"):
            self.код_медиа = ""
            self.s_work.показать_код("—", "")
            self.s_work.медиа.setText("В кассе не задан ocenka_bot — медиа принять не от кого")
            self.s_link.показать_код("", "")
            return
        self.код_медиа = ocenka_media.новый_код()
        # два адреса на один код: «k» — привязка (первый экран), «p» — прежний приём медиа
        # по QR, он нужен только сделке без привязки
        self.s_link.показать_код(self.код_медиа,
                                 ocenka_media.ссылка_привязки(self.cfg["ocenka_bot"], self.код_медиа))
        self.s_work.показать_код(self.код_медиа,
                                 ocenka_media.ссылка(self.cfg["ocenka_bot"], self.код_медиа))
        self._медиа_спрашиваем = False
        if self.client.enabled:
            self.s_work.set_медиа({})           # ждём первого ответа сервера
            self.медиа_опрос.start(1500 if self.state == "link" else 3000)
        else:
            # Без связи с сервером спросить некого, и привязку увидеть нечем. Экран привязки
            # говорит это словами; обхода нет — без привязки сделка не начинается.
            слепо = {"известно": False, "почему": "касса не связана с сервером"}
            self.s_work.set_медиа(слепо)
            self.s_link.set_состояние(слепо)

    def _сделка_в_оценке(self, состояние):
        """Посылка у бота — ждём от него номер сделки или причину, почему её нет.

        Ответ «не знаю» (сервер не видит базу Оценки) не значит ничего: ждём дальше,
        сделка от этого не пропадает."""
        if состояние.get("сделка"):
            self._ждём_сделку = False
            self.медиа_опрос.stop()
            self.s_work.сделка_создана(состояние["сделка"])
            log_line(f"оценка {self.код_медиа}: сделка № {состояние['сделка']} создана")
            return
        if состояние.get("ошибка"):
            self._ждём_сделку = False
            self.медиа_опрос.stop()
            self.s_work.сделка_не_вышла(состояние["ошибка"])
            log_line(f"оценка {self.код_медиа}: сделка не создалась — {состояние['ошибка']}")

    def _спросить_медиа(self):
        """Пока сотрудник шлёт боту фото и видео, касса спрашивает сервер, что уже дошло.

        Иначе «Отправить в Оценку» нажималась бы вслепую: бот без видео сделку не создаёт,
        и отказ приходил бы, когда телефон клиента уже отдан. Запрос сетевой — в отдельном
        потоке и не больше одного зараз."""
        if not (self.client.enabled and self.код_медиа) or self._медиа_спрашиваем:
            return
        # «ms_scan» здесь обязателен: товар в МойСкладе ищется параллельно, пока телефон ещё
        # читается, и ответ приходит именно в этом состоянии. Без него опрос выключал сам
        # себя первым же тиком, ответ не забирал никто, вопрос оставался «в полёте» — и
        # кнопка «Проверки закончены» молча ждала его вечно (24.11.2026, точка 15/69).
        if self.state in ("ms_link", "ms_scan", "ms_view"):
            pass                                 # режим обновления: ждём привязку или ответ бота
        elif self.state not in ("link", "work", "intake", "scanning"):
            self.медиа_опрос.stop()
            return
        elif self.s_work.отправлено and not self._ждём_сделку:
            self.медиа_опрос.stop()
            return
        else:
            self._цена_пересчитать()             # данные могли поменяться с прошлого круга
        self._медиа_спрашиваем = True
        код = self.код_медиа
        self._run(lambda: self.client.медиа(код), ok=self._медиа_спросили,
                  err=lambda e: self._медиа_спросили({"известно": False, "почему": str(e)[:80]}))

    def _медиа_спросили(self, состояние):
        self._медиа_спрашиваем = False
        состояние = состояние or {}
        if self.state in ("link", "ms_link"):
            # экран привязки ждёт одного: открыл ли сотрудник ссылку
            self.s_link.set_состояние(состояние)
            self.медиа_опрос.setInterval(1500 if состояние.get("известно") else 5000)
            return
        if self.state.startswith("ms_"):
            # «ms_scan» тоже слушаем: товар ищется параллельно, пока телефон ещё читается,
            # и ответ приходит раньше, чем экран перейдёт к проверкам.
            if self.state in ("ms_view", "ms_scan"):
                self._мс_ответ(состояние)
            return
        self._цена_пришла(состояние)
        if self._ждём_сделку:
            # посылка у бота: привязанный сотрудник шлёт ему медиа — показываем, что дошло
            self.s_work.set_медиа(состояние)
            self._сделка_в_оценке(состояние)
            return
        self.s_work.set_медиа(состояние)
        # Сервер не видит базу Оценки — спрашивать каждые три секунды незачем: ответ не
        # изменится от того, что мы повторим его двадцать раз в минуту.
        считаем = bool(self.s_work.цена.get("считаем") or self.s_work.цена.get("ждём_сумму"))
        self.медиа_опрос.setInterval(1200 if считаем else
                                     (3000 if состояние.get("известно") else 15000))
        if состояние.get("готово") and not self.привязан:
            self.медиа_опрос.stop()
            log_line(f"медиа по коду {self.код_медиа}: фото и видео собраны, диагностика пройдена")

    @staticmethod
    def _сверка_словами(отчёт):
        from pintel_core.analysis import сверка_деталей as _с
        return _с.словами(отчёт, (отчёт or {}).get("сверка_сотрудником") or {})

    def _сверка_изменилась(self, ответы):
        """Сотрудник ответил по детали — пересобираем отчёт: от этого зависит вердикт.

        Ответ — это слова Apple, прочитанные человеком, и они закрывают ту самую строку
        «подлинность деталей не подтверждена». Кабель при этом главнее: «замена» по
        привязке модулей заменой и останется."""
        from pintel_core.analysis import report as _rep
        self.сверка_ответы = {k: v for k, v in (ответы or {}).items() if v}
        снимок = (self.last or {}).get("snap")
        if not снимок:
            return
        снимок["сверка_деталей"] = dict(self.сверка_ответы)
        отчёт = _rep.build(снимок)
        self.last["report"] = отчёт
        if self.мс_режим and self.state == "ms_view":
            self.s_ms.set_телефон(отчёт)
            готово = not self.s_ms.сверка.осталось()
        elif self.state == "work":
            self.s_work.показать(отчёт)
            self._классифицировать(отчёт)
            self._цена_пересчитать()
            готово = not self.s_work.сверка.осталось()
        else:
            готово = False
        if готово:
            # Ответы сотрудника — это слова Apple, прочитанные человеком. В оценку они идут
            # как вердикт, а в слепок — как ПРАВДА: по ней эталон проверяет наш разбор, и
            # без неё эталоны доказывают только то, что мы поняли формат журнала.
            log_line("сверка деталей с экраном телефона: " + (self._сверка_словами(отчёт) or "ответы приняты"))
            self._дослать_на_сервер({"сверка_сотрудником": dict(self.сверка_ответы)},
                                    слепок={"сверка_деталей": dict(self.сверка_ответы)})

    def _отдать_человеку(self):
        """«Оценит человек»: обязательное закрыть нечем — сделка идёт на ручную оценку.

        Это выход из тупика, а не обход запрета. Запрет стоял и стоит на АВТОцене: по
        неполной проверке программа цену не называет. Но до 08.12.2026 вместе с автоценой
        пропадала и сама сделка — кнопка «Отправить в Оценку» оставалась серой, и клиента
        отпускали ни с чем. Теперь сотрудник может сказать «закрыть нечем», и дальше всё
        идёт обычным путём: бот создаст сделку, увидит список незакрытого, автоцену не
        поставит и позовёт администратора («Ожидает оценку»).

        Что именно осталось непрочитанным — в журнал точки и в нашу оценку на сервере:
        иначе потом не узнать, что оценщик назначал цену по неполной проверке."""
        нет = self.s_work.отдали_человеку()
        if not нет:
            return
        что = [str(x.get("что")) for x in нет]
        log_line("оценку отдали человеку: закрыть нечем — " + ", ".join(что))
        self._дослать_на_сервер({"оценит_человек": {"что": что, "когда": datetime.now().isoformat(
            timespec="seconds")}})

    def _цвет_выбрали(self, цвет: str):
        """База IMEI цвета не дала, и его выбрал сотрудник кнопкой — записываем это.

        Цвет не читается кабелем: на новых iOS служба MobileGestalt закрыта и молчит, а
        база IMEI отвечает не всегда (за месяц не ответила по 161 проверке из 1299). Тогда
        цвет называет сотрудник — и до 01.12.2026 его слово нигде у нас не оставалось: оно
        уезжало с посылкой в Оценку, а в нашей оценке поле цвета было пустым и в отчёте
        навсегда висело «обязательное не прочитано: цвет». По записи нельзя было отличить
        «сотрудник не ответил» от «ответил, а мы не записали» — на этом я сам ошибся в
        разборе 01.12.2026.

        Цвет — строка прайса, поэтому вместе с записью заново спрашиваем цену: до ответа
        сотрудника обязательное было не закрыто и бот цену не считал.

        Кладём это ОТДЕЛЬНЫМ полем, а не в паспорт: паспорт — то, что сказали кабель и база
        IMEI, и подмена там стёрла бы различие «цвет назвала база» и «цвет назвал человек».
        Касса на следующей же перерисовке приняла бы свою запись за ответ базы, убрала
        кнопки и забыла выбор — на этом поймал тест про перерисовку."""
        if not цвет or self.state != "work" or self.last is None:
            return
        # Запрет снимается тем же счётом, которым его ставили: цвет сотрудник закрыл, но
        # отчёт об этом сам не знает — список в нём пересчитываем на экране кассы.
        осталось = [{"ключ": x.get("ключ"), "что": x.get("что"), "зачем": x.get("зачем")}
                    for x in self.s_work.обязательное_не_прочитано()]
        log_line(f"цвет выбрал сотрудник: {цвет}")
        # В слепок — тоже: отчёт пересобирается, когда сотрудник отвечает по деталям, и без
        # цвета в слепке он снова стал бы «непрочитанным» (а с ним пропала бы автоцена).
        self._дослать_на_сервер({"цвет_сотрудником": цвет, "обязательное_не_прочитано": осталось},
                                слепок={"цвет_сотрудником": цвет})
        self._цена_пересчитать()

    def _объём_выбрали(self, гб: int):
        """Запечатанный: база IMEI объёма не дала, и сотрудник взял его с коробки — записываем
        это в нашу оценку отдельным полем, как цвет, и собираем посылку заново.

        12.12.2026 на точке 7/12 по новому iPhone 17 база ответила «iPhone 17» без объёма и
        цвета. Цвет сотрудник выбрал кнопкой, а объём ввести было негде: касса ждала его
        только от базы, посылку было не собрать («не хватает: объём памяти»), и телефон
        оформляли в боте руками."""
        if not гб or self.state != "work" or self.last is None:
            return
        log_line(f"объём памяти с коробки назвал сотрудник: {int(гб)} ГБ")
        self._дослать_на_сервер({"объём_сотрудником": int(гб)}, слепок={"объём_сотрудником": int(гб)})
        self._цена_пересчитать()

    def _дослать_на_сервер(self, добавка: dict, слепок: dict = None):
        """Дописать в сохранённую на сервере оценку то, что появилось ПОСЛЕ её создания:
        результат теста на телефоне и чек.

        Оценка уходит на сервер сразу после кабеля, а тест и чек случаются позже. Без этого
        в общей базе остался бы обрезанный аппарат: проверка есть, а чем кончилось — нет.
        Сервера нет — всё то же лежит в out/ на точке и уходит в Оценку карточкой."""
        import json as _json
        from pintel_core.devicelink import snapshot as _snap
        if self.last is None:
            return
        # В отчёт кладём ВСЕГДА, даже когда слать некуда: этот отчёт — то, что уедет в
        # МойСклад и в заключение. В режиме обновления оценка создаётся позже самих отметок,
        # и без этого тест с анкетой не попали бы в неё вовсе.
        rep = dict(self.last.get("report") or {})
        rep.update(добавка)
        self.last["report"] = rep
        # Правка слепка — и в сам слепок: из него отчёт пересобирается на каждый ответ
        # сотрудника по деталям, и то, что не попало в слепок, на пересборке теряется.
        if слепок and isinstance(self.last.get("snap"), dict):
            self.last["snap"].update(слепок)
        # ...и в папку этой проверки на диске: из неё собирается повторный заход того же
        # телефона, а записана она была до ответов сотрудника. Без этого второй заход
        # выбрасывал его ответы и запрет вставал заново (08.12.2026, Озен Зиба).
        if self.last.get("out"):
            previous.дописать(self.last["out"], отчёт=rep, слепок=слепок)
        сервер = self.last.get("server") or {}
        ev_id = сервер.get("id")
        if not (self.client.enabled and ev_id) or сервер.get("локально"):
            return
        тело = _json.loads(_snap.dumps(rep))
        патч = _json.loads(_snap.dumps(слепок)) if слепок else None
        self._run(lambda: self.client.update_evaluation(ev_id, тело, патч),
                  err=lambda e: log_line(f"оценка на сервере не обновилась: {e}"))

    # ---------- тест на телефоне клиента ----------
    def _экран_проверок(self):
        """Чей это тест: сделки или скрытого режима обновления. Экраны разные, порядок один."""
        return self.s_ms if self.мс_режим else self.s_work

    def новый_код_теста(self):
        """Новый одноразовый код и QR на страницу теста. Код свой на каждую сделку: другое
        устройство не подбросит результат в чужую сделку.

        Адрес — на нашем домене: там HTTPS, а значит телефон пускает страницу к микрофону
        (по локальной сети Safari этого не разрешает) и открывается она с любой сети, хоть
        с мобильного интернета. Пока сервер не ответил, QR не показываем вовсе: адрес кассы
        в локальной сети открывается только с её же Wi-Fi, и телефон, успевший его считать,
        грузил бы страницу без конца. Сервер не настроен или не ответил — остаётся
        мини-сервер в самом киоске, и на экране сказано, что нужен Wi-Fi точки.

        «Другой код», пока результата нет, прежние коды сделки не отменяет (`коды_теста`):
        тест, который клиент прошёл по прошлому QR, касса примет тоже. Результат уже был —
        значит, сотрудник хочет тест заново, и старые коды в счёт не идут.
        """
        from pintel_core.external import ocenka_media
        прежние = [] if (self.тест_телефона or self._тест_закрыт()) else self.коды_теста
        self.тест_телефона = {}
        self.тест_через_сервер = False
        self.ссылка_теста = ""
        if self._android_связь:
            self._android_связь["тест_открыт"] = False   # новый код — открыть на телефоне заново
        self.тест_опрос.stop()
        self.код_теста = ocenka_media.новый_код(16)      # длиннее: этот код живёт в интернете
        self.коды_теста = (прежние + [self.код_теста])[-3:]
        phoneweb.открыть(self.код_теста, self._тест_из_сети, ещё=self.коды_теста[:-1])
        self._экран_проверок().set_тест({})
        токен = self.код_теста
        if not self.client.enabled:
            self._тест_по_локальной_сети(токен, "касса без сервера")
            return
        log_line(f"тест на телефоне: код {токен}, спрашиваем адрес на домене")
        self._экран_проверок().показать_тест("", "Готовим код…")
        # Домен спрашиваем в отдельном потоке: сделка начинается с нажатия, и держать окно
        # на время запроса к серверу нельзя.
        self._run(lambda: self.client.открыть_тест(токен),
                  ok=lambda ссылка_домена: self._тест_на_домене(токен, ссылка_домена),
                  err=lambda e: self._тест_по_локальной_сети(токен, f"домен не ответил ({e})"))

    def _тест_на_домене(self, токен, ссылка):
        """Сервер завёл сессию теста: показываем его адрес и начинаем спрашивать результат."""
        if токен != self.код_теста or self._тест_закрыт():
            return
        if not ссылка:
            self._тест_по_локальной_сети(токен, "сервер не дал адрес")
            return
        self.тест_через_сервер = True
        self.ссылка_теста = ссылка
        self._экран_проверок().показать_тест(ссылка)
        self.тест_опрос.start(3000)
        log_line(f"тест на телефоне: домен, ссылка {ссылка}")
        self._android_тест()

    def _тест_по_локальной_сети(self, токен, почему_так=""):
        """Запасной путь: страницу отдаёт мини-сервер в самом киоске. Открывается она только
        с Wi-Fi точки, и это сказано на экране — иначе телефон на мобильном интернете грузит
        её без конца, а сотрудник не знает почему."""
        if токен != self.код_теста or self._тест_закрыт():
            return
        порт = phoneweb.текущий_порт()           # тот, что заняли на самом деле
        ссылка = phoneweb.ссылка(токен, порт) if self.веб_телефона else ""
        if not self.веб_телефона:
            подсказка = f"Порт {порт} занят другой программой — тест на телефоне не открыть."
        elif not ссылка:
            подсказка = ""                       # сети нет вовсе — окно скажет это само
        elif self.client.enabled:
            подсказка = ("Сервер не ответил — этот код откроется только с Wi-Fi точки. "
                         "Подключите телефон к нему или нажмите «Другой код».")
        else:
            подсказка = "Код откроется только с Wi-Fi точки — подключите телефон к нему."
        self.ссылка_теста = ссылка
        self._экран_проверок().показать_тест(ссылка, подсказка)
        self._android_тест()
        log_line(f"тест на телефоне: код {токен}, {почему_так + ' — ' if почему_так else ''}"
                 f"локальная сеть, ссылка {ссылка or 'нет'}")

    def _спросить_тест(self):
        """Пока клиент проходит тест на домене, касса спрашивает сервер: не готов ли.

        По локальной сети результат приходит к нам сам, а через домен он ложится в базу —
        узнать о нём можно только спросив. Запрос сетевой, поэтому в отдельном потоке и не
        больше одного зараз.

        Опрос идёт всю сделку, начиная с экрана привязки. Раньше «link» в списке не было, и
        первый же круг опроса глушил его насовсем: код теста заводится в начале сделки, а
        сотрудник в это время ещё сканирует QR привязки. Клиент потом проходил тест, телефон
        отдавал результат серверу, а касса его не спрашивала — выручала только кнопка
        «Другой код», которая запускала опрос заново.

        Спрашиваем по всем кодам сделки: клиент мог пройти тест по QR, который был на
        экране до «Другой код»."""
        if not (self.тест_через_сервер and self.код_теста) or self._тест_спрашиваем:
            return
        можно = ("ms_link", "ms_wait", "ms_scan", "ms_view") if self.мс_режим else \
                ("link", "intake", "scanning", "work")
        if self._тест_закрыт() or self.state not in можно:
            self.тест_опрос.stop()
            return
        self._тест_спрашиваем = True
        коды = list(reversed(self.коды_теста)) or [self.код_теста]

        def спросить():
            for n, токен in enumerate(коды):     # свежий код первым
                try:
                    res = self.client.результат_теста(токен)
                except Exception:                # noqa: BLE001
                    if n == 0:
                        raise
                    continue                     # прежний код сервер мог и не знать
                if res:
                    return res
            return {}

        self._run(спросить, ok=self._тест_спросили,
                  err=lambda _: setattr(self, "_тест_спрашиваем", False))

    def _тест_спросили(self, res):
        self._тест_спрашиваем = False
        if res:
            self.тест_опрос.stop()
            self._тест_с_телефона(res)

    def _тест_закрыт(self) -> bool:
        """Тест больше не ждём. В сделке — пройден или пропущен; в режиме обновления его
        вообще не требуют, поэтому ждём ровно до результата."""
        if self.мс_режим:
            return bool(self.тест_телефона)
        return self.s_work._тест_закрыт()

    def _тест_из_сети(self, данные):
        """Вызывается в потоке мини-сервера. Только переносим в поток окна."""
        self.тест_приехал.emit(dict(данные or {}))

    def _тест_с_телефона(self, данные):
        res = phonetest.разобрать(данные)
        if not phonetest.был(res):
            log_line("тест на телефоне: пришло пусто")
            return
        self.тест_телефона = res
        self.тест_опрос.stop()
        self._экран_проверок().set_тест(res)
        плох = ([имя for _, имя in phonetest.плохие(res)]
                + [имя for _, имя in phonetest.авто_плохие(res)])
        log_line("тест на телефоне: " + phonetest.словами(res))
        # Результат — часть отчёта: провал (руками клиента или у самого телефона) переводит
        # сделку в «Присутствует дефект», как отметка сотрудника, и автоцены у неё нет.
        rep = (self.last or {}).get("report") if not self.мс_режим else None
        if rep is not None and self.state == "work":
            android_mod.добавить_автотесты(rep, res)
            if phonetest.автотесты(res):
                self.s_work.показать(rep)
            self._классифицировать(rep)
        if self.мс_режим:
            # Сделки здесь нет, но оценка на сервере есть — значит и тест обязан лечь в неё:
            # иначе телефон со склада останется в базе без того, что мы про него узнали.
            self._дослать_на_сервер({"тест_телефона": res})
            return
        # результат — часть оценки, а не только экрана: дописываем его в то, что хранится
        self._дослать_на_сервер({"тест_телефона": res})
        if плох:
            # найденное руками кабель не видит, и состояние сделки обязано это учесть
            self.s_work.сказать("Тест на телефоне не прошёл: " + ", ".join(плох)
                                       + ". Сделка уйдёт на оценку человеку.")
        self._цена_пересчитать()

    def отправка_не_удалась(self, текст):
        self.s_work.занято("")
        self.s_work.сказать("Не ушло: " + текст)

    def _чек_данные(self, номер: str = "") -> dict:
        """Что печатается в чеке клиенту — из того, что уже есть на экране.

        Собрано отдельным методом, потому что чек нужен ДО отправки в Оценку: клиент стоит
        у кассы и уходит с бумагой, а ждать создания сделки ради номера незачем — номер в
        чеке и так наш, это код обмена с того же экрана, по которому бот создаст сделку.
        """
        поля = self.s_work.данные()
        сервер = (self.last or {}).get("server") or {}
        return {"номер": номер or self.код_медиа,
                "клиент": поля.get("имя"), "телефон": поля.get("телефон"),
                # Оценку провёл тот, к кому сделка привязана через бота. Имя из настроек
                # точки — запасное: его вписывали на точках до привязки, и там оно пустое
                # или общее на всех, поэтому в чеке стоял прочерк.
                "сотрудник": self.сотрудник or self.cfg.get("staff_name") or "",
                "точка": self.cfg.get("point") or "",
                "коробка": поля.get("коробка"), "шнур": поля.get("шнур"),
                "комментарий": поля.get("комментарий"), "фирма": self._фирма(),
                "цвет": поля.get("цвет"),          # выбран сотрудником, когда база его не дала
                # что назвали клиенту и что подсказал прайс — в чеке не печатается, лежит
                # при оценке на сервере, чтобы расхождение было видно и без базы Оценки
                "сумма_клиенту": поля.get("сумма_клиенту"), "автоцена": поля.get("автоцена"),
                # отчёт по тестам внизу чека: тест на телефоне клиента и проверки руками
                "тест": dict(поля.get("тест") or self.тест_телефона or {}),
                "тест_пропущен": поля.get("тест_пропущен") or "",
                "ручная": dict(поля.get("ручная") or {}),
                "состояние": ocenka.состояние_словами(self.анкета.get("состояние")),
                "статус": self.статус_сделки,
                # чек живёт и на домене: QR на бумаге ведёт на ту же страницу
                "ссылка": сервер.get("ссылка_чека") or ""}

    def сделка_ушла(self, итог):
        self.s_work.занято("")
        код = итог.get("код") or self.код_медиа
        if self._android_связь:
            # отладку касса выключит сама при уходе с экрана; Auto Blocker и отзыв
            # разрешений — руками, и сказать об этом надо сейчас, пока телефон ещё здесь
            шаги = android_adb.подсказка_после(self._android_связь.get("производитель"))
            self.s_work.сказать("На телефоне клиента: " + "; ".join(шаги) + ".", беда=False)
        self.сделка = self._чек_данные(код)
        self._дослать_на_сервер({"чек": dict(self.сделка)})
        if итог.get("через") == "сервер":
            # Сделку создаёт бот — через секунду-другую. Ждём её номер и показываем его
            # здесь же: иначе сотрудник не знает, дошло ли вообще.
            self._ждём_сделку = True
            исход = getattr(self, "_исход", None) or {}
            решение = исход.get("решение") or _ом.СДАЁТ
            кто = self.сотрудник or "сотрудника"
            # Каждая концовка — в журнал одной строкой «исход — …»: по ним считают, чем
            # кончаются диагностики на точках (до 10.12.2026 65 сеансов из 191 кончались ничем,
            # и почему — было не узнать).
            if решение == _ом.НЕ_СДАЁТ:
                # Закрытой сделке медиа не нужны. Причина названа на кассе — сделка закрыта с
                # ней; «Другое» или прежняя сборка — причину бот спросит у сотрудника.
                причина = _ом.причина_словами(исход)
                self.s_work.ушло(код, (f"Закрыто: {причина}." if причина
                                       else "Закрыто. Причину бот спросит у сотрудника в личке.")
                                 + "\nКасса свободна.", исход=исход)
                log_line(f"оценка {код}: исход — {_ом.исход_словами(исход)}; сотрудник {кто}")
            elif решение == _ом.ПОДУМАЕТ:
                self.s_work.ушло(код, "Ждём клиента. Сделка сохранена, касса свободна.\n"
                                      "Вернётся — «Выкуп» в боте; завтра бот сам спросит сотрудника.",
                                 исход=исход)
                log_line(f"оценка {код}: исход — подумает, ждём клиента; сотрудник {кто}")
            elif self.привязан:
                # бот сейчас напишет сотруднику и попросит фото и видео; сделка — после них
                self.s_work.ушло(код, "", ждём_медиа=True)
                старая = (self.s_work.продолжаем or {}).get("сделка")
                log_line(f"оценка {код}: исход — сдаёт"
                         + (f", продолжаем сделку № {старая}" if старая else "")
                         + f"; отправлена, бот просит медиа у {кто}")
            else:
                self.s_work.ушло(код, "Сделка создаётся. Номер появится здесь.")
            self.медиа_опрос.start(2000)
        else:
            self._ждём_сделку = False
            self.медиа_опрос.stop()             # карточка ушла, дальше её подтверждают
            self.s_work.ушло(код, "Оценщик подтверждает сделку в Telegram — "
                                  "там появится её номер.")

    def напомнить_о_медиа(self):
        """Кнопка «Напомнить в боте»: сотрудник потерял запрос фото и видео — сервер пишет
        ему от имени бота ещё раз. Сама сделка цела и без этого."""
        код = self.код_медиа
        if not код:
            return
        self.s_work.напоминание(None)
        log_line(f"оценка {код}: просим бот напомнить сотруднику про медиа")
        self._run(lambda: self.client.напомнить_о_медиа(код),
                  ok=self.s_work.напоминание,
                  err=lambda текст: self.s_work.напоминание({"отправлено": False, "почему": текст}))

    def _фирма(self):
        """Реквизиты для шапки чека — из настроек точки."""
        c = self.cfg
        return {"название": c.get("company_name"), "адрес": c.get("company_address"),
                "телефон": c.get("company_phone"), "сайт": c.get("company_site"),
                "бин": c.get("company_bin")}

    @staticmethod
    def _чего_не_хватает_для_чека(сделка: dict) -> list:
        """Какие этапы ещё не пройдены для сертификата. Пусто — печатать можно.

        Пункт, который НЕ прошёл, этап не держит: сертификат с честным сбоем и нужен
        покупателю. Держит только непройденный этап."""
        from pintel_core import phonetest
        from pintel_core.external import ocenka_media
        тест = (сделка or {}).get("тест") or {}
        ручная = (сделка or {}).get("ручная") or {}
        нет = []
        if not (phonetest.готов(тест) or (сделка or {}).get("тест_пропущен")):
            не_прошли = [имя for имя, ответ in phonetest.коротко(тест) if ответ is None]
            нет.append("тест на телефоне" + (f" ({', '.join(не_прошли)})" if не_прошли else ""))
        if not ocenka_media.готова(ручная):
            не_отмечено = [имя for ключ, имя, _ in ocenka_media.ПУНКТЫ if ручная.get(ключ) is None]
            нет.append("проверки руками" + (f" ({', '.join(не_отмечено)})" if не_отмечено else ""))
        return нет

    def напечатать_чек(self):
        """Чек A4 клиенту: складываем страницу и открываем — печать из окна просмотра.

        Печатать можно, как только фото и видео дошли до бота, — не дожидаясь отправки в
        Оценку: клиенту нужна бумага, а не наш порядок шагов. Если сделка ещё не ушла, тот
        же чек дописывается в оценку на сервере, чтобы он не остался только на бумаге.

        Но не раньше теста и проверок руками (владелец, 19.11.2026): сертификат обещает
        покупателю, что телефон проверили целиком, и напечатанный до теста он показывает
        пустой блок проверок. Ссылка на домене в этом случае тоже ещё не отдаётся."""
        from pintel_core import receipt
        rep = (self.last or {}).get("report") or {}
        сделка = self.сделка or self._чек_данные()
        нет = self._чего_не_хватает_для_чека(сделка)
        if нет:
            self.s_work.сказать("Сертификат будет после проверок. Осталось: " + "; ".join(нет))
            log_line("чек не напечатан: " + "; ".join(нет))
            return
        путь = os.path.join(data_dir(), "out", f"сертификат_{сделка.get('номер') or 'без-номера'}.html")
        with open(путь, "w", encoding="utf-8") as f:
            f.write(receipt.html(сделка, rep))
        try:
            if hasattr(os, "startfile"):
                os.startfile(путь)                     # Windows: откроется браузер, дальше Ctrl+P
            else:
                import webbrowser
                webbrowser.open("file://" + путь)
        except Exception as e:                         # noqa: BLE001
            log_line(f"чек не открылся: {e}")
        self.s_work.итог_текст.setText("Сертификат сохранён: " + путь)
        if not self.s_work.отправлено:
            # Сделки ещё нет, а чек уже напечатан — пусть он будет и в оценке на сервере:
            # иначе в общей базе останется проверка без того, что клиент унёс с собой.
            self._дослать_на_сервер({"чек": dict(сделка)})
            self.s_work.сказать("Сертификат открыт для печати. Сделку в Оценку ещё не отправили.",
                                беда=False)
        log_line(f"чек напечатан до отправки: {путь}" if not self.s_work.отправлено
                 else f"чек напечатан: {путь}")

    def _прервано(self):
        """Телефон прочитан, исход не выбран — а сделку бросают (окно закрывают, сервер
        велел перезапуститься). В журнал обязательно: «65 сеансов ничем не кончились» должно
        стать цифрой по точкам, а не загадкой."""
        э = getattr(self, "s_work", None)
        if э is not None and getattr(э, "готово", False) and not э.отправлено and self.код_медиа:
            log_line(f"оценка {self.код_медиа}: исход — прервано, телефон прочитан, ответа нет")

    def go_home(self):
        self._прервано()
        phoneweb.закрыть()                      # ссылка из прошлой сделки больше не работает
        self.тест_опрос.stop()
        self.медиа_опрос.stop()
        self.return_timer.stop()
        if self.pipeline and self.pipeline.isRunning():
            self.pipeline.cancel.set()                 # слушатель истории больше не нужен
            self.pipeline.остановить_слушателя()
        if self.android and self.android.isRunning():
            self.android.cancel.set()                  # телефон так и не включили — не ждём
        self._android_убрать()
        self.state = "idle"
        self.last = None
        if self.мс_режим:
            log_line("режим обновления МойСклада: выключен")
        self.мс_режим, self._мс_запрос, self._мс_товар = False, "", {}
        self.s_link.режим("сделка")
        self._вопрос_истории += 1               # сделку бросили — ответ по ней уже не нужен
        self.сделка, self.код_медиа, self.анкета = {}, "", {}
        self.привязан, self.сотрудник = False, ""
        self._цена_подпись = self._цена_запрос = self._цена_сорвалось = ""
        self._цена_попыток = 0
        self._ждём_сделку = False
        self.код_теста, self.коды_теста, self.тест_телефона = "", [], {}
        self.статус_сделки = self.переклассификация = None
        self.s_main.set_device("found" if self.кабель == READY else "wait")
        self.show_screen(self.s_main)
        if self._модем_замечен:
            # в этой сделке телефон стал сетью кассы — драйвер режима модема включён (на новом
            # компьютере он появляется с первым таким телефоном): отключаем, пока клиента нет
            self._модем_замечен = False
            QTimer.singleShot(4000, self.модем_проверить)


def light_palette():
    """Программа всегда светлая, какая бы тема ни стояла в Windows."""
    pal = QPalette()
    for role in (QPalette.Window, QPalette.Base, QPalette.AlternateBase, QPalette.Button, QPalette.ToolTipBase):
        pal.setColor(role, QColor(ui.C["ground"]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.ToolTipText):
        pal.setColor(role, QColor(ui.C["ink"]))
    pal.setColor(QPalette.Highlight, QColor(ui.C["action"]))
    pal.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    pal.setColor(QPalette.PlaceholderText, QColor(ui.C["muted"]))
    return pal


def main(argv=None):
    # повышенный запуск «поставить службу Apple»: без окна, сделал — вышел (apple_service)
    код = apple_service.точка_входа(list(argv or sys.argv))
    if код is not None:
        return код
    cfg = config.load()
    if sys.platform == "win32":
        os.environ.setdefault("QT_QPA_PLATFORM", "windows:darkmode=0")   # не следовать тёмной теме Windows
    if sys.platform == "win32":
        # своя метка приложения: без неё Windows держит на панели задач значок-заглушку
        # и не знает, что окно и ярлык — одна программа
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Pintel.Diagnostics")
        except Exception:                                    # noqa: BLE001 — значок не повод не запуститься
            pass
    app = QApplication(argv or sys.argv)
    app.setApplicationName(ui.НАЗВАНИЕ)
    app.setWindowIcon(QIcon(os.path.join(ui.ASSETS, "icon.ico")))   # окно и панель задач
    app.setStyle("Fusion")
    app.setPalette(light_palette())
    ui.load_fonts()
    app.setFont(ui.app_font())
    app.setStyleSheet(ui.QSS)
    w = KioskWindow(cfg)
    w.resize(1920, 1080)
    if cfg.get("fullscreen", True):
        w.showFullScreen()
    else:
        w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
