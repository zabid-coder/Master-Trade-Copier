# -*- mode: python ; coding: utf-8 -*-
import sys

block_cipher = None

a = Analysis(
    ["trade_copier/launcher.py"],
    pathex=["."],
    binaries=[],
    datas=[("web", "web"), ("MTC Logo.png", ".")],
    hiddenimports=[
        "trade_copier",
        "trade_copier.web_server",
        "trade_copier.hub",
        "trade_copier.storage",
        "trade_copier.auth",
        "trade_copier.execution",
        "trade_copier.position_manager",
        "trade_copier.mt5_adapter",
        "trade_copier.telegram_listener",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Master Trade Copier",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Master Trade Copier",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Master Trade Copier.app",
        icon=None,
        bundle_identifier="dev.zabid.mastertradecopier",
        info_plist={
            "CFBundleShortVersionString": "2.0.0",
            "CFBundleVersion": "2.0.0",
            "NSHighResolutionCapable": True,
        },
    )
