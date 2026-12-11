# -*- coding: utf-8 -*-
"""Android по проводу: отчёт в ключах iPhone-отчёта.

Касса читает Android командной строкой по кабелю (`devicelink/android_adb`): модель, версия,
серийник, оба IMEI, объём накопителя, метка Knox и загрузчик, остался ли аккаунт Google,
корпоративный ли аппарат, реестр РФС по IMEI. Отчёт складывается в тех же ключах, что и
отчёт iPhone, чтобы экран, посылка в Оценку и чек читали его одинаково.

Что здесь честно «не проверяется» и почему:
  • батарея — на цену Android она не влияет (владелец, 10.12.2026), и приложению она закрыта;
  • детали (экран, камера, плата) — у Android нет ни заводской печати, ни журнала замен,
    который можно было бы прочитать по кабелю; подлинность смотрит сотрудник и тест на телефоне;
  • «Найти iPhone» и активация — не про Android. Их место занимают замки Android: аккаунт
    Google (после сброса включится защита FRP) и device owner (корпоративный аппарат).

Признак отчёта — словарь `android` внутри: по нему `обязательное` снимает пункты про Apple,
`ocenka` не требует процент батареи и panic full, экран не рисует кольцо батареи.
"""
from ..external import rfs as rfs_mod

ИТОГ_ДЕТАЛЕЙ = "не проверялись (Android)"

# Заводской код → название в продаже. Только то, что знаем наверняка; незнакомый код
# остаётся кодом: «Samsung SM-S9180» лучше выдуманного названия. Справочник пополняется.
МАРКЕТИНГ = {
    "SM-S911": "Galaxy S23", "SM-S916": "Galaxy S23+", "SM-S918": "Galaxy S23 Ultra",
    "SM-S711": "Galaxy S23 FE",
    "SM-S921": "Galaxy S24", "SM-S926": "Galaxy S24+", "SM-S928": "Galaxy S24 Ultra",
    "SM-S721": "Galaxy S24 FE",
    "SM-S931": "Galaxy S25", "SM-S936": "Galaxy S25+", "SM-S938": "Galaxy S25 Ultra",
    "SM-S937": "Galaxy S25 Edge", "SM-S731": "Galaxy S25 FE",
    "SM-S901": "Galaxy S22", "SM-S906": "Galaxy S22+", "SM-S908": "Galaxy S22 Ultra",
    "SM-G991": "Galaxy S21", "SM-G996": "Galaxy S21+", "SM-G998": "Galaxy S21 Ultra",
    "SM-G990": "Galaxy S21 FE",
    "SM-F936": "Galaxy Z Fold4", "SM-F946": "Galaxy Z Fold5", "SM-F956": "Galaxy Z Fold6",
    "SM-F966": "Galaxy Z Fold7",
    "SM-F721": "Galaxy Z Flip4", "SM-F731": "Galaxy Z Flip5", "SM-F741": "Galaxy Z Flip6",
    "SM-F766": "Galaxy Z Flip7",
    "SM-A546": "Galaxy A54", "SM-A556": "Galaxy A55", "SM-A566": "Galaxy A56",
    "SM-A346": "Galaxy A34", "SM-A356": "Galaxy A35", "SM-A366": "Galaxy A36",
}


def название(производитель, модель):
    """«Samsung Galaxy S23 Ultra» из (samsung, SM-S918B); незнакомое — «Samsung SM-S918B»."""
    марка = str(производитель or "").strip()
    марка = марка[:1].upper() + марка[1:] if марка else ""
    код = str(модель or "").strip()
    имя = ""
    for начало, маркетинг in МАРКЕТИНГ.items():
        if код.upper().startswith(начало):
            имя = маркетинг
            break
    части = [марка, имя or код]
    return " ".join(x for x in части if x) or "Android"


def словами(rep) -> str:
    """Строка для комментария оценщика: что это за Android и чист ли он по кабелю."""
    а = (rep or {}).get("android") or {}
    if not а:
        return ""
    куски = [f"Android {а.get('версия') or '?'}"]
    if а.get("oneui"):
        куски.append(f"One UI {а['oneui']}")
    if а.get("код_модели"):
        куски.append(а["код_модели"])
    if а.get("патч"):
        куски.append(f"патч {а['патч']}")
    взлом = а.get("взлом") or []
    куски.append("прошивка: " + ("; ".join(взлом) if взлом else "родная, загрузчик закрыт"))
    акк = а.get("аккаунты_google")
    куски.append("аккаунт Google: " + ("не прочитался" if акк is None else
                                       (f"остался ({акк})" if акк else "нет")))
    if а.get("управление") is True:
        куски.append("корпоративный (device owner)")
    return " · ".join(куски)


def build(паспорт, имеи, память_гб=None, рфс=None, не_проверено=None, взлом=None,
          аккаунты_google=None, управление=None, ошибки_imei=()):
    """Отчёт по Android. `паспорт` — словарь `android_adb.паспорт`; `имеи` — что прочиталось
    (пусто — не прочиталось); `взлом` — `android_adb.признаки_взлома`."""
    п = dict(паспорт or {})
    имеи = [str(x or "").strip() for x in (имеи or []) if str(x or "").strip()]
    взлом = list(взлом or [])
    пас = {"модель": название(п.get("производитель"), п.get("модель")),
           "код_модели": п.get("модель") or None, "ios": None,
           "серийник": п.get("серийник") or None,
           "imei": имеи[0] if имеи else None, "imei2": имеи[1] if len(имеи) > 1 else None,
           "цвет": None, "цвет_по_коду": None,       # по кабелю цвет Android не читается — кнопка сотрудника
           "esim": None, "esim_only": None,
           # Лоток: SIM в телефоне — лоток есть; про отсутствие лотка Android по кабелю не говорит
           "sim": п.get("sim") if п.get("sim") not in ("", "ABSENT", "NOT_READY", "UNKNOWN") else None,
           "sim_в_лотке": None}
    бат = {"здоровье_%": None, "циклы": None, "подделка": [], "есть_данные": False,
           "сомнения": ["Android: батарею не смотрим — на цену не влияет"]}
    прав = {"найти_iphone": None, "каналы_сошлись": None, "активация": None, "пароль": False,
            "mdm": управление if управление is not None else None,
            "mdm_почему": ("корпоративный аппарат: назначен device owner" if управление
                           else ("device owner не назначен" if управление is False
                                 else "dumpsys device_policy не ответил")),
            "mdm_источник": "adb" if управление is not None else None}
    stop, todo, warn, unknown = [], [], [], []
    for беда in взлом:
        stop.append("по кабелю: " + беда)
    if управление is True:
        stop.append("аппарат под корпоративным управлением (device owner) — перепродать нельзя")
    if аккаунты_google:
        stop.append(f"на телефоне остался аккаунт Google ({аккаунты_google}) — после сброса "
                    "включится защита FRP; клиент должен выйти из аккаунта")
    elif аккаунты_google is None:
        unknown.append("аккаунты Google не прочитались — проверить на телефоне перед сбросом")
    if not имеи:
        unknown.append("IMEI не прочитался по кабелю" + (": " + "; ".join(ошибки_imei) if ошибки_imei else ""))
    elif ошибки_imei:
        warn.append("IMEI: " + "; ".join(ошибки_imei))
    if память_гб is None:
        unknown.append("объём накопителя не прочитался")
    s, w, u = rfs_mod.в_отчёт(рфс or [])
    stop.extend(s)
    warn.extend(w)
    unknown.extend(u)
    for ключ, почему in (не_проверено or {}).items():
        unknown.append(f"{ключ}: {почему}")
    todo.append("Android: детали, экран и камеры проверяются тестом на телефоне и руками")

    if stop:
        verdict = ("ПРОБЛЕМНЫЙ", "; ".join(stop[:3]))
    elif unknown:
        verdict = ("ПРОВЕРКА НЕПОЛНАЯ", "; ".join(unknown[:3]))
    elif warn:
        verdict = ("ХОРОШИЙ", "; ".join(warn[:3]))
    else:
        verdict = ("ХОРОШИЙ", "Android: прошивка родная, аккаунтов нет"
                   + (", в реестре РФС верифицирован" if рфс else ""))

    return {
        "паспорт": пас,
        "батарея": бат,
        "память": {"объём_гб": память_гб, "свободно_гб": None, "объём_сошёлся": None},
        "правовой": прав,
        "сигналы": {},
        "детали": {},
        "детали_вердикт": {"итог": ИТОГ_ДЕТАЛЕЙ, "детали": [], "каналы": {"кабель": False, "журнал": False},
                           "apple_подтверждено": False,
                           "почему": "Android: журнала замен у телефона нет — детали проверяют руками и тестом"},
        "sickw": None,
        "рфс": list(рфс) if рфс else None,
        "джейлбрейк": bool(взлом) or None,
        "паника": {},
        "apple_подтверждение_возможно": False,
        "apple_история": None,
        "apple_история_источник": None,
        "apple_история_статус": "не поддерживается",
        "apple_история_почему": "Android",
        "стоп": stop, "сделать": todo, "внимание": warn, "не_прочиталось": unknown,
        "служебное": [],
        "итог": {"вердикт": verdict[0], "почему": verdict[1]},
        "android": {
            "производитель": п.get("производитель"), "код_модели": п.get("модель"),
            "продукт": п.get("продукт"), "версия": п.get("android"), "sdk": п.get("sdk"),
            "oneui": п.get("oneui") or None, "патч": п.get("патч"), "сборка": п.get("сборка"),
            "knox_warranty": п.get("knox_warranty"),
            "загрузчик_заблокирован": п.get("загрузчик_заблокирован"),
            "verifiedboot": п.get("verifiedboot"), "взлом": взлом,
            "аккаунты_google": аккаунты_google, "управление": управление,
        },
    }


def добавить_автотесты(rep: dict, res: dict) -> dict:
    """Результат теста с телефона пришёл — то, что телефон проверил сам, кладём в отчёт.

    Провал автотеста — дефект аппарата, как отказ в тесте руками: касса переводит сделку в
    «Присутствует дефект» (`ocenka.переклассифицировать` читает `rep["тест_телефона"]`).
    «Не смог проверить» — в «не прочиталось»: GPS без неба и слот без SIM — это не дефект,
    но и не «всё хорошо», оценщик обязан это видеть. Вызов повторный — не задваиваем."""
    from .. import phonetest
    rep = rep if rep is not None else {}
    rep["тест_телефона"] = dict(res or {})
    авто = phonetest.автотесты(res)
    if not авто:
        return rep
    rep.setdefault("android", {})["автотесты"] = dict(авто)
    rep["android"]["автотесты_как"] = {k: phonetest.авто_как(res, k) for k in авто}
    unknown = [x for x in (rep.get("не_прочиталось") or []) if not str(x).startswith("сам телефон не смог")]
    не_смог = [имя for _, имя in phonetest.авто_пропущенные(res)]
    if не_смог:
        unknown.append("сам телефон не смог проверить: " + ", ".join(не_смог))
    rep["не_прочиталось"] = unknown
    warn = [x for x in (rep.get("внимание") or []) if not str(x).startswith("сам телефон: ")]
    плох = [имя for _, имя in phonetest.авто_плохие(res)]
    if плох:
        warn.insert(0, "сам телефон: НЕ прошли " + ", ".join(плох))
    rep["внимание"] = warn
    return rep
