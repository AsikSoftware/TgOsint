# -*- coding: utf-8 -*-
"""Сопряжения деталей с платой — сигналы для сотрудника.

Сильнее «серийник есть»: серийник можно прочитать с донорской детали,
сопряжение — нет. Проверено побайтно на реальных аппаратах. Отсутствие
данных НИКОГДА не превращается в вердикт: вернётся None.
"""
from ..devicelink.nodes import deep, num, txt


def faceid(camera):
    """SavageSNUM[4:12] == FrontIRCameraSerialNumber. Только это равенство:
    SavageDeviceID/Rev — константы семейства чипа, дают ложные срабатывания."""
    sn, ir = deep(camera or {}, "SavageSNUM"), deep(camera or {}, "FrontIRCameraSerialNumber")
    if not (isinstance(sn, (bytes, bytearray)) and isinstance(ir, (bytes, bytearray))):
        return None
    if len(sn) < 12 or len(ir) != 8:
        return None
    return bytes(sn)[4:12] == bytes(ir)


def taptic(arc_eeprom, iface):
    arc = txt(deep(arc_eeprom or {}, "ArcSerialNumber"))
    valid = deep(arc_eeprom or {}, "IsArcSerialNumberValid")
    pscl = deep(iface or {}, "pscl-cal")
    pscl = bytes(pscl).decode("ascii", "replace") if isinstance(pscl, (bytes, bytearray)) else txt(pscl)
    if valid is False:
        return False
    if arc and pscl:
        return arc in pscl
    return None


def screen_calibration(backlight):
    """*Panel (что стоит) против *Product (что ожидает плата)."""
    bl = backlight or {}
    pairs = [(num(deep(bl, a)), num(deep(bl, b))) for a, b in
             (("lMinPanel", "lMinProduct"), ("lMidPanel", "lMidProduct"),
              ("lMaxPanel", "lMaxProduct"))]
    pairs = [(a, b) for a, b in pairs if a and b]
    if len(pairs) < 3:
        return None
    return all(a == b for a, b in pairs)


def coverglass(product):
    """product/coverglass-serial-number входит в raw-panel-serial-number.

    Поле панели — список значений через «+». На части моделей (проверено на iPhone 11)
    в нём вообще нет сегмента такой длины, как серийник стекла: вхождение там
    невозможно в принципе, и проверка давала «не совпадает» на КАЖДОМ таком аппарате —
    то есть отказ по сделке на ровном месте. Нет места под серийник — нет и ответа."""
    p = product or {}
    cg = txt(deep(p, "coverglass-serial-number")).rstrip("\x00")
    raw = deep(p, "raw-panel-serial-number")
    raw = bytes(raw).decode("ascii", "replace") if isinstance(raw, (bytes, bytearray)) else txt(raw)
    if not cg or not raw:
        return None
    if max((len(часть) for часть in raw.split("+")), default=0) < len(cg):
        return None
    return cg in raw


def proximity(product, prox):
    a = txt(deep(product or {}, "rosaline-serial-num"))
    b = txt(deep(prox or {}, "SerialNumber"))
    if not a or not b:
        return None
    return a == b


def cameras(camera):
    """Наличие серийников модулей. Статусы *ValidationStatus — константа
    прошивки, в правила не годятся. Фронтальная RGB не проверяется."""
    cam = camera or {}
    out = {}
    for label, ser_key, exp_key in (
        ("Основная камера", "BackCameraModuleSerialNumString", "BackCameraExpected"),
        ("Сверхширокая", "BackSuperWideCameraModuleSerialNumString", "BackSuperWideCameraExpected"),
        ("Телефото", "BackTeleCameraModuleSerialNumString", "BackTeleCameraExpected"),
    ):
        if not cam:
            continue
        expected = bool(deep(cam, exp_key))
        ser = txt(deep(cam, ser_key))
        if ser:
            out[label] = ("серийник есть", True)
        elif expected:
            out[label] = ("модуль не называет серийный номер", False)
    if cam and deep(cam, "FrontCameraExpected"):
        out["Фронтальная"] = ("наличие есть, подлинность по кабелю не проверяется", None)
    return out


# Имя сигнала про отметки контроллера касания. Оно же — имя поля «Деталь: Тачскрин» в
# МойСкладе (external/ms_update), поэтому живёт в одном месте.
КАСАНИЕ = "Тачскрин"


def touch(touch_node):
    t = touch_node or {}
    if not t:
        return None, None
    сырое = deep(t, "Critical Errors")
    if сырое is None:
        # num(None) = 0, то есть «ключа нет» выглядело как «ошибок нет», и тачскрин получал
        # зелёный из ничего. Apple уже переносила ключи (ёмкости батареи в iOS 26) — молчание
        # узла обязано читаться как «нет данных», иначе сигнал подтверждает сам себя.
        return None, None
    errs = num(сырое)
    return errs == 0, errs


def signals(snap):
    """Сводка сигналов: {имя: {"ок": True/False/None, "почему": str}}.
    Сигнала нет вовсе, если у модели такой детали нет (Face ID у SE) или узла нет
    в карте IORegistry этого телефона — это не «не прочиталось»."""
    from .capabilities import has_face_id, сравнимая_калибровка_экрана
    n = snap.get("nodes", {})
    absent = set((snap.get("quality") or {}).get("нет_в_карте") or [])
    pt = (snap.get("root") or {}).get("ProductType")
    out = {}

    def put(name, ok, why_ok, why_bad, why_none="данных нет"):
        out[name] = {"ок": ok, "почему": why_ok if ok else (why_bad if ok is False else why_none)}

    if has_face_id(pt) is not False:
        cam = n.get("camera") or {}
        f = faceid(cam)
        why_none = ("эта модель не отдаёт привязку Face ID по кабелю — смотрим вердикт Apple"
                    if cam and deep(cam, "SavageSNUM") is not None and deep(cam, "FrontIRCameraSerialNumber") is None
                    else "данных нет")
        put("Face ID ↔ плата", f, "криптопривязка модуля к чипу сошлась",
            "криптопривязка ИК-камеры к чипу нарушена — модуль с другого аппарата", why_none)
    if "AppleHapticsSupportArcEEPROM" not in absent:
        t = taptic(n.get("AppleHapticsSupportArcEEPROM"), n.get("haptics-support-interface"))
        put("Taptic ↔ плата", t, "модуль сопряжён с платой", "модуль не тот, под который прошита плата")
    if сравнимая_калибровка_экрана(pt):
        s = screen_calibration(n.get("AppleARMBacklight"))
        put("Экран: калибровка", s, "калибровка панели совпадает с ожидаемой",
            "калибровка панели не совпадает — вероятна замена")
    else:
        put("Экран: калибровка", None, "", "",
            "эта модель хранит калибровку иначе — подлинность экрана смотрим у Apple")
    c = coverglass(n.get("product"))
    put("Экран: стекло ↔ панель", c, "серийник стекла входит в серийник панели",
        "серийник стекла не совпадает с панелью")
    prod = n.get("product") or {}
    p = proximity(prod, n.get("prox") or n.get("AppleProxHIDEventDriver"))
    # На iPhone 14 Pro и новее плата серийник этого модуля НЕ хранит: ключа
    # `rosaline-serial-num` в ней нет, и самого серийника нет больше нигде в телефоне —
    # обыскан весь слепок у 60 аппаратов 15,x и у восьми каждой из 16,x–19,x (24.11.2026).
    # Сверять нечем ни нам, ни кому-либо ещё, и это свойство модели, а не наше
    # «не прочиталось»: прежде такой телефон уносил в отчёт «неизвестно» — 53% аппаратов.
    put("Датчик приближения", p, "серийник совпадает с записанным в плате",
        "серийник отличается от записанного в плате",
        "эта модель не записывает серийник датчика в плату — сверять нечем"
        if prod and deep(prod, "rosaline-serial-num") is None else "данных нет")
    if "AppleMultitouchDevice" not in absent:
        ok, errs = touch(n.get("AppleMultitouchDevice"))
        # «Critical Errors» — маска из 32 бит (Apple зовёт их MultitouchCriticalErrorBit0…31),
        # то есть отметки о РАБОТЕ сенсора. Подлинностью экрана они не управляют (см. parts):
        # 08.12.2026 вышло, что 61 телефон из 1486 унёс клиенту сертификат со «Экран: не
        # подтверждена», а у 12 из них Apple в тот же момент называла экран оригинальным.
        # Клиенты спорили — и были правы. Само число клиенту не говорит ничего, поэтому
        # считаем отметки, а не маску.
        put(КАСАНИЕ, ok, "ошибок нет",
            f"контроллер касания записал ошибки (отметок: {bin(int(errs or 0)).count('1')})")
    for label, (why, ok2) in cameras(n.get("camera")).items():
        out[label] = {"ок": ok2, "почему": why}
    return out
