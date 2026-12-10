# -*- coding: utf-8 -*-
"""Служба Apple на Windows: программа ставит и чинит её сама (`apple_service`).

Windows и сети здесь нет: всё внешнее — порт, `sc`, `msiexec`, скачивание, окно «Разрешить?»
— подменено окружением. Проверяется решение: что делаем без прав, когда просим права и
чего не ставим ни при каких условиях.
"""
import sys

import pytest

from pintel_core.devicelink import apple_service as служба
from pintel_core.devicelink import tether as модем

ЗАПРОС_RU = ("Имя_службы: Apple Mobile Device Service\n"
             "        Тип                : 10  WIN32_OWN_PROCESS\n"
             "        Состояние          : {код}  {слово}\n")
ЗАПРОС_EN = ("SERVICE_NAME: Apple Mobile Device Service\n"
             "        TYPE               : 10  WIN32_OWN_PROCESS\n"
             "        STATE              : {код}  {слово}\n")
КОДЫ = {"STOPPED": 1, "START_PENDING": 2, "RUNNING": 4}


class Окружение:
    """Компьютер точки в миниатюре."""

    def __init__(self, порт=False, состояние=None, запуск="AUTO_START", права=False,
                 пакет_сумма=служба.ПАКЕТ["sha256"], код_msi=0, согласие=True,
                 зависла=False, шаблон=ЗАПРОС_RU, модем=None, драйвер="1000.0.0.0",
                 хранилище=True):
        # `модем` — драйвер режима модема iPhone (служба Netaapl): None — его нет вовсе,
        # иначе тип запуска («DEMAND_START» — включён, «DISABLED» — отключён)
        self.модем = модем
        # `драйвер` — версия драйвера iPhone в хранилище драйверов Windows (None — драйвера
        # там нет); `хранилище` — читается ли само хранилище
        self.драйвер, self.хранилище = драйвер, хранилище
        self.порт, self.состояние, self.запуск, self.права = порт, состояние, запуск, права
        self.пакет_сумма, self.код_msi, self.согласие = пакет_сумма, код_msi, согласие
        self.зависла, self.шаблон = зависла, шаблон
        self.команды, self.скачано, self.повышений = [], [], []
        # дескриптор службы Apple: как у обычной службы Windows, без права Users на запуск
        self.sddl = ("D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
                     "(A;;CCLCSWLOCRRC;;;IU)(A;;CCLCSWLOCRRC;;;SU)"
                     "S:(AU;FA;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;WD)")

    def это_windows(self):
        return True

    def порт_жив(self, ждать=0.4):
        return self.порт

    def папка(self):
        return "C:/Users/точка/AppData/Local/Pintel/apple"

    def хранилище_драйверов(self):
        return "C:/Windows/System32/DriverStore/FileRepository"

    def список(self, путь):
        """Хранилище драйверов Windows: в нём всегда десятки папок, не только наши."""
        if not self.хранилище:
            return []                                   # нет доступа — пустой список
        чужие = ["monitor.inf_amd64_1111", "netrtwlane.inf_amd64_2222"]
        if self.драйвер is None:
            return sorted(чужие)
        return sorted(чужие + ["usbaapl64.inf_amd64_3333"])

    def текст(self, путь, предел=1 << 16):
        if "usbaapl64.inf_amd64_3333" in путь and путь.endswith("usbaapl64.inf"):
            return ("[Version]\r\nSignature=\"$WINDOWS NT$\"\r\n"
                    f"DriverVer = 05/28/2024,{self.драйвер}\r\n")
        return ""

    def ставит_пакет(self):
        """Доходило ли дело до установки пакета Apple."""
        return bool(self.скачано) and any("msiexec" in к for к in self.команды)

    def сумма(self, путь):
        return self.пакет_сумма

    def скачать(self, url, путь, шаг=None):
        self.скачано.append((url, путь))

    def запустить(self, команда, ждать=300):
        self.команды.append(команда)
        что = команда[1] if команда[0] == "sc" else команда[0]
        if команда[0] == "sc" and len(команда) > 2 and команда[2] == модем.СЛУЖБА:
            return self._модем(что, команда)
        if что == "msiexec":
            if self.код_msi in (0, 3010):
                self.состояние = "STOPPED"
            return self.код_msi, ""
        if self.состояние is None:
            return служба.НЕТ_ТАКОЙ_СЛУЖБЫ, "[SC] OpenService: ошибка 1060"
        if что == "query":
            return 0, self.шаблон.format(код=КОДЫ[self.состояние], слово=self.состояние)
        if что == "qc":
            return 0, f"        Тип_запуска        : 2   {self.запуск}\n"
        if что == "sdshow":
            return 0, "\n" + self.sddl + "\n"
        if not self.права:
            return служба.ОТКАЗАНО, "[SC] Отказано в доступе."
        if что == "config":
            self.запуск = "AUTO_START"
        elif что == "sdset":
            self.sddl = команда[3]
        elif что == "stop":
            self.состояние, self.порт, self.зависла = "STOPPED", False, False
        elif что == "start" and self.запуск != "DISABLED":
            self.состояние, self.порт = "RUNNING", not self.зависла
        return 0, ""

    def _модем(self, что, команда):
        """`sc … Netaapl`: драйвер режима модема живёт своей жизнью, отдельно от службы Apple."""
        if self.модем is None:
            return служба.НЕТ_ТАКОЙ_СЛУЖБЫ, "[SC] OpenService: ошибка 1060"
        if что == "qc":
            return 0, f"        Тип_запуска        : {4 if self.модем == 'DISABLED' else 3}   {self.модем}\n"
        if not self.права:
            return служба.ОТКАЗАНО, "[SC] Отказано в доступе."
        if что == "config":
            self.модем = {"disabled": "DISABLED", "demand": "DEMAND_START"}[команда[команда.index("start=") + 1]]
            return 0, ""
        return 1052, "[SC] ControlService: ошибка 1052"          # драйвер устройства так не остановить

    def от_администратора(self, аргументы, ждать_мс=0):
        self.повышений.append(list(аргументы))
        if not self.согласие:
            raise служба.ОтказПрав()
        было, self.права = self.права, True
        try:
            assert аргументы[0] == "--apple-setup"
            if "--modem-off" in аргументы or "--modem-on" in аргументы:
                return служба.под_админом(окр=self, модем="вкл" if "--modem-on" in аргументы else "выкл")
            пакеты = [x for x in аргументы[1:] if not x.startswith("--")]
            return служба.под_админом(пакеты[0] if пакеты else None, окр=self, пауза=lambda с: None,
                                      перезапуск="--restart" in аргументы)
        finally:
            self.права = было

    def делали(self, слово):
        return [к for к in self.команды if слово in к]


def чинить(окр):
    return служба.починить(окр, пауза=lambda с: None)


def обеспечить(окр, принудительно=False):
    сказано = []
    итог, текст = служба.обеспечить(окр, сказать=сказано.append, пауза=lambda с: None,
                                    принудительно=принудительно)
    return итог, текст, сказано


# ───────────── без прав администратора ─────────────

def test_a_working_link_is_left_alone():
    окр = Окружение(порт=True, состояние="RUNNING")
    assert чинить(окр) == служба.ГОТОВО and окр.команды == [], "порт отвечает — ничего не трогаем"


@pytest.mark.parametrize("шаблон", [ЗАПРОС_RU, ЗАПРОС_EN])
def test_the_service_state_is_read_in_any_windows_language(шаблон):
    """Подписи в выводе `sc` переведены, значения — нет; читаем по значениям."""
    assert служба.служба(Окружение(состояние="RUNNING", шаблон=шаблон)) == служба.РАБОТАЕТ
    assert служба.служба(Окружение(состояние="STOPPED", шаблон=шаблон)) == служба.ОСТАНОВЛЕНА
    assert служба.служба(Окружение(состояние="START_PENDING", шаблон=шаблон)) == служба.МЕНЯЕТСЯ
    assert служба.служба(Окружение(состояние="STOPPED", запуск="DISABLED", шаблон=шаблон)) == служба.ОТКЛЮЧЕНА
    assert служба.служба(Окружение(состояние=None, шаблон=шаблон)) == служба.НЕТ


# ───────────── драйвер iPhone в хранилище драйверов Windows ─────────────

def test_the_iphone_driver_is_read_from_the_windows_driver_store():
    """Версию драйвера берём из самого INF в хранилище — не из порта и не из имени папки."""
    д = служба.драйвер(Окружение(драйвер="1000.0.0.0"))
    assert д.есть and д.версия == "1000.0.0.0" and д.копий == 1 and д.видно


def test_a_live_service_with_no_driver_is_not_a_working_link():
    """Служба отвечает, драйвера iPhone нет: Windows показывает телефон «фотоаппаратом»,
    касса его не читает. Раньше проверка смотрела только на порт и отвечала «связь
    работает» человеку, у которого телефон не читался."""
    окр = Окружение(порт=True, состояние="RUNNING", драйвер=None)
    assert чинить(окр) == служба.НЕТ_ДРАЙВЕРА
    итог, текст, _ = обеспечить(окр)
    assert итог == служба.ГОТОВО and окр.скачано, "нет драйвера — ставим пакет Apple"
    assert "кабель" in текст, "драйвер привязывается при подключении, а не при установке"


def test_an_unreadable_driver_store_is_not_a_missing_driver():
    """Хранилище драйверов не прочиталось — это не «драйвера нет». Решать по этому нельзя:
    иначе на исправной точке программа каждый раз просила бы права на установку."""
    окр = Окружение(порт=True, состояние="RUNNING", хранилище=False)
    assert служба.драйвер(окр).видно is False
    assert чинить(окр) == служба.ГОТОВО and not окр.скачано


def test_the_newest_driver_version_wins_when_several_lie_in_the_store():
    class Много(Окружение):
        def список(self, путь):
            return ["usbaapl64.inf_amd64_a", "usbaapl64.inf_amd64_b", "monitor.inf_amd64_1"]

        def текст(self, путь, предел=1 << 16):
            версия = "999.0.0.0" if путь.endswith("_a/usbaapl64.inf") or "_a\\" in путь else "1000.0.0.0"
            return f"DriverVer = 05/28/2024,{версия}\r\n"

    д = служба.драйвер(Много())
    assert д.копий == 2 and д.версия == "1000.0.0.0"


def test_the_pre_work_inspection_names_the_service_and_the_driver():
    """Осмотр до работы пишет в журнал факты, а не «ошибка связи»: по этой строке потом
    видно, что на точке было — служба, драйвер и его версия."""
    итог, строка = служба.осмотр(Окружение(порт=True, состояние="RUNNING"), пауза=lambda с: None)
    assert итог == служба.ГОТОВО
    assert "служба отвечает" in строка and "драйвер iPhone 1000.0.0.0" in строка
    итог, строка = служба.осмотр(Окружение(драйвер=None), пауза=lambda с: None)
    assert итог == служба.НЕТ_ДРАЙВЕРА and "драйвера iPhone нет" in строка


def test_a_stopped_service_is_started_without_asking_anyone():
    окр = Окружение(состояние="STOPPED", права=True)
    assert чинить(окр) == служба.ГОТОВО and окр.делали("start") and not окр.повышений


def test_what_needs_admin_rights_is_named_not_attempted():
    """Нет службы, не дали запустить, отключена или зависла — без прав это не чинится."""
    assert чинить(Окружение(состояние=None)) == служба.НЕТ_СЛУЖБЫ
    assert чинить(Окружение(состояние="STOPPED", права=False)) == служба.НУЖНЫ_ПРАВА
    отключена = Окружение(состояние="STOPPED", запуск="DISABLED", права=True)
    assert чинить(отключена) == служба.НУЖНЫ_ПРАВА and not отключена.делали("start")
    зависла = Окружение(состояние="RUNNING", порт=False, права=False)
    assert чинить(зависла) == служба.НУЖНЫ_ПРАВА and not зависла.делали("start")


def test_outside_windows_there_is_nothing_to_fix():
    class Мак(Окружение):
        def это_windows(self):
            return False
    assert чинить(Мак()) == служба.НЕ_WINDOWS
    assert служба.обеспечить(Мак())[0] == служба.НЕ_WINDOWS


# ───────────── по кнопке: установка и перезапуск ─────────────

def test_a_clean_laptop_gets_the_apple_package_installed():
    """Чистый ноутбук: скачали с сервера Apple, сверили, поставили одним окном прав."""
    окр = Окружение(состояние=None)
    итог, текст, сказано = обеспечить(окр)
    assert итог == служба.ГОТОВО, текст
    assert [u for u, _ in окр.скачано] == [служба.ПАКЕТ["url"]]
    assert len(окр.повышений) == 1 and окр.повышений[0][1].endswith("AppleMobileDeviceSupport64.msi")
    установка = окр.делали("msiexec")[0]
    assert "/qn" in установка and "/norestart" in установка, "тихо и без перезагрузки посреди дня"
    assert ["sc", "config", служба.СЛУЖБА, "start=", "auto"] in окр.команды
    assert окр.делали("failure"), "при падении служба поднимается сама"
    assert any("Скачиваем" in с for с in сказано) and any("«Да»" in с for с in сказано)


def test_a_package_that_is_not_apples_is_never_installed():
    """Сумма не та — не ставим, и права даже не спрашиваем.

    Сумма однозначно называет файл; что файл с этой суммой подписан Apple, проверяет
    сборка на Windows (шаг «Пакет подписан Apple»)."""
    окр = Окружение(состояние=None, пакет_сумма="0" * 64)
    итог, текст, _ = обеспечить(окр)
    assert итог == служба.НЕ_ВЫШЛО and "нельзя" in текст
    assert not окр.повышений and not окр.делали("msiexec")
    # и под администратором сумма сверяется ещё раз: файл лежал в папке пользователя
    подменили = Окружение(состояние=None, права=True, пакет_сумма="1" * 64)
    assert служба.под_админом("C:/x.msi", окр=подменили, пауза=lambda с: None) == 13
    assert not подменили.делали("msiexec")


def test_a_failed_download_points_to_the_old_way():
    class БезСети(Окружение):
        def сумма(self, путь):
            return "нет файла"

        def скачать(self, url, путь, шаг=None):
            raise OSError("нет сети")
    итог, текст, _ = обеспечить(БезСети(состояние=None))
    assert итог == служба.НЕ_ВЫШЛО and "интернет" in текст and "apple.com" in текст


def test_declining_the_windows_prompt_is_told_plainly():
    окр = Окружение(состояние=None, согласие=False)
    итог, текст, _ = обеспечить(окр)
    assert итог == служба.НУЖНЫ_ПРАВА and "«Да»" in текст


def test_installer_results_are_not_dressed_up():
    итог, текст, _ = обеспечить(Окружение(состояние=None, код_msi=3010))
    assert итог == служба.ГОТОВО and "Перезагрузите" in текст
    итог, текст, _ = обеспечить(Окружение(состояние=None, код_msi=1603))
    assert итог == служба.НЕ_ВЫШЛО and "1603" in текст

    class ПортМолчит(Окружение):
        def порт_жив(self, ждать=0.4):
            return False
    итог, текст, _ = обеспечить(ПортМолчит(состояние=None))
    assert итог == служба.НЕ_ВЫШЛО and "не отвечает" in текст, "поставили, а порт молчит — так и говорим"


def test_a_hung_or_disabled_service_is_restarted_with_one_prompt():
    """Служба есть, но не отвечает: без скачивания, одно окно прав — автозапуск и перезапуск."""
    for окр in (Окружение(состояние="RUNNING", порт=False),
                Окружение(состояние="STOPPED", запуск="DISABLED"),
                Окружение(состояние="STOPPED", права=False)):
        итог, текст, _ = обеспечить(окр)
        assert итог == служба.ГОТОВО, текст
        assert окр.повышений == [["--apple-setup"]] and not окр.скачано and not окр.делали("msiexec")
        assert окр.делали("start") and окр.запуск == "AUTO_START"


# ───────────── повышенный запуск ─────────────

def test_the_elevated_entry_point(monkeypatch):
    вызовы = []
    monkeypatch.setattr(служба, "под_админом",
                        lambda пакет=None, перезапуск=False: вызовы.append((пакет, перезапуск)) or 0)
    assert служба.точка_входа(["PintelDiagnostics.exe"]) is None, "обычный запуск — не наш"
    assert служба.точка_входа(["PintelDiagnostics.exe", "--apple-setup"]) == 0
    assert служба.точка_входа(["PintelDiagnostics.exe", "--apple-setup", "C:/a b/x.msi"]) == 0
    assert служба.точка_входа(["PintelDiagnostics.exe", "--apple-setup", "--restart"]) == 0
    assert вызовы == [(None, False), ("C:/a b/x.msi", False), (None, True)]


def test_the_button_restarts_a_service_that_answers_but_does_not_see_the_phone():
    """Кнопку «Починить связь» жмут и тогда, когда служба жива, а телефон не виден. Ответ
    «связь работает» в этот момент — отказ в помощи: по кнопке служба перезапускается всегда,
    одним окном прав, без скачивания. Сама, без кнопки, живую службу программа не трогает."""
    окр = Окружение(состояние="RUNNING", порт=True)
    итог, текст, _ = обеспечить(окр)
    assert итог == служба.ГОТОВО and not окр.повышений and not окр.делали("stop")

    итог, текст, сказано = обеспечить(окр, принудительно=True)
    assert итог == служба.ГОТОВО and "перезапущена" in текст and "кабель" in текст
    assert окр.повышений == [["--apple-setup", "--restart"]] and not окр.скачано
    assert окр.делали("stop") and окр.делали("start") and окр.запуск == "AUTO_START"
    assert any("нажмите «Да»" in с for с in сказано)

    отказ = Окружение(состояние="RUNNING", порт=True, согласие=False)
    итог, текст, _ = обеспечить(отказ, принудительно=True)
    assert итог == служба.НУЖНЫ_ПРАВА and "«Да»" in текст


def test_the_program_relaunches_itself(monkeypatch):
    """Собранный exe зовёт сам себя; из исходников — python с этим же модулем."""
    monkeypatch.setattr(служба.sys, "frozen", True, raising=False)
    monkeypatch.setattr(служба.sys, "executable", "C:/Pintel/PintelDiagnostics.exe")
    assert служба.своя_команда(["--apple-setup"]) == ("C:/Pintel/PintelDiagnostics.exe", ["--apple-setup"])
    monkeypatch.setattr(служба.sys, "frozen", False, raising=False)
    файл, параметры = служба.своя_команда(["--apple-setup", "x.msi"])
    assert параметры[:2] == ["-m", "pintel_core.devicelink.apple_service"] and параметры[-1] == "x.msi"


def test_the_package_comes_from_apple_itself():
    """Пакет не лежит в нашей сборке (лицензия Apple) — только адрес сервера Apple и сумма."""
    assert служба.ПАКЕТ["url"].startswith("https://swcdn.apple.com/")
    assert служба.ПАКЕТ["url"].endswith("AppleMobileDeviceSupport64.msi")
    assert len(служба.ПАКЕТ["sha256"]) == 64 and служба.ПАКЕТ["sha256"] == служба.ПАКЕТ["sha256"].lower()


# ---------------------------------------------------------------- режим модема iPhone
#
# iPhone с включённым режимом модема, подключённый кабелем, становится для Windows проводной
# сетью («Apple Mobile Device Ethernet») и перетягивает на себя интернет кассы. Владелец
# заметил, что именно с такими телефонами чтение зависало (17.11.2026). Касса этой сетью не
# пользуется, поэтому её драйвер (служба Netaapl) отключается — тем же окном «Разрешить?».

IPCONFIG_RU = """
Настройка протокола IP для Windows

   Имя компьютера  . . . . . . . . . : KASSA-16
   DNS-суффикс подключения . . . . . :

Адаптер беспроводной локальной сети Беспроводная сеть:

   Описание. . . . . . . . . . . . . : Intel(R) Wi-Fi 6 AX201 160MHz
   Физический адрес. . . . . . . . . : 00-11-22-33-44-55
   IPv4-адрес. . . . . . . . . . . . : 192.168.0.116(Основной)
   Маска подсети . . . . . . . . . . : 255.255.255.0
   Основной шлюз. . . . . . . . . : 192.168.0.1

Адаптер Ethernet Ethernet 4:

   Описание. . . . . . . . . . . . . : Apple Mobile Device Ethernet #3
   Физический адрес. . . . . . . . . : 00-AA-BB-CC-DD-EE
   DHCP включен. . . . . . . . . . . : Да
   Локальный IPv6-адрес канала . . . : fe80::1c2d:3e4f:5a6b:7c8d%21(Основной)
   IPv4-адрес. . . . . . . . . . . . : 172.20.10.2(Основной)
   Маска подсети . . . . . . . . . . : 255.255.255.240
   Основной шлюз. . . . . . . . . : 172.20.10.1
   DHCP-сервер. . . . . . . . . . . : 172.20.10.1
"""
IPCONFIG_БЕЗ_КАБЕЛЯ = IPCONFIG_RU.split("Адаптер Ethernet Ethernet 4:")[0] + """
Адаптер Ethernet Ethernet 4:

   Состояние среды. . . . . . . . : Среда передачи недоступна.
   Описание. . . . . . . . . . . . . : Apple Mobile Device Ethernet #3
   Физический адрес. . . . . . . . . : 00-AA-BB-CC-DD-EE
"""


def test_the_phone_as_a_network_is_seen_in_any_language():
    """Подписи `ipconfig` переведены, название адаптера и адреса — нет. Телефон раздаёт
    интернет компьютеру, когда у адаптера Apple есть адрес; «среда недоступна» — не раздаёт."""
    assert модем.адрес_из_ipconfig(IPCONFIG_RU) == "172.20.10.2"
    assert модем.адрес_из_ipconfig(IPCONFIG_БЕЗ_КАБЕЛЯ) is None
    assert модем.адрес_из_ipconfig(IPCONFIG_RU.split("Адаптер Ethernet Ethernet 4:")[0]) is None
    en = (IPCONFIG_RU.replace("Описание", "Description").replace("IPv4-адрес", "IPv4 Address")
          .replace("(Основной)", "(Preferred)").replace("Адаптер Ethernet", "Ethernet adapter"))
    assert модем.адрес_из_ipconfig(en) == "172.20.10.2"
    # адрес, который Windows назначила себе сама (телефон адреса не дал), — это не сеть
    assert модем.адрес_из_ipconfig(IPCONFIG_RU.replace("172.20.10.2(Основной)", "169.254.7.9(Основной)")
                                   .replace("172.20.10.1", "")) is None
    for мусор in ("", None, "что угодно", "Apple Mobile Device Ethernet"):
        assert модем.адрес_из_ipconfig(мусор) is None

    class Окр(Окружение):
        def запустить(self, команда, ждать=300):
            if команда[0] == "ipconfig":
                return 0, IPCONFIG_RU
            return super().запустить(команда, ждать)
    assert модем.сеть_телефона(Окр()) == "172.20.10.2"

    class Сломано(Окружение):
        def запустить(self, команда, ждать=300):
            raise OSError("ipconfig не найден")
    assert модем.сеть_телефона(Сломано()) is None, "не вышло спросить — это не повод падать"


def test_the_tether_driver_is_switched_off_with_one_prompt():
    """Драйвер режима модема включён — одно окно «Разрешить?», и он отключён: тип запуска
    «отключено», служба Apple при этом не тронута. Уже отключён или его нет — окна нет вовсе."""
    окр = Окружение(порт=True, состояние="RUNNING", модем="DEMAND_START")
    assert модем.драйвер(окр) == модем.ВКЛЮЧЁН
    итог, текст = модем.обеспечить(окр)
    assert итог == модем.ГОТОВО and окр.модем == "DISABLED" and "отключён" in текст
    assert окр.повышений == [["--apple-setup", "--modem-off"]]
    assert ["sc", "config", "Netaapl", "start=", "disabled"] in окр.команды
    assert окр.состояние == "RUNNING" and окр.порт, "служба Apple должна остаться как была"
    assert not [к for к in окр.команды if к[:2] in (["sc", "stop"], ["sc", "start"]) and к[2] == служба.СЛУЖБА]

    for состояние in ("DISABLED", None):                       # отключён / драйвера нет вовсе
        окр = Окружение(порт=True, состояние="RUNNING", модем=состояние)
        assert модем.обеспечить(окр)[0] == модем.ГОТОВО and окр.повышений == []


def test_a_refused_prompt_is_said_in_words_and_nothing_changes():
    окр = Окружение(порт=True, состояние="RUNNING", модем="DEMAND_START", согласие=False)
    итог, текст = модем.обеспечить(окр)
    assert итог == модем.НУЖНЫ_ПРАВА and "Да" in текст and окр.модем == "DEMAND_START"


def test_any_elevated_repair_switches_the_tether_driver_off_too():
    """Права уже даны (ставим службу Apple или перезапускаем её) — второе окно ради режима
    модема не нужно: он отключается тем же запуском."""
    окр = Окружение(порт=False, состояние=None, модем="DEMAND_START")       # чистый ноутбук
    итог, _текст, _ = обеспечить(окр)
    assert итог == служба.ГОТОВО and окр.модем == "DISABLED" and len(окр.повышений) == 1

    окр = Окружение(порт=True, состояние="RUNNING", модем="DEMAND_START")   # кнопка «Починить связь»
    итог, _текст, _ = обеспечить(окр, принудительно=True)
    assert итог == служба.ГОТОВО and окр.модем == "DISABLED" and окр.порт


def test_the_elevated_entry_point_knows_the_tether_switch(monkeypatch):
    """`--apple-setup --modem-off` — только драйвер режима модема; `--modem-on` возвращает,
    как было у Apple. Службу Apple эти запуски не перезапускают."""
    окр = Окружение(порт=True, состояние="RUNNING", модем="DEMAND_START", права=True)
    monkeypatch.setattr(служба, "Windows", lambda: окр)
    assert служба.точка_входа(["kiosk.exe", "--apple-setup", "--modem-off"]) == 0 and окр.модем == "DISABLED"
    assert служба.точка_входа(["kiosk.exe", "--apple-setup", "--modem-on"]) == 0 and окр.модем == "DEMAND_START"
    assert окр.состояние == "RUNNING" and not окр.делали("msiexec")
    assert служба.точка_входа(["kiosk.exe"]) is None

    без_прав = Окружение(порт=True, состояние="RUNNING", модем="DEMAND_START", права=False)
    monkeypatch.setattr(служба, "Windows", lambda: без_прав)
    assert служба.точка_входа(["kiosk.exe", "--apple-setup", "--modem-off"]) == 1, "не вышло — так и сказать"


@pytest.mark.skipif(sys.platform != "win32", reason="настоящие sc и ipconfig есть только на Windows")
def test_real_windows_answers_are_read_without_surprises():
    """На настоящей Windows (сборочная машина): `sc qc` и `ipconfig /all` читаются как есть —
    кодировка, язык подписей и вид вывода те же, что будут на точке."""
    # «не прочитан» — тоже законный ответ: `sc` мог отказать в доступе или не ответить
    assert модем.драйвер() in (модем.НЕТ, модем.ВКЛЮЧЁН, модем.ОТКЛЮЧЁН, модем.НЕ_ЗНАЕМ)
    сеть = модем.сеть_телефона()
    assert сеть is None or сеть.count(".") == 3
    код, текст = служба.Windows().запустить(["ipconfig", "/all"], ждать=20)
    assert код == 0 and len(текст) > 100, "ipconfig не ответил — сеть телефона мы бы не увидели"


def test_an_unreadable_tether_driver_is_never_called_switched_off():
    """`sc` отказал в доступе, не успел или ответил незнакомо — это НЕ «драйвера нет».

    Прежде любой ненулевой код трактовался как «нет», и касса рапортовала сотруднику «режим
    модема отключён», ничего не проверив. Сомнение зелёным не бывает."""
    class Отказ(Окружение):
        def запустить(self, команда, ждать=300):
            if команда[0] == "sc" and len(команда) > 2 and команда[2] == модем.СЛУЖБА:
                return служба.ОТКАЗАНО, "[SC] OpenService: ошибка 5 — отказано в доступе."
            return super().запустить(команда, ждать)

    окр = Отказ(порт=True, состояние="RUNNING")
    assert модем.драйвер(окр) == модем.НЕ_ЗНАЕМ
    итог, текст = модем.обеспечить(окр)
    assert итог == модем.НЕ_ВЫШЛО and "не сказала" in текст and окр.повышений == []

    # и то же, когда `sc` вообще не ответил: окно кассы от этого падать не должно
    class Зависает(Окружение):
        def запустить(self, команда, ждать=300):
            if команда[0] == "sc" and len(команда) > 2 and команда[2] == модем.СЛУЖБА:
                import subprocess
                raise subprocess.TimeoutExpired("sc", ждать)
            return super().запустить(команда, ждать)

    окр = Зависает(порт=True, состояние="RUNNING")
    assert модем.драйвер(окр) == модем.НЕ_ЗНАЕМ
    assert модем.обеспечить(окр)[0] == модем.НЕ_ВЫШЛО
    assert модем.отключить(окр) is False and модем.включить(окр) is False


# ───────────── зависшую службу перезапускаем сами, без окна «Разрешить?» ─────────────

def test_a_hung_service_is_restarted_silently_once_users_may_do_it():
    """Служба числится живой, а порт молчит. Раньше — только через окно прав, которое на
    точках жали не всегда: за месяц 16 раз «не дала прав», а во время вопроса «Доверять»
    служба отваливалась 68 раз, 13 из них кончились ничем. С правами, выданными один раз,
    касса перезапускает её сама и молча."""
    окр = Окружение(состояние="RUNNING", порт=False, права=True)
    assert чинить(окр) == служба.ГОТОВО
    assert окр.делали("stop") and окр.делали("start") and not окр.повышений
    assert окр.порт and окр.состояние == "RUNNING"


def test_the_one_time_admin_repair_lets_users_restart_the_service_later():
    """Под администратором права выдаются один раз и не дублируются; чужие правила и аудит
    остаются на месте."""
    окр = Окружение(состояние="RUNNING", порт=False)
    итог, _, _ = обеспечить(окр)
    assert итог == служба.ГОТОВО and окр.повышений == [["--apple-setup"]]
    assert окр.делали("sdset"), "права пользователям не выданы"
    assert окр.sddl.count(служба.ПРАВА_ПОЛЬЗОВАТЕЛЯМ) == 1
    assert окр.sddl.startswith("D:") and "S:(AU;FA;" in окр.sddl
    assert "(A;;CCLCSWLOCRRC;;;IU)" in окр.sddl, "чужие правила доступа стёрты"
    assert окр.sddl.index(служба.ПРАВА_ПОЛЬЗОВАТЕЛЯМ) < окр.sddl.index("S:"), "правило попало в аудит"
    # второй раз — ничего не дописываем
    окр.права = True
    служба.дать_права_пользователям(окр)
    assert окр.sddl.count(служба.ПРАВА_ПОЛЬЗОВАТЕЛЯМ) == 1 and len(окр.делали("sdset")) == 1


def test_a_broken_descriptor_is_left_alone():
    окр = Окружение(состояние="RUNNING", порт=True, права=True)
    окр.sddl = "мусор"
    assert служба.дать_права_пользователям(окр) is False and not окр.делали("sdset")
