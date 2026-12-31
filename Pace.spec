# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('public', 'public'), ('tinyasr/en-ru-uk.tzf.gz', 'tinyasr'), ('tinyasr/silero_vad.onnx.gz', 'tinyasr'), ('tinyasr/tinyasr.h', 'tinyasr'), ('tinyasr/LICENSE', 'tinyasr'), ('assets', 'assets')]
binaries = [('tinyasr/tinyasr.dll', 'tinyasr')]
hiddenimports = ['_cffi_backend', 'websockets', 'segno', 'app.server', 'app.scripts_store', 'pypdf', 'app.models', 'app.tinyasr_engine', 'app.wireless', 'app.network', 'app.keepawake', 'app.paths']
tmp_ret = collect_all('webview')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['C:/Users/freak/Desktop/Tele Promp/Pace/app/main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Pace',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/pace.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Pace',
)
