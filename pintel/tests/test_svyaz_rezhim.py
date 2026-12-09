# -*- coding: utf-8 -*-
"""Состояния связи, которые сотрудник должен понимать без нас."""
import asyncio
import types

from pymobiledevice3.exceptions import (
    IncorrectModeError, NotPairedError, PairingDialogResponsePendingError,
)

from pintel_core.devicelink import connect as c


def test_режим_восстановления_назван_словами(monkeypatch):
    """Телефон в режиме восстановления отвечает не lockdown, а restored. Раньше это
    вылезало как «Ошибка связи с телефоном (IncorrectModeError: …)», сотрудник решал, что
    дело в кабеле, и переподключал его по кругу: за вечер полторы сотни строк в журнале."""
    async def restored(**kw):
        raise IncorrectModeError("Incorrect mode returned. Got: {'Type': 'com.apple.mobile.restored'}")

    monkeypatch.setattr(c, "create_using_usbmux", restored)
    st = asyncio.run(c.connect(serial="KFFVKPDP2G"))
    assert st.state == c.RESTORE_MODE
    assert "восстановлен" in st.human.lower() and "громкость" in st.human.lower()
    assert "IncorrectModeError" not in st.human


def test_обычная_ошибка_связи_осталась_ошибкой(monkeypatch):
    async def беда(**kw):
        raise OSError("device busy")

    monkeypatch.setattr(c, "create_using_usbmux", беда)
    st = asyncio.run(c.connect(serial="X"))
    assert st.state == c.ERROR and "device busy" in st.human


# ───────────── один запрос «Доверять» на одно подключение кабеля ─────────────

class Замок:
    """Телефон на кабеле. `пара` — сопряжение с этим компьютером уже есть."""

    запросов = 0                 # сколько раз на всех телефонах поднимали вопрос «Доверять»
    соединений = 0               # сколько раз вообще открывали соединение

    def __init__(self, serial, пара=False):
        self.udid, self.paired, self.закрыт = serial, пара, False
        self.all_values = {"ProductType": "iPhone14,5", "ProductVersion": "18.7.8",
                           "SerialNumber": "F2LW104QPN", "UniqueDeviceID": serial}

    async def pair(self, timeout=None, private_key=None):
        Замок.запросов += 1
        await asyncio.sleep(timeout or 0)        # вопрос висит на экране и его не нажимают
        raise PairingDialogResponsePendingError()

    async def validate_pairing(self):
        self.paired = True
        return True

    async def close(self):
        self.закрыт = True


def _кабель(monkeypatch, серийники, пара=False):
    """Телефон на USB и соединения к нему. `серийники` — что отдаёт список USB по кругам."""
    Замок.запросов = Замок.соединений = 0
    замки = []

    async def создать(serial=None, autopair=True, **k):
        assert autopair is False, "соединение открываем без сопряжения: плашку поднимаем сами"
        Замок.соединений += 1
        замки.append(Замок(serial, пара=пара))
        return замки[-1]

    круг = {"n": -1}

    async def список():
        круг["n"] += 1
        s = серийники[min(круг["n"], len(серийники) - 1)]
        if not s:
            return c.NO_DEVICE, "", []
        return c.READY, "", [types.SimpleNamespace(serial=s)]

    monkeypatch.setattr(c, "create_using_usbmux", создать)
    monkeypatch.setattr(c, "list_usb", список)
    return замки


def _ждать(monkeypatch, кругов, **kw):
    """Прогнать цикл ожидания заданное число кругов и собрать состояния, которые он назвал."""
    сказано = []
    счёт = {"n": 0}

    def отмена():
        счёт["n"] += 1
        return счёт["n"] > кругов

    st = asyncio.run(c.wait_ready(poll=0.01, on_status=сказано.append, отмена=отмена, **kw))
    return st, [s.state for s in сказано]


def test_опрос_не_поднимает_плашку_доверия(monkeypatch):
    """Опрос в цикле не должен ни создавать ключи, ни поднимать вопрос на экране телефона:
    он только смотрит, сопряжены ли уже."""
    замки = _кабель(monkeypatch, ["UDID"])
    st = asyncio.run(c.connect(serial="UDID", trust_timeout=0.0))
    assert st.state == c.TRUST_PENDING and Замок.запросов == 0
    assert замки[0].закрыт, "соединение опроса не закрыли"
    assert st.сведения.get("модель") == "iPhone 13", "карточку аппарата видно и без доверия"


def test_vopros_doveriya_odin_na_odno_podkluchenie_kabelya(monkeypatch):
    """Самое дорогое место во всей связи. Раньше цикл ожидания звал connect() примерно раз
    в секунду, и каждый вызов поднимал НОВОЕ соединение с НОВЫМ сертификатом — телефон на
    такое вопрос «Доверять» не показывал вовсе, сотрудник смотрел на «ждём Доверять» и на
    телефон без плашки. Теперь вопрос один на одно подключение кабеля."""
    _кабель(monkeypatch, ["UDID"])
    monkeypatch.setattr(c, "ЖДАТЬ_ДОВЕРИЕ", 0.2)
    st, состояния = _ждать(monkeypatch, 40)
    assert Замок.запросов == 1, f"вопросов «Доверять» должно быть ровно один, было {Замок.запросов}"
    assert c.TRUST_PENDING in состояния and состояния[-1] == c.TRUST_STUCK
    assert st.state == c.TRUST_STUCK and "кабель" in st.human


def test_poka_vopros_visit_k_telefonu_ne_lezem(monkeypatch):
    """Пока вопрос на экране телефона, цикл к аппарату не подключается вовсе — смотрит
    только список USB. Лишнее соединение в этот момент и сбивало плашку."""
    _кабель(monkeypatch, ["UDID"])
    monkeypatch.setattr(c, "ЖДАТЬ_ДОВЕРИЕ", 5.0)        # вопрос висит всё время теста
    _ждать(monkeypatch, 30)
    assert Замок.соединений == 2, (
        f"одно соединение на опрос и одно на вопрос, а было {Замок.соединений}")


def test_переподключили_кабель_спрашиваем_снова(monkeypatch):
    """Вопрос не нажали, кабель переподключили — спрашиваем заново. Иначе сотрудник сделал
    то, что сказала программа, и ничего не изменилось."""
    _кабель(monkeypatch, ["UDID", "UDID", "", "", "UDID", "UDID", "UDID"])
    monkeypatch.setattr(c, "ЖДАТЬ_ДОВЕРИЕ", 0.05)
    _, состояния = _ждать(monkeypatch, 12)
    assert Замок.запросов == 2, f"на второе подключение кабеля вопрос должен уйти снова ({Замок.запросов})"
    assert c.NO_DEVICE in состояния


def test_уже_сопряжённый_телефон_читается_без_вопросов(monkeypatch):
    """Сопряжение уже есть — ни ключей, ни плашки, ни ожидания: сразу READY."""
    _кабель(monkeypatch, ["UDID"], пара=True)
    st, состояния = _ждать(monkeypatch, 5)
    assert st.state == c.READY and Замок.запросов == 0 and состояния == [c.READY]


def test_телефон_zabyl_компьютер_это_не_ждем_doveryat(monkeypatch):
    """Телефон отказал по уже существующей паре. Раньше это показывалось как «нажмите
    Доверять» — над телефоном, на котором плашки нет и не будет: ждать нечего, надо
    переподключить кабель."""
    async def отказ(serial=None, autopair=True, **k):
        raise NotPairedError("Device is not paired.")

    monkeypatch.setattr(c, "create_using_usbmux", отказ)
    st = asyncio.run(c.connect(serial="UDID", trust_timeout=1.0))
    assert st.state == c.TRUST_LOST and st.state != c.TRUST_PENDING
    assert "кабель" in st.human and "забыл" in st.human


def test_pervoye_telefona_net_eshche_nichego_ne_znachit(monkeypatch):
    """usbmuxd замечает воткнутый кабель не сразу. Если сдаваться на первом же «телефона
    нет», сделка срывалась бы ровно на том, что сотрудник воткнул кабель мгновением позже."""
    _кабель(monkeypatch, ["", "", "UDID"], пара=True)
    st, состояния = _ждать(monkeypatch, 8, сдаться=(c.NO_DEVICE,), грация=5.0)
    assert st.state == c.READY, f"дождались телефона, а не сдались ({состояния})"

    # ...а держится долго — сдаёмся и говорим об этом
    _кабель(monkeypatch, [""])
    st, _ = _ждать(monkeypatch, 8, сдаться=(c.NO_DEVICE,), грация=0.0)
    assert st.state == c.NO_DEVICE


def test_telefon_ushel_v_mig_soglasiya_soedinenie_zakryto(monkeypatch):
    """Клиент нажал «Доверять» и тут же выдернул кабель. Соединение к ушедшему телефону
    держать нельзя: два живых соединения к одному аппарату дерутся за usbmux, и в журнале
    точки это видно как обрывы раз в секунду."""
    _кабель(monkeypatch, ["UDID", ""])
    замки = []

    async def создать(serial=None, autopair=True, **k):
        Замок.соединений += 1
        з = Замок(serial)
        замки.append(з)
        return з

    async def согласились(self, timeout=None, private_key=None):
        Замок.запросов += 1
        return None                                  # нажали «Доверять» сразу

    monkeypatch.setattr(c, "create_using_usbmux", создать)
    monkeypatch.setattr(Замок, "pair", согласились)
    _ждать(monkeypatch, 4, сдаться=(c.NO_DEVICE,), грация=0.0)
    сопряжённые = [з for з in замки if з.paired]
    assert сопряжённые and all(з.закрыт for з in сопряжённые), \
        "соединение к ушедшему телефону осталось открытым"


# ───────────── телефон отказал сам, плашки не было ─────────────

class ЗамокОтказ(Замок):
    """Телефон отвечает отказом мгновенно: первые `отказов` раз, потом соглашается."""
    отказов = 99
    задержка = 0.0

    async def pair(self, timeout=None, private_key=None):
        from pymobiledevice3.exceptions import UserDeniedPairingError
        Замок.запросов += 1
        await asyncio.sleep(self.задержка)
        if Замок.запросов <= ЗамокОтказ.отказов:
            raise UserDeniedPairingError()
        self.paired = True


def _кабель_с_отказом(monkeypatch, отказов, задержка=0.0):
    замки = _кабель(monkeypatch, ["UDID"])
    ЗамокОтказ.отказов, ЗамокОтказ.задержка = отказов, задержка

    async def создать(serial=None, autopair=True, **k):
        Замок.соединений += 1
        замки.append(ЗамокОтказ(serial))
        return замки[-1]

    monkeypatch.setattr(c, "create_using_usbmux", создать)
    monkeypatch.setattr(c, "ПАУЗЫ_ПОСЛЕ_ОТКАЗА", (0.02, 0.02))
    return замки


def test_мгновенный_отказ_переспрашиваем_и_телефон_доверяется(monkeypatch):
    """Отказ за секунду — не человек нажал «Не доверять», а телефон отказал сам, плашки не
    было. Неделя 7–9.12.2026: половина всех отказов пришла за 1–2 с, а касса писала
    «нажали Не доверять» и требовала переткнуть кабель. Переспрашиваем сами."""
    _кабель_с_отказом(monkeypatch, отказов=1)
    st, состояния = _ждать(monkeypatch, 60)
    assert st.state == c.READY, состояния
    assert Замок.запросов == 2, f"один отказ, один повтор — а вопросов было {Замок.запросов}"
    assert c.TRUST_RETRY in состояния and c.TRUST_DENIED not in состояния, состояния


def test_отказывает_каждый_раз_говорим_правду_а_не_нажали_не_доверять(monkeypatch):
    _кабель_с_отказом(monkeypatch, отказов=99)
    st, состояния = _ждать(monkeypatch, 80)
    assert st.state == c.TRUST_SILENT, состояния
    assert Замок.запросов == 3, f"вопрос и два повтора, а было {Замок.запросов}"
    assert "Экранное время" in st.human and "кабель" in st.human
    assert "Не доверять" not in st.human, "обвинять сотрудника за отказ телефона нельзя"
    assert состояния[-1] == c.TRUST_SILENT and состояния.count(c.TRUST_SILENT) == 1


def test_отказ_человека_не_переспрашиваем(monkeypatch):
    """Человек прочитал плашку и нажал «Не доверять» — его решение, спрашивать снова не
    наше дело: переподключит кабель, если передумал."""
    _кабель_с_отказом(monkeypatch, отказов=99, задержка=0.1)
    monkeypatch.setattr(c, "МГНОВЕННЫЙ_ОТКАЗ_С", 0.05)
    st, состояния = _ждать(monkeypatch, 40)
    assert st.state == c.TRUST_DENIED and Замок.запросов == 1, (состояния, Замок.запросов)
    assert c.TRUST_RETRY not in состояния
