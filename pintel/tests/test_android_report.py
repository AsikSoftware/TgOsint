# -*- coding: utf-8 -*-
"""Отчёт по Android в ключах iPhone-отчёта: экран, посылка и правила обязательного читают
его так же — но пункты про Apple к нему не применяются, а замки у него свои."""
import pytest

from pintel_core.analysis import android as android_mod
from pintel_core.analysis import sealed as sealed_mod
from pintel_core.analysis import обязательное as обяз
from pintel_core.external import ocenka

IMEI1, IMEI2 = "490154203237518", "356938035643809"
ПАСПОРТ = {"производитель": "samsung", "модель": "SM-S918B", "продукт": "dm3qxeea", "android": "17",
           "sdk": 37, "первый_sdk": 33, "патч": "2026-11-01", "oneui": "9.0",
           "сборка": "BP2A.260905.011", "серийник": "R5CW10ABCDE", "knox_warranty": "0",
           "загрузчик_заблокирован": "1", "verifiedboot": "green", "vbmeta": "locked",
           "sim": "READY", "оператор": "Kcell"}
РФС_ОК = [{"imei": IMEI1, "verdict": "verified", "status_text": "Верифицирован", "deadline": None, "text": "ок", "ok": True}]


def _чистый(**доп):
    return android_mod.build(ПАСПОРТ, [IMEI1, IMEI2], 256, РФС_ОК, аккаунты_google=0, управление=False, **доп)


def test_the_android_report_has_the_same_keys_as_the_sealed_one_plus_android():
    rep = _чистый()
    запеч = sealed_mod.build({"модель": "iPhone 15"}, [IMEI1])
    assert set(rep) - {"android"} == set(запеч) - {"запечатанный"}
    assert set(rep["паспорт"]) == set(запеч["паспорт"]) and set(rep["батарея"]) == set(запеч["батарея"])
    assert rep["паспорт"]["модель"] == "Samsung Galaxy S23 Ultra" and rep["паспорт"]["код_модели"] == "SM-S918B"
    assert rep["паспорт"]["imei"] == IMEI1 and rep["паспорт"]["imei2"] == IMEI2 and rep["паспорт"]["ios"] is None
    assert rep["память"]["объём_гб"] == 256 and rep["батарея"]["здоровье_%"] is None
    assert rep["android"]["версия"] == "17" and rep["android"]["oneui"] == "9.0"
    assert rep["итог"]["вердикт"] == "ХОРОШИЙ" and "РФС" in rep["итог"]["почему"]
    assert not rep["стоп"]


def test_names_of_known_codes_and_honest_codes_for_unknown_ones():
    assert android_mod.название("samsung", "SM-S911B") == "Samsung Galaxy S23"
    assert android_mod.название("samsung", "SM-A556E") == "Samsung Galaxy A55"
    assert android_mod.название("Xiaomi", "2201123G") == "Xiaomi 2201123G"       # не выдумываем
    assert android_mod.название(None, None) == "Android"


def test_tamper_google_account_and_device_owner_are_stops():
    rep = android_mod.build(ПАСПОРТ, [IMEI1], 256, взлом=["метка Knox сработала: ставили чужую прошивку"],
                            аккаунты_google=1, управление=True)
    assert rep["итог"]["вердикт"] == "ПРОБЛЕМНЫЙ"
    assert any("Knox" in x for x in rep["стоп"]) and any("FRP" in x for x in rep["стоп"])
    assert any("device owner" in x for x in rep["стоп"]) and rep["правовой"]["mdm"] is True
    assert rep["джейлбрейк"] is True
    # и это ремонт для Оценки — как любая находка кабеля у iPhone
    статус, почему = ocenka.переклассифицировать("норма", rep, {})
    assert статус == ocenka.СТАТУС_РЕМОНТ and "Knox" in почему
    assert "Аккаунт Google" in ocenka.замки(rep) and "MDM" in ocenka.замки(rep)


def test_what_was_not_read_is_written_down_not_passed_as_clean():
    rep = android_mod.build(ПАСПОРТ, [], None, None, не_проверено={"реестр РФС": "IMEI не прочитался"},
                            аккаунты_google=None, управление=None, ошибки_imei=["слот 1: SecurityException"])
    assert rep["итог"]["вердикт"] == "ПРОВЕРКА НЕПОЛНАЯ"
    текст = " ".join(rep["не_прочиталось"])
    assert "IMEI не прочитался" in текст and "SecurityException" in текст
    assert "объём накопителя" in текст and "аккаунты Google" in текст and "реестр РФС" in текст


def test_mandatory_list_drops_the_apple_items_for_android_but_keeps_the_goods():
    rep = _чистый()
    assert обяз.android(rep) and not обяз.запечатанный(rep)
    # цвет по кабелю Android не читается — его выбирает сотрудник кнопкой
    assert [к for к, _, _ in обяз.не_прочитано(rep)] == ["цвет"]
    assert обяз.не_прочитано(rep, закрыто={"цвет"}) == []
    # а без IMEI или объёма — запрет, как у iPhone
    без = android_mod.build(ПАСПОРТ, [], None, РФС_ОК, аккаунты_google=0, управление=False)
    ключи = [к for к, _, _ in обяз.не_прочитано(без, закрыто={"цвет"})]
    assert ключи == ["imei", "память"]
    assert "Проверить телефон заново" in обяз.почему_не_пустить(без, закрыто={"цвет"})


def test_the_parcel_for_android_needs_no_battery_or_panic_but_keeps_the_status():
    rep = _чистый()
    данные = {"модель": rep["паспорт"]["модель"], "память": 256, "имя_клиента": "Зама",
              "телефон_клиента": "+77058837953", "imei": IMEI1, "imei_все": [IMEI2], "цвет": "BLACK",
              "акб": None, "panic_full": None, "статус_ремонта": ocenka.СТАТУС_ЧИСТЫЙ,
              "состояние": "норма", "sim": "Стандарт", "коробка": False, "шнур": False,
              "комментарий": "", "платформа": "android", "shop_id": 2,
              "комментарий_оценщика": ocenka.комментарий_оценщика(rep, откуда="Киоск 15/69")}
    п = ocenka.посылка(данные, "ABC123", точка="15/69")
    assert п["платформа"] == "android" and п["imei"] == [IMEI1, IMEI2]
    assert п["сделка"]["model"] == "Samsung Galaxy S23 Ultra" and п["сделка"]["ddr"] == 256
    assert п["сделка"]["akb_exact"] is None and п["сделка"]["panic_full"] is None
    assert "Android 17" in п["сделка"]["comment_ocenka"] and "One UI 9.0" in п["сделка"]["comment_ocenka"]
    assert "Детали:" not in п["сделка"]["comment_ocenka"]
    # у iPhone те же пустоты — отказ, как и было
    with pytest.raises(Exception) as e:
        ocenka.посылка({**данные, "платформа": "iphone"}, "ABC123")
    assert "батареи" in str(e.value) and "Panic" in str(e.value)
    # статус телефона Android всё равно нужен
    with pytest.raises(Exception) as e:
        ocenka.посылка({**данные, "статус_ремонта": None}, "ABC123")
    assert "статус телефона" in str(e.value)


def test_the_evaluator_comment_names_the_locks_of_android():
    rep = android_mod.build(ПАСПОРТ, [IMEI1], 128, аккаунты_google=2, управление=False,
                            взлом=["загрузчик разблокирован"])
    строка = android_mod.словами(rep)
    assert "загрузчик разблокирован" in строка and "аккаунт Google: остался (2)" in строка
    assert "SM-S918B" in строка and "патч 2026-11-01" in строка
    assert "Замки: Аккаунт Google" in ocenka.комментарий_оценщика(rep)


def test_autotests_land_in_the_report_and_a_failure_is_a_defect():
    """Результат теста пришёл с телефона → в отчёт: что телефон проверил сам, что не смог
    (в «не прочиталось»), что не прошло (во «внимание» и в состояние «Присутствует дефект»,
    как отметка сотрудника). Повторный приход того же результата ничего не задваивает."""
    from pintel_core import phonetest
    семь = {k: phonetest.ОК for k in phonetest.КЛЮЧИ}
    rep = _чистый()
    res = phonetest.разобрать({**семь, "автотесты": {"vibration": "fail", "gps": "skip", "wifi": "ok"},
                               "автотесты_как": {"vibration": "дрожь 0.01 против покоя 0.01"}})
    android_mod.добавить_автотесты(rep, res)
    assert rep["android"]["автотесты"] == {"vibration": "fail", "gps": "skip", "wifi": "ok"}
    assert rep["android"]["автотесты_как"]["vibration"].startswith("дрожь") and rep["android"]["автотесты_как"]["wifi"]
    assert "сам телефон не смог проверить: GPS" in rep["не_прочиталось"]
    assert rep["внимание"][0] == "сам телефон: НЕ прошли Вибромотор"
    статус, почему = ocenka.переклассифицировать("норма", rep, None)
    assert статус == ocenka.СТАТУС_ДЕФЕКТ and почему == "тест на телефоне: Вибромотор — НЕ прошли"
    android_mod.добавить_автотесты(rep, res)
    assert rep["не_прочиталось"].count("сам телефон не смог проверить: GPS") == 1
    assert len([x for x in rep["внимание"] if x.startswith("сам телефон")]) == 1
    # всё в порядке — состояние чистое
    rep2 = _чистый()
    android_mod.добавить_автотесты(rep2, phonetest.разобрать({**семь, "автотесты": {"vibration": "ok"}}))
    assert ocenka.переклассифицировать("норма", rep2, None) == (ocenka.СТАТУС_ЧИСТЫЙ, None)
    assert not rep2["внимание"] or not rep2["внимание"][0].startswith("сам телефон")
    # провал в тесте руками клиента (экран) — тоже дефект; и без автотестов (iPhone) тоже
    rep3 = _чистый()
    android_mod.добавить_автотесты(rep3, phonetest.разобрать({**семь, "screen": phonetest.ПЛОХО}))
    assert "android" in rep3 and "автотесты" not in rep3["android"]
    assert ocenka.переклассифицировать("норма", rep3, None) == (
        ocenka.СТАТУС_ДЕФЕКТ, "тест на телефоне: Экран — НЕ прошли")
    # находка кабеля главнее: стоп даёт «ремонт», а не «дефект»
    rep4 = android_mod.build(ПАСПОРТ, [IMEI1], 256, управление=True)
    android_mod.добавить_автотесты(rep4, res)
    assert ocenka.переклассифицировать("норма", rep4, None)[0] == ocenka.СТАТУС_РЕМОНТ
