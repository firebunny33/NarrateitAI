# NarrateitAI.spec
# PyInstaller spec file — generated from build command
# Run with: pyinstaller --noconfirm --clean NarrateitAI.spec
#
# Place this file in the same directory as NarrateitAI.py

import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

block_cipher = None

# ============================================================
# collect_all for packages that scatter data/binaries/hooks
# ============================================================
espeakng_loader_datas,   espeakng_loader_binaries,   espeakng_loader_hiddenimports   = collect_all("espeakng_loader")
language_tags_datas,     language_tags_binaries,     language_tags_hiddenimports     = collect_all("language_tags")
kokoro_onnx_datas,       kokoro_onnx_binaries,       kokoro_onnx_hiddenimports       = collect_all("kokoro_onnx")

# ============================================================
# Analysis
# ============================================================
a = Analysis(
    ["NarrateitAI.py"],
    pathex=[],
    binaries=(
        espeakng_loader_binaries +
        language_tags_binaries +
        kokoro_onnx_binaries
    ),
    datas=(
        # ---------- bundled tool directories ----------
        # Syntax: ("source_path", "dest_folder_inside_bundle")
        ("Tesseract-OCR",          "Tesseract-OCR"),
        ("eSpeak-NG",              "eSpeak-NG"),
        ("piper",                  "piper"),

        # ---------- model files ----------
        ("models/voices.bin",      "models"),
        ("models/kokoro.onnx",     "models"),
        ("models/piper",           "models/piper"),

        # ---------- collected package data ----------
        *espeakng_loader_datas,
        *language_tags_datas,
        *kokoro_onnx_datas,
    ),
    hiddenimports=(
        espeakng_loader_hiddenimports +
        language_tags_hiddenimports +
        kokoro_onnx_hiddenimports +
        [
            # tkinter is sometimes missed on some Python installs
            "tkinter",
            "tkinter.ttk",
            "tkinter.messagebox",
            "tkinter.font",

            # sounddevice / audio backend
            "sounddevice",
            "_sounddevice_data",

            # cv2 / numpy
            "cv2",
            "numpy",

            # keyboard hook
            "keyboard",

            # pyautogui deps
            "pyautogui",
            "PIL",
            "PIL.Image",

            # pytesseract
            "pytesseract",

            # kokoro local engine wrapper
            "kokoro_engine",

            # onnxruntime (used by kokoro_onnx)
            "onnxruntime",
            "onnxruntime.capi",
        ]
    ),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Trim unused heavy packages if present in your env
        "matplotlib",
        "pandas",
        "scipy",
        "IPython",
        "notebook",
        "pytest",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# ============================================================
# PYZ — compressed Python bytecode archive
# ============================================================
pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=block_cipher,
)

# ============================================================
# EXE
# ============================================================
exe = EXE(
    pyz,
    a.scripts,
    [],                         # no bootloader extras
    exclude_binaries=True,      # binaries go into COLLECT below
    name="NarrateitAI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,                   # set to False if UPX causes false-positive AV hits
    console=False,              # --windowed: no console window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,           # None = match build machine arch (x86_64 recommended)
    codesign_identity=None,
    entitlements_file=None,
    # ---- Windows-specific metadata ----
    version="version_info.txt", # see companion version_info.txt below (optional but recommended)
    icon="assets/icon.ico",     # update path to your .ico file, or remove this line
)

# ============================================================
# COLLECT — assembles the dist/NarrateitAI folder
# ============================================================
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[
        # These DLLs are known to break when UPX-compressed
        "vcruntime*.dll",
        "msvcp*.dll",
        "libespeak-ng.dll",
        "onnxruntime*.dll",
    ],
    name="NarrateitAI",
)
