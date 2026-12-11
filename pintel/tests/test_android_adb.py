# -*- coding: utf-8 -*-
"""Android по проводу: что касса делает командной строкой (adb) и как читает ответы.

Телефона, adb и сети в тестах нет — всё ходит через подменённое окружение. Проверяется
логика: где искать adb и когда его скачивать, как читать `adb devices`, паспорт, IMEI из
Parcel, объём до номинала, замки Android, подсказки клиенту, запуск теста и уборка.
Ответы телефона здесь — с живого Galaxy S23 Ultra (Android 17 / One UI 9), но номера
вымышленные."""
import os
import zipfile

import pytest

from pintel_core.devicelink import android_adb as a

IMEI1 = "490154203237518"            # контрольная цифра сходится (Luhn)
IMEI2 = "356938035643809"
ПЛОХОЙ = "490154203237519"


def parcel(imei):
    """Как `service call iphonesubinfo` печатает строку: слева слова в hex, справа те же байты
    символами — UTF-16, поэтому каждая цифра идёт с точкой (нулевой байт)."""
    справа = "........" + ".".join(imei) + "."          # 8 байт заголовка, потом цифры
    справа += "." * (-len(справа) % 16)
    строки = ["Result: Parcel("]
    for n in range(0, len(справа), 16):
        строки.append(f"  0x{n:08x}: 00000000 00000000 00000000 00000000 '{справа[n:n + 16]}'")
    return "\n".join(строки) + ")"


class Окружение:
    """Подменённая система: канонические ответы на команды, учёт того, что звали."""

    def __init__(self, платформа="win32", устройства="", props=None, ответы=None, есть=(), папка=None):
        self.платф, self.устройства = платформа, устройства
        self.props = dict(props or {})
        self.ответы = dict(ответы or {})
        self.файлы = set(есть)
        self.вызовы, self.скачано = [], []
        # папка данных: настоящая временная, когда тест в неё пишет (скачивание); иначе условная
        self._папка = папка or (os.path.join("C:\\", "Local", "Pintel", "android") if платформа == "win32"
                                else "/tmp/p/android")

    def платформа(self):
        return self.платф

    def запустить(self, команда, ждать=30):
        self.вызовы.append(list(команда))
        if команда[1:3] == ["devices", "-l"]:
            return 0, "List of devices attached\n" + self.устройства
        if "shell" in команда:
            ш = команда[команда.index("shell") + 1]
            if ш.startswith("getprop "):
                return 0, self.props.get(ш.split(" ", 1)[1], "") + "\n"
            for ключ, ответ in self.ответы.items():
                if ш.startswith(ключ):
                    return 0, ответ
            return 0, ""
        if "install" in команда:
            return 0, self.ответы.get("install", "Performing Streamed Install\nSuccess\n")
        return 0, ""

    def скачать(self, url, путь, шаг=None):
        self.скачано.append(url)
        os.makedirs(os.path.dirname(путь), exist_ok=True)
        with zipfile.ZipFile(путь, "w") as z:
            z.writestr("platform-tools/" + a.имя_adb(self.платф), b"#!/bin/sh\n")
        if шаг:
            шаг(100, 100)

    def распаковать(self, архив, в_папку):
        with zipfile.ZipFile(архив) as z:
            for имя in z.namelist():
                self.файлы.add(os.path.join(в_папку, *имя.split("/")))

    def папка(self):
        return self._папка

    def есть(self, путь):
        return bool(путь) and путь in self.файлы

    def который(self, имя):
        return None

    def переменная(self, имя):
        return None

    def рядом_с_программой(self):
        return None

    def дом(self):
        return "C:\\Users\\kassa" if self.платф == "win32" else "/Users/kassa"


S23 = {
    "ro.product.manufacturer": "samsung", "ro.product.model": "SM-S918B", "ro.product.name": "dm3qxeea",
    "ro.build.version.release": "17", "ro.build.version.sdk": "37", "ro.product.first_api_level": "33",
    "ro.build.version.security_patch": "2026-11-01", "ro.build.version.oneui": "90000",
    "ro.build.display.id": "BP2A.260905.011.S918BXXUAFYK7", "ro.serialno": "R5CW10ABCDE",
    "ro.boot.warranty_bit": "0", "ro.boot.flash.locked": "1", "ro.boot.verifiedbootstate": "green",
    "ro.boot.vbmeta.device_state": "locked", "gsm.sim.state": "READY", "gsm.operator.alpha": "Kcell",
}
СТАРЫЙ = {**S23, "ro.product.model": "SM-G960F", "ro.build.version.release": "9",
          "ro.build.version.sdk": "28", "ro.build.version.oneui": ""}


# ---------- adb: где и как ----------
def test_adb_is_looked_for_in_our_folder_first_and_downloaded_when_missing(tmp_path):
    окр = Окружение(платформа="win32", папка=str(tmp_path / "android"))
    assert a.найти(окр) is None
    сказано = []
    путь = a.обеспечить(окр, сказать=сказано.append)
    assert окр.скачано == [a.АДРЕС_PLATFORM_TOOLS["win32"]]
    assert путь.endswith(os.path.join("platform-tools", "adb.exe")) and окр.есть(путь)
    assert сказано and "platform-tools" in сказано[0]
    # второй раз — уже есть, не скачиваем
    assert a.обеспечить(окр) == путь and len(окр.скачано) == 1


def test_adb_next_to_the_program_and_the_mac_name():
    окр = Окружение(платформа="darwin")
    свой = os.path.join(окр.папка(), "platform-tools", "adb")
    окр.файлы.add(свой)
    assert a.найти(окр) == свой
    assert a.имя_adb("darwin") == "adb" and a.имя_adb("win32") == "adb.exe"


def test_no_platform_tools_for_an_unknown_system():
    with pytest.raises(a.НетADB):
        a.обеспечить(Окружение(платформа="freebsd"))


def test_apk_is_optional_and_found_next_to_the_program_or_in_assets():
    окр = Окружение()
    assert a.найти_apk(окр) is None                       # нет APK — тест откроется браузером
    окр.рядом_с_программой = lambda: "C:\\Pintel"
    окр.файлы.add(os.path.join("C:\\Pintel", a.ИМЯ_APK))
    assert a.найти_apk(окр) == os.path.join("C:\\Pintel", a.ИМЯ_APK)


# ---------- кто на кабеле ----------
@pytest.mark.parametrize("вывод,состояние,готов,слово", [
    ("R5CW10ABCDE device product:dm3qxeea model:SM_S918B device:dm3q transport_id:3\n", "device", True, "на связи"),
    ("R5CW10ABCDE unauthorized transport_id:4\n", "unauthorized", False, "Разрешить"),
    ("R5CW10ABCDE offline transport_id:5\n", "offline", False, "переподключите"),
    ("R5CW10ABCDE no permissions (missing udev rules); see [http://developer.android.com/tools/device.html]\n",
     "no permissions", False, "режим USB"),
])
def test_devices_list_is_read_and_explained(вывод, состояние, готов, слово):
    окр = Окружение(устройства=вывод)
    список = a.телефоны(окр, "adb")
    assert len(список) == 1 and список[0].серийник == "R5CW10ABCDE" and список[0].состояние == состояние
    фраза, ок = a.состояние_словами(список)
    assert ок is готов and слово in фраза


def test_empty_list_means_no_phone_yet():
    assert a.телефоны(Окружение(устройства=""), "adb") == []
    assert a.состояние_словами([]) == ("нет телефона", False)
    # служебные строки демона не телефоны
    assert a.телефоны(Окружение(устройства="* daemon started successfully\n"), "adb") == []


# ---------- паспорт и ворота ----------
def test_passport_of_a_galaxy_and_the_android_10_gate():
    окр = Окружение(props=S23)
    п = a.паспорт(окр, "adb", "R5CW10ABCDE")
    assert п["производитель"] == "samsung" and п["модель"] == "SM-S918B" and п["android"] == "17"
    assert п["sdk"] == 37 and п["oneui"] == "9.0" and п["серийник"] == "R5CW10ABCDE"
    assert a.принимаем(п) == (True, "")
    assert a.признаки_взлома(п) == []
    старый = a.паспорт(Окружение(props=СТАРЫЙ), "adb", "x")
    ок, почему = a.принимаем(старый)
    assert not ок and "старее 10" in почему and "Android 9" in почему
    assert a.принимаем({}) == (False, "телефон не сказал версию Android")


def test_tamper_signs_are_named():
    п = {**a.паспорт(Окружение(props=S23), "adb", "x"), "knox_warranty": "1",
         "загрузчик_заблокирован": "0", "verifiedboot": "orange", "vbmeta": "unlocked"}
    беды = a.признаки_взлома(п)
    assert len(беды) == 4 and "Knox" in беды[0] and "загрузчик" in беды[1]


def test_oneui_version_words():
    assert a.oneui_словами("70000") == "7.0" and a.oneui_словами("60101") == "6.1.1"
    assert a.oneui_словами("") == "" and a.oneui_словами(None) == ""


# ---------- IMEI ----------
def test_imei_transaction_codes_depend_on_the_android_version():
    assert a.коды_imei(28) == []                            # старее 10 — не читаем вовсе
    assert [с for с, _ in a.коды_imei(29)] == [1, 1, 2] and "iphonesubinfo 3 i32 1" in a.коды_imei(29)[2][1]
    assert [с for с, _ in a.коды_imei(37)] == [1, 1, 2] and "iphonesubinfo 4 i32 1" in a.коды_imei(37)[2][1]
    for _, команда in a.коды_imei(37):
        assert a.ПАКЕТ_SHELL in команда


def test_digits_are_pulled_out_of_the_parcel_and_checked():
    assert a.цифры_из_parcel(parcel(IMEI1)) == IMEI1
    assert a.цифры_из_parcel("Result: Parcel(00000000 ffffffff '........')") is None
    assert a.цифры_из_parcel("") is None
    assert a.luhn(IMEI1) and a.luhn(IMEI2) and not a.luhn(ПЛОХОЙ) and not a.luhn("abc")
    assert a.маска_imei(IMEI1) == "49015420******8" and a.маска_imei("12") == "***"


def test_both_slots_are_read_and_a_repeated_second_slot_is_dropped():
    окр = Окружение(ответы={"service call iphonesubinfo 1 ": parcel(IMEI1),
                             "service call iphonesubinfo 4 i32 1": parcel(IMEI2)})
    итог = a.imei(окр, "adb", "x", 37)
    assert итог == {"imei1": IMEI1, "imei2": IMEI2, "ошибки": []}
    # второй слот отдал тот же номер — это один IMEI, а не два
    окр = Окружение(ответы={"service call iphonesubinfo": parcel(IMEI1)})
    assert a.imei(окр, "adb", "x", 37)["imei2"] is None
    # код 1 молчит — берём код 4; по коду 1 НЕ ходим дальше, если он уже ответил
    окр = Окружение(ответы={"service call iphonesubinfo 1 ": "Result: Parcel(\n  0x00000000: 00000000 '....')",
                             "service call iphonesubinfo 4 i32 0": parcel(IMEI1)})
    assert a.imei(окр, "adb", "x", 37)["imei1"] == IMEI1


def test_imei_troubles_are_written_down_not_hidden():
    окр = Окружение(ответы={"service call iphonesubinfo": "Result: Parcel(\n  '" + ".".join(ПЛОХОЙ) + ".')"})
    итог = a.imei(окр, "adb", "x", 37)
    assert итог["imei1"] == ПЛОХОЙ and any("контрольная цифра" in о for о in итог["ошибки"])
    окр = Окружение(ответы={"service call iphonesubinfo": "java.lang.SecurityException: getDeviceId: "
                                                          "Neither user 2000 nor current process has READ_PRIVILEGED_PHONE_STATE"})
    итог = a.imei(окр, "adb", "x", 37)
    assert итог["imei1"] is None and итог["ошибки"] and "SecurityException" in итог["ошибки"][0]
    assert a.imei(Окружение(), "adb", "x", 28) == {"imei1": None, "imei2": None,
                                                    "ошибки": ["версия Android старее 10 — IMEI не читаем"]}


# ---------- объём и замки ----------
def test_storage_is_rounded_up_to_the_nominal():
    assert a.номинал_гб(229 * 10**9) == 256 and a.номинал_гб(107 * 10**9) == 128
    assert a.номинал_гб(470 * 10**9) == 512 and a.номинал_гб(930 * 10**9) == 1024
    assert a.номинал_гб(0) is None and a.номинал_гб(None) is None
    df = "Filesystem      1K-blocks     Used Available Use% Mounted on\n/dev/block/dm-59 229437384 98123456 131313928  43% /data\n"
    assert a.память_гб(Окружение(ответы={"df -k /data": df}), "adb", "x") == 256
    assert a.память_гб(Окружение(ответы={"df -k /data": "df: /data: Permission denied"}), "adb", "x") is None


def test_google_accounts_are_counted_without_reading_names():
    dump = ("User UserInfo{0:Owner:c13}:\n  Accounts: 2\n"
            "    Account {name=someone@gmail.com, type=com.google}\n"
            "    Account {name=other@gmail.com, type=com.google}\n"
            "    Account {name=x, type=com.samsung.android.mobileservice}\n")
    assert a.аккаунты_google(Окружение(ответы={"dumpsys account": dump}), "adb", "x") == 2
    assert a.аккаунты_google(Окружение(ответы={"dumpsys account": "User UserInfo{0}:\n  Accounts: 0\n"}), "adb", "x") == 0
    # тот же аккаунт повторяется ниже — в видимости по приложениям и в описаниях служб входа;
    # на пробе 11.12.2026 один аккаунт так насчитался «24». Считаем только список «Accounts:»
    samsung = ("User UserInfo{0:Owner:c13}:\n  Accounts: 1\n    Account {name=someone@gmail.com, type=com.google}\n"
               "\n  Account visibility:\n    Account {name=someone@gmail.com, type=com.google}\n"
               "      com.android.vending: 1\n      com.google.android.gms: 1\n"
               "  RegisteredServicesCache: android.accounts.AccountAuthenticator\n"
               "    ServiceInfo: AuthenticatorDescription {type=com.google}, ComponentInfo{com.google.android.gms/x}\n"
               "    Account {name=someone@gmail.com, type=com.google} visible to com.android.chrome\n"
               "User UserInfo{10:Work:30}:\n  Accounts: 1\n    Account {name=work@corp.kz, type=com.google}\n")
    assert a.аккаунты_google(Окружение(ответы={"dumpsys account": samsung}), "adb", "x") == 2
    # ни одного аккаунта Google, но служба входа Google описана — это не аккаунт
    чисто = ("User UserInfo{0:Owner:c13}:\n  Accounts: 1\n    Account {name=x, type=com.osp.app.signin}\n"
             "  RegisteredServicesCache:\n    ServiceInfo: AuthenticatorDescription {type=com.google}\n")
    assert a.аккаунты_google(Окружение(ответы={"dumpsys account": чисто}), "adb", "x") == 0
    # выдача без заголовка «Accounts:» (чужая прошивка) — считаем разные аккаунты
    без = "Account {name=a@gmail.com, type=com.google}\nAccount {name=a@gmail.com, type=com.google}\n"
    assert a.аккаунты_google(Окружение(ответы={"dumpsys account": без}), "adb", "x") == 1
    assert a.аккаунты_google(Окружение(ответы={"dumpsys account": "java.lang.SecurityException: denied"}), "adb", "x") is None
    assert a.аккаунты_google(Окружение(), "adb", "x") is None


def test_device_owner_means_a_corporate_phone():
    чисто = "Current Device Policy Manager state:\n  Device Owner: null\n" if False else \
        "Current Device Policy Manager state:\n  Profile Owner (User 0): null\n"
    assert a.управление(Окружение(ответы={"dumpsys device_policy": чисто}), "adb", "x") is False
    корп = "Current Device Policy Manager state:\n  Device Owner: \n    admin=ComponentInfo{com.corp.mdm/.Admin}\n"
    assert a.управление(Окружение(ответы={"dumpsys device_policy": корп}), "adb", "x") is True
    assert a.управление(Окружение(), "adb", "x") is None


# ---------- подсказки ----------
def test_samsung_gets_the_auto_blocker_step_first():
    шаги = a.подсказка_отладка("samsung")
    assert len(шаги) == 4 and "Auto Blocker" in шаги[0] and "Отладка по USB" in шаги[2]
    assert len(a.подсказка_отладка("Xiaomi")) == 3 and "Auto Blocker" not in a.подсказка_отладка("Xiaomi")[0]
    после = a.подсказка_после("samsung")
    assert len(после) == 2 and "Auto Blocker" in после[1] and len(a.подсказка_после("google")) == 1


# ---------- тест на телефоне, приложение, уборка ----------
def test_the_test_page_opens_in_the_browser_when_there_is_no_apk():
    окр = Окружение()
    итог = a.тест_на_телефоне(окр, "adb", "x", "https://kiosk.pintelkz.com/t/ABC")
    assert итог == {"как": "браузер", "пакет": None}
    assert any("android.intent.action.VIEW" in " ".join(в) and "https://kiosk.pintelkz.com/t/ABC" in " ".join(в)
               for в in окр.вызовы)
    assert a.тест_на_телефоне(окр, "adb", "x", "") == {"ошибка": "ссылки на тест ещё нет"}


def test_a_local_kiosk_link_is_forwarded_through_the_cable():
    окр = Окружение()
    ссылка = a.ссылка_по_кабелю(окр, "adb", "x", "http://192.168.1.20:8765/t/ABC")
    assert ссылка == "http://localhost:8765/t/ABC"
    assert ["adb", "-s", "x", "reverse", "tcp:8765", "tcp:8765"] in окр.вызовы
    # домен — как есть, без проброса
    окр = Окружение()
    assert a.ссылка_по_кабелю(окр, "adb", "x", "https://kiosk.pintelkz.com/t/ABC") == "https://kiosk.pintelkz.com/t/ABC"
    assert not any("reverse" in в for в in окр.вызовы)


def test_with_an_apk_the_app_is_installed_with_permissions_and_launched_with_the_link():
    окр = Окружение(есть=("C:\\Pintel\\PintelCheck.apk",))
    итог = a.тест_на_телефоне(окр, "adb", "x", "https://kiosk.pintelkz.com/t/ABC", apk="C:\\Pintel\\PintelCheck.apk")
    assert итог == {"как": "приложение", "пакет": a.ПАКЕТ_ПРИЛОЖЕНИЯ}
    assert ["adb", "-s", "x", "install", "-r", "-g", "C:\\Pintel\\PintelCheck.apk"] in окр.вызовы
    запуск = [в for в in окр.вызовы if "shell" in в and "am start -W -n" in в[-1]]
    assert запуск and a.ЭКРАН_ПРИЛОЖЕНИЯ in запуск[0][-1] and "--es url 'https://kiosk.pintelkz.com/t/ABC'" in запуск[0][-1]


def test_an_old_build_with_another_signature_is_removed_and_the_install_retried():
    class Окр(Окружение):
        n = 0

        def запустить(self, команда, ждать=30):
            if "install" in команда:
                self.вызовы.append(list(команда))
                Окр.n += 1
                return (1, "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: ...]") if Окр.n == 1 else (0, "Success")
            return super().запустить(команда, ждать)

    окр = Окр(есть=("a.apk",))
    ок, _ = a.поставить(окр, "adb", "x", "a.apk")
    assert ок and Окр.n == 2
    assert any("pm uninstall " + a.ПАКЕТ_ПРИЛОЖЕНИЯ in в[-1] for в in окр.вызовы if "shell" in в)


def test_when_the_app_will_not_install_the_browser_is_the_fallback():
    окр = Окружение(есть=("a.apk",), ответы={"install": "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"})
    итог = a.тест_на_телефоне(окр, "adb", "x", "https://kiosk.pintelkz.com/t/ABC", apk="a.apk")
    assert итог["как"] == "браузер" and "не поставилось" in итог["заметка"]


def test_cleanup_removes_the_app_the_port_forward_and_turns_debugging_off():
    окр = Окружение(ответы={"pm uninstall": "Success"})
    итог = a.убрать(окр, "adb", "x", a.ПАКЕТ_ПРИЛОЖЕНИЯ)
    assert итог == {"снято": True, "отладка": True}
    команды = [" ".join(в) for в in окр.вызовы]
    assert any("pm uninstall " + a.ПАКЕТ_ПРИЛОЖЕНИЯ in к for к in команды)
    assert any("reverse --remove-all" in к for к in команды)
    assert команды[-1].endswith("settings put global adb_enabled 0")
    assert команды.index(next(к for к in команды if "pm uninstall" in к)) < команды.index(команды[-1])
    # приложения не ставили — только отладка
    окр = Окружение()
    assert a.убрать(окр, "adb", "x") == {"снято": None, "отладка": True}
    assert not any("pm uninstall" in " ".join(в) for в in окр.вызовы)
