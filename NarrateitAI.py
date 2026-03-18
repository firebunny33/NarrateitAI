# NarrateitAI (Kokoro ONNX + Piper Turbo selectable) — FULL SCRIPT
# ✅ Mouse-only capture flow
# ✅ Fast-first OCR production strategy with narrow rescue path
# ✅ Strong OCR cleanup, candidate scoring, glued-text fallback
# ✅ Kokoro chunking reduced to avoid phoneme-length truncation warnings
# ✅ Tip: for best selection stability in games, use Windowed/Borderless mode

import os
import sys
import io
import re
import time
import queue
import threading
import subprocess
import tempfile
import wave
import errno
import atexit
import traceback
from pathlib import Path
from collections import deque
from dataclasses import dataclass

import numpy as np

# ============================================================
# Version
# ============================================================
VERSION = "1.0.0"
APP_NAME = "NarrateitAI"

# ============================================================
# App data directory (%APPDATA%\NarrateitAI on Windows)
# Keeps logs, lock files etc. out of the exe/Program Files dir
# which may be write-protected under standard UAC permissions.
# ============================================================
def get_appdata_dir() -> str:
    base = os.environ.get("APPDATA", os.path.expanduser("~"))
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path

APPDATA_DIR = get_appdata_dir()

# Debug logging — set to True only when diagnosing issues.
# When False, verbose launch/OCR logs are suppressed.
# Crash logging always remains active regardless of this flag.
DEBUG_LOGGING = False

# ============================================================
# ENV: Phonemizer / eSpeak (EXE-safe)
# ============================================================
os.environ["PHONEMIZER_BACKEND"] = "espeak"
os.environ["SPACY_WARNING_IGNORE"] = "1"

_base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
_espeak_dir = _base_dir / "eSpeak-NG"
_espeak_dll = _espeak_dir / "libespeak-ng.dll"
_espeak_data = _espeak_dir / "espeak-ng-data"

if _espeak_dll.exists():
    os.environ["PHONEMIZER_ESPEAK_LIBRARY"] = str(_espeak_dll)
if _espeak_data.exists():
    os.environ["ESPEAK_DATA_PATH"] = str(_espeak_data)

# ============================================================
# PyInstaller --windowed stdout/stderr buffer fix
# ============================================================
class FakeStdout(io.TextIOBase):
    def __init__(self):
        self._buffer = io.BytesIO()

    def write(self, s):
        return len(s) if isinstance(s, str) else 0

    def flush(self):
        pass

    @property
    def buffer(self):
        return self._buffer


def ensure_text_io():
    if sys.stdout is None or not hasattr(sys.stdout, "buffer"):
        sys.stdout = FakeStdout()
    if sys.stderr is None or not hasattr(sys.stderr, "buffer"):
        sys.stderr = FakeStdout()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    os.environ["PYTHONIOENCODING"] = "utf-8"
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")


ensure_text_io()
sys.path.insert(0, os.path.abspath("."))

# ============================================================
# Single-instance lock (PID-based, stale-safe)
# ============================================================
def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False

    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            OpenProcess = kernel32.OpenProcess
            OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            OpenProcess.restype = wintypes.HANDLE

            CloseHandle = kernel32.CloseHandle
            CloseHandle.argtypes = [wintypes.HANDLE]
            CloseHandle.restype = wintypes.BOOL

            h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            CloseHandle(h)
            return True
        except Exception:
            try:
                os.kill(pid, 0)
                return True
            except Exception:
                return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except Exception:
            return False


def acquire_lock_pid(lock_path: str) -> bool:
    pid = os.getpid()
    payload = f"{pid}\n{int(time.time())}\n"

    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8", errors="ignore") as f:
            f.write(payload)
        return True
    except OSError as e:
        if e.errno != errno.EEXIST:
            raise

    existing_pid = None
    try:
        with open(lock_path, "r", encoding="utf-8", errors="ignore") as f:
            first = (f.readline() or "").strip()
            existing_pid = int(first) if first.isdigit() else None
    except Exception:
        existing_pid = None

    if existing_pid is not None and _pid_is_running(existing_pid):
        return False

    try:
        os.remove(lock_path)
    except Exception:
        return False

    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8", errors="ignore") as f:
            f.write(payload)
        return True
    except OSError as e:
        if e.errno == errno.EEXIST:
            return False
        raise


lock_file = os.path.join(APPDATA_DIR, "app.lock")

if not acquire_lock_pid(lock_file):
    print("Another instance is already running.")
    sys.exit(0)


def _cleanup_lock():
    try:
        os.remove(lock_file)
    except Exception:
        pass


atexit.register(_cleanup_lock)

# ============================================================
# Logging
# ============================================================
LOG_PATH = os.path.join(APPDATA_DIR, "launch_log.txt")
OCR_LOG_PATH = os.path.join(APPDATA_DIR, "ocr_extract_log.txt")

with open(LOG_PATH, "w", encoding="utf-8", errors="ignore") as f:
    f.write(f"\n--- Launch {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
with open(OCR_LOG_PATH, "w", encoding="utf-8", errors="ignore") as f:
    f.write(f"\n--- OCR Log {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")


def install_crash_logger(filename="crash_log.txt"):
    path = os.path.join(APPDATA_DIR, filename)

    def write(title, exc_type, exc, tb):
        try:
            with open(path, "a", encoding="utf-8", errors="ignore") as f:
                f.write("\n" + "=" * 70 + "\n")
                f.write(f"{title}  {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"frozen={getattr(sys, 'frozen', False)}\n")
                f.write(f"exe={sys.executable}\n")
                f.write(f"cwd={os.getcwd()}\n")
                f.write("".join(traceback.format_exception(exc_type, exc, tb)))
        except Exception:
            pass

    def excepthook(exc_type, exc, tb):
        write("UNCAUGHT_EXCEPTION", exc_type, exc, tb)

    sys.excepthook = excepthook

    if hasattr(threading, "excepthook"):
        def thread_hook(args):
            write(
                f"THREAD_EXCEPTION ({getattr(args.thread, 'name', '?')})",
                args.exc_type,
                args.exc_value,
                args.exc_traceback
            )
        threading.excepthook = thread_hook


install_crash_logger()


def log(msg: str):
    if not DEBUG_LOGGING:
        return
    try:
        clean_msg = re.sub(r"[^\x00-\x7F]+", " ", str(msg))
        with open(LOG_PATH, "a", encoding="utf-8", errors="ignore") as f:
            f.write(clean_msg + "\n")
    except Exception:
        pass


def ocrlog(msg: str):
    try:
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        clean_msg = re.sub(r"[^\x00-\x7F]+", " ", str(msg))
        with open(OCR_LOG_PATH, "a", encoding="utf-8", errors="ignore") as f:
            f.write(f"[{ts}] {clean_msg}\n")
    except Exception:
        pass

# ============================================================
# Imports (after stdout/log init)
# ============================================================
import tkinter as tk
from tkinter import messagebox
from tkinter import ttk
from tkinter import font as tkfont

import pyautogui
import pytesseract
import cv2
import sounddevice as sd
import keyboard

from kokoro_engine import get_engine, health_check

# ============================================================
# Piper Turbo Engine
# ============================================================
class PiperTurboEngine:
    def __init__(self, exe_path: Path, model_path: Path):
        self.exe_path = Path(exe_path)
        self.model_path = Path(model_path)

        if not self.exe_path.exists():
            raise FileNotFoundError(f"Piper exe not found: {self.exe_path}")
        if not self.model_path.exists():
            raise FileNotFoundError(f"Piper model not found: {self.model_path}")

        self.config_path = self.model_path.with_suffix(self.model_path.suffix + ".json")
        if not self.config_path.exists():
            raise FileNotFoundError(f"Piper config not found: {self.config_path}")

    def tts(self, text: str, speed: float = 1.0):
        text = (text or "").strip()
        if not text:
            return np.asarray([], dtype=np.float32), 22050

        length_scale = max(0.6, min(1.4, 1.0 / max(0.01, float(speed))))

        fd, wav_path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)

        try:
            cmd = [
                str(self.exe_path),
                "--model", str(self.model_path),
                "--output_file", wav_path,
                "--length_scale", f"{length_scale:.3f}",
            ]

            proc = subprocess.run(cmd, input=text, text=True, capture_output=True)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Piper failed (code {proc.returncode}). "
                    f"stderr={proc.stderr.strip()[:500]}"
                )

            with wave.open(wav_path, "rb") as wf:
                sr = wf.getframerate()
                n = wf.getnframes()
                sampwidth = wf.getsampwidth()
                nch = wf.getnchannels()
                raw = wf.readframes(n)

            if sampwidth == 2:
                audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            elif sampwidth == 4:
                audio = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
            else:
                audio = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
                audio = (audio - 128.0) / 128.0

            if nch > 1:
                audio = audio.reshape(-1, nch).mean(axis=1)

            return audio, sr

        finally:
            try:
                os.remove(wav_path)
            except Exception:
                pass

# ============================================================
# Text normalization + OCR cleanup
# ============================================================
def normalize_for_tts(s: str) -> str:
    s = str(s)
    s = (s.replace("’", "'").replace("‘", "'")
           .replace("“", '"').replace("”", '"')
           .replace("–", "-").replace("—", "-"))
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    s = re.sub(r"[^\x00-\x7F]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def fix_common_ocr_lt_for_It(text: str) -> str:
    t = str(text)
    t = re.sub(r"(?i)\bL\s+t\b", "Lt", t)
    t = re.sub(r"(?i)^\s*Lt\b", "It", t)
    t = re.sub(r'(?i)(^|[.:;!?]["\']?\s+)Lt\b', r"\1It", t)
    return t


def fix_common_ocr_Lf_for_If(text: str) -> str:
    return re.sub(r'(?i)(^|[.:;!?]["\']?\s+)Lf\b', r"\1If", str(text))


def fix_common_ocr_its_apostrophe(text: str) -> str:
    t = str(text)
    t = re.sub(r"(?i)\bIt\s+s\b", "It's", t)
    return t


def fix_common_ocr_pronoun_I(text: str) -> str:
    t = str(text)
    verbs = (
        r"(?:am|was|were|be|been|being|will|would|should|could|can|do|did|does|"
        r"have|has|had|think|thought|know|knew|mean|meant|want|wanted|need|needed|"
        r"feel|felt|hope|hoped|see|saw|say|said|go|went|come|came|help)"
    )
    t = re.sub(
        rf'(?i)(^|[\s,;:!?("“”\'\[\]])(?:l|L|Il|lI|ll)\b(?=\s+(?:{verbs}\b|[a-z]+ed\b|[a-z]+ing\b))',
        r"\1I",
        t
    )
    return t


def fix_common_ocr_I_confusions(text: str) -> str:
    t = str(text)
    t = re.sub(r"(?i)\bIhere\b", "There", t)
    t = re.sub(r"(?i)\bIhree\b", "Three", t)
    t = re.sub(r"(?i)\bIhis\b", "This", t)
    t = re.sub(r"(?i)\bIhe\b", "The", t)
    return t


COMMON_SHORT_WORDS = {
    "a", "i", "an", "am", "is", "it", "if", "in", "on", "of", "to",
    "as", "at", "we", "he", "me", "my", "no", "so", "or", "by", "up"
}


def fix_single_letter_L_as_I(text: str) -> str:
    t = str(text)

    t = re.sub(
        r'(?im)(^|[.!?]["\']?\s+)\s*\b[lL]\b(?=\s+[A-Za-z])',
        r'\1I',
        t
    )

    t = re.sub(
        r'(?i)\b[lL]\b(?=\s+(?:'
        r'help|see|say|think|thought|know|knew|mean|meant|want|wanted|need|needed|'
        r'feel|felt|hope|hoped|wish|wonder|bet|'
        r'am|was|were|have|has|had|will|would|should|could|can|do|did|does'
        r')\b)',
        "I",
        t
    )

    return t


def fix_digit_one_as_I(text: str) -> str:
    t = str(text)

    t = re.sub(
        r'(?im)(^|[.!?]["\']?\s+)\s*1\b(?=\s+[A-Za-z])',
        r'\1I',
        t
    )

    t = re.sub(
        r'(?i)\b1\b(?=\s+(?:'
        r'am|was|were|have|has|had|will|would|should|could|can|do|did|does|'
        r'see|saw|know|knew|think|thought|mean|meant|want|wanted|need|needed|'
        r'feel|felt|hope|hoped|wish|wonder|bet|say|said|go|went|come|came|help|'
        r'[a-z]+ed|[a-z]+ing'
        r')\b)',
        "I",
        t
    )

    return t


def remove_gibberish_bursts(text: str) -> str:
    s = str(text)
    tokens = s.split()

    def is_gib(tok: str) -> bool:
        w = re.sub(r"[^A-Za-z]", "", tok)
        if 1 <= len(w) <= 2:
            return w.lower() not in COMMON_SHORT_WORDS
        if len(w) < 3:
            return False
        vowels = sum(ch in "aeiouAEIOU" for ch in w)
        ratio = vowels / float(len(w))
        return ratio < 0.25 or bool(re.search(r"(.)\1\1", w))

    out = []
    i = 0
    while i < len(tokens):
        dropped = False
        for j in range(i + 4, min(len(tokens), i + 12) + 1):
            window = tokens[i:j]
            gib = sum(is_gib(x) for x in window)
            if gib >= max(3, int(0.75 * len(window))):
                i = j
                dropped = True
                break
        if dropped:
            continue
        out.append(tokens[i])
        i += 1

    return " ".join(out)


def fix_common_glued_words(text: str) -> str:
    s = str(text)
    s = re.sub(r"(?i)\bwitha\b", "with a", s)
    s = re.sub(r"(?i)\bhavea\b", "have a", s)
    s = re.sub(r"(?i)\bleadtoa\b", "lead to a", s)
    s = re.sub(r"(?i)\bbea\b", "be a", s)
    s = re.sub(r"(?i)\btoa\b", "to a", s)
    s = re.sub(r"(?i)\bina\b", "in a", s)
    s = re.sub(r"(?i)\bona\b", "on a", s)
    s = re.sub(r"(?i)\bofa\b", "of a", s)
    s = re.sub(r"(?i)\bintoa\b", "into a", s)
    s = re.sub(r"(?i)\bfroma\b", "from a", s)
    s = re.sub(r"(?i)\bthata\b", "that a", s)
    return s


def final_micro_fixes(t: str) -> str:
    s = str(t)

    s = re.sub(r"(?i)\bI\s*'\s*I\b", "I'll", s)
    s = re.sub(r"(?i)\bso\s*l\s+can\b", "so I can", s)
    s = re.sub(r"(?i)(^|[.!?]\s+)Lmean\b", r"\1I mean", s)

    s = re.sub(r"(?i)\bYou\s*'\s*[Il]\b", "You'll", s)
    s = re.sub(r"(?i)\bI\s*'\s*[Il]\b", "I'll", s)
    s = re.sub(r"(?i)\bWe\s*'\s*[Il]\b", "We'll", s)
    s = re.sub(r"(?i)\bhe\s+s\b", "he's", s)
    s = re.sub(r"(?i)\bshe\s+s\b", "she's", s)
    s = re.sub(r"(?i)\bit\s+s\b", "it's", s)
    s = re.sub(r"(?i)\bthat\s+s\b", "that's", s)
    s = re.sub(r"(?i)\bthere\s+s\b", "there's", s)
    s = re.sub(r"(?i)\bwhat\s+s\b", "what's", s)

    s = re.sub(r"(?i)\bdont\b", "don't", s)
    s = re.sub(r"(?i)\bcant\b", "can't", s)
    s = re.sub(r"(?i)\bwont\b", "won't", s)
    s = re.sub(r"(?i)\bim\b", "I'm", s)

    s = s.replace("~", " ")
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def strip_trailing_ocr_garbage(text: str) -> str:
    t = str(text).rstrip()
    if not t:
        return t

    if re.search(r'[.!?]["\']?\s*$', t):
        return t

    m = re.search(r'^(.*[.!?]["\']?)\s+(.+)$', t, flags=re.DOTALL)
    if not m:
        return t

    head, tail = m.group(1).rstrip(), m.group(2).strip()
    if not tail:
        return t

    if len(tail) <= 45:
        if re.match(
            r'^(And|But|Or|So|Then|Now|Yet|If|When|While|Because|Although|Just|'
            r'After|Before|Until|Once|'
            r'She|He|It|I|We|You|They|There|This|That|The)\b',
            tail
        ):
            return t

    garbage = len(re.findall(r"[^A-Za-z0-9\s\.\,\!\?\:\;\'\"\-\(\)]", tail))
    gar_ratio = garbage / float(max(1, len(tail)))
    letters = sum(ch.isalpha() for ch in tail)
    alpha_ratio = letters / float(max(1, len(tail)))
    punct_soup = bool(re.search(r"([,;:!?\"'\-\(\)\[\]\{\}])\1\1+", tail))

    if punct_soup or gar_ratio > 0.20 or alpha_ratio < 0.55 or letters < 6:
        return head

    return t


def fix_common_font_confusions(text: str) -> str:
    text = re.sub(r'(^|[.!?]\s+)\bl\b(?=\s)', r'\1I', text)
    text = re.sub(r"\bl\s*m\b", "I'm", text)
    text = re.sub(r"\bl['’]m\b", "I'm", text)
    text = re.sub(r'(^|[.!?]\s+)\bLf\b', r'\1If', text)
    text = re.sub(r'\blll\b', "I'll", text)
    return text


def ocr_cleanup(text: str) -> str:
    t = str(text)
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", t)
    t = t.replace("\t", " ").replace("\\", " ")
    t = re.sub(r"[@$^`]+", " ", t)
    t = re.sub(r"[\[\]\{\}\|¦~]", " ", t)

    t = fix_single_letter_L_as_I(t)
    t = fix_digit_one_as_I(t)
    t = fix_common_ocr_lt_for_It(t)
    t = fix_common_ocr_its_apostrophe(t)
    t = fix_common_ocr_Lf_for_If(t)
    t = fix_common_ocr_pronoun_I(t)
    t = fix_common_ocr_I_confusions(t)
    t = fix_common_font_confusions(t)

    t = remove_gibberish_bursts(t)
    t = fix_common_glued_words(t)
    t = re.sub(r"\s+", " ", t).strip()
    t = final_micro_fixes(t)
    t = strip_trailing_ocr_garbage(t)

    return t.strip()

# ============================================================
# Chunking
# ============================================================
def sentence_chunks(text: str, max_len: int = 260):
    text = re.sub(r"\s+", " ", str(text)).strip()
    if not text:
        return []
    sentences = re.split(r"(?<=[.!?])\s+", text)
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences:
        return [text]
    chunks, buf = [], ""
    for s in sentences:
        if len(buf) + len(s) + 1 <= max_len:
            buf = (buf + " " + s).strip()
        else:
            if buf:
                chunks.append(buf)
            buf = s
    if buf:
        chunks.append(buf)
    return chunks


def hard_wrap(text: str, max_len: int):
    text = re.sub(r"\s+", " ", str(text)).strip()
    if len(text) <= max_len:
        return [text] if text else []
    out = []
    i = 0
    while i < len(text):
        j = min(len(text), i + max_len)
        cut = text.rfind(" ", i, j)
        if cut == -1 or cut < i + int(max_len * 0.6):
            cut = j
        out.append(text[i:cut].strip())
        i = cut
    return [x for x in out if x]


def micro_first_then_rest(text: str, first_max_chars: int = 55, rest_max_chars: int = 180):
    text = re.sub(r"\s+", " ", str(text)).strip()
    if not text:
        return []

    sents = re.split(r"(?<=[.!?])\s+", text)
    sents = [s.strip() for s in sents if s.strip()]
    if not sents:
        return hard_wrap(text, first_max_chars)

    first = sents[0]
    rest = " ".join(sents[1:]).strip()

    if len(first) > first_max_chars:
        first_part = first[:first_max_chars].rsplit(" ", 1)[0].strip() or first[:first_max_chars]
        leftover = first[len(first_part):].strip()
        rest = (leftover + " " + rest).strip() if leftover else rest
        first = first_part

    chunks = [first]

    if rest:
        base = sentence_chunks(rest, max_len=rest_max_chars)
        final = []
        for b in base:
            final.extend(hard_wrap(b, max_len=rest_max_chars))
        chunks.extend(final)

    return [c for c in chunks if c]


def chunks_for_engine(full_text: str, engine_choice: str):
    if engine_choice == "Natural":
        return micro_first_then_rest(full_text, first_max_chars=55, rest_max_chars=180)
    else:
        base = sentence_chunks(full_text, max_len=260)
        final = []
        for b in base:
            final.extend(hard_wrap(b, max_len=260))
        return final

# ============================================================
# Chunk batching
# ============================================================
BATCH_MIN_CHARS = 90
BATCH_MAX_CHARS_NAT = 220
BATCH_MAX_CHARS_TUR = 260


def batch_small_chunks(chunks, engine_choice):
    if not chunks:
        return []

    max_chars = BATCH_MAX_CHARS_TUR if engine_choice == ENGINE_PIPER else BATCH_MAX_CHARS_NAT

    out = []
    buf = ""

    for c in chunks:
        c = (c or "").strip()
        if not c:
            continue

        if not buf:
            buf = c
            continue

        if len(buf) + 1 + len(c) <= max_chars:
            buf = buf + " " + c
        else:
            out.append(buf)
            buf = c

    if buf:
        out.append(buf)

    glued = []
    for c in out:
        if not glued:
            glued.append(c)
            continue
        if len(glued[-1]) < BATCH_MIN_CHARS and len(glued[-1]) + 1 + len(c) <= max_chars:
            glued[-1] = glued[-1] + " " + c
        else:
            glued.append(c)

    return glued

# ============================================================
# OCR chooser (Tesseract) — production strategy
# ============================================================
TESS_CHAR_BLACKLIST = "[]{}|¦~"

OCR_FAST_ONLY = True
FAST_ACCEPT_SCORE = 70.0
RESCUE_TRIGGER_SCORE = 55.0
TRIM_TRIGGER_SCORE = 40.0

OCR_MIN_WORDS = 3
OCR_MIN_ALPHA_RATIO = 0.60
OCR_MIN_SPACE_RATIO = 0.08
OCR_MAX_GARBAGE_RATIO = 0.20


def _alpha_ratio(s: str) -> float:
    s = (s or "")
    letters = sum(ch.isalpha() for ch in s)
    return letters / float(max(1, len(s)))


def _space_ratio(s: str) -> float:
    s = (s or "")
    return s.count(" ") / float(max(1, len(s)))


def _garbage_ratio(s: str) -> float:
    s = (s or "")
    garbage = len(re.findall(r"[^A-Za-z0-9\s\.\,\!\?\:\;\'\"\-\(\)]", s))
    return garbage / float(max(1, len(s)))


def candidate_is_plausible(s: str) -> bool:
    s = (s or "").strip()
    if not s:
        return False

    words = re.findall(r"[A-Za-z']+", s)
    if len(words) < OCR_MIN_WORDS:
        return False
    if _alpha_ratio(s) < OCR_MIN_ALPHA_RATIO:
        return False
    if _space_ratio(s) < OCR_MIN_SPACE_RATIO:
        return False
    if _garbage_ratio(s) > OCR_MAX_GARBAGE_RATIO:
        return False

    return True


def _real_word_count(s: str) -> int:
    return len(re.findall(r"[A-Za-z]{2,}", s or ""))


def _has_unmatched_quotes(s: str) -> bool:
    s = s or ""
    return (s.count('"') % 2) == 1


def _tokenize_words(s: str):
    return re.findall(r"[A-Za-z']+|[0-9]+", (s or "").strip())


def _is_mostly_punct_or_symbols(s: str) -> bool:
    s = (s or "").strip()
    if not s:
        return True
    keep = re.findall(r"[A-Za-z0-9]", s)
    return (len(keep) / float(max(1, len(s)))) < 0.35


def _has_punct_soup(s: str) -> bool:
    return bool(re.search(r"([,;:!?\"'\-\(\)\[\]\{\}])\1\1+", s or ""))


def _short_weird_word_count(s: str) -> int:
    toks = _tokenize_words(s)
    c = 0
    for w in toks:
        ww = re.sub(r"[^A-Za-z]", "", w)
        if 1 <= len(ww) <= 2 and ww.lower() not in COMMON_SHORT_WORDS:
            c += 1
    return c


def _no_vowel_long_word_count(s: str) -> int:
    toks = _tokenize_words(s)
    long_words = [w for w in toks if w.isalpha() and len(w) >= 8]
    return sum(1 for w in long_words if not re.search(r"[aeiouAEIOU]", w))


def _looks_like_broken_tokenization(s: str) -> bool:
    s = (s or "").strip()
    if not s:
        return True

    if re.search(r"\b[A-Za-z]+'[Il]\b", s):   # We'I / I'l
        return True

    if re.search(r"\b[aA]\s+[A-Z]{2,}\b", s):  # a OSS
        return True

    if re.search(r"[a-z][A-Z][a-z]", s):       # camel glitch
        return True

    # explicit split-junk patterns only
    if re.search(r"\bf\s+[A-Za-z]{4,}\b", s):
        return True

    return False


def _looks_truncated_or_dangling(s: str) -> bool:
    s = (s or "").strip()
    if not s:
        return True

    if _has_unmatched_quotes(s):
        return True

    if len(s) <= 18 and not re.search(r'[.!?]["\']?$', s):
        if _real_word_count(s) <= 2:
            return True

    if re.search(r"\b(and|or|but|so|then|because|if|when|while|the|a|an|to|of|in|on|at|for|with)$", s, re.I):
        return True

    return False


def should_rescue_ocr(text: str, score: float) -> bool:
    s = (text or "").strip()
    if not s:
        return True

    if score < RESCUE_TRIGGER_SCORE:
        return True

    if not candidate_is_plausible(s):
        return True

    if _real_word_count(s) < 2 and len(s) > 6:
        return True

    if _looks_like_broken_tokenization(s):
        return True

    if _looks_truncated_or_dangling(s):
        return True

    return False


def score_text(t: str) -> float:
    t = (t or "").strip()
    if not t:
        return -1e9

    if len(t) < 10:
        return -1e9
    if _is_mostly_punct_or_symbols(t):
        return -1e9
    if _has_punct_soup(t):
        return -1e9

    letters = sum(ch.isalpha() for ch in t)
    if letters < 8:
        return -1e9

    toks = _tokenize_words(t)

    if 2 <= len(toks) <= 6:
        letters = sum(ch.isalpha() for ch in t)
        nonspace = sum(not ch.isspace() for ch in t)
        alpha_ratio = letters / float(max(1, nonspace))
        weird = len(re.findall(r"[^A-Za-z0-9\s\.\,\!\?\:\;\'\"\-\(\)]", t))
        if letters >= 6 and alpha_ratio >= 0.65 and weird <= 1:
            return 150.0

    if len(toks) < 2:
        return -1e9

    word_like = re.findall(r"[A-Za-z]{2,}", t)
    word_count = len(word_like)
    token_count = max(1, len(re.findall(r"\S+", t)))
    word_ratio = word_count / float(token_count)

    weird_chars = len(re.findall(r"[^A-Za-z0-9\s\.\,\!\?\:\;\'\"\-\(\)]", t))
    caps_tokens = len(re.findall(r"\b[A-Z]{3,}\b", t))
    isolated_digits = len(re.findall(r"\b\d\b", t))
    short_weird = _short_weird_word_count(t)
    novowel_long = _no_vowel_long_word_count(t)

    score = 0.0
    score += letters * 1.0
    score += word_count * 9.0
    score += t.count(" ") * 0.6

    score -= weird_chars * 25.0
    score -= caps_tokens * 12.0
    score -= isolated_digits * 10.0
    score -= short_weird * 18.0
    score -= novowel_long * 20.0

    if word_ratio < 0.50:
        score -= 160.0
    if word_ratio < 0.35:
        score -= 340.0

    return score


def quality_score(t: str) -> float:
    t = (t or "").strip()
    if not t:
        return -1e9

    t = " ".join(t.split())

    length = len(t)
    letters = sum(ch.isalpha() for ch in t)
    spaces = t.count(" ")
    toks = _tokenize_words(t)

    if 1 <= len(toks) <= 4:
        weird_chars = len(re.findall(r"[^A-Za-z0-9\s\.\,\!\?\:\;\'\"\-\(\)]", t))
        alpha_ratio = letters / float(max(1, length))
        if letters >= 3 and alpha_ratio >= 0.45 and weird_chars <= 1:
            short_bonus = 80.0
            if re.search(r'[.!?]["\']?$', t):
                short_bonus += 20.0
            return short_bonus

    if letters < 6:
        return -1e9
    if length < 10:
        return -1e9

    glued_pen = 0.0
    if length >= 18 and spaces == 0:
        glued_pen += 220.0
    if length >= 40 and (spaces / float(length)) < 0.03:
        glued_pen += 140.0

    weird_chars = len(re.findall(r"[^A-Za-z0-9\s\.\,\!\?\:\;\'\"\-\(\)]", t))
    weird_pen = weird_chars * 35.0

    punct_soup_pen = 0.0
    if re.search(r"([,;:!?\"'\-\(\)\[\]\{\}])\1\1+", t):
        punct_soup_pen += 260.0

    camel_pen = 0.0
    if re.search(r"[a-z][A-Z]", t):
        camel_pen += 140.0

    end_punct_bonus = 35.0 if re.search(r'[.!?]["\']?$', t) else 0.0
    word_bonus = min(220.0, spaces * 12.0)

    score = 0.0
    score += letters * 2.0
    score += word_bonus
    score += end_punct_bonus

    score -= glued_pen
    score -= weird_pen
    score -= punct_soup_pen
    score -= camel_pen

    return score


def should_speak_text(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        ocrlog("[SPEAK_GATE] reject: empty")
        return False

    if _is_mostly_punct_or_symbols(s):
        ocrlog("[SPEAK_GATE] reject: mostly_punct")
        return False

    if _has_punct_soup(s):
        ocrlog("[SPEAK_GATE] reject: punct_soup")
        return False

    gar = _garbage_ratio(s)
    if gar > 0.18:
        ocrlog(f"[SPEAK_GATE] reject: garbage_ratio={gar:.3f}")
        return False

    real_words = _real_word_count(s)
    q = quality_score(s)

    if real_words <= 1:
        toks = _tokenize_words(s)
        if len(toks) <= 2 and len(s) <= 12 and re.search(r'[.!?]["\']?$', s):
            ocrlog(f"[SPEAK_GATE] allow: short_clean q={q:.2f}")
            return True
        ocrlog(f"[SPEAK_GATE] reject: too_few_words q={q:.2f}")
        return False

    if q >= 180 and real_words >= 6 and gar <= 0.05:
        ocrlog(f"[SPEAK_GATE] allow: strong_text q={q:.2f} words={real_words}")
        return True

    if len(s) >= 24 and _space_ratio(s) < 0.05:
        ocrlog("[SPEAK_GATE] reject: low_space_ratio")
        return False

    if q < 180 and _looks_like_broken_tokenization(s):
        ocrlog(f"[SPEAK_GATE] reject: broken_tokenization q={q:.2f}")
        return False

    if q < 0:
        ocrlog(f"[SPEAK_GATE] reject: negative_quality q={q:.2f}")
        return False

    ocrlog(f"[SPEAK_GATE] allow: fallback q={q:.2f} words={real_words}")
    return True


@dataclass
class Candidate:
    tag: str
    text: str
    score: float


def choose_best_candidate(cands):
    if not cands:
        return None

    def is_obvious_junk(s: str) -> bool:
        s = (s or "").strip()
        if not s:
            return True
        s2 = " ".join(s.split())
        if len(s2) >= 35 and (s2.count(" ") / float(len(s2))) < 0.03:
            return True
        if re.search(r"([,;:!?\"'\-\(\)\[\]\{\}])\1\1+", s2):
            return True
        weird = len(re.findall(r"[^A-Za-z0-9\s\.\,\!\?\:\;\'\"\-\(\)]", s2))
        if weird > 0:
            return True
        return False

    filtered = [c for c in cands if not is_obvious_junk(c.text)]
    if not filtered:
        filtered = cands

    filtered.sort(key=lambda c: c.score, reverse=True)
    best = filtered[0]

    if best.score < 0:
        return best

    if (":C/" in best.tag) and len(filtered) >= 2:
        runner = filtered[1]
        if (":A/" in runner.tag) or (":B/" in runner.tag):
            if (best.score - runner.score) < 45.0:
                return runner

    return best


def _tess_cfg(psm: int, dict_mode: str = "OFF") -> str:
    dict_mode = (dict_mode or "OFF").upper().strip()
    if dict_mode == "ON":
        sys_dawg = 0
        freq_dawg = 1
    else:
        sys_dawg = 0
        freq_dawg = 0

    return (
        f"--oem 1 --psm {psm} -l eng "
        "-c preserve_interword_spaces=1 -c user_defined_dpi=300 "
        f"-c tessedit_char_blacklist={TESS_CHAR_BLACKLIST} "
        f"-c load_system_dawg={sys_dawg} -c load_freq_dawg={freq_dawg}"
    )


def ink_mask_auto(gray: np.ndarray):
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    _, bw_inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    r = float(np.mean(bw > 0))
    r_inv = float(np.mean(bw_inv > 0))

    def score_ratio(x):
        if x < 0.003:
            return 1e9
        if x > 0.55:
            return 1e9
        return abs(x - 0.05)

    return bw if score_ratio(r) <= score_ratio(r_inv) else bw_inv


def trim_to_ink(img_bgr, pad=10, min_ink_area=120, col_frac=0.08):
    try:
        h, w = img_bgr.shape[:2]
        if h < 10 or w < 10:
            return img_bgr

        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        bw = ink_mask_auto(gray)

        k = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
        bw = cv2.morphologyEx(bw, cv2.MORPH_OPEN, k, iterations=1)

        num, labels, stats, _ = cv2.connectedComponentsWithStats(bw, connectivity=8)
        if num <= 1:
            return img_bgr

        mask = np.zeros_like(bw)
        for i in range(1, num):
            x, y, ww, hh, area = stats[i]
            if area < min_ink_area:
                continue
            mask[labels == i] = 255

        if not np.any(mask):
            return img_bgr

        col_sum = (mask > 0).sum(axis=0).astype(np.int32)
        mx = int(col_sum.max()) if col_sum.size else 0
        if mx <= 0:
            return img_bgr

        thr = max(2, int(mx * float(col_frac)))
        ink_cols = col_sum >= thr
        if not np.any(ink_cols):
            return img_bgr

        runs = []
        start = None
        for i, v in enumerate(ink_cols):
            if v and start is None:
                start = i
            elif (not v) and start is not None:
                runs.append((start, i - 1))
                start = None
        if start is not None:
            runs.append((start, len(ink_cols) - 1))
        runs.sort(key=lambda r: (r[1] - r[0]), reverse=True)
        x1, x2 = runs[0]

        sub = mask[:, x1:x2 + 1]
        ys, _ = np.where(sub > 0)
        if ys.size == 0:
            return img_bgr

        y1, y2 = int(ys.min()), int(ys.max())

        x1 = max(0, x1 - pad)
        y1 = max(0, y1 - pad)
        x2 = min(w - 1, x2 + pad)
        y2 = min(h - 1, y2 + pad)

        if (x2 - x1) < 80 or (y2 - y1) < 25:
            return img_bgr

        return img_bgr[y1:y2 + 1, x1:x2 + 1]
    except Exception:
        return img_bgr


def crop_vertical_only(img_bgr, pad=10):
    try:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        bw = ink_mask_auto(gray)
        bw = cv2.medianBlur(bw, 3)

        ys, _ = np.where(bw > 0)
        if ys.size == 0:
            return img_bgr

        y1, y2 = int(ys.min()), int(ys.max())
        h, w = gray.shape[:2]

        y1 = max(0, y1 - pad)
        y2 = min(h - 1, y2 + pad)

        cropped = img_bgr[y1:y2 + 1, 0:w]
        return cropped if cropped.size else img_bgr
    except Exception:
        return img_bgr


def preprocess_tess_a(img_bgr):
    up = cv2.resize(img_bgr, None, fx=1.8, fy=1.8, interpolation=cv2.INTER_CUBIC)
    gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if float(np.mean(bw)) < 127.0:
        bw = cv2.bitwise_not(bw)
    return bw


def _rebuild_from_data(proc_img, cfg: str) -> str:
    try:
        d = pytesseract.image_to_data(proc_img, config=cfg, output_type=pytesseract.Output.DICT)
    except Exception:
        return ""

    n = len(d.get("text", []))
    if n == 0:
        return ""

    lines = {}
    for i in range(n):
        txt = (d["text"][i] or "").strip()
        if not txt:
            continue
        conf = d.get("conf", ["-1"])[i]
        try:
            c = float(conf)
        except Exception:
            c = -1.0
        if c >= 0 and c < 35:
            continue

        key = (
            d.get("block_num", [0])[i],
            d.get("par_num", [0])[i],
            d.get("line_num", [0])[i],
        )
        lines.setdefault(key, []).append(txt)

    if not lines:
        return ""

    out_lines = []
    for key in sorted(lines.keys()):
        out_lines.append(" ".join(lines[key]))

    return "\n".join(out_lines).strip()


def _run_ocr_pass(img_bgr, pass_tag: str, variants):
    debug_items = []
    candidates = []

    for pname, pre, psm, dm in variants:
        proc = pre(img_bgr)
        cfg = _tess_cfg(psm, dict_mode=dm)

        try:
            raw = pytesseract.image_to_string(proc, config=cfg).strip()
        except Exception:
            raw = ""

        cleaned = ocr_cleanup(raw)

        if len(cleaned) >= 120:
            space_ratio = cleaned.count(" ") / float(max(1, len(cleaned)))
            if space_ratio < 0.02:
                rebuilt = _rebuild_from_data(proc, cfg)
                rebuilt_clean = ocr_cleanup(rebuilt)
                if rebuilt_clean.count(" ") >= cleaned.count(" ") + 8:
                    cleaned = rebuilt_clean

        score_old = score_text(cleaned)
        score_new = quality_score(cleaned)

        tag = f"{pass_tag}:{pname}/psm{psm}/{dm}"

        debug_items.append({
            "tag": tag,
            "raw": raw,
            "cleaned": cleaned,
            "score": score_new,
            "score_old": score_old
        })
        candidates.append(Candidate(tag=tag, text=cleaned, score=score_new))

    best = choose_best_candidate(candidates) if candidates else None
    return best, debug_items, candidates


def _trim_is_reasonable(img_before, img_after, max_width_loss=0.35, min_w=80, min_h=25):
    try:
        hb, wb = img_before.shape[:2]
        ha, wa = img_after.shape[:2]
        if wa < min_w or ha < min_h:
            return False
        if wb <= 0:
            return False
        width_loss = (wb - wa) / float(wb)
        return width_loss <= max_width_loss
    except Exception:
        return False


def ocr_best(img_bgr):
    """
    Production strategy:
      1) Fast pass: A / psm6 / ON
      2) Rescue 1 if suspicious: A / psm11 / ON
      3) Rescue 2 if still suspicious: trim + A / psm6 / ON
      4) Return best candidate
    """
    img_base = crop_vertical_only(img_bgr, pad=10)

    debug_items = []
    all_candidates = []

    fast_variants = [
        ("A", preprocess_tess_a, 6, "ON"),
    ]

    t0 = time.perf_counter()
    best_fast, dbg_fast, cands_fast = _run_ocr_pass(img_base, pass_tag="BASE_FAST", variants=fast_variants)
    t1 = time.perf_counter()
    ocrlog(f"[TIMING] FAST_PASS ms={(t1 - t0) * 1000:.1f}")

    debug_items.extend(dbg_fast)
    all_candidates.extend(cands_fast)

    fast_text = best_fast.text if best_fast else ""
    fast_score = best_fast.score if best_fast else -1e9

    if best_fast and fast_score >= FAST_ACCEPT_SCORE and not should_rescue_ocr(fast_text, fast_score):
        ocrlog(f"[OCR_DECISION] FAST_ACCEPT tag={best_fast.tag} score={fast_score:.2f}")
        return best_fast.text, best_fast.tag, debug_items

    rescue1_variants = [
        ("A", preprocess_tess_a, 11, "ON"),
    ]

    t2 = time.perf_counter()
    best_r1, dbg_r1, cands_r1 = _run_ocr_pass(img_base, pass_tag="RESCUE1", variants=rescue1_variants)
    t3 = time.perf_counter()
    ocrlog(f"[TIMING] RESCUE1 ms={(t3 - t2) * 1000:.1f}")

    debug_items.extend(dbg_r1)
    all_candidates.extend(cands_r1)

    current_best = choose_best_candidate(all_candidates) if all_candidates else None
    current_text = current_best.text if current_best else ""
    current_score = current_best.score if current_best else -1e9

    if current_best and not should_rescue_ocr(current_text, current_score):
        ocrlog(f"[OCR_DECISION] RESCUE1_ACCEPT tag={current_best.tag} score={current_score:.2f}")
        return current_best.text, current_best.tag, debug_items

    if current_score < TRIM_TRIGGER_SCORE or should_rescue_ocr(current_text, current_score):
        img_trim = trim_to_ink(img_base, pad=10, min_ink_area=60)
        if _trim_is_reasonable(img_base, img_trim, max_width_loss=0.35, min_w=80, min_h=25):
            rescue2_variants = [
                ("A", preprocess_tess_a, 6, "ON"),
            ]

            t4 = time.perf_counter()
            best_r2, dbg_r2, cands_r2 = _run_ocr_pass(img_trim, pass_tag="RESCUE2_TRIM", variants=rescue2_variants)
            t5 = time.perf_counter()
            ocrlog(f"[TIMING] RESCUE2_TRIM ms={(t5 - t4) * 1000:.1f}")

            debug_items.extend(dbg_r2)
            all_candidates.extend(cands_r2)

    best = choose_best_candidate(all_candidates) if all_candidates else None
    if not best or best.score < 0:
        ocrlog("[OCR_DECISION] REJECT_NO_VALID_CANDIDATE")
        return "", "none", debug_items

    ocrlog(f"[OCR_DECISION] FINAL tag={best.tag} score={best.score:.2f}")
    return best.text, best.tag, debug_items

# ============================================================
# Audio: Persistent stream + resample
# ============================================================
TARGET_SR = 24000


def resample_linear(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    audio = np.asarray(audio, dtype=np.float32)
    if audio.size == 0 or src_sr == dst_sr:
        return audio
    if src_sr <= 0 or dst_sr <= 0:
        return audio
    src_len = audio.shape[0]
    dst_len = int(round(src_len * (dst_sr / float(src_sr))))
    if dst_len <= 1:
        return np.asarray([], dtype=np.float32)
    x_old = np.linspace(0.0, 1.0, num=src_len, endpoint=True, dtype=np.float32)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=True, dtype=np.float32)
    out = np.interp(x_new, x_old, audio).astype(np.float32)
    return out


audio_play_queue = queue.Queue(maxsize=64)

stop_event = threading.Event()
pause_event = threading.Event()

playback_thread = None

# ============================================================
# Globals / State
# ============================================================
root = None

kokoro_engine = None
piper_engine = None
models_ready = False

text_queue = queue.Queue()
is_reading = False

tts_task_queue = queue.Queue(maxsize=128)
tts_worker_thread = None
tts_stop_event = threading.Event()

FAVORITE_VOICES = ["af_heart", "af_alloy", "am_michael"]
VOICE_LABELS = {"af_heart": "Female 1", "af_alloy": "Female 2", "am_michael": "Male 1"}
LABEL_TO_VOICE_ID = {label: vid for vid, label in VOICE_LABELS.items()}

selected_voice_var = None
engine_choice_var = None

voice_buttons_frame = None
engine_combo = None
engine_hint_label = None

capture_key_var = None
hotkey_combo = None
current_hotkey = None

loading_label = None
ocr_status_label = None
speaking_label = None

ENGINE_KOKORO = "Natural"
ENGINE_PIPER = "Turbo"

_overlay_lock = threading.Lock()
_overlay_active = False

speaker_thread = None
speaker_wakeup = threading.Event()
speaker_alive = threading.Event()

# Audio playback buffer — module-level so stop_current_speech can clear it
_audio_buf = deque()
_audio_buf_lock = threading.Lock()
_audio_current = np.zeros(0, dtype=np.float32)
_audio_idx = 0


def ui_safe(fn):
    try:
        if root and root.winfo_exists():
            root.after(0, fn)
    except Exception:
        pass

# ============================================================
# Audio worker
# ============================================================
def playback_worker():
    global _audio_current, _audio_idx
    try:
        sd.default.latency = "low"
    except Exception:
        pass

    def callback(outdata, frames, time_info, status):
        global _audio_current, _audio_idx
        try:
            out = np.zeros(frames, dtype=np.float32)

            if pause_event.is_set():
                outdata[:] = out.reshape(-1, 1)
                return

            with _audio_buf_lock:
                while _audio_idx >= _audio_current.size and _audio_buf and not stop_event.is_set():
                    _audio_current = np.asarray(_audio_buf.popleft(), dtype=np.float32)
                    _audio_idx = 0
                    if _audio_current.size == 0:
                        continue

                if not stop_event.is_set() and _audio_idx < _audio_current.size:
                    n = min(frames, _audio_current.size - _audio_idx)
                    out[:n] = _audio_current[_audio_idx:_audio_idx + n]
                    _audio_idx += n

            outdata[:] = out.reshape(-1, 1)

        except Exception as e:
            log(f"[AUDIO_CALLBACK] error: {e}")
            try:
                outdata[:] = np.zeros((frames, 1), dtype=np.float32)
            except Exception:
                pass

    stream = None
    try:
        try:
            log(f"[AUDIO] default device={sd.default.device}, hostapi={sd.default.hostapi}")
        except Exception:
            pass

        stream = sd.OutputStream(
            samplerate=TARGET_SR,
            channels=1,
            dtype="float32",
            callback=callback,
            blocksize=0
        )
        stream.start()
        log("[AUDIO] OutputStream started")

        while not stop_event.is_set():
            try:
                item = audio_play_queue.get(timeout=0.05)
            except queue.Empty:
                continue

            if item is None:
                stop_event.set()
                break

            with _audio_buf_lock:
                _audio_buf.append(item)

    except Exception as e:
        log(f"[AUDIO] OutputStream FAILED: {e}")
        ui_safe(lambda: messagebox.showerror("Audio Output Error", f"Sound output failed:\n\n{e}"))

    finally:
        try:
            if stream:
                stream.stop()
                stream.close()
        except Exception:
            pass
        log("[AUDIO] playback_worker exit")


def tts_worker():
    while not (stop_event.is_set() or tts_stop_event.is_set()):
        try:
            task = tts_task_queue.get(timeout=0.1)
        except queue.Empty:
            continue

        if task is None:
            break

        chunk_tts, engine_choice, voice_id = task

        if engine_choice == ENGINE_PIPER:
            if piper_engine is None:
                ensure_piper_loaded()

        if engine_choice != ENGINE_PIPER and kokoro_engine is None:
            log("[TTS_WORKER] Kokoro not ready yet; dropping chunk.")
            tts_task_queue.task_done()
            continue

        while pause_event.is_set() and not stop_event.is_set():
            time.sleep(0.03)

        if stop_event.is_set():
            break

        try:
            if engine_choice == ENGINE_PIPER and piper_engine is not None:
                audio, sr = piper_engine.tts(chunk_tts, speed=1.0)
            else:
                if kokoro_engine is None:
                    log("[TTS_WORKER] Neither Piper nor Kokoro available. No speech.")
                    continue
                audio, sr = kokoro_engine.tts(chunk_tts, voice=voice_id, speed=1.0)

            audio = np.asarray(audio, dtype=np.float32)
            if audio.size == 0:
                continue

            if int(sr) != int(TARGET_SR):
                audio = resample_linear(audio, int(sr), int(TARGET_SR))
                sr = TARGET_SR

            fade = int(sr * 0.01)
            if audio.size > fade:
                audio[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)

            pad = int(sr * 0.02)
            if pad > 0:
                audio = np.concatenate([audio, np.zeros(pad, dtype=np.float32)])

            while not stop_event.is_set():
                try:
                    audio_play_queue.put(audio, timeout=0.10)
                    break
                except queue.Full:
                    continue

        except Exception as e:
            log(f"[TTS_WORKER] failed: {e}")

        finally:
            try:
                tts_task_queue.task_done()
            except Exception:
                pass


def start_playback_thread():
    global playback_thread
    stop_event.clear()
    if playback_thread is None or not playback_thread.is_alive():
        playback_thread = threading.Thread(target=playback_worker, daemon=True)
        playback_thread.start()


def start_tts_worker():
    global tts_worker_thread
    tts_stop_event.clear()
    if tts_worker_thread is None or not tts_worker_thread.is_alive():
        tts_worker_thread = threading.Thread(target=tts_worker, daemon=True)
        tts_worker_thread.start()


def stop_playback():
    stop_event.set()
    try:
        audio_play_queue.put_nowait(None)
    except Exception:
        pass

# ============================================================
# UI helpers
# ============================================================
def refresh_voice_buttons(voice_ids):
    global voice_buttons_frame
    try:
        available = voice_ids[:] if voice_ids else ["af_heart"]

        if voice_buttons_frame is None:
            return
        for w in voice_buttons_frame.winfo_children():
            w.destroy()

        default_id = "af_heart" if "af_heart" in available else available[0]
        default_label = VOICE_LABELS.get(default_id, default_id)
        if selected_voice_var is not None:
            selected_voice_var.set(default_label)

        for i, vid in enumerate(available):
            label = VOICE_LABELS.get(vid, vid)
            rb = ttk.Radiobutton(
                voice_buttons_frame,
                text=label,
                value=label,
                variable=selected_voice_var
            )
            rb.grid(row=i, column=0, sticky="w", pady=3)

    except Exception:
        pass


def set_voice_controls_enabled(enabled: bool):
    if voice_buttons_frame is None:
        return
    state = "normal" if enabled else "disabled"
    for w in voice_buttons_frame.winfo_children():
        try:
            w.configure(state=state)
        except Exception:
            pass


def on_engine_change(_=None):
    choice = engine_choice_var.get() if engine_choice_var else ENGINE_KOKORO
    if choice == ENGINE_PIPER:
        set_voice_controls_enabled(False)
        if engine_hint_label:
            engine_hint_label.config(text="Turbo engine selected. Voice selection is fixed.")
    else:
        set_voice_controls_enabled(True)
        if engine_hint_label:
            engine_hint_label.config(text="Natural engine selected. Choose your voice.")


def register_mouse_hotkey():
    global current_hotkey

    try:
        if current_hotkey:
            try:
                keyboard.remove_hotkey(current_hotkey)
            except Exception:
                pass
            current_hotkey = None

        key = (capture_key_var.get() if capture_key_var else "R").strip().lower()
        if not key or len(key) != 1 or not key.isalpha():
            key = "r"

        current_hotkey = keyboard.add_hotkey(
            f"ctrl+alt+{key}",
            lambda: ui_safe(overlay_process_mouse)
        )

        log(f"[HOTKEY] Mouse capture bound to Ctrl+Alt+{key.upper()}")

    except Exception as e:
        log(f"[HOTKEY] Failed to register mouse hotkey: {e}")

# ============================================================
# Model setup
# ============================================================
def setup_models():
    global kokoro_engine, piper_engine, models_ready

    try:
        base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        tesseract_path = Path(base_dir) / "Tesseract-OCR" / "tesseract.exe"
        tessdata_dir = Path(base_dir) / "Tesseract-OCR" / "tessdata"
        pytesseract.pytesseract.tesseract_cmd = str(tesseract_path)
        os.environ["TESSDATA_PREFIX"] = str(tessdata_dir)
        ui_safe(lambda: ocr_status_label.config(text="[✓] OCR Configured (Tesseract)"))
    except Exception:
        ui_safe(lambda: ocr_status_label.config(text="[✗] OCR Config Failed — reinstall may be needed"))

    try:
        _ = health_check()
        kokoro_engine = get_engine()
        _ = health_check()
    except Exception as e:
        ui_safe(lambda: messagebox.showerror(
            "Voice Engine Error",
            f"NarrateitAI could not load its voice engine (Kokoro).\n\n"
            f"Please re-download or reinstall the application.\n\n"
            f"Technical detail: {e}"
        ))
        return

    try:
        voices = kokoro_engine.list_voices() if kokoro_engine else []
        filtered = [v for v in FAVORITE_VOICES if v in voices]
        if not filtered:
            filtered = [voices[0]] if voices else ["af_heart"]
    except Exception:
        filtered = ["af_heart"]

    ui_safe(lambda v=filtered: refresh_voice_buttons(v))

    models_ready = True
    ui_safe(lambda: loading_label.config(
        text="Ready. Use Ctrl+Alt+<Letter> for mouse capture."
    ))

    ui_safe(lambda: root.after(2000, lambda: loading_label.config(
        text=(
            "Ready.\n\n"
            "Tip: If your game minimizes during selection, switch to Borderless/Windowed mode."
        )
    )))

    try:
        _a, _sr = kokoro_engine.tts("Okay. Ready.", voice="af_heart", speed=1.0)
    except Exception:
        pass


def setup_models_in_background():
    threading.Thread(target=setup_models, daemon=True).start()

# ============================================================
# Piper lazy-load
# ============================================================
def ensure_piper_loaded():
    global piper_engine
    if piper_engine is not None:
        return True

    try:
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        piper_exe = base_dir / "piper" / "piper.exe"
        piper_model = base_dir / "models" / "piper" / "en_US.onnx"
        piper_engine = PiperTurboEngine(piper_exe, piper_model)
        return True
    except Exception as e:
        ui_safe(lambda: messagebox.showerror(
            "Turbo Engine Error",
            f"NarrateitAI could not load the Turbo voice engine (Piper).\n\n"
            f"Please re-download or reinstall the application.\n\n"
            f"Technical detail: {e}"
        ))
        return False

# ============================================================
# Shared capture routine
# ============================================================
def capture_region_and_read(left, top, width, height):
    try:
        if height > 650:
            ocrlog(f"[WARN] Tall capture height={height}px. For best results, capture only the dialogue box.")

        shot = pyautogui.screenshot(region=(left, top, width, height))
        img = cv2.cvtColor(np.array(shot), cv2.COLOR_RGB2BGR)

        text, tag, items = ocr_best(img)

        ocrlog("------------------------------------------------------------")
        ocrlog(f"[CAPTURE] region=({left},{top},{width},{height})")
        ocrlog(f"[OCR] CHOSEN tag={tag} len={len(text)}")
        for it in items:
            if "score_old" in it:
                ocrlog(f"[CANDIDATE] tag={it['tag']} quality={it['score']:.2f} old={it['score_old']:.2f}")
            else:
                ocrlog(f"[CANDIDATE] tag={it['tag']} score={it['score']:.2f}")
            ocrlog("[RAW] " + (it["raw"].replace("\n", "\\n")[:2000]))
            ocrlog("[CLEANED] " + (it["cleaned"].replace("\n", "\\n")[:2000]))

        if not text.strip():
            ocrlog("[OCR_DECISION] EMPTY_FINAL_TEXT")
            return

        if not should_speak_text(text):
            ocrlog("[OCR_DECISION] BLOCKED_BEFORE_TTS")
            ocrlog("[BLOCKED_TEXT] " + text.replace("\n", "\\n")[:2000])
            return

        read_text(text)

    except Exception as e:
        log(f"[CAPTURE] failed: {e}")

# ============================================================
# Overlay guards
# ============================================================
def _overlay_try_enter():
    global _overlay_active
    with _overlay_lock:
        if _overlay_active:
            return False
        _overlay_active = True
        return True


def _overlay_exit():
    global _overlay_active
    with _overlay_lock:
        _overlay_active = False

# ============================================================
# Overlay (Mouse)
# ============================================================
def overlay_process_mouse():
    if not models_ready:
        return
    if not _overlay_try_enter():
        return

    pts = []
    try:
        overlay = tk.Toplevel(root)
        overlay.attributes("-fullscreen", True)
        overlay.attributes("-topmost", True)
        overlay.attributes("-alpha", 0.30)
        overlay.overrideredirect(True)

        canvas = tk.Canvas(overlay, cursor="cross", bg="black", highlightthickness=0)
        canvas.pack(fill="both", expand=True)

        hotkey_letter = (capture_key_var.get() if capture_key_var else "R").upper()

        canvas.create_rectangle(22, 18, 560, 120, fill="#000000", outline="#FFFFFF", width=2)
        canvas.create_text(
            36, 30, anchor="nw", fill="#FFFFFF",
            text=f"MOUSE SELECT (Ctrl+Alt+{hotkey_letter})\n\nClick + drag to draw a box.\nRelease to capture.",
            font=("Segoe UI", 16, "bold")
        )

        def on_down(e):
            pts.clear()
            pts.append((e.x, e.y))
            canvas.delete("sel")

        def on_drag(e):
            if pts:
                canvas.delete("sel")
                canvas.create_rectangle(
                    pts[0][0], pts[0][1], e.x, e.y,
                    outline="red", width=3, dash=(6, 4), tag="sel"
                )

        def on_up(e):
            if pts:
                pts.append((e.x, e.y))
            overlay.destroy()

        canvas.bind("<Button-1>", on_down)
        canvas.bind("<B1-Motion>", on_drag)
        canvas.bind("<ButtonRelease-1>", on_up)

        overlay.wait_window()

        if len(pts) != 2:
            return
        x1, y1 = pts[0]
        x2, y2 = pts[1]
        left, top = min(x1, x2), min(y1, y2)
        width, height = abs(x2 - x1), abs(y2 - y1)
        if width < 5 or height < 5:
            return

        capture_region_and_read(left, top, width, height)

    finally:
        _overlay_exit()

# ============================================================
# Queue + playback
# ============================================================
def stop_current_speech():
    """Clear all pending and currently-playing speech immediately."""
    global _audio_current, _audio_idx

    # Clear the text and TTS task queues
    try:
        while True:
            text_queue.get_nowait()
    except queue.Empty:
        pass
    try:
        while True:
            tts_task_queue.get_nowait()
    except queue.Empty:
        pass

    # Clear the audio play queue
    try:
        while True:
            audio_play_queue.get_nowait()
    except queue.Empty:
        pass

    # Clear the in-memory audio buffer and stop the current chunk mid-playback
    with _audio_buf_lock:
        _audio_buf.clear()
        _audio_current = np.zeros(0, dtype=np.float32)
        _audio_idx = 0


def read_text(text: str):
    text = re.sub(r"\s+", " ", str(text)).strip()
    text = re.sub(r"\bl'm\b", "I'm", text)
    text = re.sub(r"\bTwas\b", "I was", text)
    text = re.sub(r"\s+[-–—]{1,2}\s+", ", ", text)
    text = re.sub(r"\s{2,}", " ", text).strip()

    if text:
        stop_current_speech()
        ocrlog("[TTS_READY] " + text.replace("\n", "\\n")[:2000])
        text_queue.put(text)
        speaker_wakeup.set()
        maybe_start_reader()


def maybe_start_reader():
    global speaker_thread

    speaker_wakeup.set()

    if speaker_thread is None or not speaker_thread.is_alive():
        speaker_alive.clear()
        speaker_thread = threading.Thread(target=speak_loop, daemon=True)
        speaker_thread.start()


def speak_loop():
    global is_reading
    is_reading = True
    speaker_alive.set()

    try:
        while not stop_event.is_set():
            speaker_wakeup.wait(timeout=0.25)

            if stop_event.is_set():
                break

            spoke_any = False

            while not stop_event.is_set():
                try:
                    full_text = text_queue.get_nowait()
                except queue.Empty:
                    break

                spoke_any = True
                ui_safe(lambda: speaking_label.config(text="Speaking..."))

                engine_choice = engine_choice_var.get() if engine_choice_var else ENGINE_KOKORO
                selected_label = selected_voice_var.get() if selected_voice_var else "Female 1"
                voice_id = LABEL_TO_VOICE_ID.get(selected_label, "af_heart")

                chunks = chunks_for_engine(full_text, engine_choice)
                chunks = batch_small_chunks(chunks, engine_choice)

                for chunk in chunks:
                    if stop_event.is_set():
                        return

                    chunk_tts = normalize_for_tts(chunk)
                    if not chunk_tts:
                        continue

                    while not stop_event.is_set():
                        try:
                            tts_task_queue.put((chunk_tts, engine_choice, voice_id), timeout=0.10)
                            break
                        except queue.Full:
                            continue

            if text_queue.empty():
                speaker_wakeup.clear()

            if not spoke_any:
                ui_safe(lambda: speaking_label.config(text=""))

    finally:
        is_reading = False
        ui_safe(lambda: speaking_label.config(text=""))
        speaker_alive.clear()

# ============================================================
# GUI
# ============================================================
def main():
    global root
    global loading_label, ocr_status_label, speaking_label
    global selected_voice_var, voice_buttons_frame
    global engine_choice_var, engine_combo, engine_hint_label
    global capture_key_var, hotkey_combo

    root = tk.Tk()
    root.title(f"NarrateitAI v{VERSION}")
    root.resizable(False, False)

    WHITE_BG = "#ffffff"
    root.configure(background=WHITE_BG)

    style = ttk.Style(root)
    available = set(style.theme_names())
    if "clam" in available:
        style.theme_use("clam")
    else:
        for preferred in ("vista", "xpnative", "winnative"):
            if preferred in available:
                style.theme_use(preferred)
                break
        else:
            style.theme_use("default")

    style.configure(".", background=WHITE_BG)
    style.configure("TFrame", background=WHITE_BG)
    style.configure("TLabel", background=WHITE_BG)
    style.configure("TLabelframe", background=WHITE_BG)
    style.configure("TLabelframe.Label", background=WHITE_BG)

    default_font = tkfont.nametofont("TkDefaultFont")
    default_font.configure(family="Segoe UI", size=10)

    style.configure("Header.TLabel", font=("Segoe UI", 16, "bold"))
    style.configure("Subtle.TLabel", font=("Segoe UI", 9), foreground="#666666")
    style.configure("Section.TLabel", font=("Segoe UI", 10, "bold"))

    container = ttk.Frame(root, padding=16)
    container.grid(row=0, column=0)

    header = ttk.Frame(container)
    header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
    header.grid_columnconfigure(0, weight=1)

    ttk.Label(header, text="NarrateitAI", style="Header.TLabel", anchor="center").grid(row=0, column=0, sticky="ew")
    ttk.Label(
        header,
        text="Hotkey: Ctrl + Alt + <Letter> (Mouse Capture)",
        style="Subtle.TLabel",
        anchor="center"
    ).grid(row=1, column=0, sticky="ew", pady=(2, 0))

    ttk.Separator(container).grid(row=1, column=0, sticky="ew", pady=(0, 12))

    status_card = ttk.LabelFrame(container, text="Status", padding=12)
    status_card.grid(row=2, column=0, sticky="ew")

    loading_label = ttk.Label(status_card, text="Loading NarrateitAI... Please wait.")
    loading_label.grid(row=0, column=0, sticky="w")

    ocr_status_label = ttk.Label(status_card, text="[ ] OCR Loading")
    ocr_status_label.grid(row=1, column=0, sticky="w", pady=(6, 0))

    speaking_label = ttk.Label(status_card, text="")
    speaking_label.grid(row=2, column=0, sticky="w", pady=(6, 0))

    controls_card = ttk.LabelFrame(container, text="Controls", padding=12)
    controls_card.grid(row=3, column=0, sticky="ew", pady=(12, 0))
    controls_card.grid_columnconfigure(0, weight=1)

    ttk.Label(controls_card, text="Engine", style="Section.TLabel").grid(row=0, column=0, sticky="w")

    engine_choice_var = tk.StringVar(master=root, value=ENGINE_KOKORO)
    engine_combo = ttk.Combobox(
        controls_card,
        values=[ENGINE_KOKORO, ENGINE_PIPER],
        state="readonly",
        textvariable=engine_choice_var,
        width=22
    )
    engine_combo.grid(row=1, column=0, sticky="w", pady=(6, 0))
    engine_combo.bind("<<ComboboxSelected>>", on_engine_change)

    engine_hint_label = ttk.Label(
        controls_card,
        text="Natural engine selected. Choose your voice.",
        style="Subtle.TLabel"
    )
    engine_hint_label.grid(row=2, column=0, sticky="w", pady=(6, 10))

    ttk.Separator(controls_card).grid(row=3, column=0, sticky="ew", pady=(6, 10))

    ttk.Label(controls_card, text="Voice", style="Section.TLabel").grid(row=4, column=0, sticky="w")

    selected_voice_var = tk.StringVar(master=root, value="Female 1")

    voice_buttons_frame = ttk.Frame(controls_card)
    voice_buttons_frame.grid(row=5, column=0, sticky="ew", pady=(8, 0))
    voice_buttons_frame.grid_columnconfigure(0, weight=1)
    ttk.Label(voice_buttons_frame, text="Loading voices...").grid(row=0, column=0, sticky="w")

    ttk.Separator(controls_card).grid(row=6, column=0, sticky="ew", pady=(12, 10))

    ttk.Label(controls_card, text="Mouse Hotkey Letter", style="Section.TLabel").grid(row=7, column=0, sticky="w")

    capture_key_var = tk.StringVar(master=root, value="R")

    hotkey_combo = ttk.Combobox(
        controls_card,
        values=list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
        state="readonly",
        textvariable=capture_key_var,
        width=6
    )
    hotkey_combo.grid(row=8, column=0, sticky="w", pady=(6, 0))

    ttk.Label(
        controls_card,
        text="Mouse capture uses Ctrl + Alt + <Letter>.",
        style="Subtle.TLabel"
    ).grid(row=9, column=0, sticky="w", pady=(6, 0))

    hotkey_combo.bind("<<ComboboxSelected>>", lambda e: register_mouse_hotkey())

    ttk.Separator(controls_card).grid(row=10, column=0, sticky="ew", pady=(12, 10))

    def on_stop():
        stop_current_speech()
        ui_safe(lambda: speaking_label.config(text=""))

    ttk.Button(controls_card, text="⏹  Stop Speech", command=on_stop).grid(
        row=11, column=0, sticky="ew", pady=(0, 6)
    )

    def show_about():
        appdata_path = APPDATA_DIR
        messagebox.showinfo(
            "About NarrateitAI",
            f"NarrateitAI  v{VERSION}\n\n"
            f"Reads in-game text aloud using OCR + TTS.\n\n"
            f"Hotkey:  Ctrl + Alt + <Letter>\n"
            f"         Click and drag to select text on screen.\n\n"
            f"Tip: Switch your game to Windowed or Borderless\n"
            f"     mode for best capture stability.\n\n"
            f"Logs & crash reports:\n{appdata_path}\n\n"
            f"If you encounter issues, please share the\n"
            f"crash_log.txt file from the folder above."
        )

    ttk.Button(controls_card, text="About / Help", command=show_about).grid(
        row=12, column=0, sticky="ew"
    )

    register_mouse_hotkey()

    start_playback_thread()
    start_tts_worker()
    maybe_start_reader()
    setup_models_in_background()

    root.update_idletasks()
    root.geometry("")
    root.minsize(460, 280)

    ui_safe(on_engine_change)

    def on_close():
        try:
            stop_event.set()
        except Exception:
            pass

        try:
            tts_stop_event.set()
            try:
                tts_task_queue.put_nowait(None)
            except Exception:
                pass
        except Exception:
            pass

        try:
            stop_playback()
        except Exception:
            pass

        try:
            if current_hotkey:
                keyboard.remove_hotkey(current_hotkey)
        except Exception:
            pass

        try:
            root.destroy()
        except Exception:
            pass

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    finally:
        try:
            tts_stop_event.set()
            try:
                tts_task_queue.put_nowait(None)
            except Exception:
                pass
        except Exception:
            pass

        try:
            stop_playback()
        except Exception:
            pass

        try:
            sd.stop()
        except Exception:
            pass