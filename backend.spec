# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# 本地 OCR（图片识别兜底）：ocr.py 里是函数内延迟导入，必须显式收集子模块 + 模型/配置数据，
# 否则打包后报 rapidocr_onnxruntime\config.yaml does not exist，OCR 静默失效
_ocr_datas = collect_data_files('rapidocr_onnxruntime')
_ocr_hidden = collect_submodules('rapidocr_onnxruntime')

a = Analysis(
    ['backend/main.py'],
    pathex=[],
    binaries=[],
    # 前端 dist 不再打进 exe：由安装包作为独立资源目录随包发（改前端不用重打 100MB）
    datas=[('backend', 'backend')] + _ocr_datas,
    hiddenimports=['uvicorn', 'fastapi'] + _ocr_hidden,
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
    a.binaries,
    a.datas,
    [],
    name='backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
