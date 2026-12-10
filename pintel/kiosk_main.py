# -*- coding: utf-8 -*-
"""Точка входа для PyInstaller (без относительных импортов)."""
import sys

from pintel_kiosk import updater

# Запущены прежним именем pintel-kiosk.exe (ярлык на точке, сценарий подмены прошлой сборки) —
# передаём работу программе под своим именем и выходим. До всего остального: и до самопроверки.
_код = updater.передать_новому_имени()
if _код is not None:
    sys.exit(_код)

if "--selftest" in sys.argv:
    # Самопроверка собранного exe — до окна и до Qt: всё ли, чем читается телефон, загружается.
    # Её запускает сборка перед релизом (см. pintel_core/selfcheck.py).
    from pintel_core import selfcheck
    i = sys.argv.index("--selftest")
    sys.exit(selfcheck.main(sys.argv[i + 1] if len(sys.argv) > i + 1 else None))

from pintel_kiosk.app import main
sys.exit(main())
