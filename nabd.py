#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
نبض الجهاز  |  Nabd PC Health
لوحة صحة الكمبيوتر: مساحة الأقراص، تنضيف آمن، وحرارة وأداء المعالج وكارت الشاشة.

Windows desktop utility. Python 3.9+ with PySide6 + psutil.
Run:  python nabd.py
"""

from __future__ import annotations

import ctypes
import glob
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time

APP_NAME = "نبض الجهاز"
APP_VERSION = "1.0.1"

IS_WINDOWS = os.name == "nt"
GB = 1024 ** 3
MB = 1024 ** 2

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

# ----------------------------------------------------------------------------
# الألوان
# ----------------------------------------------------------------------------
C_BG = "#0E1117"
C_SIDEBAR = "#0A0D13"
C_CARD = "#151A23"
C_CARD_HI = "#1A212C"
C_LINE = "#232B38"
C_TEXT = "#E9EEF6"
C_MUTED = "#8B95A7"
C_DIM = "#5D6779"
C_ACCENT = "#2DD4BF"
C_ACCENT_DIM = "#1C3B38"
C_WARN = "#F5A524"
C_DANGER = "#F05252"
C_OK = "#34D399"
C_TRACK = "#232C3A"

SAFE_FREE_PCT = 15.0


def L(x) -> str:
    """يعزل الرقم في اتجاه LTR جوه جملة عربي."""
    return "\u2066" + str(x) + "\u2069"


def human_size(n) -> str:
    """1234567890 -> '1.1 GB'"""
    if n is None:
        return "—"
    n = float(n)
    if n >= GB:
        return f"{n / GB:.1f} GB"
    if n >= MB:
        return f"{n / MB:.0f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{int(n)} B"


# ----------------------------------------------------------------------------
# معلومات النظام (Windows) مع بدائل آمنة
# ----------------------------------------------------------------------------
def is_admin() -> bool:
    if not IS_WINDOWS:
        return hasattr(os, "geteuid") and os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """يعيد تشغيل البرنامج بصلاحيات مسؤول (طلب UAC)."""
    if not IS_WINDOWS:
        return False
    try:
        params = " ".join(f'"{a}"' for a in sys.argv)
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, os.getcwd(), 1
        )
        return int(rc) > 32
    except Exception:
        return False


def volume_label(root: str) -> str:
    if not IS_WINDOWS:
        return ""
    try:
        name = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root.rstrip("\\") + "\\"),
            name, 261, None, None, None, fs, 261,
        )
        return name.value
    except Exception:
        return ""


class Drive:
    def __init__(self, root: str, label: str, total: int, used: int, free: int):
        self.root = root
        self.label = label or "قرص محلي"
        self.total = total
        self.used = used
        self.free = free

    @property
    def free_pct(self) -> float:
        return (self.free / self.total * 100.0) if self.total else 0.0

    @property
    def used_pct(self) -> float:
        return (self.used / self.total * 100.0) if self.total else 0.0

    @property
    def tight(self) -> bool:
        return self.free_pct < SAFE_FREE_PCT


def list_drives() -> list[Drive]:
    out: list[Drive] = []
    if psutil is None:
        return out
    if IS_WINDOWS:
        for p in psutil.disk_partitions(all=False):
            if "cdrom" in p.opts or not p.fstype:
                continue
            try:
                u = psutil.disk_usage(p.mountpoint)
            except Exception:
                continue
            root = p.mountpoint.rstrip("\\")
            out.append(Drive(root, volume_label(root), u.total, u.used, u.free))
    else:
        try:
            u = psutil.disk_usage("/")
            out.append(Drive("/", "النظام", u.total, u.used, u.free))
        except Exception:
            pass
    return out


# ----------------------------------------------------------------------------
# أهداف التنضيف
# ----------------------------------------------------------------------------
class CleanTarget:
    def __init__(self, key, title, subtitle, paths, needs_admin, kind="dir"):
        self.key = key
        self.title = title
        self.subtitle = subtitle
        self.paths = [p for p in paths if p]
        self.needs_admin = needs_admin
        self.kind = kind          # dir | recycle
        self.size = None          # None = لسه ما اتحسبش
        self.freed = 0
        self.skipped = False


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def build_targets() -> list[CleanTarget]:
    local = _env("LOCALAPPDATA")
    windir = _env("SystemRoot", r"C:\Windows")
    targets: list[CleanTarget] = []

    targets.append(CleanTarget(
        "user_temp", "ملفاتك المؤقتة",
        "المجلد المؤقت بتاع المستخدم، البرامج بتسيب فيه مخلفات كل شغل",
        [tempfile.gettempdir()], False,
    ))

    targets.append(CleanTarget(
        "win_temp", "مجلد ويندوز المؤقت",
        "نفس الفكرة بس على مستوى النظام كله",
        [os.path.join(windir, "Temp")], True,
    ))

    targets.append(CleanTarget(
        "recycle", "سلة المحذوفات",
        "ملفات مسحتها ولسه واخدة مساحة على القرص",
        [], False, kind="recycle",
    ))

    browser_paths: list[str] = []
    if local:
        chromium = [
            r"Google\Chrome\User Data",
            r"Microsoft\Edge\User Data",
            r"BraveSoftware\Brave-Browser\User Data",
            r"Opera Software\Opera Stable",
            r"Vivaldi\User Data",
        ]
        for base in chromium:
            root = os.path.join(local, base)
            if not os.path.isdir(root):
                continue
            profiles = ["Default"] + [os.path.basename(p) for p in glob.glob(os.path.join(root, "Profile *"))]
            for prof in profiles:
                for sub in ("Cache", "Code Cache", "GPUCache", "Service Worker\\CacheStorage"):
                    browser_paths.append(os.path.join(root, prof, sub))
        for prof in glob.glob(os.path.join(local, r"Mozilla\Firefox\Profiles\*")):
            browser_paths.append(os.path.join(prof, "cache2"))
            browser_paths.append(os.path.join(prof, "startupCache"))

    targets.append(CleanTarget(
        "browser", "كاش المتصفحات",
        "صور وملفات محفوظة من كروم وإيدج وفايرفوكس، بتترجع لوحدها مع التصفح",
        browser_paths, False,
    ))

    targets.append(CleanTarget(
        "wupdate", "مخلفات تحديثات ويندوز",
        "ملفات التحديثات اللي اتنزلت واتثبتت وخلاص مش محتاجة",
        [
            os.path.join(windir, "SoftwareDistribution", "Download"),
            os.path.join(windir, r"ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization"),
        ], True,
    ))

    return targets


def _never_touch(path: str) -> bool:
    """حماية: ممنوع نلمس جذر قرص أو مجلدات النظام الأساسية."""
    p = os.path.abspath(path)
    drive, tail = os.path.splitdrive(p)
    if not tail.strip("\\/"):
        return True
    guard = {
        os.path.abspath(_env("SystemRoot", r"C:\Windows")),
        os.path.abspath(_env("USERPROFILE", r"C:\Users")),
        os.path.abspath(_env("ProgramFiles", r"C:\Program Files")),
        os.path.abspath(_env("ProgramData", r"C:\ProgramData")),
        os.path.abspath(_env("WINDIR", r"C:\Windows")),
    }
    return p in guard


def dir_size(path: str) -> int:
    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


def recycle_size() -> int:
    if not IS_WINDOWS:
        return 0
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return int(info.i64Size)
    except Exception:
        pass
    return 0


def empty_recycle_bin() -> int:
    """يفضي السلة ويرجّع الحجم اللي اتفك. بيطلب تأكيد من المستخدم قبلها في الواجهة."""
    if not IS_WINDOWS:
        return 0
    before = recycle_size()
    try:
        flags = 0x1 | 0x2 | 0x4  # NOCONFIRMATION | NOPROGRESSUI | NOSOUND
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
    except Exception:
        return 0
    return max(0, before - recycle_size())


def clean_path(path: str) -> int:
    """يمسح محتوى المجلد (مش المجلد نفسه) ويرجّع الحجم اللي اتفك."""
    if _never_touch(path) or not os.path.isdir(path):
        return 0
    freed = 0
    dirs: list[str] = []
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            dirs.append(e.path)
                            stack.append(e.path)
                        else:
                            sz = e.stat(follow_symlinks=False).st_size
                            os.remove(e.path)
                            freed += sz
                    except OSError:
                        continue
        except OSError:
            continue
    for d in sorted(dirs, key=len, reverse=True):
        try:
            os.rmdir(d)
        except OSError:
            pass
    return freed


def scan_target(t: CleanTarget) -> int:
    if t.kind == "recycle":
        return recycle_size()
    total = 0
    for p in t.paths:
        if os.path.isdir(p):
            total += dir_size(p)
    return total


def clean_target(t: CleanTarget) -> int:
    if t.kind == "recycle":
        return empty_recycle_bin()
    total = 0
    for p in t.paths:
        total += clean_path(p)
    return total


# ----------------------------------------------------------------------------
# كارت الشاشة / المعالج / الذاكرة
# ----------------------------------------------------------------------------
def gpu_info():
    exe = shutil.which("nvidia-smi")
    if not exe and IS_WINDOWS:
        cand = os.path.join(_env("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        exe = cand if os.path.exists(cand) else None
    if not exe:
        return None
    cmd = [
        exe,
        "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw",
        "--format=csv,noheader,nounits",
    ]
    try:
        kw = {"capture_output": True, "text": True, "timeout": 4}
        if IS_WINDOWS:
            kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        r = subprocess.run(cmd, **kw)
        line = r.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 6:
            return None

        def num(s):
            try:
                return float(s)
            except Exception:
                return None

        return {
            "name": parts[0],
            "temp": num(parts[1]),
            "util": num(parts[2]),
            "mem_used": (num(parts[3]) or 0) * MB,
            "mem_total": (num(parts[4]) or 0) * MB,
            "power": num(parts[5]),
        }
    except Exception:
        return None


def top_processes(n: int = 7):
    """أكتر البرامج واخدة من الذاكرة، مجمّعة بالاسم."""
    if psutil is None:
        return []
    agg: dict[str, list] = {}
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mi = p.info.get("memory_info")
            if not mi:
                continue
            name = (p.info.get("name") or "?").strip()
            key = name.lower()
            row = agg.get(key)
            if row is None:
                agg[key] = [name, p.info["pid"], mi.rss, 1]
            else:
                row[2] += mi.rss
                row[3] += 1
                if mi.rss > 0 and row[2] and mi.rss == max(mi.rss, row[2]):
                    row[1] = p.info["pid"]
        except Exception:
            continue
    rows = sorted(agg.values(), key=lambda r: -r[2])[:n]
    return [{"name": r[0], "pid": r[1], "mem": r[2], "count": r[3]} for r in rows]


# ----------------------------------------------------------------------------
# استخدام كارت الشاشة لكل برنامج (من عدّادات ويندوز، مش من nvidia-smi)
# ----------------------------------------------------------------------------
def _run_hidden(args, timeout: float = 10.0) -> str:
    """يشغّل أمر ويندوز من غير ما تفتح نافذة سودة."""
    flags = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW
    p = subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=flags, timeout=timeout,
    )
    return (p.stdout or b"").decode("utf-8", "replace")


_GPU_PS_CIM = (
    "$ErrorActionPreference='Stop'; "
    "Get-CimInstance -ClassName Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine "
    "-Property Name,UtilizationPercentage | "
    "ForEach-Object { \"$($_.Name)|$($_.UtilizationPercentage)\" }"
)

_GPU_PS_COUNTER = (
    "(Get-Counter '\\GPU Engine(*)\\Utilization Percentage').CounterSamples | "
    "ForEach-Object { \"$($_.InstanceName)|$([math]::Round($_.CookedValue,2))\" }"
)


def _parse_gpu_instances(lines) -> dict:
    """يجمع نسبة كل عملية من سطور العدادات: pid_1234_luid_..._engtype_3D|12.5"""
    per: dict = {}
    for line in lines:
        line = line.strip()
        if "|" not in line:
            continue
        name, _, raw = line.rpartition("|")
        m = re.search(r"pid_(\d+)", name)
        if not m:
            continue
        try:
            val = float(raw.strip().replace(",", "."))
        except ValueError:
            continue
        if val <= 0:
            continue
        pid = int(m.group(1))
        per[pid] = per.get(pid, 0.0) + val
    return per


def gpu_processes(limit: int = 6) -> list:
    """أكتر البرامج استخدامًا لكارت الشاشة، من عدادات GPU Engine في ويندوز."""
    if not IS_WINDOWS:
        return []
    per: dict = {}
    for script in (_GPU_PS_CIM, _GPU_PS_COUNTER):
        try:
            out = _run_hidden(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
        except Exception:
            out = ""
        per = _parse_gpu_instances(out.splitlines())
        if per:
            break
    if not per:
        return []

    merged: dict = {}
    for pid, pct in per.items():
        name = ""
        if psutil is not None:
            try:
                name = psutil.Process(pid).name()
            except Exception:
                name = ""
        name = (name or "").strip() or f"عملية {pid}"
        key = name.lower()
        row = merged.get(key)
        if row is None:
            merged[key] = {"name": name, "pid": pid, "pct": min(100.0, pct), "count": 1}
        else:
            row["pct"] = min(100.0, row["pct"] + pct)
            row["count"] += 1
    return sorted(merged.values(), key=lambda r: -r["pct"])[:limit]


# ----------------------------------------------------------------------------
# بيانات العرض التجريبي (للصور بس) — مطابقة لجهاز سيف
# ----------------------------------------------------------------------------
class Demo:
    @staticmethod
    def drives() -> list[Drive]:
        return [
            Drive("C:", "Windows", int(100 * GB), int(92.6 * GB), int(7.4 * GB)),
            Drive("E:", "قرص محلي", int(465.8 * GB), int(447.2 * GB), int(18.6 * GB)),
            Drive("F:", "my data 2", int(931.5 * GB), int(529.4 * GB), int(402.1 * GB)),
        ]

    SIZES = {
        "user_temp": int(862 * MB),
        "win_temp": int(214 * MB),
        "recycle": int(1240 * MB),
        "browser": int(389 * MB),
        "wupdate": int(1610 * MB),
    }

    @staticmethod
    def gpu():
        return {
            "name": "NVIDIA GeForce RTX 5060",
            "temp": 27.0,
            "util": 0.0,
            "mem_used": int(1.4 * GB),
            "mem_total": int(8 * GB),
            "power": 12.0,
        }

    @staticmethod
    def gpu_procs():
        return [
            {"name": "dwm.exe", "pid": 1184, "pct": 4.0, "count": 1},
            {"name": "chrome.exe", "pid": 12084, "pct": 3.0, "count": 2},
            {"name": "explorer.exe", "pid": 5120, "pct": 2.0, "count": 1},
            {"name": "Discord.exe", "pid": 7312, "pct": 1.0, "count": 1},
            {"name": "obs64.exe", "pid": 3388, "pct": 1.0, "count": 1},
            {"name": "Code.exe", "pid": 15096, "pct": 1.0, "count": 1},
        ]

    @staticmethod
    def cpu() -> float:
        return 12.0

    @staticmethod
    def ram():
        return {"used": int(8.3 * GB), "total": int(15.8 * GB), "pct": 52.5}

    @staticmethod
    def procs():
        return [
            {"name": "chrome.exe", "pid": 12084, "mem": int(2.41 * GB), "count": 12},
            {"name": "Discord.exe", "pid": 7312, "mem": int(782 * MB), "count": 4},
            {"name": "Code.exe", "pid": 15096, "mem": int(621 * MB), "count": 3},
            {"name": "obs64.exe", "pid": 3388, "mem": int(412 * MB), "count": 2},
            {"name": "Telegram.exe", "pid": 9440, "mem": int(318 * MB), "count": 1},
            {"name": "Spotify.exe", "pid": 8860, "mem": int(274 * MB), "count": 2},
        ]

    @staticmethod
    def history(base: float, amp: float, seed: int, n: int = 42):
        r = random.Random(seed)
        v = base
        out = []
        for _ in range(n):
            v += r.uniform(-amp, amp)
            v = max(2.0, min(97.0, v))
            out.append(v)
        for i, k in enumerate((0.75, 0.55, 0.35, 0.15)):
            if i < len(out):
                out[-1 - i] = out[-1 - i] * k + base * (1 - k)
        return out

# ----------------------------------------------------------------------------
# Qt
# ----------------------------------------------------------------------------
from PySide6.QtCore import (  # noqa: E402
    QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer,
    Signal, QThread,
)
from PySide6.QtGui import (  # noqa: E402
    QColor, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QPolygonF,
)
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton, QApplication, QCheckBox, QDialog, QFrame, QGraphicsDropShadowEffect,
    QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget,
)

FONT_STACK = '"IBM Plex Sans Arabic", "Segoe UI", "Tahoma", "Arial"'


def app_dir() -> str:
    """مكان ملفات البرنامج، سواء اتشغل من المصدر أو من exe مجمّع."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.abspath(__file__))


def load_fonts() -> str:
    """يحمّل الخطوط المرفقة لو موجودة، ويرجّع اسم العائلة."""
    here = app_dir()
    fam = ""
    for name in ("Regular", "Medium", "SemiBold", "Bold"):
        p = os.path.join(here, "fonts", f"IBMPlexSansArabic-{name}.ttf")
        if os.path.exists(p):
            fid = QFontDatabase.addApplicationFont(p)
            if fid >= 0 and not fam:
                fams = QFontDatabase.applicationFontFamilies(fid)
                if fams:
                    fam = fams[0]
    return fam


# ----------------------------------------------------------------------------
# أيقونات SVG
# ----------------------------------------------------------------------------
ICONS = {
    "drive": '<rect x="3" y="5" width="18" height="7" rx="2.2"/><rect x="3" y="14" width="18" height="5" rx="2.2"/><circle cx="7" cy="8.5" r="1.1" fill="{c}" stroke="none"/><circle cx="7" cy="16.5" r="1.1" fill="{c}" stroke="none"/>',
    "broom": '<path d="M14.5 3.5l6 6"/><path d="M12.8 5.2l6 6"/><path d="M16 11.5l-6.4 6.4a3.6 3.6 0 01-5.1 0 3.6 3.6 0 010-5.1l6.4-6.4"/><path d="M7.5 15.5l1.8 1.8"/>',
    "pulse": '<path d="M2.5 12h4l2.2-6 3.4 12 2.4-6h6.5"/>',
    "refresh": '<path d="M20 11a8 8 0 10-2.6 6"/><path d="M20 5v6h-6"/>',
    "lock": '<rect x="4.5" y="10" width="15" height="10" rx="2.4"/><path d="M8 10V7.6a4 4 0 018 0V10"/>',
    "shield": '<path d="M12 3l7 3v6c0 4.4-3 7.6-7 9-4-1.4-7-4.6-7-9V6l7-3z"/>',
    "check": '<path d="M5 12.6l4.4 4.4L19 7.4"/>',
    "alert": '<path d="M12 4.5l8.5 15H3.5L12 4.5z"/><path d="M12 10v4.2"/><circle cx="12" cy="17" r="0.9" fill="{c}" stroke="none"/>',
    "chip": '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M10 3.5v3M14 3.5v3M10 17.5v3M14 17.5v3M3.5 10h3M3.5 14h3M17.5 10h3M17.5 14h3"/>',
    "ram": '<rect x="3" y="7" width="18" height="10" rx="2"/><path d="M7 17v2.5M12 17v2.5M17 17v2.5"/><path d="M7 10.5v3M11 10.5v3M15 10.5v3"/>',
    "gpu": '<rect x="3" y="6" width="18" height="11" rx="2"/><circle cx="9.5" cy="11.5" r="2.6"/><path d="M15 9.5h3M15 13.5h3"/>',
    "trash": '<path d="M4 7h16"/><path d="M9.5 7V4.8h5V7"/><path d="M6.5 7l1 13h9l1-13"/>',
}


def svg_pixmap(name: str, color: str, size: int = 20) -> QPixmap:
    body = ICONS[name].replace("{c}", color)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="1.7" stroke-linecap="round" '
        f'stroke-linejoin="round">{body}</svg>'
    )
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    r = QSvgRenderer(svg.encode("utf-8"))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r.render(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def svg_icon(name: str, color: str, size: int = 20) -> QIcon:
    ic = QIcon()
    ic.addPixmap(svg_pixmap(name, color, size), QIcon.Normal, QIcon.Off)
    ic.addPixmap(svg_pixmap(name, color, size), QIcon.Normal, QIcon.On)
    ic.addPixmap(svg_pixmap(name, C_DIM, size), QIcon.Disabled, QIcon.Off)
    return ic


# ----------------------------------------------------------------------------
# ستايل التطبيق
# ----------------------------------------------------------------------------
def build_qss() -> str:
    return f"""
    QWidget {{
        color: {C_TEXT};
        font-family: {FONT_STACK};
        font-size: 14px;
    }}
    #root {{ background: {C_BG}; }}
    #sidebar {{ background: {C_SIDEBAR}; border-left: 1px solid {C_LINE}; }}
    #card {{ background: {C_CARD}; border: 1px solid {C_LINE}; border-radius: 16px; }}
    #cardHi {{ background: {C_CARD_HI}; border: 1px solid {C_LINE}; border-radius: 14px; }}
    #hairline {{ background: {C_LINE}; max-height: 1px; min-height: 1px; border: none; }}

    QLabel[role="h1"] {{ font-size: 25px; font-weight: 700; }}
    QLabel[role="h2"] {{ font-size: 17px; font-weight: 600; }}
    QLabel[role="sub"] {{ color: {C_MUTED}; font-size: 13px; }}
    QLabel[role="muted"] {{ color: {C_MUTED}; font-size: 12.5px; }}
    QLabel[role="dim"] {{ color: {C_DIM}; font-size: 12px; }}
    QLabel[role="num"] {{ font-size: 30px; font-weight: 700; }}
    QLabel[role="numSm"] {{ font-size: 19px; font-weight: 600; }}
    QLabel[role="stat"] {{ font-size: 15px; font-weight: 600; }}

    QPushButton#nav {{
        text-align: right; padding: 11px 44px 11px 14px; border: none; border-radius: 12px;
        background: transparent; color: {C_MUTED}; font-size: 14.5px; font-weight: 500;
    }}
    QPushButton#nav:hover {{ background: #141A24; color: {C_TEXT}; }}
    QPushButton#nav:checked {{
        background: {C_ACCENT_DIM}; color: {C_ACCENT}; font-weight: 600;
    }}

    QPushButton#primary {{
        background: {C_ACCENT}; color: #05201C; border: none; border-radius: 12px;
        padding: 11px 22px; font-size: 14.5px; font-weight: 700;
    }}
    QPushButton#primary:hover {{ background: #45E0CD; }}
    QPushButton#primary:disabled {{ background: #1E2A34; color: {C_DIM}; }}

    QPushButton#ghost {{
        background: transparent; color: {C_TEXT}; border: 1px solid {C_LINE};
        border-radius: 11px; padding: 9px 16px; font-size: 13.5px;
    }}
    QPushButton#ghost:hover {{ background: #161D28; border-color: #2E3A4A; }}
    QPushButton#danger {{
        background: {C_DANGER}; color: #FFFFFF; border: none; border-radius: 11px;
        padding: 10px 20px; font-size: 14px; font-weight: 700;
    }}
    QPushButton#danger:hover {{ background: #FF6363; }}

    QScrollArea {{ border: none; background: transparent; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QScrollArea > QWidget > QScrollBar {{ background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px 4px 2px; }}
    QScrollBar::handle:vertical {{ background: #2B3546; border-radius: 5px; min-height: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    """


# ----------------------------------------------------------------------------
# مكوّنات
# ----------------------------------------------------------------------------
class Card(QFrame):
    def __init__(self, name="card", parent=None):
        super().__init__(parent)
        self.setObjectName(name)


class Badge(QLabel):
    """شيب صغير: نص + لون خلفية شفاف."""

    def __init__(self, text: str, color: str = C_MUTED, icon: str | None = None, parent=None):
        super().__init__(text, parent)
        self.setStyleSheet(
            f"color:{color}; background:rgba(255,255,255,0.045); border:1px solid {C_LINE};"
            f"border-radius:9px; padding:4px 10px; font-size:12px; font-weight:600;"
        )
        self.setAlignment(Qt.AlignCenter)
        self.setFixedHeight(24)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)


class Gauge(QWidget):
    """حلقة نسبة مئوية."""

    def __init__(self, size: int = 128, thickness: int = 10, parent=None):
        super().__init__(parent)
        self._size = size
        self._th = thickness
        self._value = 0.0
        self._text = ""
        self._caption = ""
        self._color = C_ACCENT
        self.setFixedSize(size, size)

    def set_value(self, pct: float, color: str | None = None, text: str | None = None):
        self._value = max(0.0, min(100.0, float(pct)))
        if color:
            self._color = color
        self._text = text if text is not None else f"{self._value:.0f}%"
        self.update()

    def set_caption(self, cap: str):
        self._caption = cap
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pad = self._th / 2 + 3
        rect = QRectF(pad, pad, self.width() - 2 * pad, self.height() - 2 * pad)
        start, span = 315.0, 270.0

        pen = QPen(QColor(C_TRACK), self._th, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(rect, int(start * 16), int(span * 16))

        pen.setColor(QColor(self._color))
        p.setPen(pen)
        p.drawArc(rect, int(start * 16), int(span * 16 * (self._value / 100.0)))

        p.setPen(QColor(C_TEXT))
        f = QFont()
        f.setFamilies(["IBM Plex Sans Arabic", "Segoe UI"])
        f.setPixelSize(int(self._size * 0.24))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        box = QRectF(0, self._size * 0.28, self.width(), self._size * 0.34)
        # النسبة تتكتب من الشمال لليمين، عشان الرقم وعلامة % ما يتقلبوش في واجهة عربية
        p.setLayoutDirection(Qt.LeftToRight)
        p.drawText(box, Qt.AlignCenter, "\u202a" + self._text + "\u202c")
        p.setLayoutDirection(self.layoutDirection())

        if self._caption:
            f2 = QFont(f)
            f2.setPixelSize(int(self._size * 0.115))
            f2.setWeight(QFont.Medium)
            p.setFont(f2)
            p.setPen(QColor(C_MUTED))
            p.drawText(QRectF(0, self._size * 0.60, self.width(), self._size * 0.2),
                       Qt.AlignCenter, self._caption)
        p.end()


class Sparkline(QWidget):
    def __init__(self, color: str = C_ACCENT, parent=None):
        super().__init__(parent)
        self._data: list[float] = []
        self._color = color
        self.setFixedHeight(44)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_data(self, data: list[float]):
        self._data = list(data)[-60:]
        self.update()

    def paintEvent(self, _):
        if len(self._data) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        n = len(self._data)
        lo, hi = min(self._data), max(self._data)
        if hi - lo < 12:
            lo, hi = max(0.0, lo - 6), min(100.0, hi + 6)
        else:
            lo, hi = 0.0, 100.0
        span = max(1.0, hi - lo)

        def ypos(v):
            v = min(hi, max(lo, v))
            return h - ((v - lo) / span) * (h - 6) - 3

        pts = [QPointF(i * w / (n - 1), ypos(v)) for i, v in enumerate(self._data)]
        path = QPainterPath(QPointF(pts[0].x(), h))
        for pt in pts:
            path.lineTo(pt)
        path.lineTo(QPointF(pts[-1].x(), h))
        path.closeSubpath()

        grad = QLinearGradient(0, 0, 0, h)
        c1 = QColor(self._color)
        c1.setAlpha(70)
        c2 = QColor(self._color)
        c2.setAlpha(0)
        grad.setColorAt(0, c1)
        grad.setColorAt(1, c2)
        p.fillPath(path, grad)

        line = QPainterPath(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        p.setPen(QPen(QColor(self._color), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line)
        p.end()


class SpaceBar(QWidget):
    """شريط مساحة، مع علامة على حد الـ15% الآمن."""

    def __init__(self, height: int = 12, parent=None):
        super().__init__(parent)
        self._pct = 0.0
        self._color = C_ACCENT
        self._mark = None
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set(self, pct_used: float, color: str | None = None, mark: float | None = None):
        self._pct = max(0.0, min(100.0, float(pct_used)))
        if color:
            self._color = color
        self._mark = mark
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        r = h / 2.0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C_TRACK))
        p.drawRoundedRect(QRectF(0, 0, self.width(), h), r, r)
        w = max(0.0, self.width() * self._pct / 100.0)
        if w > 0.5:
            p.setBrush(QColor(self._color))
            p.drawRoundedRect(QRectF(self.width() - max(w, h), 0, max(w, h), h), r, r)
        if self._mark is not None:
            x = self.width() - self.width() * self._mark / 100.0
            pen = QPen(QColor(C_TEXT), 1.6, Qt.DotLine)
            p.setPen(pen)
            p.drawLine(QPointF(x, -2), QPointF(x, h + 2))
        p.end()


class TickBox(QAbstractButton):
    """مربع اختيار مرسوم، بيتقلب مع اتجاه الواجهة."""

    def __init__(self, size: int = 22, parent=None):
        super().__init__(parent)
        self._s = size
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 1, self._s - 2, self._s - 2)
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C_ACCENT))
            p.drawRoundedRect(r, 6, 6)
            pen = QPen(QColor("#06231F"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            p.setPen(pen)
            path = QPainterPath(QPointF(r.left() + r.width() * 0.24, r.top() + r.height() * 0.52))
            path.lineTo(r.left() + r.width() * 0.43, r.top() + r.height() * 0.71)
            path.lineTo(r.left() + r.width() * 0.76, r.top() + r.height() * 0.31)
            p.drawPath(path)
        else:
            p.setPen(QPen(QColor("#3A4557"), 1.6))
            p.setBrush(QColor("transparent"))
            p.drawRoundedRect(r, 6, 6)
        p.end()


class IconTile(QWidget):
    """مربع أيقونة صغير."""

    def __init__(self, icon: str, color: str = C_ACCENT, size: int = 40, parent=None):
        super().__init__(parent)
        self._pm = svg_pixmap(icon, color, int(size * 0.5))
        self._bg = QColor(color)
        self._bg.setAlpha(28)
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._bg)
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 11, 11)
        p.drawPixmap(
            int((self.width() - self._pm.width()) / 2),
            int((self.height() - self._pm.height()) / 2),
            self._pm,
        )
        p.end()


class NavButton(QPushButton):
    """زر السايدبار — بيرسم الأيقونة بنفسه، مش معتمد على QIcon."""

    ICON = 18
    PAD = 14

    def __init__(self, text: str, icon: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("nav")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(46)
        self._icon = icon
        self._pm = svg_pixmap(icon, C_MUTED, self.ICON)

    def setChecked(self, on: bool):  # noqa: N802
        super().setChecked(on)
        self._pm = svg_pixmap(self._icon, C_ACCENT if on else C_MUTED, self.ICON)
        self.update()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x = self.width() - self.PAD - self._pm.width()
        y = int((self.height() - self._pm.height()) / 2)
        p.drawPixmap(x, y, self._pm)
        p.end()


def hline() -> QFrame:
    f = QFrame()
    f.setObjectName("hairline")
    f.setFrameShape(QFrame.NoFrame)
    return f


def label(text: str, role: str = "") -> QLabel:
    l = QLabel(text)
    if role:
        l.setProperty("role", role)
    return l


def vbox(widget: QWidget, margins=(0, 0, 0, 0), spacing: int = 0) -> QVBoxLayout:
    lay = QVBoxLayout(widget)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return lay

DEMO = False


# ----------------------------------------------------------------------------
# خيوط العمل
# ----------------------------------------------------------------------------
class ScanWorker(QThread):
    one = Signal(str, int)
    done = Signal()

    def __init__(self, targets, parent=None):
        super().__init__(parent)
        self.targets = targets
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        for t in self.targets:
            if self._stop:
                break
            try:
                size = scan_target(t)
            except Exception:
                size = 0
            self.one.emit(t.key, size)
        self.done.emit()


class CleanWorker(QThread):
    one = Signal(str, int, bool)
    done = Signal(int)

    def __init__(self, targets, parent=None):
        super().__init__(parent)
        self.targets = targets

    def run(self):
        total = 0
        for t in self.targets:
            if t.needs_admin and not is_admin():
                self.one.emit(t.key, 0, True)
                continue
            try:
                freed = clean_target(t)
            except Exception:
                freed = 0
            total += freed
            self.one.emit(t.key, freed, False)
        self.done.emit(total)


# ----------------------------------------------------------------------------
# صف التنضيف
# ----------------------------------------------------------------------------
class CleanRow(QFrame):
    changed = Signal()

    def __init__(self, target: CleanTarget, icon: str, parent=None):
        super().__init__(parent)
        self.t = target
        self.setObjectName("row")
        self.setStyleSheet(
            f"#row {{ background: transparent; border: none; border-radius: 12px; }}"
            f"#row:hover {{ background: #171E29; }}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(14)

        self.tick = TickBox()
        self.tick.toggled.connect(self._on_tick)
        lay.addWidget(self.tick, 0, Qt.AlignVCenter)

        lay.addWidget(IconTile(icon, C_ACCENT, 40), 0, Qt.AlignVCenter)

        col = QWidget()
        cl = QVBoxLayout(col)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(2)
        self.title = label(target.title, "stat")
        self.sub = label(target.subtitle, "muted")
        self.sub.setWordWrap(True)
        cl.addWidget(self.title)
        cl.addWidget(self.sub)
        lay.addWidget(col, 1)

        if target.needs_admin:
            lay.addWidget(Badge("يحتاج مسؤول", C_WARN), 0, Qt.AlignVCenter)

        self.size_lbl = label("بيتحسب…", "stat")
        self.size_lbl.setMinimumWidth(92)
        self.size_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(self.size_lbl, 0, Qt.AlignVCenter)

    def _on_tick(self, _=None):
        self.changed.emit()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.tick.setChecked(not self.tick.isChecked())
        super().mousePressEvent(ev)

    def set_size(self, size: int):
        self.t.size = size
        self.size_lbl.setText(human_size(size))
        self.size_lbl.setStyleSheet(f"color:{C_TEXT};" if size else f"color:{C_DIM};")

    def set_busy(self):
        self.size_lbl.setText("بيتحسب…")
        self.size_lbl.setStyleSheet(f"color:{C_MUTED};")

    def is_checked(self) -> bool:
        return self.tick.isChecked()


class ProcRow(QWidget):
    def __init__(self, rank: int, proc: dict, max_mem: int, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 5, 0, 5)
        lay.setSpacing(12)

        idx = label(str(rank), "dim")
        idx.setFixedWidth(16)
        idx.setAlignment(Qt.AlignCenter)
        lay.addWidget(idx)

        name = proc["name"]
        if proc.get("count", 1) > 1:
            name = f"{name}  ×{proc['count']}"
        nm = label(name, "stat")
        nm.setMinimumWidth(190)
        lay.addWidget(nm)

        bar = SpaceBar(8)
        bar.set((proc["mem"] / max_mem * 100.0) if max_mem else 0, C_ACCENT)
        lay.addWidget(bar, 1)

        mem = label(human_size(proc["mem"]), "stat")
        mem.setMinimumWidth(80)
        mem.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(mem)


class GpuRow(QWidget):
    """صف برنامج في قائمة استخدام كارت الشاشة."""

    def __init__(self, rank: int, proc: dict, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(12)

        idx = label(str(rank), "dim")
        idx.setFixedWidth(16)
        idx.setAlignment(Qt.AlignCenter)
        lay.addWidget(idx)

        name = proc["name"]
        if proc.get("count", 1) > 1:
            name = f"{name}  ×{proc['count']}"
        nm = label(name, "stat")
        nm.setMinimumWidth(140)
        lay.addWidget(nm)

        bar = SpaceBar(8)
        bar.set(proc["pct"], C_WARN)
        lay.addWidget(bar, 1)

        pct = label("\u200e" + f"{proc['pct']:.0f}%", "stat")
        pct.setMinimumWidth(46)
        pct.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        lay.addWidget(pct)


class GpuProcWorker(QThread):
    """يقرأ استخدام الكارت لكل برنامج في الخلفية عشان الواجهة ما تتعلقش."""

    done = Signal(list)

    def run(self):
        try:
            rows = gpu_processes(6)
        except Exception:
            rows = []
        self.done.emit(rows)


# ----------------------------------------------------------------------------
# صفحة الأقراص
# ----------------------------------------------------------------------------
class DrivesPage(QWidget):
    go_cleanup = Signal()

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)

        head = QHBoxLayout()
        head.setSpacing(10)
        tcol = QVBoxLayout()
        tcol.setSpacing(3)
        tcol.addWidget(label("مساحة الأقراص", "h1"))
        tcol.addWidget(label("كل قرص ومساحته الحرة، والتحديث بيحصل لما تفتح الشاشة", "sub"))
        head.addLayout(tcol)
        head.addStretch(1)
        self.refresh_btn = QPushButton("تحديث")
        self.refresh_btn.setObjectName("ghost")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.reload)
        head.addWidget(self.refresh_btn, 0, Qt.AlignTop)
        root.addLayout(head)

        self.cards_host = QWidget()
        self.cards_lay = QVBoxLayout(self.cards_host)
        self.cards_lay.setContentsMargins(0, 0, 0, 0)
        self.cards_lay.setSpacing(14)
        root.addWidget(self.cards_host)

        self.cards: list[QWidget] = []

        # ------------- صف تحت: مخلفات + الحد الآمن
        bottom = QHBoxLayout()
        bottom.setSpacing(16)

        junk = Card()
        junk.setFixedHeight(248)
        jl = QVBoxLayout(junk)
        jl.setContentsMargins(22, 18, 22, 18)
        jl.setSpacing(8)
        jt = QHBoxLayout()
        jt.addWidget(label("مخلفات تقدر تمسحها", "stat"))
        jt.addStretch(1)
        jt.addWidget(IconTile("broom", C_ACCENT, 32))
        jl.addLayout(jt)
        self.junk_lbl = label("—", "num")
        jl.addWidget(self.junk_lbl)
        self.junk_sub = label("من شاشة التنضيف، بموافقتك قبل أي مسح", "muted")
        jl.addWidget(self.junk_sub)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.junk_chips = []
        for _ in range(3):
            b = Badge("—")
            chips.addWidget(b)
            self.junk_chips.append(b)
        chips.addStretch(1)
        jl.addLayout(chips)
        jl.addSpacing(10)
        self.junk_after = label("", "muted")
        self.junk_after.setWordWrap(True)
        jl.addWidget(self.junk_after)
        jl.addStretch(1)
        btn = QPushButton("افتح التنضيف")
        btn.setObjectName("primary")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self.go_cleanup.emit)
        jl.addWidget(btn, 0, Qt.AlignRight)
        bottom.addWidget(junk, 1)

        safe = Card()
        safe.setFixedHeight(248)
        sf = QVBoxLayout(safe)
        sf.setContentsMargins(22, 18, 22, 18)
        sf.setSpacing(8)
        st = QHBoxLayout()
        st.setSpacing(8)
        st.addWidget(label("الحد الآمن", "stat"))
        st.addWidget(Badge("15%", C_WARN))
        st.addStretch(1)
        st.addWidget(IconTile("shield", C_WARN, 32))
        sf.addLayout(st)
        txt = label(
            "ويندوز محتاج مساحة فاضية عشان التحديثات والملف المؤقت. لو الفاضي قل عن "
            + L("15%") + "، الجهاز بيبطأ والبرامج بتبدأ تقفل لوحدها.",
            "muted",
        )
        txt.setWordWrap(True)
        sf.addWidget(txt)
        sf.addSpacing(2)
        self.safe_bar = SpaceBar(10)
        sf.addWidget(self.safe_bar)
        sf.addSpacing(2)
        self.need_lbl = label("", "muted")
        self.need_lbl.setWordWrap(True)
        sf.addWidget(self.need_lbl)
        sf.addStretch(1)
        srow = QHBoxLayout()
        self.safe_lbl = label("", "dim")
        srow.addWidget(self.safe_lbl)
        srow.addStretch(1)
        srow.addWidget(label("الحد " + L("15%"), "dim"))
        sf.addLayout(srow)
        bottom.addWidget(safe, 1)

        root.addLayout(bottom)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        fic = QLabel()
        fic.setPixmap(svg_pixmap("shield", C_DIM, 14))
        foot.addWidget(fic, 0, Qt.AlignTop)
        ftxt = label(
            "القراءات جاية من ويندوز مباشرة. البرنامج ما بيغيرش ولا بيمسح أي حاجة غير لما تأشر عليها بنفسك.",
            "dim",
        )
        foot.addWidget(ftxt, 1)
        root.addLayout(foot)
        root.addStretch(1)

    # ------------------------------------------------------------------
    def reload(self):
        for w in self.cards:
            self.cards_lay.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self.cards = []
        drives = self.win.drives()
        for d in drives:
            card = self._drive_card(d)
            self.cards_lay.addWidget(card)
            self.cards.append(card)
        if drives:
            d = drives[0]
            col = C_DANGER if d.free_pct < 8 else (C_WARN if d.tight else C_ACCENT)
            self.safe_bar.set(d.free_pct, col, mark=SAFE_FREE_PCT)
            self.safe_lbl.setText(
                f"الفاضي عندك {L(f'{d.free_pct:.0f}%')} "
                f"({L(human_size(d.free))} من {L(human_size(d.total))})"
            )
            need = d.total * SAFE_FREE_PCT / 100.0 - d.free
            if need > 0:
                self.need_lbl.setText(
                    "عشان توصل للحد الآمن محتاج تفك حوالي " + L(human_size(need)) + " على الأقل."
                )
            else:
                self.need_lbl.setText("انته فوق الحد الآمن، تمام.")
        self.refresh_junk()

    def refresh_junk(self):
        page = self.win.cleanup_page
        total = page.total_found if page.rows and page.total_found else None
        self.junk_lbl.setText(human_size(total) if total else "لسه بيتحسب")
        if total:
            self.junk_sub.setText("من شاشة التنضيف، بموافقتك قبل أي مسح")
        if total and self.win.drives():
            d = self.win.drives()[0]
            after = d.free + total
            pct = after / d.total * 100.0 if d.total else 0
            self.junk_after.setText(
                f"لو مسحتهم كلهم، الفاضي هيبقى {L(human_size(after))} ({L(f'{pct:.0f}%')})"
            )
        else:
            self.junk_after.setText("")
        names = {"user_temp": "مؤقتات", "recycle": "سلة المحذوفات", "wupdate": "تحديثات ويندوز"}
        for chip, key in zip(self.junk_chips, ("user_temp", "recycle", "wupdate")):
            size = None
            for r in page.rows:
                if r.t.key == key:
                    size = r.t.size
            chip.setText(f"{names[key]} {human_size(size) if size else '—'}")
            chip.setVisible(bool(total))

    def _drive_card(self, d: Drive) -> QWidget:
        card = Card()
        card.setFixedHeight(176)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(26, 16, 26, 16)
        lay.setSpacing(26)

        color = C_DANGER if d.free_pct < 8 else (C_WARN if d.tight else C_ACCENT)
        g = Gauge(124, 9)
        g.set_value(d.free_pct, color, f"{d.free_pct:.0f}%")
        g.set_caption("فاضي")
        lay.addWidget(g, 0, Qt.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(6)
        info.addStretch(1)

        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(label(f"القرص {d.root}", "h2"), 0, Qt.AlignVCenter)
        top.addWidget(Badge(d.label))
        if d.tight:
            top.addWidget(Badge("أقل من الحد الآمن", C_WARN))
        top.addStretch(1)
        info.addLayout(top)

        bar = SpaceBar(12)
        bar.set(d.used_pct, color, mark=100.0 - SAFE_FREE_PCT)
        info.addWidget(bar)

        stats = QHBoxLayout()
        stats.setSpacing(34)
        for cap, val, col in (
            ("الإجمالي", human_size(d.total), C_TEXT),
            ("المستخدم", human_size(d.used), C_TEXT),
            ("الفاضي", human_size(d.free), color),
        ):
            colw = QVBoxLayout()
            colw.setSpacing(1)
            colw.addWidget(label(cap, "dim"))
            v = label(val, "numSm")
            v.setStyleSheet(f"color:{col};")
            colw.addWidget(v)
            stats.addLayout(colw)
        stats.addStretch(1)
        info.addLayout(stats)
        if d.tight:
            warn_row = QHBoxLayout()
            warn_row.setSpacing(10)
            ic = QLabel()
            ic.setPixmap(svg_pixmap("alert", C_WARN, 16))
            warn_row.addWidget(ic, 0, Qt.AlignVCenter)
            msg = label(
                "المساحة الحرة أقل من " + L("15%") + ". فيه مخلفات تقدر تمسحها من غير ما تخسر حاجة.",
                "muted",
            )
            msg.setWordWrap(True)
            warn_row.addWidget(msg, 1)
            btn = QPushButton("روح للتنضيف")
            btn.setObjectName("primary")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(self.go_cleanup.emit)
            warn_row.addWidget(btn, 0, Qt.AlignVCenter)
            info.addLayout(warn_row)

        info.addStretch(1)
        lay.addLayout(info, 1)
        return card


# ----------------------------------------------------------------------------
# صفحة التنضيف
# ----------------------------------------------------------------------------
class CleanupPage(QWidget):
    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.rows: list[CleanRow] = []
        self.total_found = 0
        self.busy = False
        self.worker = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        head = QHBoxLayout()
        tcol = QVBoxLayout()
        tcol.setSpacing(3)
        tcol.addWidget(label("التنضيف", "h1"))
        tcol.addWidget(label("بنحسب الأول، وانت اللي بتختار. البرنامج ما بيمسحش حاجة لوحده.", "sub"))
        head.addLayout(tcol)
        head.addStretch(1)
        self.scan_btn = QPushButton("إعادة الحساب")
        self.scan_btn.setObjectName("ghost")
        self.scan_btn.setCursor(Qt.PointingHandCursor)
        self.scan_btn.clicked.connect(self.start_scan)
        head.addWidget(self.scan_btn, 0, Qt.AlignTop)
        root.addLayout(head)

        # ملخص
        summary = Card()
        sl = QHBoxLayout(summary)
        sl.setContentsMargins(24, 18, 24, 18)
        sl.setSpacing(24)

        c1 = QVBoxLayout()
        c1.setSpacing(1)
        c1.addWidget(label("المخلفات اللي لقيناها", "dim"))
        self.found_lbl = label("—", "num")
        c1.addWidget(self.found_lbl)
        self.found_sub = label("في 5 أماكن", "dim")
        c1.addWidget(self.found_sub)
        sl.addLayout(c1)

        div0 = QFrame()
        div0.setFixedWidth(1)
        div0.setStyleSheet(f"background:{C_LINE};")
        sl.addWidget(div0)

        c2 = QVBoxLayout()
        c2.setSpacing(1)
        c2.addWidget(label("المحدد", "dim"))
        self.sel_lbl = label("0 B", "num")
        c2.addWidget(self.sel_lbl)
        sl.addLayout(c2)

        div = QFrame()
        div.setFixedWidth(1)
        div.setStyleSheet(f"background:{C_LINE};")
        sl.addWidget(div)

        self.result_lbl = label("", "muted")
        sl.addWidget(self.result_lbl)

        sl.addStretch(1)

        self.hint_lbl = label("أشر على اللي تحب تمسحه", "dim")
        sl.addWidget(self.hint_lbl)
        sl.addSpacing(6)
        self.clean_btn = QPushButton("امسح المحدد")
        self.clean_btn.setObjectName("primary")
        self.clean_btn.setEnabled(False)
        self.clean_btn.setCursor(Qt.PointingHandCursor)
        self.clean_btn.clicked.connect(self.confirm_clean)
        sl.addWidget(self.clean_btn, 0, Qt.AlignVCenter)
        root.addWidget(summary)

        # قائمة
        list_card = Card()
        ll = QVBoxLayout(list_card)
        ll.setContentsMargins(10, 10, 10, 12)
        ll.setSpacing(0)

        for t, icon in zip(self.win.targets, ("broom", "trash", "trash", "refresh", "shield")):
            icon = {"user_temp": "broom", "win_temp": "trash", "recycle": "trash",
                    "browser": "refresh", "wupdate": "shield"}.get(t.key, "broom")
            row = CleanRow(t, icon)
            row.changed.connect(self._recount)
            ll.addWidget(row)
            self.rows.append(row)
            ll.addWidget(hline())

        root.addWidget(list_card)

        safe_card = Card("cardHi")
        sfl = QHBoxLayout(safe_card)
        sfl.setContentsMargins(18, 14, 18, 14)
        sfl.setSpacing(12)
        sfl.addWidget(IconTile("shield", C_OK, 34))
        scol = QVBoxLayout()
        scol.setSpacing(2)
        scol.addWidget(label("بنمسح محتوى الأماكن دي بس", "stat"))
        stxt = label(
            "ما بنلمسش ملفاتك الشخصية ولا البرامج ولا كلمات السر. الكاش بيتفك من غير ما تقعد "
            "تسجل دخول تاني، والمتصفح لو شغال ممكن يسيب ملفات مفتوحة.",
            "muted",
        )
        stxt.setWordWrap(True)
        scol.addWidget(stxt)
        sfl.addLayout(scol, 1)
        root.addWidget(safe_card)

        note = QHBoxLayout()
        note.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(svg_pixmap("lock", C_DIM, 15))
        note.addWidget(ic, 0, Qt.AlignTop)
        msg = label(
            "الملفات اللي محتاجة صلاحيات مسؤول بتتخطى لو البرنامج مش شغال كمسؤول. "
            "وكاش المتصفح بيتفك أكتر لو البرنامج قافل وقت المسح.",
            "dim",
        )
        msg.setWordWrap(True)
        note.addWidget(msg, 1)
        root.addLayout(note)
        root.addStretch(1)

    # ---------------------------------------------------------------- scan
    def start_scan(self):
        if self.busy:
            return
        self.busy = True
        self.total_found = 0
        self.result_lbl.setText("")
        self.found_lbl.setText("…")
        for r in self.rows:
            r.tick.setChecked(False)
            r.tick.setEnabled(False)
            r.set_busy()
        self.scan_btn.setEnabled(False)
        self._recount()

        if DEMO:
            self.total_found = 0
            for r in self.rows:
                size = Demo.SIZES.get(r.t.key, 0)
                r.set_size(size)
                self.total_found += size
            self._finish_scan()
            return

        self.worker = ScanWorker(self.win.targets)
        self.worker.one.connect(self._on_scan_one)
        self.worker.done.connect(self._finish_scan)
        self.worker.start()

    def _on_scan_one(self, key: str, size: int):
        for r in self.rows:
            if r.t.key == key:
                r.set_size(size)
        self.total_found += size
        self.found_lbl.setText(human_size(self.total_found))

    def _finish_scan(self):
        self.busy = False
        self.scan_btn.setEnabled(True)
        self.found_lbl.setText(human_size(self.total_found))
        for r in self.rows:
            r.tick.setEnabled(True)
        self._recount()
        self.win.on_scan_done(self.total_found)

    # --------------------------------------------------------------- clean
    def _recount(self):
        sel = sum(r.t.size or 0 for r in self.rows if r.is_checked())
        n = sum(1 for r in self.rows if r.is_checked())
        self.sel_lbl.setText(human_size(sel) if n else "0 B")
        self.clean_btn.setEnabled(n > 0 and not self.busy)
        self.clean_btn.setText(f"امسح المحدد ({n})" if n else "امسح المحدد")

    def confirm_clean(self):
        picked = [r for r in self.rows if r.is_checked()]
        if not picked:
            return
        dlg = ConfirmDialog([(r.t.title, r.t.size or 0, r.t.needs_admin and not is_admin()) for r in picked],
                            parent=self.win)
        if dlg.exec() != QDialog.Accepted:
            return
        self._run_clean([r.t for r in picked])

    def _run_clean(self, targets):
        self.busy = True
        self.clean_btn.setEnabled(False)
        self.scan_btn.setEnabled(False)
        for r in self.rows:
            if r.t in targets:
                r.tick.setEnabled(False)
        if DEMO:
            freed = sum(Demo.SIZES.get(t.key, 0) for t in targets)
            self._on_clean_done(freed)
            return
        self.cleaner = CleanWorker(targets)
        self.cleaner.done.connect(self._on_clean_done)
        self.cleaner.start()

    def _on_clean_done(self, freed: int):
        self.busy = False
        self.scan_btn.setEnabled(True)
        if freed:
            self.result_lbl.setText(f"اتفك {human_size(freed)}")
            self.result_lbl.setStyleSheet(f"color:{C_OK}; font-weight:600;")
        else:
            self.result_lbl.setText("ما اتفكش حاجة، الملفات يمكن مستخدمة دلوقتي")
            self.result_lbl.setStyleSheet(f"color:{C_WARN};")
        self.start_scan()


# ----------------------------------------------------------------------------
# صفحة صحة الجهاز
# ----------------------------------------------------------------------------
class HealthPage(QWidget):
    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.tick = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        head = QHBoxLayout()
        tcol = QVBoxLayout()
        tcol.setSpacing(3)
        tcol.addWidget(label("صحة الجهاز", "h1"))
        tcol.addWidget(label("قراءة حية للمعالج والذاكرة وكارت الشاشة، بتتحدث كل ثانيتين", "sub"))
        head.addLayout(tcol)
        head.addStretch(1)
        self.stamp = label("", "dim")
        head.addWidget(self.stamp, 0, Qt.AlignTop)
        root.addLayout(head)

        cards = QHBoxLayout()
        cards.setSpacing(16)

        # ------- المعالج
        cpu_card = Card()
        cl = QVBoxLayout(cpu_card)
        cl.setContentsMargins(20, 18, 20, 16)
        cl.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(IconTile("chip", C_ACCENT, 34))
        top.addSpacing(6)
        top.addWidget(label("المعالج", "stat"))
        top.addStretch(1)
        cl.addLayout(top)
        self.cpu_gauge = Gauge(120, 10)
        self.cpu_gauge.set_caption("استخدام")
        cl.addWidget(self.cpu_gauge, 0, Qt.AlignHCenter)
        self.cpu_spark = Sparkline(C_ACCENT)
        cl.addWidget(self.cpu_spark)
        self.cpu_note = label("", "dim")
        self.cpu_note.setAlignment(Qt.AlignLeft)
        cl.addWidget(self.cpu_note)
        cpu_card.setMinimumHeight(272)
        cards.addWidget(cpu_card, 1)

        # ------- الذاكرة
        ram_card = Card()
        rl = QVBoxLayout(ram_card)
        rl.setContentsMargins(20, 18, 20, 16)
        rl.setSpacing(8)
        top2 = QHBoxLayout()
        top2.addWidget(IconTile("ram", "#8B7CF6", 34))
        top2.addSpacing(6)
        top2.addWidget(label("الذاكرة", "stat"))
        top2.addStretch(1)
        rl.addLayout(top2)
        self.ram_gauge = Gauge(120, 10)
        self.ram_gauge.set_caption("مستخدم")
        rl.addWidget(self.ram_gauge, 0, Qt.AlignHCenter)
        self.ram_spark = Sparkline("#8B7CF6")
        rl.addWidget(self.ram_spark)
        self.ram_note = label("", "dim")
        self.ram_note.setAlignment(Qt.AlignLeft)
        rl.addWidget(self.ram_note)
        ram_card.setMinimumHeight(272)
        cards.addWidget(ram_card, 1)

        # ------- كارت الشاشة
        gpu_card = Card()
        gl = QVBoxLayout(gpu_card)
        gl.setContentsMargins(20, 18, 20, 16)
        gl.setSpacing(8)
        top3 = QHBoxLayout()
        top3.addWidget(IconTile("gpu", C_WARN, 34))
        top3.addSpacing(6)
        top3.addWidget(label("كارت الشاشة", "stat"))
        top3.addStretch(1)
        gl.addLayout(top3)

        gbody = QHBoxLayout()
        gbody.setSpacing(12)
        self.gpu_gauge = Gauge(120, 10)
        self.gpu_gauge.set_caption("الحرارة")
        gbody.addWidget(self.gpu_gauge, 0, Qt.AlignHCenter)

        gcol = QVBoxLayout()
        gcol.setSpacing(9)
        gcol.addWidget(label("الاستخدام", "dim"))
        self.gpu_use = SpaceBar(9)
        gcol.addWidget(self.gpu_use)
        self.gpu_use_lbl = label("—", "stat")
        gcol.addWidget(self.gpu_use_lbl)
        gcol.addWidget(label("ذاكرة الكارت", "dim"))
        self.gpu_mem = SpaceBar(9)
        self.gpu_mem.set(0, C_WARN)
        gcol.addWidget(self.gpu_mem)
        self.gpu_mem_lbl = label("—", "dim")
        gcol.addWidget(self.gpu_mem_lbl)
        gbody.addLayout(gcol, 1)
        gl.addLayout(gbody)

        self.gpu_note = label("", "dim")
        self.gpu_note.setWordWrap(True)
        self.gpu_note.setAlignment(Qt.AlignLeft)
        gl.addWidget(self.gpu_note)
        gpu_card.setMinimumHeight(272)
        cards.addWidget(gpu_card, 1)

        root.addLayout(cards)

        bottom = QHBoxLayout()
        bottom.setSpacing(16)

        # ------- البرامج (الذاكرة)
        proc_card = Card()
        pl = QVBoxLayout(proc_card)
        pl.setContentsMargins(22, 16, 22, 14)
        pl.setSpacing(2)
        ph = QHBoxLayout()
        ph.addWidget(label("أكتر البرامج واخدة من الذاكرة", "h2"))
        ph.addStretch(1)
        ph.addWidget(label("الذاكرة المستخدمة لكل برنامج", "dim"))
        pl.addLayout(ph)
        pl.addSpacing(4)
        self.proc_host = QVBoxLayout()
        self.proc_host.setSpacing(0)
        pl.addLayout(self.proc_host)
        bottom.addWidget(proc_card, 1)

        # ------- مين بيستخدم كارت الشاشة
        gpu_proc_card = Card()
        gpl = QVBoxLayout(gpu_proc_card)
        gpl.setContentsMargins(22, 16, 22, 14)
        gpl.setSpacing(2)
        gph = QHBoxLayout()
        gph.addWidget(label("مين بيستخدم كارت الشاشة", "h2"))
        gph.addStretch(1)
        gph.addWidget(label("نسبة الكارت لكل برنامج", "dim"))
        gpl.addLayout(gph)
        gpl.addSpacing(4)
        self.gpu_host = QVBoxLayout()
        self.gpu_host.setSpacing(0)
        gpl.addLayout(self.gpu_host)
        self.gpu_empty = label("بيتحسب…", "dim")
        self.gpu_empty.setWordWrap(True)
        gpl.addWidget(self.gpu_empty)
        gpl.addStretch(1)
        bottom.addWidget(gpu_proc_card, 1)

        root.addLayout(bottom, 1)

        self._cpu_hist = []
        self._ram_hist = []
        self._gpu_rows = []
        self._gpu_worker = GpuProcWorker(self)
        self._gpu_worker.done.connect(self._render_gpu_rows)

    # ------------------------------------------------------------- gpu procs
    def _render_gpu_rows(self, rows):
        self._gpu_rows = rows or []
        while self.gpu_host.count():
            item = self.gpu_host.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        if not self._gpu_rows:
            self.gpu_empty.setText(
                "مش قادر أقرأ استخدام الكارت لكل برنامج على النسخة دي من ويندوز."
            )
            self.gpu_empty.show()
            return
        self.gpu_empty.hide()
        for i, p in enumerate(self._gpu_rows, 1):
            self.gpu_host.addWidget(GpuRow(i, p))
            if i < len(self._gpu_rows):
                self.gpu_host.addWidget(hline())

    def _refresh_gpu(self):
        if DEMO:
            self._render_gpu_rows(Demo.gpu_procs())
            return
        if self._gpu_worker.isRunning():
            return
        self._gpu_worker.start()

    # ------------------------------------------------------------- refresh
    def refresh(self, demo_hist: bool = False):
        self.tick += 1
        if DEMO:
            cpu = Demo.cpu()
            ram = Demo.ram()
            procs = Demo.procs()
            gpu = Demo.gpu()
            cores = 12
            if not self._cpu_hist:
                self._cpu_hist = Demo.history(cpu, 7, 5)
                self._ram_hist = Demo.history(ram["pct"], 3.2, 9)
        else:
            cpu = psutil.cpu_percent(interval=None) if psutil else 0.0
            vm = psutil.virtual_memory() if psutil else None
            ram = {"used": vm.used, "total": vm.total, "pct": vm.percent} if vm else {"used": 0, "total": 0, "pct": 0}
            procs = top_processes(6)
            gpu = gpu_info()
            cores = psutil.cpu_count(logical=True) if psutil else 0
            self._cpu_hist = (self._cpu_hist + [cpu])[-42:]
            self._ram_hist = (self._ram_hist + [ram["pct"]])[-42:]

        cpu_col = C_OK if cpu < 70 else (C_WARN if cpu < 90 else C_DANGER)
        self.cpu_gauge.set_value(cpu, cpu_col)
        self.cpu_spark.set_data(self._cpu_hist)
        self.cpu_note.setText(f"{cores} أنوية" if cores else "")

        ram_col = C_OK if ram["pct"] < 75 else (C_WARN if ram["pct"] < 90 else C_DANGER)
        self.ram_gauge.set_value(ram["pct"], ram_col)
        self.ram_spark.set_data(self._ram_hist)
        self.ram_note.setText(f"{L(human_size(ram['used']))} من {L(human_size(ram['total']))}")

        if gpu:
            t = gpu.get("temp") or 0
            tc = C_OK if t < 70 else (C_WARN if t < 84 else C_DANGER)
            self.gpu_gauge.set_value(t, tc, f"{t:.0f}°")
            self.gpu_use.set(gpu.get("util") or 0, C_WARN)
            self.gpu_use_lbl.setText(f"{gpu.get('util', 0):.0f}%")
            tot = gpu.get("mem_total") or 1
            self.gpu_mem.set((gpu.get("mem_used") or 0) / tot * 100, C_WARN)
            self.gpu_mem_lbl.setText(
                f"{L(human_size(gpu.get('mem_used')))} من {L(human_size(gpu.get('mem_total')))}"
            )
            pw = gpu.get("power")
            self.gpu_note.setText(
                f"{L(gpu.get('name',''))} · {L(f'{pw:.0f}')} وات" if pw else gpu.get("name", "")
            )
        else:
            self.gpu_gauge.set_value(0, C_DIM, "—")
            self.gpu_use.set(0, C_DIM)
            self.gpu_use_lbl.setText("—")
            self.gpu_mem_lbl.setText("—")
            self.gpu_note.setText(L("nvidia-smi") + " مش موجود على الجهاز، فمفيش قراءة للكارت.")

        # البرامج
        while self.proc_host.count():
            item = self.proc_host.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        mx = max((p["mem"] for p in procs), default=1)
        for i, p in enumerate(procs, 1):
            self.proc_host.addWidget(ProcRow(i, p, mx))
            if i < len(procs):
                self.proc_host.addWidget(hline())

        self.stamp.setText("آخر تحديث " + time.strftime("%H:%M:%S"))

        if self.tick == 1 or self.tick % 3 == 0:
            self._refresh_gpu()


# ----------------------------------------------------------------------------
# نافذة تأكيد المسح
# ----------------------------------------------------------------------------
def _places(n: int) -> str:
    if n == 1:
        return "مكان واحد"
    if n == 2:
        return "مكانين"
    if 3 <= n <= 10:
        return f"{n} أماكن"
    return f"{n} مكان"


class ConfirmDialog(QDialog):
    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setWindowTitle("تأكيد المسح")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setModal(True)
        self.setStyleSheet(f"QDialog {{ background: {C_CARD}; border: 1px solid {C_LINE}; }}")
        self.setFixedWidth(460)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(IconTile("trash", C_DANGER, 40))
        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        tcol.addWidget(label("تأكيد المسح", "h2"))
        total = sum(s for _, s, _ in items)
        tcol.addWidget(label(f"هتمسح {human_size(total)} من {_places(len(items))}", "sub"))
        head.addLayout(tcol)
        head.addStretch(1)
        lay.addLayout(head)

        box = Card("cardHi")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(16, 12, 16, 12)
        bl.setSpacing(8)
        for name, size, blocked in items:
            r = QHBoxLayout()
            r.setSpacing(10)
            r.addWidget(label(name, "stat"))
            if blocked:
                r.addWidget(Badge("هيتخطى: محتاج مسؤول", C_WARN))
            r.addStretch(1)
            r.addWidget(label(human_size(size), "stat"))
            bl.addLayout(r)
        lay.addWidget(box)

        warn = label(
            "سلة المحذوفات بتتفضي نهائي، والملفات المؤقتة ما بترجعش. "
            "الملفات المفتوحة في برنامج شغال بتتساب زي ما هي.",
            "muted",
        )
        warn.setWordWrap(True)
        lay.addWidget(warn)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addStretch(1)
        cancel = QPushButton("إلغاء")
        cancel.setObjectName("ghost")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        ok = QPushButton("امسح")
        ok.setObjectName("danger")
        ok.setCursor(Qt.PointingHandCursor)
        ok.clicked.connect(self.accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)


# ----------------------------------------------------------------------------
# النافذة الرئيسية
# ----------------------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} · {APP_VERSION}")
        self.setWindowIcon(QIcon(svg_pixmap("pulse", C_ACCENT, 64)))
        self.setMinimumSize(1000, 620)
        self.resize(1180, 760)
        self.targets = build_targets()
        self._drives_cache = []
        self.cleanup_total = None

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---------------- السايدبار
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(232)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(16, 20, 16, 16)
        sl.setSpacing(6)

        logo = QHBoxLayout()
        logo.setSpacing(10)
        logo.addWidget(IconTile("pulse", C_ACCENT, 40))
        lc = QVBoxLayout()
        lc.setSpacing(0)
        t = label(APP_NAME, "h2")
        t.setStyleSheet("font-size:16px;")
        lc.addWidget(t)
        lc.addWidget(label(f"الإصدار {APP_VERSION}", "dim"))
        logo.addLayout(lc)
        logo.addStretch(1)
        sl.addLayout(logo)
        sl.addSpacing(22)

        self.nav_buttons = []
        for i, (txt, icon) in enumerate((("الأقراص", "drive"), ("التنضيف", "broom"), ("صحة الجهاز", "pulse"))):
            b = NavButton(txt, icon)
            b.clicked.connect(lambda _=False, idx=i: self.goto(idx))
            sl.addWidget(b)
            self.nav_buttons.append(b)

        sl.addStretch(1)

        # حالة الصلاحيات
        adm = Card("cardHi")
        al = QVBoxLayout(adm)
        al.setContentsMargins(14, 12, 14, 12)
        al.setSpacing(8)
        arow = QHBoxLayout()
        arow.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(svg_pixmap("shield", C_OK if is_admin() else C_WARN, 16))
        arow.addWidget(ic, 0, Qt.AlignTop)
        state = label("شغال كمسؤول" if is_admin() else "من غير صلاحيات مسؤول", "muted")
        state.setWordWrap(True)
        arow.addWidget(state, 1)
        al.addLayout(arow)
        if not is_admin():
            hint = label("بعض أماكن التنضيف محتاجة تشغيل البرنامج كمسؤول.", "dim")
            hint.setWordWrap(True)
            al.addWidget(hint)
            if IS_WINDOWS:
                b = QPushButton("شغّل كمسؤول")
                b.setObjectName("ghost")
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(self.elevate)
                al.addWidget(b)
        sl.addWidget(adm)

        outer.addWidget(side)

        # ---------------- المحتوى
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(30, 26, 30, 26)
        cl.setSpacing(0)
        self.stack = QStackedWidget()
        cl.addWidget(self.stack)
        outer.addWidget(content, 1)

        self.drives_page = DrivesPage(self)
        self.cleanup_page = CleanupPage(self)
        self.health_page = HealthPage(self)
        for p in (self.drives_page, self.cleanup_page, self.health_page):
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sa.setWidget(p)
            self.stack.addWidget(sa)

        self.drives_page.go_cleanup.connect(lambda: self.goto(1))

        # مؤقت الصحة
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(2000)

        self.goto(0)
        if psutil:
            psutil.cpu_percent(interval=None)
        QTimer.singleShot(250, self._first_scan)

    def closeEvent(self, ev):
        """نستنى خيط قراءة الكارت يخلص قبل ما البرنامج يقفل."""
        try:
            w = getattr(self.health_page, "_gpu_worker", None)
            if w is not None and w.isRunning():
                w.wait(2000)
        except Exception:
            pass
        super().closeEvent(ev)

    # ------------------------------------------------------------------
    def drives(self):
        if DEMO:
            return Demo.drives()
        if not self._drives_cache:
            self._drives_cache = list_drives()
        return self._drives_cache

    def _first_scan(self):
        if DEMO:
            self.cleanup_page.start_scan()
            self.drives_page.refresh_junk()
        elif not self.cleanup_page.busy and self.cleanup_page.total_found == 0:
            self.cleanup_page.start_scan()

    def on_scan_done(self, total: int):
        self.cleanup_total = total
        if self.stack.currentIndex() == 0:
            self.drives_page.refresh_junk()

    def goto(self, idx: int):
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self.nav_buttons):
            b.setChecked(i == idx)
        if idx == 0:
            self._drives_cache = []
            self.drives_page.reload()
        elif idx == 1 and not DEMO:
            if self.cleanup_page.total_found == 0 and not self.cleanup_page.busy:
                self.cleanup_page.start_scan()
        elif idx == 2:
            self.health_page.refresh()

    def _tick(self):
        if self.stack.currentIndex() == 2:
            self.health_page.refresh()

    def elevate(self):
        if relaunch_as_admin():
            QApplication.quit()


# ----------------------------------------------------------------------------
# تشغيل
# ----------------------------------------------------------------------------
def _boot_app(argv):
    global DEMO
    if "--demo" in argv:
        DEMO = True
    if "--shot" in argv and not IS_WINDOWS and not os.environ.get("DISPLAY"):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication(argv)
    app.setLayoutDirection(Qt.RightToLeft)
    app.setApplicationName(APP_NAME)
    fam = load_fonts()
    if fam:
        app.setFont(QFont(fam, 10))
    app.setStyleSheet(build_qss())
    return app


def run_shot(screen: str, out: str):
    argv = [sys.argv[0], "--demo", "--shot"]
    app = _boot_app(argv)
    if screen == "confirm":
        dlg = ConfirmDialog([
            ("ملفاتك المؤقتة", Demo.SIZES["user_temp"], False),
            ("سلة المحذوفات", Demo.SIZES["recycle"], False),
            ("مخلفات تحديثات ويندوز", Demo.SIZES["wupdate"], True),
        ])
        dlg.show()
        app.processEvents()
        dlg.adjustSize()
        app.processEvents()
        dlg.grab().save(out)
        return
    win = MainWindow()
    sz = os.environ.get("NABD_SHOT_SIZE", "")
    if "x" in sz:
        w, h = sz.lower().split("x", 1)
        win.resize(int(w), int(h))
    win.show()
    app.processEvents()
    if DEMO:
        win.cleanup_page.start_scan()
    idx = {"drives": 0, "cleanup": 1, "health": 2}.get(screen, 0)
    win.goto(idx)
    if idx == 1:
        win.cleanup_page.start_scan()
    if idx == 2:
        win.health_page.refresh()
    for _ in range(4):
        app.processEvents()
    win.grab().save(out)


def main():
    argv = sys.argv[:]
    if "--shot" in argv:
        screen = argv[argv.index("--shot") + 1]
        out = argv[argv.index("--out") + 1] if "--out" in argv else f"/tmp/{screen}.png"
        run_shot(screen, out)
        print(f"saved {out}")
        return
    if psutil is None:
        app = QApplication(argv)
        QMessageBox.critical(
            None, APP_NAME,
            "محتاج مكتبة psutil. شغّل البرنامج من ملف التشغيل run.bat وهو بينزل كل حاجة لوحده.",
        )
        sys.exit(1)
    app = _boot_app(argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
