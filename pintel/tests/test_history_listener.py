# -*- coding: utf-8 -*-
"""Слушатель истории Apple: обрыв потока, переподключение, записи после done."""
import asyncio
import pytest
from pintel_core.devicelink import repair_history as rh

BLOCK = ('Oct 23 16:33:33 iPhone Preferences(CoreRepairCore)[6674] <Notice>: repairHistoryForUI:{\n',
         '    Battery = "[CRRepairHistoryItem: componentName:Battery: componentType:1024: isRepaired:0: isUsed:0: repairDate:(null):]";\n',
         '    Display = "[CRRepairHistoryItem: componentName:Display: componentType:1025: isRepaired:1: isUsed:1: repairDate:2026-03-01:]";\n',
         '    FaceID = "[CRRepairHistoryItem: componentName:FaceID: componentType:1027: isRepaired:0: isUsed:0: repairDate:(null):]";\n')


class FakeSyslog:
    """Сценарий: список «подключений»; каждое — список строк; строка 'DROP' = обрыв."""
    script = []
    connects = 0
    closed = 0

    def __init__(self, ld):
        pass

    async def connect(self):
        FakeSyslog.connects += 1

    async def watch(self):
        idx = FakeSyslog.connects - 1
        lines = FakeSyslog.script[idx] if idx < len(FakeSyslog.script) else []
        for l in lines:
            if l == "DROP":
                raise ConnectionError("device closed")
            await asyncio.sleep(0.01)
            yield l
        while True:                                     # живой поток без строк
            await asyncio.sleep(0.05)

    async def close(self):
        FakeSyslog.closed += 1


@pytest.fixture
def fake(monkeypatch):
    FakeSyslog.connects = FakeSyslog.closed = 0
    monkeypatch.setattr(rh, "SyslogService", FakeSyslog)
    return FakeSyslog


def test_capture_survives_stream_drop(fake):
    fake.script = [["noise 1\n", "noise 2\n", "DROP"], ["mobilerepaird: something\n", *BLOCK]]
    items, raw, waited = asyncio.run(rh.capture(None, seconds=10))
    assert set(items) == {"Battery", "Display", "FaceID"} and items["Display"]["меняли"] and items["Display"]["бу"]
    assert items["Display"]["дата"] == "2026-03-01"
    assert "# syslog оборвался" in raw and fake.connects == 2 and waited < 10


def test_capture_times_out_and_keeps_related_lines(fake):
    fake.script = [["CoreRepairCore: cache hit\n", "noise\n"]]
    items, raw, waited = asyncio.run(rh.capture(None, seconds=0.6))
    assert items == {} and "# похожее: CoreRepairCore: cache hit" in raw and waited >= 0.6


def test_listener_keeps_running_after_wait(fake):
    """Киоск: wait вернулся пусто, слушатель живёт дальше и ловит записи позже."""
    fake.script = [["noise\n"] * 3]

    async def scenario():
        lst = rh.Listener(None, reconnect_delay=0.01)
        await lst.start()
        items, raw, _ = await lst.wait(0.3)
        assert items == {}
        # записи «приходят» позже — подкладываем их в живой поток
        for l in BLOCK:
            lst._feed(l)
        items, raw, _ = await lst.wait(5, grace=0.1)
        await lst.stop()
        return items, raw

    items, raw = asyncio.run(scenario())
    assert set(items) == {"Battery", "Display", "FaceID"} and "CRRepairHistoryItem" in raw


def test_listener_keep_going_stops_wait(fake):
    fake.script = [[]]

    async def scenario():
        lst = rh.Listener(None)
        await lst.start()
        flag = {"go": True}
        asyncio.get_event_loop().call_later(0.2, lambda: flag.update(go=False))
        items, raw, waited = await lst.wait(10, keep_going=lambda: flag["go"])
        await lst.stop()
        return waited

    assert asyncio.run(scenario()) < 2


def test_parse_handles_duplicates_and_unicode_dates():
    txt = ('componentName:Display: componentType:1025: isRepaired:1: isUsed:0: repairDate:(null):"\n'
           'componentName:Display: componentType:1025: isRepaired:1: isUsed:0: repairDate:1 \\U043c\\U0430\\U044f 2026:"\n')
    items = rh.parse(txt)
    assert items["Display"]["дата"] == "1 мая 2026"
    items2 = rh.parse(txt.split("\n")[1] + "\n" + txt.split("\n")[0])
    assert items2["Display"]["дата"] == "1 мая 2026"               # дата не затирается пустой


# ---------- iOS 18.7: сверка с заводской печатью (строки с живых iPhone 12 и iPhone 13, обезличены) ----------
IOS18_CLEAN = [
    "Oct 26 12:47:27 iPhone Preferences(CoreRepairCore)[23371] <Notice>: Getting local sealing manifest\n",
    "Oct 26 12:47:28 iPhone Preferences(CoreRepairUI)[23371] <Notice>: updateSpecifiersWithCompletionHandler\n",
    "Oct 26 12:47:28 iPhone Preferences(CoreRepairCore)[23371] <Notice>: fetched RCHL successfully: (null) length = 0\n",
    "Oct 26 12:47:28 iPhone corerepaird[23321] <Notice>: Received a connection on com.apple.corerepair.preflightControl!\n",
    "Oct 26 12:47:28 iPhone corerepaird(libamsupport.dylib)[23321] <Notice>: _copyIdentifierListForSealingMapEntry: Using value GHD00000XX0XXXX0X+00000000000000000000000000 for key CoverglassSerialNumber from query cache\n",
    "Oct 26 12:47:28 iPhone corerepaird(libamsupport.dylib)[23321] <Notice>: _copyIdentifierListForSealingMapEntry: Using value 0000000A000E for key AmbientLightSensorSerialNumber from query cache\n",
    "Oct 26 12:47:28 iPhone corerepaird(CoreRepairCore)[23321] <Notice>: Read live data: 1\n",
    "Oct 26 12:47:28 iPhone corerepaird(CoreRepairCore)[23321] <Notice>: Unsealed: {\n    }\n",
    "Oct 26 12:47:28 iPhone corerepaird(CoreRepairCore)[23321] <Notice>: No delta components found\n",
    "Oct 26 12:47:28 iPhone Preferences(CoreRepairCore)[23371] <Notice>: delta components: {\n    }\n",
]
IOS18_DELTA = IOS18_CLEAN[:-2] + [
    "Oct 26 12:47:28 iPhone corerepaird(CoreRepairCore)[23321] <Notice>: delta components found: 1\n",
    "Oct 26 12:47:28 iPhone Preferences(CoreRepairCore)[23371] <Notice>: delta components: {\n    Display =     {\n        state = 2;\n    };\n}\n",
]


def test_ios18_clean_seal_means_all_original(fake):
    fake.script = [["noise\n"] + IOS18_CLEAN]

    async def scenario():
        lst = rh.Listener(None)
        await lst.start()
        items, raw, waited = await lst.wait(10, grace=0.1)
        meta = lst.meta
        await lst.stop()
        return items, raw, waited, meta

    items, raw, waited, meta = asyncio.run(scenario())
    assert set(items) == {"Battery", "Display", "Camera", "FaceID"}
    assert not any(v["меняли"] for v in items.values()) and items["FaceID"]["источник"].startswith("сверка")
    assert meta["раздел_открыт"] and meta["дельта"] == [] and meta["rchl_байт"] == 0
    assert meta["формат"].startswith("сверка") and meta["печать"]["AmbientLightSensorSerialNumber"] == "0000000A000E"
    assert "delta components" in raw and "# похожее" in raw and waited < 10


def test_ios18_delta_component_is_unknown_part(fake):
    fake.script = [IOS18_DELTA]
    items, raw, _ = asyncio.run(rh.capture(None, seconds=10))
    assert items["Display"]["меняли"] and items["Display"]["неизвестная"] and not items["Battery"]["меняли"]


def test_ios26_items_win_over_synthesis(fake):
    """Записи о замене сильнее чистой сверки с печатью: «меняли» и «б/у» обязаны остаться,
    в каком бы порядке строки ни пришли. Источник при этом может остаться от сверки —
    важен вердикт по детали, а не подпись под ним."""
    fake.script = [IOS18_CLEAN[:3] + list(BLOCK)]
    items, raw, _ = asyncio.run(rh.capture(None, seconds=10))
    assert items["Display"]["меняли"] and items["Display"]["бу"]
    assert not items["Battery"]["меняли"]


BLOCK_CLEAN = tuple(l.replace("isRepaired:1: isUsed:1: repairDate:2026-03-01", "isRepaired:0: isUsed:0: repairDate:(null)")
                    for l in BLOCK)


def test_seal_delta_merges_into_records(fake):
    """iPhone 15 Pro с подменённым экраном: записи обслуживания молчат (ремонтов Apple не было),
    а сверка с печатью видит «Неизвестная деталь» — она не должна теряться из-за записей."""
    fake.script = [list(BLOCK_CLEAN) + IOS18_DELTA]
    items, raw, _ = asyncio.run(rh.capture(None, seconds=10))
    assert items["Display"]["меняли"] and items["Display"]["неизвестная"] and items["Display"]["источник"].startswith("сверка")
    assert not items["Battery"]["меняли"] and not items["FaceID"]["меняли"]
    fake.connects = 0
    fake.script = [IOS18_DELTA + list(BLOCK_CLEAN)]                 # и в обратном порядке
    items, raw, _ = asyncio.run(rh.capture(None, seconds=10))
    assert items["Display"]["неизвестная"] and not items["Battery"]["меняли"]


def test_parse_tolerates_new_fields_and_accumulates():
    txt = ('componentName:Battery: componentType:1024: isRepaired:0: isUsed:0: repairDate:(null):"\n'
           'componentName:Battery: componentType:1024: isRepaired:1: isUsed:0: repairDate:2026-02-02:"\n'
           'componentName:Battery: componentType:1024: isRepaired:0: isUsed:0: repairDate:(null):"\n'
           'componentName:Display: componentType:1025: isRepaired:0: isUsed:0: isUnknownPart:1: repairDate:(null):"\n'
           'componentName:Camera: componentType:1026: isRepaired:0: isUsed:0: isGenuine:1: repairDate:(null):"\n')
    items = rh.parse(txt)
    assert items["Battery"]["меняли"] and items["Battery"]["дата"] == "2026-02-02"   # поздняя пустая строка не снимает флаг
    assert items["Display"]["неизвестная"] and items["Display"]["меняли"] and items["Display"]["поля"] == {"isUnknownPart": "1"}
    assert not items["Camera"]["меняли"] and items["Camera"]["поля"] == {"isGenuine": "1"}
    assert rh.signature(items) != rh.signature({})


def test_wait_change_sees_late_update(fake):
    """После первого вердикта телефон допечатал записи с заменой — wait_change это замечает."""
    fake.script = [list(BLOCK_CLEAN) + ["DROP"], list(BLOCK)]

    async def scenario():
        lst = rh.Listener(None, reconnect_delay=1.5)            # вторая печать — через 1,5 с, после первого wait
        await lst.start()
        items, _, _ = await lst.wait(10, grace=0.1, settle=0.2)
        seen = rh.signature(items)
        deadline = asyncio.get_running_loop().time() + 8
        items2, _, waited = await lst.wait_change(seen, grace=0.1,
                                                  keep_going=lambda: asyncio.get_running_loop().time() < deadline)
        await lst.stop()
        return items, items2, waited

    items, items2, waited = asyncio.run(scenario())
    assert not items["Display"]["меняли"] and items2["Display"]["меняли"] and items2["Display"]["бу"] and waited < 10


def test_report_uses_seal_verdict_for_face_id_and_unknown_part_is_stop():
    import os, json
    from pintel_core.devicelink import snapshot
    from pintel_core.analysis import report as report_mod
    HERE = os.path.dirname(os.path.abspath(__file__))
    snap = snapshot.loads(open(os.path.join(HERE, "fixtures_real", "iphone17pro_anon.snapshot.json"), encoding="utf-8").read())
    meta = {"раздел_открыт": True, "дельта": [], "rchl_байт": 0, "печать": {}, "формат": "сверка с заводской печатью (iOS 18)"}
    snap["repair_history"] = rh.synthesize(meta)
    snap["repair_history_meta"] = meta
    rep = report_mod.build(snap)
    assert rep["сигналы"]["Face ID ↔ плата"]["ок"] is True and rep["apple_история_источник"].startswith("сверка")
    assert rep["итог"]["вердикт"] != "ПРОВЕРКА НЕПОЛНАЯ"
    meta["дельта"] = ["Display"]
    snap["repair_history"] = rh.synthesize(meta)
    rep = report_mod.build(snap)
    assert any("неизвестного происхождения" in x for x in rep["стоп"]) and rep["итог"]["вердикт"] == "ПРОБЛЕМНЫЙ"


# -------------------------------------------- доверие к компонентам как вердикт (iOS 18, 19.11.2026)
# Живой iPhone 14 Pro Max на iOS 18.6 при заходе в раздел напечатал ТОЛЬКО это: проверку
# подлинности компонентов, «FDR Validation status:Pass» и пустой RCHL. Ни записей, ни
# «delta components» — и вердикт уходил в «кабель», то есть «мы не дочитали». Про телефон
# такой ответ не говорит ничего, а сотруднику всё равно идти проверять руками.
ДОВЕРИЕ_ЧИСТО = {"Battery": {"AuthPassed": 1, "isTrusted": 1, "isTrustedForUI": 1},
                 "Display": {"AuthPassed": 1, "isTrusted": 1, "isTrustedForUI": 1}}


def _вердикт(доверие=None, **мета):
    """Вердикт по деталям на живом слепке: кабель чистый, меняем только ответ Apple."""
    import os
    from pintel_core.devicelink import snapshot
    from pintel_core.analysis import report as report_mod
    HERE = os.path.dirname(os.path.abspath(__file__))
    snap = snapshot.loads(open(os.path.join(HERE, "fixtures_real", "iphone17pro_anon.snapshot.json"),
                               encoding="utf-8").read())
    snap["repair_history"] = {}
    snap["repair_history_meta"] = {"раздел_открыт": True,
                                   "компоненты": {"доверие": доверие or {}, "здоровье": {}, "ремонты": {}},
                                   **мета}
    return report_mod.build(snap)["детали_вердикт"]


def test_component_trust_alone_is_an_apple_confirmation():
    """Словарь доверия — вердикт сам по себе, без записей о ремонте.

    На втором заходе в раздел iOS 18 печатает только его: сверку с заводской печатью
    телефон не повторяет. Прежде такой аппарат получал «кабель» — ответ читалки."""
    в = _вердикт(ДОВЕРИЕ_ЧИСТО, fdr_печать="Pass", rchl_байт=0)
    assert в["итог"] == "родные" and в["apple_подтверждено"] is True
    # и видно, что согласились оба канала: сотрудник читает слова Apple, а не нашу калибровку
    источники = {d["деталь"]: d["источник"] for d in в["детали"]}
    assert "проверка Apple" in источники["Экран"] and "кабель" in источники["Экран"]
    assert "проверка Apple" in источники["Аккумулятор"]


def test_an_untrusted_component_is_a_stop_even_with_the_seal_passing():
    """isTrusted = 0 — СТОП, и «печать сошлась» этого не отменяет."""
    доверие = {**ДОВЕРИЕ_ЧИСТО, "Display": {"AuthPassed": 1, "isTrusted": 0, "isTrustedForUI": 0}}
    в = _вердикт(доверие, fdr_печать="Pass", rchl_байт=0)
    assert в["итог"] == "замена"
    плохой = [d for d in в["детали"] if d["статус"] == "bad"]
    assert плохой and плохой[0]["деталь"] == "Экран"


def test_the_seal_passing_alone_proves_nothing():
    """«FDR Validation status:Pass» и пустой RCHL — НЕ подтверждение.

    Проверено по 15 эталонам 19.11.2026: обе строки печатают и аппараты с заменами
    (13 на 26.6.1, 13 на 26.7, 14 на 26.4.2, 15 Pro Max на 26.5.2), а «Fail» не встретился
    ни разу. Зелёный по ним выдали бы телефону с пересаженным экраном."""
    в = _вердикт({}, fdr_печать="Pass", rchl_байт=0)
    assert в["apple_подтверждено"] is False and в["итог"] == "кабель"


def test_a_lone_trust_line_is_not_a_confirmation():
    """Одна строка «isTrustedForUI: 1» без словаря подтверждением не становится:
    на iOS 15 она выдала бы зелёный по всему аппарату, ничего не проверив."""
    в = _вердикт({"Battery": {"isTrustedForUI": 1}})
    assert в["apple_подтверждено"] is False and в["итог"] == "кабель"


# ---------------------------------------------------------------- проверка компонентов (iOS 26)
# Значения сверены на двух живых аппаратах: чистый iPhone 14 Pro (iOS 26.5) и iPhone 15 Pro
# с «Неизвестно» на экране (iOS 26.6.1). Это единственный известный канал, который даёт
# вердикт Apple по деталям, поэтому его смысл закреплён тестами подетально.
CLEAN_14PRO = (
    'Oct 27 19:35:24 iPhone Preferences(CoreRepairKit)[2093] <Notice>: systemhealth {\n'
    '    Audio = 1;\n    AudioCodec = 1;\n    BackGlass = 0;\n    Baseband = 1;\n    Battery = 1;\n'
    '    Bluetooth = 1;\n    Camera = 1;\n    CoverGlass = 0;\n    Display = 1;\n    Enclosure = 0;\n'
    '    FaceID = 1;\n    MTUB = 0;\n    NFC = 1;\n    RCameraFailed = 1;\n    TouchID = 0;\n'
    '    UWB = 1;\n    VolumeButton = 0;\n    Wifi = 1;\n}\n'
    'Oct 27 19:35:24 iPhone mobilerepaird(CoreRepairCore)[212] <Notice>: component: Display isComponentRepairedUsingRCHL: 0\n'
    'Oct 27 19:35:24 iPhone mobilerepaird[212] <Notice>: Battery Health State{\n'
    '    IOPSBatteryHealthServiceState = 0;\n    IOPSBatteryHealthState = 0;\n}\n')


def test_components_clean_phone_is_a_confirmation():
    """Чистый аппарат: 1 — деталь в порядке, 0 — Apple её у этой модели не отслеживает.
    Ноль не имеет права стать «плохой деталью», иначе чистый телефон получит СТОП зря.
    RCameraFailed = 1 стоит и на чистом аппарате — по нему вердикт не строим."""
    comp = rh.parse_components(CLEAN_14PRO)
    assert set(comp["детали"]) == {"Battery", "Display", "Camera", "FaceID"}
    assert not any(d["меняли"] or d.get("неизвестная") for d in comp["детали"].values())
    for ноль in ("BackGlass", "CoverGlass", "Enclosure", "MTUB", "TouchID", "VolumeButton"):
        assert ноль not in comp["детали"], ноль
    assert "RCamera" not in comp["детали"] and "RCameraFailed" not in comp["детали"]
    assert comp["аккумулятор"]["IOPSBatteryHealthServiceState"] == 0       # обслуживание не требуется


def test_components_minus_one_is_stop():
    """iPhone 15 Pro: Display = "-1" — на экране телефона «Неизвестно», для выкупа это СТОП."""
    comp = rh.parse_components(CLEAN_14PRO.replace("    Display = 1;", '    Display = "-1";'))
    assert comp["детали"]["Display"]["неизвестная"] and comp["детали"]["Display"]["меняли"]
    assert not comp["детали"]["Battery"]["меняли"]                         # соседние детали не задеты


def test_battery_health_alone_is_not_a_verdict():
    """iOS 18 пишет состояние аккумулятора всегда. Одна эта строка не имеет права
    выдать себя за проверку компонентов — иначе любой открытый экран станет «вердиктом»."""
    only_battery = ('Oct 27 19:35:24 iPhone mobilerepaird[212] <Notice>: Battery Health State{\n'
                    '    IOPSBatteryHealthServiceState = 1;\n    IOPSBatteryHealthState = 3;\n}\n')
    comp = rh.parse_components(only_battery)
    assert comp["аккумулятор"] and not comp["детали"]


AUTHCP = ('Oct 27 06:59:05 iPhone Preferences(CoreRepairUI)[1] <Notice>: AuthCP Components: (\n'
          '        {\n        AuthPassed = 1;\n        ComponentName = Battery;\n        flags = 65544;\n'
          '        isTrusted = 1;\n        isTrustedForUI = 1;\n    },\n'
          '        {\n        AuthPassed = 1;\n        ComponentName = TouchController;\n        flags = 196608;\n'
          '        isTrusted = 0;\n        isTrustedForUI = 0;\n    }\n)\n')


def test_untrusted_module_is_a_verdict_of_its_own():
    """Второй источник того же вердикта: у iPhone 15 Pro с «Неизвестно» на экране дисплей
    пришёл с isTrusted = 0 (AuthPassed при этом 1), у чистого 14 Pro — с 1. Если на другой
    iOS не окажется строк systemhealth, вердикт обязан дать эта проверка."""
    comp = rh.parse_components(AUTHCP)
    assert comp["детали"]["Display"]["неизвестная"] and comp["детали"]["Display"]["меняли"]
    assert "Battery" not in comp["детали"]              # доверенный модуль деталью-проблемой не становится
    assert comp["доверие"]["Display"]["isTrusted"] == 0 and comp["доверие"]["Battery"]["isTrusted"] == 1


# ---------------------------------------------------------------- сверка печати без «delta components»
# Разобрано по прошивке iOS 17.7 (iPhone15,2): в ней есть строка `Unsealed: %@`, а
# `delta components` нет вовсе. Раньше по такому журналу вердикт не собирался вообще —
# целое поколение iOS молча уходило в «проверка неполная».
UNSEALED_CLEAN = ('Oct 27 10:00:01 iPhone corerepaird(CoreRepairCore)[163] <Notice>: '
                  'fetched RCHL successfully: (null) length = 0\n'
                  'Oct 27 10:00:01 iPhone corerepaird(CoreRepairCore)[163] <Notice>: Unsealed: {\n}\n')
UNSEALED_DIRTY = ('Oct 27 10:00:01 iPhone corerepaird(CoreRepairCore)[163] <Notice>: '
                  'fetched RCHL successfully: (null) length = 0\n'
                  'Oct 27 10:00:01 iPhone corerepaird(CoreRepairCore)[163] <Notice>: Unsealed: {\n'
                  '    Display =     {\n        serial = "x";\n    };\n}\n')


def _прогнать(строки):
    lst = rh.Listener(None)
    for s in строки:
        lst._feed(s)
    return lst


def test_seal_verdict_without_delta_line():
    """Чистый аппарат: пустая сверка и пустой RCHL — базовые детали «не меняли»."""
    lst = _прогнать([UNSEALED_CLEAN])
    assert lst.meta["формат"].startswith("сверка")
    assert set(lst.items) >= {"Battery", "Display", "Camera", "FaceID"}
    assert not any(v["меняли"] for v in lst.items.values())


def test_seal_verdict_without_delta_line_catches_unknown_part():
    """Деталь вне заводской печати — «неизвестного происхождения», это СТОП."""
    lst = _прогнать([UNSEALED_DIRTY])
    assert lst.items["Display"]["неизвестная"] and lst.items["Display"]["меняли"]
    assert lst.meta["формат"].startswith("сверка")


@pytest.mark.parametrize("строка", [
    "Oct 27 06:59:05 iPhone mobilerepaird(CoreRepairCore)[163] <Notice>: Display failed preflight",
    "Oct 27 10:00:01 iPhone mobilerepaird(CoreRepairCore)[163] <Notice>: Display result: failed preflight checks",
])
def test_preflight_refusal_is_caught_in_both_wordings(строка):
    """iOS 26 пишет «Display failed preflight», iOS 17.7 — «Display result: failed preflight
    checks» (видно в прошивке). Отказ по детали обязан читаться в обоих случаях."""
    comp = rh.parse_components(строка + "\n")
    assert comp["преflight"] == ["Display"]
    assert comp["детали"]["Display"]["неизвестная"]


# ---------------------------------------------------------------- iOS 15 и 16
# Разобрано по прошивкам 15.2.1 (iPhone 11) и 16.6.1 (iPhone 14 Pro). Там нет ни
# «delta components», ни «CRRepairHistoryItem»: доверие к модулю приходит отдельной
# строкой, а ремонт Apple — одной записью на событие.
def test_trust_line_without_authcp_block():
    """iOS 15/16: «Display isTrustedForUI: 0» — отказ по детали без словаря AuthCP."""
    comp = rh.parse_components(
        "Oct 27 10:00:01 iPhone mobilerepaird(CoreRepairCore)[1] <Notice>: Display isTrustedForUI: 0\n"
        "Oct 27 10:00:01 iPhone mobilerepaird(CoreRepairCore)[1] <Notice>: Battery isTrustedForUI: 1\n")
    assert comp["детали"]["Display"]["неизвестная"] and comp["детали"]["Display"]["меняли"]
    assert "Battery" not in comp["детали"]              # доверенный модуль проблемой не становится


def test_trust_line_failed_wording():
    comp = rh.parse_components("Oct 27 10:00:01 iPhone mobilerepaird[1] <Notice>: "
                               "Display isTrustedForUI failed\n")
    assert comp["детали"]["Display"]["неизвестная"]


def test_trust_line_missing_is_not_a_verdict():
    """«missing» — это «ключа нет», а не «деталь не наша». Ложный СТОП недопустим."""
    comp = rh.parse_components("Oct 27 10:00:01 iPhone mobilerepaird[1] <Notice>: "
                               "Display isTrustedForUI missing\n")
    assert not comp.get("детали"), comp


def test_ios16_repair_record_is_read():
    """iOS 16 пишет ремонт одной записью на событие, без разбивки по деталям:
    вердикт по ней один — у Apple есть записи, смотреть на экране телефона."""
    lst = _прогнать(["Oct 27 10:00:01 iPhone Preferences(CoreRepairUI)[1] <Notice>: "
                     "[CRRepairHistory: timeStr:2024-03-01 10:00:00: repairDate:2024-03-01 "
                     "repairCenter:AASP-Almaty: dataClasses:(Battery):]\n"])
    зап = lst.items["RepairRecords"]
    assert зап["меняли"] and зап["записи_без_деталей"] and зап["дата"] == "2024-03-01"
    assert зап["центр"] == "AASP-Almaty" and lst.meta["формат"].startswith("записи о ремонте")


def test_rchl_without_length_still_means_records_exist():
    """iOS 18 пишет «length = 0», iOS 16 — «fetched RCHL successfully:<данные>» без длины.
    Непустая выдача уже значит, что записи о ремонте есть, и «всё родное» выдавать нельзя."""
    ПРЕФИКС = "Oct 27 10:00:01 iPhone corerepaird(CoreRepairCore)[1] <Notice>: "
    lst = _прогнать([ПРЕФИКС + "fetched RCHL successfully:<CRFDRSeal: 0x1047a2b10>\n",
                     ПРЕФИКС + "Unsealed: {\n}\n"])
    assert lst.meta.get("rchl_непусто") is True          # длины нет, но выдача непустая
    assert lst.items["RepairRecords"]["записи_без_деталей"]
    assert "Battery" not in lst.items                   # «не меняли» по базовым деталям не выдаём

    # а где длина есть, читаем её как раньше, и пустая выдача остаётся пустой
    чистый = _прогнать([ПРЕФИКС + "fetched RCHL successfully: (null) length = 0\n",
                        ПРЕФИКС + "Unsealed: {\n}\n"])
    assert чистый.meta["rchl_байт"] == 0 and not чистый.meta.get("rchl_непусто")
    assert not чистый.items["Battery"]["меняли"] and "RepairRecords" not in чистый.items


def test_trust_line_alone_is_not_an_apple_confirmation():
    """Одна строка доверия не имеет права выдать зелёный по всему аппарату: она говорит
    только о своей детали. Иначе «Battery isTrustedForUI: 1» на iOS 15 подтвердила бы всё."""
    from pintel_core.analysis import parts as parts_mod
    lst = _прогнать(["Oct 27 10:00:01 iPhone mobilerepaird[1] <Notice>: Display isTrustedForUI: 0\n"])
    assert lst.meta["формат"].startswith("доверие к модулям")
    assert lst.items["Display"]["источник"] == "доверие к модулю"
    v = parts_mod.verdict({}, {}, lst.items, None, None, hist_meta=lst.meta, apple_supported=True)
    assert v["apple_подтверждено"] is False            # подтверждения не было
    assert v["итог"] == "замена"                       # но «неизвестная деталь» — это СТОП


def test_component_dictionary_is_an_apple_confirmation():
    """А словарь состояния — подтверждение: он говорит про каждую отслеживаемую деталь."""
    from pintel_core.analysis import parts as parts_mod
    lst = _прогнать([CLEAN_14PRO])
    assert lst.meta["формат"].startswith("проверка компонентов")
    v = parts_mod.verdict({}, {}, lst.items, None, None, hist_meta=lst.meta, apple_supported=True)
    assert v["apple_подтверждено"] is True and v["итог"] == "родные"


# ---------------------------------------------------------------- страховка на будущие iOS
НОВЫЙ_ФОРМАТ = ('Oct 27 10:00:01 iPhone Preferences(CoreRepairKit)[9] <Notice>: componentIntegrity {\n'
                '    Battery = 1;\n    Display = "-1";\n    Camera = 1;\n    FaceID = 1;\n}\n')


def test_unknown_dictionary_is_read_by_shape():
    """Apple уже трижды меняла слова. Форма не менялась: блок «Имя = число;» по деталям.
    Неизвестное слово обязано делать проверку СТРОЖЕ: плохую деталь ловим, а подтверждения
    Apple по незнакомому формату не выдаём — иначе одна опечатка Apple дала бы зелёный."""
    from pintel_core.analysis import parts as parts_mod
    lst = _прогнать([НОВЫЙ_ФОРМАТ])
    assert lst.items["Display"]["неизвестная"] and lst.items["Display"]["меняли"]
    assert "Battery" not in lst.items                  # по единицам в незнакомом формате молчим
    assert "новый формат" in lst.meta["формат"] and "componentIntegrity" in lst.meta["формат"]
    v = parts_mod.verdict({}, {}, lst.items, None, None, hist_meta=lst.meta, apple_supported=True)
    assert v["итог"] == "замена" and v["apple_подтверждено"] is False


def test_unknown_dictionary_needs_two_known_parts():
    """Случайный словарь из журнала не должен сойти за вердикт по деталям."""
    мимо = ('Oct 27 10:00:01 iPhone mobilerepaird(CoreRepairCore)[9] <Notice>: cacheStats {\n'
            '    hits = 12;\n    misses = "-1";\n}\n')
    lst = _прогнать([мимо])
    assert not lst.items and not (lst.meta.get("формат") or "")


def test_trust_failure_is_caught_whatever_the_word_order():
    """Живого аппарата на iOS 15–17 нет, порядок слов в строке мы не знаем. Отказ обязан
    читаться и когда деталь стоит после маркера — иначе формат «почти угадали» молчит."""
    for строка in ("Oct 27 10:00:01 iPhone mobilerepaird[1] <Notice>: Display isTrustedForUI: 0",
                   "Oct 27 10:00:01 iPhone mobilerepaird[1] <Notice>: isTrustedForUI = 0 for Display",
                   "Oct 27 10:00:01 iPhone mobilerepaird[1] <Notice>: component Display: isTrustedForUI failed"):
        comp = rh.parse_components(строка + "\n")
        assert comp["детали"].get("Display", {}).get("неизвестная"), строка


def test_trust_failure_without_a_clear_part_is_not_attributed():
    """Если деталей в строке несколько или ни одной — вердикт не ставим: приписать отказ
    не той детали хуже, чем не прочитать его вовсе. Строку сохраняем для разбора."""
    двусмысленно = ("Oct 27 10:00:01 iPhone mobilerepaird[1] <Notice>: "
                    "Battery and Display: isTrustedForUI failed\n")
    comp = rh.parse_components(двусмысленно)
    assert not comp.get("детали")
    assert comp.get("доверие_без_детали")


# ---------------------------------------------------------------- порядок строк не решает
# На iOS 26 записи о ремонте и словарь состояния приходят ОДНИМ всплеском, и до этой
# проверки запись, пришедшая второй, затирала вердикт проверки компонентов целиком: один и
# тот же телефон давал «замену» или «все детали родные» в зависимости от порядка строк.
ЗАПИСИ_ЧИСТЫЕ = ('Oct 27 06:59:05 iPhone Preferences(CoreRepairCore)[1] <Notice>: repairHistoryForUI:{\n'
                 '    Battery = "[CRRepairHistoryItem: componentName:Battery: componentType:1024: '
                 'isRepaired:0: isUsed:0: repairDate:(null):]";\n'
                 '    Display = "[CRRepairHistoryItem: componentName:Display: componentType:1025: '
                 'isRepaired:0: isUsed:0: repairDate:(null):]";\n')
СЛОВАРЬ_ПЛОХОЙ = ('Oct 27 06:59:05 iPhone Preferences(CoreRepairKit)[1] <Notice>: systemhealth {\n'
                  '    Battery = 1;\n    Display = "-1";\n    Camera = 1;\n    FaceID = 1;\n}\n')


@pytest.mark.parametrize("порядок", [[СЛОВАРЬ_ПЛОХОЙ, ЗАПИСИ_ЧИСТЫЕ], [ЗАПИСИ_ЧИСТЫЕ, СЛОВАРЬ_ПЛОХОЙ]],
                         ids=["словарь→записи", "записи→словарь"])
def test_verdict_does_not_depend_on_line_order(порядок):
    """Телефон сказал «Дисплей — Неизвестно» и тут же напечатал пустые записи о ремонте.
    Вердикт обязан быть одинаковым в обоих порядках: запись о том, что ремонтов не было,
    не отменяет сказанного про деталь."""
    from pintel_core.analysis import parts as parts_mod
    lst = _прогнать(порядок)
    assert lst.items["Display"]["неизвестная"], lst.items
    assert lst.meta["формат"].startswith("проверка компонентов")
    v = parts_mod.verdict({}, {}, lst.items, None, None, hist_meta=lst.meta, apple_supported=True)
    assert v["итог"] == "замена"


def test_snapshot_does_not_change_under_the_caller():
    """Слияние меняет записи на месте — значит наружу отдаём копию. Иначе отчёт, собранный
    по раннему вердикту, молча поменялся бы задним числом, когда телефон допечатает журнал."""
    lst = _прогнать([ЗАПИСИ_ЧИСТЫЕ])
    снято = lst.снимок()
    lst._feed(СЛОВАРЬ_ПЛОХОЙ)
    assert not снято["Display"].get("неизвестная")     # раннее состояние осталось прежним
    assert lst.items["Display"]["неизвестная"]         # а у слушателя вердикт обновился


ЗАПИСЬ_С_ЗАМЕНОЙ = ('Oct 27 06:59:05 iPhone Preferences(CoreRepairCore)[1] <Notice>: repairHistoryForUI:{\n'
                    '    Battery = "[CRRepairHistoryItem: componentName:Battery: componentType:1024: '
                    'isRepaired:0: isUsed:0: repairDate:(null):]";\n'
                    '    Display = "[CRRepairHistoryItem: componentName:Display: componentType:1025: '
                    'isRepaired:1: isUsed:0: repairDate:2026-02-02:]";\n')
СЛОВАРЬ_ЧИСТЫЙ = ('Oct 27 06:59:05 iPhone Preferences(CoreRepairKit)[1] <Notice>: systemhealth {\n'
                  '    Battery = 1;\n    Display = 1;\n    Camera = 1;\n    FaceID = 1;\n}\n')


def test_repair_is_visible_on_ios26_0_without_component_lines():
    """В прошивке 26.0.1 нет строк isComponentRepairedUsing — они приходят только к 26.6.
    Но замена на таком телефоне всё равно видна: её несут сами записи (isRepaired с датой),
    а подтверждение даёт словарь состояния. Ждать отсутствующий формат не нужно, и никакая
    правка не имеет права сделать его обязательным."""
    from pintel_core.analysis import parts as parts_mod
    lst = _прогнать([СЛОВАРЬ_ЧИСТЫЙ, ЗАПИСЬ_С_ЗАМЕНОЙ])
    assert lst.items["Display"]["меняли"] and lst.items["Display"]["дата"] == "2026-02-02"
    v = parts_mod.verdict({}, {}, lst.items, None, None, hist_meta=lst.meta, apple_supported=True)
    assert v["итог"] == "ремонт" and v["apple_подтверждено"] is True
    экран = [d for d in v["детали"] if d["ключ"] == "Display"][0]
    assert экран["статус"] == "repaired" and "2026-02-02" in экран["почему"]


def test_fdr_verdict_is_read_on_a_second_entry(кусок=None):
    """iOS 18 на ВТОРОМ заходе в раздел печатает короткий журнал: словарь заводской печати
    «Настройки» уже разобрали и не повторяют. Остаётся одна строка — и в ней прямой ответ
    Apple: «FDR data indicates no repair happened on this device.»

    На живом прогоне (iPhone 12, iOS 18.7.8) первый заход давал «родные», а второй —
    «формат не распознан» и ПРОВЕРКА НЕПОЛНАЯ, то есть сделка не оформлялась на ровном
    месте. Журнал тот же телефон, те же детали.
    """
    import os
    from pintel_core import reference
    from pintel_core.analysis import parts as parts_mod
    from pintel_core.devicelink import snapshot as snap_mod

    путь = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "fixtures_real", "эталоны", "эталон_iPhone-12_iOS18.7.8.zip")
    snap, прочее = reference.load_bundle(путь, loads=snap_mod.loads)
    сырое = (прочее or {}).get("raw") or snap.get("repair_history_raw") or ""
    assert "FDR data indicates no repair happened" in сырое, "фикстура не та"
    assert "delta components" not in сырое, "во втором заходе сверки печати уже нет"

    lst = rh.Listener(None)
    for строка in сырое.splitlines():
        lst._feed(строка)

    assert lst.meta["формат"].startswith("заключение FDR")
    assert lst.meta["fdr_печать"] == "Pass"           # заводская печать сошлась
    assert lst.meta["дельта"] == []                   # ремонта нет — тот же вывод, что у пустой дельты
    детали = lst.снимок()
    assert {"Battery", "Display", "Camera", "FaceID"} <= set(детали)
    assert not any(d["меняли"] for d in детали.values())

    вердикт = parts_mod.verdict({}, {}, детали, {}, {}, lst.meta, apple_supported=True)
    assert вердикт["итог"] == "родные" and вердикт["apple_подтверждено"] is True


def test_opened_but_silent_section_gets_actionable_advice():
    """Если раздел открыли, а проверка деталей не пришла, советовать «откройте раздел»
    бессмысленно — он уже открыт. Помогает закрыть «Настройки» полностью."""
    from pintel_core.analysis import parts as parts_mod
    в = parts_mod.verdict({"cable_ok": True}, {"Display": {"ok": True}}, {}, {}, {},
                          {"раздел_открыт": True}, apple_supported=True)
    if в["итог"] == "кабель":
        assert "Закройте «Настройки» полностью" in в["почему"]
    закрыт = parts_mod.verdict({"cable_ok": True}, {"Display": {"ok": True}}, {}, {}, {},
                               {"раздел_открыт": False}, apple_supported=True)
    if закрыт["итог"] == "кабель":
        assert "не открыт" in закрыт["почему"]


# ---------------------------------------------------------------- iOS 16: вердикт словами из UI
# Снято с живого iPhone 14 Pro Max на iOS 16.1.2 (эталон с ремонтного аппарата). На этой iOS
# раздел говорит про деталь СЛОВАМИ, из UI Настроек, а не словарём состояния: «untrusted
# component battery» — это и есть «Неизвестная запасная часть» на экране. Имена строчные.
UNTRUSTED_UI = (
    "Oct 27 10:00:01 iPhone Preferences(CoreRepairUI)[1] <Notice>: Do not need to show data "
    "collection specifier for untrusted component battery\n"
    "Oct 27 10:00:02 iPhone Preferences(CoreRepairUI)[1] <Notice>: Has infomation collection "
    "specifier for component: Display\n")


def test_ios16_untrusted_component_said_in_words_is_a_verdict():
    """Строка UI — такой же вердикт, как словарь: деталь недоверенная, это СТОП.

    Вторая строка нейтральна («у раздела есть данные по детали») и вердиктом быть не должна,
    иначе любой открытый раздел обвинял бы исправный дисплей."""
    comp = rh.parse_components(UNTRUSTED_UI)
    assert comp["детали"]["Battery"]["неизвестная"] and comp["детали"]["Battery"]["меняли"]
    assert comp["доверие"]["Battery"]["isTrustedForUI"] == 0
    assert "Display" not in comp["детали"], comp["детали"]


def test_ios16_untrusted_component_does_not_claim_an_apple_confirmation():
    """Подтверждать подлинность эта строка не умеет: она только находит плохую деталь.
    Иначе один аппарат с недоверенной батареей делал бы «родными» все прочие детали."""
    from pintel_core.analysis import parts as parts_mod
    lst = _прогнать([UNTRUSTED_UI])
    в = parts_mod.verdict({}, {}, lst.items, {}, {}, lst.meta, apple_supported=True)
    assert в["apple_подтверждено"] is False and в["итог"] == "замена"


# ---------------------------------------------------------------- перечитывание сырого журнала

def test_raw_journal_from_the_snapshot_is_reread_by_todays_parser():
    """Разбор правится задним числом, когда телефона уже нет. Правка обязана доходить до
    собранных слепков: иначе аппарат, на котором мы учились, навсегда остаётся «не
    распознан», а его же эталон — зелёным, потому что эталоны перечитываются, а слепок нет.
    Пометку «похожее» слушатель ставит сам — при перечитывании она снимается, иначе метка
    времени оказывается не в начале и запись склеивается с предыдущей."""
    raw = "# похожее: " + UNTRUSTED_UI.replace("\nOct 27 10:00:02", "\n# похожее: Oct 27 10:00:02")
    записи, meta = rh.перечитать(raw)
    assert записи["Battery"]["неизвестная"] and meta["раздел_открыт"] is True
    assert rh.перечитать("") == ({}, {}) and rh.перечитать(None) == ({}, {})


async def _послушать(lst, seconds, grace=0.1):
    await lst.start()
    try:
        return await lst.wait(seconds, grace=grace)
    finally:
        await lst.stop()


def test_мигающий_кабель_не_убивает_слушателя(fake):
    """Телефон отваливается и возвращается — но каждый раз журнал читается дальше.

    Так ведёт себя рабочее место, где USB слабый: за проверку набегает три десятка
    обрывов. Раньше счётчик был сквозной, слушатель умирал на тридцать первом и вердикт
    Apple не приходил вовсе — хотя телефон всё это время лежал на кабеле и отвечал."""
    fake.script = [[f"noise {i}\n", "DROP"] for i in range(40)] + [list(BLOCK)]
    lst = rh.Listener(None, reconnect_delay=0)
    items, raw, _ = asyncio.run(_послушать(lst, 10))
    assert set(items) == {"Battery", "Display", "FaceID"}
    assert lst.reconnects == 40 and lst.подряд == 0
    assert not lst.meta.get("канал_потерян")


def test_глухое_молчание_всё_ещё_признаём(fake):
    """А вот когда переподключение не даёт ничего подряд, канал честно считаем потерянным:
    отчёт обязан сказать, что вердикт Apple мог просто не успеть прийти."""
    fake.script = [["DROP"] for _ in range(60)]
    lst = rh.Listener(None, reconnect_delay=0)
    items, _, _ = asyncio.run(_послушать(lst, 0.6))
    assert items == {} and lst.meta.get("канал_потерян") is True
    assert lst.connects <= lst.max_reconnects + 2


def test_в_журнал_точки_не_сыплется_каждый_обрыв(fake):
    """Журнал точки читают люди. Пятьсот одинаковых строк за вечер в нём не нужны —
    нужен первый обрыв и отметки по ходу."""
    строки = []
    fake.script = [["DROP"] for _ in range(60)]
    lst = rh.Listener(None, log=строки.append, reconnect_delay=0)
    asyncio.run(_послушать(lst, 0.6))
    обрывы = [s for s in строки if "оборвался" in s]
    assert lst.reconnects >= 30 and len(обрывы) <= 5
    assert any("больше не переподключаюсь" in s for s in строки)


# ───────── раздел на телефоне так и не открыли ─────────

def test_ne_zhdem_do_kontsa_esli_razdel_ne_otkryli(fake, monkeypatch):
    """Клиент стоит у стойки, а касса молча выжидает всё отведённое время. По журналу точек
    за 8 дней: раздел открывают в среднем за 11 секунд, 91% — за 30, а 59 ожиданий кончились
    ничем, прождав в среднем 45 секунд и до 91. Поэтому ждём коротко и выходим."""
    fake.script = [["noise\n"]]
    monkeypatch.setattr(rh, "НЕ_ОТКРЫЛИ_С", 0.3)

    async def scenario():
        lst = rh.Listener(None, reconnect_delay=0.01)
        await lst.start()
        items, _raw, waited = await lst.wait(10, не_открыли=0.3)
        await lst.stop()
        return items, waited, lst.meta

    items, waited, meta = asyncio.run(scenario())
    assert items == {} and waited < 2, "ждали всё отведённое время вместо короткого предела"
    assert meta.get("не_открыли_за") is not None, "в отчёте должно быть видно, почему вышли"


def test_otkrytyy_razdel_zhdem_skolko_nado(fake):
    """А вот если раздел открыли — короткий предел не при чём: телефон печатает вердикт не
    мгновенно, и обрывать его на тридцатой секунде значило бы терять данные там, где человек
    всё сделал правильно."""
    fake.script = [["Preferences(CoreRepair) updateSpecifiersWithCompletionHandler\n"]]

    async def scenario():
        lst = rh.Listener(None, reconnect_delay=0.01)
        await lst.start()
        await asyncio.sleep(0.2)                     # раздел открылся
        assert lst.meta["раздел_открыт"], "строка открытия раздела не распознана"
        for l in BLOCK:                              # вердикт пришёл позже предела
            lst._feed(l)
        items, _raw, _waited = await lst.wait(10, не_открыли=0.01, grace=0.1)
        await lst.stop()
        return items, lst.meta

    items, meta = asyncio.run(scenario())
    assert set(items) == {"Battery", "Display", "FaceID"}
    assert meta.get("не_открыли_за") is None


def test_doktor_zhdet_cheloveka_a_ne_klienta(fake):
    """У доктора короткого предела нет: за ним сидит человек, который сам открывает раздел,
    и торопить его незачем."""
    fake.script = [["noise\n"]]
    items, _raw, waited = asyncio.run(rh.capture(None, seconds=0.5))
    assert items == {} and waited >= 0.5, "доктор обязан отдать всё отведённое время"
