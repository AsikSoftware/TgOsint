# -*- coding: utf-8 -*-
"""Подключение к iPhone с человеческими состояниями и готовностью служб.

Состояния (для интерфейса и журнала):
  NO_DRIVER      — usbmuxd недоступен: службы Apple нет или она не запущена
                   (ставит и чинит её `apple_service`)
  NO_DEVICE      — на USB нет телефона
  LOCKED         — телефон заблокирован паролем, сопряжение невозможно
  TRUST_PENDING  — вопрос «Доверять» отправлен, ждём ответа на экране телефона
  TRUST_STUCK    — отведённое время вышло, а ответа нет: вопрос не нажали или он не появился
  TRUST_LOST     — телефон не принял сопряжение: он забыл этот компьютер
  TRUST_DENIED   — нажали «Не доверять»
  TRUST_RETRY    — отказ пришёл быстрее, чем человек прочитал бы плашку: её не было,
                   телефон отказал сам — переспрашиваем после паузы (два повтора)
  TRUST_SILENT   — повторы не помогли: телефон отказывает сам, нужен кабель заново
  RESTORE_MODE   — телефон в режиме восстановления: по кабелю он не читается
  READY          — сопряжены, lockdown отвечает
  ERROR          — иное, с текстом

Главная выстраданная вещь: сразу после «Доверять» служба диагностики
отказывает первому запросу. open_diagnostics() пробует до шести раз
с паузами и считает ответ готовым только когда узел батареи реально
прочитался.

Вторая: запрос доверия — ОДИН на одно подключение кабеля. Пара ключей и вопрос на экране
телефона создаются один раз, и дальше библиотека сама переспрашивает телефон по тому же
соединению — это он переносит спокойно. Ломало его другое: цикл ожидания звал connect()
примерно раз в секунду, а каждый такой вызов поднимал новое соединение с новым
сертификатом. Телефон при этом не показывал вопрос «Доверять» вовсе — сотрудник смотрел
на «ждём Доверять» и на телефон без плашки, и так уходило 15 аппаратов в неделю.
Поэтому цикл ожидания, пока вопрос висит, к телефону не подключается вовсе: он смотрит
только список USB.
"""
import asyncio, os, time
from dataclasses import dataclass, field
from pathlib import Path

from pymobiledevice3 import usbmux
from pymobiledevice3.exceptions import (
    ConnectionFailedError, ConnectionFailedToUsbmuxdError, DeviceNotFoundError,
    FatalPairingError, IncorrectModeError, MuxException, NoDeviceConnectedError, NotPairedError,
    NotTrustedError, PairingDialogResponsePendingError, PairingError,
    PasscodeRequiredError, PasswordRequiredError, UserDeniedPairingError,
)
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.diagnostics import DiagnosticsService

NO_DRIVER, NO_DEVICE, LOCKED, TRUST_PENDING, TRUST_DENIED, READY, ERROR = (
    "NO_DRIVER", "NO_DEVICE", "LOCKED", "TRUST_PENDING", "TRUST_DENIED", "READY", "ERROR")
RESTORE_MODE = "RESTORE_MODE"
TRUST_STUCK, TRUST_LOST = "TRUST_STUCK", "TRUST_LOST"
# Телефон ответил отказом быстрее, чем человек успел бы прочитать плашку: её и не было.
# TRUST_RETRY — спрашиваем ещё раз после паузы; TRUST_SILENT — не помогло, кабель заново.
TRUST_RETRY, TRUST_SILENT = "TRUST_RETRY", "TRUST_SILENT"

HUMAN = {
    NO_DRIVER: ("Служба Apple не отвечает. Программа чинит её сама: на экране ожидания — "
                "кнопка «Починить связь с iPhone», в докторе — `pintel-doctor link --install`. "
                "Затем воткните кабель заново."),
    NO_DEVICE: "Телефон не подключён. Нужен кабель для передачи данных, не только зарядки.",
    LOCKED: "Телефон заблокирован — разблокируйте экран.",
    TRUST_PENDING: "На телефоне нажмите «Доверять» и введите код-пароль.",
    TRUST_STUCK: ("Телефон не ответил на вопрос «Доверять». Разблокируйте его экран, отключите "
                  "кабель и подключите снова — вопрос появится заново. Если плашки на телефоне "
                  "нет и после этого — смените кабель или порт."),
    TRUST_LOST: ("Телефон не принял этот компьютер — он забыл прошлое сопряжение. Отключите "
                 "кабель и подключите снова, разблокировав экран: телефон спросит «Доверять»."),
    TRUST_DENIED: "На телефоне нажали «Не доверять». Переподключите кабель и нажмите «Доверять».",
    TRUST_RETRY: ("Телефон отказал сам, не показав запрос — спрашиваем ещё раз. Разблокируйте "
                  "экран телефона."),
    TRUST_SILENT: ("Телефон не показывает запрос «Доверять» — отказывает сам. Разблокируйте "
                   "экран, отключите кабель и подключите снова. Не помогло — на телефоне: "
                   "Настройки → Экранное время → Контент и конфиденциальность → "
                   "Аксессуары: разрешить."),
    RESTORE_MODE: ("Телефон в режиме восстановления — в нём он по кабелю не читается. "
                   "Выведите его оттуда: нажмите и отпустите «громкость +», нажмите и "
                   "отпустите «громкость −», затем держите боковую кнопку, пока не появится "
                   "яблоко."),
    READY: "Телефон на связи.",
    ERROR: "Ошибка связи с телефоном.",
}

# Отказы, которые телефон выдаёт отдельным службам (отчёты о панике, профили, джейлбрейк).
# Сотрудник читает их в строке «не прочиталось», и по-английски они для него пустой звук:
# «panic full: NotPairedError: Device is not paired.» не подсказывает ничего, а подсказать
# есть что — на телефоне сбросилось доверие, надо нажать «Доверять» и прочитать заново.
# Три таких аппарата на 659 эталонах, все живые: 19 и 23 ноября 2026.
ОТКАЗЫ_СЛУЖБ = {
    "NotPairedError": "телефон перестал доверять этому компьютеру — нажмите на нём "
                      "«Доверять» и прочитайте заново",
    "PasswordRequiredError": "телефон заблокирован — разблокируйте экран и прочитайте заново",
    "ConnectionTerminatedError": "связь по кабелю оборвалась — смените кабель или порт",
    "ConnectionFailedToUsbmuxdError": "служба Apple не отвечает — нажмите «Починить связь с iPhone»",
    "DeviceNotFoundError": "телефон пропал с кабеля",
    "TimeoutError": "телефон не ответил вовремя",
    "ConnectionAbortedError": "связь по кабелю оборвалась — смените кабель или порт",
}


def отказ_словами(exc) -> str:
    """Отказ службы телефона → строка, которую читает сотрудник.

    Незнакомое исключение отдаём как есть: соврать про причину хуже, чем показать её имя."""
    имя = type(exc).__name__
    return ОТКАЗЫ_СЛУЖБ.get(имя) or f"{имя}: {str(exc)[:120]}"


def pair_records_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/share")
    p = Path(base) / "Pintel" / "pair_records"
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class LinkStatus:
    state: str
    detail: str = ""
    serial: str = ""
    lockdown: object = None
    attempts: int = 0
    timings: dict = field(default_factory=dict)
    # что телефон говорит о себе ДО «Доверять»: модель, iOS, серийник. Так 3uTools показывает
    # карточку аппарата, пока клиент ещё не нажал «Доверять»
    сведения: dict = field(default_factory=dict)

    @property
    def human(self):
        строка = HUMAN.get(self.state, self.state) + (
            f" ({self.detail})" if self.detail and self.state in (ERROR, TRUST_RETRY, TRUST_SILENT,
                                                                   TRUST_DENIED) else "")
        подпись = self.подпись_телефона
        return f"{подпись} — {строка}" if подпись else строка

    @property
    def подпись_телефона(self) -> str:
        """«iPhone 14 Pro · iOS 18.7.8» — то, что известно и без сопряжения."""
        с = self.сведения or {}
        модель = с.get("модель") or с.get("ProductType") or ""
        ios = с.get("ios") or с.get("ProductVersion") or ""
        return " · ".join(x for x in (модель, f"iOS {ios}" if ios else "") if x)


async def _закрыть(ld):
    """Закрыть соединение, чем бы оно ни кончилось."""
    if ld is None:
        return
    try:
        итог = ld.close()
        if asyncio.iscoroutine(итог):
            await asyncio.wait_for(итог, 3)
    except Exception:                                            # noqa: BLE001
        pass


def разобрать_сведения(all_values) -> dict:
    """Ответ lockdown на общие ключи → карточка аппарата словами."""
    все = dict(all_values or {})
    from ..analysis.passport import MODELS
    pt = str(все.get("ProductType") or "")
    return {k: v for k, v in {
        "модель": MODELS.get(pt) or (pt or None),
        "код_модели": pt or None,
        "ios": все.get("ProductVersion") or None,
        "сборка": все.get("BuildVersion") or None,
        "серийник": все.get("SerialNumber") or None,
        "класс": все.get("DeviceClass") or None,
    }.items() if v}


async def сведения_без_доверия(serial=None, ждать=8.0) -> dict:
    """Что телефон отдаёт БЕЗ сопряжения: модель, iOS, сборка, серийник.

    lockdown отвечает на эти ключи до «Доверять» — pymobiledevice3 читает их в
    `_initialize()`, ещё до проверки пары. Ради них и открываем соединение с `autopair=False`:
    пусть сотрудник видит, какой аппарат на кабеле, даже если клиент ещё не нажал «Доверять»
    или телефон вообще не даёт себя прочитать. Ничего не вышло — пустой словарь."""
    ld = None
    try:
        ld = await asyncio.wait_for(create_using_usbmux(
            serial=serial, autopair=False, label="PintelKiosk",
            pairing_records_cache_folder=pair_records_dir()), ждать)
        return разобрать_сведения(getattr(ld, "all_values", None))
    except Exception:                                            # noqa: BLE001 — это подсказка, не чтение
        return {}
    finally:
        await _закрыть(ld)


async def list_usb():
    """Телефоны на USB. (NO_DRIVER, NO_DEVICE, или список MuxDevice.)"""
    try:
        devs = await usbmux.list_devices()
    except (ConnectionFailedToUsbmuxdError, MuxException, OSError, ConnectionRefusedError) as e:
        return NO_DRIVER, str(e), []
    usb = [d for d in devs if d.is_usb]
    if not usb:
        return NO_DEVICE, "", []
    return READY, "", usb


async def connect(serial=None, trust_timeout=0.0):
    """Одна попытка подключения.

    `trust_timeout=0` — вопрос «Доверять» на телефоне НЕ поднимаем вовсе: открываем
    соединение без сопряжения и смотрим, сопряжены ли уже. Ни ключей, ни плашки на экране —
    так и опрашивает цикл ожидания.

    `trust_timeout>0` — один запрос доверия: одно соединение, одна пара ключей, один вопрос
    на экране телефона и столько секунд на ответ. Время вышло — TRUST_STUCK, а не
    «ждём Доверять» по кругу."""
    t0 = time.monotonic()
    t_вопрос = None                 # когда ушёл запрос «Доверять»
    ld = None
    сведения = {}
    try:
        ld = await create_using_usbmux(
            serial=serial, autopair=False, label="PintelKiosk",
            pairing_records_cache_folder=pair_records_dir())
        сведения = разобрать_сведения(getattr(ld, "all_values", None))
        if not getattr(ld, "paired", False):
            if trust_timeout <= 0:
                await _закрыть(ld)
                return LinkStatus(TRUST_PENDING, serial=serial or "", сведения=сведения)
            t_вопрос = time.monotonic()
            await ld.pair(timeout=trust_timeout)                 # ключи и вопрос — один раз
            if not await ld.validate_pairing():
                raise FatalPairingError("телефон согласился, но сеанс не открылся")
            сведения = разобрать_сведения(getattr(ld, "all_values", None)) or сведения
        st = LinkStatus(READY, lockdown=ld, serial=getattr(ld, "udid", "") or serial or "",
                        сведения=сведения)
        st.timings["подключение_с"] = round(time.monotonic() - t0, 2)
        return st
    except PairingDialogResponsePendingError:
        await _закрыть(ld)
        # ждали отведённое время и не дождались: вопрос висит нетронутым или не появился
        return LinkStatus(TRUST_STUCK if trust_timeout > 0 else TRUST_PENDING,
                          serial=serial or "", сведения=сведения)
    except (UserDeniedPairingError,):
        await _закрыть(ld)
        st = LinkStatus(TRUST_DENIED, serial=serial or "", сведения=сведения)
        # За сколько пришёл отказ. Человек читает плашку и жмёт дольше четырёх секунд;
        # отказ за секунду-две — телефон отказал сам, плашки не было (09.12.2026: половина
        # всех «нажали Не доверять» за неделю пришла за 1–2 с).
        st.timings["ответ_с"] = round(time.monotonic() - (t_вопрос or t0), 1)
        return st
    except (PasswordRequiredError, PasscodeRequiredError):
        await _закрыть(ld)
        return LinkStatus(LOCKED, serial=serial or "",
                          сведения=сведения or await сведения_без_доверия(serial))
    except (NotTrustedError, NotPairedError):
        await _закрыть(ld)
        # Это не «ждём Доверять»: телефон ОТКАЗАЛ по уже существующей паре. Сотруднику
        # надо переподключить кабель, а не смотреть на телефон в ожидании плашки.
        return LinkStatus(TRUST_LOST, serial=serial or "",
                          сведения=сведения or await сведения_без_доверия(serial))
    except (NoDeviceConnectedError, DeviceNotFoundError):
        await _закрыть(ld)
        return LinkStatus(NO_DEVICE)
    except (ConnectionFailedToUsbmuxdError, MuxException):
        await _закрыть(ld)
        return LinkStatus(NO_DRIVER)
    except IncorrectModeError as e:
        # Телефон отвечает не lockdown, а restored — это режим восстановления. Сотрудник
        # видел «Ошибка связи с телефоном (IncorrectModeError: …)» и переподключал кабель по
        # кругу: за один вечер такого набралось полторы сотни строк в журнале точки.
        await _закрыть(ld)
        return LinkStatus(RESTORE_MODE, detail=str(e)[:160], serial=serial or "")
    except asyncio.CancelledError:
        await _закрыть(ld)
        raise
    except (FatalPairingError, PairingError, ConnectionFailedError) as e:
        await _закрыть(ld)
        return LinkStatus(ERROR, detail=f"{type(e).__name__}: {e}", сведения=сведения)
    except Exception as e:
        await _закрыть(ld)
        return LinkStatus(ERROR, detail=f"{type(e).__name__}: {e}", сведения=сведения)


async def второе_соединение(ld):
    """Ещё одно соединение lockdown с тем же телефоном — под вопрос, ответ на который телефон
    может считать долго (память). Сопряжение уже есть, диалога «Доверять» не будет."""
    return await create_using_usbmux(
        serial=getattr(ld, "udid", None) or None, autopair=False, label="PintelKiosk",
        pairing_records_cache_folder=pair_records_dir())


ЖДАТЬ_ПОДКЛЮЧЕНИЕ = 12.0        # сколько ждём ответа lockdown при подключении
ЖДАТЬ_ДИАГНОСТИКУ = 6.0         # ...и на одну попытку открыть службу диагностики
ЖДАТЬ_ДОВЕРИЕ = 60.0            # ...и сколько держим один вопрос «Доверять» на телефоне
МГНОВЕННЫЙ_ОТКАЗ_С = 4.0        # отказ быстрее — не человек нажал, а телефон отказал сам
ПАУЗЫ_ПОСЛЕ_ОТКАЗА = (1.5, 4.0)  # и столько ждём перед повторным вопросом (два повтора)


def _итог_запроса(задача):
    """Чем кончился запрос доверия. connect() сам ничего не бросает, но задачу могли снять."""
    try:
        return задача.result()
    except asyncio.CancelledError:
        return LinkStatus(TRUST_PENDING)
    except Exception as e:                                       # noqa: BLE001
        return LinkStatus(ERROR, detail=f"{type(e).__name__}: {e}")


async def wait_ready(poll=1.5, on_status=None, deadline=None, отмена=None, сдаться=(), грация=2.0):
    """Цикл ожидания до READY. on_status(LinkStatus) зовётся при смене состояния.

    Запрос доверия — ОДИН на одно подключение кабеля: он уходит задачей на `ЖДАТЬ_ДОВЕРИЕ`
    секунд, и пока она жива, цикл к телефону не подключается вовсе — смотрит только список
    USB. Так вопрос на экране телефона никто не сбивает. Кабель выдернули — задача снята,
    воткнули снова — спрашиваем заново. Время вышло — показываем TRUST_STUCK и больше не
    спрашиваем: пусть сотрудник переподключит кабель, а не смотрит на «ждём Доверять».

    `отмена` — проверка «работу отменили» (вызывается на каждом круге).
    `сдаться` — состояния, на которых возвращаемся, не дожидаясь READY, но только если они
    держатся дольше `грация` секунд: usbmuxd замечает воткнутый кабель не сразу, и первое
    «телефона нет» сразу после начала сделки ещё ничего не значит.

    Предел на само подключение обязателен: без него цикл зависает ВНУТРИ connect(), а не
    между опросами, и свой `deadline` соблюсти не может — окно кассы остаётся «подключаем»
    навсегда."""
    last = None
    запрос = None            # задача одного вопроса «Доверять»
    спрошено = ""            # серийник, которому его уже задали в это подключение кабеля
    итог_доверия = None      # чем он кончился: отказ, застряло
    повторов = 0             # сколько раз переспросили после мгновенного отказа
    не_раньше = 0.0          # когда можно спросить снова (пауза после отказа)
    с_каких_пор = time.monotonic()                               # когда состояние стало таким

    def сказать(st):
        nonlocal last, с_каких_пор
        if last is None or st.state != last.state:
            с_каких_пор = time.monotonic()
            if on_status:
                on_status(st)
        last = st
        return st

    async def снять():
        """Убрать запрос доверия. Он мог успеть закончиться удачей ровно в этот миг —
        тогда соединение надо закрыть, а не бросить открытым на ушедшем телефоне."""
        nonlocal запрос
        if запрос is None:
            return
        задача, запрос = запрос, None
        задача.cancel()
        try:
            итог = await задача
        except (asyncio.CancelledError, Exception):              # noqa: BLE001
            return
        if итог is not None and итог.lockdown is not None:
            await _закрыть(итог.lockdown)

    def мгновенный_отказ(st):
        """Отказ быстрее, чем человек прочитал бы плашку: её не было, телефон отказал сам."""
        return st.state == TRUST_DENIED and st.timings.get("ответ_с", 99.0) < МГНОВЕННЫЙ_ОТКАЗ_С

    try:
        while True:
            if отмена is not None and отмена():
                return last or LinkStatus(NO_DEVICE)
            состояние, detail, devs = await list_usb()
            serial = devs[0].serial if devs else ""
            if состояние != READY:
                await снять()                                    # кабеля нет — вопрос ни к чему
                спрошено, итог_доверия, повторов, не_раньше = "", None, 0, 0.0
                st = сказать(LinkStatus(состояние, detail))
            elif запрос is not None and serial == спрошено:
                if запрос.done():
                    st = _итог_запроса(запрос)
                    запрос = None
                    if st.state == READY:
                        сказать(st)
                        return st
                    if мгновенный_отказ(st):
                        # Плашки не было. Переспрашиваем — на том же кабеле это выручало
                        # (8 случаев из 39 за неделю); кончились повторы — честно говорим,
                        # что телефон отказывает сам, а не «нажали Не доверять».
                        за = st.timings.get("ответ_с")
                        if повторов < len(ПАУЗЫ_ПОСЛЕ_ОТКАЗА):
                            не_раньше = time.monotonic() + ПАУЗЫ_ПОСЛЕ_ОТКАЗА[повторов]
                            повторов += 1
                            спрошено, итог_доверия = "", None
                            st = LinkStatus(TRUST_RETRY, serial=serial,
                                            detail=f"отказ за {за:g} с, попытка {повторов + 1}",
                                            сведения=st.сведения)
                        else:
                            st = LinkStatus(TRUST_SILENT, serial=serial,
                                            detail=f"{повторов + 1} отказа подряд, каждый за {за:g} с",
                                            сведения=st.сведения)
                            st.timings["ответ_с"] = за
                            итог_доверия = st
                    else:
                        итог_доверия = st
                    сказать(st)
                else:
                    # вопрос висит на экране телефона — к аппарату не лезем
                    st = сказать(last if last is not None and last.state == TRUST_PENDING
                                 else LinkStatus(TRUST_PENDING, serial=serial))
            elif повторов and time.monotonic() < не_раньше and serial and last is not None \
                    and last.state == TRUST_RETRY:
                # пауза после мгновенного отказа: к телефону не лезем, ждём свой срок
                st = last
            else:
                await снять()
                try:
                    st = await asyncio.wait_for(connect(serial=serial, trust_timeout=0.0),
                                                ЖДАТЬ_ПОДКЛЮЧЕНИЕ)
                except asyncio.TimeoutError:
                    st = LinkStatus(ERROR, detail=f"lockdown не ответил за {ЖДАТЬ_ПОДКЛЮЧЕНИЕ:g} с")
                if st.state == TRUST_PENDING and serial and serial == спрошено:
                    # этому аппарату уже спрашивали и не вышло: держим тот ответ, а не
                    # «нажмите Доверять» по кругу над телефоном без плашки
                    st = итог_доверия or st
                сказать(st)
                if st.state == READY:
                    return st
                if st.state == TRUST_PENDING and serial and serial != спрошено:
                    спрошено, итог_доверия = serial, None
                    запрос = asyncio.ensure_future(
                        connect(serial=serial, trust_timeout=ЖДАТЬ_ДОВЕРИЕ))
            if st.state in сдаться and time.monotonic() - с_каких_пор >= грация:
                return st
            if deadline and time.monotonic() > deadline:
                return st
            await asyncio.sleep(poll)
    finally:
        await снять()


async def open_diagnostics(ld, attempts=6, delays=(0.5, 1.0, 1.5, 2.0, 3.0, 3.0)):
    """Служба диагностики с проверкой готовности. Возвращает (svc, попыток)."""
    last = None
    for i in range(attempts):
        svc = DiagnosticsService(ld)
        try:
            await asyncio.wait_for(svc.connect(), ЖДАТЬ_ДИАГНОСТИКУ)
            probe = await asyncio.wait_for(svc.ioregistry(name="AppleSmartBattery"),
                                           ЖДАТЬ_ДИАГНОСТИКУ)
            if probe:
                return svc, i + 1
            last = RuntimeError("диагностика ответила пустым")
        except asyncio.TimeoutError:
            last = RuntimeError(f"диагностика не ответила за {ЖДАТЬ_ДИАГНОСТИКУ:g} с")
        except Exception as e:
            last = e
        try:
            await svc.close()
        except Exception:
            pass
        await asyncio.sleep(delays[min(i, len(delays) - 1)])
    raise RuntimeError(f"служба диагностики не ответила после {attempts} попыток: {last}")
