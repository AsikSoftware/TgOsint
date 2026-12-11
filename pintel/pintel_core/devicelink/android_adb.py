# -*- coding: utf-8 -*-
"""Android по проводу: ADB для кассы.

Что выяснено, чтобы не выяснять заново (12.2026, Galaxy S23 Ultra, Android 17 / One UI 9):
  • IMEI на Android не читает ни одно обычное приложение (закрыто с Android 10 для всех), а
    командная строка по проводу — читает: у `com.android.shell` есть право
    READ_PRIVILEGED_PHONE_STATE. Команды — `service call iphonesubinfo <код> …`, коды берутся
    из IPhoneSubInfo.aidl и зависят от версии Android (см. `коды_imei`). Перебирать коды
    вслепую нельзя: у чужих прошивок соседний код бывает записью, а не чтением;
  • у Samsung с One UI 6 «Auto Blocker» включён по умолчанию: пока он включён, переключатель
    «Отладка по USB» серый и выключен, телефон не отдаёт интерфейс отладки вовсе. Подсказка
    клиенту для Samsung поэтому двухшаговая (`подсказка_отладка`);
  • platform-tools Google (adb) вкладывать в сборку нельзя — лицензия SDK; скачать с сервера
    Google при первой надобности можно, так делает и `apple_service` с пакетом Apple;
  • драйвер ADB на Windows для Samsung приезжает сам через Windows Update; для других марок —
    руками один раз.

Модуль делает:
  1. `найти` / `обеспечить` — найти adb или скачать platform-tools в папку данных;
  2. `телефоны` — кто на кабеле и в каком состоянии; `состояние_словами` — что сказать;
  3. `паспорт` — модель, версия, серийник, Knox, загрузчик, SIM; `принимаем` — не старее Android 10;
  4. `imei` — оба слота, с проверкой контрольной цифры;
  5. `память_гб` — объём накопителя до номинала (df /data считает без системных разделов);
  6. `аккаунты_google`, `управление` — остался ли аккаунт Google (после сброса включится защита
     FRP) и не корпоративный ли это аппарат (device owner) — это замки Android;
  7. `тест_на_телефоне` — открыть страницу теста: приложением, если его APK лежит в сборке,
     иначе браузером телефона; локальную ссылку кассы пробрасываем по кабелю (`adb reverse`);
  8. `поставить`, `запустить`, `открыть`, `снять`, `выключить_отладку`, `убрать` — приложение и уборка.
Наружу всё ходит через окружение `Система`; в тестах оно подменяется, и логика проверяется
без телефона, без сети и без adb.
"""
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from typing import NamedTuple

ПАКЕТ_SHELL = "com.android.shell"
АДРЕС_PLATFORM_TOOLS = {
    "win32": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
    "linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
}
МИНИМУМ_SDK = 29                                   # Android 10: старее не принимаем
# Своё приложение (android_app/): пакет и экран. APK в сборку кладёт CI, см. `найти_apk`.
ПАКЕТ_ПРИЛОЖЕНИЯ = "kz.pintel.check"
ЭКРАН_ПРИЛОЖЕНИЯ = ПАКЕТ_ПРИЛОЖЕНИЯ + "/.MainActivity"
ИМЯ_APK = "PintelCheck.apk"
# Номиналы накопителя. `df /data` показывает раздел данных без системных: 229 ГБ у 256.
НОМИНАЛЫ_ГБ = (16, 32, 64, 128, 256, 512, 1024, 2048)


class НетADB(Exception):
    """ADB не нашёлся и не скачался."""


class Система:
    """Настоящее окружение. Тонкая обёртка: вся логика — в функциях ниже."""

    def платформа(self):
        return sys.platform

    def запустить(self, команда, ждать=30):
        """(код возврата, вывод). Окно консоли не мелькает."""
        флаги = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            r = subprocess.run(команда, capture_output=True, timeout=ждать, creationflags=флаги)
        except subprocess.TimeoutExpired:
            return 124, "команда не ответила за отведённое время"
        except OSError as e:
            return 127, str(e)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", errors="replace")

    def скачать(self, url, путь, шаг=None):
        os.makedirs(os.path.dirname(путь), exist_ok=True)
        запрос = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(запрос, timeout=60) as ответ, open(путь + ".part", "wb") as f:
            всего, есть = int(ответ.headers.get("Content-Length") or 0), 0
            while True:
                кусок = ответ.read(1 << 18)
                if not кусок:
                    break
                f.write(кусок)
                есть += len(кусок)
                if шаг:
                    шаг(есть, всего)
        os.replace(путь + ".part", путь)

    def распаковать(self, архив, в_папку):
        with zipfile.ZipFile(архив) as z:
            z.extractall(в_папку)
        for корень, _, файлы in os.walk(в_папку):
            for имя in файлы:
                if имя in ("adb", "adb.exe"):
                    os.chmod(os.path.join(корень, имя), 0o755)
        if sys.platform == "darwin":                           # снять карантин Gatekeeper
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", в_папку], capture_output=True)

    def папка(self):
        база = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.local/share")
        return os.path.join(база, "Pintel", "android")

    def есть(self, путь):
        return bool(путь) and os.path.isfile(путь)

    def который(self, имя):
        return shutil.which(имя)

    def переменная(self, имя):
        return os.environ.get(имя)

    def рядом_с_программой(self):
        return os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else None

    def дом(self):
        return os.path.expanduser("~")


def имя_adb(платформа):
    return "adb.exe" if платформа == "win32" else "adb"


def найти(окр=None):
    """Где adb: своя переменная, папка данных, рядом с программой, PATH, обычные места. Или None."""
    окр = окр or Система()
    имя = имя_adb(окр.платформа())
    свой = окр.переменная("PINTEL_ADB")
    if окр.есть(свой):
        return свой
    кандидаты = [os.path.join(окр.папка(), "platform-tools", имя)]
    рядом = окр.рядом_с_программой()
    if рядом:
        кандидаты.append(os.path.join(рядом, "platform-tools", имя))
    кандидаты.append(окр.который("adb"))
    кандидаты += [os.path.join(окр.дом(), "pintel_adb", "platform-tools", имя),
                  "/opt/homebrew/bin/adb", "/usr/local/bin/adb"]
    for к in кандидаты:
        if окр.есть(к):
            return к
    return None


def папка_apk():
    """Где в сборке лежит APK: pintel_core/assets/android — папку assets PyInstaller кладёт целиком."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "android")


def найти_apk(окр=None):
    """APK своего приложения: своя переменная, рядом с программой, в assets сборки. Нет — None,
    и тест открывается браузером телефона."""
    окр = окр or Система()
    свой = окр.переменная("PINTEL_APK")
    if окр.есть(свой):
        return свой
    кандидаты = []
    рядом = окр.рядом_с_программой()
    if рядом:
        кандидаты.append(os.path.join(рядом, ИМЯ_APK))
    кандидаты.append(os.path.join(папка_apk(), ИМЯ_APK))
    for к in кандидаты:
        if окр.есть(к):
            return os.path.normpath(к)
    return None


def обеспечить(окр=None, шаг=None, сказать=None):
    """adb на месте: найти, иначе скачать platform-tools с сервера Google. → путь к adb."""
    окр = окр or Система()
    путь = найти(окр)
    if путь:
        return путь
    адрес = АДРЕС_PLATFORM_TOOLS.get(окр.платформа())
    if not адрес:
        raise НетADB(f"для {окр.платформа()} platform-tools нет")
    if сказать:
        сказать("скачиваю инструмент Android (platform-tools Google)…")
    архив = os.path.join(окр.папка(), "platform-tools.zip")
    окр.скачать(адрес, архив, шаг)
    окр.распаковать(архив, окр.папка())
    путь = os.path.join(окр.папка(), "platform-tools", имя_adb(окр.платформа()))
    if not окр.есть(путь):
        raise НетADB("platform-tools скачались, но adb в них нет")
    return путь


class Телефон(NamedTuple):
    серийник: str
    состояние: str            # device / unauthorized / offline / no permissions
    модель: str = ""
    продукт: str = ""


def телефоны(окр, adb):
    """Кто на кабеле, по `adb devices -l`."""
    код, вывод = окр.запустить([adb, "devices", "-l"], ждать=20)
    итог = []
    for строка in вывод.splitlines()[1:]:
        строка = строка.strip()
        if not строка or строка.startswith("*"):
            continue
        части = строка.split()
        if len(части) < 2:
            continue
        серийник, состояние = части[0], части[1]
        if состояние == "no" and len(части) > 2 and части[2].startswith("permissions"):
            состояние = "no permissions"
        поля = dict(п.split(":", 1) for п in части[2:] if ":" in п)
        итог.append(Телефон(серийник, состояние, поля.get("model", ""), поля.get("product", "")))
    return итог


def состояние_словами(список):
    """Одна фраза для экрана и журнала; `готов` — есть телефон, с которым можно работать."""
    if not список:
        return "нет телефона", False
    т = список[0]
    if т.состояние == "device":
        return "телефон на связи", True
    if т.состояние == "unauthorized":
        return "телефон не разрешил отладку: нажмите на телефоне «Разрешить»", False
    if т.состояние == "offline":
        return "телефон не отвечает: переподключите кабель", False
    if т.состояние == "no permissions":
        return "компьютер к телефону не пускают: проверьте режим USB", False
    return f"телефон в состоянии {т.состояние}", False


def shell(окр, adb, серийник, команда, ждать=20):
    """Команда на телефоне → её вывод строкой (без \\r)."""
    код, вывод = окр.запустить([adb, "-s", серийник, "shell", команда], ждать=ждать)
    return вывод.replace("\r", "").strip()


def prop(окр, adb, серийник, имя):
    return shell(окр, adb, серийник, f"getprop {имя}")


def _число(s):
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def oneui_словами(сырое):
    """70000 → 7.0; 60101 → 6.1.1."""
    v = _число(сырое)
    if not v:
        return ""
    a, b, c = v // 10000, (v // 100) % 100, v % 100
    return f"{a}.{b}.{c}" if c else f"{a}.{b}"


def паспорт(окр, adb, серийник):
    """Что телефон говорит о себе. Личных данных тут нет — IMEI отдельно (`imei`)."""
    п = lambda имя: prop(окр, adb, серийник, имя)
    sdk = _число(п("ro.build.version.sdk"))
    return {
        "производитель": п("ro.product.manufacturer"),
        "модель": п("ro.product.model"),
        "продукт": п("ro.product.name"),
        "android": п("ro.build.version.release"),
        "sdk": sdk,
        "первый_sdk": _число(п("ro.product.first_api_level")),
        "патч": п("ro.build.version.security_patch"),
        "oneui": oneui_словами(п("ro.build.version.oneui")),
        "сборка": п("ro.build.display.id"),
        "серийник": п("ro.serialno") or серийник,
        "knox_warranty": п("ro.boot.warranty_bit"),
        "загрузчик_заблокирован": п("ro.boot.flash.locked"),
        "verifiedboot": п("ro.boot.verifiedbootstate"),
        "vbmeta": п("ro.boot.vbmeta.device_state"),
        "sim": п("gsm.sim.state"),
        "оператор": п("gsm.operator.alpha"),
    }


def принимаем(паспорт):
    """(да/нет, причина). Старее Android 10 — не принимаем, решение владельца 11.12.2026."""
    sdk = паспорт.get("sdk")
    if sdk is None:
        return False, "телефон не сказал версию Android"
    if sdk < МИНИМУМ_SDK:
        return False, f"Android {паспорт.get('android') or '?'} старее 10 — не принимаем"
    return True, ""


def признаки_взлома(паспорт):
    """Что в паспорте выглядит как чужая прошивка или root — списком фраз (пусто — чисто)."""
    беды = []
    if паспорт.get("knox_warranty") not in ("", None, "0"):
        беды.append("метка Knox сработала: ставили чужую прошивку")
    if паспорт.get("загрузчик_заблокирован") == "0":
        беды.append("загрузчик разблокирован")
    vb = (паспорт.get("verifiedboot") or "").lower()
    if vb and vb != "green":
        беды.append(f"проверка загрузки: {vb}")
    if (паспорт.get("vbmeta") or "").lower() == "unlocked":
        беды.append("vbmeta: unlocked")
    return беды


def номинал_гб(байты):
    """Объём раздела → ближайший номинал сверху (229 ГБ → 256). Больше самого большого — как есть."""
    if not байты or байты <= 0:
        return None
    гб = байты / 1e9
    for н in НОМИНАЛЫ_ГБ:
        if гб <= н:
            return н
    return int(round(гб))


def память_гб(окр, adb, серийник):
    """Номинальный объём накопителя по `df -k /data`; None — не прочитался."""
    вывод = shell(окр, adb, серийник, "df -k /data")
    for строка in вывод.splitlines()[1:]:
        части = строка.split()
        if len(части) >= 2 and части[1].isdigit():
            return номинал_гб(int(части[1]) * 1024)
    return None


def аккаунты_google(окр, adb, серийник):
    """Сколько аккаунтов Google осталось на телефоне (по `dumpsys account`). Имена не читаем.
    None — команда не ответила. Аккаунт остался — после сброса включится защита FRP, и
    телефон не продать."""
    вывод = shell(окр, adb, серийник, "dumpsys account")
    if not вывод or "Exception" in вывод.splitlines()[0]:
        return None
    # Считаем строки `Account {…, type=com.google}` только под заголовком «Accounts: N» (у
    # каждого пользователя свой). Дальше по выдаче тот же аккаунт повторяется в разделах
    # видимости и в описаниях аутентификаторов — так один аккаунт выходил «24» (11.12.2026).
    n, в_списке, отступ = 0, False, 0
    for строка in вывод.splitlines():
        м = re.match(r"^(\s*)Accounts: \d+", строка)
        if м:
            в_списке, отступ = True, len(м.group(1))
            continue
        if not в_списке:
            continue
        if not строка.strip() or len(строка) - len(строка.lstrip()) <= отступ:
            в_списке = False
            continue
        if re.match(r"Account \{.*\btype=com\.google\}", строка.strip()):
            n += 1
    if n == 0 and "Accounts:" not in вывод:
        # выдача без заголовка (чужая прошивка): считаем разные аккаунты, имена не храним
        return len(set(re.findall(r"Account \{name=([^,}]+), type=com\.google\}", вывод)))
    return n


def управление(окр, adb, серийник):
    """Корпоративный аппарат? (device owner в `dumpsys device_policy`). None — не ответил."""
    вывод = shell(окр, adb, серийник, "dumpsys device_policy")
    if not вывод or "Exception" in вывод.splitlines()[0]:
        return None
    for строка in вывод.splitlines():
        с = строка.strip()
        if с.startswith("Device Owner:"):
            return True
    return False


# --- IMEI --------------------------------------------------------------------
# Коды команд из IPhoneSubInfo.aidl (frameworks/base), только чтение:
#   Android 11+ (SDK ≥ 30): 1 = getDeviceId(pkg); 4 = getDeviceIdForPhone(phoneId, pkg, feature)
#   Android 10  (SDK 29):   1 = getDeviceId(pkg); 3 = getDeviceIdForPhone(phoneId, pkg)
def коды_imei(sdk):
    """[(слот, команда)] для этой версии; пусто — не читаем (старее Android 10)."""
    if sdk is None or sdk < МИНИМУМ_SDK:
        return []
    if sdk >= 30:
        return [(1, f"service call iphonesubinfo 1 s16 {ПАКЕТ_SHELL}"),
                (1, f'service call iphonesubinfo 4 i32 0 s16 {ПАКЕТ_SHELL} s16 ""'),
                (2, f'service call iphonesubinfo 4 i32 1 s16 {ПАКЕТ_SHELL} s16 ""')]
    return [(1, f"service call iphonesubinfo 1 s16 {ПАКЕТ_SHELL}"),
            (1, f"service call iphonesubinfo 3 i32 0 s16 {ПАКЕТ_SHELL}"),
            (2, f"service call iphonesubinfo 3 i32 1 s16 {ПАКЕТ_SHELL}")]


def цифры_из_parcel(текст):
    """`service call` печатает Parcel: справа в кавычках символы, нули точками. → 15 цифр или None."""
    куски = re.findall(r"'([^']*)'", текст)
    if not куски:
        return None
    склейка = re.sub(r"[.\s]", "", "".join(куски))
    м = re.search(r"\d{15}", склейка)
    return м.group(0) if м else None


def luhn(s):
    """Контрольная цифра IMEI сходится."""
    if not s or not s.isdigit():
        return False
    сумма = 0
    for i, ц in enumerate(reversed(s)):
        n = int(ц)
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        сумма += n
    return сумма % 10 == 0


def маска_imei(s):
    """Для журнала: код модели виден, номер — нет."""
    return f"{s[:8]}******{s[-1]}" if s and len(s) == 15 else "***"


def imei(окр, adb, серийник, sdk):
    """Оба слота. → {'imei1','imei2','ошибки'}; imei2 пуст, если второго слота нет или он повторяет первый."""
    итог = {"imei1": None, "imei2": None, "ошибки": []}
    for слот, команда in коды_imei(sdk):
        ключ = f"imei{слот}"
        if итог[ключ]:
            continue
        вывод = shell(окр, adb, серийник, команда)
        v = цифры_из_parcel(вывод)
        if not v:
            if "Exception" in вывод or "not found" in вывод:
                итог["ошибки"].append(f"слот {слот}: {вывод.splitlines()[0][:80]}")
            continue
        if not luhn(v):
            итог["ошибки"].append(f"слот {слот}: контрольная цифра не сходится ({маска_imei(v)})")
        итог[ключ] = v
    if not коды_imei(sdk):
        итог["ошибки"].append("версия Android старее 10 — IMEI не читаем")
    if итог["imei2"] and итог["imei2"] == итог["imei1"]:
        итог["imei2"] = None
    return итог


# --- подсказки ---------------------------------------------------------------
def подсказка_отладка(производитель):
    """Что сделать клиенту на телефоне, чтобы касса его увидела. Для Samsung — сначала Auto Blocker."""
    шаги = []
    if (производитель or "").lower() == "samsung":
        шаги.append("Настройки → Безопасность и конфиденциальность → Auto Blocker → выключить "
                    "(иначе переключатель отладки серый)")
    шаги += ["Настройки → Сведения о телефоне → Сведения о ПО → 7 раз нажать «Номер сборки»",
             "Назад → «Параметры разработчика» → включить «Отладка по USB»",
             "Подключить кабель → на телефоне нажать «Разрешить»"]
    return шаги


def подсказка_после(производитель):
    """Что вернуть на телефоне клиента после сделки."""
    шаги = ["Параметры разработчика → «Отозвать разрешения для отладки по USB»"]
    if (производитель or "").lower() == "samsung":
        шаги.append("Auto Blocker включить обратно (на One UI 8.5+ включится сам через 30 минут)")
    return шаги


# --- приложение и уборка -------------------------------------------------------
def _успех(вывод):
    return "Success" in вывод


def поставить(окр, adb, серийник, apk, ждать=180):
    """Поставить приложение с выдачей всех его разрешений (-g): клиента ни о чём не спрашивает.
    Прошлая сборка с другой подписью мешает (INSTALL_FAILED_UPDATE_INCOMPATIBLE) — снимаем её
    и ставим снова."""
    код, вывод = окр.запустить([adb, "-s", серийник, "install", "-r", "-g", apk], ждать=ждать)
    if not _успех(вывод) and "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in вывод:
        снять(окр, adb, серийник, ПАКЕТ_ПРИЛОЖЕНИЯ)
        код, вывод = окр.запустить([adb, "-s", серийник, "install", "-r", "-g", apk], ждать=ждать)
    return _успех(вывод), вывод.strip()


def запустить(окр, adb, серийник, компонент, доп=None):
    """Открыть экран приложения: `компонент` — пакет/.Класс; `доп` — строки в Intent."""
    команда = f"am start -W -n {компонент}"
    for ключ, значение in (доп or {}).items():
        команда += f" --es {ключ} '{значение}'"
    вывод = shell(окр, adb, серийник, команда, ждать=30)
    return "Error" not in вывод and "Exception" not in вывод, вывод


def открыть(окр, adb, серийник, url):
    """Открыть адрес в браузере телефона (страница теста, пока приложения нет)."""
    вывод = shell(окр, adb, серийник, f"am start -a android.intent.action.VIEW -d '{url}'", ждать=30)
    return "Error" not in вывод and "Exception" not in вывод, вывод


def ссылка_по_кабелю(окр, adb, серийник, ссылка):
    """Ссылка кассы в локальной сети (http://192.168.x.x:8765/t/…) с телефона на кабеле не
    открывается, если он не в Wi-Fi точки. По кабелю — открывается: `adb reverse` ведёт порт
    телефона на порт кассы, адрес становится localhost, а localhost браузер считает защищённым
    и пускает страницу к камере и микрофону. Ссылка на домене (https) возвращается как есть."""
    м = re.match(r"^http://([^/:]+)(?::(\d+))?(/.*)?$", str(ссылка or ""))
    if not м:
        return ссылка
    порт = м.group(2) or "80"
    окр.запустить([adb, "-s", серийник, "reverse", f"tcp:{порт}", f"tcp:{порт}"], ждать=15)
    return f"http://localhost:{порт}{м.group(3) or ''}"


def тест_на_телефоне(окр, adb, серийник, ссылка, apk=None):
    """Открыть страницу теста на телефоне клиента. С APK — своим приложением (поставить,
    открыть со ссылкой), без него — браузером. → {"как": "приложение"|"браузер", "пакет": …}
    или {"ошибка": …}. Касса забирает результат так же, как с QR: страница шлёт его серверу."""
    if not ссылка:
        return {"ошибка": "ссылки на тест ещё нет"}
    ссылка = ссылка_по_кабелю(окр, adb, серийник, ссылка)
    if apk and окр.есть(apk):
        ок, вывод = поставить(окр, adb, серийник, apk)
        if not ок:
            # приложение не встало — не повод оставить клиента без теста: откроем браузером
            ок2, вывод2 = открыть(окр, adb, серийник, ссылка)
            return ({"как": "браузер", "пакет": None, "заметка": "приложение не поставилось: "
                     + вывод.splitlines()[-1][:120] if вывод else "приложение не поставилось"}
                    if ок2 else {"ошибка": f"приложение не поставилось ({вывод[:120]}), браузер не открылся"})
        ок, вывод = запустить(окр, adb, серийник, ЭКРАН_ПРИЛОЖЕНИЯ, {"url": ссылка})
        if ок:
            return {"как": "приложение", "пакет": ПАКЕТ_ПРИЛОЖЕНИЯ}
        ок2, _ = открыть(окр, adb, серийник, ссылка)
        return ({"как": "браузер", "пакет": ПАКЕТ_ПРИЛОЖЕНИЯ, "заметка": "приложение не открылось"}
                if ок2 else {"ошибка": "приложение не открылось: " + вывод[:120], "пакет": ПАКЕТ_ПРИЛОЖЕНИЯ})
    ок, вывод = открыть(окр, adb, серийник, ссылка)
    return {"как": "браузер", "пакет": None} if ок else {"ошибка": "браузер не открылся: " + вывод[:120]}


def снять(окр, adb, серийник, пакет):
    вывод = shell(окр, adb, серийник, f"pm uninstall {пакет}", ждать=60)
    return _успех(вывод), вывод


def выключить_отладку(окр, adb, серийник):
    """Убрать за собой: закрыть меню разработчика и выключить отладку (связь при этом рвётся — так и надо)."""
    shell(окр, adb, серийник, "settings put global development_settings_enabled 0")
    shell(окр, adb, серийник, "settings put global adb_enabled 0")
    return True


def убрать(окр, adb, серийник, пакет=None):
    """Конец сделки: снять своё приложение (если ставили), убрать проброс порта, выключить
    отладку. Порядок важен: после выключения отладки телефон уже ничего не примет."""
    итог = {"снято": None, "отладка": False}
    if пакет:
        итог["снято"] = снять(окр, adb, серийник, пакет)[0]
    окр.запустить([adb, "-s", серийник, "reverse", "--remove-all"], ждать=15)
    итог["отладка"] = выключить_отладку(окр, adb, серийник)
    return итог
