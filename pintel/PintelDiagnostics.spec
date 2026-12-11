# -*- mode: python ; coding: utf-8 -*-
# Сборка программы точки: python -m PyInstaller --clean --noconfirm PintelDiagnostics.spec
# Имя программы, exe и папки — PintelDiagnostics (владелец, 10.12.2026). Копии под прежним
# именем pintel-kiosk для точек на старой сборке кладёт сборка (.github/workflows/build-doctor.yml).
import glob
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, collect_all

hidden = ['pymobiledevice3.remote.userspace_tunnel', 'pymobiledevice3.remote.core_device.device_info', 'pmd_pytcp', 'pytun_pmd3', 'pmd_pytcp.stack', 'pmd_pytcp.socket', 'pmd_pytcp.lib.interface_layer', 'pmd_pytcp.lib.io_backend', 
          'pymobiledevice3.services.diagnostics', 'pymobiledevice3.services.syslog', 'pymobiledevice3.services.afc',
          'pymobiledevice3.services.mobile_config', 'google.auth.transport.requests', 'requests', 'rsa',
          'pintel_core.external.gsheet', 'pintel_core.external.ocenka', 'pintel_core.receipt',
          'pintel_core.external.ocenka_tg', 'pintel_core.external.ocenka_media', 'pintel_kiosk.ui_deal',
          'pintel_core.external.rfs', 'pintel_core.analysis.sealed', 'pintel_kiosk.ui_start',
          # Android по кабелю: adb и отчёт (APK приложения, если есть, лежит в pintel_core/assets/android)
          'pintel_core.devicelink.android_adb', 'pintel_core.analysis.android',
          # тест на телефоне клиента: мини-сервер и словарь ответов (страница — в assets)
          'pintel_kiosk.phoneweb', 'pintel_core.phonetest', 'pintel_core.selfcheck', 'pintel_core.colours',
          'pymobiledevice3.services.crash_reports',
          'pymobiledevice3.usbmux', 'pymobiledevice3.lockdown', 'httpx', 'qrcode', 'pintel_kiosk.app']
_pmd_datas, _pmd_bins, _pmd_hidden = collect_all('pmd_pytcp')
_cd_datas, _cd_bins, _cd_hidden = collect_all('pymobiledevice3.remote')
# wintun.dll из pytun_pmd3: без него userspace-туннель CoreDevice не поднимается, а значит
# на iOS 17.4+ не читается MobileGestalt (цвет корпуса, серийники панели и ИК-камеры Face ID).
# Собранный exe искал его по пути _internal/pytun_pmd3/wintun/bin/amd64/wintun.dll и не находил:
# спеки собирали pmd_pytcp, но не сам pytun_pmd3. Найдено на эталоне iPhone 14 Pro (iOS 26.5).
import importlib.util as _ilu
# wintun.dll — драйвер Windows, и спрашивать его у маковской сборки бессмысленно: там
# туннель поднимается средствами самой системы. Но на Windows его отсутствие по-прежнему
# останавливает сборку: молча уехать на точки без части данных по кабелю хуже, чем не собраться.
_tun_datas, _tun_bins, _tun_hidden = collect_all('pytun_pmd3')
_tun_spec = _ilu.find_spec('pytun_pmd3')
_tun_dir = os.path.dirname(_tun_spec.origin) if _tun_spec and _tun_spec.origin else None
if sys.platform == 'win32':
    _wintun = [p for p in glob.glob(os.path.join(_tun_dir or '.', '**', 'wintun.dll'), recursive=True)
               if 'amd64' in p] or glob.glob(os.path.join(_tun_dir or '.', '**', 'wintun.dll'), recursive=True)
    if not _wintun:
        raise SystemExit('нет wintun.dll в pytun_pmd3: туннель CoreDevice не заработает, '
                         'а на iOS 17.4+ пропадёт часть данных по кабелю. Переустановите pymobiledevice3.')
    _tun_datas += [(_wintun[0], os.path.relpath(os.path.dirname(_wintun[0]), os.path.dirname(_tun_dir)))]

datas = collect_data_files('pymobiledevice3') + _pmd_datas + _cd_datas + _tun_datas + [
    ('pintel_core/analysis/models.json', 'pintel_core/analysis'),
    ('pintel_core/assets', 'pintel_core/assets'),        # логотип для чека клиенту
    ('pintel_kiosk/assets', 'pintel_kiosk/assets'),
]
# Метаданные пакетов. Часть библиотек при загрузке спрашивает собственную версию у метаданных
# пакета (pyimg4: importlib.metadata.version). В собранном exe их нет, пока не положишь, — и
# модуль не грузится. Так сборка doctor-85 осталась без чтения отчётов о сбоях (panic full):
# pymobiledevice3 11.54 стал тянуть pyimg4. Кладём метаданные самой библиотеки и всего, от
# чего она зависит; что не найдётся — не беда, такой пакет в этой версии просто не нужен.
from PyInstaller.utils.hooks import copy_metadata
try:
    datas += copy_metadata('pymobiledevice3', recursive=True)
except Exception as _e:                                          # noqa: BLE001
    print('метаданные целиком не собрались (%s) — кладу по списку' % _e)
    for _пакет in ('pymobiledevice3', 'pyimg4', 'pyimg3', 'ipsw_parser', 'developer_disk_image',
                   'pygnuutils', 'opack2', 'plumbum', 'construct', 'qh3', 'pmd_pytcp', 'pytun_pmd3'):
        try:
            datas += copy_metadata(_пакет)
        except Exception:                                        # noqa: BLE001
            pass
excludes = ['tkinter', 'matplotlib', 'av', 'jedi', 'IPython', 'parso', 'numpy', 'PIL', 'pillow', 'pandas', 'scipy',
            # сделку создаёт бот Оценки, в её базу с точки хода нет — драйвер базы не нужен
            'sqlalchemy', 'psycopg', 'psycopg2',
            'aiohttp', 'fastapi', 'uvicorn', 'starlette', 'alembic', 'pintel_server',
            'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick', 'PySide6.QtQml',
            'PySide6.QtQuick', 'PySide6.QtQuickWidgets', 'PySide6.QtQuickControls2', 'PySide6.Qt3DCore',
            'PySide6.Qt3DRender', 'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets', 'PySide6.QtPdf',
            'PySide6.QtPdfWidgets', 'PySide6.QtCharts', 'PySide6.QtDataVisualization', 'PySide6.QtSql',
            'PySide6.QtTest', 'PySide6.QtBluetooth', 'PySide6.QtNfc', 'PySide6.QtPositioning', 'PySide6.QtLocation',
            'PySide6.QtRemoteObjects', 'PySide6.QtScxml', 'PySide6.QtSensors', 'PySide6.QtSerialPort',
            'PySide6.QtWebSockets', 'PySide6.QtWebChannel', 'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtOpenGL',
            'PySide6.QtOpenGLWidgets', 'PySide6.QtPrintSupport', 'PySide6.QtSvgWidgets', 'PySide6.QtTextToSpeech',
            'PySide6.QtUiTools', 'PySide6.QtXml', 'PySide6.QtNetworkAuth', 'PySide6.QtHttpServer', 'PySide6.QtSpatialAudio',
            'PySide6.QtStateMachine', 'PySide6.QtGraphs', 'PySide6.QtAsyncio', 'PySide6.QtConcurrent']

a = Analysis(['kiosk_main.py'], pathex=['.'], binaries=_pmd_bins + _cd_bins + _tun_bins, datas=datas, hiddenimports=hidden + _pmd_hidden + _cd_hidden + _tun_hidden, hookspath=[],
             runtime_hooks=[], excludes=excludes, noarchive=False)
# хук PySide6 тащит весь Qt — выкидываем тяжёлые модули по имени файла
heavy = ('WebEngine', 'Qml', 'Quick', 'Multimedia', 'Pdf', 'Charts', 'DataVisualization', '3D', 'Designer', 'Help',
         'Location', 'Positioning', 'Sensors', 'SerialPort', 'Bluetooth', 'Nfc', 'RemoteObjects', 'Scxml', 'Sql',
         'Test', 'WebSockets', 'WebChannel', 'VirtualKeyboard', 'TextToSpeech', 'Graphs', 'HttpServer', 'opengl32sw',
         'd3dcompiler', 'ffmpeg', 'avcodec', 'avformat', 'avutil', 'swresample', 'swscale', 'translations')
a.binaries = [b for b in a.binaries if not any(h.lower() in b[0].lower() for h in heavy)]
a.datas = [d for d in a.datas if not any(h.lower() in d[0].lower() for h in heavy)]
# Значок: мак не умеет .ico и без .icns ставит программе серую заглушку. Второй файл со
# значком в репозитории разъехался бы с первым, поэтому .icns собирается из того же .ico.
if sys.platform == 'darwin':
    _значок = os.path.abspath('pintel_kiosk/assets/icon.icns')
    if not os.path.exists(_значок):
        import subprocess as _sp
        _sp.check_call([sys.executable, 'tools/mac_icon.py', 'pintel_kiosk/assets/icon.ico', _значок])
else:
    _значок = 'pintel_kiosk/assets/icon.ico'

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='PintelDiagnostics', debug=False, bootloader_ignore_signals=False,
          strip=False, upx=False, console=False, icon=_значок)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='PintelDiagnostics')
# На маке программа — это .app, иначе её не запустить двойным щелчком и не положить в Dock.
# Обновление подменяет именно его целиком (pintel_kiosk/updater.папка_программы).
if sys.platform == 'darwin':
    # bundle_identifier прежний: к нему привязаны разрешения мака (локальная сеть для теста на
    # телефоне клиента); сменить его — мак спросит их заново на каждой точке.
    app = BUNDLE(coll, name='PintelDiagnostics.app', icon=_значок, bundle_identifier='kz.pintel.kiosk',
                 info_plist={
                     'CFBundleName': 'Pintel Diagnostics',
                     'CFBundleDisplayName': 'Pintel Diagnostics',
                     'CFBundleShortVersionString': '2.0',
                     'NSHighResolutionCapable': True,
                     # Касса просит у сети только наш сервер и GitHub, но без этого мак
                     # запрещает ей локальную сеть молча — а по ней идёт тест на телефоне клиента.
                     'NSLocalNetworkUsageDescription': 'Тест на телефоне клиента открывается по локальной сети.',
                     'LSApplicationCategoryType': 'public.app-category.business',
                 })
