# -*- coding: utf-8 -*-
"""Sickw через сервер: ключ только здесь, кэш по IMEI общий на всю сеть точек."""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from pintel_core.external import sickw

from ..config import settings
from ..db import now
from ..models import SickwCache


def _в_кэш(db, imei, s, r, row=None) -> None:
    """Положить ответ Sickw в общий кэш. Не получилось — не беда: ответ уже есть.

    Две кассы спрашивают один IMEI одновременно — обе не находят строку в кэше и обе её
    создают. Вторая получала «нарушена уникальность», запрос падал с ошибкой 500, а касса
    писала «база недоступна»: чёрный список оставался непроверенным, автоцены не было
    (24.11.2026, 10:16 — живой случай на точке). Кэш — это ускорение, а не условие ответа,
    и ронять из-за него проверку телефона нельзя.
    """
    поля = {
        "raw": r.get("сырой_ответ") if isinstance(r.get("сырой_ответ"), str) else str(r.get("сырой_ответ")),
        "normalized": {k: v for k, v in r.items() if k not in ("сырой_ответ",)},
        "fetched_at": now(),
    }
    try:
        if row is None:
            row = SickwCache(imei=imei, service=s)
            db.add(row)
        for к, v in поля.items():
            setattr(row, к, v)
        db.commit()
        return
    except IntegrityError:
        db.rollback()
    except SQLAlchemyError:
        db.rollback()
        return
    # Строку завела соседняя касса — обновляем её же.
    try:
        чужая = db.scalar(select(SickwCache).where(SickwCache.imei == imei, SickwCache.service == s))
        if чужая is not None:
            for к, v in поля.items():
                setattr(чужая, к, v)
            db.commit()
    except SQLAlchemyError:
        db.rollback()


def _спросить(db, imei: str, s: int, use_cache: bool, errors: dict):
    """Одна служба: из общего кэша или у Sickw. Не ответила — причина в errors, → None."""
    row = db.scalar(select(SickwCache).where(SickwCache.imei == imei, SickwCache.service == s))
    if use_cache and row and row.raw:
        r = sickw.normalize(sickw.parse_result(row.raw))
        r.update({"сырой_ответ": row.raw, "служба": s, "получено": row.fetched_at.strftime("%Y-%m-%d %H:%M:%S"),
                  "из_кэша": True})
        return r
    try:
        r = sickw.lookup(imei, settings.sickw_key, cache_dir=None, service=s, use_cache=False)
    except Exception as e:                                   # noqa: BLE001
        errors[str(s)] = str(e)
        return None
    _в_кэш(db, imei, s, r, row)
    return r


def _только_чёрный_список(r: dict) -> dict:
    """Из ответа запасной службы берём одно — чёрный список.

    Служба 54 отдаёт и свою «Model: iPhone 16 Pro (A3293)»; попади она в слияние, паспорт
    телефона сложился бы из двух источников с разным написанием модели и цвета."""
    поля = {k: v for k, v in (r.get("все_поля") or {}).items()
            if k in sickw.BLK_EXACT or any(t in k.lower() for t in sickw.BLK_SUBS)}
    return dict(r, все_поля=поля)


def _только_описание(r: dict) -> dict:
    """Из ответа службы описания берём одно — строку «Model Description».

    Служба 161 отдаёт ещё «IMEI Number» и «Part Number»; в паспорт им добавить нечего,
    а лишние поля из второго источника только путают слияние."""
    поля = {k: v for k, v in (r.get("все_поля") or {}).items() if k == "Model Description"}
    return dict(r, все_поля=поля)


def _описания_нет(out: dict) -> bool:
    return out.get("объём_гб") is None or not out.get("цвет")


def lookup(db, imei: str, services=None, use_cache=True) -> dict:
    """Паспорт по IMEI из всех основных служб; чёрный список — с запасной, если основные
    его не отдали; объём и цвет — со службы описания, если основные не назвали их.

    12.12.2026: запечатанный iPhone 17 по IMEI с коробки — служба 147 ответила без строки
    описания модели, касса осталась без объёма и цвета, сделка встала. Служба 161 за 2 цента
    отдаёт ровно эту строку («iPhone 17 256GB White»); зовём её только когда она нужна.

    09.12.2026 служба 61 с утра изредка, а с 16:00 всегда отвечала без строки «Blacklist
    Status» (остальной паспорт Apple был на месте). Касса честно писала «проверка неполная»,
    и каждая сделка уходила к оценщику руками. Запасная служба стоит денег за каждый
    запрос, поэтому зовётся только в этом случае и приносит только чёрный список."""
    if not settings.sickw_key:
        raise RuntimeError("ключ Sickw не задан на сервере (PINTEL_SICKW_KEY)")
    if not sickw.luhn_ok(imei):
        raise ValueError(f"IMEI {imei} не проходит контрольную цифру")
    results, errors = [], {}
    основные = [int(s) for s in (services or settings.sickw_services)]
    for s in основные:
        r = _спросить(db, imei, s, use_cache, errors)
        if r is not None:
            results.append(r)
    if not results:
        raise RuntimeError("; ".join(errors.values()) or "Sickw: нет служб")
    out = sickw.merge(results)
    дополнения, отметки = [], {}
    if out.get("в_чёрном_списке") is None:
        for s in settings.sickw_fallback_services:
            if int(s) in основные:
                continue
            r = _спросить(db, imei, int(s), use_cache, errors)
            if r is None:
                continue
            out = sickw.merge(results + дополнения + [_только_чёрный_список(r)])
            отметки["запасная_служба"] = int(s)
            if out.get("в_чёрном_списке") is not None:
                дополнения.append(_только_чёрный_список(r))
                break
    s = int(settings.sickw_description_service or 0)
    if s and s not in основные and _описания_нет(out):
        r = _спросить(db, imei, s, use_cache, errors)
        if r is not None:
            дополнения.append(_только_описание(r))
            out = sickw.merge(results + дополнения)
            отметки["служба_описания"] = s
    out.update(отметки)
    out["ошибки_служб"] = errors
    return out


def balance():
    if not settings.sickw_key:
        raise RuntimeError("ключ Sickw не задан на сервере")
    return sickw.balance(settings.sickw_key)
