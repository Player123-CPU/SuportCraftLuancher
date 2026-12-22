# -*- coding: utf-8 -*-
"""
PCL 风格 Minecraft 资源下载器
支持 MOD / 光影 / 材质包 / 整合包下载，兼容 PCL2 目录结构与版本隔离
"""
import sys
import os
import json
import time
import re
import math
import threading
import shutil
import shlex
import uuid
import hashlib
import subprocess
import platform
import requests
import nbtlib
from nbtlib import Byte, Short, Int, Long, Float, String, Compound, List
from pathlib import Path

from pcl_updater import (
    build_windows_update_bat,
    clear_pending_update,
    files_identical,
    launch_windows_updater,
    mark_pending_dismissed,
    read_pending_update,
    sha256_file,
    write_pending_update,
)

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QLineEdit, QComboBox, QScrollArea,
    QFrame, QSizePolicy, QProgressBar, QFileDialog, QMessageBox,
    QButtonGroup, QGraphicsEffect, QGraphicsDropShadowEffect,
    QCheckBox, QRadioButton, QTableWidget, QTableWidgetItem,
    QSpinBox, QListWidget, QListWidgetItem, QInputDialog, QHeaderView,
    QDialog, QGridLayout, QDialogButtonBox, QMenu, QToolTip, QSizeGrip,
    QPlainTextEdit, QTextBrowser, QStyle, QStyleOptionButton
)
from PySide6.QtCore import (
    Qt, QThread, QObject, QEvent, Signal, QSize, QPoint, QTimer, QUrl, Property, QRect, QRectF,
    QEasingCurve, QPropertyAnimation, QParallelAnimationGroup, QVariantAnimation
)
from PySide6.QtGui import (
    QFont, QColor, QPixmap, QIcon, QCursor, QPainter, QPainterPath,
    QDesktopServices, QBrush, QPen, QLinearGradient, QRadialGradient, QRegion, QImage,
    QShortcut, QKeySequence
)

# Windows 下所有子进程（java -version、解压/下载工具、脚本等）默认不弹黑色控制台；
# 已显式传入 creationflags 的调用（如游戏启动的 DETACHED_PROCESS）不会被覆盖。
if sys.platform == "win32":
    try:
        _ORIG_SUBPROCESS_POPEN = subprocess.Popen

        class _NoConsolePopen(_ORIG_SUBPROCESS_POPEN):
            def __init__(self, *args, **kwargs):
                kwargs.setdefault("creationflags", 0x08000000)  # CREATE_NO_WINDOW
                super().__init__(*args, **kwargs)

        subprocess.Popen = _NoConsolePopen
    except Exception:
        pass

# ============ 全局配置 ============
APP_NAME = "PCL 资源下载器"
APP_VERSION = "1.37.5"
PRIMARY_COLOR = "#0078D7"
PRIMARY_HOVER = "#1B85D9"
PRIMARY_DARK = "#0063B1"
BG_COLOR = "#F2F3F5"
CARD_BG = "#FFFFFF"
TEXT_PRIMARY = "#1B1B1B"
TEXT_SECONDARY = "#666666"
NAV_BG = "#FFFFFF"
NAV_SELECTED = "#E5F1FB"
NAV_SELECTED_BG = "#0078D7"
NAV_SELECTED_TEXT = "#FFFFFF"
NAV_HOVER = "#F0F5FA"
BORDER_COLOR = "#E5E5E5"
SCROLL_HANDLE = "#C7CBD1"
DISABLED_BTN = "#C8CCD2"
TITLE_BAR_GRADIENT = "#0078D7"

# 全局提示弹窗（QMessageBox）圆润卡片样式
MSG_BOX_QSS = f"""
QMessageBox {{
    background: {CARD_BG};
    border: 1px solid {BORDER_COLOR};
    border-radius: 16px;
    padding: 18px 20px;
}}
QMessageBox QLabel {{
    color: {TEXT_PRIMARY};
    font-size: 13px;
    spacing: 10px;
}}
QMessageBox QPushButton {{
    min-width: 92px;
    min-height: 32px;
    border: none;
    border-radius: 10px;
    padding: 0 20px;
    background: {PRIMARY_COLOR};
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 600;
}}
QMessageBox QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
QMessageBox QPushButton:pressed {{ background: {PRIMARY_DARK}; }}
QMessageBox QPushButton:disabled {{ background: {DISABLED_BTN}; }}
"""

# ============ 平台探测（Windows / Linux / macOS 跨系统适配） ============
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
# Minecraft 版本规则里的 OS 名：windows / linux / osx
MC_OS_NAME = "windows" if IS_WIN else ("osx" if IS_MAC else "linux")
# 规范架构：MC 规则用 x86_64 / arm64
_mach = platform.machine().lower()
IS_ARM = _mach in ("arm64", "aarch64", "arm")
ARCH = "arm64" if IS_ARM else "x86_64"
# Java 可执行文件名（Unix 无独立 javaw 子系统，回退 java）
JAVA_EXE = "java.exe" if IS_WIN else "java"
JAVAW_EXE = "javaw.exe" if IS_WIN else "java"
# 本机原生库后缀
NATIVE_EXT = (".dll",) if IS_WIN else (".dylib",) if IS_MAC else (".so",)
# Adoptium API 用的 os / arch 标识
ADOPTIUM_OS = "windows" if IS_WIN else ("mac" if IS_MAC else "linux")
ADOPTIUM_ARCH = "aarch64" if IS_ARM else "x64"
# natives classifier 键名与路径片段（windows / linux / osx）
NATIVES_CLASSIFIER = "windows" if IS_WIN else ("osx" if IS_MAC else "linux")
NATIVES_SLUG = "natives-" + NATIVES_CLASSIFIER
# 自动更新 Release 资产按平台匹配的后缀；本地下载文件名后缀
#
# 注意：这里刻意不收 ".zip" / ".tar.gz"。
# GitHub 会给每个 Release 自动附带 "Source code (zip)" 和 "Source code (tar.gz)"，
# 后缀与源码包完全一致。若把它们放进匹配列表，Linux/macOS 客户端可能把
# 源码包当成新版程序下载下来，替换后程序无法启动。
RELEASE_ASSET_SUFFIXES = (
    (".exe",) if IS_WIN
    else (".dmg", ".pkg", ".app") if IS_MAC
    else (".appimage", ".deb", ".rpm")
)
# 更新资产名必须以此前缀开头，避免误匹配同仓库里的其他可执行文件（如安装器、工具）
UPDATE_ASSET_PREFIX = "pcldownloader"
UPDATE_BIN_SUFFIX = ".exe" if IS_WIN else ".bin"


def _pick_release_asset(assets):
    """从 GitHub Release 资产列表里挑出当前平台的更新包。

    规则（从严到宽，命中即返回）：
      1. 文件名以 UPDATE_ASSET_PREFIX 开头，排除源码包
      2. 必须匹配当前平台（win / mac / linux 关键词），并排除其他平台资产；
         Windows 只认 .exe，macOS 认 .zip/.dmg/.pkg/.app，Linux 认含 linux 的
         可执行文件（优先不带 .tar.gz/.zip 的裸二进制）
      3. 固定文件名资产优先；多个候选时优先带 sha256 digest 的

    旧实现只按后缀白名单筛选，macOS 的 .zip 不在白名单里，导致没有固定名资产
    的 Release 会按资产列表顺序误选 Linux 二进制（或 Windows 的 .exe）。
    返回 (download_url, sha256_hex) 或 ("", "")。
    """
    plat = "win" if IS_WIN else "mac" if IS_MAC else "linux"
    plat_tokens = {
        "win": ("win", "windows"),
        "mac": ("mac", "macos", "osx", "darwin"),
        "linux": ("linux",),
    }[plat]
    other_tokens = {
        "win": ("mac", "macos", "osx", "darwin", "linux"),
        "mac": ("win", "windows", "linux"),
        "linux": ("win", "windows", "mac", "macos", "osx", "darwin"),
    }[plat]
    suffixes = {
        "win": (".exe",),
        "mac": (".zip", ".dmg", ".pkg", ".app"),
        "linux": (),
    }[plat]
    preferred_name = {
        "win": "pcldownloader.exe",
        "mac": "pcldownloader-macos.zip",
        "linux": "pcldownloader-linux",
    }[plat]
    preferred_item = ("", "")
    suffix_ok, plat_ok, suffix_weak = [], [], []
    for a in assets or []:
        aname = str(a.get("name", "") or "")
        low = aname.lower()
        if not low:
            continue
        # 硬排除 GitHub 自动生成的源码包与手工上传的源码包
        if low.startswith("source code") or "source" in low or low.startswith("src"):
            continue
        if not low.startswith(UPDATE_ASSET_PREFIX):
            continue
        has_plat = any(t in low for t in plat_tokens)
        has_other = any(t in low for t in other_tokens)
        if has_other and not has_plat:
            continue
        if plat != "win" and low.endswith(".exe"):
            # .exe 永远是 Windows 程序，macOS/Linux 不能拿它当更新包
            continue
        if plat == "win" and low.endswith((".zip", ".tar.gz", ".dmg", ".pkg")):
            continue
        digest = str(a.get("digest") or "")
        sha = ""
        if digest.lower().startswith("sha256:"):
            sha = digest.split(":", 1)[1].strip().lower()
        url = a.get("browser_download_url") or ""
        if not url:
            continue
        item = (url, sha)
        if low == preferred_name and not preferred_item[0]:
            preferred_item = item
        is_archive = low.endswith((".tar.gz", ".zip"))
        if any(low.endswith(s) for s in suffixes):
            suffix_ok.append(item)
        elif has_plat and not is_archive:
            plat_ok.append(item)
        else:
            suffix_weak.append(item)
    # 固定名资产最优先（内容与版本名资产一致，仅文件名不同）
    if preferred_item[0]:
        return preferred_item
    # 先选带校验的；都带校验则取第一个
    for bucket in (suffix_ok, plat_ok, suffix_weak):
        if not bucket:
            continue
        verified = [x for x in bucket if x[1]]
        return verified[0] if verified else bucket[0]
    return "", ""


def _fetch_release_sha256(repo, tag, asset_name):
    """从 Release 附带的 SHA256SUMS.txt 解析指定资产的 SHA256。

    GitHub Release API 的 asset 不保证返回 digest，更新校验因此常为空。
    直连失败时依次走国内加速代理；任何一步失败都返回 ""，由调用方
    安全降级为“不强制校验”，绝不因校验清单拉取失败而阻断更新。
    """
    if not repo or not tag or not asset_name:
        return ""
    base = (f"https://github.com/{repo}/releases/download/"
            f"{tag}/SHA256SUMS.txt")
    urls = [base,
            "https://ghfast.top/" + base,
            "https://gh-proxy.com/" + base,
            "https://ghproxy.net/" + base]
    want = str(asset_name).strip().lstrip("./").split("/")[-1].lower()
    for url in urls:
        try:
            resp = HTTP_SESSION.get(url, timeout=(6, 15))
            if resp.status_code != 200 or len(resp.content) < 16:
                continue
            for raw_line in resp.text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
                if not m:
                    continue
                fname = m.group(2).strip().lstrip("./").split("/")[-1].lower()
                if fname == want:
                    return m.group(1).lower()
        except Exception:
            continue
    return ""


def _is_expected_binary(path):
    """检查文件头，确认下载物是当前平台的可执行文件而非源码压缩包。

    只读前 8 个字节，开销可忽略：
      Windows -> "MZ" (PE)
      Linux   -> 0x7F 'E' 'L' 'F'
      macOS   -> Mach-O (FEEDFACE / FEEDFACF / CAFEBABE) 或 .app/.dmg 归档
    """
    try:
        with open(path, "rb") as f:
            head = f.read(8)
        if len(head) < 4:
            return False
        if IS_WIN:
            return head[:2] == b"MZ"
        if IS_LINUX:
            return head[:4] == b"\x7fELF"
        # macOS：可能是 Mach-O 可执行文件，也可能是 dmg / zip 归档
        if head[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf",
                        b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
                        b"\xca\xfe\xba\xbe"):
            return True
        return head[:4] in (b"PK\x03\x04", b"koly")
    except Exception:
        return False

# 架构别名：版本规则里 64 位可能写成 x86_64/x64，arm 写成 arm64/aarch64
_ARCH_ALIAS = {"x86_64": ("x86_64", "x64"), "arm64": ("arm64", "aarch64", "arm")}


def _arch_rule_match(arch):
    """版本规则里的架构条件是否匹配当前机器；空条件视为匹配。"""
    if not arch:
        return True
    return str(arch).lower() in _ARCH_ALIAS[ARCH]

# ============ 用户设置（按平台持久化到各自配置目录） ============
_home = Path.home()
if IS_WIN:
    CONFIG_DIR = Path(os.environ.get("APPDATA") or str(_home)) / "PCLDownloader"
elif IS_MAC:
    CONFIG_DIR = _home / "Library" / "Application Support" / "PCLDownloader"
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or str(_home / ".config")) / "PCLDownloader"
CONFIG_FILE = CONFIG_DIR / "config.json"
# 自动下载的内置 Java 运行时存放目录
RUNTIME_DIR = CONFIG_DIR / "runtime"


def _java_download_urls():
    """按当前平台返回自动下载的 JRE 候选源。

    Windows 沿用 Temurin 25 win-x64 zip（含加速代理 + 官方 API + 微软 JDK）；
    Linux / macOS 走 Adoptium 官方 API，按 os/arch 取对应 tar.gz/zip。
    """
    if IS_WIN:
        _jre = ("https://github.com/adoptium/temurin25-binaries/releases/download/"
                "jdk-25.0.5.1%2B2/OpenJDK25U-jre_x64_windows_hotspot_25.0.5.1_2.zip")
        return [
            "https://ghfast.top/" + _jre,
            "https://gh-proxy.com/" + _jre,
            "https://ghproxy.net/" + _jre,
            "https://api.adoptium.net/v3/binary/latest/25/ga/windows/x64/jre/hotspot/normal/eclipse",
            "https://aka.ms/download-jdk/microsoft-jdk-25-windows-x64.zip",
        ]
    api = (f"https://api.adoptium.net/v3/binary/latest/25/ga/"
           f"{ADOPTIUM_OS}/{ADOPTIUM_ARCH}/jre/hotspot/normal/eclipse")
    return [api]


JAVA_DOWNLOAD_URLS = _java_download_urls()


def _java_search_roots():
    """按平台返回常见 JDK/JRE 安装根目录（仅用于兜底扫描，不覆盖 JAVA_HOME / PATH）。"""
    if IS_WIN:
        return [Path(r"C:\Program Files\Java"), Path(r"C:\Program Files (x86)\Java"),
                Path(r"C:\Program Files\Eclipse Adoptium"), Path(r"C:\Program Files\Microsoft"),
                Path(r"C:\Program Files\Zulu"), Path(r"C:\Program Files\Amazon Corretto")]
    if IS_MAC:
        return [Path("/Library/Java/JavaVirtualMachines"), Path("/System/Library/Java/JavaVirtualMachines"),
                Path("/opt/homebrew/Cellar/openjdk"), Path("/usr/local/Cellar/openjdk")]
    return [Path("/usr/lib/jvm"), Path("/usr/java"), Path("/opt/java"), Path("/usr/lib64/jvm")]

# 自动更新：GitHub 仓库（owner/name），可在设置页覆盖；留空则不检查更新
UPDATE_DIR = CONFIG_DIR / "update"
UPDATE_REPO_API = "https://api.github.com/repos/{repo}/releases/latest"

CONFIG = {
    "minecraft_dir": "",        # 空则自动检测
    "theme": "light",           # tech / dark / light（首次启动默认浅色）
    "accent": "cyan",           # cyan / blue / green / purple / orange / pink
    "asset_threads": 24,        # 资源下载并发线程
    "source_mode": "auto",      # auto 智能测速 / mirror 国内镜像 / official 官方源
    "download_assets": True,    # 下载完整资源（关闭则仅核心文件，需 PCL 补全）
    "default_loader": "vanilla",  # MC 下载页默认加载器
    "retries": 2,               # 每个下载源失败后的重试次数（1-3）
    "connect_timeout": 8,       # 连接超时（秒）
    "preload_on_start": True,   # 启动时后台预加载版本清单与热门资源
    "verify_assets": True,      # 下载资源后校验 SHA1，损坏自动重下
    "prefer_mirror": True,      # 旧字段，仅用于兼容老配置，不再直接控制选源
    "memory_mb": 2048,          # 手动模式下游戏最大内存（MB）
    "memory_mode": "auto",      # auto 智能推荐 / manual 手动档位
    "speed_limit_kbps": 0,      # 下载总限速 KB/s，0 表示不限速
    # ---- 启动自定义 ----
    "game_width": 854,          # 游戏窗口宽
    "game_height": 480,         # 游戏窗口高
    "jvm_extra": "",            # 附加 JVM 参数（空格分隔，原样追加）
    "close_on_launch": False,   # 启动游戏后关闭启动器
    # ---- 背景图 ----
    "bg_enabled": False,        # 是否启用自定义背景图
    "bg_image": "",             # 背景图本地路径
    "bg_opacity": 0.35,         # 背景图不透明度 0.1–1.0
    "bg_mode": "cover",         # 填充方式：cover 封面裁切 / contain 完整适应 / stretch 拉伸填满
    "bg_scrim": 0.25,           # 背景遮罩强度 0–0.6（深色主题压黑/浅色主题提亮），保证文字可读
    "aurora_bg": True,          # 无自定义背景图时的动态极光流动背景
    "launch_glow": True,        # 首页主启动按钮的呼吸能量光效
    "bg_video_fps": 0,          # 动态壁纸绘制帧率上限：0 跟随视频原始帧率；30/45/60 可限帧省电
    "bg_vignette": True,        # 背景四角柔和暗角：提升叠在壁纸上的文字可读性
    "reduce_motion": False,     # 减少动态效果（无障碍）：关闭页面淡入/滑出与呼吸光，保留必要反馈
    "compact_layout": False,    # 简洁排版：收紧卡片留白与间距，界面更紧凑清爽
    "active_version": "",       # 启动页当前游戏版本；资源页顶部版本栏默认与它保持一致
    # ---- 下载调优（设置自由）----
    "seg_min_mb": 2,            # 分片体积阈值(MB)：≥该值才分片；小文件多连接反而更慢
    "slow_abort_kbps": 300,     # 慢源切换阈值(KB/s)：有其他源时低于此值自动换源
    # ---- 更新与内存（设置自由）----
    "auto_update_check": True,  # 启动时自动检查更新（关闭后仍可手动检查）
    "detail_cache_max": 30,     # 详情页内存缓存上限（项目数）
    "search_cache_max": 40,     # 搜索结果内存缓存上限（查询数）
    "update_repo": "Player123-CPU/SuportCraftLuancher",  # GitHub 更新仓库 owner/name，留空不检查更新
    "backup_full": False,       # 实例备份是否默认完整备份（含版本配置）
}


def load_config():
    data = {}
    try:
        if CONFIG_FILE.exists():
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    if k in CONFIG:
                        CONFIG[k] = v
    except Exception:
        pass
    # 兼容旧版「prefer_mirror」布尔：仅当老配置文件里确实有该字段、
    # 且没有显式 source_mode 时，才把旧布尔映射为镜像/官方；全新安装保留默认 auto
    if "source_mode" not in data and "prefer_mirror" in data:
        CONFIG["source_mode"] = "mirror" if data.get("prefer_mirror", True) else "official"
    if CONFIG.get("source_mode") not in ("auto", "mirror", "official"):
        CONFIG["source_mode"] = "auto"
    return CONFIG


def save_config():
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(CONFIG, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def cfg_int(key, default, lo, hi):
    """读取整型配置并钳制到 [lo, hi]，防止配置文件里的非法值影响下载"""
    try:
        v = int(CONFIG.get(key, default))
        return max(lo, min(hi, v))
    except Exception:
        return default


# 下载调优：分片体积阈值与慢源切换阈值可由设置页调整，默认保持原行为
def seg_min_size():
    """≥该体积(字节)才启用分片；小文件多连接反而更慢。"""
    return cfg_int("seg_min_mb", 2, 1, 16) << 20


def slow_abort_bps():
    """有其他候选源时，低于该速率(字节/秒)判为慢源并切换；0 表示关闭切换。"""
    return cfg_int("slow_abort_kbps", 300, 0, 5000) << 10


# ============ 内存智能推荐（参考 PCL2 / PiancraftLauncher） ============
def detect_physical_memory_mb():
    """返回整机物理内存（MB）。Windows 走 GlobalMemoryStatusEx，类 Unix 读 sysconf，失败回退 8192。"""
    try:
        if IS_WIN:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            ms = _MemStatus()
            ms.dwLength = ctypes.sizeof(_MemStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return int(ms.ullTotalPhys // (1024 * 1024))
        total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        return int(total // (1024 * 1024))
    except Exception:
        return 8192


def recommend_memory_mb(total_mb=None):
    """按整机内存分档推荐游戏最大堆内存：给系统预留至少 1.5GB，封顶 8GB。"""
    total = detect_physical_memory_mb() if total_mb is None else int(total_mb)
    usable = total - 1536
    if usable <= 1024:
        rec = 1024
    elif usable <= 1792:
        rec = 1536
    elif usable <= 2560:
        rec = 2048
    elif usable <= 3584:
        rec = 3072
    elif usable <= 5120:
        rec = 4096
    else:
        rec = 6144
    return max(512, min(rec, 8192, usable))


def resolve_memory_mb(memory_mb=None):
    """解析本次启动实际使用的内存上限：显式传入优先；自动模式按整机推荐，手动模式用配置档位。"""
    if memory_mb is not None:
        return max(512, min(16384, int(memory_mb)))
    if CONFIG.get("memory_mode", "auto") == "auto":
        return recommend_memory_mb()
    return cfg_int("memory_mb", 2048, 512, 16384)


def human_size(nbytes):
    """字节数转易读文本（B/KB/MB/GB）。"""
    try:
        n = float(nbytes or 0)
    except Exception:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} GB"


def dir_size(path):
    """递归统计目录大小（字节），不可读项按 0 计。

    用 os.scandir 而非 os.walk + Path(root)/f：scandir 的 DirEntry 已经带了
    类型和 stat 缓存，省掉每个文件一次路径拼接 + 一次额外 stat，
    在几万个文件的大型版本目录上快 3～5 倍。
    """
    total = 0
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        if ent.is_dir(follow_symlinks=False):
                            stack.append(ent.path)
                        elif ent.is_file(follow_symlinks=False):
                            total += ent.stat(follow_symlinks=False).st_size
                    except (OSError, ValueError):
                        continue
        except (OSError, ValueError):
            continue
    return total


# ============ 全局下载限速（令牌桶，0 不限速） ============
# 旧实现把 time.sleep 放在锁内：多分片并发时每个线程持锁睡眠，
# 所有连接被串行化，实际吞吐会掉到限速值的一个零头。
# 现在只把「计算需要睡多久」放在锁内，睡眠在锁外完成。
_rate_lock = threading.Lock()
_rate_bucket = {"bytes": 0.0, "ts": time.time()}


def _rate_throttle(nbytes):
    limit_bps = cfg_int("speed_limit_kbps", 0, 0, 100000) * 1024
    if limit_bps <= 0:
        return
    sleep_for = 0.0
    with _rate_lock:
        now = time.time()
        window = now - _rate_bucket["ts"]
        if window >= 1.0:
            _rate_bucket["bytes"] = 0.0
            _rate_bucket["ts"] = now
            window = 0.0
        allowed = limit_bps * window
        if _rate_bucket["bytes"] > allowed:
            sleep_for = min(1.0, (_rate_bucket["bytes"] - allowed) / limit_bps)
        _rate_bucket["bytes"] += nbytes
    if sleep_for > 0:
        time.sleep(sleep_for)


# ============ 账号体系：离线登录 + 微软正版登录 ============
ACCOUNTS_FILE = CONFIG_DIR / "accounts.json"


class AuthError(Exception):
    """账号登录/启动相关的可读错误"""


def offline_uuid(name: str) -> str:
    """离线账号 UUID：与原版离线模式一致的 Java nameUUIDFromBytes 算法（MD5 v3）"""
    digest = hashlib.md5(("OfflinePlayer:" + str(name)).encode("utf-8")).digest()
    b = bytearray(digest)
    b[6] = (b[6] & 0x0F) | 0x30   # version 3
    b[8] = (b[8] & 0x3F) | 0x80   # RFC 4122 variant
    return str(uuid.UUID(bytes=bytes(b)))


def load_accounts():
    """读取本地账号表；结构 {"current": uuid, "accounts": [...]}"""
    data = {"current": "", "accounts": []}
    try:
        if ACCOUNTS_FILE.exists():
            raw = json.loads(ACCOUNTS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data["current"] = raw.get("current", "") or ""
                data["accounts"] = raw.get("accounts") or []
    except Exception:
        pass
    if not isinstance(data["accounts"], list):
        data["accounts"] = []
    return data


def save_accounts(data):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        ACCOUNTS_FILE.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def find_account(uuid_str):
    data = load_accounts()
    for acc in data["accounts"]:
        if str(acc.get("uuid")) == str(uuid_str):
            return acc
    return None


def current_account():
    data = load_accounts()
    acc = find_account(data.get("current", ""))
    if acc is None and data["accounts"]:
        acc = data["accounts"][0]
    return acc


def upsert_account(acc):
    """新增或覆盖账号，并把它设为当前账号；返回账号 dict"""
    data = load_accounts()
    uuid_str = str(acc.get("uuid") or "")
    idx = next((i for i, a in enumerate(data["accounts"])
                if str(a.get("uuid")) == uuid_str), -1)
    if idx >= 0:
        data["accounts"][idx] = acc
    else:
        data["accounts"].append(acc)
    data["current"] = uuid_str
    save_accounts(data)
    return acc


def remove_account(uuid_str):
    data = load_accounts()
    data["accounts"] = [a for a in data["accounts"]
                        if str(a.get("uuid")) != str(uuid_str)]
    if data["current"] == str(uuid_str):
        data["current"] = data["accounts"][0].get("uuid", "") if data["accounts"] else ""
    save_accounts(data)


def select_account(uuid_str):
    data = load_accounts()
    if any(str(a.get("uuid")) == str(uuid_str) for a in data["accounts"]):
        data["current"] = str(uuid_str)
        save_accounts(data)


def make_offline_account(name: str):
    name = str(name or "").strip()
    if not name:
        raise AuthError("请输入离线昵称")
    if not re.fullmatch(r"[A-Za-z0-9_\u4e00-\u9fa5]{2,16}", name):
        raise AuthError("昵称需为 2-16 位中英文、数字或下划线")
    return {
        "type": "offline",
        "name": name,
        "uuid": offline_uuid(name),
        "mc_token": "",
        "ms_refresh": "",
        "ms_access": "",
        "expires_at": 0,
        "skin_url": "",
    }


# ---------- 微软正版登录：设备码流程 → Xbox Live → XSTS → Minecraft ----------
MS_CLIENT_ID = "4a07b708-b86d-4365-a55f-f4f23ecb85ab"
MS_SCOPE = "XboxLive.signin offline_access openid profile email"
MS_DEVICE_CODE_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode"
MS_TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
XBL_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_AUTH_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MC_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"

_XSTS_ERRORS = {
    2148916233: "该账号没有 Xbox Live 档案，请先在 xbox.com 注册后重试",
    2148916235: "该账号已被 Xbox Live 封禁",
    2148916236: "该账号需要成年身份验证",
    2148916238: "该账号未满 18 岁，需要家长同意",
}


def _ms_post(url, **kw):
    return HTTP_SESSION.post(url, timeout=30, **kw)


def ms_start_device_code():
    """第一步：向微软申请设备码（用户在浏览器里登录并输入短码）"""
    try:
        r = _ms_post(MS_DEVICE_CODE_URL,
                     data={"client_id": MS_CLIENT_ID, "scope": MS_SCOPE},
                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        r.raise_for_status()
        return r.json()
    except requests.exceptions.RequestException as e:
        raise AuthError(f"无法获取登录码：{str(e)[:110]}")


def ms_poll_device_code(device, should_stop=None):
    """第二步：轮询令牌端点，等待用户在浏览器完成授权"""
    device_code = device.get("device_code")
    interval = max(int(device.get("interval", 5) or 5), 5)
    expires_in = int(device.get("expires_in", 900) or 900)
    max_attempts = max(1, expires_in // interval)
    for _ in range(max_attempts):
        if should_stop and should_stop():
            raise AuthError("登录已取消")
        try:
            r = _ms_post(MS_TOKEN_URL, data={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": MS_CLIENT_ID,
                "device_code": device_code,
            }, headers={"Content-Type": "application/x-www-form-urlencoded"})
        except requests.exceptions.RequestException:
            time.sleep(interval)
            continue
        if r.status_code == 200:
            return r.json()
        try:
            err = r.json().get("error")
            desc = r.json().get("error_description") or err
        except Exception:
            raise AuthError(f"令牌响应异常（HTTP {r.status_code}）")
        if err in ("authorization_pending", "slow_down"):
            if err == "slow_down":
                interval += 5
            time.sleep(interval)
            continue
        raise AuthError(f"登录未通过：{desc or err}")
    raise AuthError("授权超时，请在 15 分钟内完成浏览器登录")


def _xbl_exchange(ms_access_token):
    for ticket in (f"d={ms_access_token}", ms_access_token):
        try:
            r = _ms_post(XBL_AUTH_URL, json={
                "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com",
                                "RpsTicket": ticket},
                "RelyingParty": "http://auth.xboxlive.com", "TokenType": "JWT",
            }, headers={"Content-Type": "application/json", "Accept": "application/json"})
            r.raise_for_status()
            return r.json()
        except requests.exceptions.HTTPError:
            continue
    raise AuthError("Xbox Live 认证失败，请检查网络后重试")


def _xsts_exchange(xbl_token):
    try:
        r = _ms_post(XSTS_AUTH_URL, json={
            "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl_token]},
            "RelyingParty": "rp://api.minecraftservices.com/", "TokenType": "JWT",
        }, headers={"Content-Type": "application/json", "Accept": "application/json"})
        r.raise_for_status()
        return r.json()
    except requests.exceptions.HTTPError:
        try:
            body = r.json()
            xerr = body.get("XErr")
            raise AuthError(_XSTS_ERRORS.get(xerr) or body.get("Message") or "XSTS 授权失败")
        except AuthError:
            raise
        except Exception:
            raise AuthError("XSTS 授权失败（账号区域或年龄受限）")


def ms_exchange_to_account(ms_access_token, ms_refresh_token=None):
    """第三步起：Xbox Live → XSTS → 服务令牌 → 玩家档案，组装成本地账号"""
    xbl = _xbl_exchange(ms_access_token)
    xbl_token = xbl["Token"]
    user_hash = xbl["DisplayClaims"]["xui"][0]["uhs"]
    xsts = _xsts_exchange(xbl_token)
    xsts_token = xsts["Token"]

    try:
        mc = _ms_post(MC_LOGIN_URL,
                      json={"identityToken": f"XBL3.0 x={user_hash};{xsts_token}"},
                      headers={"Content-Type": "application/json"})
        mc.raise_for_status()
        mc_data = mc.json()
    except requests.exceptions.HTTPError:
        raise AuthError("Minecraft 服务登录失败（应用注册或网络受限）")

    mc_token = mc_data.get("access_token", "")
    try:
        pr = HTTP_SESSION.get(MC_PROFILE_URL,
                              headers={"Authorization": f"Bearer {mc_token}"}, timeout=30)
        if pr.status_code == 404:
            raise AuthError("该微软账号未购买 Minecraft 或尚未创建角色")
        pr.raise_for_status()
        profile = pr.json()
    except AuthError:
        raise
    except requests.exceptions.RequestException:
        raise AuthError("获取玩家档案失败，请稍后重试")

    raw_uuid = str(profile.get("id") or "")
    # 微软返回的 UUID 不带横杠，补成标准 8-4-4-4-12 格式
    if len(raw_uuid) == 32 and "-" not in raw_uuid:
        uuid_str = str(uuid.UUID(raw_uuid))
    else:
        uuid_str = raw_uuid
    skins = profile.get("skins") or []
    return {
        "type": "microsoft",
        "name": profile.get("name") or "",
        "uuid": uuid_str,
        "mc_token": mc_token,
        "ms_refresh": ms_refresh_token or "",
        "ms_access": ms_access_token,
        "xsts": xsts_token,
        "expires_at": int(time.time()) + int(mc_data.get("expires_in", 86400) or 86400),
        "skin_url": (skins[0].get("url") if skins else ""),
    }


def ms_refresh_account(refresh_token):
    """用刷新令牌静默续期，失败时抛 AuthError（需重新走设备码登录）"""
    if not refresh_token:
        raise AuthError("缺少刷新令牌，请重新登录")
    try:
        r = _ms_post(MS_TOKEN_URL, data={
            "grant_type": "refresh_token", "client_id": MS_CLIENT_ID,
            "refresh_token": refresh_token, "scope": MS_SCOPE,
        }, headers={"Content-Type": "application/x-www-form-urlencoded"})
        r.raise_for_status()
        tok = r.json()
    except requests.exceptions.RequestException:
        raise AuthError("刷新令牌失效或网络不可用，请重新登录")
    new_refresh = tok.get("refresh_token", refresh_token)
    return ms_exchange_to_account(tok["access_token"], new_refresh)


# ============ 主题 ============
THEME_VALUES = {
    "light": {
        "BG_COLOR": "#E9F1FA", "CARD_BG": "#FFFFFF", "TEXT_PRIMARY": "#16233A",
        "TEXT_SECONDARY": "#5C6C84", "NAV_BG": "#F6FAFF", "NAV_HOVER": "#E6F0FB",
        "BORDER_COLOR": "#CBD9EA", "SCROLL_HANDLE": "#B7C7DA", "DISABLED_BTN": "#C7D3E2",
    },
    "dark": {
        "BG_COLOR": "#1E1F22", "CARD_BG": "#2B2D31", "TEXT_PRIMARY": "#E9EAEC",
        "TEXT_SECONDARY": "#9BA1A8", "NAV_BG": "#232428", "NAV_HOVER": "#2E3136",
        "BORDER_COLOR": "#3A3D43", "SCROLL_HANDLE": "#4A4D52", "DISABLED_BTN": "#3A3D43",
    },
    # 科技深空：近黑底 + 冷青强调，卡片有微弱冷色描边，整体偏“舱内仪表盘”质感
    "tech": {
        "BG_COLOR": "#0B0E14", "CARD_BG": "#141A24", "TEXT_PRIMARY": "#E6EDF7",
        "TEXT_SECONDARY": "#7F8FA6", "NAV_BG": "#0E131C", "NAV_HOVER": "#18202D",
        "BORDER_COLOR": "#1F2A3A", "SCROLL_HANDLE": "#2C3A4E", "DISABLED_BTN": "#222C3A",
    },
}

# 主题色: (主色, hover, 按下, 浅色高亮底, 深色高亮底)
ACCENTS = {
    "blue": ("#0078D7", "#1B85D9", "#0063B1", "#E5F1FB", "#2F3B4A"),
    "green": ("#00A467", "#12B97A", "#008552", "#E3F6EE", "#26382F"),
    "purple": ("#7C4DFF", "#8F67FF", "#6636D9", "#EFEAFF", "#332D4A"),
    "orange": ("#F08A24", "#FF9B3D", "#D0731A", "#FEF0E2", "#3D3226"),
    "pink": ("#E1467C", "#F05C90", "#C13368", "#FCE7EF", "#3A2830"),
    # 科技青：偏青蓝，深色底下最亮眼
    "cyan": ("#00C2D1", "#2FD8E5", "#009BA8", "#E0F9FB", "#173B40"),
}

# ============ 设计令牌（统一体系；亮色/深色共用同一套圆角、间距、层级、动画规则） ============
# 字体栈：优先中英文等宽/几何无衬线，Windows 上 Consolas 有很好的技术感
FONT_UI = '"HarmonyOS Sans SC", "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif'
FONT_MONO = '"JetBrains Mono", "Cascadia Code", "Consolas", "SF Mono", monospace'

# --- 圆角档位：窗口 > 大面板 > 卡片 > 按钮/输入 > 小标签，全站不混用直角/碎圆角 ---
RADIUS_XS = 6
RADIUS_SM = 8
RADIUS_MD = 12
RADIUS_LG = 16
WINDOW_RADIUS = 18          # 主窗口四角圆角半径（主流软件窗体质感）
RADIUS_BUTTON = RADIUS_SM
RADIUS_INPUT = RADIUS_SM
RADIUS_CARD = RADIUS_MD
RADIUS_PANEL = RADIUS_LG

# --- 间距档位 ---
SP_XS, SP_SM, SP_MD, SP_LG, SP_XL = 4, 8, 12, 16, 20

# --- 字号层级：辅助 > 正文 > 小节 > 标题 > 大标题 ---
FS_CAP, FS_SM, FS_BODY, FS_MD, FS_TITLE, FS_H = 10, 11, 12, 13, 14, 16

# --- 动画时长（ms）：快速反馈 / 普通过渡 / 弹性 / 慢速 ---
DUR_FAST, DUR_NORMAL, DUR_SPRING, DUR_SLOW = 100, 160, 280, 420
ANIM_FAST, ANIM_NORMAL, ANIM_SLOW = DUR_FAST, DUR_SPRING, DUR_SLOW  # 旧名别名，保持兼容
SPRING_MAX_SCALE = 1.06     # 弹性回弹上限，scale 不得超过 1.06

# --- 缓动曲线键名（映射到 QEasingCurve，见下方 EASING） ---
EASE_STD = "std"            # 普通过渡 cubic-bezier(0.25, 0.8, 0.25, 1)
EASE_LIGHT = "light"        # 轻微弹性 cubic-bezier(0.34, 1.56, 0.64, 1)
EASE_TECH = "tech"          # 科技微弹 cubic-bezier(0.2, 0.9, 0.3, 1.2)
EASE_ENTER = "enter"        # 弹性进入 cubic-bezier(0.3, 1.6, 0.5, 1)

# --- 磨砂材质层级（透明度档位；Qt 无 CSS backdrop-filter，用分层半透明填充等效磨砂） ---
# 每组 (浅色主题 alpha, 深色主题 alpha)，按层级固定，不允许组件随手写不同数值
MAT_ALPHA = {
    "nav":      (140, 34),    # 高透磨砂：标题栏 / 侧边导航 / 顶部栏，明显透出背景
    "panel":    (168, 84),    # 普通卡片 / 列表项 / 分区容器，中等磨砂
    "overlay":  (220, 168),   # 弹窗 / 菜单 / tooltip / 输入框，更实以保证文字清晰
    "button":   (96, 48),     # 按钮 / 开关 / 选中项等交互元素的半透明底
}

# --- 柔和投影层级（QSS 不支持 box-shadow，预留阴影参数供自绘/后续原生实现使用） ---
SHADOW_CARD = "0 2px 8px rgba(0,0,0,0.10)"
SHADOW_MENU = "0 6px 20px rgba(0,0,0,0.18)"
SHADOW_DIALOG = "0 12px 36px rgba(0,0,0,0.26)"


def _hex_to_rgb(h):
    """#RRGGBB -> (r, g, b)，非法输入回退白色。"""
    try:
        s = str(h).lstrip("#")
        if len(s) == 3:
            s = "".join(c * 2 for c in s)
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except Exception:
        return (255, 255, 255)


def apply_theme(theme=None, accent=None):
    """把主题与主题色写入全局颜色常量（必须在创建界面之前调用）"""
    global PRIMARY_COLOR, PRIMARY_HOVER, PRIMARY_DARK, BG_COLOR, CARD_BG
    global TEXT_PRIMARY, TEXT_SECONDARY, NAV_BG, NAV_SELECTED, NAV_HOVER
    global BORDER_COLOR, TITLE_BAR_GRADIENT, NAV_SELECTED_BG, NAV_SELECTED_TEXT

    theme = theme or CONFIG.get("theme", "light")
    accent = accent or CONFIG.get("accent", "cyan")
    if theme not in THEME_VALUES:
        theme = "light"
    if accent not in ACCENTS:
        accent = "cyan"

    vals = THEME_VALUES[theme]
    for key, val in vals.items():
        globals()[key] = val

    p, ph, pd, light_hl, dark_hl = ACCENTS[accent]
    PRIMARY_COLOR, PRIMARY_HOVER, PRIMARY_DARK = p, ph, pd
    TITLE_BAR_GRADIENT = p
    NAV_SELECTED = light_hl if theme == "light" else dark_hl
    # 科技主题下高亮底需要带一点主题色倾向，纯灰会显得脏
    if theme == "tech":
        rgb = _hex_to_rgb(p)
        NAV_SELECTED = _rgba(rgb[0], rgb[1], rgb[2], 30)
    NAV_SELECTED_BG = p
    NAV_SELECTED_TEXT = "#FFFFFF"
    return theme, accent


# ============ 背景透明 / 磨砂面板配色 ============
def _bg_on():
    """是否启用了有效的自定义背景（静态图或动态视频）。"""
    return bool(CONFIG.get("bg_enabled") and CONFIG.get("bg_image"))


# 支持作为动态壁纸的视频扩展名（GIF 仍走静态图片解码，避免后端兼容差异）
BG_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v", ".ogv", ".3gp"}
BG_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

# 最近一次动态壁纸播放错误（中文），由 _BgWidget 写入、设置页读取展示；空串表示正常
_BG_VIDEO_ERR = ""


def _is_video_bg(path):
    """根据扩展名判断背景路径是否为视频。"""
    try:
        return bool(path) and Path(str(path)).suffix.lower() in BG_VIDEO_EXTS
    except Exception:
        return False


def _video_exc_cn(exc):
    """把启动阶段抛出的英文异常按关键词翻译成中文说明。"""
    s = str(exc or "").lower()
    if any(k in s for k in ("no such file", "not found", "cannot open", "could not open",
                            "open file", "invalid data", "moov", "corrupt", "does not exist")):
        return "视频文件无法打开或已损坏，请确认文件存在、未被移动或删除，或换用 H.264 编码的 MP4。"
    if any(k in s for k in ("permission", "access denied", "unauthorized")):
        return "没有权限读取该视频文件，请检查文件权限或换一个目录。"
    if any(k in s for k in ("format", "codec", "decode", "unsupported", "invalid media", "demux")):
        return "视频编码或容器格式不受支持，请转换为 H.264 编码的 MP4 后重试。"
    return "动态壁纸启动失败，请换用 H.264 编码的 MP4，或改用静态图片。"


def _video_error_cn(err, err_str=""):
    """把 QMediaPlayer 的错误枚举/文本映射为中文说明，避免用户只看到英文报错。"""
    msg = str(err_str or "").strip()
    try:
        from PySide6.QtMultimedia import QMediaPlayer as _QMP
        mapping = {
            _QMP.ResourceError: "视频文件无法读取或已损坏，请换一个文件（推荐 H.264 编码的 MP4）。",
            _QMP.FormatError: "视频编码或容器格式不受支持，请转换为 H.264 编码的 MP4 后重试。",
            _QMP.NetworkError: "视频加载失败：网络或文件路径异常，请确认文件未被移动或删除。",
            _QMP.AccessDeniedError: "没有权限读取该视频文件，请检查文件权限或换一个位置。",
            _QMP.ServiceMissingError: "系统缺少视频播放组件，无法播放动态壁纸；可改用静态图片，或安装系统媒体解码组件。",
        }
        for code, text in mapping.items():
            if err == code:
                return text
    except Exception:
        pass
    # 错误文本本身是中文就直接展示；否则按关键词翻译，避免英文堆栈暴露给用户
    if msg and any("\u4e00" <= ch <= "\u9fff" for ch in msg):
        return f"动态壁纸播放失败：{msg}"
    if msg:
        return _video_exc_cn(msg)
    return "动态壁纸播放失败，请换用 H.264 编码的 MP4 或改用静态图片。"


def _is_dark_theme():
    return str(CONFIG.get("theme", "light")) in ("dark", "tech")


def _qt_alive(obj):
    """判断 Qt 对象的 C++ 底层是否仍存活。

    deleteLater() 后 Python 包装对象还在，但底层 C++ 对象已销毁，
    此时调用 setText/setValue 会抛 “Internal C++ object already deleted”。
    用 shiboken6.isValid 精确判定；拿不到 shiboken 时退化为 bool 判断。
    """
    if obj is None:
        return False
    try:
        from shiboken6 import isValid
        return isValid(obj)
    except Exception:
        return True


# 当前自定义背景的平均亮度（0–255），由 _BgWidget 加载图片时写入；None 表示无背景图。
_BG_LUM = None


def _effective_dark():
    """按钮/文字对比度应按“实际承载面”明暗决定：
    有自定义背景图时按图片平均亮度，否则按当前主题。"""
    if _bg_on() and _BG_LUM is not None:
        return _BG_LUM < 128
    return _is_dark_theme()


def _mix_hex(hex_color, target=(255, 255, 255), ratio=0.0):
    """把 hex 颜色向 target 混合 ratio（0=原色，1=target），返回 rgb 三元组。"""
    r, g, b = _hex_to_rgb(hex_color)
    tr, tg, tb = target
    return (int(r + (tr - r) * ratio),
            int(g + (tg - g) * ratio),
            int(b + (tb - b) * ratio))


def _rgba_hex(hex_color, alpha):
    r, g, b = _hex_to_rgb(hex_color)
    return f"rgba({r},{g},{b},{alpha})"


def glass_text():
    """玻璃按钮上的主文字色（随背景明暗）。"""
    return "#EAF1FB" if _effective_dark() else "#16202E"


def glass_btn_bg():
    """普通玻璃按钮的纵向渐变：顶部受光略亮、底部略暗，模拟玻璃厚度与反光。"""
    if _effective_dark():
        return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                "stop:0 rgba(255,255,255,0.16),"
                "stop:0.48 rgba(255,255,255,0.07),"
                "stop:1 rgba(255,255,255,0.035))")
    return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "stop:0 rgba(255,255,255,0.78),"
            "stop:0.5 rgba(255,255,255,0.52),"
            "stop:1 rgba(255,255,255,0.38))")


def glass_btn_hover_bg():
    if _effective_dark():
        return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                "stop:0 rgba(255,255,255,0.24),"
                "stop:0.5 rgba(255,255,255,0.12),"
                "stop:1 rgba(255,255,255,0.07))")
    return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "stop:0 rgba(255,255,255,0.92),"
            "stop:0.5 rgba(255,255,255,0.68),"
            "stop:1 rgba(255,255,255,0.52))")


def glass_btn_pressed_bg():
    if _effective_dark():
        return "rgba(255,255,255,0.06)"
    return "rgba(120,132,150,0.16)"


def glass_btn_border():
    """玻璃描边：暗面用白色低透明，亮面用中性灰，保证轮廓可见。"""
    return "rgba(255,255,255,0.22)" if _effective_dark() else "rgba(120,132,150,0.30)"


def glass_btn_hover_border():
    return _rgba_hex(PRIMARY_COLOR, 0.75)


def primary_glass_bg():
    """主操作（CTA）玻璃：主色半透渐变 + 顶部高光，保留强调色识别度。"""
    if _effective_dark():
        return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                f"stop:0 {_rgba_hex(PRIMARY_HOVER, 0.96)},"
                f"stop:0.55 {_rgba_hex(PRIMARY_COLOR, 0.92)},"
                f"stop:1 {_rgba_hex(PRIMARY_DARK, 0.92)})")
    return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            f"stop:0 {_rgba_hex(PRIMARY_HOVER, 0.92)},"
            f"stop:0.55 {_rgba_hex(PRIMARY_COLOR, 0.88)},"
            f"stop:1 {_rgba_hex(PRIMARY_DARK, 0.88)})")


def primary_glass_border():
    return "rgba(255,255,255,0.30)"


def danger_glass_bg():
    return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            "stop:0 rgba(232,17,35,0.92),stop:1 rgba(197,15,31,0.90))")


# 多彩语义按钮色板：(顶部高光, 主色, 按下深色, 文字色)
BTN_SEMANTIC = {
    "primary": ("#3B9DF6", "#0078D7", "#005A9E", "#FFFFFF"),
    "success": ("#34D399", "#16A34A", "#15803D", "#FFFFFF"),
    "warning": ("#FCD34D", "#F59E0B", "#B45309", "#3A2A00"),
    "danger":  ("#FB7185", "#E11D48", "#BE123C", "#FFFFFF"),
    "info":    ("#22D3EE", "#0891B2", "#0E7490", "#FFFFFF"),
    "ai":      ("#A78BFA", "#7C3AED", "#5B21B6", "#FFFFFF"),
}


def _btn_gradient(top, bottom):
    return ("qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            f"stop:0 {top},stop:0.55 {bottom},stop:1 {bottom})")


def color_button_qss(kind="primary", radius=RADIUS_BUTTON, padding="6px 14px",
                     font_size=FS_BODY, bold=True, soft=False):
    """生成多彩语义按钮 QSS。

    kind: primary/success/warning/danger/info/ai/ghost/default
    soft=True 时改为彩色浅底 + 彩字（次级操作），实心为强操作。
    """
    weight = "700" if bold else "500"
    dark = _effective_dark()

    if kind == "default":
        bg, hover_bg, pressed_bg = glass_btn_bg(), glass_btn_hover_bg(), glass_btn_pressed_bg()
        border, hover_border = glass_btn_border(), glass_btn_hover_border()
        color = glass_text()
    elif kind == "ghost":
        line = _rgba_hex(PRIMARY_COLOR, 0.40)
        bg = _rgba_hex(PRIMARY_COLOR, 0.10 if dark else 0.07)
        hover_bg = _rgba_hex(PRIMARY_COLOR, 0.20 if dark else 0.14)
        pressed_bg = _rgba_hex(PRIMARY_COLOR, 0.26 if dark else 0.18)
        border, hover_border = line, _rgba_hex(PRIMARY_COLOR, 0.75)
        color = PRIMARY_COLOR
    else:
        top, base, pressed, txt = BTN_SEMANTIC.get(kind, BTN_SEMANTIC["primary"])
        # 浅色下 success/warning/info 默认走“彩色玻璃”，通透且不堆实心色块；
        # primary/ai 主操作与 danger 危险操作保留实心强调，显式 soft 走软底。
        glassy = (not dark) and (not soft) and kind in ("success", "warning", "info")
        if soft or glassy:
            if dark:
                txt = top
                a0, a1, ah0, ah1, ap, bd, hbd = 0.22, 0.12, 0.32, 0.20, 0.38, 0.42, 0.75
            else:
                txt = pressed  # 深彩字，保证浅底上的对比度
                a0, a1, ah0, ah1, ap, bd, hbd = 0.17, 0.08, 0.26, 0.15, 0.30, 0.34, 0.62
            bg = (f"qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                  f"stop:0 {_rgba_hex(base, a0)},stop:1 {_rgba_hex(base, a1)})")
            hover_bg = (f"qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                        f"stop:0 {_rgba_hex(base, ah0)},stop:1 {_rgba_hex(base, ah1)})")
            pressed_bg = _rgba_hex(base, ap)
            border = _rgba_hex(base, bd)
            hover_border = _rgba_hex(base, hbd)
        else:
            bg = _btn_gradient(top, base)
            hover_bg = _btn_gradient(_lighten_hex(top, 10), _lighten_hex(base, 8))
            pressed_bg = pressed
            border = "rgba(255,255,255,0.30)"
            hover_border = "rgba(255,255,255,0.55)"
        color = txt

    return f"""
        QPushButton {{
            background: {bg};
            color: {color};
            border: 1px solid {border};
            border-radius: {radius}px;
            padding: {padding};
            font-size: {font_size}px;
            font-weight: {weight};
        }}
        QPushButton:hover {{
            background: {hover_bg};
            border: 1px solid {hover_border};
        }}
        QPushButton:pressed {{ background: {pressed_bg}; }}
        QPushButton:disabled {{
            background: {DISABLED_BTN};
            color: {TEXT_SECONDARY};
            border: 1px solid transparent;
        }}
        QPushButton:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
    """


def _lighten_hex(hex_color, amount=12):
    """把 #RRGGBB 向白色提亮 amount(0-255)，用于按钮 hover 高光。"""
    try:
        h = hex_color.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        r = min(255, r + amount); g = min(255, g + amount); b = min(255, b + amount)
        return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        return hex_color


def apply_btn(btn, kind="primary", radius=None, padding=None, font_size=None,
              bold=None, soft=False):
    """一键给按钮套用多彩语义样式（不改变 fixedHeight/尺寸属性）。"""
    try:
        btn.setStyleSheet(color_button_qss(
            kind=kind,
            radius=RADIUS_BUTTON if radius is None else radius,
            padding="6px 14px" if padding is None else padding,
            font_size=FS_BODY if font_size is None else font_size,
            bold=True if bold is None else bold,
            soft=soft))
    except Exception:
        pass


def glass_button_qss(radius=RADIUS_BUTTON, padding="6px 14px",
                     font_size=FS_BODY, variant="default", bold=False):
    """生成一套完整的玻璃按钮 QSS（default/primary/danger）。

    兼容旧调用；新代码建议直接用 color_button_qss / apply_btn。
    """
    if variant == "primary":
        return color_button_qss("primary", radius, padding, font_size, bold)
    if variant == "danger":
        return color_button_qss("danger", radius, padding, font_size, bold)
    return color_button_qss("default", radius, padding, font_size, bold)


def _rgba(r, g, b, a):
    return f"rgba({r},{g},{b},{a})"


def container_bg():
    """内容大容器底色：启用自定义背景或极光时半透明，让底层氛围透出；否则用主题底色。"""
    if _bg_on():
        return "transparent"
    if CONFIG.get("aurora_bg", True):
        # 浅色：低透蓝白压层，让淡彩极光透出又保证卡片外文字可读；深色保留压暗
        return "rgba(9,13,19,0.68)" if _is_dark_theme() else "rgba(233,241,250,0.56)"
    return BG_COLOR


def soft_surface_bg():
    """工具栏 / 状态栏等软面板底色：背景开启时完全透明，把位置留给背景图。"""
    if not _bg_on():
        return BG_COLOR
    return "transparent"


def card_surface_bg():
    """卡片底色：背景开启时为更透的半透明磨砂（按主题取白/深灰），关闭时用纯色卡片底。"""
    return _frost("panel", (255, 255, 255), (36, 38, 43), CARD_BG)


# ============ 缓动曲线映射（统一 Q 弹参数，避免各处随手选曲线） ============
EASING = {
    EASE_STD: QEasingCurve.OutCubic,      # 普通过渡
    EASE_LIGHT: QEasingCurve.OutBack,    # 轻微弹性
    EASE_TECH: QEasingCurve.OutQuart,    # 科技微弹
    EASE_ENTER: QEasingCurve.OutBack,    # 弹性进入
}
# 收敛 OutBack 默认过冲，避免滑动/进入动画“冲过头再回弹”的生硬感
for _ease_key in (EASE_LIGHT, EASE_ENTER):
    try:
        EASING[_ease_key].setOvershoot(0.7)
    except Exception:
        pass


def easing_curve(key=EASE_STD):
    return EASING.get(key, QEasingCurve.OutCubic)


# --- UI 大更新：统一动效令牌（PCL2 风格：轻、快、连贯） ---
# 页面滑出与淡入共用同一时长与曲线，避免“先跳后淡”的割裂感。
DUR_PAGE_OUT = 170     # 旧页滑出/淡出
DUR_PAGE_IN = 200      # 新页淡入/上移（略长于滑出，形成顺滑接力）
EASE_PAGE = EASE_STD   # 页面过渡统一用标准缓动，不再各处混用


def motion_enabled():
    """是否启用装饰性动效（尊重“减少动态效果”无障碍设置）。"""
    return not bool(CONFIG.get("reduce_motion", False))


def motion_duration(base_ms):
    """按动效开关返回时长；关闭动态效果时压缩到极短，保留切换反馈但不拖沓。"""
    return int(base_ms) if motion_enabled() else 60


def _frost(level, light_rgb, dark_rgb, fallback):
    """按材质层级返回半透明磨砂底色；无背景图且关闭极光时回退纯色 fallback。"""
    if not _bg_on() and not CONFIG.get("aurora_bg", True):
        return fallback
    light = not _is_dark_theme()
    rgb = light_rgb if light else dark_rgb
    alpha = MAT_ALPHA[level][0] if light else MAT_ALPHA[level][1]
    return _rgba(rgb[0], rgb[1], rgb[2], alpha)


def nav_surface_bg():
    """标题栏 / 侧边导航 / 顶部栏：高透磨砂，明显透出背景。"""
    return _frost("nav", (255, 255, 255), (20, 21, 24), NAV_BG)


def overlay_surface_bg():
    """弹窗 / 右键菜单 / 下拉菜单 / tooltip：更实的磨砂，优先保证文字与操作清晰。"""
    return _frost("overlay", (255, 255, 255), (30, 32, 37), CARD_BG)


def input_surface_bg():
    """输入框 / 下拉框 / 复选框底板：介于卡片与浮层之间，可读且不突兀。"""
    return _frost("overlay", (248, 249, 251), (34, 36, 41), CARD_BG)


def button_surface_bg():
    """按钮 / 开关 / 选中项等交互元素的半透明底色。"""
    return _frost("button", (255, 255, 255), (38, 40, 45), CARD_BG)


def nav_pill_qss():
    """侧边导航“滑动选中胶囊”的玻璃渐变 + 左侧青色发光指示条。

    选中态不再由每个按钮各自绘制（那样无法平滑滑动），而是由一个独立的
    QFrame 承载，QPropertyAnimation 在导航项之间移动它。
    """
    if _effective_dark():
        c0 = _rgba_hex(PRIMARY_COLOR, 64)
        c1 = _rgba_hex(PRIMARY_COLOR, 22)
        bd = _rgba_hex(PRIMARY_COLOR, 96)
        glow = _rgba_hex(PRIMARY_HOVER, 235)
    else:
        c0 = _rgba_hex(PRIMARY_COLOR, 42)
        c1 = _rgba_hex(PRIMARY_COLOR, 14)
        bd = _rgba_hex(PRIMARY_COLOR, 78)
        glow = _rgba_hex(PRIMARY_COLOR, 220)
    return f"""
        QFrame#navPill {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {c0}, stop:0.55 {c1}, stop:1 {c1});
            border: 1px solid {bd};
            border-left: 3px solid {glow};
            border-radius: {RADIUS_MD}px;
        }}
    """


def build_global_qss():
    """全局基础控件样式：统一圆角档位、描边、材质层级与 default/hover/pressed/focus/selected/disabled 状态。

    技术说明：Qt 没有 CSS 的 backdrop-filter，这里的“磨砂”用分层半透明填充等效；
    真实高斯模糊需要平台原生后端（Win11 Mica/Acrylic），当前未假装支持。
    各页面内联样式会覆盖对应控件，本 QSS 主要补齐原生类型的默认态、浮层与控件状态。
    """
    btn_qss = glass_button_qss()
    # 科技玻璃浮层派生色：主色半透明底/描边、青色高亮、主色渐变（下拉项/菜单项选中态）
    primary_soft = _rgba(0, 120, 215, 0.16)
    primary_line = _rgba(0, 120, 215, 0.55)
    cyan_accent = "#39E0FF"
    grad_primary = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                    "stop:0 #2F9BF2, stop:1 #0067C0)")
    return f"""
    * {{ outline: none; }}

    {btn_qss}

    QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
        background: {input_surface_bg()};
        color: {TEXT_PRIMARY};
        border: 1px solid {BORDER_COLOR};
        border-radius: {RADIUS_INPUT}px;
        padding: 5px 10px;
        min-height: 28px;
        selection-background-color: {PRIMARY_COLOR};
        selection-color: #FFFFFF;
    }}
    QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border: 1px solid {PRIMARY_HOVER}; }}
    QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
    QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ background: {BG_COLOR}; color: {TEXT_SECONDARY}; }}

    /* 多行文本/日志/浏览器：与输入框同一套玻璃材质，避免深色主题下出现白底 */
    QPlainTextEdit, QTextBrowser {{
        background: {input_surface_bg()}; color: {TEXT_PRIMARY};
        border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_INPUT}px;
        padding: 8px 10px; selection-background-color: {PRIMARY_COLOR};
        selection-color: #FFFFFF;
    }}
    QPlainTextEdit:focus, QTextBrowser:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
    QPlainTextEdit:disabled, QTextBrowser:disabled {{
        background: {BG_COLOR}; color: {TEXT_SECONDARY};
    }}
    QSpinBox::up-button, QDoubleSpinBox::up-button,
    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        width: 20px; border: none; background: transparent;
    }}
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
        background: {primary_soft};
    }}

    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox::down-arrow {{
        image: none; width: 0; height: 0;
        border-left: 4px solid transparent; border-right: 4px solid transparent;
        border-top: 5px solid {PRIMARY_COLOR}; margin-right: 8px;
    }}
    QComboBox QAbstractItemView {{
        background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
        border: 1px solid {primary_line}; border-radius: 12px; padding: 6px;
        outline: 0; selection-background-color: transparent; selection-color: #FFFFFF;
    }}
    QComboBox QAbstractItemView::item {{
        min-height: 30px; padding: 6px 12px 6px 14px; margin: 1px 2px;
        border-radius: 8px; border-left: 3px solid transparent;
        color: {TEXT_PRIMARY};
    }}
    QComboBox QAbstractItemView::item:hover {{
        background: {primary_soft}; color: {PRIMARY_COLOR};
    }}
    QComboBox QAbstractItemView::item:selected {{
        background: {grad_primary}; color: #FFFFFF;
        border-left: 3px solid {cyan_accent};
    }}
    QComboBox QAbstractItemView::item:selected:hover {{
        background: {grad_primary}; color: #FFFFFF;
    }}

    QCheckBox, QRadioButton {{ spacing: 8px; color: {TEXT_PRIMARY}; }}
    QCheckBox::indicator {{
        width: 18px; height: 18px; border-radius: {RADIUS_XS}px;
        border: 1px solid {BORDER_COLOR}; background: {input_surface_bg()};
    }}
    QCheckBox::indicator:hover {{ border: 1px solid {PRIMARY_HOVER}; }}
    QCheckBox::indicator:checked {{ background: {PRIMARY_COLOR}; border: 1px solid {PRIMARY_COLOR}; }}
    QRadioButton::indicator {{
        width: 18px; height: 18px; border-radius: 9px;
        border: 1px solid {BORDER_COLOR}; background: {input_surface_bg()};
    }}
    QRadioButton::indicator:checked {{ background: {PRIMARY_COLOR}; border: 5px solid {CARD_BG}; }}

    QMenu {{
        background: {overlay_surface_bg()}; border: 1px solid {primary_line};
        border-radius: 12px; padding: 6px;
    }}
    QMenu::item {{
        background: transparent; color: {TEXT_PRIMARY}; border-radius: 8px;
        padding: 7px 18px 7px 14px; margin: 1px 2px;
        border-left: 3px solid transparent;
    }}
    QMenu::item:hover {{ background: {primary_soft}; color: {PRIMARY_COLOR}; }}
    QMenu::item:selected {{
        background: {grad_primary}; color: #FFFFFF;
        border-left: 3px solid {cyan_accent};
    }}
    QMenu::separator {{ height: 1px; background: {BORDER_COLOR}; margin: 6px 8px; }}

    QToolTip {{
        background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
        border: 1px solid {primary_line}; border-radius: 10px;
        padding: 7px 11px; font-size: 12px;
    }}

    QScrollBar:vertical {{ width: 10px; background: transparent; margin: 4px 2px; }}
    QScrollBar::handle:vertical {{ background: {SCROLL_HANDLE}; border-radius: 5px; min-height: 30px; }}
    QScrollBar::handle:vertical:hover {{ background: {PRIMARY_COLOR}; }}
    QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 2px 4px; }}
    QScrollBar::handle:horizontal {{ background: {SCROLL_HANDLE}; border-radius: 5px; min-width: 30px; }}
    QScrollBar::handle:horizontal:hover {{ background: {PRIMARY_COLOR}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    QProgressBar {{
        border: none; background: rgba(0,0,0,0.08); border-radius: {RADIUS_SM}px;
        text-align: center; min-height: 16px;
    }}
    QProgressBar::chunk {{ background: {PRIMARY_COLOR}; border-radius: {RADIUS_SM}px; }}

    QListWidget, QTableWidget {{ background: transparent; border: none; }}
    QListWidget::item, QTableWidget::item {{ padding: 6px; border-radius: {RADIUS_SM}px; }}
    QListWidget::item:selected, QTableWidget::item:selected {{ background: {NAV_SELECTED}; color: {PRIMARY_COLOR}; }}
    QHeaderView::section {{ background: transparent; color: {TEXT_SECONDARY}; border: none; padding: 6px; }}

    QDialog, QMessageBox {{
        background: {overlay_surface_bg()}; border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_PANEL}px;
    }}
    """


MODRINTH_API = "https://api.modrinth.com/v2"
MOJANG_VERSION_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
BMCLAPI_MANIFEST = "https://bmclapi2.bangbang93.com/mc/game/version_manifest_v2.json"
MC_MANIFEST_SOURCES = [BMCLAPI_MANIFEST, MOJANG_VERSION_MANIFEST]

# ============ 网络会话与智能选源 ============
# 复用 TCP/TLS 连接，避免每个文件重新握手（明显减少首包等待）
HTTP_SESSION = requests.Session()
HTTP_SESSION.headers.update({"User-Agent": "PCLDownloader/1.0"})
# 放大连接池以匹配资源下载并发数；连接级错误自动重试 1 次，降低偶发抖动导致的失败
try:
    from requests.adapters import HTTPAdapter
    _adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=2)
    HTTP_SESSION.mount("http://", _adapter)
    HTTP_SESSION.mount("https://", _adapter)
except Exception:
    pass

# 各源实测状态：{"ok": bool|None, "ms": int|None}，None 表示尚未探测
SOURCE_PROBE = {
    "mirror": {"ok": None, "ms": None},   # BMCLAPI 国内镜像
    "official": {"ok": None, "ms": None}, # Mojang 官方源
}

# 探测用的最小请求（版本清单），两源各打一次
SOURCE_ENDPOINTS = {
    "mirror": BMCLAPI_MANIFEST,
    "official": MOJANG_VERSION_MANIFEST,
}


def probe_sources():
    """并发探测国内镜像 / 官方源的连通性与延迟，结果写入 SOURCE_PROBE。
    在后台线程调用，不阻塞界面；探测失败的源会被排在候选末尾。"""
    import threading

    def one(key, url):
        t0 = time.time()
        try:
            # 镜像节点抖动大，给更短的读取超时，快速失败而不是长时间挂起
            to = (5, 8) if key == "mirror" else (6, 10)
            r = HTTP_SESSION.get(url, timeout=to)
            r.raise_for_status()
            SOURCE_PROBE[key] = {"ok": True, "ms": int((time.time() - t0) * 1000)}
        except Exception:
            SOURCE_PROBE[key] = {"ok": False, "ms": None}

    threads = [threading.Thread(target=one, args=(k, u), daemon=True)
               for k, u in SOURCE_ENDPOINTS.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=12)


def preferred_source():
    """返回当前应优先使用的源：'mirror' / 'official'。
    auto 模式按实测延迟择优；手动模式直接服从设置；都不可达时回退镜像。"""
    mode = CONFIG.get("source_mode", "auto")
    if mode == "mirror":
        return "mirror"
    if mode == "official":
        return "official"
    m, o = SOURCE_PROBE["mirror"], SOURCE_PROBE["official"]
    if m["ok"] and o["ok"]:
        return "mirror" if (m["ms"] or 10 ** 9) <= (o["ms"] or 10 ** 9) else "official"
    if o["ok"]:
        return "official"
    if m["ok"]:
        return "mirror"
    return "mirror"


def ordered_urls(mirror, official):
    """按「自动测速 / 手动指定」决定镜像与官方地址的尝试顺序，过滤空地址并去重。"""
    mode = CONFIG.get("source_mode", "auto")
    if mode == "mirror":
        order = ["mirror", "official"]
    elif mode == "official":
        order = ["official", "mirror"]
    else:
        first = preferred_source()
        order = [first, "official" if first == "mirror" else "mirror"]
    pair = {"mirror": mirror, "official": official}
    out, seen = [], set()
    for key in order:
        u = pair.get(key)
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def fetch_first_ok(urls, timeout=(6, 12), headers=None):
    """并发请求多个候选 URL，返回首个成功的 response；全部失败返回 None。
    用于清单 / 版本 json 等首屏关键请求，避免串行先撞上慢源而卡在第一步。"""
    import threading
    urls = [u for u in urls if u]
    if not urls:
        return None
    box = {}
    lock = threading.Lock()

    def worker(u):
        try:
            r = HTTP_SESSION.get(u, headers=headers, timeout=timeout)
            r.raise_for_status()
            with lock:
                if "resp" not in box:
                    box["resp"] = r
        except Exception:
            pass

    threads = [threading.Thread(target=worker, args=(u,), daemon=True) for u in urls]
    for t in threads:
        t.start()
    deadline = time.time() + timeout[1] + 2
    while time.time() < deadline:
        if "resp" in box:
            break
        if not any(t.is_alive() for t in threads):
            break
        time.sleep(0.05)
    return box.get("resp")

# ============ 高速下载内核（实测测速 + 多连接分片 + 慢源自动切换） ============
# 说明：单个 TCP 连接很容易被 CDN / 运营商限速（常见只有几十到几百 KB/s），
# 只靠“连接延迟”选源也选不出真实带宽。这里按「实测吞吐」选源，
# 并对大文件做多连接分片并行下载，把单线程被限速的瓶颈摊平。
SEG_MIN_SIZE = 2 << 20          # ≥2MB 的文件才做分片（小文件多连接反而更慢）
SEG_DEFAULT = 8                 # 默认分片数（等于并行连接数）
SLOW_ABORT_BPS = 300 << 10      # 有其他候选源时，低于 300KB/s 判为慢源并切换
SPEED_CACHE = {}                # host -> (ts, bytes_per_sec)
SPEED_TTL = 900                 # 测速结果缓存 15 分钟


def _host_of(url):
    """取 URL 的主机名（用于按源缓存测速结果）"""
    try:
        return (url.split("://", 1)[1].split("/", 1)[0].lower() or "")
    except Exception:
        return ""


def _cached_speed(url):
    rec = SPEED_CACHE.get(_host_of(url))
    if not rec:
        return None
    ttl = SPEED_TTL if rec[1] > 0 else 120   # 失败/超时源 2 分钟后允许重试
    if time.time() - rec[0] < ttl:
        return rec[1]
    return None


def _store_speed(url, bps):
    try:
        SPEED_CACHE[_host_of(url)] = (time.time(), float(bps))
        _trim_cache(SPEED_CACHE, SPEED_CACHE_MAX, drop_oldest_by_ts=True)
    except Exception:
        pass


def probe_throughput(url, headers=None, sample=256 << 10, budget=3.0):
    """实测单个 URL 的吞吐（字节/秒）：只读前 sample 字节，超时即停止。
    与延迟探测不同，这里测的是真实带宽，能识别“延迟低但被限速”的源。"""
    h = dict(headers or {})
    h["Range"] = f"bytes=0-{sample - 1}"
    t0 = time.time()
    got = 0
    try:
        with HTTP_SESSION.get(url, stream=True, headers=h, timeout=(5, 6)) as r:
            if r.status_code not in (200, 206):
                return None
            for chunk in r.iter_content(65536):
                got += len(chunk)
                if got >= sample or time.time() - t0 > budget:
                    break
    except Exception:
        return None
    dt = max(time.time() - t0, 0.001)
    if got < 8192:
        return None
    bps = got / dt
    _store_speed(url, bps)
    return bps


def rank_urls_by_speed(urls, headers=None, probe=True):
    """按实测吞吐给候选源排序；已知缓存的不重复探测，全部失败则保持原顺序。"""
    import threading
    urls = [u for u in urls if u]
    if len(urls) <= 1:
        return urls
    speeds = {}
    to_probe = []
    for u in urls:
        c = _cached_speed(u)
        if c is not None:
            speeds[u] = c
        elif probe:
            to_probe.append(u)
    if to_probe:
        lock = threading.Lock()

        def one(u):
            bps = probe_throughput(u, headers=headers)
            with lock:
                if bps:
                    speeds[u] = bps

        threads = [threading.Thread(target=one, args=(u,), daemon=True) for u in to_probe]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=6)
    if not speeds:
        return urls
    return sorted(urls, key=lambda u: -speeds.get(u, 0.0))


def _remote_size(url, headers=None, timeout=60):
    """探测远端文件大小与是否支持 Range。返回 (size, supports_range)。

    注意：HEAD 拿到 200 + Content-Length 并不代表服务器支持 Range，
    这里统一用一次 `Range: bytes=0-1` 的 GET 来同时确定大小和分片能力，
    避免大文件被误判为不可分片而退化成单连接下载。
    """
    h = dict(headers or {})
    to = (8, min(int(timeout or 30), 15))
    h["Range"] = "bytes=0-1"
    try:
        with HTTP_SESSION.get(url, stream=True, headers=h, timeout=to,
                              allow_redirects=True) as r:
            if r.status_code == 206:
                cr = r.headers.get("Content-Range") or ""
                if "/" in cr:
                    tot = cr.rsplit("/", 1)[1].strip()
                    if tot.isdigit():
                        return int(tot), True
            elif r.status_code == 200:
                # 服务器忽略了 Range：只能整包下载，用 Content-Length 当大小
                cl = r.headers.get("Content-Length")
                if cl and cl.isdigit():
                    return int(cl), False
    except Exception:
        pass
    return 0, False


class _Cancelled(Exception):
    pass


def _stream_download(url, dest, headers=None, timeout=60, on_progress=None,
                     cancel_check=None, low_speed_abort=0):
    """单连接下载（带 .part 断点续传 + 截断校验 + 慢源主动放弃）。
    low_speed_abort>0 时，若开头 3 秒实测吞吐低于该值则抛 _Cancelled 以便切换源。"""
    tmp = dest.with_name(dest.name + ".part")
    existing = tmp.stat().st_size if tmp.exists() else 0
    for attempt in range(2):
        h = dict(headers or {})
        if existing > 0:
            h["Range"] = f"bytes={existing}-"
        t0 = time.time()
        got = 0
        last_cb = 0.0  # 进度回调节流：高速下载时避免每 128KB 一次跨线程 UI 刷新
        read_to = min(int(timeout or 30), 20)   # 单块读超时，卡死源快速失败
        with HTTP_SESSION.get(url, stream=True, headers=h, timeout=(8, read_to)) as r:
            # 本地残留 .part 比远端文件还大（例如更新包换了版本/大小），续传 Range
            # 越界会得到 416；删掉旧临时块并立刻从头重下一次，否则本轮所有源都会
            # 因同一个坏 .part 反复失败，用户必须手动重试才能恢复。
            if r.status_code == 416 and existing > 0 and attempt == 0:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                existing = 0
                continue
            r.raise_for_status()
            append = r.status_code == 206 and existing > 0
            if not append:
                existing = 0
            clen = r.headers.get("Content-Length")
            # 注意：206 响应里 Content-Length 是「本次剩余长度」，不是文件总长。
            # 旧代码把它当总长算进度，续传时进度条会从 0 跳到 100% 再回退。
            remaining = int(clen) if clen and clen.isdigit() else None
            total = (existing + remaining) if remaining is not None else None
            with open(tmp, "ab" if append else "wb") as f:
                for chunk in r.iter_content(131072):
                    if not chunk:
                        continue
                    if cancel_check and cancel_check():
                        raise _Cancelled()
                    _rate_throttle(len(chunk))
                    f.write(chunk)
                    got += len(chunk)
                    if on_progress:
                        now = time.time()
                        if now - last_cb >= 0.12:
                            last_cb = now
                            try:
                                on_progress(existing + got, total)
                            except Exception:
                                pass
                    # 慢源早退：只看已下载量是否还明显小于本次应下载量，
                    # 不依赖「剩余总量」——续传时 remaining 可能只有几十 KB，
                    # 用旧条件会永远进不来，慢源就一直挂着不切。
                    if low_speed_abort and remaining and got < remaining:
                        el = time.time() - t0
                        if el >= 3.0 and got / el < low_speed_abort:
                            raise _Cancelled("slow")
                        if el >= 6.0 and got / el < low_speed_abort * 0.6:
                            raise _Cancelled("slow")
            if remaining is not None and got < remaining:
                raise IOError(f"truncated {got}/{remaining}")
            if on_progress:
                try:
                    on_progress(existing + got, existing + (remaining if remaining is not None else got))
                except Exception:
                    pass
        if low_speed_abort:
            el = max(time.time() - t0, 0.001)
            if got / el >= low_speed_abort:
                _store_speed(url, got / el)
        if tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, dest)
            return True
        return False
    return False


def _segment_download(url, dest, size, headers=None, timeout=60, on_progress=None,
                      cancel_check=None, segments=None, low_speed_abort=0):
    """多连接分片并行下载：把文件切成 N 段，N 个线程各写自己的 .part。"""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    segments = int(segments or cfg_int("dl_segments", SEG_DEFAULT, 1, 16))
    segments = max(1, min(segments, max(1, size // (256 << 10))))
    part_dir = dest.with_name(dest.name + ".parts")
    part_dir.mkdir(parents=True, exist_ok=True)

    bounds = []
    # 按「商 + 余数」均分：前 rem 片各多 1 字节，保证任意两片长度差 ≤ 1。
    # 旧实现用 size//segments 固定步长，余数全丢给最后一片，
    # 最后一片可能比别的大好几 MB，成为整体完成时间的瓶颈。
    base = size // segments
    rem = size % segments
    start = 0
    for i in range(segments):
        length = base + (1 if i < rem else 0)
        if length <= 0:
            continue
        end = start + length - 1
        bounds.append((len(bounds), start, end))
        start = end + 1
    segments = len(bounds)

    lock = threading.Lock()
    state = {"bytes": 0, "done": 0, "failed": 0, "inflight": 0,
             "last_io": time.time(), "aborted": False}
    t0 = time.time()
    # 卡死看门狗：分片连接看似有 read timeout，但若代理/源以极慢速度续命（每 20s 滴 1 字节）、
    # 或某次 TLS/代理握手卡在底层阻塞调用里，iter_content 可能长时间不返回，
    # as_completed 会一直等那个分片 → 整个更新界面永远停在“正在下载新版本…”。
    # 主循环每秒检查一次「最后一次收到数据」的时间，超过死线就把 state 标记为 aborted
    # 并提前放弃本轮：返回 False 保留 .parts，由 fast_download 换源续传。
    # 注意：卡在底层 recv 的工作线程无法被强杀，这里只做逻辑放弃（不等它），
    # 该线程会在下一次可读/写或连接超时后自行退出。
    # 并提前放弃本轮：返回 False 保留 .parts，由 fast_download 换源续传。
    stall_limit = max(45, min(int(timeout or 60), 90))   # 无任何新字节的最长容忍时间（秒）
    overall_limit = max(300, int(timeout or 60) * 6)     # 无论是否还有进度，单源总时长上限（秒）
    try:
        if float(os.environ.get("PCL_SEG_STALL", "") or 0) > 0:
            stall_limit = float(os.environ["PCL_SEG_STALL"])
    except Exception:
        pass

    def _report(force=False):
        if not on_progress:
            return
        with lock:
            if not force:
                now = time.time()
                if now - state.get("_last", 0) < 0.25:
                    return
                state["_last"] = now
            snap = state["bytes"] + state.get("inflight", 0)
        try:
            on_progress(min(snap, size), size)
        except Exception:
            pass

    def worker(bound):
        idx, start, end = bound
        want = end - start + 1
        pf = part_dir / f"{idx}.part"
        have = pf.stat().st_size if pf.exists() else 0
        if have > want:
            # 上次残留的分片比本次区间还长（例如更新包换了版本/大小），
            # 不能当作“已完成分片”直接合并，否则合并体积不匹配会反复失败。
            try:
                pf.unlink()
            except OSError:
                pass
            have = 0
        if have == want:
            with lock:
                state["bytes"] += want
                state["done"] += 1
                state["last_io"] = time.time()
            return True
        with lock:
            state["bytes"] += have
            state["last_io"] = time.time()
        return _seg_worker_body(idx, start, end, want, pf, have)

    def _seg_worker_body(idx, start, end, want, pf, have):
        hs = dict(headers or {})
        hs["Range"] = f"bytes={start + have}-{end}"
        # 读间隔超时收敛到 30s：卡死的分片连接尽快释放，交给重试/换源，
        # 避免一个慢连接长时间占满并发线程拖慢整体。
        read_to = min(int(timeout or 60), 30)
        with HTTP_SESSION.get(url, stream=True, headers=hs, timeout=(8, read_to)) as r:
            if r.status_code not in (206, 200):
                raise IOError(f"range {r.status_code}")
            if r.status_code == 200 and have > 0:
                # 服务器忽略 Range、返回的是整文件而非本片段区间；
                # 追加会把全量数据拼到已有分片后造成错位/超长。丢弃坏分片并换源重试。
                try:
                    pf.unlink()
                except Exception:
                    pass
                raise IOError("range ignored: full body on resume")
            with open(pf, "ab") as f:
                local = 0   # 本地累计，避免每 128KB 抢一次全局锁
                seg_t0 = time.time()
                try:
                    for chunk in r.iter_content(131072):
                        if not chunk:
                            continue
                        if cancel_check and cancel_check():
                            raise _Cancelled()
                        if state.get("aborted"):
                            # 看门狗已判本轮卡死/超时：停止写盘，保留已写部分供下次续传
                            raise _Cancelled("stalled")
                        _rate_throttle(len(chunk))
                        f.write(chunk)
                        local += len(chunk)
                        with lock:
                            state["inflight"] = state.get("inflight", 0) + len(chunk)
                            state["last_io"] = time.time()
                        # 256KB 就把本地累计并入全局并尝试上报（_report 自带 0.25s 节流），
                        # 旧阈值 1MB 在「小文件/多分片」时（如 6MB 分 8 片每片 768KB）
                        # 永远达不到，导致下载全程进度不刷新、只能等结束才跳 100%。
                        if local >= (256 << 10):
                            with lock:
                                state["bytes"] += local
                                state["inflight"] = max(0, state.get("inflight", 0) - local)
                            local = 0
                            _report()
                        # 分片级慢源早退：有其他源时，单片实测吞吐长期低于阈值就放弃本轮换源，
                        # 不再让慢连接拖满整体（与 _stream_download 的 slow_abort 对齐）。
                        if low_speed_abort:
                            seg_el = time.time() - seg_t0
                            if seg_el >= 8.0:
                                try:
                                    got_now = pf.stat().st_size
                                except OSError:
                                    got_now = 0
                                if 0 < got_now < want and got_now / seg_el < low_speed_abort * 0.5:
                                    raise _Cancelled("slow segment")
                except BaseException:
                    # 任何异常（取消/慢源/连接断开/卡死）退出时，把已写入但未并入
                    # 全局计数的字节结算清楚，避免 inflight 泄漏使进度虚高。
                    with lock:
                        state["bytes"] += local
                        state["inflight"] = max(0, state.get("inflight", 0) - local)
                        state["last_io"] = time.time()
                    raise
                if local:
                    with lock:
                        state["bytes"] += local
                        state["inflight"] = max(0, state.get("inflight", 0) - local)
                        state["last_io"] = time.time()
        if pf.stat().st_size != want:
            # 分片大小必须与区间严格一致；超长（服务器忽略 Range 的 end 边界）
            # 同样视为坏分片并清理，避免合并后体积错位或污染后续续传。
            try:
                pf.unlink()
            except OSError:
                pass
            raise IOError(f"segment {idx} size mismatch")
        with lock:
            state["done"] += 1
        return True

    ok = True
    try:
        ex = ThreadPoolExecutor(max_workers=segments)
        try:
            futures = [ex.submit(worker, b) for b in bounds]
            # 用 as_completed 而不是 ex.map：map 按提交顺序逐个 yield，
            # 一个慢分片会把其他已完成分片的结果堵在后面，进度条看起来"卡住"；
            # as_completed 谁先完成谁先返回，取消也能更早生效。
            from concurrent.futures import as_completed, TimeoutError as _FutTimeout
            pending = set(futures)
            while pending and ok:
                if cancel_check and cancel_check():
                    ok = False
                    break
                done_set = as_completed(pending, timeout=1.0)
                try:
                    fut = next(done_set)
                except _FutTimeout:
                    # 1s 内没有分片完成：检查看门狗（是否卡死/超时）后继续等待。
                    # 注意：所有分片都已完成时绝不会走到这里（as_completed 会立即返回）。
                    now = time.time()
                    with lock:
                        since_io = now - state.get("last_io", t0)
                        aborted = state.get("aborted", False)
                    if aborted or since_io > stall_limit or now - t0 > overall_limit:
                        with lock:
                            state["aborted"] = True
                        ok = False
                        break
                    continue
                finally:
                    done_set.close()
                pending.discard(fut)
                try:
                    if not fut.result():
                        ok = False
                except _Cancelled:
                    raise
                except Exception:
                    ok = False
                if ok:
                    # 每完成一个分片也刷新一次活跃时间（已完成的跳过不计入 IO）
                    with lock:
                        state["last_io"] = time.time()
        finally:
            # 取消/卡死/超时不再等待剩余分片跑完，直接中断线程池；
            # 工作线程会在下一个 chunk 处看到 aborted/cancel 标记退出。
            with lock:
                if not ok:
                    state["aborted"] = True
            ex.shutdown(wait=False, cancel_futures=True)
            if ok:
                # 成功路径：等所有工作线程真正退出（它们已完成，几乎无等待），
                # 确保 .parts 不会再被后台线程写入后才合并/删除。
                try:
                    for _f in futures:
                        _f.result(timeout=5)
                except Exception:
                    pass
            else:
                # 失败路径：等少量时间让在跑的分片看到 aborted 后收尾退出
                # （通常一个 chunk 内就会退出；僵死线程最多等 3s 后放弃等待）。
                try:
                    _wait_end = time.time() + 3.0
                    for _f in futures:
                        _left = _wait_end - time.time()
                        if _left <= 0:
                            break
                        try:
                            _f.result(timeout=_left)
                        except _FutTimeout:
                            break
                        except Exception:
                            pass
                except Exception:
                    pass
    except _Cancelled:
        raise
    except Exception:
        ok = False
    _report(force=True)

    if not ok:
        # 分片失败：保留 .parts 供下一次续传。
        # 这里只报告失败，不再把「已有部分分片」当成异常抛出——
        # 旧逻辑在 done>0 时 raise IOError，调用方无法区分「彻底失败」和
        # 「部分完成可续传」，会直接删掉 .part 从头再来。
        return False

    # 合并分片
    tmp = dest.with_name(dest.name + ".part")
    merged = False
    try:
        with open(tmp, "wb") as out:
            for i, _s, _e in bounds:
                pf = part_dir / f"{i}.part"
                with open(pf, "rb") as src:
                    shutil.copyfileobj(src, out, 1 << 20)
        if tmp.stat().st_size != size:
            raise IOError("merge size mismatch")
        os.replace(tmp, dest)
        merged = True
    finally:
        # 只有合并成功才删分片；合并中途失败（磁盘满 / 写入中断）时保留分片，
        # 否则整份已下载的数据会被清空，用户必须从头再下一遍。
        if merged:
            try:
                for f in part_dir.glob("*.part"):
                    f.unlink()
                part_dir.rmdir()
            except Exception:
                pass
        else:
            # 合并失败时删掉写了一半/大小不对的 .part，避免后续单流续传把
            # 这个坏临时块当成有效断点继续拼接，导致后续所有源都失败。
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    el = max(time.time() - t0, 0.001)
    if low_speed_abort and state["bytes"] / el >= low_speed_abort:
        _store_speed(url, state["bytes"] / el)
    return True


def fast_download(urls, dest, headers=None, timeout=60, on_progress=None,
                  cancel_check=None, segments=None, size_hint=None):
    """高速下载入口：实测测速选源 + 大文件多连接分片 + 慢源自动切换。
    size_hint 已知大小时可省掉一次 HEAD 探测（小文件直接单流，避免额外开销）。
    目标文件已存在且非空则直接跳过（幂等）。"""
    urls = [u for u in urls if u]
    if not urls:
        return False
    dest = Path(dest)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    if dest.exists() and dest.stat().st_size > 0:
        return True

    # 测速探测会实打实下载每个源的前 256KB：已知是小文件（< 分片阈值）时
    # 探测成本可能超过下载本身，无意义。此时跳过测速，按原顺序直接下载，
    # 失败再走后面的换源/重试逻辑（已有重试兜底）。
    try:
        small_known = bool(size_hint) and int(size_hint) < seg_min_size()
    except Exception:
        small_known = False
    cands = urls if small_known else rank_urls_by_speed(urls, headers=headers, probe=(len(urls) > 1))
    last_err = None
    retries = cfg_int("retries", 2, 1, 3)
    for attempt in range(retries):
        for i, url in enumerate(cands):
            if cancel_check and cancel_check():
                return False
            has_alt = i < len(cands) - 1
            abort_bps = slow_abort_bps() if has_alt else 0
            try:
                min_seg = seg_min_size()
                if size_hint and int(size_hint) < min_seg:
                    size, can_range = 0, False
                else:
                    size, can_range = _remote_size(url, headers=headers, timeout=20)
                if size >= min_seg and can_range:
                    if _segment_download(url, dest, size, headers=headers, timeout=timeout,
                                         on_progress=on_progress, cancel_check=cancel_check,
                                         segments=segments, low_speed_abort=abort_bps):
                        return True
                    last_err = IOError("segment download failed")
                    _store_speed(url, 0.0)
                    continue
                if _stream_download(url, dest, headers=headers, timeout=timeout,
                                    on_progress=on_progress, cancel_check=cancel_check,
                                    low_speed_abort=abort_bps):
                    return True
            except _Cancelled:
                last_err = IOError("cancelled or slow source")
                if cancel_check and cancel_check():
                    return False
                _store_speed(url, 0.0)
                continue
            except Exception as e:
                last_err = e
                _store_speed(url, 0.0)   # 该源短时间内排到最后，避免反复撞死源
                continue
        if cancel_check and cancel_check():
            return False
        if attempt < retries - 1:
            time.sleep(0.6 * (attempt + 1))
    if last_err is not None:
        # 只清理单连接下载留下的 .part；分片目录 .parts 保留，下次可续传
        try:
            tmp = dest.with_name(dest.name + ".part")
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
    return False


# 内置兜底版本（动态源失败时使用，已含最新 26.3）
FALLBACK_MC_VERSIONS = [
    "26.3", "26.2",
    "1.21.5", "1.21.4", "1.21.3", "1.21.2", "1.21.1", "1.21",
    "1.20.6", "1.20.4", "1.20.1",
    "1.19.4", "1.19.2",
    "1.18.2", "1.17.1", "1.16.5", "1.12.2",
]

# 资源类型映射
RESOURCE_TYPES = {
    "MOD": "mod",
    "光影": "shader",
    "材质包": "resourcepack",
    "整合包": "modpack",
}

# 对应下载目录
RESOURCE_DIRS = {
    "MOD": "mods",
    "光影": "shaderpacks",
    "材质包": "resourcepacks",
    "整合包": "modpacks",
}

# 依赖类型中文
DEP_TYPE_NAMES = {
    "required": "必需前置",
    "optional": "可选前置",
    "incompatible": "不兼容",
    "embedded": "内置",
}

# Modrinth 分类标签中文展示（未命中的标签保留原文）
CATEGORY_NAMES = {
    "optimization": "性能优化", "performance": "性能", "adventure": "冒险",
    "magic": "魔法", "technology": "科技", "farming": "农场", "decoration": "装饰",
    "storage": "储物", "library": "前置库", "utility": "工具", "worldgen": "世界生成",
    "food": "食物", "map": "地图", "armor": "盔甲", "weapon": "武器", "tool": "工具",
    "mob": "怪物", "player": "玩家", "energy": "能源", "transport": "交通",
    "social": "社交", "cosmetic": "装饰外观", "furniture": "家具", "building": "建筑",
    "redstone": "红石", "tweak": "微调", "parkour": "跑酷", "pvp": "PVP",
    "survival": "生存", "skyblock": "空岛", "quest": "任务", "dungeon": "地牢",
    "structure": "结构", "exploration": "探索", "mining": "挖矿", "agriculture": "农业",
    "automation": "自动化", "generator": "生成器", "hud": "界面", "minimap": "小地图",
    "ui": "界面", "music": "音乐", "sound": "音效", "misc": "其他", "shader": "光影",
    "resourcepack": "材质包", "modpack": "整合包", "plugin": "插件", "datapack": "数据包",
}

# 加载器中文展示名
LOADER_NAMES = {
    "fabric": "Fabric", "forge": "Forge", "neoforge": "NeoForge",
    "quilt": "Quilt", "vanilla": "原版",
}

# 中文搜索词 -> Modrinth 常用英文同义词；Modrinth 结果标题/描述以英文为主，先做本地映射再查询
SEARCH_ALIASES = [
    ("优化", "performance optimization"),
    ("性能", "performance optimization"),
    ("帧率", "fps performance"),
    ("卡顿", "lag optimization"),
    ("背包", "inventory storage"),
    ("储物", "storage"),
    ("仓库", "storage"),
    ("箱子", "chest storage"),
    ("小地图", "minimap"),
    ("地图", "map"),
    ("传送", "teleport"),
    ("回家", "home teleport"),
    ("传送门", "portal"),
    ("武器", "weapon"),
    ("剑", "sword"),
    ("弓", "bow"),
    ("枪", "gun firearms"),
    ("盔甲", "armor"),
    ("护甲", "armor"),
    ("铠甲", "armor"),
    ("工具", "tool"),
    ("怪物", "mob"),
    ("生物", "creature mob"),
    ("动物", "animal"),
    ("村民", "villager"),
    ("村庄", "village"),
    ("宠物", "pet"),
    ("坐骑", "mount"),
    ("狗", "dog pet"),
    ("猫", "cat pet"),
    ("马", "horse"),
    ("农场", "farming"),
    ("种植", "crop farming"),
    ("作物", "crop"),
    ("食物", "food"),
    ("建筑", "building"),
    ("方块", "block"),
    ("装饰", "decoration"),
    ("家具", "furniture"),
    ("科技", "technology"),
    ("工业", "industrial"),
    ("机器", "machine"),
    ("电力", "energy power"),
    ("管道", "pipe"),
    ("魔法", "magic"),
    ("符文", "rune"),
    ("法术", "spell"),
    ("冒险", "adventure"),
    ("地牢", "dungeon"),
    ("探索", "exploration"),
    ("挖矿", "mining"),
    ("矿石", "ore"),
    ("洞穴", "cave"),
    ("海洋", "ocean"),
    ("鱼", "fish"),
    ("地狱", "nether"),
    ("下界", "nether"),
    ("末地", "the end"),
    ("龙", "dragon"),
    ("生物群系", "biome"),
    ("世界", "world"),
    ("附魔", "enchant"),
    ("合成", "crafting"),
    ("配方", "recipe"),
    ("商店", "shop"),
    ("交易", "trade"),
    ("经济", "economy"),
    ("联机", "multiplayer"),
    ("服务器", "server"),
    ("界面", "gui"),
    ("血条", "hud health"),
    ("血量", "health"),
    ("显示", "display hud"),
    ("动画", "animation"),
    ("粒子", "particle"),
    ("声音", "sound"),
    ("音乐", "music"),
    ("睡觉", "sleep"),
    ("床", "bed"),
    ("死亡", "death"),
    ("旗帜", "banner"),
    ("地毯", "carpet"),
    ("光影", "shader"),
    ("材质", "texture resourcepack"),
    ("贴图", "texture"),
    ("纹理", "texture"),
    ("坐标", "coordinates hud"), ("路径点", "waypoint"), ("雷达", "radar"),
    ("出生点", "spawn"), ("死亡不掉落", "keep inventory"), ("血量上限", "max health"),
    ("饥饿", "hunger"), ("飞行", "flight"), ("创造", "creative"), ("生存", "survival"),
    ("多人", "multiplayer"), ("动作", "animation"), ("音效", "sound effect"),
    ("容器", "container"), ("整理", "sorting"), ("分类", "sorting categories"),
    ("箱子", "chest"), ("仓库", "storage"), ("传送门", "portal"), ("弓", "bow"),
    ("枪", "gun"), ("镐", "pickaxe"), ("斧", "axe"), ("铲", "shovel"), ("锄", "hoe"),
    ("盔甲架", "armor stand"), ("鞘翅", "elytra"), ("烟花", "firework rocket"),
    ("经验瓶", "experience bottle"), ("水桶", "water bucket"), ("熔岩桶", "lava bucket"),
    ("牛奶", "milk bucket"), ("工作台", "crafting table"), ("熔炉", "furnace"),
    ("末影珍珠", "ender pearl"), ("末影之眼", "ender eye"), ("烈焰棒", "blaze rod"),
    ("下界之星", "nether star"), ("书", "book"), ("指南针", "compass"), ("时钟", "clock"),
    ("皮甲", "leather armor"), ("铁甲", "iron armor"), ("钻石甲", "diamond armor"),
    ("下界合金甲", "netherite armor"), ("头盔", "helmet"), ("胸甲", "chestplate"),
    ("护腿", "leggings"), ("靴子", "boots"), ("火把", "torch"), ("玻璃", "glass"),
    ("石头", "stone"), ("圆石", "cobblestone"), ("木板", "planks"), ("原木", "log"),
    ("台阶", "slab"), ("楼梯", "stairs"), ("门", "door"), ("栅栏", "fence"),
    ("梯子", "ladder"), ("活板门", "trapdoor"), ("唱片机", "jukebox"),
    ("音符盒", "note block"), ("阳光传感器", "daylight sensor"), ("铁门", "iron door"),
    ("铁栏杆", "iron bars"), ("高炉", "blast furnace"), ("烟熏炉", "smoker"),
    ("砂轮", "grindstone"), ("切石机", "stonecutter"), ("制图台", "cartography table"),
    ("织布机", "loom"), ("附魔台", "enchanting table"), ("酿造台", "brewing stand"),
    ("书架", "bookshelf"), ("黑曜石", "obsidian"), ("萤石", "glowstone"),
    ("玻璃板", "glass pane"), ("陷阱箱", "trapped chest"), ("末影箱", "ender chest"),
    ("物品分类", "item sorting"), ("背包整理", "inventory sorting"),
    ("箱子整理", "chest sorting"), ("仓库管理", "storage sorting"),
    ("整合包", "modpack"),
    ("模组", "mod"),
    ("插件", "addon"),
]


def _to_halfwidth(text: str) -> str:
    """全角字母/数字/空格转半角，避免“ＭＯＤ”“１．２０”这类输入匹配不到。"""
    out = []
    for ch in str(text):
        code = ord(ch)
        if code == 0x3000:
            code = 0x20
        elif 0xFF01 <= code <= 0xFF5E:
            code -= 0xFEE0
        out.append(chr(code))
    return "".join(out)


# 别名表的只读快照（元组比 list 略快，且能防止运行期被意外修改）
_ALIASES = tuple(SEARCH_ALIASES)


def normalize_search_query(query: str) -> str:
    """统一搜索词：全角转半角、小写、压缩空白；中文关键词映射成 Modrinth 英文同义词。

    - 纯英文/数字：规范化后原样发送（Modrinth 不区分大小写）。
    - 含中文：命中 SEARCH_ALIASES 则追加英文同义词；若环境装有 pypinyin，
      额外把中文转拼音，便于按拼音检索；都没有则保留原中文。
    """
    if not query:
        return ""
    text = re.sub(r"\s+", " ", _to_halfwidth(query).strip().lower())
    if not re.search(r"[\u4e00-\u9fff]", text):
        return text
    english_tokens = re.findall(r"[a-z0-9_]+", text)
    mapped = []
    # 按别名表原始顺序遍历，用首字做一次廉价预筛：
    # 中文别名的首字大概率不出现在查询里，跳过整条 `zh in text` 子串比较，
    # 候选量从 150+ 降到个位数，输出顺序与原实现完全一致。
    seen_chars = set(text)
    for zh, en in _ALIASES:
        if zh[0] not in seen_chars:
            continue
        if zh in text:
            mapped.extend(en.split())
    if not mapped:
        # 可选依赖：pypinyin 存在时把整句转拼音（不强制安装，缺失则静默跳过）
        try:
            from pypinyin import lazy_pinyin
            py = lazy_pinyin(text)
            if py:
                mapped = [p for p in py if p]
        except Exception:
            mapped = []
    if not mapped:
        return text
    return " ".join(dict.fromkeys(english_tokens + mapped))


def md_to_plain(text):
    """把 markdown 简介转成可读纯文本"""
    import re
    if not text:
        return ""
    t = text
    # 先清理内嵌 HTML（<img> 图片、<center>、<p>、<h1 id=...> 等），否则会原样显示源码
    t = re.sub(r'<img[^>]*>', '', t, flags=re.I)
    t = re.sub(r'<br\s*/?>', '\n', t, flags=re.I)
    t = re.sub(r'</(p|div|h\d|li|tr)>', '\n', t, flags=re.I)
    t = re.sub(r'<!--.*?-->', '', t, flags=re.S)
    t = re.sub(r'<[^>]+>', '', t)
    # 去掉图片/链接
    t = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', t)
    t = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', t)
    # 去掉标题标记
    t = re.sub(r'^\s{0,3}#{1,6}\s*', '', t, flags=re.M)
    # 去掉行内代码、加粗、斜体
    t = re.sub(r'`([^`]*)`', r'\1', t)
    t = re.sub(r'\*\*([^*]+)\*\*', r'\1', t)
    t = re.sub(r'\*([^*]+)\*', r'\1', t)
    t = re.sub(r'__(.+?)__', r'\1', t)
    t = re.sub(r'_([^_\n]+)_', r'\1', t)
    # 去掉分隔线 --- / ***
    t = re.sub(r'^\s*[-*_]{3,}\s*$', '', t, flags=re.M)
    # 去掉列表标记
    t = re.sub(r'^\s*[-*+]\s+', '• ', t, flags=re.M)
    t = re.sub(r'^\s*\d+\.\s+', '', t, flags=re.M)
    # 表格分隔行
    t = re.sub(r'^\s*\|[\s\-:|]+\|\s*$', '', t, flags=re.M)
    t = re.sub(r'\|', '  ', t)
    # 引用
    t = re.sub(r'^\s*>\s?', '', t, flags=re.M)
    # 多个空行合并
    t = re.sub(r'\n{3,}', '\n\n', t)
    return t.strip()


# ============ 简介中文化（本地词典 + 规则，离线可用） ============
# 说明：Modrinth 的简介/正文多为英文。这里做一个务实的本地翻译层：
# 先保护技术名词与项目名，再按“整句 > 短语 > 单词”替换，最后还原被保护的词。
# 目标是“尽量全部中文”，无法翻译的生僻长句保留原文，不破坏可读性。
_ZH_KEEP_TERMS = (
    "Minecraft", "Fabric", "Forge", "NeoForge", "Quilt", "API", "Java", "JSON",
    "OptiFine", "Sodium", "Iris", "JEI", "REI", "Jade", "KubeJS", "Shader",
    "GitHub", "Discord", "Modrinth", "CurseForge", "Forge", "Bukkit", "Spigot",
)

#  sentence / phrase 级映射（长句优先，避免短词先替换把长句拆碎）
_ENZH_PHRASES = {
    "requires fabric api": "需要 Fabric API",
    "requires forge": "需要 Forge",
    "fabric api is required": "需要 Fabric API",
    "this mod requires": "本模组需要",
    "install fabric api": "请安装 Fabric API",
    "make sure you have": "请确保已安装",
    "is a mod that": "是一个用于",
    "is a mod which": "是一个用于",
    "is a library mod": "是一个前置库模组",
    "is a library": "是一个前置库",
    "this is a": "这是一个",
    "this mod": "本模组",
    "this plugin": "本插件",
    "adds support for": "新增对以下内容的支持",
    "adds new": "新增",
    "allows you to": "让你可以",
    "you can": "你可以",
    "please report": "请反馈",
    "report bugs": "反馈问题",
    "bug reports": "问题反馈",
    "feature requests": "功能建议",
    "source code": "源代码",
    "changelog": "更新日志",
    "known issues": "已知问题",
    "credits": "致谢",
    "license": "许可协议",
    "dependencies": "前置依赖",
    "installation": "安装方法",
    "install": "安装",
    "download": "下载",
    "version": "版本",
    "versions": "版本",
    "improves performance": "提升性能",
    "bug fixes": "问题修复",
    "fixed a bug": "修复了一个问题",
    "added": "新增",
    "removed": "移除",
    "changed": "调整",
    "updated": "更新",
    "config": "配置",
    "configuration": "配置",
    "settings": "设置",
    "command": "命令",
    "commands": "命令",
    "server": "服务器",
    "client": "客户端",
    "singleplayer": "单人游戏",
    "multiplayer": "多人游戏",
    "works with": "兼容",
    "compatible with": "兼容",
    "incompatible with": "不兼容",
    "please note": "请注意",
    "note that": "请注意",
    "for example": "例如",
    "such as": "例如",
    "and more": "以及更多",
    "more information": "更多信息",
    "for more": "更多",
    "check out": "查看",
    "thanks to": "感谢",
    "based on": "基于",
    "inspired by": "灵感来自",
    "special thanks": "特别感谢",
    "have fun": "祝你玩得开心",
    "enjoy": "尽情享受",
    "features": "功能特性",
    "feature": "功能",
    "support": "支持",
    "supported": "支持",
    "requirements": "运行要求",
    "required": "必需",
    "optional": "可选",
    "recommended": "推荐",
    "default": "默认",
    "enable": "启用",
    "disable": "禁用",
    "enabled": "已启用",
    "disabled": "已禁用",
    "open source": "开源",
    "free to use": "可免费使用",
    "you should": "你应当",
    "you need": "你需要",
    "need to": "需要",
    "make sure": "请确保",
    "make sure to": "请务必",
    "at least": "至少",
    "in order to": "为了",
    "in addition": "此外",
    "however": "不过",
    "because": "因为",
    "although": "尽管",
    "currently": "目前",
    "finally": "最后",
    "also": "同时",
    "and": "和",
    "with": "使用",
    "from": "来自",
    "for": "用于",
    "see": "查看", "view": "查看", "show": "显示", "shows": "显示",
    "explosion": "爆炸", "explosions": "爆炸", "display": "显示",
    "need": "需要", "want": "想要", "use": "使用", "using": "使用",
    "make": "制作", "create": "创建", "add": "添加", "adds": "添加",
    "work": "工作", "works": "工作", "working": "工作",
    "better": "更好", "great": "出色", "easy": "简单", "simple": "简单",
    "the": "",
    "this": "该",
    "that": "该",
    "is": "是",
    "are": "是",
    "will": "将",
    "can": "可以",
    "of": "的",
    "to": "",
    "in": "在",
    "on": "在",
}

_ENZH_WORDS = {
    "mod": "模组", "mods": "模组", "plugin": "插件", "plugins": "插件",
    "library": "前置库", "version": "版本", "update": "更新", "updated": "已更新",
    "download": "下载", "install": "安装", "installation": "安装",
    "config": "配置", "settings": "设置", "feature": "功能", "features": "功能",
    "bug": "错误", "bugs": "错误", "fix": "修复", "fixes": "修复",
    "support": "支持", "performance": "性能", "improvement": "改进",
    "improvements": "改进", "optimization": "优化", "language": "语言",
    "languages": "语言", "translation": "翻译", "chinese": "中文",
    "english": "英文", "guide": "指南", "documentation": "文档",
    "wiki": "资料库", "source": "源码", "code": "代码", "license": "许可",
    "server": "服务器", "client": "客户端", "world": "世界", "worlds": "世界",
    "player": "玩家", "players": "玩家", "item": "物品", "items": "物品",
    "block": "方块", "blocks": "方块", "entity": "实体", "entities": "实体",
    "recipe": "配方", "recipes": "配方", "inventory": "物品栏",
    "gui": "界面", "screen": "界面", "menu": "菜单", "keybind": "按键",
    "command": "命令", "commands": "命令", "permission": "权限",
    "crash": "崩溃", "issue": "问题", "issues": "问题", "error": "错误",
    "help": "帮助", "information": "信息", "details": "详情",
    "release": "发布", "beta": "测试版", "alpha": "内测版",
    "stable": "稳定版", "development": "开发版", "snapshot": "快照",
}


def zh_cn_description(text):
    """把英文简介尽量翻译为中文（离线词典 + 规则），技术名词保持原样。

    翻译是不精确的：优先保证技术名词正确、常见句式通顺；无法覆盖的长句原样保留，
    以免把专业描述翻得面目全非。调用方仅在检测到英文时启用。
    """
    if not text or not isinstance(text, str):
        return text or ""
    s = str(text).strip()
    # 已含较多中文则视为已中文化，不做二次加工
    zh = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    if zh >= 6:
        return s

    # 1) 保护技术名词/项目名：替换为不易冲突的占位符
    protected = {}

    def _protect(m):
        word = m.group(0)
        key = f"\x00{len(protected)}\x00"
        protected[key] = word
        return key

    pattern = r"(?i)\b(" + "|".join(re.escape(t) for t in _ZH_KEEP_TERMS) + r")\b"
    s = re.sub(pattern, _protect, s)

    # 2) 整句/短语替换（按长度降序，长短语优先）
    for en in sorted(_ENZH_PHRASES, key=len, reverse=True):
        s = re.sub(r"(?i)\b" + re.escape(en) + r"\b", _ENZH_PHRASES[en], s)

    # 3) 单词替换（首字母大写/全小写两种）
    for en, zh_word in _ENZH_WORDS.items():
        s = re.sub(r"\b" + re.escape(en) + r"\b", zh_word, s, flags=re.I)

    # 4) 还原被保护的技术名词
    for key, word in protected.items():
        s = s.replace(key, word)

    # 5) 清理多余空格与残留标点
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\s+([，。、；：！？])", r"\1", s)
    return s.strip()


# ============ 下载线程 ============
class DownloadTask:
    """一个可暂停/可停止的下载任务（外部线程托管或下载中心自建 Worker）。"""

    def __init__(self, tid, name, dest=None, kind="文件", urls=None,
                 total=0, external=True, interrupt=None, temp_paths=None):
        import threading
        self.id = tid
        self.name = name
        self.kind = kind
        self.dest = Path(dest) if dest else None
        self.urls = list(urls or [])
        self.total = int(total or 0)
        self.done = 0
        self.speed = 0.0
        self.status = "queued"          # queued/downloading/paused/stopping/done/error/cancelled
        self.error = ""
        self.external = external
        self.interrupt = interrupt     # 停止时用于请求外部 QThread 中断
        self.thread = None
        self.temp_paths = list(temp_paths or [])
        self.cleanup_on_cancel = False
        self.pause_event = threading.Event()
        self.pause_event.set()         # set=运行，clear=暂停
        self.cancel_flag = False
        self.started_at = time.time()
        self.finished_at = 0.0
        self._last_bytes = 0
        self._last_t = time.time()
        self._last_emit = 0.0

    def percent(self):
        if self.total and self.total > 0:
            return max(0, min(100, int(self.done * 100 / self.total)))
        return -1


class DownloadManager(QObject):
    """全局下载任务总线：注册/进度/暂停/继续/停止/清理，供下载中心页与右下角入口使用。"""

    task_added = Signal(str)
    task_changed = Signal(str)
    task_removed = Signal(str)
    overall = Signal(int)          # 活动任务数（下载中/暂停/停止中）

    def __init__(self):
        super().__init__()
        import threading
        self._lock = threading.RLock()
        self._tasks = {}
        self._order = []
        self._seq = 0

    # ---------- 生命周期 ----------
    def begin(self, name, dest=None, kind="文件", total=0, urls=None,
              external=True, interrupt=None, temp_paths=None, thread=None):
        with self._lock:
            self._seq += 1
            tid = f"dl{self._seq}"
            t = DownloadTask(tid, name, dest, kind, urls, total,
                             external, interrupt, temp_paths)
            t.status = "downloading"
            if thread is not None:
                t.thread = thread
                try:
                    thread.finished.connect(lambda: self._on_thread_finished(tid))
                except Exception:
                    pass
            self._tasks[tid] = t
            self._order.append(tid)
        self.task_added.emit(tid)
        self._emit_overall()
        return tid

    def report(self, tid, done=None, total=None, speed=None, status=None, error=None):
        with self._lock:
            t = self._tasks.get(tid)
            if t is None:
                return
            if done is not None:
                now = time.time()
                if done >= t._last_bytes:
                    dt = now - t._last_t
                    # 采样间隔过短（首帧/突发）不计算速度，避免出现离谱的 GB/s
                    if dt >= 0.05:
                        t.speed = (done - t._last_bytes) / dt
                        t._last_bytes = done
                        t._last_t = now
                t.done = done
            if total is not None and total > 0:
                t.total = total
            if speed is not None:
                t.speed = speed
            if status:
                t.status = status
            if error is not None:
                t.error = error
            now = time.time()
            force = status in ("done", "error", "cancelled", "paused", "stopping")
            # 节流放宽到 0.25s：0.12s 在低配 Win10 上会让下载中心/右下角入口
            # 每秒刷新 8 次以上，配合 QSS 解析造成 CPU 飙高；0.25s 视觉无差。
            if force or now - t._last_emit >= 0.25:
                t._last_emit = now
                self.task_changed.emit(tid)

    def finish(self, tid, ok, msg=""):
        with self._lock:
            t = self._tasks.get(tid)
            if t is None or t.status in ("done", "error", "cancelled"):
                return
            t.finished_at = time.time()
            # 用户已点击停止（或线程被外部中断）时，即使下载函数刚好返回成功，
            # 也必须按取消收尾，不能把状态改成 done 并继续应用更新。
            if ok and (t.cancel_flag or t.status == "stopping"):
                ok = False
            if not ok:
                if t.cancel_flag or t.status == "stopping":
                    t.status = "cancelled"
                    if t.cleanup_on_cancel:
                        self._cleanup_temp(t)
                else:
                    t.status = "error"
                    t.error = msg or "下载失败"
            else:
                t.status = "done"
                t.speed = 0.0
        self.task_changed.emit(tid)
        self._emit_overall()

    def _on_thread_finished(self, tid):
        """外部 QThread 结束的兜底：若任务仍未收尾，按取消/中断处理。"""
        with self._lock:
            t = self._tasks.get(tid)
            if t is None or t.status in ("done", "error", "cancelled"):
                return
            cancelled = t.cancel_flag or t.status == "stopping"
        # 线程没有显式 finish 就结束，说明是异常退出/中断，绝不能按成功（done）收尾。
        self.finish(tid, False, "已停止" if cancelled else "下载中断")

    # ---------- 控制 ----------
    def check(self, tid, extra=None):
        """传给底层下载的 cancel_check：暂停时阻塞，停止/外部中断时返回 True。"""
        with self._lock:
            t = self._tasks.get(tid)
        if t is None:
            return bool(extra and extra())
        while not t.cancel_flag and not t.pause_event.is_set():
            if t.pause_event.wait(0.2):
                break
            if extra and extra():
                t.cancel_flag = True
                t.pause_event.set()
                return True
        return bool(t.cancel_flag or (extra and extra()))

    def is_cancelled(self, tid):
        with self._lock:
            t = self._tasks.get(tid)
            return bool(t and t.cancel_flag)

    def pause(self, tid):
        with self._lock:
            t = self._tasks.get(tid)
            if not t or t.status not in ("downloading", "queued"):
                return
            t.status = "paused"
            t.pause_event.clear()
        self.task_changed.emit(tid)
        self._emit_overall()

    def resume(self, tid):
        with self._lock:
            t = self._tasks.get(tid)
            if not t or t.status != "paused":
                return
            t.status = "downloading"
            t.pause_event.set()
            t._last_t = time.time()
        self.task_changed.emit(tid)
        self._emit_overall()

    def retry(self, tid):
        """失败/停止后用原 URL 与目标重建下载线程（仅下载中心自建任务）。
        外部托管的 MC 安装等任务由各自流程重新发起；断点由 fast_download 的 .part 续传。"""
        with self._lock:
            t = self._tasks.get(tid)
            if not t or t.status not in ("error", "cancelled"):
                return False
            if t.external or not t.urls or t.dest is None:
                return False
            t.status = "downloading"
            t.error = ""
            t.done = 0
            t.speed = 0.0
            t.cancel_flag = False
            t.cleanup_on_cancel = False
            t.pause_event.set()
            t.started_at = time.time()
            t.finished_at = 0.0
            t._last_bytes = 0
            t._last_t = time.time()
            t._last_emit = 0.0
            worker = DownloadWorker(tid, list(t.urls), t.dest)
            t.thread = worker
        worker.start()
        self.task_changed.emit(tid)
        self._emit_overall()
        return True

    def cancel(self, tid):
        """停止：请求中断、解除暂停阻塞，并在下载线程退出后删除已下载的临时分片。"""
        with self._lock:
            t = self._tasks.get(tid)
            if not t or t.status in ("done", "error", "cancelled"):
                return
            t.status = "stopping"
            t.cancel_flag = True
            t.cleanup_on_cancel = True
            t.pause_event.set()
            interrupt = t.interrupt
            thread = t.thread
        try:
            if interrupt:
                interrupt()
        except Exception:
            pass
        try:
            if thread is not None and thread.isRunning():
                thread.requestInterruption()
        except Exception:
            pass
        self.task_changed.emit(tid)
        self._emit_overall()

    def remove(self, tid):
        with self._lock:
            t = self._tasks.get(tid)
            if t is None or t.status in ("downloading", "paused", "stopping", "queued"):
                return False
            self._tasks.pop(tid, None)
            if tid in self._order:
                self._order.remove(tid)
        self.task_removed.emit(tid)
        self._emit_overall()
        return True

    def clear_finished(self):
        with self._lock:
            dead = [tid for tid in self._order
                    if self._tasks[tid].status in ("done", "error", "cancelled")]
            for tid in dead:
                self._tasks.pop(tid, None)
                self._order.remove(tid)
        for tid in dead:
            self.task_removed.emit(tid)
        self._emit_overall()

    def _cleanup_temp(self, t):
        """删除 .part 单文件临时块与 .parts 分片目录（停止下载时清理已下载内容）。"""
        import shutil
        paths = list(t.temp_paths)
        if t.dest is not None:
            d = Path(t.dest)
            paths.append(d.with_name(d.name + ".part"))
            paths.append(d.with_name(d.name + ".parts"))
        for p in paths:
            try:
                p = Path(p)
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                elif p.exists():
                    p.unlink()
            except Exception:
                pass

    # ---------- 查询 ----------
    def tasks(self):
        with self._lock:
            return [self._tasks[tid] for tid in self._order if tid in self._tasks]

    def get(self, tid):
        with self._lock:
            return self._tasks.get(tid)

    def active_count(self):
        with self._lock:
            return sum(1 for t in self._tasks.values()
                       if t.status in ("downloading", "paused", "stopping", "queued"))

    def _emit_overall(self):
        try:
            self.overall.emit(self.active_count())
        except Exception:
            pass

    # ---------- 下载中心自建任务 ----------
    def start_url(self, url, name=None, dest=None, kind="自定义文件"):
        url = (url or "").strip()
        if not url:
            return None
        if dest is None:
            fname = name or url.split("?")[0].rstrip("/").split("/")[-1] or "download.bin"
            dl_dir = Path.home() / "Downloads" / "PCLDownloader"
            try:
                dl_dir.mkdir(parents=True, exist_ok=True)
            except Exception:
                dl_dir = Path(CONFIG_DIR) / "downloads"
                dl_dir.mkdir(parents=True, exist_ok=True)
            dest = dl_dir / fname
        dest = Path(dest)
        tid = self.begin(name or dest.name, dest=dest, kind=kind,
                         urls=[url], external=False)
        worker = DownloadWorker(tid, [url], dest)
        with self._lock:
            self._tasks[tid].thread = worker
        worker.start()
        return tid


_DM = None


def download_manager():
    global _DM
    if _DM is None:
        import threading as _th
        with _th.Lock():
            if _DM is None:
                _DM = DownloadManager()
    return _DM


class DownloadWorker(QThread):
    """下载中心发起的单文件下载：走统一高速引擎，支持暂停/停止/续传。"""

    def __init__(self, tid, urls, dest, headers=None):
        super().__init__()
        self.tid = tid
        self.urls = urls
        self.dest = dest
        self.headers = headers or {"User-Agent": "PCLDownloader/1.0"}

    def run(self):
        dm = download_manager()

        def _cb(done, total):
            dm.report(self.tid, done=done, total=total)

        try:
            ok = fast_download(
                self.urls, self.dest, headers=self.headers, timeout=120,
                on_progress=_cb,
                cancel_check=lambda: dm.check(self.tid))
        except Exception as e:
            dm.finish(self.tid, False, friendly_error(e, "下载失败"))
            return

        if dm.is_cancelled(self.tid):
            dm.finish(self.tid, False, "已停止")
            return
        if ok:
            dm.finish(self.tid, True, "下载完成")
        else:
            dm.finish(self.tid, False, "下载失败（网络受限，可重试）")


class DownloadThread(QThread):
    progress = Signal(int, str)  # percent, speed_text
    finished = Signal(str, bool, str)  # save_path, success, message

    def __init__(self, url, save_path):
        super().__init__()
        self.url = url
        self.save_path = save_path

    def run(self):
        headers = {"User-Agent": "PCLDownloader/1.0"}
        dest = self.save_path
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            self.finished.emit(dest, True, "已存在，跳过")
            return

        dm = download_manager()
        tid = dm.begin(Path(dest).name, dest=dest, kind="文件",
                       interrupt=lambda: self.requestInterruption(), thread=self)

        def _progress(got, total):
            dm.report(tid, done=got, total=total)
            if total and total > 0:
                pct = int(got * 100 / total)
                self.progress.emit(pct, f"{(got / 1024 / 1024):.1f}/{(total / 1024 / 1024):.1f}MB")
            else:
                self.progress.emit(-1, f"{got // 1024 // 1024}MB")

        ok = fast_download(
            [self.url], dest, headers=headers, timeout=60,
            on_progress=_progress,
            cancel_check=lambda: dm.check(tid, extra=self.isInterruptionRequested))
        if dm.is_cancelled(tid):
            dm.finish(tid, False, "已停止")
            self.finished.emit(dest, False, "已停止")
            return
        if ok:
            dm.finish(tid, True, "下载完成")
            self.finished.emit(dest, True, "下载完成")
        else:
            dm.finish(tid, False, "下载失败（网络受限，可重试）")
            self.finished.emit(dest, False, "下载失败（网络受限，可重试）")


class DownloadResolveThread(QThread):
    """后台解析 Modrinth 最新可下载文件，避免 HTTP 请求阻塞 GUI 线程。"""
    resolved = Signal(str, str)  # download_url, filename
    failed = Signal(str)

    def __init__(self, project_id, mc_ver, loader, page):
        super().__init__()
        self.project_id = project_id
        self.mc_ver = mc_ver
        self.loader = loader
        self.page = page

    def run(self):
        try:
            headers = {"User-Agent": "PCLDownloader/1.0"}
            url = f"{MODRINTH_API}/project/{self.project_id}/version"
            params = {}
            if self.mc_ver:
                params["game_versions"] = json.dumps([self.mc_ver])
            if self.loader and self.page == "MOD":
                params["loaders"] = json.dumps([self.loader])
            r = HTTP_SESSION.get(url, params=params, headers=headers, timeout=(8, 30))
            r.raise_for_status()
            versions = r.json()
            if not versions:
                self.failed.emit("没有匹配当前MC版本/加载器的下载版本")
                return
            files = versions[0].get("files", [])
            if not files:
                self.failed.emit("该版本没有可下载文件")
                return
            primary = next((f for f in files if f.get("primary")), files[0])
            download_url = primary.get("url")
            filename = primary.get("filename", f"{self.project_id}.jar")
            if not download_url:
                self.failed.emit("下载链接为空")
                return
            self.resolved.emit(download_url, filename)
        except Exception as e:
            self.failed.emit(friendly_error(e, "获取下载信息失败"))


# ============ 搜索线程 ============
# ============ 启动预加载缓存 ============
PRELOAD = {
    "mc_versions": [],   # 完整 MC 版本列表（游戏版本页 + MC版本筛选共用）
    "hits": {},          # {"MOD": [hit,...], "光影": [...], ...} 各分类首页热门
    "ready": {},         # 预加载任务完成标记
}
DETAIL_CACHE = {}        # project_id -> (project, versions) 详情页缓存
SEARCH_CACHE = {}        # (page, query, mcv, loader) -> (timestamp, hits) 搜索结果缓存
SEARCH_CACHE_TTL = 600   # 搜索结果缓存有效期（秒）
ICON_CACHE_DIR = CONFIG_DIR / "icons"

# ---- 内存优化：内存缓存容量上限（防止长时间浏览后无限增长）----
DETAIL_CACHE_MAX = 30    # 详情页缓存最多保留的项目数
SEARCH_CACHE_MAX = 40    # 搜索结果缓存最多保留的查询数
SPEED_CACHE_MAX = 64     # 源测速缓存最多保留的主机数


def _trim_cache(cache, max_items, drop_oldest_by_ts=False):
    """把字典缓存裁剪到上限：优先删除最旧项（按时间戳或插入顺序）。纯内存操作，开销极小。"""
    try:
        if len(cache) <= max_items:
            return
        extra = len(cache) - max_items
        if drop_oldest_by_ts:
            # value 形如 (ts, data)：按时间升序删最旧
            keys = sorted(cache.keys(), key=lambda k: (cache[k][0] if isinstance(cache[k], tuple) else 0))[:extra]
        else:
            keys = list(cache.keys())[:extra]  # dict 保序，删最早插入的
        for k in keys:
            cache.pop(k, None)
    except Exception:
        pass


def _builtin_app_icon():
    """无外部 SUCL 资源时的内置矢量图标（渐变圆角方块 + P），保证单文件运行也有图标。"""
    try:
        from PySide6.QtGui import (QPainter, QLinearGradient, QFont, QPen, QBrush,
                                   QPainterPath, QPixmap)
        from PySide6.QtCore import QRectF
        icon = QIcon()
        for sz in (16, 24, 32, 48, 64, 128, 256):
            pm = QPixmap(sz, sz)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing, True)
            r = sz * 0.24
            grad = QLinearGradient(0, 0, sz, sz)
            grad.setColorAt(0.0, QColor("#35E0F0"))
            grad.setColorAt(0.55, QColor("#2B8CF0"))
            grad.setColorAt(1.0, QColor("#5B5BF0"))
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, sz, sz), r, r)
            p.fillPath(path, QBrush(grad))
            # 顶部柔光高光
            hl = QPainterPath()
            hl.addRoundedRect(QRectF(sz * 0.08, sz * 0.06, sz * 0.84, sz * 0.42),
                              r * 0.8, r * 0.8)
            p.fillPath(hl, QColor(255, 255, 255, 46))
            # 字母 P
            f = QFont(FONT_UI if "FONT_UI" in globals() else "Segoe UI",
                      int(sz * 0.56), QFont.Black)
            p.setFont(f)
            p.setPen(QPen(QColor(255, 255, 255, 240)))
            p.drawText(QRectF(0, sz * 0.04, sz, sz * 0.92),
                       Qt.AlignCenter, "P")
            p.end()
            icon.addPixmap(pm)
        return icon
    except Exception:
        return QIcon()


def _app_icon():
    """返回程序窗口/标题栏使用的 QIcon；兼容源码目录、onefile 解包目录和 exe 同级目录。"""
    candidates = []
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base:
            candidates.extend([Path(base) / "SUCL.ico", Path(base) / "SUCL.png"])
        exe_dir = Path(sys.executable).parent
        candidates.extend([exe_dir / "SUCL.ico", exe_dir / "SUCL.png"])
    source_dir = Path(__file__).parent
    candidates.extend([source_dir / "SUCL.ico", source_dir / "SUCL.png"])
    for path in candidates:
        try:
            if path.exists():
                icon = QIcon(str(path))
                if not icon.isNull():
                    return icon, path
        except Exception:
            continue
    # 外部资源缺失（如只下载了 main.py 单文件）时使用内置矢量图标
    return _builtin_app_icon(), None

# ============ 存档管理（NBT 读写，跨版本兼容） ============
GAME_MODES = [("生存", 0), ("创造", 1), ("冒险", 2), ("旁观", 3)]
DIFFICULTIES = [("和平", 0), ("简单", 1), ("普通", 2), ("困难", 3)]
DIFFICULTY_NAMES = {0: "peaceful", 1: "easy", 2: "normal", 3: "hard"}
DIFFICULTY_IDS = {v: k for k, v in DIFFICULTY_NAMES.items()}

# 常用物品 ID 建议（供输入框补全；均可手动输入任意命名空间 ID）
COMMON_ITEMS = [
    # 工具与武器
    "minecraft:wooden_sword", "minecraft:stone_sword", "minecraft:iron_sword",
    "minecraft:diamond_sword", "minecraft:netherite_sword", "minecraft:bow",
    "minecraft:crossbow", "minecraft:arrow", "minecraft:shield", "minecraft:trident",
    "minecraft:wooden_pickaxe", "minecraft:stone_pickaxe", "minecraft:iron_pickaxe",
    "minecraft:diamond_pickaxe", "minecraft:netherite_pickaxe", "minecraft:iron_axe",
    "minecraft:diamond_axe", "minecraft:iron_shovel", "minecraft:diamond_shovel",
    "minecraft:iron_hoe", "minecraft:shears", "minecraft:flint_and_steel",
    # 装备
    "minecraft:leather_helmet", "minecraft:iron_helmet", "minecraft:diamond_helmet",
    "minecraft:netherite_helmet", "minecraft:leather_chestplate", "minecraft:iron_chestplate",
    "minecraft:diamond_chestplate", "minecraft:netherite_chestplate", "minecraft:leather_leggings",
    "minecraft:iron_leggings", "minecraft:diamond_leggings", "minecraft:netherite_leggings",
    "minecraft:leather_boots", "minecraft:iron_boots", "minecraft:diamond_boots",
    "minecraft:netherite_boots", "minecraft:elytra", "minecraft:turtle_helmet",
    # 食物
    "minecraft:apple", "minecraft:golden_apple", "minecraft:enchanted_golden_apple",
    "minecraft:bread", "minecraft:cooked_beef", "minecraft:cooked_porkchop",
    "minecraft:cooked_chicken", "minecraft:cooked_mutton", "minecraft:carrot",
    "minecraft:potato", "minecraft:baked_potato", "minecraft:melon_slice",
    "minecraft:pumpkin_pie", "minecraft:cookie", "minecraft:honey_bottle",
    "minecraft:mushroom_stew", "minecraft:beetroot_soup", "minecraft:rabbit_stew",
    # 方块
    "minecraft:oak_log", "minecraft:spruce_log", "minecraft:birch_log",
    "minecraft:oak_planks", "minecraft:spruce_planks", "minecraft:stone",
    "minecraft:cobblestone", "minecraft:smooth_stone", "minecraft:oak_slab",
    "minecraft:oak_stairs", "minecraft:glass", "minecraft:glass_pane",
    "minecraft:torch", "minecraft:chest", "minecraft:trapped_chest", "minecraft:furnace",
    "minecraft:blast_furnace", "minecraft:smoker", "minecraft:crafting_table",
    "minecraft:anvil", "minecraft:enchanting_table", "minecraft:brewing_stand",
    "minecraft:bookshelf", "minecraft:bed", "minecraft:oak_door", "minecraft:iron_bars",
    "minecraft:tnt", "minecraft:obsidian", "minecraft:crying_obsidian", "minecraft:glowstone",
    "minecraft:stonecutter", "minecraft:cartography_table", "minecraft:loom",
    # 材料与杂项
    "minecraft:diamond", "minecraft:iron_ingot", "minecraft:gold_ingot", "minecraft:emerald",
    "minecraft:coal", "minecraft:stick", "minecraft:string", "minecraft:leather",
    "minecraft:iron_nugget", "minecraft:gold_nugget", "minecraft:amethyst_shard",
    "minecraft:quartz", "minecraft:redstone", "minecraft:lapis_lazuli", "minecraft:slime_ball",
    "minecraft:gunpowder", "minecraft:bone", "minecraft:bone_meal", "minecraft:egg",
    "minecraft:ender_pearl", "minecraft:ender_eye", "minecraft:blaze_rod", "minecraft:nether_star",
    "minecraft:book", "minecraft:enchanted_book", "minecraft:experience_bottle",
    "minecraft:bucket", "minecraft:water_bucket", "minecraft:lava_bucket", "minecraft:milk_bucket",
    "minecraft:oak_sapling", "minecraft:wheat_seeds", "minecraft:melon_seeds",
    "minecraft:torchflower_seeds", "minecraft:sugar_cane", "minecraft:cocoa_beans",
]

# 常用物品中文名（未命中时按工具/装备规则拼接，仍不命中则回退英文 ID）
ITEM_NAME_CN = {
    "minecraft:bow": "弓", "minecraft:crossbow": "弩", "minecraft:arrow": "箭",
    "minecraft:shield": "盾牌", "minecraft:trident": "三叉戟", "minecraft:shears": "剪刀",
    "minecraft:flint_and_steel": "打火石", "minecraft:elytra": "鞘翅",
    "minecraft:turtle_helmet": "海龟壳", "minecraft:apple": "苹果",
    "minecraft:golden_apple": "金苹果", "minecraft:enchanted_golden_apple": "附魔金苹果",
    "minecraft:bread": "面包", "minecraft:cooked_beef": "熟牛排",
    "minecraft:cooked_porkchop": "熟猪排", "minecraft:cooked_chicken": "熟鸡肉",
    "minecraft:cooked_mutton": "熟羊肉", "minecraft:carrot": "胡萝卜",
    "minecraft:potato": "马铃薯", "minecraft:baked_potato": "烤马铃薯",
    "minecraft:melon_slice": "西瓜片", "minecraft:pumpkin_pie": "南瓜派",
    "minecraft:cookie": "曲奇", "minecraft:honey_bottle": "蜂蜜瓶",
    "minecraft:mushroom_stew": "蘑菇煲", "minecraft:beetroot_soup": "甜菜汤",
    "minecraft:rabbit_stew": "兔肉煲", "minecraft:oak_log": "橡木原木",
    "minecraft:spruce_log": "云杉原木", "minecraft:birch_log": "白桦原木",
    "minecraft:oak_planks": "橡木木板", "minecraft:spruce_planks": "云杉木板",
    "minecraft:stone": "石头", "minecraft:cobblestone": "圆石",
    "minecraft:smooth_stone": "平滑石头", "minecraft:oak_slab": "橡木台阶",
    "minecraft:oak_stairs": "橡木楼梯", "minecraft:glass": "玻璃",
    "minecraft:glass_pane": "玻璃板", "minecraft:torch": "火把",
    "minecraft:chest": "箱子", "minecraft:trapped_chest": "陷阱箱",
    "minecraft:furnace": "熔炉", "minecraft:blast_furnace": "高炉",
    "minecraft:smoker": "烟熏炉", "minecraft:crafting_table": "工作台",
    "minecraft:anvil": "铁砧", "minecraft:enchanting_table": "附魔台",
    "minecraft:brewing_stand": "酿造台", "minecraft:bookshelf": "书架",
    "minecraft:bed": "床", "minecraft:oak_door": "橡木门", "minecraft:iron_bars": "铁栏杆",
    "minecraft:tnt": "TNT", "minecraft:obsidian": "黑曜石",
    "minecraft:crying_obsidian": "哭泣的黑曜石", "minecraft:glowstone": "荧石",
    "minecraft:stonecutter": "切石机", "minecraft:cartography_table": "制图台",
    "minecraft:loom": "织布机", "minecraft:diamond": "钻石",
    "minecraft:iron_ingot": "铁锭", "minecraft:gold_ingot": "金锭", "minecraft:emerald": "绿宝石",
    "minecraft:coal": "煤炭", "minecraft:stick": "木棍", "minecraft:string": "线",
    "minecraft:leather": "皮革", "minecraft:iron_nugget": "铁粒", "minecraft:gold_nugget": "金粒",
    "minecraft:amethyst_shard": "紫水晶碎片", "minecraft:quartz": "石英",
    "minecraft:redstone": "红石粉", "minecraft:lapis_lazuli": "青金石",
    "minecraft:slime_ball": "粘液球", "minecraft:gunpowder": "火药", "minecraft:bone": "骨头",
    "minecraft:bone_meal": "骨粉", "minecraft:egg": "鸡蛋", "minecraft:ender_pearl": "末影珍珠",
    "minecraft:ender_eye": "末影之眼", "minecraft:blaze_rod": "烈焰棒",
    "minecraft:nether_star": "下界之星", "minecraft:book": "书",
    "minecraft:enchanted_book": "附魔书", "minecraft:experience_bottle": "经验瓶",
    "minecraft:bucket": "桶", "minecraft:water_bucket": "水桶", "minecraft:lava_bucket": "熔岩桶",
    "minecraft:milk_bucket": "牛奶桶", "minecraft:oak_sapling": "橡木树苗",
    "minecraft:wheat_seeds": "小麦种子", "minecraft:melon_seeds": "西瓜种子",
    "minecraft:torchflower_seeds": "火把花种子", "minecraft:sugar_cane": "甘蔗",
    "minecraft:cocoa_beans": "可可豆",
}
ARMOR_MAT = {"leather": "皮革", "iron": "铁", "diamond": "钻石", "netherite": "下界合金"}
ARMOR_PART = {"helmet": "头盔", "chestplate": "胸甲", "leggings": "护腿", "boots": "靴子"}
TOOL_MAT = {"wooden": "木", "stone": "石", "iron": "铁", "diamond": "钻石", "netherite": "下界合金"}
TOOL_KIND = {"sword": "剑", "pickaxe": "镐", "axe": "斧", "shovel": "铲", "hoe": "锄"}


def _saves_candidates(minecraft_dir):
    """返回可扫描的存档目录：根 saves、版本隔离目录下的 saves，以及直接选中的 saves 目录。"""
    root = Path(minecraft_dir)
    candidates = [root / "saves"]
    versions = root / "versions"
    if versions.is_dir():
        try:
            for ver in versions.iterdir():
                if ver.is_dir():
                    candidates.append(ver / "saves")
        except Exception:
            pass
    try:
        direct_world = (root / "level.dat").exists()
        child_world = any((d / "level.dat").exists() for d in root.iterdir() if d.is_dir())
        if direct_world or child_world:
            candidates.insert(0, root)
    except Exception:
        pass
    return candidates


def _saves_dir(minecraft_dir):
    """返回第一个已存在的候选存档目录；全部不存在时回退到根 saves。"""
    for candidate in _saves_candidates(minecraft_dir):
        if candidate.is_dir():
            return candidate
    return Path(minecraft_dir) / "saves"


def _saves_label(minecraft_dir):
    dirs = [str(c) for c in _saves_candidates(minecraft_dir) if c.is_dir()]
    if dirs:
        return "存档目录：" + "；".join(dirs)
    return f"存档目录：{Path(minecraft_dir) / 'saves'}"


def _as_int(value, default=0):
    try:
        return int(value)
    except Exception:
        return default


def _as_float(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def _plain_text_value(value):
    """从 JSON 文本组件 / NBT 复合中提取纯文本，兼容高低版本物品名称与 Lore。"""
    if value is None:
        return ""
    try:
        if isinstance(value, (list, List)):
            return " ".join(_plain_text_value(v) for v in value)
        if isinstance(value, (Compound, dict)):
            parts = []
            if "text" in value:
                parts.append(str(value["text"]))
            if "extra" in value:
                parts.append(_plain_text_value(value["extra"]))
            return "".join(parts)
        text = str(value)
        try:
            return _plain_text_value(json.loads(text))
        except Exception:
            return text
    except Exception:
        return str(value or "")


def list_worlds(minecraft_dir):
    """扫描根 saves、versions/<版本>/saves 以及直接选中的 saves 目录。"""
    out = []
    seen = set()
    for root in _saves_candidates(minecraft_dir):
        if not root.is_dir():
            continue
        if (root / "level.dat").exists():
            try:
                resolved = str(root.resolve())
            except Exception:
                resolved = str(root)
            if resolved not in seen:
                seen.add(resolved)
                out.append({"name": root.name, "path": str(root)})
        # 一次 scandir 同时拿到目录项与 level.dat 存在性，避免每个世界再各查一次磁盘
        try:
            with os.scandir(root) as it:
                subdirs = [(ent.name, ent.path) for ent in it if ent.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for name, dpath in subdirs:
            if not os.path.exists(os.path.join(dpath, "level.dat")):
                continue
            try:
                resolved = str(Path(dpath).resolve())
            except Exception:
                resolved = dpath
            if resolved in seen:
                continue
            seen.add(resolved)
            version = ""
            if root.parent.parent.name == "versions":
                version = root.parent.name
            label = f"{version} / {name}" if version else name
            out.append({"name": label, "path": dpath})
    out.sort(key=lambda w: w["name"].lower())
    return out


def _load_nbt(path):
    return nbtlib.load(str(path))


def _backup_file(path):
    """写回前备份原文件；同一文件最多保留最近 5 份备份，避免存档目录被备份占满。"""
    path = Path(path)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    bak = path.with_name(path.name + f".bak_{stamp}")
    shutil.copy2(path, bak)
    try:
        backups = sorted(path.parent.glob(path.name + ".bak_*"),
                         key=lambda p: p.stat().st_mtime, reverse=True)
        for old in backups[5:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
    return str(bak)


def _safe_save(nbt, path):
    """先写临时文件并重新解析校验，再替换原文件；校验失败保留原文件。"""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp_save")
    nbt.save(str(tmp))
    nbtlib.load(str(tmp))  # 校验临时文件可被解析
    shutil.move(str(tmp), str(path))


def _level_data(nbt):
    """level.dat 根下可能直接是 Data，也可能包一层 Data 复合，统一返回数据复合。"""
    if "Data" in nbt:
        return nbt["Data"]
    return nbt


def read_world(world_path):
    """解析 level.dat 可读字段；兼容新旧目录布局与现代嵌套 NBT。"""
    p = Path(world_path) / "level.dat"
    nbt = _load_nbt(p)
    data = _level_data(nbt)

    def g(key, default=None):
        try:
            return data[key] if key in data else default
        except Exception:
            return default

    seed_val = g("RandomSeed", g("Seed", None))
    if seed_val is None:
        wgs = g("WorldGenSettings")
        if wgs is not None and "seed" in wgs:
            seed_val = wgs.get("seed")
    if seed_val is None:
        wf = Path(world_path) / "data" / "minecraft" / "world_gen_settings.dat"
        if wf.exists():
            try:
                wn = _load_nbt(wf)
                wd = wn.get("data", wn.get("Data", wn))
                if wd is not None and "seed" in wd:
                    seed_val = wd.get("seed")
            except Exception:
                pass

    cheats_val = g("AllowCommands", g("allowCommands", 0))
    diff_raw = g("Difficulty", g("difficulty", None))
    ds = g("difficulty_settings")
    if diff_raw is None and isinstance(ds, Compound):
        diff_raw = ds.get("difficulty")
    if isinstance(diff_raw, str):
        difficulty = DIFFICULTY_IDS.get(diff_raw.lower(), 2)
    else:
        difficulty = _as_int(diff_raw, 2)

    hc_val = g("hardcore", g("Hardcore", None))
    if hc_val is None and isinstance(ds, Compound):
        hc_val = ds.get("hardcore")

    spawn_comp = g("spawn")
    spawn = [_as_int(g("SpawnX", 0)), _as_int(g("SpawnY", 64)), _as_int(g("SpawnZ", 0))]
    if isinstance(spawn_comp, Compound) and "pos" in spawn_comp:
        try:
            pos = list(spawn_comp["pos"])
            spawn = [_as_int(pos[i], spawn[i]) for i in range(3)]
        except Exception:
            pass

    return {
        "name": str(g("LevelName", Path(world_path).name)),
        "seed": _as_int(seed_val, 0),
        "game_type": _as_int(g("GameType", g("playerGameType", 0)), 0),
        "difficulty": difficulty,
        "hardcore": _as_int(hc_val, 0) != 0,
        "cheats": _as_int(cheats_val, 0) != 0,
        "spawn": spawn,
        "time": _as_int(g("Time", 0)),
        "day_time": _as_int(g("DayTime", g("Time", 0)), 0),
    }


def _read_item_list(item_list, default_slot=None):
    """把 NBT 物品列表解析为普通 dict 列表，槽位排序。"""
    items = []
    if item_list is None:
        return items
    try:
        iterator = list(item_list)
    except Exception:
        return items
    for idx, it in enumerate(iterator):
        try:
            if "Slot" in it:
                slot = _as_int(it.get("Slot", idx))
            elif "slot" in it:
                slot = _as_int(it.get("slot", idx))
            elif default_slot is not None:
                slot = default_slot
            else:
                slot = idx
            iid = str(it.get("id", ""))
            count = _as_int(it.get("Count", it.get("count", 1)))
            comp = it.get("components") if "components" in it else None
            damage = 0
            if "Damage" in it:
                damage = _as_int(it["Damage"], 0)
            elif comp is not None and "minecraft:damage" in comp:
                damage = _as_int(comp["minecraft:damage"], 0)
            display_parts = []
            if comp is not None:
                if "minecraft:custom_name" in comp:
                    display_parts.append(_plain_text_value(comp["minecraft:custom_name"]))
                if "minecraft:lore" in comp:
                    display_parts.append(" / ".join(_plain_text_value(v) for v in comp["minecraft:lore"]))
            old_tag = it.get("tag")
            if isinstance(old_tag, Compound):
                display = old_tag.get("display")
                if isinstance(display, Compound):
                    if "Name" in display:
                        display_parts.append(_plain_text_value(display["Name"]))
                    if "Lore" in display:
                        display_parts.append(" / ".join(_plain_text_value(v) for v in display["Lore"]))
            items.append({"slot": slot, "id": iid, "count": max(1, count),
                          "damage": damage, "enchant": _read_enchants(it),
                          "display": "；".join(p for p in display_parts if p), "raw": it})
        except Exception:
            continue
    items.sort(key=lambda x: x["slot"])
    return items


def _read_enchants(it):
    """读取附魔为可读文本 'id=等级; id=等级'，兼容新旧版本与附魔书存储附魔。"""
    pairs = []
    try:
        tag = it.get("tag") if "tag" in it else None
        if tag is not None:
            for old_key in ("Enchantments", "StoredEnchantments"):
                if old_key in tag:
                    for e in list(tag[old_key]):
                        pairs.append((str(e.get("id", "")),
                                      _as_int(e.get("lvl", e.get("level", 1)))))
        comp = it.get("components") if "components" in it else None
        if comp is not None:
            for new_key in ("minecraft:enchantments", "minecraft:stored_enchantments"):
                if new_key in comp:
                    ench = comp[new_key]
                    levels = ench.get("levels") if "levels" in ench else None
                    if levels is not None:
                        for k, v in dict(levels).items():
                            pairs.append((str(k), _as_int(v)))
                    elif isinstance(ench, Compound):
                        for k, v in dict(ench).items():
                            pairs.append((str(k), _as_int(v)))
                    else:
                        for e in list(ench):
                            pairs.append((str(e.get("id", "")),
                                          _as_int(e.get("lvl", e.get("level", 1)))))
    except Exception:
        pass
    pairs = [(i, l) for i, l in pairs if i]
    return "; ".join(f"{i}={l}" for i, l in pairs)


def _parse_enchant_text(text):
    """解析 'id=lvl; id=lvl' 文本为 [(id, lvl), ...]，非法项跳过。"""
    pairs = []
    for part in str(text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            eid, _, lvl = part.partition("=")
            eid, lvl = eid.strip(), _as_int(lvl, 1)
        else:
            eid, lvl = part.strip(), 1
        if eid:
            pairs.append((eid, max(1, lvl)))
    return pairs


def _enchant_list(pairs):
    lst = List[Compound]()
    for eid, lvl in pairs:
        lst.append(Compound({"id": String(eid), "lvl": Short(lvl)}))
    return lst


def _apply_new_enchants(comps, key, pairs):
    ench = comps.setdefault(key, Compound())
    use_levels = "levels" in ench
    if use_levels:
        levels = Compound()
        ench["levels"] = levels
        for eid, lvl in pairs:
            levels[String(eid)] = Short(lvl)
    else:
        for k in list(ench.keys()):
            del ench[k]
        for eid, lvl in pairs:
            ench[String(eid)] = Int(lvl)


def _apply_enchants(comp, text):
    """把附魔文本写回物品复合，沿用原有新旧 NBT 形态，并兼容附魔书存储附魔。"""
    pairs = _parse_enchant_text(text)
    tag = comp.get("tag") if "tag" in comp else None
    comps = comp.get("components") if "components" in comp else None
    old_stored = tag is not None and "StoredEnchantments" in tag
    new_normal = comps is not None and "minecraft:enchantments" in comps
    new_stored = comps is not None and "minecraft:stored_enchantments" in comps
    use_stored = old_stored or new_stored

    if not pairs:
        try:
            if tag is not None:
                for old_key in ("Enchantments", "StoredEnchantments"):
                    if old_key in tag:
                        del tag[old_key]
            if comps is not None:
                for new_key in ("minecraft:enchantments", "minecraft:stored_enchantments"):
                    if new_key in comps:
                        ench = comps[new_key]
                        if "levels" in ench:
                            ench["levels"] = Compound()
                        else:
                            for old_key in list(ench.keys()):
                                del ench[old_key]
        except Exception:
            pass
        return

    if use_stored:
        if new_stored or comps is not None:
            if comps is None:
                comps = Compound(); comp["components"] = comps
            _apply_new_enchants(comps, "minecraft:stored_enchantments", pairs)
        else:
            if tag is None:
                tag = Compound(); comp["tag"] = tag
            tag["StoredEnchantments"] = _enchant_list(pairs)
    elif new_normal or comps is not None:
        if comps is None:
            comps = Compound(); comp["components"] = comps
        _apply_new_enchants(comps, "minecraft:enchantments", pairs)
    else:
        if tag is None:
            tag = Compound(); comp["tag"] = tag
        tag["Enchantments"] = _enchant_list(pairs)


def list_playerdata(world_path):
    """返回玩家档案文件；兼容 playerdata 与现代 players/data 目录。"""
    wp = Path(world_path)
    out = []
    seen = set()
    for rel in ("playerdata", "players/data"):
        pd = wp / rel
        if not pd.is_dir():
            continue
        try:
            for f in sorted(pd.glob("*.dat")):
                resolved = str(f.resolve())
                if resolved in seen:
                    continue
                seen.add(resolved)
                out.append({"name": f.stem, "path": str(f)})
        except Exception:
            pass
    return out


EQUIP_SLOT_LABELS = {
    "head": "头盔", "chest": "胸甲", "legs": "护腿", "feet": "靴子", "offhand": "副手"
}
EQUIP_LABEL_TO_KEY = {v: k for k, v in EQUIP_SLOT_LABELS.items()}


def _read_equipment(root):
    """解析现代玩家独立的 equipment 装备/副手复合。"""
    equip = []
    raw_eq = root.get("equipment") if "equipment" in root else None
    if not isinstance(raw_eq, Compound):
        return equip
    for key, label in EQUIP_SLOT_LABELS.items():
        raw = raw_eq.get(key) if key in raw_eq else None
        if isinstance(raw, Compound):
            equip.extend(_read_item_list([raw], default_slot=f"装备:{label}"))
    return equip


def read_player(world_path, player_path=None):
    """读取玩家档案：优先 playerdata 文件，否则取 level.dat 内 Player。
    返回 dict；无玩家数据返回 None。"""
    nbt = None
    root = None
    level_path = None
    if player_path:
        nbt = _load_nbt(player_path)
        root = nbt
    else:
        level_path = str(Path(world_path) / "level.dat")
        nbt = _load_nbt(level_path)
        data = _level_data(nbt)
        root = data.get("Player") if "Player" in data else None
    if root is None and isinstance(nbt, Compound) and "Data" in nbt:
        root = nbt["Data"]
    if root is None:
        return None

    def gi(key, default=0):
        return _as_int(root.get(key, default)) if key in root else default

    abilities = root.get("abilities") if "abilities" in root else Compound()
    inv = _read_item_list(root.get("Inventory", root.get("inventory")))
    ender = _read_item_list(root.get("EnderItems", root.get("enderItems", root.get("ender_items"))))
    equip = _read_equipment(root)
    return {
        "inventory": inv,
        "ender": ender,
        "equipment": equip,
        "health": gi("Health", 20),
        "food": gi("foodLevel", 20),
        "xp": gi("XpLevel", 0),
        "xp_progress": _as_float(root.get("XpP", 0.0)) if "XpP" in root else 0.0,
        "flying": _as_int(abilities.get("flying", 0)) != 0 if "flying" in abilities else False,
        "instabuild": _as_int(abilities.get("instabuild", 0)) != 0 if "instabuild" in abilities else False,
        "game_type": gi("playerGameType", gi("GameType", 0)),
        "_nbt": nbt,
        "_root": root,
        "_player_path": player_path,
        "_level_path": level_path,
    }


def _build_item_compound(slot, iid, count, damage, raw=None, enchant=None):
    """构造/复用物品复合；保留原有未知 tag 字段与新旧版本字段形态。"""
    if raw is not None:
        comp = Compound(raw)
    else:
        comp = Compound()
    if iid and ":" not in iid:
        iid = "minecraft:" + iid

    count = max(1, min(64, count))
    # 槽位：旧版 Slot(Byte)，1.20.5+ 常见 slot(Int)；装备/副手使用独立槽位名，不写数值槽位
    if isinstance(slot, str):
        if "slot" in comp:
            del comp["slot"]
        elif "Slot" in comp:
            del comp["Slot"]
    elif "slot" in comp:
        comp["slot"] = Int(slot)
    else:
        comp["Slot"] = Byte(slot)
    comp["id"] = String(iid)
    # 数量：旧版 Count(Byte)，新版 count(Int)；按原字段形态写回
    if "count" in comp:
        comp["count"] = Int(count)
    elif "Count" in comp:
        comp["Count"] = Byte(count)
    else:
        comp["Count"] = Byte(count)

    # 耐久只写旧版 Damage；新版耐久位于 components，避免给现代物品追加旧字段
    is_modern = "count" in comp or "components" in comp
    if is_modern:
        if "Damage" in comp:
            del comp["Damage"]
        comps = comp.get("components") if "components" in comp else None
        existing_damage = None
        if comps is not None and "minecraft:damage" in comps:
            existing_damage = _as_int(comps["minecraft:damage"], 0)
        if damage > 0 or existing_damage is not None:
            if comps is None:
                comps = Compound()
                comp["components"] = comps
            comps["minecraft:damage"] = Int(damage if damage > 0 else (existing_damage or 0))
    else:
        if damage or "Damage" in comp:
            comp["Damage"] = Short(max(0, damage))
    if enchant is not None:
        _apply_enchants(comp, enchant)
    return comp


def write_world_settings(world_path, settings):
    """写回世界级设置；写前自动备份。settings 含可改字段。"""
    p = Path(world_path) / "level.dat"
    _backup_file(p)
    nbt = _load_nbt(p)
    data = _level_data(nbt)

    if "name" in settings and settings["name"]:
        data["LevelName"] = String(str(settings["name"]))
    seed_int = None
    if settings.get("seed") is not None:
        seed_int = int(settings["seed"])
        data["RandomSeed"] = Long(seed_int)
        if "Seed" in data:
            data["Seed"] = Long(seed_int)
        wgs = data.get("WorldGenSettings") if "WorldGenSettings" in data else None
        if isinstance(wgs, Compound):
            wgs["seed"] = Long(seed_int)
    if "game_type" in settings:
        mode_val = Byte(int(settings["game_type"]))
        data["GameType"] = mode_val
        if "playerGameType" in data:
            data["playerGameType"] = mode_val
    if "difficulty" in settings:
        diff_val = int(settings["difficulty"])
        data["Difficulty"] = Byte(diff_val)
        ds = data.get("difficulty_settings") if "difficulty_settings" in data else None
        if ds is None:
            ds = Compound()
            data["difficulty_settings"] = ds
        ds["difficulty"] = String(DIFFICULTY_NAMES.get(diff_val, "normal"))
    if "hardcore" in settings:
        hc_val = Byte(1 if settings["hardcore"] else 0)
        data["Hardcore"] = hc_val
        if "hardcore" in data:
            data["hardcore"] = hc_val
        ds = data.get("difficulty_settings") if "difficulty_settings" in data else None
        if ds is None:
            ds = Compound()
            data["difficulty_settings"] = ds
        ds["hardcore"] = hc_val
    if "cheats" in settings:
        cheat_val = Byte(1 if settings["cheats"] else 0)
        data["AllowCommands"] = cheat_val
        if "allowCommands" in data:
            data["allowCommands"] = cheat_val
    if "spawn" in settings:
        sx, sy, sz = settings["spawn"]
        data["SpawnX"] = Int(int(sx))
        data["SpawnY"] = Int(int(sy))
        data["SpawnZ"] = Int(int(sz))
        spawn_comp = data.get("spawn") if "spawn" in data else None
        if isinstance(spawn_comp, Compound) and "pos" in spawn_comp:
            try:
                pos = spawn_comp["pos"]
                if len(pos) >= 3:
                    pos[0] = Int(int(sx))
                    pos[1] = Int(int(sy))
                    pos[2] = Int(int(sz))
            except Exception:
                pass
    if "day_time" in settings:
        data["DayTime"] = Long(int(settings["day_time"]))
    _safe_save(nbt, p)

    if seed_int is not None:
        wf = Path(world_path) / "data" / "minecraft" / "world_gen_settings.dat"
        if wf.exists():
            try:
                _backup_file(wf)
                wn = _load_nbt(wf)
                wd = wn.get("data", wn.get("Data", wn))
                if wd is not None:
                    wd["seed"] = Long(seed_int)
                    _safe_save(wn, wf)
            except Exception:
                pass


def write_player(player, items_inventory, items_ender, attrs, items_equipment=None):
    """写回玩家物品栏/末影箱/装备/属性；写前备份。player 为 read_player 返回的 dict。"""
    nbt = player["_nbt"]
    root = player["_root"]
    if player["_player_path"]:
        target = Path(player["_player_path"])
    else:
        target = Path(player["_level_path"])
    _backup_file(target)

    def pack(items):
        lst = List[Compound]()
        for it in items:
            lst.append(_build_item_compound(it["slot"], it["id"], it["count"],
                                            it["damage"], it.get("raw"), it.get("enchant")))
        return lst

    root["Inventory"] = pack(items_inventory)
    root["EnderItems"] = pack(items_ender)
    if items_equipment is not None:
        eq = Compound()
        for it in items_equipment:
            slot_text = str(it.get("slot", ""))
            key = EQUIP_LABEL_TO_KEY.get(slot_text.replace("装备:", "", 1))
            if key:
                eq[key] = _build_item_compound(slot_text, it["id"], it["count"],
                                               it["damage"], it.get("raw"), it.get("enchant"))
        root["equipment"] = eq

    if "health" in attrs:
        root["Health"] = Short(max(0, min(20, int(attrs["health"]))))
    if "food" in attrs:
        root["foodLevel"] = Int(max(0, min(20, int(attrs["food"]))))
    if "xp" in attrs:
        root["XpLevel"] = Int(max(0, int(attrs["xp"])))
    if "xp_progress" in attrs:
        root["XpP"] = Float(max(0.0, min(1.0, float(attrs["xp_progress"]))))
    if "game_type" in attrs:
        mode_val = Byte(int(attrs["game_type"]))
        root["playerGameType"] = mode_val
        if "GameType" in root:
            root["GameType"] = mode_val
    if "flying" in attrs or "instabuild" in attrs:
        abilities = root.get("abilities") if "abilities" in root else Compound()
        if "flying" in attrs:
            abilities["flying"] = Byte(1 if attrs["flying"] else 0)
        if "instabuild" in attrs:
            abilities["instabuild"] = Byte(1 if attrs["instabuild"] else 0)
        root["abilities"] = abilities

    _safe_save(nbt, target)


def _parse_region_filename(name):
    """解析 r.<rx>.<rz>.mca，失败返回 (None, None)。"""
    try:
        parts = name.lower().removesuffix(".mca").split(".")
        if len(parts) == 3 and parts[0] == "r":
            return int(parts[1]), int(parts[2])
    except Exception:
        pass
    return None, None


def _read_mca_occupancy(path):
    """读取 MCA 头部 32x32 区块占用表，返回 cells 与已生成区块数。"""
    cells = [[False] * 32 for _ in range(32)]
    present = 0
    try:
        with open(path, "rb") as f:
            data = f.read(4096)
        if len(data) < 4096:
            return cells, 0
        for i in range(1024):
            off = int.from_bytes(data[i * 4:i * 4 + 2], "big")
            sectors = data[i * 4 + 2]
            x, z = i % 32, i // 32
            ok = off > 0 and sectors > 0
            cells[z][x] = ok
            if ok:
                present += 1
    except Exception:
        return cells, 0
    return cells, present


def list_regions(world_path):
    """扫描所有维度的 region 目录与 .mca 区块文件，兼容新旧目录布局。"""
    wp = Path(world_path)
    regions = []
    dim_label = {"DIM-1": "下界", "DIM1": "末地", "region_nether": "下界",
                 "region_the_end": "末地", "region": "主世界",
                 "the_nether": "下界", "the_end": "末地", "overworld": "主世界"}
    # 只关心名为 region 的目录，用 scandir 有界遍历（深度 4），避免 rglob 全树扫描
    region_dirs = []
    stack = [(wp, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        if not ent.is_dir(follow_symlinks=False):
                            continue
                        if ent.name == "region":
                            region_dirs.append(Path(ent.path))
                            continue
                        if depth < 4:
                            stack.append((Path(ent.path), depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    for rd in sorted(set(region_dirs)):
        parent = rd.parent
        if parent == wp:
            label = "主世界"
        else:
            label = dim_label.get(parent.name, parent.name)
        files = []
        for f in sorted(rd.glob("*.mca")):
            rx, rz = _parse_region_filename(f.name)
            cells, present = _read_mca_occupancy(f)
            files.append({"name": f.name, "rx": rx, "rz": rz,
                          "present": present, "cells": cells})
        if files:
            regions.append({"label": label, "dir": str(rd), "files": files})
    return regions


def import_region_file(world_path, region_dir, src_file):
    """把外部 .mca 复制进目标 region 目录；同名先备份。"""
    src = Path(src_file)
    dest_dir = Path(region_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    if dest.exists():
        _backup_file(dest)
    shutil.copy2(src, dest)
    return str(dest)


def export_region_file(region_dir, file_name, out_dir):
    """导出指定 .mca 到外部目录。"""
    src = Path(region_dir) / file_name
    out = Path(out_dir) / file_name
    shutil.copy2(src, out)
    return str(out)


def _looks_like_image(data):
    """粗略校验响应确实是图片，避免把 HTML 错误页写进图标缓存"""
    if not data or len(data) < 12:
        return False
    head = bytes(data[:12])
    return (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8")
            or head.startswith(b"GIF8") or head.startswith(b"RIFF"))


def fetch_mc_versions():
    """拉取 MC 版本列表：镜像 / 官方并发竞速取首个成功；全挂时返回内置兜底版本。"""
    data = None
    sources = ordered_urls(BMCLAPI_MANIFEST, MOJANG_VERSION_MANIFEST)
    r = fetch_first_ok(sources, timeout=(6, 12))
    if r is not None:
        try:
            data = r.json()
        except Exception:
            data = None
    if not data or not data.get("versions"):
        return [{"id": v, "type": "release", "url": "", "releaseTime": ""}
                for v in FALLBACK_MC_VERSIONS]
    return [{"id": v.get("id"), "type": v.get("type"),
             "url": v.get("url"), "releaseTime": v.get("releaseTime", "")}
            for v in data.get("versions", [])]


def fetch_search_hits(query, res_type, mc_version="", loader="", limit=20):
    """Modrinth 搜索（query 为空即热门列表；中文关键词会映射为英文同义词）"""
    query = normalize_search_query(query)
    facets = [[f"project_type:{res_type}"]]
    if mc_version:
        facets.append([f"versions:{mc_version}"])
    if loader and res_type == "mod":
        facets.append([f"categories:{loader}"])
    params = {"query": query, "facets": json.dumps(facets),
              "limit": limit, "index": "relevance"}
    r = HTTP_SESSION.get(f"{MODRINTH_API}/search", params=params, timeout=(6, 30))
    r.raise_for_status()
    return r.json().get("hits", [])


class SearchThread(QThread):
    results = Signal(list)
    error = Signal(str)

    def __init__(self, query, res_type, mc_version="", loader=""):
        super().__init__()
        self.query = query
        self.res_type = res_type
        self.mc_version = mc_version
        self.loader = loader

    def run(self):
        try:
            self.results.emit(fetch_search_hits(self.query, self.res_type,
                                                self.mc_version, self.loader))
        except Exception as e:
            self.error.emit(friendly_error(e))


# ============ MC 版本列表线程 ============
class MCVersionListThread(QThread):
    list_loaded = Signal(list)  # [{id, type, url, releaseTime}]
    error = Signal(str)

    def run(self):
        try:
            versions = fetch_mc_versions()
            if not versions:
                self.error.emit("无法获取 MC 版本列表（网络受限）")
                return
            self.list_loaded.emit(versions)
        except Exception as e:
            self.error.emit(friendly_error(e))


# ============ MC 版本下载线程 ============
class MCVersionDownloadThread(QThread):
    progress = Signal(int, str)
    finished = Signal(bool, str)

    def __init__(self, version_info, minecraft_dir, loader_type="vanilla"):
        super().__init__()
        self.version_info = version_info
        self.minecraft_dir = minecraft_dir
        self.loader_type = loader_type  # vanilla / fabric / forge / neoforge / quilt
        self.headers = {"User-Agent": "PCLDownloader/1.0"}
        self._last_t = time.time()
        self._last_bytes = 0
        self._speed = ""
        self._speed_bps = 0.0

    @staticmethod
    def _fmt_size(n):
        if n >= 1024 * 1024:
            return f"{n / 1024 / 1024:.1f}MB"
        return f"{n / 1024:.0f}KB"

    @staticmethod
    def _fmt_rate(bps):
        if bps >= 1024 * 1024:
            return f"{bps / 1024 / 1024:.1f} MB/s"
        return f"{bps / 1024:.0f} KB/s"

    @staticmethod
    def _short_err(err, limit=110):
        """把异常压缩成一句人类可读的短错误，避免弹窗里塞满堆栈"""
        import re as _re
        if err is None:
            return "未知错误"
        if isinstance(err, Exception):
            resp = getattr(err, "response", None)
            if resp is not None and resp.status_code >= 400:
                url = getattr(resp, "url", "") or ""
                url = _re.sub(r"https?://[^/]+", "", url)
                return f"HTTP {resp.status_code}{(' ' + url) if url else ''}"
            if err.__class__.__name__ in ("Timeout", "ReadTimeout", "ConnectTimeout"):
                return "连接超时"
            if err.__class__.__name__.startswith("Connection"):
                return "网络连接失败"
            text = str(err) or err.__class__.__name__
        else:
            text = str(err)
        text = _re.sub(r"\s+", " ", text).strip()
        return text[:limit] + ("…" if len(text) > limit else "")

    def _speed_text(self, nbytes):
        """平滑速度显示（0.5s 采样 + 指数平滑），避免数字乱跳"""
        now = time.time()
        dt = now - self._last_t
        if dt >= 0.5:
            inst = max(0.0, float(nbytes - self._last_bytes)) / dt
            self._speed_bps = inst if self._speed_bps <= 0 else (self._speed_bps * 0.6 + inst * 0.4)
            self._last_t = now
            self._last_bytes = nbytes
            self._speed = self._fmt_rate(self._speed_bps)
        return self._speed

    def _find_java(self):
        """查找可用的 Java（跨平台：JAVA_HOME → PATH → 常见安装目录）"""
        import shutil
        # 1. JAVA_HOME
        jh = os.environ.get("JAVA_HOME", "")
        if jh:
            cand = Path(jh) / "bin" / JAVA_EXE
            if cand.exists():
                return str(cand)
        # 2. PATH 中的 java
        j = shutil.which(JAVA_EXE) or shutil.which("java")
        if j:
            return j
        # 3. 常见安装位置（含 macOS 的 Contents/Home 布局）
        for base in _java_search_roots():
            if not base.exists():
                continue
            for jdk in base.iterdir():
                cand = jdk / "bin" / JAVA_EXE
                if cand.exists():
                    return str(cand)
                cand2 = jdk / "Contents" / "Home" / "bin" / JAVA_EXE
                if cand2.exists():
                    return str(cand2)
        return None

    def _run_java(self, java, args):
        import subprocess
        cmd = [java] + args
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        return proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")

    @staticmethod
    def _fabric_loader_versions(loaders):
        """从 Fabric Meta 响应中解析 Loader 版本号列表（兼容新旧两种结构）

        新结构: [{"loader": {"version": "0.20.1", "stable": true}, ...}, ...]（2026 版接口）
        旧结构: [{"version": "0.16.10", "stable": true}, ...]
        返回按「稳定版优先」排序的版本号列表。
        """
        picked = []
        if not isinstance(loaders, list):
            return picked
        for ent in loaders:
            if not isinstance(ent, dict):
                continue
            inner = ent.get("loader")
            if isinstance(inner, dict):
                ver = inner.get("version")
                stable = bool(inner.get("stable", False))
            else:
                ver = ent.get("version")
                stable = bool(ent.get("stable", False))
            if isinstance(ver, str) and ver:
                picked.append((0 if stable else 1, ver))
        seen, ordered = set(), []
        for _, ver in sorted(picked, key=lambda x: x[0]):
            if ver not in seen:
                seen.add(ver)
                ordered.append(ver)
        return ordered

    # ---- 加载器内嵌（把 Fabric / Quilt 合并进实例自身的版本 json） ----
    @staticmethod
    def _merge_args(base, extra):
        """把加载器的 arguments 合并进原版 arguments（dict 按 game/jvm 列表拼接）"""
        if isinstance(base, dict) and isinstance(extra, dict):
            out = dict(base)
            for k, v in extra.items():
                if isinstance(v, list):
                    out[k] = list(base.get(k) or []) + list(v)
                elif k not in out:
                    out[k] = v
            return out
        if isinstance(base, list) and isinstance(extra, list):
            return list(base) + list(extra)
        return extra if extra else base

    @staticmethod
    def _lib_key(lib):
        """库的统一去重键：优先 artifact 路径，其次 maven 坐标"""
        if not isinstance(lib, dict):
            return ""
        art = ((lib.get("downloads") or {}).get("artifact") or {})
        return str(art.get("path") or lib.get("name") or "")

    def _loader_libs_for_embed(self, libs, repo, lib_root):
        """把 maven 坐标形式的加载器库补成 downloads.artifact 形式

        Fabric/Quilt 的 profile 只给 name+url，部分启动器（含 PCL2 的校验流程）更认
        downloads.artifact。这里补 path/url/size/sha1，并用本地已下好的文件校对尺寸。
        """
        import hashlib
        out = []
        for lib in libs or []:
            if not isinstance(lib, dict):
                continue
            lib = dict(lib)
            name = str(lib.get("name") or "").strip()
            parts = name.split(":")
            if len(parts) < 3 or not all(parts[:3]):
                out.append(lib)
                continue
            group, artifact, version = parts[0], parts[1], parts[2]
            cls = parts[3] if len(parts) > 3 else ""
            fn = f"{artifact}-{version}{('-' + cls) if cls else ''}.jar"
            rel = f"{group.replace('.', '/')}/{artifact}/{version}/{fn}"
            base = str(lib.get("url") or repo).rstrip("/") + "/"
            art = {"path": rel, "url": base + rel}
            local = Path(lib_root) / rel
            size = 0
            try:
                if local.exists():
                    size = local.stat().st_size
            except Exception:
                size = 0
            if size > 0:
                art["size"] = size
                if lib.get("sha1"):
                    try:
                        h = hashlib.sha1()
                        with open(local, "rb") as f:
                            for chunk in iter(lambda: f.read(1 << 20), b""):
                                h.update(chunk)
                        if h.hexdigest() == lib["sha1"]:
                            art["sha1"] = lib["sha1"]
                    except Exception:
                        pass
            elif lib.get("size"):
                art["size"] = lib["size"]
            lib["downloads"] = {"artifact": art}
            out.append(lib)
        return out

    def _embed_loader_profile(self, profile, vid, vanilla_json, kind, repo):
        """把加载器 profile 合并进 versions/{vid}/{vid}.json

        合并后的实例：id 就是版本名、没有 inheritsFrom、mainClass 指向加载器，
        启动器（PCL2 / HMCL / 官方核心）会直接把它识别成 Fabric / Quilt 版本。
        返回 (json 路径, 错误信息)。
        """
        import copy
        vdir = Path(self.minecraft_dir) / "versions" / vid
        vdir.mkdir(parents=True, exist_ok=True)
        target = vdir / f"{vid}.json"

        base = copy.deepcopy(vanilla_json or {})
        if not (base.get("mainClass") or "").startswith("net.minecraft.client.main"):
            base = {}
            for cand in (vdir / f"{vid}.vanilla.json", target):
                try:
                    if not cand.exists():
                        continue
                    loaded = json.loads(cand.read_text(encoding="utf-8"))
                    if (loaded.get("mainClass") or "").startswith("net.minecraft.client.main"):
                        base = loaded
                        break
                except Exception:
                    continue
        if not base:
            return None, "缺少纯原版版本清单，无法内嵌（请重新下载该版本）"

        # 备份纯原版清单：以后重复执行始终基于它合并，不会叠加
        try:
            backup = vdir / f"{vid}.vanilla.json"
            backup.write_text(json.dumps(base, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

        merged = copy.deepcopy(base)
        merged["id"] = vid
        merged.pop("inheritsFrom", None)
        merged.pop("jar", None)
        merged["mainClass"] = profile.get("mainClass") or merged.get("mainClass")
        merged["arguments"] = self._merge_args(base.get("arguments"), profile.get("arguments"))

        lib_root = Path(self.minecraft_dir) / "libraries"
        libs = list(base.get("libraries") or [])
        have = {self._lib_key(l) for l in libs if self._lib_key(l)}
        added = 0
        for l in self._loader_libs_for_embed(profile.get("libraries") or [], repo, lib_root):
            k = self._lib_key(l)
            if k and k in have:
                continue
            if k:
                have.add(k)
            libs.append(l)
            added += 1
        if added == 0:
            # 加载器库一个都没并进来，说明 profile 残缺，宁可报错也不要产出半成品
            return None, "加载器 profile 里没有可用的 libraries（接口返回不完整，请重试）"
        merged["libraries"] = libs

        # 原子写入，避免启动器读到半截 json
        try:
            tmp = target.with_name(f"{vid}.json.tmp")
            tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, target)
        except Exception as e:
            return None, f"写入版本 json 失败：{e}"
        return target, ""

    def _retire_generated_loader_dirs(self, vid, prefixes):
        """把以前生成的独立加载器目录挪到备份区，避免启动器里出现重复版本"""
        import shutil
        moved = []
        vs = Path(self.minecraft_dir) / "versions"
        if not vs.exists():
            return moved
        try:
            size_ref = (vs / vid / f"{vid}.jar").stat().st_size
        except Exception:
            size_ref = -1
        for d in list(vs.iterdir()):
            try:
                if not d.is_dir():
                    continue
                nm = d.name
                if not any(nm.startswith(p) and nm.endswith("-" + vid) for p in prefixes):
                    continue
                jf = d / f"{nm}.json"
                jar = d / f"{nm}.jar"
                data = json.loads(jf.read_text(encoding="utf-8"))
                if data.get("id") != nm or data.get("inheritsFrom") != vid:
                    continue
                # 只有 jar 与原版客户端同尺寸（本程序复制的那份）才挪走，避免误动用户自己的版本
                if size_ref > 0:
                    if not jar.exists() or jar.stat().st_size != size_ref:
                        continue
                bak = Path(self.minecraft_dir) / ".pcl_embedded_backup"
                bak.mkdir(parents=True, exist_ok=True)
                dst = bak / nm
                if dst.exists():
                    shutil.rmtree(dst, ignore_errors=True)
                shutil.move(str(d), str(dst))
                moved.append(nm)
            except Exception:
                continue
        return moved

    def _find_loader_children(self, vid):
        """查找继承自本版本、且自身又带加载器的版本

        把加载器内嵌进 vid 后，这类子版本的父版本会变成 Fabric，
        可能导致双层加载器，需要提示用户。
        """
        found = []
        vs = Path(self.minecraft_dir) / "versions"
        if not vs.exists():
            return found
        for d in vs.iterdir():
            try:
                if not d.is_dir() or d.name == vid:
                    continue
                jf = d / f"{d.name}.json"
                if not jf.exists():
                    continue
                data = json.loads(jf.read_text(encoding="utf-8"))
                if data.get("inheritsFrom") != vid:
                    continue
                mc = str(data.get("mainClass") or "").lower()
                if "fabric" in mc or "quilt" in mc or "forge" in mc:
                    found.append(d.name)
            except Exception:
                continue
        return found

    def _verify_embedded_instance(self, vid):
        """自检：确认实例 json 能被启动器当成加载器版本解析、依赖文件齐全
        返回 (fatal, warns)"""
        fatal, warns = [], []
        vdir = Path(self.minecraft_dir) / "versions" / vid
        jf = vdir / f"{vid}.json"
        if not jf.exists():
            return ["版本 json 不存在"], warns
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except Exception as e:
            return [f"版本 json 解析失败：{e}"], warns
        if data.get("id") != vid:
            fatal.append(f"id 与目录名不一致（{data.get('id')}）")
        if data.get("inheritsFrom"):
            fatal.append("仍带 inheritsFrom，启动器会去父版本取文件")
        mc = str(data.get("mainClass") or "")
        if "fabric" not in mc.lower() and "quilt" not in mc.lower():
            fatal.append(f"mainClass 未指向加载器（{mc}）")
        if not (vdir / f"{vid}.jar").exists():
            fatal.append("客户端 jar 缺失")
        if not data.get("libraries"):
            fatal.append("libraries 为空")
        if not data.get("assetIndex"):
            warns.append("缺少 assetIndex")
        lib_root = Path(self.minecraft_dir) / "libraries"
        missing = []
        for lib in data.get("libraries") or []:
            if not self._rules_allow(lib.get("rules")):
                continue
            rel = self._lib_key(lib)
            if not rel:
                continue
            if not (lib_root / rel).exists():
                missing.append(rel)
        if missing:
            warns.append(f"{len(missing)} 个依赖库文件缺失（如 {missing[0]}）")
        return fatal, warns

    def _install_fabric(self, headers, vid, jar_path, vanilla_json=None):
        self.progress.emit(70, "获取 Fabric Loader 信息...")
        loaders, last_err = [], ""
        for attempt in range(2):
            try:
                fr = HTTP_SESSION.get(
                    f"https://meta.fabricmc.net/v2/versions/loader/{vid}",
                    headers=headers, timeout=(8, 30)
                )
                fr.raise_for_status()
                loaders = fr.json()
                last_err = ""
                break
            except Exception as e:
                last_err = e
                time.sleep(1.0 + attempt)
        if not loaders:
            msg = f"{vid} 暂不支持 Fabric"
            if last_err:
                msg += f"（{self._short_err(last_err)}）"
            return False, msg
        versions = self._fabric_loader_versions(loaders)
        if not versions:
            return False, f"{vid} 的 Fabric Loader 列表解析失败（接口结构可能已变更）"
        fabric_json, loader_ver, prof_err = None, versions[0], ""
        # 逐个 Loader 版本尝试拉取 profile，避免某个版本不可用时直接失败
        for cand in versions[:3]:
            self.progress.emit(76, f"安装 Fabric {cand}...")
            try:
                pr = HTTP_SESSION.get(
                    f"https://meta.fabricmc.net/v2/versions/loader/{vid}/{cand}/profile/json",
                    headers=headers, timeout=(8, 30)
                )
                pr.raise_for_status()
                pj = pr.json()
                if not (pj.get("libraries") or []):
                    raise IOError("profile 缺少 libraries")
                fabric_json = pj
                loader_ver = cand
                break
            except Exception as e:
                prof_err = e
                time.sleep(0.6)
        if fabric_json is None:
            return False, (f"{vid} 的 Fabric 安装配置获取失败：{self._short_err(prof_err)}"
                           f"（可用 Loader：{', '.join(versions[:3])}）")
        repo = "https://maven.fabricmc.net/"
        self.progress.emit(88, f"下载 Fabric {loader_ver} 依赖库...")
        miss = self._download_maven_libs(fabric_json.get("libraries") or [], repo, label="Fabric 库")
        self.progress.emit(94, "合并 Fabric 到实例...")
        target, err = self._embed_loader_profile(fabric_json, vid, vanilla_json, "fabric", repo)
        if not target:
            return False, f"Fabric 已下载但内嵌失败：{err}"
        moved = self._retire_generated_loader_dirs(vid, ("fabric-loader-", "quilt-loader-"))
        fatal, warns = self._verify_embedded_instance(vid)
        if fatal:
            return False, "内嵌后自检未通过：" + "；".join(fatal)
        kids = self._find_loader_children(vid)
        if kids:
            warns.append(f"版本 {', '.join(kids)} 继承自 {vid} 且自带加载器，"
                         f"会与内嵌版本叠加，建议直接用 {vid} 启动")
        note = ""
        if miss:
            note += f"（{miss} 个库未下完，启动器会自动补全）"
        if warns:
            note += f"（自检提示：{'；'.join(warns)}）"
        if moved:
            note += f"（旧的分开版本 {', '.join(moved)} 已移到 .pcl_embedded_backup）"
        return True, f"{vid} 已内嵌 Fabric {loader_ver}，启动器会显示为 Fabric 版本{note}"

    def _install_quilt(self, headers, vid, jar_path, vanilla_json=None):
        self.progress.emit(70, "获取 Quilt Loader 信息...")
        loaders, last_err = [], ""
        for attempt in range(2):
            try:
                qr = HTTP_SESSION.get(
                    f"https://meta.quiltmc.org/v3/versions/loader/{vid}",
                    headers=headers, timeout=(8, 30)
                )
                qr.raise_for_status()
                loaders = qr.json()
                last_err = ""
                break
            except Exception as e:
                last_err = e
                time.sleep(1.0 + attempt)
        if not loaders:
            msg = f"{vid} 暂不支持 Quilt"
            if last_err:
                msg += f"（{self._short_err(last_err)}）"
            return False, msg
        versions = self._fabric_loader_versions(loaders)
        if not versions:
            return False, f"{vid} 的 Quilt Loader 列表解析失败（接口结构可能已变更）"
        quilt_json, loader_ver, prof_err = None, versions[0], ""
        for cand in versions[:3]:
            self.progress.emit(76, f"安装 Quilt {cand}...")
            try:
                pr = HTTP_SESSION.get(
                    f"https://meta.quiltmc.org/v3/versions/loader/{vid}/{cand}/profile/json",
                    headers=headers, timeout=(8, 30)
                )
                pr.raise_for_status()
                qj = pr.json()
                if not (qj.get("libraries") or []):
                    raise IOError("profile 缺少 libraries")
                quilt_json = qj
                loader_ver = cand
                break
            except Exception as e:
                prof_err = e
                time.sleep(0.6)
        if quilt_json is None:
            return False, (f"{vid} 的 Quilt 安装配置获取失败：{self._short_err(prof_err)}"
                           f"（可用 Loader：{', '.join(versions[:3])}）")
        repo = "https://maven.quiltmc.org/repository/release/"
        self.progress.emit(88, f"下载 Quilt {loader_ver} 依赖库...")
        miss = self._download_maven_libs(quilt_json.get("libraries") or [], repo, label="Quilt 库")
        self.progress.emit(94, "合并 Quilt 到实例...")
        target, err = self._embed_loader_profile(quilt_json, vid, vanilla_json, "quilt", repo)
        if not target:
            return False, f"Quilt 已下载但内嵌失败：{err}"
        moved = self._retire_generated_loader_dirs(vid, ("fabric-loader-", "quilt-loader-"))
        fatal, warns = self._verify_embedded_instance(vid)
        if fatal:
            return False, "内嵌后自检未通过：" + "；".join(fatal)
        kids = self._find_loader_children(vid)
        if kids:
            warns.append(f"版本 {', '.join(kids)} 继承自 {vid} 且自带加载器，"
                         f"会与内嵌版本叠加，建议直接用 {vid} 启动")
        note = ""
        if miss:
            note += f"（{miss} 个库未下完，启动器会自动补全）"
        if warns:
            note += f"（自检提示：{'；'.join(warns)}）"
        if moved:
            note += f"（旧的分开版本 {', '.join(moved)} 已移到 .pcl_embedded_backup）"
        return True, f"{vid} 已内嵌 Quilt {loader_ver}，启动器会显示为 Quilt 版本{note}"

    def _java_major(self, java):
        """探测 Java 大版本号（失败返回 0）"""
        import subprocess, re
        try:
            p = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=20)
            out = (p.stderr or "") + (p.stdout or "")
            m = re.search(r'version\s+"(?:1\.)?(\d+)', out)
            if m:
                return int(m.group(1))
        except Exception:
            pass
        return 0

    def _install_forge_like(self, headers, vid, kind):
        """Forge / NeoForge：官方 installer + Java"""
        java = self._find_java()
        if not java:
            return False, f"未找到 Java，无法安装 {kind}（请先安装 Java 17+ 并配置 JAVA_HOME 或加入 PATH）"
        major = self._java_major(java)
        if major and major < 17:
            return False, f"安装 {kind} 需要 Java 17+，当前检测到 Java {major}，请升级 Java 后重试"
        self.progress.emit(68, f"获取 {kind} 版本信息...")
        if kind == "forge":
            meta_official = "https://maven.minecraftforge.net/net/minecraftforge/forge/maven-metadata.xml"
        else:
            meta_official = "https://maven.neoforged.net/releases/net/neoforged/neoforge/maven-metadata.xml"
        meta_mirror = self._maven_mirror(meta_official)
        meta_text = None
        for mu in self._ordered_urls(meta_mirror, meta_official):
            try:
                mr = HTTP_SESSION.get(mu, headers=headers, timeout=(8, 30))
                mr.raise_for_status()
                meta_text = mr.text
                break
            except Exception:
                continue
        if not meta_text:
            return False, f"获取 {kind} 版本失败（网络受限）"
        import xml.etree.ElementTree as ET
        root = ET.fromstring(meta_text)
        # 找最新正式版（不以 - 开头、不含 beta/alpha）
        versions = []
        for v in root.findall(".//version"):
            vs = (v.text or "").strip()
            if vs and not vs.startswith("-") and "beta" not in vs.lower() and "alpha" not in vs.lower():
                versions.append(vs)
        if not versions:
            return False, f"获取 {kind} 版本失败"

        # 按目标 MC 版本筛选匹配的加载器版本
        if kind == "forge":
            # Forge 版本形如 "1.20.1-47.2.0"
            cands = [v for v in versions if v.startswith(vid + "-")]
        else:
            # NeoForge 版本形如 "20.4.237"（对应 MC 1.20.4）
            short = vid[2:] if vid.startswith("1.") else vid
            cands = [v for v in versions if v.startswith(short + ".")]
        if not cands:
            return False, f"{kind} 没有匹配 Minecraft {vid} 的版本（该版本可能不支持 {kind}）"
        loader_ver = cands[-1]
        self.progress.emit(72, f"下载 {kind} 安装器 {loader_ver}...")

        if kind == "forge":
            installer_official = (f"https://maven.minecraftforge.net/net/minecraftforge/forge/"
                                  f"{vid}-{loader_ver}/{vid}-{loader_ver}-installer.jar")
            ver_dir = Path(self.minecraft_dir) / "versions" / f"{vid}-forge-{loader_ver}"
        else:
            installer_official = (f"https://maven.neoforged.net/releases/net/neoforged/neoforge/"
                                  f"{loader_ver}/neoforge-{loader_ver}-installer.jar")
            ver_dir = Path(self.minecraft_dir) / "versions" / f"{vid}-neoforge-{loader_ver}"

        installer_path = Path(self.minecraft_dir) / ".cache" / f"{kind}-{vid}-{loader_ver}-installer.jar"
        installer_path.parent.mkdir(parents=True, exist_ok=True)
        installer_mirror = self._maven_mirror(installer_official)
        if not self._download_file(
                self._ordered_urls(installer_mirror, installer_official),
                installer_path, timeout=180):
            return False, f"下载 {kind} 安装器失败（网络受限）"

        self.progress.emit(80, f"运行 {kind} 安装器（首次需下载依赖，请耐心等待）...")
        ok, out = self._run_java(java, ["-jar", str(installer_path), "--installClient", self.minecraft_dir])
        if not ok:
            return False, f"{kind} 安装失败: {out[-300:] if out else '未知错误'}"
        # 安装器返回 0 不等于版本真的落盘：Forge/NeoForge 安装器在
        # 下载依赖失败时也可能以 0 退出。这里按实际产物校验，
        # 否则启动器会显示"安装成功"但版本列表里根本没有这个实例。
        versions_root = Path(self.minecraft_dir) / "versions"
        found = None
        if ver_dir.is_dir() and (ver_dir / f"{ver_dir.name}.json").exists():
            found = ver_dir
        elif versions_root.is_dir():
            try:
                for cand in versions_root.iterdir():
                    if not cand.is_dir():
                        continue
                    nm = cand.name.lower()
                    if kind in nm and (cand / f"{cand.name}.json").exists():
                        found = cand
                        break
            except OSError:
                pass
        if found is None:
            tail = (out or "").strip().splitlines()[-5:]
            detail = " | ".join(t for t in tail if t)[:300]
            return False, (f"{kind} 安装器已退出但未生成版本目录"
                           f"（{ver_dir.name}），通常是依赖下载失败。{detail}")
        return True, f"{vid} + {kind} {loader_ver}"

    # ================= 下载工具 =================
    def _p(self, pct, text):
        try:
            self.progress.emit(int(max(0, min(100, pct))), text)
        except Exception:
            pass

    @staticmethod
    def _ordered_urls(mirror, official):
        """按「自动测速 / 镜像优先 / 官方优先」返回候选 URL 顺序"""
        return ordered_urls(mirror, official)

    def _download_file(self, urls, dest, timeout=60, on_progress=None, size_hint=None):
        """高速下载：交给 fast_download（实测选源 + 分片并行 + 慢源切换）。
        目标已存在且非空则跳过；on_progress(downloaded_bytes, total_bytes)。"""
        return fast_download(
            urls, dest, headers=self.headers, timeout=timeout,
            on_progress=on_progress, size_hint=size_hint,
            cancel_check=lambda: self.isInterruptionRequested())

    @staticmethod
    def _sha1_ok(path, expected):
        """校验文件 SHA1 是否与资源索引一致（损坏/截断时返回 False）"""
        import hashlib
        try:
            h = hashlib.sha1()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(131072), b""):
                    h.update(chunk)
            return h.hexdigest() == expected
        except Exception:
            return False

    def _verified_download(self, urls, dest, sha1=None, timeout=60, on_progress=None,
                           size_hint=None):
        """下载并在开启校验时比对 SHA1；损坏则删除重下一次，仍不符判失败。"""
        ok = self._download_file(urls, dest, timeout=timeout, on_progress=on_progress,
                                 size_hint=size_hint)
        if ok and CONFIG.get("verify_assets", True) and sha1:
            if not self._sha1_ok(dest, sha1):
                try:
                    dest.unlink()
                except Exception:
                    pass
                ok = self._download_file(urls, dest, timeout=timeout, on_progress=on_progress,
                                         size_hint=size_hint)
                if ok and not self._sha1_ok(dest, sha1):
                    ok = False
                    try:
                        dest.unlink()
                    except Exception:
                        pass
        return ok

    @staticmethod
    def _rules_allow(rules):
        """判断该 library 是否适用于当前平台与架构（有 rules 时默认不允许）"""
        if not rules:
            return True
        allowed = False
        for r in rules:
            action = r.get("action", "allow")
            osr = r.get("os") or {}
            name = osr.get("name")
            if name and name != MC_OS_NAME:
                continue
            if not _arch_rule_match(osr.get("arch")):
                continue
            if action == "allow":
                allowed = True
            elif action == "disallow":
                allowed = False
        return allowed

    @staticmethod
    def _is_natives_current(path):
        """是否为本机当前平台的 natives jar（按 slug 匹配，排除不匹配的架构包）"""
        if not path:
            return False
        p = path.lower()
        if not p.endswith(".jar") or NATIVES_SLUG not in p:
            return False
        if not IS_ARM and "-arm64" in p:
            return False
        if IS_ARM and "-x86" in p:
            return False
        return True

    @staticmethod
    def _maven_mirror(url):
        """把官方库地址映射到 BMCLAPI 国内镜像"""
        try:
            if "libraries.minecraft.net/" in url:
                return "https://bmclapi2.bangbang93.com/maven/" + url.split("libraries.minecraft.net/", 1)[1]
            if "maven.fabricmc.net/" in url:
                return "https://bmclapi2.bangbang93.com/maven/" + url.split("maven.fabricmc.net/", 1)[1]
            if "maven.quiltmc.org/" in url:
                rel = url.split("maven.quiltmc.org/", 1)[1]
                for pref in ("repository/release/", "repository/"):
                    if rel.startswith(pref):
                        rel = rel[len(pref):]
                        break
                return "https://bmclapi2.bangbang93.com/maven/" + rel
            if "/maven/" in url:
                return "https://bmclapi2.bangbang93.com" + url[url.index("/maven/"):]
        except Exception:
            pass
        return url

    def _extract_jar_to_natives(self, jar, natives_dir):
        """从 jar 中解压出本机动态库到 natives 目录"""
        import zipfile
        try:
            with zipfile.ZipFile(jar) as z:
                for name in z.namelist():
                    if name.lower().endswith(NATIVE_EXT):
                        try:
                            out = Path(natives_dir) / Path(name.replace("\\", "/")).name
                            out.parent.mkdir(parents=True, exist_ok=True)
                            with z.open(name) as src, open(out, "wb") as dst:
                                dst.write(src.read())
                        except Exception:
                            pass
        except Exception:
            pass

    def _extract_native(self, info, natives_dir):
        """下载 natives jar 并解压出本机动态库（.dll/.so/.dylib）到 natives 目录"""
        if not info or not info.get("url") or not info.get("path"):
            return
        jar = Path(self.minecraft_dir) / "libraries" / info["path"]
        if not self._download_file([self._maven_mirror(info["url"]), info["url"]], jar):
            return
        self._extract_jar_to_natives(jar, natives_dir)

    def _download_libraries(self, vjson, vid):
        """并发下载依赖库(libraries)，完成后解压 natives"""
        import threading as _th
        from concurrent.futures import ThreadPoolExecutor
        libs = vjson.get("libraries") or []
        natives_dir = Path(self.minecraft_dir) / "versions" / vid / f"{vid}-natives"
        try:
            natives_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        jobs = []           # (artifact, dest)
        native_tasks = []   # classifier 形式的 natives 信息
        for lib in libs:
            if self.isInterruptionRequested():
                break
            if not self._rules_allow(lib.get("rules")):
                continue
            dl = lib.get("downloads") or {}
            art = dl.get("artifact") or {}
            if art.get("url") and art.get("path"):
                dest = Path(self.minecraft_dir) / "libraries" / art["path"]
                jobs.append((art, dest))
            natives = lib.get("natives") or {}
            cls_key = natives.get(NATIVES_CLASSIFIER)
            if cls_key:
                arch_token = "aarch64" if IS_ARM else "64"
                cls_key = cls_key.replace("${arch}", arch_token)
                info = (dl.get("classifiers") or {}).get(cls_key)
                if info and self._is_natives_current(info.get("path")):
                    native_tasks.append(info)
            else:
                for k, v in (dl.get("classifiers") or {}).items():
                    if NATIVES_SLUG in k and self._is_natives_current(v.get("path")):
                        native_tasks.append(v)
                        break

        total = max(1, len(jobs))
        state = {"done": 0, "failed": 0}
        lock = _th.Lock()

        def dl_job(item):
            art, dest = item
            ok = self._verified_download(
                self._ordered_urls(self._maven_mirror(art["url"]), art["url"]),
                dest, sha1=art.get("sha1"), size_hint=art.get("size"))
            with lock:
                if ok:
                    state["done"] += 1
                else:
                    state["failed"] += 1
                d = state["done"] + state["failed"]
                if d % 5 == 0 or d == total:
                    self._p(10 + (d / total) * 30, f"下载依赖库 {d}/{total}")
            return ok, dest, art

        workers = cfg_int("asset_threads", 24, 1, 32)
        failed = 0
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for ok, dest, art in ex.map(dl_job, jobs):
                if not ok:
                    failed += 1
                elif self._is_natives_current(art["path"]):
                    # 1.19+ 把 natives 作为独立 artifact 提供，需解压出 dll
                    self._extract_jar_to_natives(dest, natives_dir)

        for info in native_tasks:
            if self.isInterruptionRequested():
                break
            self._extract_native(info, natives_dir)
        return failed

    def _download_maven_libs(self, libs, default_repo, label="加载器库"):
        """下载 maven 坐标形式（name + url）的库，供 Fabric / Quilt 安装器清单使用"""
        import threading as _th
        from concurrent.futures import ThreadPoolExecutor
        jobs = []
        for lib in libs or []:
            if self.isInterruptionRequested():
                break
            if not self._rules_allow(lib.get("rules")):
                continue
            if (lib.get("downloads") or {}).get("artifact"):
                continue  # 官方 downloads 格式的库由主流程负责
            name = str(lib.get("name") or "").strip()
            parts = name.split(":")
            if len(parts) < 3 or not all(parts[:3]):
                continue
            group, artifact, version = parts[0], parts[1], parts[2]
            classifier = parts[3] if len(parts) > 3 else ""
            fn = f"{artifact}-{version}{('-' + classifier) if classifier else ''}.jar"
            rel = f"{group.replace('.', '/')}/{artifact}/{version}/{fn}"
            dest = Path(self.minecraft_dir) / "libraries" / rel
            repo = str(lib.get("url") or default_repo).rstrip("/") + "/"
            official = repo + rel
            mirror = self._maven_mirror(official)
            urls = [mirror, official] if mirror != official else [official]
            jobs.append((urls, official, dest, lib.get("sha1"), lib.get("size")))

        total = max(1, len(jobs))
        state = {"done": 0, "failed": 0, "skip": 0}
        lock = _th.Lock()

        def _is_jar_file(p):
            try:
                with open(p, "rb") as f:
                    return f.read(2) == b"PK"
            except Exception:
                return False

        def one(job):
            urls, official, dest, sha1, size_hint = job
            if dest.exists() and dest.stat().st_size > 0 and _is_jar_file(dest):
                if not sha1 or self._sha1_ok(dest, sha1):
                    with lock:
                        state["skip"] += 1
                    return True
            try:
                if dest.exists():
                    dest.unlink()
            except Exception:
                pass
            ok = self._verified_download(urls, dest, sha1=sha1, timeout=90, size_hint=size_hint)
            if ok and _is_jar_file(dest):
                return True
            # 镜像返回了坏文件（HTML 报错页等）时，回退官方源重下
            try:
                if dest.exists():
                    dest.unlink()
            except Exception:
                pass
            ok = self._verified_download([official], dest, sha1=sha1, timeout=90, size_hint=size_hint)
            return bool(ok and _is_jar_file(dest))

        workers = min(8, max(2, cfg_int("asset_threads", 24, 1, 32)))
        failed_jobs = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for i, (job, ok) in enumerate(zip(jobs, ex.map(one, jobs)), 1):
                if not ok:
                    failed_jobs.append(job)
                with lock:
                    state["done"] += 1
                if i % 4 == 0 or i == total:
                    self.progress.emit(92, f"下载{label} {i}/{total}")

        # 网络抖动 / CDN 限流导致的零星失败：退避后自动补下，重试轮降低并发，
        # 已完成且校验通过的文件会被 one() 直接跳过，不会重复下载。
        retry_workers = max(2, workers // 2)
        for rnd in range(1, 3):
            if not failed_jobs or self.isInterruptionRequested():
                break
            self.progress.emit(92, f"重试{label}失败文件 {len(failed_jobs)} 个（第{rnd}轮）")
            time.sleep(1.5 * rnd)
            still = []
            with ThreadPoolExecutor(max_workers=retry_workers) as ex:
                for job, ok in zip(failed_jobs, ex.map(one, failed_jobs)):
                    if not ok:
                        still.append(job)
            failed_jobs = still
        failed = len(failed_jobs)
        return failed

    def _download_assets(self, vjson):
        """下载资源索引与全部 assets 对象（多线程）"""
        ai = vjson.get("assetIndex") or {}
        aid = ai.get("id")
        if not aid:
            return 0
        assets_dir = Path(self.minecraft_dir) / "assets"
        idx_dest = assets_dir / "indexes" / f"{aid}.json"
        mirror_idx = f"https://bmclapi2.bangbang93.com/assets/{ai['hash'][:2]}/{ai['hash']}" if ai.get("hash") else None
        idx_urls = self._ordered_urls(mirror_idx, ai.get("url"))
        if not self._download_file(idx_urls, idx_dest, timeout=60):
            return -1
        try:
            idx = json.loads(idx_dest.read_text(encoding="utf-8"))
        except Exception:
            return -1
        objs = idx.get("objects") or {}
        pending = []
        for o in objs.values():
            h = o.get("hash")
            if not h:
                continue
            dest = assets_dir / "objects" / h[:2] / h
            if dest.exists() and dest.stat().st_size > 0:
                continue
            pending.append((h, dest, o.get("size")))
        if not pending:
            return 0
        total = len(pending)
        state = {"done": 0, "failed": 0}
        import threading as _th
        from concurrent.futures import ThreadPoolExecutor
        lock = _th.Lock()

        def worker(item, report=True):
            if self.isInterruptionRequested():
                return False
            h, dest, asize = item
            urls = self._ordered_urls(
                f"https://bmclapi2.bangbang93.com/assets/{h[:2]}/{h}",
                f"https://resources.download.minecraft.net/{h[:2]}/{h}")
            ok = self._verified_download(urls, dest, sha1=h, timeout=60, size_hint=asize)
            if report:
                with lock:
                    if ok:
                        state["done"] += 1
                    else:
                        state["failed"] += 1
                    d = state["done"] + state["failed"]
                    if d % 25 == 0 or d == total:
                        self._p(40 + d / total * 50, f"下载资源文件 {d}/{total}")
            return bool(ok)

        failed_items = []
        try:
            workers = cfg_int("asset_threads", 24, 1, 32)
            with ThreadPoolExecutor(max_workers=workers) as ex:
                for item, ok in zip(pending, ex.map(worker, pending)):
                    if not ok and not self.isInterruptionRequested():
                        failed_items.append(item)
            # 零星失败（超时/限流/连接重置）退避后自动补下，重试轮降低并发，
            # 已存在且校验通过的对象会在 pending 构建阶段被跳过。
            retry_workers = max(4, workers // 3)
            for rnd in range(1, 3):
                if not failed_items or self.isInterruptionRequested():
                    break
                self._p(89, f"重试资源文件 {len(failed_items)} 个（第{rnd}轮）")
                time.sleep(1.5 * rnd)
                still = []
                with ThreadPoolExecutor(max_workers=retry_workers) as ex:
                    for item, ok in zip(
                            failed_items,
                            ex.map(lambda it: worker(it, False), failed_items)):
                        if not ok:
                            still.append(item)
                failed_items = still
        except Exception:
            pass
        # 1.6 及更早版本的虚拟资源目录
        try:
            if idx.get("virtual") or idx.get("map_to_resources"):
                vdir = assets_dir / "virtual" / ("legacy" if idx.get("map_to_resources") else aid)
                vdir.mkdir(parents=True, exist_ok=True)
                import shutil
                for name, o in objs.items():
                    h = o.get("hash")
                    if not h:
                        continue
                    src = assets_dir / "objects" / h[:2] / h
                    dst = vdir / name
                    if src.exists() and not dst.exists():
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
        except Exception:
            pass
        # 仅统计补下后仍失败的文件数（首轮失败但重试成功的不再计入）
        return len(failed_items)

    def _download_logging(self, vjson):
        """下载 log4j 配置"""
        lf = (((vjson.get("logging") or {}).get("client") or {}).get("file") or {})
        if lf.get("url") and lf.get("id"):
            dest = Path(self.minecraft_dir) / "assets" / "log_configs" / lf["id"]
            self._download_file([lf["url"]], dest)

    def run(self):
        try:
            vid = self.version_info["id"]
            vurl = self.version_info["url"]

            # 1. 版本 json（镜像 / 官方并发竞速，避免先撞慢源卡在第一步）
            self._p(2, f"获取版本信息 {vid}...")
            vjson = None
            jr = fetch_first_ok(
                self._ordered_urls(
                    f"https://bmclapi2.bangbang93.com/version/{vid}/json", vurl),
                timeout=(6, 15), headers=self.headers)
            if jr is not None:
                try:
                    vjson = jr.json()
                except Exception:
                    vjson = None
            if not vjson:
                if self.isInterruptionRequested():
                    self.finished.emit(False, "已取消")
                else:
                    self.finished.emit(
                        False,
                        f"无法获取版本 {vid} 信息：镜像与官方源均连接失败。\n"
                        "请检查网络连接或代理设置后重试；若使用了代理，可尝试关闭代理或切换下载源。")
                return

            vanilla_dir = Path(self.minecraft_dir) / "versions" / vid
            vanilla_dir.mkdir(parents=True, exist_ok=True)
            vjson_path = vanilla_dir / f"{vid}.json"
            # 若这个实例此前被内嵌过加载器，先把那份清单留个备份，再写入纯原版清单
            try:
                if vjson_path.exists():
                    old = json.loads(vjson_path.read_text(encoding="utf-8"))
                    if "fabric" in str(old.get("mainClass") or "").lower() or \
                            "quilt" in str(old.get("mainClass") or "").lower():
                        (vanilla_dir / f"{vid}.json.loader.bak").write_text(
                            json.dumps(old, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            vjson_path.write_text(
                json.dumps(vjson, indent=2, ensure_ascii=False), encoding="utf-8")
            try:
                (vanilla_dir / f"{vid}.vanilla.json").write_text(
                    json.dumps(vjson, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass

            # 2. 客户端 jar
            client_info = (vjson.get("downloads") or {}).get("client") or {}
            client_url = client_info.get("url")
            jar_path = vanilla_dir / f"{vid}.jar"
            expected_jar_sha = client_info.get("sha1")
            jar_ok = (jar_path.exists() and jar_path.stat().st_size > 100000
                      and (not expected_jar_sha or self._sha1_ok(jar_path, expected_jar_sha)))
            if jar_ok:
                self._p(10, "客户端已存在，跳过")
            else:
                if not client_url:
                    self.finished.emit(False, "版本信息缺少 client.jar 地址")
                    return
                self._p(5, f"下载 Minecraft {vid} 客户端...")

                def _jar_progress(got, total):
                    sp = self._speed_text(got)
                    if total:
                        self._p(5, f"下载客户端 {self._fmt_size(got)}/{self._fmt_size(total)} {sp}")
                    else:
                        self._p(5, f"下载客户端 {self._fmt_size(got)} {sp}")

                ok = False
                for jtry in range(3):
                    if self.isInterruptionRequested():
                        return
                    ok = self._verified_download(
                        self._ordered_urls(
                            f"https://bmclapi2.bangbang93.com/version/{vid}/client", client_url),
                        jar_path, sha1=expected_jar_sha, timeout=300,
                        on_progress=_jar_progress, size_hint=client_info.get("size"))
                    if ok:
                        break
                    if jtry < 2:
                        wait = 2 * (jtry + 1)
                        self._p(5, f"客户端下载遇到网络波动，{wait} 秒后自动重试（{jtry + 1}/2）…")
                        time.sleep(wait)
                if not ok:
                    self.finished.emit(
                        False,
                        "下载客户端失败：镜像或官方源暂时无法稳定连接（可能是网络波动、"
                        "运营商限速或并发过高）。\n\n"
                        "已下载的分片会保留，再次点击「下载」可自动续传；"
                        "若反复失败，可在设置中切换下载源（镜像/官方）或调低并发线程数后重试。")
                    return
                self._p(10, "客户端下载完成")

            # 3. 依赖库 + natives
            self._p(10, "下载依赖库(libraries)...")
            failed_libs = self._download_libraries(vjson, vid)

            # 4. 资源文件
            skipped_assets = not CONFIG.get("download_assets", True)
            if skipped_assets:
                failed_assets = 0
                self._p(88, "已按设置跳过资源文件")
            else:
                self._p(40, "下载资源文件(assets)...")
                failed_assets = self._download_assets(vjson)
            self._download_logging(vjson)

            if self.isInterruptionRequested():
                self.finished.emit(False, "已取消")
                return

            # 5. 加载器
            self._p(90, "检查加载器...")
            lt = self.loader_type
            msg = (f"原版 {vid} 已下载（含依赖库，资源文件已按设置跳过）" if skipped_assets
                   else f"原版 {vid} 已完整下载（含依赖库与资源）")
            if lt == "fabric":
                ok, msg = self._install_fabric(self.headers, vid, jar_path, vjson)
                if not ok:
                    self.finished.emit(False, msg)
                    return
            elif lt == "quilt":
                ok, msg = self._install_quilt(self.headers, vid, jar_path, vjson)
                if not ok:
                    self.finished.emit(False, msg)
                    return
            elif lt in ("forge", "neoforge"):
                ok, msg = self._install_forge_like(self.headers, vid, lt)
                if not ok:
                    self.finished.emit(False, msg)
                    return

            self._p(100, "完成")
            tail = ""
            if skipped_assets:
                tail = "\n\n提示：你在设置中关闭了「下载完整资源」，游戏启动前需用 PCL2 补全资源文件。"
            elif failed_assets < 0:
                tail = "\n\n警告：资源索引(assetIndex)获取失败，游戏可能缺少音效/语言文件，可重试下载。"
            elif failed_libs or failed_assets:
                tail = (f"\n\n提示：{failed_libs} 个库文件、{failed_assets} 个资源文件在自动重试后仍未完成。"
                        f"可再次点击\"下载\"续传（已下载且校验通过的文件会自动跳过）；"
                        f"若反复失败，建议在设置中切换下载源（镜像/官方）或调低并发线程数。")
            self.finished.emit(
                True,
                f"✓ {msg}\n文件已完整保存到 {Path(self.minecraft_dir) / 'versions' / vid}\n"
                f"无需官方启动器，可直接用 PCL2 / HMCL 等第三方启动器开始游戏。{tail}")
        except Exception as e:
            self.finished.emit(False, f"下载失败: {self._short_err(e)}")


# ============ 启动链路：命令构造 + 登录/启动线程 ============
def _java_rules_allow(rules, features=None):
    """库/参数规则在当前平台与启动特性下是否生效。

    rules 可含 os 条件与 features 条件；features 为本次启动打开的特性集合
    （如 has_custom_resolution），未列出的特性默认关闭。
    """
    if not rules:
        return True
    features = features or {}
    allowed = False
    for r in rules:
        osr = r.get("os") or {}
        name = osr.get("name")
        if name and name != MC_OS_NAME:
            continue
        if not _arch_rule_match(osr.get("arch")):
            continue
        fr = r.get("features") or {}
        feat_ok = True
        for k, v in fr.items():
            if bool(features.get(k, False)) != bool(v):
                feat_ok = False
                break
        if not feat_ok:
            continue
        allowed = (r.get("action", "allow") == "allow")
    return allowed


def find_bundled_java():
    """在启动器内置 runtime 目录下查找本机 Java 可执行文件；找到返回路径，否则 None。"""
    try:
        if RUNTIME_DIR.exists():
            for exe in RUNTIME_DIR.rglob(JAVA_EXE):
                if exe.exists():
                    return str(exe)
    except Exception:
        pass
    return None


_JAVA_EXE_CACHE = {"value": None, "ts": 0.0, "done": False}
_JAVA_EXE_TTL = 300.0   # Java 路径 5 分钟内不重复探测（磁盘查找 + rglob 并不便宜）


def find_java_executable(use_cache=True):
    """查找可用 Java：内置 runtime → JAVA_HOME → PATH → 常见安装目录（跨平台）

    结果带 TTL 缓存：设置页、启动页、下载页都会调用，每次都全盘 rglob 一次
    内置 runtime 目录属于纯浪费。
    """
    now = time.time()
    if use_cache and _JAVA_EXE_CACHE["done"] and (now - _JAVA_EXE_CACHE["ts"]) < _JAVA_EXE_TTL:
        return _JAVA_EXE_CACHE["value"]
    result = _find_java_executable_uncached()
    _JAVA_EXE_CACHE.update({"value": result, "ts": now, "done": True})
    return result


def _find_java_executable_uncached():
    bundled = find_bundled_java()
    if bundled:
        return bundled
    jh = os.environ.get("JAVA_HOME", "")
    if jh:
        cand = Path(jh) / "bin" / JAVA_EXE
        if cand.exists():
            return str(cand)
    j = shutil.which(JAVA_EXE) or shutil.which("java")
    if j:
        return j
    for base in _java_search_roots():
        if not base.exists():
            continue
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for jdk in entries:
            cand = jdk / "bin" / JAVA_EXE
            if cand.exists():
                return str(cand)
            cand2 = jdk / "Contents" / "Home" / "bin" / JAVA_EXE
            if cand2.exists():
                return str(cand2)
    return None


def _expand_args(items, features=None):
    out = []
    for it in items or []:
        if isinstance(it, str):
            out.append(it)
        elif isinstance(it, dict) and _java_rules_allow(it.get("rules"), features):
            v = it.get("value")
            out.extend(v if isinstance(v, list) else [v])
    return out


def _maven_artifact_path(coord):
    """从 Maven 坐标 group:artifact:version[:classifier] 推导本地仓库相对路径。

    Fabric 合并 json 里部分库只给坐标与 maven url，没有 downloads.artifact.path。
    """
    if not coord:
        return ""
    parts = str(coord).split(":")
    if len(parts) < 3:
        return ""
    group, artifact, version = parts[0], parts[1], parts[2]
    classifier = parts[3] if len(parts) > 3 else ""
    jar = f"{artifact}-{version}" + (f"-{classifier}" if classifier else "") + ".jar"
    return str(Path(group.replace(".", "/")) / artifact / version / jar)


def build_launch_command(minecraft_dir, vid, account, memory_mb=None,
                         width=None, height=None, extra_jvm=None):
    """按实例清单 + 当前账号拼装 JVM/游戏命令。返回 (cmd, cwd, env, log_path)。

    只做本地文件与参数拼装，不联网；缺文件/缺 Java 时抛 AuthError 给出可读原因。
    """
    base = Path(minecraft_dir)
    vdir = base / "versions" / vid
    jf = vdir / f"{vid}.json"
    if not jf.exists():
        raise AuthError(f"未找到版本 {vid} 的配置文件，请先在「游戏版本」下载")
    jar = vdir / f"{vid}.jar"
    if not jar.exists():
        raise AuthError(f"未找到 {vid} 客户端文件，请重新下载该版本")
    try:
        vjson = json.loads(jf.read_text(encoding="utf-8"))
    except Exception:
        raise AuthError(f"版本 {vid} 配置文件损坏，请重新下载")

    java = find_java_executable()
    if not java:
        raise AuthError("未找到可用的 Java 运行环境，请安装对应版本 JDK 后重试")

    # Windows 优先用 javaw.exe（GUI 子系统，不分配控制台黑框）；Unix 无独立 javaw，沿用 java。
    # 日志仍重定向到 launcher.log。
    java_gui = str(Path(java).parent / JAVAW_EXE)
    if JAVAW_EXE != JAVA_EXE and Path(java_gui).exists():
        java = java_gui

    name = str(account.get("name") or "Player")
    uuid_str = str(account.get("uuid") or offline_uuid(name))
    token = str(account.get("mc_token") or "0")
    user_type = "msa" if account.get("type") == "microsoft" else "legacy"

    # 本次启动打开的特性：固定分辨率由启动器传入；演示模式/quickPlay 均关闭
    launch_features = {"has_custom_resolution": True}

    # 类路径：客户端 jar + 已落地的依赖库
    cp = [str(jar)]
    libs_root = base / "libraries"
    for lib in vjson.get("libraries") or []:
        if not _java_rules_allow(lib.get("rules"), launch_features):
            continue
        art = (lib.get("downloads") or {}).get("artifact") or {}
        rel = art.get("path") or _maven_artifact_path(lib.get("name"))
        if rel:
            f = libs_root / rel
            if f.exists():
                cp.append(str(f))

    natives = vdir / f"{vid}-natives"
    assets = base / "assets"
    aid = (vjson.get("assetIndex") or {}).get("id") or ""

    mem = resolve_memory_mb(memory_mb)
    win_w = int(width or CONFIG.get("game_width") or 854)
    win_h = int(height or CONFIG.get("game_height") or 480)
    win_w = max(320, min(7680, win_w))
    win_h = max(240, min(4320, win_h))
    subs = {
        "auth_player_name": name,
        "auth_uuid": uuid_str,
        "auth_access_token": token,
        "auth_session": token,
        "auth_xuid": "0",
        "version_name": vid,
        "game_directory": str(base),
        "assets_root": str(assets),
        "assets_index_name": aid,
        "game_assets": str(assets / "virtual" / "legacy"),
        "clientid": "0",
        "user_type": user_type,
        "version_type": vjson.get("type", "release"),
        "launcher_name": "PCLDownloader",
        "launcher_version": APP_VERSION,
        "classpath": os.pathsep.join(cp),
        "classpath_separator": os.pathsep,
        "library_directory": str(libs_root),
        "natives_directory": str(natives),
        "resolution_width": str(win_w),
        "resolution_height": str(win_h),
    }

    def sub(s):
        for k, v in subs.items():
            s = s.replace("${" + k + "}", str(v))
        return s

    arguments = vjson.get("arguments") or {}
    jvm_raw = _expand_args(arguments.get("jvm"), launch_features)
    game_raw = _expand_args(arguments.get("game"), launch_features)
    # 1.13 之前的老版本：minecraftArguments 是一整行字符串
    if not game_raw and vjson.get("minecraftArguments"):
        game_raw = vjson["minecraftArguments"].split()

    # 去掉模板里未被替换的 quickPlay 占位（空参数会让游戏同时要求两个入口）
    qp_flags = {"--quickPlayPath", "--quickPlaySingleplayer", "--quickPlayMultiplayer",
                 "--quickPlayRealms"}
    clean_game, skip_next = [], False
    for a in game_raw:
        if skip_next:
            skip_next = False
            continue
        if str(a) in qp_flags:
            skip_next = True
            continue
        if str(a).startswith("--quickPlay"):
            continue
        out = sub(str(a))
        # 仍残留 quickPlay 占位的值参数一并丢弃
        if "${quickPlay" in out:
            skip_next = True
            continue
        clean_game.append(out)
    game_args = clean_game

    # 去掉原版 jvm 参数里自带的 -cp，统一由我们注入
    clean_jvm, skip_next = [], False
    for a in jvm_raw:
        if skip_next:
            skip_next = False
            continue
        if a in ("-cp", "-classpath"):
            skip_next = True
            continue
        clean_jvm.append(sub(str(a)))

    # 低内存 / 低停顿 JVM 调优：G1GC + 控制空闲堆占用，避免游戏常驻多余内存
    xms = max(256, min(1024, mem // 4))
    jvm_low = [
        f"-Xmx{mem}M",
        f"-Xms{xms}M",
        f"-Xmn{max(256, mem // 4)}M",
        "-XX:+UseG1GC",
        "-XX:+ParallelRefProcEnabled",
        "-XX:MaxGCPauseMillis=200",
        "-XX:+UnlockExperimentalVMOptions",
        "-XX:+DisableExplicitGC",
        "-XX:G1NewSizePercent=20",
        "-XX:G1ReservePercent=20",
        "-XX:MaxHeapFreeRatio=30",
        "-XX:MinHeapFreeRatio=15",
    ]
    # 用户自定义附加 JVM 参数（安全兜底：去掉可能覆盖类路径/主类的危险项）
    raw_extra = extra_jvm if extra_jvm is not None else str(CONFIG.get("jvm_extra") or "")
    extra_jvm_args = []
    try:
        for tok in shlex.split(raw_extra, posix=True):
            if tok in ("-cp", "-classpath", "-jar"):
                continue
            extra_jvm_args.append(tok)
    except Exception:
        for tok in str(raw_extra).split():
            if tok not in ("-cp", "-classpath", "-jar"):
                extra_jvm_args.append(tok)

    cmd = [java] + jvm_low + extra_jvm_args + clean_jvm + ["-cp", subs["classpath"]]
    cmd.append(vjson.get("mainClass") or "net.minecraft.client.main.Main")
    cmd += game_args

    env = os.environ.copy()
    env["JAVA_HOME"] = str(Path(java).parent.parent)
    log_path = vdir / "launcher.log"
    return cmd, str(base), env, str(log_path)


class JavaSetupThread(QThread):
    """检测不到 Java 时，后台下载并解压内置 JDK 到 runtime 目录。"""
    progress = Signal(str, int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel = False

    def request_cancel(self):
        self._cancel = True

    def run(self):
        import zipfile
        import tarfile
        import stat
        try:
            RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
            # Windows 用 zip；Linux / macOS 用 tar.gz（Adoptium 官方分发包）
            is_tar = not IS_WIN
            archive = RUNTIME_DIR / ("jdk.tar.gz" if is_tar else "jdk.zip")

            dm = download_manager()
            tid = dm.begin("Java 运行环境", dest=archive, kind="Java",
                           interrupt=self.request_cancel, thread=self)

            def _cb(done_bytes, total_bytes):
                dm.report(tid, done=done_bytes, total=total_bytes)
                pct = int(done_bytes * 100 / total_bytes) if total_bytes else 0
                self.progress.emit("正在下载 Java 运行环境…", max(0, min(100, pct)))

            # 走统一高速下载入口：测速选源 + 多连接分片并行 + 慢源自动切换 + 断点续传
            ok = fast_download(
                JAVA_DOWNLOAD_URLS, archive,
                timeout=120, on_progress=_cb,
                cancel_check=lambda: dm.check(
                    tid, extra=lambda: self._cancel or self.isInterruptionRequested()),
                segments=8, size_hint=0,
            )
            if dm.is_cancelled(tid) or self._cancel or self.isInterruptionRequested():
                dm.finish(tid, False, "已停止")
                return
            if not ok:
                dm.finish(tid, False, "Java 下载失败")
                self.failed.emit("Java 自动下载失败：网络不可用或全部源速度过低，请检查网络后重试")
                return
            dm.finish(tid, True, "Java 下载完成")

            self.progress.emit("正在解压 Java 运行环境…", 100)
            if is_tar:
                with tarfile.open(archive, "r:gz") as t:
                    t.extractall(RUNTIME_DIR)
            else:
                with zipfile.ZipFile(archive) as z:
                    z.extractall(RUNTIME_DIR)

            if not IS_WIN:
                # Unix 下补可执行位，避免解压后 java 无法启动
                for exe in RUNTIME_DIR.rglob(JAVA_EXE):
                    try:
                        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                    except Exception:
                        pass

            java = find_bundled_java()
            if java:
                # 新装的 runtime 必须让 find_java_executable 的 TTL 缓存失效，
                # 否则接下来 5 分钟内还会一直返回「未检测到 Java」
                _JAVA_EXE_CACHE.update({"value": None, "ts": 0.0, "done": False})
                try:
                    archive.unlink()
                except Exception:
                    pass
                self.done.emit(java)
                return
            self.failed.emit("解压后未在 runtime 目录找到 Java 可执行文件")
        except Exception as e:
            self.failed.emit(friendly_error(e, "Java 自动下载失败"))


def _parse_version(v):
    """把 1.26.3 / v1.26.3-rc1 解析成可比较的三元组 (主, 次, 修订)。"""
    s = str(v or "").strip().lstrip("vV")
    nums = []
    for part in re.split(r"[.\-+_]", s):
        if part.isdigit():
            nums.append(int(part))
        elif nums:
            break
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


# 常见异常/英文报错 -> 中文说明。命中关键词即返回；本身已是中文的消息原样保留。
_ERROR_RULES = [
    (("timed out", "timeout", "read timed out", "connect timeout", "超时"),
     "网络请求超时：服务器响应太慢或当前网络不稳定，请检查网络后重试；也可在设置里切换下载源/镜像。"),
    (("connection reset", "connection aborted", "connection refused", "failed to establish",
      "could not connect", "network is unreachable", "name or service not known",
      "temporary failure in name resolution", "dns", "无法连接", "连接失败", "连接被重置"),
     "无法连接到服务器：可能是网络断开、防火墙/代理拦截，或域名解析失败。请检查网络、代理设置或稍后重试。"),
    (("proxy", "代理"),
     "代理连接失败：请检查系统/启动器的代理设置是否正确，或暂时关闭代理后重试。"),
    (("ssl", "certificate", "cert verify", "证书"),
     "HTTPS 证书校验失败：可能是网络代理/抓包工具篡改了证书，或系统时间不正确。请关闭可疑代理、校准系统时间后重试。"),
    (("403", "forbidden", "rate limit", "api rate limit", "too many requests", "429"),
     "访问被拒绝或请求过于频繁（GitHub 接口限流）：请稍后再试，或在设置中切换下载源；若使用了代理，可更换节点。"),
    (("404", "not found", "does not exist", "no such file", "找不到", "不存在"),
     "资源不存在（404）：可能是版本/模组已下架、链接失效，或所选版本与加载器不匹配。请刷新版本列表或更换版本。"),
    (("500", "502", "503", "504", "bad gateway", "service unavailable", "gateway timeout"),
     "服务器暂时不可用（5xx）：这是远端服务的问题，请稍后重试，或切换到镜像源。"),
    (("permission denied", "errno 13", "access is denied", "拒绝访问", "权限"),
     "没有文件读写权限：请检查目标目录是否被占用、是否需要管理员权限，或更换游戏目录/备份目录。"),
    (("no space left", "errno 28", "disk full", "磁盘空间"),
     "磁盘空间不足：请清理磁盘或在设置中清理临时文件/旧版本后重试。"),
    (("errno 2", "no such file or directory", "cannot find the path", "系统找不到指定的路径"),
     "找不到所需文件或目录：可能已被移动/删除，或游戏目录设置不正确。请在设置中重新选择正确的 .minecraft 目录。"),
    (("sha256", "checksum", "hash mismatch", "校验失败", "完整性"),
     "文件完整性校验失败：下载可能被中断或损坏，已自动删除损坏文件，请重新下载；若反复失败请切换网络/下载源。"),
    (("java", "jre", "jdk", "无法找到 java", "java 版本"),
     "Java 运行环境异常：请在设置中重新自动下载/选择正确的 Java 版本（不同 MC 版本需要的 Java 版本不同）。"),
    (("microsoft", "ms login", "device code", "oauth", "授权", "登录失败"),
     "微软登录失败：请确认网络可访问微软登录服务、账号密码正确，并按提示完成设备码授权；若反复失败可改用离线账号。"),
    (("json", "decode", "parse", "invalid json", "解析"),
     "数据解析失败：服务器返回内容异常或版本文件损坏，请刷新列表/重新下载该版本。"),
    (("unzip", "zipfile", "bad zip", "not a zip", "压缩包"),
     "压缩包损坏或不是有效的 ZIP：下载不完整，请重新下载；若为源码包则不能直接作为程序运行。"),
    (("keyerror", "indexerror", "typeerror", "attributeerror", "valueerror"),
     "程序内部数据异常：请尝试刷新版本/资源列表或重启启动器；若仍复现，请在「游戏日志与崩溃诊断」中导出日志反馈。"),
]


def friendly_error(ex, context=""):
    """把异常对象或英文错误文本转成中文说明。

    - 已是中文（含 CJK 且没有明显英文异常前缀）的消息原样返回，避免重复翻译；
    - 命中规则表返回对应中文；未命中时保留原始信息，避免吞掉排查线索。
    context 非空时作为前缀（如“下载失败”）。
    """
    if ex is None:
        msg = ""
    elif isinstance(ex, BaseException):
        msg = f"{type(ex).__name__}: {ex}" if str(ex) else type(ex).__name__
    else:
        msg = str(ex)
    raw = msg.strip()
    low = raw.lower()
    zh = ""
    for keys, text in _ERROR_RULES:
        if any(k in low for k in keys):
            zh = text
            break
    if not zh:
        # 本身主要是中文，直接保留；否则给一个通用兜底并附上原始摘要
        if re.search(r"[\u4e00-\u9fff]", raw):
            zh = raw
        else:
            zh = "操作失败，请检查网络、磁盘空间与游戏目录设置后重试。"
            if raw:
                zh += f"（原始信息：{raw[:160]}）"
    # 原文已是中文且本身带场景词（如“下载失败：…”）时不再重复加前缀
    if context and zh and not (re.search(r"[\u4e00-\u9fff]", raw) and context[:2] in raw):
        return f"{context}：{zh}"
    return zh


class UpdateCheckThread(QThread):
    """后台查询 GitHub 最新 Release，比对版本号。"""
    available = Signal(dict)
    up_to_date = Signal()
    failed = Signal(str)

    def __init__(self, repo, current_version, parent=None):
        super().__init__(parent)
        self.repo = (repo or "").strip()
        self.current = current_version

    def run(self):
        if not self.repo:
            self.failed.emit("未配置更新仓库（GitHub owner/name）")
            return
        try:
            url = UPDATE_REPO_API.format(repo=self.repo)
            r = HTTP_SESSION.get(url, timeout=(8, 15),
                                 headers={"Accept": "application/vnd.github+json"})
            r.raise_for_status()
            data = r.json()
            tag = str(data.get("tag_name") or "")
            if not tag:
                self.failed.emit("Release 信息为空")
                return
            dl, sha256 = _pick_release_asset(data.get("assets") or [])
            # GitHub API 通常不返回 asset digest；从 SHA256SUMS.txt 补齐，
            # 拉取失败则保持空串（下载线程会跳过强制校验，不阻断更新）。
            if not sha256 and dl:
                try:
                    sha256 = _fetch_release_sha256(
                        self.repo, tag, Path(dl).name)
                except Exception:
                    sha256 = ""
            vm = re.match(r"[vV]?(\d+(?:\.\d+){0,2})", tag.strip())
            clean_ver = vm.group(1) if vm else tag.lstrip("vV")
            info = {
                "version": clean_ver,
                "tag": tag,
                "notes": data.get("body") or "",
                "url": dl,
                "sha256": sha256,
                "prerelease": bool(data.get("prerelease")),
            }
            if _parse_version(tag) > _parse_version(self.current):
                self.available.emit(info)
            else:
                self.up_to_date.emit()
        except requests.exceptions.RequestException as e:
            self.failed.emit(friendly_error(e, "检查更新失败"))
        except Exception as e:
            self.failed.emit(friendly_error(e, "检查更新失败"))


class UpdateDownloadThread(QThread):
    """后台下载新版 EXE 到 update 目录，完成后交给替换流程。"""
    progress = Signal(str, int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, url, parent=None, expected_sha256=""):
        super().__init__(parent)
        self.url = url
        self.expected_sha256 = (expected_sha256 or "").strip().lower()

    def run(self):
        tid = None
        dm = None
        try:
            UPDATE_DIR.mkdir(parents=True, exist_ok=True)
            dest = UPDATE_DIR / f"PCLDownloader_new{UPDATE_BIN_SUFFIX}"

            def _discard_bad():
                # 校验失败时连同分片/单文件临时块一起清掉，避免损坏分片被反复续传复用
                import shutil as _shutil
                for _x in (dest,
                           dest.with_name(dest.name + ".part"),
                           dest.with_name(dest.name + ".parts")):
                    try:
                        if _x.is_dir():
                            _shutil.rmtree(_x, ignore_errors=True)
                        elif _x.exists():
                            _x.unlink()
                    except Exception:
                        pass

            # 删除上次残留，避免 fast_download 的幂等逻辑跳过无效旧文件
            try:
                if dest.exists():
                    dest.unlink()
            except Exception:
                pass
            # 旧的新包已经被删除，旧断点标记随之失效；先清掉，避免下载失败后
            # 下次启动仍按旧标记去恢复一个并不存在的文件。
            clear_pending_update(UPDATE_DIR)

            dm = download_manager()
            tid = dm.begin("新版本更新包", dest=dest, kind="更新",
                           interrupt=lambda: self.requestInterruption(), thread=self)

            def _cb(done_bytes, total_bytes):
                dm.report(tid, done=done_bytes, total=total_bytes)
                pct = int(done_bytes * 100 / total_bytes) if total_bytes else 0
                self.progress.emit("正在下载新版本…", max(0, min(100, pct)))

            def _fail(msg, discard=False):
                if discard:
                    _discard_bad()
                dm.finish(tid, False, msg)
                self.failed.emit(msg)

            # GitHub 资产国内易被限速，优先走加速代理，再回退直连
            if "/releases/download/" in self.url:
                urls = ["https://ghfast.top/" + self.url,
                        "https://gh-proxy.com/" + self.url,
                        "https://ghproxy.net/" + self.url,
                        self.url]
            else:
                urls = [self.url]
            ok = fast_download(urls, dest, timeout=120,
                               on_progress=_cb,
                               cancel_check=lambda: dm.check(
                                   tid, extra=self.isInterruptionRequested))
            if dm.is_cancelled(tid) or self.isInterruptionRequested():
                # 用户取消：把已下载的新包/分片一并清掉，避免没有断点标记的
                # 80MB 孤儿文件留在更新目录里占空间。
                _discard_bad()
                dm.finish(tid, False, "已停止")
                self.progress.emit("已停止下载更新", 0)
                return
            if not ok:
                dm.finish(tid, False, "更新包下载失败")
                self.failed.emit("新版下载失败，请检查网络后重试")
                return
            if not dest.exists() or dest.stat().st_size < 1_000_000:
                _fail("下载文件不完整，请重试", discard=True)
                return
            # 文件类型校验：确认下到的确实是本平台可执行文件，而不是源码包/错误页面。
            # 这一步能拦住「Release 里误选了 Source code.zip」这类情况。
            if not _is_expected_binary(dest):
                _fail(
                    "下载的文件不是有效的程序包（可能是源码包或错误内容），已删除并停止更新",
                    discard=True)
                return
            # SHA256 完整性校验：防止下载被劫持/截断/加速代理返回错误内容
            if self.expected_sha256:
                self.progress.emit("正在校验文件完整性…", 100)
                h = hashlib.sha256()
                try:
                    with open(dest, "rb") as f:
                        for chunk in iter(lambda: f.read(1024 * 1024), b""):
                            h.update(chunk)
                except Exception as e:
                    _fail("校验文件失败：" + str(e)[:120], discard=True)
                    return
                actual = h.hexdigest()
                if actual != self.expected_sha256:
                    _fail(
                        "文件校验失败，可能下载不完整或被篡改，已删除并停止更新"
                        f"（期望 {self.expected_sha256[:12]}… 实际 {actual[:12]}…）",
                        discard=True)
                    return
            # 校验大文件期间用户仍可能点停止；再次确认后再把任务标记为完成。
            if dm.is_cancelled(tid) or self.isInterruptionRequested():
                _discard_bad()
                dm.finish(tid, False, "已停止")
                self.progress.emit("已停止下载更新", 0)
                return
            # 只有全部校验通过才标记为已完成，失败时下载中心应显示错误而不是“已完成”。
            dm.finish(tid, True, "更新包下载完成")
            self.done.emit(str(dest))
        except Exception as e:
            msg = friendly_error(e, "更新下载失败")
            if dm is not None and tid is not None:
                try:
                    dm.finish(tid, False, msg)
                except Exception:
                    pass
            self.failed.emit(msg)


class MSLoginThread(QThread):
    """微软设备码登录：后台轮询，界面只负责展示短码与进度"""
    code_ready = Signal(dict)
    done = Signal(dict)
    failed = Signal(str)

    def run(self):
        try:
            device = ms_start_device_code()
            self.code_ready.emit(device)
            tok = ms_poll_device_code(
                device, should_stop=lambda: self.isInterruptionRequested())
            acc = ms_exchange_to_account(tok["access_token"], tok.get("refresh_token"))
            self.done.emit(acc)
        except AuthError as e:
            self.failed.emit(friendly_error(e))
        except requests.exceptions.RequestException as e:
            self.failed.emit(friendly_error(e, "微软登录失败"))
        except Exception as e:
            self.failed.emit(friendly_error(e, "微软登录失败"))


class LaunchThread(QThread):
    """拉起游戏进程：会话令牌校验/续期在后台做，启动结果回传 UI"""
    started_ok = Signal(str)
    failed = Signal(str)

    def __init__(self, minecraft_dir, vid, account, memory_mb=None, parent=None):
        super().__init__(parent)
        self.minecraft_dir = minecraft_dir
        self.vid = vid
        self.account = account
        self.memory_mb = memory_mb

    def run(self):
        try:
            acc = dict(self.account or {})
            # 微软账号：令牌临期先静默续期；续期失败不阻断，保留旧令牌尝试启动
            if acc.get("type") == "microsoft" and acc.get("ms_refresh"):
                try:
                    refreshed = ms_refresh_account(acc["ms_refresh"])
                    acc.update(refreshed)
                    upsert_account(acc)
                except AuthError:
                    pass
            cmd, cwd, env, log_path = build_launch_command(
                self.minecraft_dir, self.vid, acc, self.memory_mb)
            try:
                with open(log_path, "ab") as lf:
                    lf.write(f"\n===== 启动 {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode("utf-8"))
                    # 进程组隔离 + 日志重定向：Windows 用 creationflags 隐藏控制台；
                    # Unix 用独立会话（start_new_session）脱离启动器进程组。
                    popen_kwargs = dict(
                        cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                        stdout=lf, stderr=subprocess.STDOUT)
                    if IS_WIN:
                        flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                                 | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
                        popen_kwargs["creationflags"] = flags
                    else:
                        popen_kwargs["start_new_session"] = True
                    proc = subprocess.Popen(cmd, **popen_kwargs)
                self.started_ok.emit(f"游戏已启动：{self.vid}（PID {proc.pid}）")
            except OSError as e:
                raise AuthError(f"进程启动失败：{str(e)[:100]}")
        except AuthError as e:
            self.failed.emit(friendly_error(e))
        except Exception as e:
            self.failed.emit(friendly_error(e, "启动游戏失败"))


# ============ MC 风格物品槽与选择面板 ============
def _item_short_name(iid):
    iid = str(iid or "")
    if iid in ITEM_NAME_CN:
        return ITEM_NAME_CN[iid]
    parts = iid.split(":")[-1].split("_")
    if parts[-1] in ARMOR_PART and parts[0] in ARMOR_MAT:
        return ARMOR_MAT[parts[0]] + ARMOR_PART[parts[-1]]
    if parts[-1] in TOOL_KIND and parts[0] in TOOL_MAT:
        return TOOL_MAT[parts[0]] + TOOL_KIND[parts[-1]]
    return "_".join(parts).replace("_", " ")


def _item_matches(iid, text):
    text = str(text or "").strip().lower()
    if not text:
        return True
    return text in iid.lower() or text in _item_short_name(iid).lower()


def _item_color(iid):
    iid = str(iid or "")
    if any(k in iid for k in ("sword", "axe", "pickaxe", "shovel", "hoe", "shears", "flint", "trident", "bow", "crossbow", "arrow", "shield", "spear")):
        return "#C7A26A"
    if any(k in iid for k in ("helmet", "chestplate", "leggings", "boots", "elytra", "turtle")):
        return "#7E91B8"
    if any(k in iid for k in ("apple", "bread", "beef", "porkchop", "chicken", "mutton", "carrot", "potato", "melon", "pie", "cookie", "stew", "soup", "honey", "stew")):
        return "#E08A5A"
    if any(k in iid for k in ("log", "planks", "slab", "stairs", "door", "fence", "wood", "sapling", "cane", "cocoa", "seeds")):
        return "#9C7A4E"
    if any(k in iid for k in ("stone", "cobblestone", "smooth", "anvil", "stonecutter", "brick", "quartz", "obsidian", "glowstone", "glass", "bar", "iron_bars")):
        return "#8E949D"
    if any(k in iid for k in ("diamond", "emerald", "lapis", "amethyst", "coal", "gold", "iron", "redstone", "slime", "gunpowder", "bone", "string", "leather", "nugget", "stick", "pearl", "eye", "rod", "star", "book", "bottle", "bucket")):
        return "#B7C2CC"
    return "#6E7681"


class ItemSlot(QWidget):
    """单个 MC 风格物品槽：右键编辑属性，左键选中。"""

    edited = Signal(object)
    cleared = Signal(object)

    def __init__(self, slot_label, source="inv", parent=None):
        super().__init__(parent)
        self.slot_label = slot_label
        self.source = source
        self.item = None
        self.setFixedSize(44, 44)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_menu)
        self.setCursor(QCursor(Qt.PointingHandCursor))

    def set_item(self, item):
        self.item = item
        self.update()

    def _open_menu(self, pos):
        menu = QMenu(self)
        act_edit = menu.addAction("编辑属性")
        act_edit.setEnabled(self.item is not None)
        act_clear = menu.addAction("清空槽位")
        act_clear.setEnabled(self.item is not None)
        act = menu.exec(self.mapToGlobal(pos))
        if act == act_edit and self.item is not None:
            self.edited.emit(self.item)
        elif act == act_clear and self.item is not None:
            self.cleared.emit(self.item)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#2F3136"))
        p.setPen(QPen(QColor("#17181B"), 1))
        p.drawRect(self.rect().adjusted(1, 1, -2, -2))
        p.setPen(QPen(QColor("#464950"), 1))
        p.drawRect(self.rect().adjusted(3, 3, -4, -4))

        if not self.item:
            p.setPen(QColor("#55595F"))
            p.setFont(QFont("Microsoft YaHei UI", 12))
            p.drawText(self.rect(), Qt.AlignCenter, "+")
            return

        iid = str(self.item.get("id", ""))
        color = QColor(_item_color(iid))
        icon = QRect(13, 7, 18, 18)
        p.fillRect(icon, color)
        p.setPen(QPen(QColor(255, 255, 255, 35), 1))
        p.drawRect(icon)

        p.setPen(QColor("#E9ECF0"))
        p.setFont(QFont("Microsoft YaHei UI", 8))
        text = _item_short_name(iid)
        p.drawText(QRect(4, 25, 36, 14), Qt.AlignCenter, text)

        count = int(self.item.get("count", 1) or 1)
        if count > 1:
            p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Bold))
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QRect(24, 27, 17, 14), Qt.AlignRight, str(count))

        if self.item.get("enchant"):
            p.fillRect(QRect(3, 3, 6, 6), QColor("#C9A7FF"))

        tip = f"{iid}\n数量：{count}"
        if self.item.get("enchant"):
            tip += f"\n附魔：{self.item['enchant']}"
        if self.item.get("display"):
            tip += f"\n名称：{self.item['display']}"
        self.setToolTip(tip)


class InventoryPanel(QWidget):
    """还原 MC 背包布局：装备/副手 + 27 格物品栏 + 9 格快捷栏。"""

    itemsChanged = Signal()
    editRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = "inv"
        self.inv = []
        self.ender = []
        self.equip = []
        self.slots = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        self.equip_box = QHBoxLayout()
        self.equip_box.setSpacing(8)
        self.equip_row = QGridLayout()
        self.equip_row.setSpacing(8)
        self.equip_box.addLayout(self.equip_row)
        self.equip_box.addStretch()
        layout.addLayout(self.equip_box)

        self.inv_box = QHBoxLayout()
        self.inv_grid = QGridLayout()
        self.inv_grid.setSpacing(8)
        self.inv_box.addLayout(self.inv_grid)
        self.inv_box.addStretch()
        layout.addLayout(self.inv_box)

        self.hotbar_box = QHBoxLayout()
        self.hotbar_grid = QGridLayout()
        self.hotbar_grid.setSpacing(8)
        self.hotbar_box.addLayout(self.hotbar_grid)
        self.hotbar_box.addStretch()
        layout.addLayout(self.hotbar_box)

        self._build_equip_slots()
        self._build_inventory_slots()

    def _build_equip_slots(self):
        cols = 0
        for key, label in EQUIP_SLOT_LABELS.items():
            slot = ItemSlot(f"装备:{label}", source="equip")
            slot.edited.connect(lambda item, k=key: self._edit_equip(k, item))
            slot.cleared.connect(lambda item, k=key: self._clear_equip(k, item))
            self.slots[f"equip:{key}"] = slot
            self.equip_row.addWidget(slot, 0, cols)
            name = QLabel(label)
            name.setStyleSheet("color: #9AA0A6; font-size: 9px;")
            name.setAlignment(Qt.AlignCenter)
            self.equip_row.addWidget(name, 1, cols)
            cols += 1

    def _build_inventory_slots(self):
        for n in range(36):
            slot = ItemSlot(str(n), source="inv")
            slot.edited.connect(lambda item, n=n: self._edit_inv(n, item))
            slot.cleared.connect(lambda item, n=n: self._clear_inv(n, item))
            self.slots[f"inv:{n}"] = slot
            if n < 9:
                self.hotbar_grid.addWidget(slot, 0, n)
            else:
                self.inv_grid.addWidget(slot, (n - 9) // 9, (n - 9) % 9)

    def set_view(self, view):
        self.view = view
        self._refresh_visibility()

    def load(self, inv, ender, equip):
        self.inv = list(inv or [])
        self.ender = list(ender or [])
        self.equip = list(equip or [])
        self._reload_slots()

    def _refresh_visibility(self):
        show_equip = self.view in ("inv", "equip")
        show_inv = self.view in ("inv", "ender")
        for key, slot in self.slots.items():
            if key.startswith("equip:"):
                slot.setVisible(show_equip)
            else:
                slot_num = int(key.split(":", 1)[1])
                visible = show_inv and (self.view != "ender" or slot_num < 27)
                slot.setVisible(visible)

    def _reload_slots(self):
        active = self.ender if self.view == "ender" else self.inv
        by_slot = {it["slot"]: it for it in active if isinstance(it.get("slot"), int)}
        for n in range(36):
            self.slots[f"inv:{n}"].set_item(by_slot.get(n))
        equip_by_label = {str(it["slot"]): it for it in self.equip}
        for key, label in EQUIP_SLOT_LABELS.items():
            self.slots[f"equip:{key}"].set_item(equip_by_label.get(f"装备:{label}"))
        self._refresh_visibility()

    def collect_current(self):
        if self.view == "inv":
            return self._collect_inv()
        if self.view == "ender":
            return self._collect_ender()
        return list(self.equip)

    def collect_inv(self):
        return self._collect_inv()

    def collect_ender(self):
        return self._collect_ender()

    def collect_equip(self):
        return list(self.equip)

    def _collect_inv(self):
        out = []
        for n in range(36):
            item = self.slots[f"inv:{n}"].item
            if item:
                row = dict(item)
                row["slot"] = n
                out.append(row)
        return out

    def _collect_ender(self):
        out = []
        for n in range(27):
            item = self.slots[f"inv:{n}"].item
            if item:
                row = dict(item)
                row["slot"] = n
                out.append(row)
        return out

    def _edit_inv(self, n, item):
        self.editRequested.emit(item)

    def _clear_inv(self, n, item):
        self._reload_slots()
        self.itemsChanged.emit()

    def _edit_equip(self, key, item):
        self.editRequested.emit(item)

    def _clear_equip(self, key, item):
        self.equip = [x for x in self.equip if str(x["slot"]) != f"装备:{EQUIP_SLOT_LABELS[key]}"]
        self._reload_slots()
        self.itemsChanged.emit()

    def add_item(self, item):
        if self.view == "equip":
            for key, label in EQUIP_SLOT_LABELS.items():
                if not any(str(x["slot"]) == f"装备:{label}" for x in self.equip):
                    row = dict(item)
                    row["slot"] = f"装备:{label}"
                    self.equip.append(row)
                    self._reload_slots()
                    self.itemsChanged.emit()
                    return True
            return False
        max_slot = 27 if self.view == "ender" else 36
        for n in range(max_slot):
            if not self.slots[f"inv:{n}"].item:
                row = dict(item)
                row["slot"] = n
                if self.view == "ender":
                    self.ender.append(row)
                else:
                    self.inv.append(row)
                self._reload_slots()
                self.itemsChanged.emit()
                return True
        return False

    def clear_current(self):
        if self.view == "inv":
            self.inv = []
        elif self.view == "ender":
            self.ender = []
        else:
            self.equip = []
        self._reload_slots()
        self.itemsChanged.emit()


class ItemPickerDialog(QDialog):
    """创造式物品选择面板：搜索后点选物品。"""

    def __init__(self, parent=None, current_id=""):
        super().__init__(parent)
        self.selected_id = current_id
        self.setWindowTitle("选择物品")
        self.resize(560, 480)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索物品，例如 钻石、剑、苹果、diamond、sword、apple")
        self.search.textChanged.connect(self._render)
        layout.addWidget(self.search)

        self.grid = QGridLayout()
        self.grid.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setLayout(self.grid)
        scroll.setWidget(body)
        layout.addWidget(scroll)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._render()

    def _render(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        text = self.search.text().strip()
        ids = [x for x in COMMON_ITEMS if _item_matches(x, text)]
        cols = 8
        for i, iid in enumerate(ids):
            btn = QPushButton(_item_short_name(iid))
            btn.setFixedSize(60, 52)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setStyleSheet(f"""
                QPushButton {{ background: {glass_btn_bg()}; color: {TEXT_PRIMARY};
                    border: 1px solid {glass_btn_border()}; border-radius: 8px; font-size: 10px; }}
                QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; color: {PRIMARY_COLOR}; }}
            """)
            btn.clicked.connect(lambda _=False, v=iid: self._choose(v))
            self.grid.addWidget(btn, i // cols, i % cols)

    def _choose(self, iid):
        self.selected_id = iid
        self.accept()


class ItemEditDialog(QDialog):
    """右键物品后打开的属性编辑面板。"""

    def __init__(self, parent=None, item=None):
        super().__init__(parent)
        self.item = item or {}
        self.setWindowTitle("编辑物品属性")
        self.resize(420, 360)
        layout = QVBoxLayout(self)

        self.id_edit = QLineEdit(str(self.item.get("id", "")))
        self.count_edit = QSpinBox()
        self.count_edit.setRange(1, 64)
        self.count_edit.setValue(int(self.item.get("count", 1) or 1))
        self.damage_edit = QSpinBox()
        self.damage_edit.setRange(0, 100000)
        self.damage_edit.setValue(int(self.item.get("damage", 0) or 0))
        self.enchant_edit = QLineEdit(str(self.item.get("enchant", "")))
        self.name_edit = QLineEdit(str(self.item.get("display", "")))

        for label, edit in [
            ("物品 ID", self.id_edit), ("数量", self.count_edit),
            ("耐久/损伤", self.damage_edit), ("附魔（id=等级; id=等级）", self.enchant_edit),
            ("名称/Lore", self.name_edit),
        ]:
            layout.addWidget(QLabel(label))
            layout.addWidget(edit)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def result_item(self):
        raw = self.item.get("raw")
        iid = self.id_edit.text().strip()
        if iid and ":" not in iid:
            iid = f"minecraft:{iid}"
        return {
            "slot": self.item.get("slot", 0),
            "id": iid,
            "count": self.count_edit.value(),
            "damage": self.damage_edit.value(),
            "enchant": self.enchant_edit.text().strip(),
            "display": self.name_edit.text().strip(),
            "raw": raw,
        }


# ============ 游戏日志 / 崩溃报告诊断 ============
def collect_game_logs(minecraft_dir):
    """收集可供查看的关键日志：各版本 launcher.log、latest/debug 日志、崩溃报告。

    返回 [(Path, 显示名)]，按修改时间倒序。只收集存在且非空的文件。
    """
    root = Path(minecraft_dir)
    items = []

    def _add(path, label):
        try:
            if path.is_file() and path.stat().st_size > 0:
                items.append((path, label))
        except OSError:
            pass

    versions = root / "versions"
    if versions.is_dir():
        for vd in versions.iterdir():
            if vd.is_dir():
                _add(vd / "launcher.log", f"启动日志 · {vd.name}")

    logs_dir = root / "logs"
    if logs_dir.is_dir():
        _add(logs_dir / "latest.log", "游戏日志 · latest.log")
        _add(logs_dir / "debug.log", "游戏日志 · debug.log")

    crash_dir = root / "crash-reports"
    if crash_dir.is_dir():
        try:
            crashes = sorted(crash_dir.glob("*.txt"),
                             key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            crashes = []
        for cf in crashes:
            _add(cf, f"崩溃报告 · {cf.name}")

    try:
        items.sort(key=lambda x: x[0].stat().st_mtime, reverse=True)
    except OSError:
        pass
    return items


def collect_game_log_cleanup_files(minecraft_dir):
    """收集可安全清理的日志类文件：logs/ 与 crash-reports/ 内全部文件、各版本 launcher.log。

    只删文件、保留目录；不触碰 mods/saves/资源包等用户数据。
    """
    root = Path(minecraft_dir)
    files = []

    def _walk_files(d):
        if not d.is_dir():
            return
        try:
            for p in d.rglob("*"):
                if p.is_file():
                    files.append(p)
        except OSError:
            pass

    _walk_files(root / "logs")
    _walk_files(root / "crash-reports")
    versions = root / "versions"
    if versions.is_dir():
        for vd in versions.iterdir():
            if vd.is_dir():
                lp = vd / "launcher.log"
                if lp.is_file():
                    files.append(lp)
    # 去重（同一文件可能被多个规则命中）
    seen = set()
    uniq = []
    for f in files:
        try:
            key = str(f.resolve())
        except OSError:
            key = str(f)
        if key not in seen:
            seen.add(key)
            uniq.append(f)
    return uniq


class GameLogDialog(QDialog):
    """游戏日志 / 崩溃报告查看器：搜索过滤、复制、导出、打开目录、自动刷新。"""

    MAX_READ_BYTES = 2 * 1024 * 1024  # 单文件最多读取尾部 2MB，避免大日志卡顿

    def __init__(self, minecraft_dir, parent=None):
        super().__init__(parent)
        self.root = Path(minecraft_dir)
        self.files = []
        self.current_path = None
        self.current_label = ""
        self._full_text = ""
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self._auto_refresh)
        self.setWindowTitle("游戏日志与崩溃报告")
        self.resize(980, 660)
        self._build_ui()
        self._scan()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        top = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("输入关键词过滤当前日志（如 ERROR、Exception、mod 名）…")
        self.search_edit.textChanged.connect(self._apply_filter)
        top.addWidget(self.search_edit, 1)
        self.auto_chk = QCheckBox("自动刷新")
        self.auto_chk.toggled.connect(self._toggle_auto)
        top.addWidget(self.auto_chk)
        layout.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(10)
        self.file_list = QListWidget()
        self.file_list.setFixedWidth(290)
        self.file_list.currentRowChanged.connect(self._on_select)
        body.addWidget(self.file_list)

        right = QVBoxLayout()
        right.setSpacing(8)
        self.meta_label = QLabel("选择左侧文件查看")
        self.meta_label.setWordWrap(True)
        self.meta_label.setStyleSheet(
            f"font-size:12px; color:{TEXT_SECONDARY}; line-height:1.4;")
        right.addWidget(self.meta_label)

        self.text_view = QPlainTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setStyleSheet(
            f"QPlainTextEdit {{ background:{CARD_BG}; color:{TEXT_PRIMARY}; "
            f"border:1px solid {BORDER_COLOR}; border-radius:8px; padding:8px; "
            f"font-family:Consolas,'Courier New',monospace; font-size:12px; }}")
        right.addWidget(self.text_view, 1)

        btn_row = QHBoxLayout()
        self.copy_btn = QPushButton("复制当前内容")
        self.export_btn = QPushButton("导出为文件")
        self.dir_btn = QPushButton("打开所在文件夹")
        self.refresh_btn = QPushButton("刷新列表")
        for b in (self.copy_btn, self.export_btn, self.dir_btn, self.refresh_btn):
            b.setFixedHeight(32)
            b.setCursor(QCursor(Qt.PointingHandCursor))
            b.setStyleSheet(
                f"QPushButton {{ background:{CARD_BG}; color:{PRIMARY_COLOR}; "
                f"border:1px solid {PRIMARY_COLOR}; border-radius:6px; padding:0 14px; font-size:12px; }}"
                f"QPushButton:hover {{ background:{NAV_SELECTED}; }}")
            btn_row.addWidget(b)
        btn_row.addStretch()
        right.addLayout(btn_row)

        self.copy_btn.clicked.connect(self._copy)
        self.export_btn.clicked.connect(self._export)
        self.dir_btn.clicked.connect(self._open_dir)
        self.refresh_btn.clicked.connect(self._scan)

        body.addLayout(right, 1)
        layout.addLayout(body, 1)

        bottom = QHBoxLayout()
        bottom.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.setFixedHeight(32)
        close_btn.setCursor(QCursor(Qt.PointingHandCursor))
        close_btn.setStyleSheet(
            f"QPushButton {{ background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
            f"stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_COLOR}); color:white; border: 1px solid {glass_btn_border()}; "
            f"border-radius:6px; padding:0 22px; font-size:12px; }}")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        layout.addLayout(bottom)

        self.finished.connect(self._stop_timer)

    def _scan(self):
        """重新扫描文件列表；尽量保持当前选中文件。"""
        prev = self.current_path
        self.files = collect_game_logs(self.root)
        self.file_list.blockSignals(True)
        self.file_list.clear()
        select_row = 0
        for idx, (path, label) in enumerate(self.files):
            try:
                size = human_size(path.stat().st_size)
                mtime = time.strftime("%m-%d %H:%M", time.localtime(path.stat().st_mtime))
            except OSError:
                size, mtime = "", ""
            self.file_list.addItem(f"{label}\n{mtime}  {size}")
            if prev is not None and str(path) == str(prev):
                select_row = idx
        self.file_list.blockSignals(False)
        if self.files:
            self.file_list.setCurrentRow(select_row)
        else:
            self.current_path = None
            self._full_text = ""
            self.meta_label.setText("未找到游戏日志或崩溃报告。\n启动一次游戏后，日志与崩溃报告将出现在这里。")
            self.text_view.setPlainText("")

    def _on_select(self, row):
        if row < 0 or row >= len(self.files):
            return
        self.current_path, self.current_label = self.files[row]
        self._load_current()

    def _read_tail(self, path):
        try:
            size = path.stat().st_size
            with open(path, "rb") as f:
                if size > self.MAX_READ_BYTES:
                    f.seek(size - self.MAX_READ_BYTES)
                    data = f.read()
                    nl = data.find(b"\n")
                    if 0 <= nl < 4096:
                        data = data[nl + 1:]
                    prefix = "（文件较大，仅显示末尾约 2MB；完整内容请导出查看）\n\n"
                else:
                    data = f.read()
                    prefix = ""
            return prefix + data.decode("utf-8", "replace")
        except Exception as e:
            return f"读取日志失败：{e}"

    def _load_current(self):
        if not self.current_path:
            return
        try:
            self._last_size = self.current_path.stat().st_size
        except OSError:
            self._last_size = -1
        self._full_text = self._read_tail(self.current_path)
        self._meta_base = f"{self.current_label}　·　{self.current_path}"
        self._apply_filter()

    def _apply_filter(self):
        if not self.current_path:
            return
        kw = self.search_edit.text().strip().lower()
        if not kw:
            self.text_view.setPlainText(self._full_text)
            self.meta_label.setText(self._meta_base)
            return
        matched = [ln for ln in self._full_text.splitlines() if kw in ln.lower()]
        self.text_view.setPlainText("\n".join(matched))
        self.meta_label.setText(
            f"{self._meta_base}\n筛选「{self.search_edit.text().strip()}」命中 {len(matched)} 行")

    def _toggle_auto(self, checked):
        if checked:
            self._timer.start()
        else:
            self._timer.stop()

    def _stop_timer(self):
        try:
            self._timer.stop()
        except Exception:
            pass

    def _auto_refresh(self):
        if not self.current_path or not self.current_path.exists():
            return
        try:
            if self.current_path.stat().st_size == getattr(self, "_last_size", -1):
                return
        except OSError:
            return
        self._load_current()

    def _copy(self):
        if not self.text_view.toPlainText():
            QMessageBox.information(self, "复制", "当前没有可复制的内容。")
            return
        QApplication.clipboard().setText(self.text_view.toPlainText())
        QMessageBox.information(self, "复制", "已复制当前显示内容到剪贴板。")

    def _export(self):
        if not self.current_path or not self.text_view.toPlainText():
            QMessageBox.information(self, "导出", "当前没有可导出的内容。")
            return
        default_name = self.current_path.name
        out, _ = QFileDialog.getSaveFileName(
            self, "导出日志", default_name, "文本文件 (*.txt *.log)")
        if not out:
            return
        try:
            with open(out, "w", encoding="utf-8") as f:
                f.write(self.text_view.toPlainText())
            QMessageBox.information(self, "导出", f"已导出到：\n{out}")
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def _open_dir(self):
        if not self.current_path:
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current_path.parent)))


# ============ 可视化区块地图 ============
class RegionMapWidget(QWidget):
    """参考 MCA Selector 的区块地图：32×32 区块粒度预览，左键/拖拽选择区块。"""

    selectionChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dims = []
        self.dim_index = -1
        self.selected = set()
        self.cell = 6
        self.region = 32 * self.cell
        self.pad = 18
        self._drag = False
        self._drag_action = True
        self.setMinimumSize(1000, 520)
        self.setMouseTracking(True)
        self.setToolTip("左键点击或拖拽：选择 / 取消选择区块；悬停查看区块坐标")

    def set_dims(self, dims):
        self.dims = dims or []
        self.dim_index = 0 if self.dims else -1
        self.selected = set()
        if self.dims:
            for f in self.dims[0].get("files", []):
                self._select_file_present(f)
        self.update()
        self.selectionChanged.emit()

    def set_dim(self, idx):
        if 0 <= idx < len(self.dims):
            self.dim_index = idx
            self.update()
            self.selectionChanged.emit()

    def current_files(self):
        if self.dim_index < 0:
            return []
        return self.dims[self.dim_index].get("files", [])

    def bounds(self):
        files = self.current_files()
        xs = [f["rx"] for f in files if f.get("rx") is not None]
        zs = [f["rz"] for f in files if f.get("rz") is not None]
        if not xs:
            return 0, 0, 0, 0
        return min(xs), max(xs), min(zs), max(zs)

    def _select_file_present(self, f):
        cells = f.get("cells") or []
        for cz in range(32):
            for cx in range(32):
                if cz < len(cells) and cx < len(cells[cz]) and cells[cz][cx]:
                    self.selected.add((f.get("rx"), f.get("rz"), cx, cz))

    def chunk_at(self, pos):
        minrx, _, minrz, _ = self.bounds()
        for f in self.current_files():
            if f.get("rx") is None:
                continue
            x = self.pad + (f["rx"] - minrx) * self.region
            z = self.pad + (f["rz"] - minrz) * self.region
            if x <= pos.x() < x + self.region and z <= pos.y() < z + self.region:
                cx = min(31, max(0, (pos.x() - x) // self.cell))
                cz = min(31, max(0, (pos.y() - z) // self.cell))
                return f, int(cx), int(cz)
        return None

    @staticmethod
    def chunk_key(f, cx, cz):
        return (f.get("rx"), f.get("rz"), cx, cz)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#15181D"))
        files = self.current_files()
        if not files:
            p.setPen(QColor("#8A919B"))
            p.drawText(self.rect(), Qt.AlignCenter, "暂无可视化区块数据")
            return

        minrx, _, minrz, _ = self.bounds()
        for f in files:
            if f.get("rx") is None:
                continue
            base_x = self.pad + (f["rx"] - minrx) * self.region
            base_z = self.pad + (f["rz"] - minrz) * self.region
            region_rect = QRect(base_x, base_z, self.region - 1, self.region - 1)
            p.fillRect(region_rect, QColor("#262A31"))
            cells = f.get("cells") or []
            for cz in range(32):
                for cx in range(32):
                    present = cz < len(cells) and cx < len(cells[cz]) and cells[cz][cx]
                    key = self.chunk_key(f, cx, cz)
                    rect = QRect(base_x + cx * self.cell, base_z + cz * self.cell,
                                 self.cell - 1, self.cell - 1)
                    if key in self.selected:
                        color = QColor(PRIMARY_COLOR)
                    elif present:
                        color = QColor("#2F9E62")
                    else:
                        color = QColor("#22262D")
                    p.fillRect(rect, color)
            p.setPen(QPen(QColor("#3A3F47"), 1))
            p.drawRect(region_rect)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        hit = self.chunk_at(event.position().toPoint())
        if not hit:
            return
        f, cx, cz = hit
        self._drag = True
        self._drag_action = self.chunk_key(f, cx, cz) not in self.selected
        self._toggle_chunk(f, cx, cz, self._drag_action)

    def mouseMoveEvent(self, event):
        hit = self.chunk_at(event.position().toPoint())
        if self._drag and hit:
            f, cx, cz = hit
            self._toggle_chunk(f, cx, cz, self._drag_action)
            return
        if hit:
            f, cx, cz = hit
            cells = f.get("cells") or []
            present = cz < len(cells) and cx < len(cells[cz]) and cells[cz][cx]
            wx = f["rx"] * 32 + cx
            wz = f["rz"] * 32 + cz
            status = "已生成" if present else "空区块"
            QToolTip.showText(event.globalPosition().toPoint(),
                              f"{status} 区块 ({wx}, {wz})\n区域文件：{f['name']}", self)

    def mouseReleaseEvent(self, event):
        self._drag = False

    def _toggle_chunk(self, f, cx, cz, select):
        k = self.chunk_key(f, cx, cz)
        if select:
            self.selected.add(k)
        else:
            self.selected.discard(k)
        self.update()
        self.selectionChanged.emit()

    def select_all(self):
        for f in self.current_files():
            self._select_file_present(f)
        self.update()
        self.selectionChanged.emit()

    def clear_selection(self):
        self.selected.clear()
        self.update()
        self.selectionChanged.emit()

    def invert_selection(self):
        all_keys = set()
        for f in self.current_files():
            for cz in range(32):
                for cx in range(32):
                    all_keys.add(self.chunk_key(f, cx, cz))
        self.selected = all_keys - self.selected
        self.update()
        self.selectionChanged.emit()

    def selected_chunks(self):
        return list(self.selected)

    def selected_files(self):
        result = []
        for f in self.current_files():
            rx, rz = f.get("rx"), f.get("rz")
            if any(k[0] == rx and k[1] == rz for k in self.selected):
                result.append(f)
        return result


# ============ 自定义背景容器 ============
# ============ Minecraft 像素元素（纯代码绘制，无外部图片，契合玻璃主题） ============
_MC_PIX_CACHE = {}


def _mc_noise(i, j, seed):
    return ((i * 73856093) ^ (j * 19349663) ^ (seed * 83492791)) & 7


def _mc_color(hex_color, alpha):
    c = QColor(hex_color)
    c.setAlpha(int(max(0, min(255, alpha))))
    return c


def mc_block_pixmap(kind, size, alpha=205):
    """生成一个 8x8 像素风 MC 方块（草方块/钻石/红石/金块/绿宝石），半透明玻璃化。"""
    key = (kind, int(size), int(alpha))
    cached = _MC_PIX_CACHE.get(key)
    if cached is not None:
        return cached
    size = max(8, int(size))
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, False)
    n = 8
    cw = size / n
    seed = {"grass": 1, "diamond": 2, "redstone": 3, "gold": 4, "emerald": 5}.get(kind, 1)

    def cell(i, j, hexc, a=alpha):
        p.fillRect(QRectF(i * cw, j * cw, cw + 0.6, cw + 0.6), _mc_color(hexc, a))

    if kind == "grass":
        dirt = ["#7A4E2D", "#6E4526", "#8A5A34"]
        grass = ["#5FB83A", "#6CC24A", "#4E9E3C"]
        for j in range(n):
            for i in range(n):
                cell(i, j, dirt[_mc_noise(i, j, seed) % 3])
        for j in (0, 1):
            for i in range(n):
                cell(i, j, grass[_mc_noise(i, j, seed + 9) % 3])
        # 草皮向下的锯齿
        for i in range(n):
            if (i * 3 + seed) % 4 == 0:
                cell(i, 2, grass[_mc_noise(i, 2, seed + 9) % 3])
    elif kind == "diamond":
        base = ["#2BB7C9", "#239EAF", "#37C9DA"]
        for j in range(n):
            for i in range(n):
                cell(i, j, base[_mc_noise(i, j, seed) % 3])
        for (i, j) in [(2, 2), (3, 2), (4, 2), (3, 3), (4, 3), (3, 4), (4, 4), (5, 4), (4, 5)]:
            cell(i, j, "#BFF7FB", int(alpha * 0.95))
    elif kind == "redstone":
        base = ["#C93A2E", "#B02E24", "#D84A3C"]
        for j in range(n):
            for i in range(n):
                cell(i, j, base[_mc_noise(i, j, seed) % 3])
        for (i, j) in [(3, 3), (4, 3), (3, 4), (4, 4), (2, 5), (5, 2)]:
            cell(i, j, "#FF8A7A", int(alpha * 0.95))
    elif kind == "gold":
        base = ["#D9A92E", "#C29322", "#E8BC45"]
        for j in range(n):
            for i in range(n):
                cell(i, j, base[_mc_noise(i, j, seed) % 3])
        for (i, j) in [(2, 2), (3, 2), (4, 2), (5, 2), (2, 3), (5, 3), (2, 4), (3, 4), (4, 4), (5, 4)]:
            cell(i, j, "#FBE88A", int(alpha * 0.9))
    else:  # emerald
        base = ["#2FBF86", "#27A674", "#3CD397"]
        for j in range(n):
            for i in range(n):
                cell(i, j, base[_mc_noise(i, j, seed) % 3])
        for (i, j) in [(3, 2), (4, 2), (2, 3), (3, 3), (4, 3), (5, 3), (3, 4), (4, 4), (3, 5)]:
            cell(i, j, "#A7F3D0", int(alpha * 0.92))

    # 玻璃反光（左上到右下的白色渐变）
    gloss = QLinearGradient(0, 0, size, size)
    gloss.setColorAt(0.0, QColor(255, 255, 255, int(alpha * 0.16)))
    gloss.setColorAt(0.45, QColor(255, 255, 255, int(alpha * 0.03)))
    gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(0, 0, size, size), gloss)
    # 像素描边
    pen = QPen(QColor(255, 255, 255, int(alpha * 0.35)))
    pen.setWidth(max(1, size / 48))
    p.setPen(pen)
    p.drawRect(QRectF(pen.width() / 2, pen.width() / 2, size - pen.width(), size - pen.width()))
    p.end()
    _MC_PIX_CACHE[key] = pm
    return pm


# ============ 导航功能像素图标（方块 / 怪物 / 角色，8x8 字符矩阵） ============
# '.' 为透明；每个图标自带调色板，保持 MC 辨识度，同时在玻璃背景上清晰。
_MC_NAV_ICONS = {
    "grass": {
        "pal": {"g": "#57B53A", "G": "#6CC24A", "d": "#7A4E2D", "D": "#8A5A34"},
        "rows": [
            "gggggggg", "gGgggGgg", "gdgdgdgd", "dddddddd",
            "dDddDddd", "ddddDddd", "dDddddDd", "dddddddd",
        ],
    },
    "diamond": {
        "pal": {"b": "#2BB7C9", "B": "#1E8FA0", "w": "#BFF7FB"},
        "rows": [
            "bbbbbbbb", "bBbbbbBb", "bbwbbwbb", "bwwwwwwb",
            "bwwwwwwb", "bbwbbwbb", "bBbbbbBb", "bbbbbbbb",
        ],
    },
    "command": {
        "pal": {"o": "#D98A3A", "O": "#C4762C", "w": "#FFF3D6"},
        "rows": [
            "oooooooo", "oOooooOo", "ooWooooo", "oWWWWWWo",
            "oWWWWWWo", "ooWooooo", "oOooooOo", "oooooooo",
        ],
    },
    "glowstone": {
        "pal": {"y": "#C9A24B", "Y": "#E3C56E", "w": "#FFF6D8"},
        "rows": [
            "yyyyyyyy", "yYwyyYwy", "yyyyyyyy", "ywYyywyY",
            "yyyyyyyy", "yYwyyyyy", "yyyyYwyy", "yyyyyyyy",
        ],
    },
    "crafting": {
        "pal": {"k": "#5E3D22", "W": "#C9915A", "b": "#8A5A34", "B": "#9C6A3D"},
        "rows": [
            "kkkkkkkk", "kWWWWWWk", "kWkWWkWk", "kWWkWWkW",
            "kkkkkkkk", "bBbBbBbB", "bbbbbbbb", "BbBbBbBb",
        ],
    },
    "chest": {
        "pal": {"k": "#4A2F1A", "b": "#8A5A34", "B": "#9C6A3D", "s": "#CFD3DA", "l": "#F5D042"},
        "rows": [
            "kkkkkkkk", "kbbbbbbk", "kBbbbbBk", "kssssssk",
            "kbbllbbk", "kbbllbbk", "kBbbbbBk", "kkkkkkkk",
        ],
    },
    "book": {
        "pal": {"r": "#3A6EA5", "R": "#4A82C0", "w": "#EEF2F7", "k": "#274A73"},
        "rows": [
            "rrrrrrww", "rRrrrrww", "rrrrrrww", "rrrrrrww",
            "rrrrrrww", "rRrrrrww", "rrrrrrww", "kkkkkkkk",
        ],
    },
    "enderchest": {
        "pal": {"p": "#3A2A55", "P": "#4A376B", "k": "#1D1530", "g": "#3DDC97"},
        "rows": [
            "pppppppp", "pkkkkkkp", "pkPPPPkp", "pkkkkkkp",
            "pkggggkp", "pkggggkp", "pkkkkkkp", "pppppppp",
        ],
    },
    "hourglass": {
        "pal": {"w": "#8A6A3A", "s": "#E8D9A0"},
        "rows": [
            "wwwwwwww", "wssssssw", "wssssssw", "wwssssww",
            "wwssssww", "wssssssw", "wssssssw", "wwwwwwww",
        ],
    },
    "camera": {
        "pal": {"k": "#2B2F36", "K": "#3A404A", "w": "#DFE6EE", "l": "#57C7E8"},
        "rows": [
            "kkkkkkkk", "kkkkkkkk", "kkwwwwkk", "kwKKKKwk",
            "kwKllKwk", "kwKKKKwk", "kkwwwwkk", "kkkkkkkk",
        ],
    },
    "download": {
        "pal": {"b": "#38BDF8", "w": "#E0F7FF", "B": "#0EA5E9"},
        "rows": [
            "........", "bbbwwbbb", "bbbwwbbb", "bbwwwwbb",
            "bwwwwwwb", "........", "BBBBBBBB", "BBBBBBBB",
        ],
    },
    "creeper": {
        "pal": {"g": "#57B53A", "G": "#6CC24A", "k": "#16240F"},
        "rows": [
            "gggggggg", "gGggggGg", "gkggggkg", "gkggggkg",
            "gggkkggg", "ggkkkkgg", "gkkkkkkg", "gkggggkg",
        ],
    },
    "player": {
        "pal": {"b": "#4A2F1C", "s": "#B8845C", "w": "#E8EEF5", "e": "#3A5AA8", "k": "#3A2417"},
        "rows": [
            "bbbbbbbb", "bbbbbbbb", "bssssssb", "bsweewsb",
            "bssssssb", "bsskkssb", "bssssssb", "bbbbbbbb",
        ],
    },
    "lever": {
        "pal": {"s": "#9AA3AD", "S": "#C7CDD6", "k": "#5B6470"},
        "rows": [
            "........", "....SS..", "...SS...", "..SS....",
            ".SS.....", "SS......", "ssssssss", "kkkkkkkk",
        ],
    },
}

NAV_ICONS = {
    "启动": "grass",
    "游戏版本": "diamond",
    "MOD": "command",
    "光影": "glowstone",
    "材质包": "crafting",
    "整合包": "chest",
    "版本管理": "book",
    "存档": "enderchest",
    "备份": "hourglass",
    "截图": "camera",
    "下载": "download",
    "AI": "creeper",
    "账号": "player",
    "设置": "lever",
}

_NAV_ICON_PIX_CACHE = {}


def mc_nav_pixmap(name, size=18, active=False):
    """渲染导航像素图标；active 时带主题色柔光（选中/悬停）。"""
    cache_key = (name, int(size), bool(active))
    cached = _NAV_ICON_PIX_CACHE.get(cache_key)
    if cached is not None:
        return cached
    data = _MC_NAV_ICONS.get(name) or _MC_NAV_ICONS["grass"]
    pad = 4 if active else 2
    canvas = int(size) + pad * 2
    pm = QPixmap(canvas, canvas)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    if active:
        glow_color = QColor(globals().get("PRIMARY_COLOR", "#35E0E8"))
        glow = QRadialGradient(canvas / 2, canvas / 2, size * 0.95)
        glow.setColorAt(0.0, QColor(glow_color.red(), glow_color.green(), glow_color.blue(), 70))
        glow.setColorAt(1.0, QColor(glow_color.red(), glow_color.green(), glow_color.blue(), 0))
        p.fillRect(QRectF(0, 0, canvas, canvas), glow)
    p.setRenderHint(QPainter.Antialiasing, False)
    cell = size / 8.0
    ox = (canvas - size) / 2.0
    oy = (canvas - size) / 2.0
    pal = data["pal"]
    for j, row in enumerate(data["rows"]):
        for i, ch in enumerate(row):
            if ch == "." or ch not in pal:
                continue
            p.fillRect(QRectF(ox + i * cell, oy + j * cell, cell + 0.5, cell + 0.5), QColor(pal[ch]))
    if active:
        # 轻微提亮，强化选中反馈
        p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
        p.fillRect(QRectF(ox, oy, size, size), QColor(255, 255, 255, 26))
    p.end()
    _NAV_ICON_PIX_CACHE[cache_key] = pm
    return pm


def mc_nav_icon_pair(key):
    """返回 (普通 QIcon, 选中高亮 QIcon)；悬停/选中模式均为高亮。"""
    name = NAV_ICONS.get(key, "grass")
    normal_pm = mc_nav_pixmap(name, 18, False)
    active_pm = mc_nav_pixmap(name, 18, True)
    normal = QIcon()
    normal.addPixmap(normal_pm, QIcon.Normal)
    normal.addPixmap(active_pm, QIcon.Active)
    normal.addPixmap(active_pm, QIcon.Selected)
    active = QIcon()
    active.addPixmap(active_pm, QIcon.Normal)
    active.addPixmap(active_pm, QIcon.Active)
    active.addPixmap(active_pm, QIcon.Selected)
    return normal, active


class _FloatingBlocks(QWidget):
    """启动页右侧缓慢漂浮的 MC 方块群（鼠标穿透、随页面销毁）。"""

    _BLOCKS = [
        ("grass",    0.18, 0.16, 58, 0.0, 1.00, 205),
        ("diamond",  0.72, 0.08, 44, 1.7, 0.85, 200),
        ("redstone", 0.78, 0.40, 50, 3.1, 1.15, 200),
        ("gold",     0.24, 0.58, 40, 4.4, 0.95, 195),
        ("emerald",  0.52, 0.80, 38, 2.3, 1.10, 200),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._t = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def _tick(self):
        self._t += 0.033
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        for kind, fx, fy, size, phase, speed, alpha in self._BLOCKS:
            cx = w * fx
            cy = h * fy + math.sin(self._t * speed + phase) * 11
            rot = math.sin(self._t * 0.55 + phase) * 4.0
            # 柔和光晕
            glow = QRadialGradient(cx, cy, size * 0.95)
            glow.setColorAt(0.0, QColor(120, 220, 255, 34))
            glow.setColorAt(1.0, QColor(120, 220, 255, 0))
            p.fillRect(QRectF(cx - size, cy - size, size * 2, size * 2), glow)
            pm = mc_block_pixmap(kind, size, alpha)
            p.save()
            p.translate(cx, cy)
            p.rotate(rot)
            p.drawPixmap(int(-size / 2), int(-size / 2), pm)
            p.restore()
        p.end()


class _LauncherPage(QWidget):
    """启动页：宽屏时在卡片右侧显示漂浮 MC 方块，窄屏自动隐藏避免遮挡。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.decor = _FloatingBlocks(self)
        self.anchor = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self._place)

    def _place(self):
        try:
            if self.anchor is None or not self.anchor.isVisible():
                return
            right = self.anchor.geometry().right()
            x = right + 28
            if self.width() - x < 170:
                self.decor.hide()
                return
            self.decor.show()
            self.decor.setGeometry(x, 70, self.width() - x - 24, self.height() - 150)
        except Exception:
            pass


class _BgWidget(QWidget):
    """中心容器：底色 + 可选自定义背景（静态图片或循环动态视频，封面裁切、可调不透明度）。"""

    # 视频加载/播放失败时发出中文说明，设置页据此提示（不弹阻塞对话框）
    videoError = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pix = QPixmap()
        self._lum = None
        self._t = 0.0
        # 按 (尺寸, 填充模式) 缓存缩放后的背景帧，避免每次重绘都对大图做平滑缩放
        self._scaled = None
        self._scale_key = None
        # 动态壁纸（视频）状态
        self._is_video = False
        self._player = None
        self._sink = None
        self._audio = None
        self._frame_connected = False
        self._err_connected = False
        self._frame = QImage()
        self._video_size = QSize()
        self._video_rect = None
        self._frame_count = 0
        # 流畅度优化：按墙钟时间对视频帧重绘限帧，避免高帧率视频把 GUI 线程压满
        self._last_draw_ms = 0.0
        self._draw_interval = 0.0  # ms，0 表示跟随视频原始帧率
        self._paused = False
        # 暗角渐变按尺寸缓存，避免每帧重建 QRadialGradient
        self._vignette = None
        self._vignette_key = None
        self._recalc_frame_cap()
        self._aurora_timer = QTimer(self)
        self._aurora_timer.setInterval(50)
        self._aurora_timer.timeout.connect(self._tick)
        self._reload()

    def _reload(self):
        global _BG_VIDEO_ERR
        # 先释放上一个视频播放器，避免切换背景后仍在后台解码/发声
        self._stop_video()
        self._pix = QPixmap()
        self._scaled = None
        self._scale_key = None
        self._frame = QImage()
        self._video_size = QSize()
        self._video_rect = None
        self._frame_count = 0
        self._is_video = False
        _BG_VIDEO_ERR = ""
        path = str(CONFIG.get("bg_image") or "")
        enabled = bool(CONFIG.get("bg_enabled")) and bool(path)
        if enabled and _is_video_bg(path):
            # 动态壁纸：交给 QMediaPlayer 解码，帧到达后在 paintEvent 中合成
            self._is_video = True
            self._start_video(path)
        elif enabled:
            try:
                p = QPixmap(path)
                if not p.isNull():
                    # 背景图按长边 3200 降采样，避免 4K/原图（数十 MB 位图）常驻内存
                    if p.width() > 3200 or p.height() > 3200:
                        p = p.scaled(3200, 3200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    self._pix = p
            except Exception:
                self._pix = QPixmap()
        # 记录背景平均亮度，供按钮/文字对比度自适应（视频在首帧到达后再采样）
        try:
            global _BG_LUM
            if self._is_video:
                self._lum = None
            else:
                self._lum = self._luminance() if not self._pix.isNull() else None
            _BG_LUM = self._lum
        except Exception:
            self._lum = None
            _BG_LUM = None
        self.update()
        self._sync_aurora()

    def _start_video(self, path):
        """启动静音循环视频壁纸；QtMultimedia 缺失或加载失败时给出中文说明并回退。"""
        global _BG_VIDEO_ERR
        try:
            from PySide6.QtMultimedia import QMediaPlayer, QVideoSink, QAudioOutput
        except Exception as e:
            msg = "当前程序缺少视频播放组件（QtMultimedia），无法使用动态壁纸；请改用静态图片。"
            _BG_VIDEO_ERR = msg
            self._is_video = False
            self.videoError.emit(msg)
            self.update()
            self._sync_aurora()
            return
        try:
            self._player = QMediaPlayer(self)
            self._sink = QVideoSink(self)
            self._player.setVideoSink(self._sink)
            # Qt6 静音需通过 QAudioOutput；壁纸默认静音，避免突然出声
            try:
                self._audio = QAudioOutput(self)
                self._audio.setMuted(True)
                self._player.setAudioOutput(self._audio)
            except Exception:
                try:
                    self._player.setMuted(True)  # 兼容旧版 Qt5 接口
                except Exception:
                    pass
            try:
                self._player.setLoops(QMediaPlayer.Loops.Infinite)
            except Exception:
                try:
                    self._player.setLoops(QMediaPlayer.Infinite)
                except Exception:
                    pass
            self._sink.videoFrameChanged.connect(self._on_video_frame)
            self._frame_connected = True
            self._player.errorOccurred.connect(self._on_video_error)
            self._err_connected = True
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
        except Exception as e:
            msg = _video_exc_cn(e)
            _BG_VIDEO_ERR = msg
            self._is_video = False
            self._stop_video()  # 清理可能已创建的半成品播放器
            self.videoError.emit(msg)
            self.update()
            self._sync_aurora()

    def _stop_video(self):
        """停止并断开视频播放，释放解码器；重复调用安全。"""
        if self._player is not None:
            if self._err_connected:
                try:
                    self._player.errorOccurred.disconnect(self._on_video_error)
                except Exception:
                    pass
                self._err_connected = False
            try:
                self._player.stop()
                self._player.setSource(QUrl())
            except Exception:
                pass
        if self._sink is not None and self._frame_connected:
            try:
                self._sink.videoFrameChanged.disconnect(self._on_video_frame)
            except Exception:
                pass
            self._frame_connected = False
        self._player = None
        self._sink = None
        self._audio = None

    def _recalc_frame_cap(self):
        """读取配置里的动态壁纸限帧上限，换算成最小绘制间隔（ms）。"""
        try:
            fps = int(CONFIG.get("bg_video_fps", 0) or 0)
        except Exception:
            fps = 0
        self._draw_interval = (1000.0 / fps) if fps > 0 else 0.0

    def _on_video_frame(self, frame):
        """每解码出一帧：转成 QImage、按需采样亮度并请求重绘（带墙钟限帧）。"""
        try:
            if frame is None or not frame.isValid():
                return
            img = frame.toImage()
            if img.isNull():
                return
            self._frame = img
            self._video_size = frame.size()
            self._video_rect = None  # 视频尺寸可能变化，几何缓存失效
            self._frame_count += 1
            # 首帧与每 120 帧采样一次平均亮度（16x16，开销极小）。
            # 采样间隔从 60 放宽到 120：亮度遮罩变化本就缓慢，减半采样可显著降低逐像素遍历。
            if self._frame_count == 1 or self._frame_count % 120 == 0:
                self._lum = self._sample_image_lum(img)
                global _BG_LUM
                _BG_LUM = self._lum
            if self._frame_count == 1:
                self._sync_aurora()  # 首帧到达，停掉加载期极光
                self._recalc_frame_cap()
            if self._paused:
                return
            # 限帧：仅当距上次绘制超过最小间隔才重绘，且丢弃中间帧直接显示最新帧，
            # 避免堆积绘制请求造成“越播越卡”；首帧必定绘制，防止黑屏。
            now = time.monotonic() * 1000.0
            if self._frame_count == 1 or self._draw_interval <= 0 or (now - self._last_draw_ms) >= self._draw_interval:
                self._last_draw_ms = now
                self.update()
        except Exception:
            pass

    def _on_video_error(self, err, err_str=""):
        global _BG_VIDEO_ERR
        # 切换背景后旧播放器的延迟错误直接忽略，避免覆盖当前状态
        try:
            sender = self.sender()
            if sender is not None and self._player is not None and sender is not self._player:
                return
        except Exception:
            pass
        msg = _video_error_cn(err, err_str)
        _BG_VIDEO_ERR = msg
        # 播放失败：停止解码并回退到极光/底色，避免卡在黑屏
        self._is_video = False
        self._frame = QImage()
        self._video_rect = None
        self._stop_video()
        self.videoError.emit(msg)
        self.update()
        self._sync_aurora()

    def _sample_image_lum(self, img):
        """对任意 QImage 采样平均亮度（0–255）。"""
        try:
            small = img.scaled(16, 16, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            total, count = 0, 0
            for y in range(small.height()):
                for x in range(small.width()):
                    c = small.pixelColor(x, y)
                    total += (c.red() * 299 + c.green() * 587 + c.blue() * 114) // 1000
                    count += 1
            return total // count if count else 128
        except Exception:
            return 128

    def _video_geometry(self, w, h, mode):
        """按填充模式计算视频帧的目标绘制矩形（视频尺寸不变时缓存）。"""
        vs = self._video_size if self._video_size.isValid() else self._frame.size()
        if not vs.isValid() or vs.width() <= 0 or vs.height() <= 0:
            return QRectF(0, 0, w, h)
        key = (w, h, mode, vs.width(), vs.height())
        if self._video_rect is not None and getattr(self, "_video_key", None) == key:
            return self._video_rect
        vw, vh = vs.width(), vs.height()
        if mode == "stretch":
            rect = QRectF(0, 0, w, h)
        elif mode == "cover":
            scale = max(w / vw, h / vh)  # 铺满并裁切
            dw, dh = vw * scale, vh * scale
            rect = QRectF((w - dw) / 2, (h - dh) / 2, dw, dh)
        else:  # contain 完整适应、留白
            scale = min(w / vw, h / vh)
            dw, dh = vw * scale, vh * scale
            rect = QRectF((w - dw) / 2, (h - dh) / 2, dw, dh)
        self._video_rect = rect
        self._video_key = key
        return rect

    def refresh(self, reload_image=True):
        # 透明度/填充方式/压暗等纯绘制参数变化时，只需重绘，不必重新解码图片
        self._recalc_frame_cap()
        self._vignette_key = None  # 配置变化后让暗角缓存失效
        if reload_image:
            self._reload()
        else:
            self.update()
            self._sync_aurora()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_aurora()
        # 窗口重新可见时恢复视频播放（隐藏期间已暂停以省 CPU/解码）；重复 play 无害
        self._paused = False
        try:
            if self._is_video and self._player is not None:
                self._player.play()
        except Exception:
            pass

    def hideEvent(self, event):
        super().hideEvent(event)
        self._paused = True
        self._aurora_timer.stop()
        try:
            if self._player is not None:
                self._player.pause()
        except Exception:
            pass

    def _tick(self):
        self._t += 0.012
        self.update()

    def _sync_aurora(self):
        """仅在无自定义背景内容（图片/视频帧）、开关开启且控件可见时运行极光动画，省电。"""
        video_ready = self._is_video and not self._frame.isNull()
        active = (self._pix.isNull() and not video_ready
                  and CONFIG.get("aurora_bg", True)
                  and self.isVisible())
        if active and not self._aurora_timer.isActive():
            self._aurora_timer.start()
        elif not active and self._aurora_timer.isActive():
            self._aurora_timer.stop()

    def _paint_aurora(self, painter):
        """三团缓慢漂移的径向极光，浅色主题更淡，避免干扰文字可读性。"""
        w, h = self.width(), self.height()
        if w <= 1 or h <= 1:
            return
        dark = _is_dark_theme()
        if dark:
            colors = [(PRIMARY_COLOR, 178), ("#7C5CFF", 148), ("#22D3EE", 122)]
        else:
            colors = [(PRIMARY_COLOR, 70), ("#7C5CFF", 56), ("#14B8D4", 50)]
        # (中心x比例, 中心y比例, 半径比例, 相位, 漂移速度)
        blobs = [
            (0.20, 0.16, 0.62, 0.0, 0.05),
            (0.82, 0.28, 0.58, 2.1, 0.04),
            (0.55, 0.95, 0.68, 4.2, 0.035),
        ]
        for (cx0, cy0, r, phase, spd), (hexcol, alpha) in zip(blobs, colors):
            cx = w * (cx0 + 0.05 * math.sin(self._t * spd * 10 + phase))
            cy = h * (cy0 + 0.04 * math.cos(self._t * spd * 10 + phase * 1.3))
            rad = max(w, h) * r
            center = QColor(hexcol)
            center.setAlpha(alpha)
            edge = QColor(hexcol)
            edge.setAlpha(0)
            grad = QRadialGradient(cx, cy, rad)
            grad.setColorAt(0.0, center)
            grad.setColorAt(1.0, edge)
            painter.fillRect(self.rect(), grad)

    def _luminance(self):
        """采样背景图平均亮度（0–255），用于自适应遮罩：亮图压黑、暗图压白。"""
        if self._pix.isNull():
            return 128
        try:
            small = self._pix.scaled(16, 16, Qt.KeepAspectRatio, Qt.SmoothTransformation).toImage()
            total, count = 0, 0
            for y in range(small.height()):
                for x in range(small.width()):
                    c = small.pixelColor(x, y)
                    total += (c.red() * 299 + c.green() * 587 + c.blue() * 114) // 1000
                    count += 1
            return total // count if count else 128
        except Exception:
            return 128

    def _bg_frame(self, w, h, mode):
        """返回当前尺寸/填充模式下的背景帧与绘制坐标；缩放结果按 key 缓存。"""
        key = (w, h, mode)
        if self._scaled is None or self._scale_key != key:
            if mode == "stretch":
                scaled = self._pix.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            elif mode == "contain":
                scaled = self._pix.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            else:  # cover 封面裁切（默认）
                scaled = self._pix.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self._scaled = scaled
            self._scale_key = key
        else:
            scaled = self._scaled
        if mode == "stretch":
            x = y = 0
        else:
            x = (w - scaled.width()) // 2
            y = (h - scaled.height()) // 2
        return scaled, x, y

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        # 圆角裁剪路径按尺寸缓存：窗口尺寸不变时无需每帧重建 QPainterPath
        rect = self.rect()
        if getattr(self, "_shell_key", None) != (rect.width(), rect.height()):
            self._shell_path = QPainterPath()
            self._shell_path.addRoundedRect(QRectF(rect), WINDOW_RADIUS, WINDOW_RADIUS)
            self._shell_key = (rect.width(), rect.height())
        shell = self._shell_path
        painter.save()
        painter.setClipPath(shell)
        has_image = not self._pix.isNull()
        has_video = self._is_video and not self._frame.isNull()
        # 先铺不透明底色，保证 contain 留白区域与窗口底色一致（不被壁纸透明度影响）
        painter.fillRect(self.rect(), QColor(BG_COLOR))
        if has_image or has_video:
            opacity = float(CONFIG.get("bg_opacity", 0.35) or 0.35)
            opacity = max(0.1, min(1.0, opacity))
            mode = str(CONFIG.get("bg_mode", "cover") or "cover")
            w, h = self.width(), self.height()
            painter.setOpacity(opacity)
            if has_video:
                # 视频每帧不同，按缓存的目标矩形绘制（缩放由平滑变换完成）
                painter.drawImage(self._video_geometry(w, h, mode), self._frame)
            else:
                scaled, x, y = self._bg_frame(w, h, mode)
                painter.drawPixmap(x, y, scaled)
            painter.setOpacity(1.0)
            # 自适应遮罩按当前主题方向：深色 UI 用黑压亮图、浅色 UI 用白提亮暗图，
            # 保证卡片外的纯文字与磨砂面板对比足够。亮度在加载/首帧时采样并缓存。
            lum = self._lum if self._lum is not None else 128
            dark_ui = _is_dark_theme()
            if dark_ui:
                if lum > 150:
                    dark_a = int(255 * min(0.5, 0.18 + (lum - 150) / 255 * 0.22))
                    painter.fillRect(self.rect(), QColor(0, 0, 0, dark_a))
                elif lum < 80:
                    painter.fillRect(self.rect(), QColor(255, 255, 255, int(255 * 0.08)))
            else:
                # 浅色主题：偏暗/中暗壁纸叠白，避免深色文字压在深色流体上；
                # 亮壁纸不额外压黑（黑遮罩反而削弱深字对比）。
                if lum < 120:
                    white_a = int(255 * min(0.55, 0.16 + (120 - lum) / 255 * 0.28))
                    painter.fillRect(self.rect(), QColor(255, 255, 255, white_a))
            # 用户手动遮罩强度（0–0.6）：深色主题压黑、浅色主题提亮，叠在自适应层之上
            scrim = float(CONFIG.get("bg_scrim", 0.25) or 0.0)
            scrim = max(0.0, min(0.6, scrim))
            if scrim > 0:
                scrim_color = QColor(0, 0, 0) if dark_ui else QColor(255, 255, 255)
                scrim_color.setAlpha(int(255 * scrim))
                painter.fillRect(self.rect(), scrim_color)
            # 柔和暗角：四周轻微压暗，让浮在壁纸上的白色/主题色文字更清晰。
            # 渐变按 (宽,高,主题) 缓存，仅尺寸或主题变化时重建，避免每帧分配。
            if CONFIG.get("bg_vignette", True):
                vk = (w, h, dark_ui)
                if self._vignette_key != vk or self._vignette is None:
                    vg = QRadialGradient(w / 2.0, h / 2.0, max(w, h) * 0.75)
                    vg.setColorAt(0.45, QColor(0, 0, 0, 0))
                    vg.setColorAt(1.0, QColor(0, 0, 0, 58 if dark_ui else 40))
                    self._vignette = vg
                    self._vignette_key = vk
                painter.fillRect(self.rect(), self._vignette)
        elif CONFIG.get("aurora_bg", True):
            # 无任何自定义背景内容（图片/视频帧）时叠加缓慢流动的极光
            self._paint_aurora(painter)
        painter.restore()

        # 外壳一圈细描边，让圆角边界更清晰
        edge = QColor(BORDER_COLOR)
        edge.setAlpha(120)
        pen = QPen(edge)
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawPath(shell)
        painter.end()


def apply_breathing_glow(btn):
    """给主启动按钮加循环呼吸外发光（模糊半径+颜色透明度同步起伏）。

    动画组与特效挂在按钮属性上防止被 GC；失败时静默降级为普通按钮。
    """
    try:
        eff = QGraphicsDropShadowEffect(btn)
        eff.setBlurRadius(18)
        c0 = QColor(PRIMARY_COLOR)
        c0.setAlpha(95)
        eff.setColor(c0)
        btn.setGraphicsEffect(eff)

        a_blur = QPropertyAnimation(eff, b"blurRadius", btn)
        a_blur.setStartValue(16)
        a_blur.setEndValue(24)
        a_blur.setDuration(2200)
        a_blur.setLoopCount(-1)
        a_blur.setEasingCurve(QEasingCurve.InOutSine)

        a_col = QPropertyAnimation(eff, b"color", btn)
        c1 = QColor(PRIMARY_COLOR)
        c1.setAlpha(80)
        c2 = QColor(PRIMARY_COLOR)
        c2.setAlpha(135)
        a_col.setStartValue(c1)
        a_col.setEndValue(c2)
        a_col.setDuration(2200)
        a_col.setLoopCount(-1)
        a_col.setEasingCurve(QEasingCurve.InOutSine)

        group = QParallelAnimationGroup(btn)
        group.addAnimation(a_blur)
        group.addAnimation(a_col)
        group.start()
        btn._glow_group = group
        btn._glow_eff = eff
        return group
    except Exception:
        return None


# ============ 自然淡入过渡效果 ============
class PageFadeEffect(QGraphicsEffect):
    """轻量过渡：透明度渐变 + 轻微上移，不做弹性缩放，避免页面跳动。"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._opacity = 1.0
        self._dy = 0.0
        self._scale = 1.0
        # 性能：sourcePixmap 每帧重新抓取整页像素非常昂贵，是页面切换卡顿的主因。
        # 动画期间页面内容不变，缓存首帧快照并按 (尺寸) 失效即可，逐帧只做变换绘制。
        self._src_cache = None
        self._src_key = None

    def _get_opacity(self):
        return self._opacity

    def _set_opacity(self, v):
        v = max(0.0, min(1.0, float(v)))
        if v != self._opacity:
            self._opacity = v
            self.update()

    def _get_dy(self):
        return self._dy

    def _set_dy(self, v):
        v = float(v)
        if v != self._dy:
            self._dy = v
            self.update()

    def _get_scale(self):
        return self._scale

    def _set_scale(self, v):
        v = max(0.8, min(1.0, float(v)))
        if v != self._scale:
            self._scale = v
            self.update()

    opacity = Property(float, _get_opacity, _set_opacity)
    dy = Property(float, _get_dy, _set_dy)
    scale = Property(float, _get_scale, _set_scale)

    def draw(self, painter):
        try:
            br = self.sourceBoundingRect()
            key = (br.width(), br.height())
            if self._src_cache is None or self._src_key != key:
                self._src_cache = self.sourcePixmap(Qt.DeviceCoordinates)
                self._src_key = key
            src = self._src_cache
            painter.save()
            painter.setOpacity(self._opacity)
            painter.translate(br.center())
            painter.scale(self._scale, self._scale)
            painter.translate(-br.center())
            painter.translate(0, self._dy)
            painter.drawPixmap(0, 0, src)
            painter.restore()
        except Exception:
            pass


# ============ 高级动效组件（均不使用 QGraphicsEffect，避免与页面过渡冲突） ============
class _TechTitleBar(QFrame):
    """悬浮磨砂玻璃标题栏：圆角半透明分层底色 + 顶部高光 + 细描边。

    非最大化时是一条左右留白的圆角玻璃浮条；最大化时贴边、去圆角，
    还原为传统标题栏，避免屏幕边缘露出缝隙。不做扫光，保持安静耐看。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._floating = True
        self._radius = 14

    def set_floating(self, floating):
        self._floating = bool(floating)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        dark = _is_dark_theme()
        try:
            if self._floating:
                # 圆角玻璃路径
                path = QPainterPath()
                path.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1),
                                    self._radius, self._radius)
                painter.save()
                painter.setClipPath(path)

                grad = QLinearGradient(0, 0, 0, h)
                if dark:
                    grad.setColorAt(0.0, QColor(46, 52, 66, 214))
                    grad.setColorAt(0.55, QColor(30, 35, 47, 200))
                    grad.setColorAt(1.0, QColor(22, 26, 36, 190))
                else:
                    grad.setColorAt(0.0, QColor(255, 255, 255, 224))
                    grad.setColorAt(0.55, QColor(247, 250, 253, 210))
                    grad.setColorAt(1.0, QColor(238, 243, 248, 200))
                painter.fillRect(self.rect(), grad)

                # 顶部内高光：玻璃上缘的一道亮线
                hl = QColor(255, 255, 255, 70 if dark else 160)
                pen = QPen(hl, 1)
                painter.setPen(pen)
                painter.drawLine(int(self._radius), 1, w - int(self._radius), 1)
                painter.restore()

                # 细描边（圆角），强化玻璃轮廓
                edge = QColor(BORDER_COLOR)
                edge.setAlpha(150 if dark else 200)
                painter.setPen(QPen(edge, 1))
                painter.drawPath(path)
            else:
                grad = QLinearGradient(0, 0, 0, h)
                if dark:
                    grad.setColorAt(0.0, QColor(40, 42, 47, 210))
                    grad.setColorAt(1.0, QColor(28, 30, 34, 190))
                else:
                    grad.setColorAt(0.0, QColor(255, 255, 255, 220))
                    grad.setColorAt(1.0, QColor(243, 246, 249, 200))
                painter.fillRect(self.rect(), grad)
                hl = QColor(255, 255, 255, 55 if dark else 120)
                painter.setPen(QPen(hl, 1))
                painter.drawLine(0, 0, w, 0)
                edge = QColor(BORDER_COLOR)
                edge.setAlpha(110)
                painter.setPen(QPen(edge, 1))
                painter.drawLine(0, h - 1, w, h - 1)
        except Exception:
            pass
        painter.end()


class _CommandPill(QFrame):
    """标题栏里的命令面板入口：仿搜索框的胶囊，点击唤起 Ctrl+K 命令面板。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cmdPill")
        self.setFixedHeight(32)
        self.setMinimumWidth(218)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 8, 0)
        lay.setSpacing(8)

        hint = QLabel("搜索功能、页面与设置")
        hint.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 12px; background: transparent; border: none;")
        lay.addWidget(hint)
        lay.addStretch()

        kbd = QLabel("Ctrl K")
        kbd.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 10px; font-family: {FONT_MONO};"
            f"background: rgba(128,128,128,0.14); border: 1px solid {BORDER_COLOR};"
            f"border-radius: 6px; padding: 1px 6px;")
        lay.addWidget(kbd)

        self.setStyleSheet(f"""
            QFrame#cmdPill {{
                background: rgba(128,128,128,0.10);
                border: 1px solid {BORDER_COLOR};
                border-radius: 16px;
            }}
            QFrame#cmdPill:hover {{
                background: {NAV_HOVER};
                border: 1px solid {PRIMARY_COLOR};
            }}
        """)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class _CommandPalette(QDialog):
    """Ctrl+K 命令面板：模糊搜索页面、主题、工具动作，键盘可达。"""

    def __init__(self, parent, actions):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.resize(600, 430)
        self._all = actions
        self._chosen = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("cmdCard")
        card.setStyleSheet(f"""
            QFrame#cmdCard {{
                background: {card_surface_bg()};
                border: 1px solid {BORDER_COLOR};
                border-radius: 16px;
            }}
        """)
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 110 if _is_dark_theme() else 46))
        card.setGraphicsEffect(shadow)

        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 14, 14, 12)
        cv.setSpacing(10)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索功能、页面、设置…")
        self.search.setFixedHeight(38)
        self.search.setStyleSheet(f"""
            QLineEdit {{
                background: {NAV_HOVER};
                border: 1px solid {BORDER_COLOR};
                border-radius: 10px;
                color: {TEXT_PRIMARY};
                font-size: 14px;
                padding: 0 12px;
                selection-background-color: {PRIMARY_COLOR};
            }}
            QLineEdit:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        cv.addWidget(self.search)

        self.list = QListWidget()
        self.list.setFrameShape(QFrame.NoFrame)
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(2)
        self.list.setStyleSheet(f"""
            QListWidget {{ background: transparent; border: none; outline: 0; }}
            QListWidget::item {{
                color: {TEXT_PRIMARY};
                border-radius: 9px;
                padding: 0 12px;
                height: 38px;
            }}
            QListWidget::item:hover {{ background: {NAV_HOVER}; }}
            QListWidget::item:selected {{
                background: {NAV_SELECTED};
                color: {PRIMARY_COLOR};
                font-weight: 600;
            }}
            QScrollBar:vertical {{
                width: 10px; background: transparent; margin: 2px;
            }}
            QScrollBar::handle:vertical {{
                background: {SCROLL_HANDLE}; border-radius: 5px; min-height: 30px;
            }}
            QScrollBar::handle:vertical:hover {{ background: {PRIMARY_COLOR}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """)
        cv.addWidget(self.list, 1)

        footer = QLabel("↑↓ 选择    Enter 执行    Esc 关闭")
        footer.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 11px; background: transparent; border: none;")
        cv.addWidget(footer)

        outer.addWidget(card)

        self.search.textChanged.connect(self._rebuild)
        self.list.itemActivated.connect(self._activate_item)
        self._rebuild("")

    def showEvent(self, event):
        super().showEvent(event)
        p = self.parent()
        if p is not None:
            try:
                pg = p.frameGeometry()
                self.move(pg.center().x() - self.width() // 2,
                          pg.top() + int(pg.height() * 0.15))
            except Exception:
                pass
        self.search.setFocus()
        self.search.selectAll()

    def _rebuild(self, text):
        self.list.clear()
        q = (text or "").strip().lower()
        last_group = None
        first_row = -1
        for a in self._all:
            hay = (a.get("title", "") + " " + a.get("keywords", "")).lower()
            if q and q not in hay:
                continue
            if a["group"] != last_group:
                h = QListWidgetItem(a["group"])
                h.setFlags(Qt.NoItemFlags)
                h.setData(Qt.UserRole, None)
                h.setForeground(QColor(TEXT_SECONDARY))
                self.list.addItem(h)
                last_group = a["group"]
            it = QListWidgetItem(a["title"])
            it.setData(Qt.UserRole, a)
            self.list.addItem(it)
            if first_row < 0:
                first_row = self.list.count() - 1
        if first_row >= 0:
            self.list.setCurrentRow(first_row)

    def _activate_item(self, item):
        a = item.data(Qt.UserRole) if item is not None else None
        if a:
            self._chosen = a
            self.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            item = self.list.currentItem()
            if item is not None and item.data(Qt.UserRole):
                self._activate_item(item)
                return
        super().keyPressEvent(event)


class _ArcSpinner(QWidget):
    """自绘旋转弧线加载指示器：节流极低，比 emoji 更专业，颜色跟主题色走。"""

    def __init__(self, parent=None, size=22, width=2.5):
        super().__init__(parent)
        self._size = size
        self._width = width
        self._angle = 0
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(28)

    def _tick(self):
        self._angle = (self._angle + 9) % 360
        self.update()

    def stop(self):
        self._timer.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        try:
            inset = self._width / 2 + 1
            rect = self.rect().adjusted(int(inset), int(inset), -int(inset), -int(inset))
            # 底环：低透明度
            base = QColor(PRIMARY_COLOR)
            base.setAlpha(40)
            painter.setPen(QPen(base, self._width))
            painter.drawEllipse(rect)
            # 前景弧：120° 带圆头，随角度旋转
            pen = QPen(QColor(PRIMARY_COLOR), self._width)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawArc(rect, int(-self._angle * 16), int(120 * 16))
        except Exception:
            pass
        painter.end()


class RippleButton(QPushButton):
    """点击波纹按钮：按下时从鼠标位置扩散一圈半透明波纹，带缓动渐隐。
    用 paintEvent 直接绘制，不挂任何 QGraphicsEffect，安全可嵌套。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ripples = []          # [(x, y, radius, alpha)]
        self._ripple_timer = None
        self._jelly = 1.0           # 按压缩放（1=原始大小），由弹性动画驱动
        self._jelly_anim = None
        self._pressed = False       # 是否处于“按住”状态（用于区分悬停移出与拖出取消）
        self._ripple_enabled = True  # 普通按钮关闭涟漪，避免不同圆角的裁剪差异
        self.setAttribute(Qt.WA_Hover, True)

    def _animate_jelly(self, end, duration, easing):
        """Q 弹果冻：按下轻微收缩，松开用低过冲回弹；避免快速进出时反复重启。"""
        try:
            if self._jelly_anim is not None:
                self._jelly_anim.stop()
            anim = QVariantAnimation(self)
            anim.setDuration(duration)
            anim.setStartValue(float(self._jelly))
            anim.setEndValue(float(end))
            anim.setEasingCurve(easing)
            anim.valueChanged.connect(
                lambda v: (setattr(self, "_jelly", float(v)), self.update()))
            anim.finished.connect(
                lambda: (setattr(self, "_jelly", float(end)), self.update()))
            anim.start()
            self._jelly_anim = anim
        except Exception:
            pass

    @staticmethod
    def _soft_back():
        # 进一步降低 OutBack 过冲（0.85→0.4），回弹更克制，避免“抽搐感”
        e = QEasingCurve(QEasingCurve.OutBack)
        e.setOvershoot(0.4)
        return e

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressed = True
            if self._ripple_enabled:
                self._start_ripple(event.position().x(), event.position().y())
            self._animate_jelly(0.97, 90, QEasingCurve.OutQuad)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressed = False
            self._animate_jelly(1.0, 240, self._soft_back())
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        # 仅在“按住拖出控件”时取消按压并回弹；普通悬停移出不打断正在进行的回弹，
        # 避免鼠标在按钮边缘/子控件间移动时动画被反复重启而抖动。
        if self._pressed:
            self._pressed = False
            self._animate_jelly(1.0, 200, QEasingCurve.OutCubic)
        super().leaveEvent(event)

    def _start_ripple(self, x, y):
        # 半径取到能覆盖整个控件
        max_r = max(self.width(), self.height()) * 1.2
        self._ripples.append({"x": x, "y": y, "r": 0.0, "a": 90, "max": max_r})
        if self._ripple_timer is None:
            self._ripple_timer = QTimer(self)
            self._ripple_timer.timeout.connect(self._tick_ripple)
        if not self._ripple_timer.isActive():
            self._ripple_timer.start(16)

    def _tick_ripple(self):
        alive = []
        for rp in self._ripples:
            rp["r"] += rp["max"] / 18.0     # 约 290ms 扩散完毕
            rp["a"] -= 90 / 18.0            # 同步淡出
            if rp["a"] > 0 and rp["r"] < rp["max"]:
                alive.append(rp)
        self._ripples = alive
        if not self._ripples:
            self._ripple_timer.stop()
        self.update()

    def paintEvent(self, event):
        # 单 painter：先按果冻缩放做坐标变换，再用 QStyle 绘制（QSS 照常生效），
        # 最后在同一坐标系画涟漪，避免两个 QPainter 状态不一致。
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        s = self._jelly
        if abs(s - 1.0) > 0.001:
            painter.translate(self.width() / 2.0, self.height() / 2.0)
            painter.scale(s, s)
            painter.translate(-self.width() / 2.0, -self.height() / 2.0)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        self.style().drawControl(QStyle.CE_PushButton, opt, painter, self)
        if self._ripple_enabled and self._ripples:
            try:
                path = QPainterPath()
                path.addRoundedRect(0, 0, self.width(), self.height(), RADIUS_MD, RADIUS_MD)
                painter.setClipPath(path)
                for rp in self._ripples:
                    painter.setBrush(QColor(255, 255, 255, int(max(0, rp["a"]))))
                    painter.setPen(Qt.NoPen)
                    painter.drawEllipse(int(rp["x"] - rp["r"]), int(rp["y"] - rp["r"]),
                                        int(rp["r"] * 2), int(rp["r"] * 2))
            except Exception:
                pass
        painter.end()


class JellyButton(RippleButton):
    """普通按钮：果冻按压回弹；不绘制导航专用的白色涟漪。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ripple_enabled = False


# 让文件内所有 QPushButton 统一获得 Q 弹按压反馈（QSS 类型选择器对派生类同样生效）。
QPushButton = JellyButton


class SkeletonRow(QFrame):
    """骨架屏占位行：灰条 + 呼吸式明暗渐变，用于资源列表加载中。
    纯 paintEvent 实现，QTimer 驱动，开销极低。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._phase = 0.0
        self._dir = 1
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        # 性能：6 行骨架各自 40ms 重绘开销偏高，降到 50ms（20fps）肉眼无差但明显更省
        self._timer.start(50)

    def _tick(self):
        self._phase += 0.06 * self._dir
        if self._phase >= 1.0:
            self._phase, self._dir = 1.0, -1
        elif self._phase <= 0.0:
            self._phase, self._dir = 0.0, 1
        self.update()

    def stop(self):
        self._timer.stop()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        try:
            dark = _is_dark_theme()
            base = QColor(30, 38, 50) if dark else QColor(226, 229, 234)
            # 呼吸：在基色上叠加 delta，形成明暗脉动
            delta = int(18 * self._phase)
            c = QColor(min(255, base.red() + delta),
                       min(255, base.green() + delta),
                       min(255, base.blue() + delta))
            # 卡片底
            painter.setBrush(QColor(CARD_BG))
            painter.setPen(QPen(QColor(BORDER_COLOR), 1))
            painter.drawRoundedRect(0, 0, self.width() - 1, self.height() - 1, 14, 14)

            # 图标块
            painter.setPen(Qt.NoPen)
            painter.setBrush(c)
            painter.drawRoundedRect(16, 18, 60, 60, 10, 10)
            # 标题条
            painter.drawRoundedRect(92, 22, int(self.width() * 0.32), 14, 7, 7)
            # 描述条
            painter.setBrush(QColor(c.red(), c.green(), c.blue(), 150))
            painter.drawRoundedRect(92, 48, int(self.width() * 0.55), 10, 5, 5)
            painter.drawRoundedRect(92, 66, int(self.width() * 0.28), 10, 5, 5)
        except Exception:
            pass
        painter.end()


class DetailSkeletonWidget(QWidget):
    """PCL2 风格详情页加载骨架：大图标 + 标题/元信息 + 信息条 + 简介段落 + 版本行。

    单个 QWidget 自绘，只有一个 QTimer，避免多行骨架各自定时器造成的重绘开销。
    """

    def __init__(self, text="正在加载详情...", parent=None):
        super().__init__(parent)
        self._t = 0.0
        self._text = text
        self.setFixedHeight(520)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.setInterval(50)
        self._timer.start()

    def _tick(self):
        self._t = (self._t + 0.05) % 2.0
        self.update()

    def stop(self):
        try:
            self._timer.stop()
        except Exception:
            pass

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        try:
            w = self.width()
            dark = _is_dark_theme()
            base = QColor(38, 44, 56) if dark else QColor(224, 229, 237)
            wave = 0.5 + 0.5 * math.sin(self._t * 3.0)
            delta = int(20 * wave)
            c = QColor(min(255, base.red() + delta), min(255, base.green() + delta), min(255, base.blue() + delta))
            soft = QColor(c.red(), c.green(), c.blue(), 150)

            y = 8
            # 顶部信息条：图标 + 标题 + 元信息
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(16, y, 72, 72), 12, 12)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(104, y + 6, min(280, w - 160), 20), 8, 8)
            p.setBrush(soft)
            p.drawRoundedRect(QRectF(104, y + 34, min(200, w - 200), 12), 6, 6)
            p.drawRoundedRect(QRectF(104, y + 54, min(240, w - 200), 12), 6, 6)
            y += 92

            # PCL2 风格顶部高亮信息条（推荐版本 / 前置）
            card = QColor(PRIMARY_COLOR)
            card.setAlpha(38 if dark else 22)
            p.setBrush(card)
            p.drawRoundedRect(QRectF(16, y, w - 32, 46), 10, 10)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(30, y + 12, 120, 10), 5, 5)
            p.drawRoundedRect(QRectF(w - 180, y + 12, 150, 10), 5, 5)
            y += 62

            # 简介段落：多行，宽度错落
            p.setBrush(soft)
            for i, ratio in enumerate((0.92, 0.84, 0.96, 0.62)):
                p.drawRoundedRect(QRectF(16, y + i * 20, int((w - 32) * ratio), 11), 5, 5)
            y += 104

            # 版本列表骨架行
            for i in range(4):
                p.setBrush(c)
                p.drawRoundedRect(QRectF(16, y + i * 46, int((w - 32) * 0.7), 14), 6, 6)
                p.setBrush(soft)
                p.drawRoundedRect(QRectF(16, y + i * 46 + 20, int((w - 32) * 0.5), 10), 5, 5)

            # 底部提示文字
            p.setPen(QColor(TEXT_SECONDARY))
            f = QFont(FONT_UI, 10)
            p.setFont(f)
            p.drawText(QRectF(16, self.height() - 26, w - 32, 20), Qt.AlignLeft | Qt.AlignVCenter, self._text)
        except Exception:
            pass
        p.end()


class StaggerAnimator:
    """列表 stagger 入场：卡片按序延迟做短距离上移动画，形成“流式铺开”的观感。

    只对位置做 QPropertyAnimation，不用 QGraphicsEffect，
    因此不会与页面淡入特效嵌套冲突。最多前 24 个参与，避免长列表拖慢首帧。
    """

    @staticmethod
    def run(parent, widgets, base_delay=60, duration=DUR_SPRING, offset=14):
        # base_delay 相邻项延迟 40–80ms；duration/曲线走统一动画令牌
        from PySide6.QtCore import QPropertyAnimation, QTimer, QPoint
        anims = []
        for i, w in enumerate((widgets or [])[:24]):
            try:
                end_pos = w.pos()
            except Exception:
                continue

            def _start(widget=w, ep=end_pos):
                try:
                    anim = QPropertyAnimation(widget, b"pos", parent)
                    anim.setDuration(duration)
                    anim.setStartValue(QPoint(ep.x(), ep.y() + offset))
                    anim.setEndValue(ep)
                    anim.setEasingCurve(easing_curve(EASE_LIGHT))
                    # 动画用完即从父对象树摘除并延迟释放；否则每次搜索都新增 24 个
                    # QPropertyAnimation 作为主窗口子对象常驻，累积拖慢事件分发与内存。
                    anim.finished.connect(anim.deleteLater)
                    anim.start()
                    anims.append(anim)
                except Exception:
                    pass

            QTimer.singleShot(i * base_delay, _start)
        return anims


# ============ 图标加载线程 ============
def _fetch_icon_bytes(project_id, icon_url):
    """取图标原始字节：先查磁盘缓存，未命中再走网络。失败返回 b""。

    只做 IO，不碰 Qt 对象，因此可以被线程池、QThread 或批量加载器复用。
    """
    if not icon_url:
        return b""
    cache_file = None
    if project_id:
        cache_file = ICON_CACHE_DIR / f"{project_id}.png"
        try:
            if cache_file.exists():
                data = cache_file.read_bytes()
                if data:
                    return data
        except Exception:
            pass
    headers = {"User-Agent": "PCLDownloader/1.0"}
    try:
        r = HTTP_SESSION.get(icon_url, headers=headers, timeout=(8, 15))
    except Exception:
        return b""
    if r.status_code != 200 or not r.content:
        return b""
    if cache_file is not None and _looks_like_image(r.content):
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_bytes(r.content)
        except Exception:
            pass
    return r.content


class IconLoader(QThread):
    # 说明：只回传原始字节，QPixmap 必须在 GUI 线程创建（跨线程创建 QPixmap 会导致原生崩溃）
    loaded = Signal(str, bytes)

    def __init__(self, project_id, icon_url):
        super().__init__()
        self.project_id = project_id
        self.icon_url = icon_url

    def run(self):
        try:
            data = _fetch_icon_bytes(self.project_id, self.icon_url)
            if data:
                self.loaded.emit(self.project_id, data)
        except Exception:
            pass


class SaveWorldScanThread(QThread):
    """后台扫描存档列表 + 当前世界的区块占用表。

    旧实现全部在主线程做：list_worlds 遍历 saves/versions 下所有目录，
    list_regions 再对世界目录 rglob("region") 并为每个 .mca 读 4KB 头。
    世界一多（尤其整合包实例每个版本都有 saves）就会把 UI 卡住数秒。
    """

    done = Signal(object, object)   # (worlds, regions_of_first_world)
    failed = Signal(str)

    def __init__(self, minecraft_dir, parent=None):
        super().__init__(parent)
        self._mc_dir = minecraft_dir
        self._want_regions = True

    def set_skip_regions(self):
        self._want_regions = False

    def run(self):
        try:
            worlds = list_worlds(self._mc_dir)
            if self.isInterruptionRequested():
                return
            regions = []
            if self._want_regions and worlds:
                try:
                    regions = list_regions(worlds[0]["path"])
                except Exception:
                    regions = []
            if self.isInterruptionRequested():
                return
            self.done.emit(worlds, regions)
        except Exception as e:
            self.failed.emit(str(e))


class IconBatchLoader(QThread):
    """批量加载一页的图标：只占 1 个线程，内部用线程池并发取图。

    旧实现是「每张卡片 new 一个 IconLoader QThread」：20 张卡片就是 20 个线程，
    每次都要新建 TLS 连接，线程创建/销毁开销比真正的下载还大。
    改成单线程 + 内部 4 路并发后，线程数恒定，连接走 HTTP_SESSION 复用。
    """

    one_loaded = Signal(str, bytes)

    def __init__(self, items, parent=None):
        """items: [(project_id, icon_url), ...]"""
        super().__init__(parent)
        self._items = list(items or [])
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        from concurrent.futures import ThreadPoolExecutor
        if not self._items:
            return
        try:
            with ThreadPoolExecutor(max_workers=4) as ex:
                futures = {
                    ex.submit(_fetch_icon_bytes, pid, url): pid
                    for pid, url in self._items
                }
                for fut in futures:
                    if self._stop.is_set() or self.isInterruptionRequested():
                        break
                    try:
                        data = fut.result()
                    except Exception:
                        continue
                    if data:
                        self.one_loaded.emit(futures[fut], data)
        except Exception:
            pass


# ============ 项目详情线程 ============
class ProjectDetailThread(QThread):
    loaded = Signal(dict, list)  # project, versions
    error = Signal(str)

    def __init__(self, project_id):
        super().__init__()
        self.project_id = project_id

    def run(self):
        try:
            headers = {"User-Agent": "PCLDownloader/1.0"}
            pr = HTTP_SESSION.get(f"{MODRINTH_API}/project/{self.project_id}", headers=headers, timeout=(8, 30))
            pr.raise_for_status()
            project = pr.json()
            vr = HTTP_SESSION.get(f"{MODRINTH_API}/project/{self.project_id}/version", headers=headers, timeout=(8, 30))
            vr.raise_for_status()
            versions = vr.json()
            self.loaded.emit(project, versions)
        except Exception as e:
            self.error.emit(friendly_error(e))


# ============ 依赖项目信息线程 ============
class DependencyInfoThread(QThread):
    loaded = Signal(str, dict)  # dep_project_id, {title, icon_url, downloads, follows}

    def __init__(self, dep_project_id):
        super().__init__()
        self.dep_project_id = dep_project_id

    def run(self):
        try:
            headers = {"User-Agent": "PCLDownloader/1.0"}
            r = HTTP_SESSION.get(f"{MODRINTH_API}/project/{self.dep_project_id}", headers=headers, timeout=(8, 20))
            r.raise_for_status()
            p = r.json()
            self.loaded.emit(self.dep_project_id, {
                "title": p.get("title", "未知"),
                "icon_url": p.get("icon_url"),
                "downloads": p.get("downloads", 0),
            })
        except Exception:
            pass


# ============ 资源卡片 ============
# 资源卡样式表：20 张卡片各编译一次 QSS 是纯浪费（Qt 每次 setStyleSheet 都要解析）。
# 这里按主题缓存，卡片构造时直接取用；主题切换后由 apply_theme 清空缓存。
_RESOURCE_CARD_QSS_CACHE = {}


def resource_card_qss():
    key = (_effective_dark(), PRIMARY_COLOR, BORDER_COLOR, NAV_SELECTED, card_surface_bg())
    qss = _RESOURCE_CARD_QSS_CACHE.get(key)
    if qss is None:
        qss = f"""
            QFrame#resourceCard {{
                background: {card_surface_bg()};
                border-radius: {RADIUS_MD}px;
                border: 1px solid {BORDER_COLOR};
                border-left: 3px solid transparent;
            }}
            QFrame#resourceCard:hover {{
                border: 1px solid {PRIMARY_COLOR};
                border-left: 3px solid {PRIMARY_COLOR};
                background: {NAV_SELECTED};
            }}
        """
        _RESOURCE_CARD_QSS_CACHE.clear()
        _RESOURCE_CARD_QSS_CACHE[key] = qss
    return qss


class ResourceCard(QFrame):
    download_clicked = Signal(dict)
    card_clicked = Signal(dict)

    def __init__(self, hit, parent=None):
        super().__init__(parent)
        self.hit = hit
        self.setObjectName("resourceCard")
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setStyleSheet(resource_card_qss())
        # 卡片不叠加额外图形特效，避免与页面过渡效果嵌套造成渲染问题
        self.setFixedHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(14)

        # 图标
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(60, 60)
        self.icon_label.setStyleSheet(f"background: {card_surface_bg()}; border-radius: {RADIUS_MD}px;")
        self.icon_label.setAlignment(Qt.AlignCenter)
        self.icon_label.setText("?")
        layout.addWidget(self.icon_label)

        # 中间信息
        info_layout = QVBoxLayout()
        info_layout.setSpacing(4)

        name_row = QHBoxLayout()
        name_label = QLabel(hit.get("title", "未知"))
        name_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 14px; font-weight: bold;")
        name_row.addWidget(name_label)
        name_row.addStretch()

        author_label = QLabel(f"作者：{hit.get('author', '未知')}")
        author_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        name_row.addWidget(author_label)
        info_layout.addLayout(name_row)

        desc_text = hit.get("description", "")
        try:
            desc_text = zh_cn_description(desc_text)
        except Exception:
            pass
        if len(desc_text) > 80:
            desc_text = desc_text[:80] + "..."
        desc_label = QLabel(desc_text)
        desc_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        desc_label.setWordWrap(True)
        info_layout.addWidget(desc_label)

        stats_row = QHBoxLayout()
        downloads = hit.get("downloads", 0)
        if downloads >= 10000:
            dl_text = f"{downloads//10000}万下载"
        else:
            dl_text = f"{downloads}下载"
        dl_label = QLabel(dl_text)
        dl_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px; font-family: {FONT_MONO};")
        stats_row.addWidget(dl_label)

        follows = hit.get("follows", 0)
        fl_label = QLabel(f"  收藏 {follows}")
        fl_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px; font-family: {FONT_MONO};")
        stats_row.addWidget(fl_label)
        stats_row.addStretch()
        info_layout.addLayout(stats_row)

        layout.addLayout(info_layout, 1)

        # 下载按钮
        self.dl_btn = RippleButton("详情")
        self.dl_btn.setFixedSize(68, 30)
        self.dl_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.dl_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR});
                color: white;
                border: 1px solid {glass_btn_border()};
                border-radius: 8px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background: {PRIMARY_HOVER};
            }}
            QPushButton:pressed {{
                background: {PRIMARY_DARK};
            }}
            QPushButton:disabled {{
                background: {DISABLED_BTN};
                color: {TEXT_SECONDARY};
            }}
        """)
        self.dl_btn.clicked.connect(lambda: self.card_clicked.emit(self.hit))
        layout.addWidget(self.dl_btn)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.card_clicked.emit(self.hit)
            event.accept()
            return
        super().mousePressEvent(event)

    def set_icon(self, pixmap):
        # 上游 _on_icon_bytes 已按 60px 缩过一次，这里只在尺寸不符时才重采样，
        # 避免同一张图被 SmoothTransformation 处理两遍（大图标上很贵）。
        if pixmap.width() > 60 or pixmap.height() > 60:
            pixmap = pixmap.scaled(60, 60, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.icon_label.setPixmap(pixmap)


# ===================== 附加资源下载弹窗（HMCL 风格） =====================
class _DownloadTaskRow(QFrame):
    """下载弹窗中的单行任务：图标 + 名称/版本 + 进度条 + 百分比 + 状态。"""

    def __init__(self, task_id, title, version_label, target_dir, parent=None):
        super().__init__(parent)
        self.task_id = task_id
        self.setObjectName("dlTaskRow")
        self.setStyleSheet(f"""
            QFrame#dlTaskRow {{ background: {card_surface_bg()}; border: 1px solid {BORDER_COLOR};
                border-radius: {RADIUS_MD}px; }}
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(40, 40)
        self.icon.setAlignment(Qt.AlignCenter)
        self.icon.setText("▣")
        self.icon.setStyleSheet(f"color: {PRIMARY_COLOR}; font-size: 22px; background: {overlay_surface_bg()}; border-radius: 6px;")
        top.addWidget(self.icon)
        info = QVBoxLayout()
        info.setSpacing(2)
        self.name_lb = QLabel(title or "资源")
        self.name_lb.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 13px; font-weight: bold;")
        info.addWidget(self.name_lb)
        self.ver_lb = QLabel(version_label or "")
        self.ver_lb.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px; font-family: {FONT_MONO};")
        info.addWidget(self.ver_lb)
        top.addLayout(info, 1)
        self.pct_lb = QLabel("0%")
        self.pct_lb.setStyleSheet(f"color: {PRIMARY_COLOR}; font-size: 13px; font-weight: bold; font-family: {FONT_MONO};")
        self.pct_lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.addWidget(self.pct_lb)
        lay.addLayout(top)

        self.bar = QProgressBar()
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setStyleSheet(f"""
            QProgressBar {{ background: {BG_COLOR}; border: none; border-radius: 4px; }}
            QProgressBar::chunk {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_COLOR}); border-radius: 4px; }}
        """)
        lay.addWidget(self.bar)

        self.status_lb = QLabel("准备中…")
        self.status_lb.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        self.status_lb.setWordWrap(True)
        lay.addWidget(self.status_lb)
        self._target = target_dir or ""

    def set_icon(self, pixmap):
        if pixmap and not pixmap.isNull():
            self.icon.setPixmap(pixmap.scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def set_progress(self, pct, text=""):
        try:
            v = max(0, min(100, int(pct)))
            self.bar.setValue(v)
            self.pct_lb.setText(f"{v}%")
            if text:
                self.status_lb.setText(text)
        except Exception:
            pass

    def set_status(self, text, ok=None):
        try:
            self.status_lb.setText(text)
            color = PRIMARY_COLOR if ok is True else ("#F87171" if ok is False else TEXT_SECONDARY)
            self.status_lb.setStyleSheet(f"color: {color}; font-size: 11px;")
            if ok is True:
                self.bar.setValue(100)
                self.pct_lb.setText("100%")
        except Exception:
            pass


class ResourceDownloadDialog(QDialog):
    """HMCL 风格附加资源下载弹窗：集中展示下载任务、实时进度与结果，可打开目标目录。

    由主窗口驱动：外部调用 add_task / set_progress / finish_task 更新状态。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("下载管理")
        self.setObjectName("resourceDownloadDialog")
        self.setMinimumSize(480, 300)
        self.setModal(False)
        self._rows = {}
        self._seq = 0
        self._build_ui()

    def _build_ui(self):
        self.setStyleSheet(f"""
            QDialog#resourceDownloadDialog {{ background: {container_bg()}; }}
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel("下载管理")
        title.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {TEXT_PRIMARY};")
        head.addWidget(title)
        head.addStretch()
        self.count_lb = QLabel("0 个任务")
        self.count_lb.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        head.addWidget(self.count_lb)
        lay.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("background: transparent;")
        self.list_host = QWidget()
        self.list_host.setStyleSheet("background: transparent;")
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(10)
        self.list_lay.addStretch()
        self.scroll.setWidget(self.list_host)
        lay.addWidget(self.scroll, 1)

        tip = QLabel("下载到对应游戏版本的资源目录；完成后可点击“打开目录”查看。")
        tip.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        btns = QHBoxLayout()
        btns.addStretch()
        self.open_dir_btn = QPushButton("打开目录")
        self.open_dir_btn.setFixedHeight(32)
        self.open_dir_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.open_dir_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR}; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 16px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        self.open_dir_btn.clicked.connect(self._open_dir)
        btns.addWidget(self.open_dir_btn)
        close_btn = QPushButton("关闭")
        close_btn.setFixedHeight(32)
        close_btn.setCursor(QCursor(Qt.PointingHandCursor))
        close_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {TEXT_PRIMARY}; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 16px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        close_btn.clicked.connect(self.hide)
        btns.addWidget(close_btn)
        lay.addLayout(btns)

    def add_task(self, title, version_label, target_dir, task_id=None):
        """新增一个下载任务行，返回 task_id（用于后续 set_progress / finish_task）。"""
        self._seq += 1
        tid = task_id or f"task_{self._seq}"
        row = _DownloadTaskRow(tid, title, version_label, target_dir)
        # 插到 stretch 之前
        self.list_lay.insertWidget(self.list_lay.count() - 1, row)
        self._rows[tid] = row
        self.count_lb.setText(f"{len(self._rows)} 个任务")
        row.set_status("准备中…")
        return tid

    def set_progress(self, task_id, pct, text=""):
        row = self._rows.get(task_id)
        if row:
            row.set_progress(pct, text)

    def finish_task(self, task_id, ok, message, target_path=""):
        row = self._rows.get(task_id)
        if row:
            row.set_status(("✓ " if ok else "✗ ") + str(message), ok=ok)
            if target_path:
                row._target = target_path

    def _open_dir(self):
        # 打开最近一个任务的目录
        target = ""
        for row in reversed(list(self._rows.values())):
            if getattr(row, "_target", ""):
                target = row._target
                break
        if not target or not Path(target).exists():
            QMessageBox.information(self, "提示", "暂无可打开的下载目录")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))


# ===================== 前置资源弹窗（PCL2 风格） =====================
class DependencyDialog(QDialog):
    """PCL2 风格前置资源弹窗：集中展示某版本所需的全部前置依赖，可逐个下载。"""

    download_requested = Signal(str, str)  # (dep_project_id, dependency_type)

    def __init__(self, project_title, version_label, deps, parent=None):
        super().__init__(parent)
        self.setWindowTitle("前置资源")
        self.setObjectName("dependencyDialog")
        self.setMinimumSize(500, 360)
        self.setModal(True)
        self._info_threads = []
        self._placeholders = {}
        self._build_ui(project_title, version_label, deps or [])

    def _build_ui(self, project_title, version_label, deps):
        self.setStyleSheet(f"QDialog#dependencyDialog {{ background: {container_bg()}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        title = QLabel("前置资源")
        title.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {TEXT_PRIMARY};")
        lay.addWidget(title)
        src = QLabel(f"{project_title} · {version_label}")
        src.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        lay.addWidget(src)

        req = [d for d in deps if d.get("dependency_type") == "required"]
        opt = [d for d in deps if d.get("dependency_type") == "optional"]
        info = QLabel(f"安装本模组前，请先安装以下前置资源（必需 {len(req)} · 可选 {len(opt)}）。")
        info.setWordWrap(True)
        info.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        lay.addWidget(info)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        hl = QVBoxLayout(host)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)

        def section(label_text, items, dtype):
            if not items:
                return
            sec = QLabel(label_text)
            sec.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {PRIMARY_COLOR}; margin-top: 4px;")
            hl.addWidget(sec)
            for d in items:
                pid = d.get("project_id") or d.get("dependency_id")
                if not pid:
                    continue
                row = self._make_row(pid, dtype, d.get("title") or pid)
                hl.addWidget(row)
                self._placeholders[pid] = row
                t = DependencyInfoThread(pid)
                t.loaded.connect(self._on_info)
                self._info_threads.append(t)
                t.start()

        section("必需前置", req, "required")
        section("可选前置", opt, "optional")
        if not req and not opt:
            empty = QLabel("该版本没有声明前置资源。")
            empty.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
            hl.addWidget(empty)
        hl.addStretch()
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)

        close_btn = QPushButton("关闭")
        close_btn.setFixedHeight(32)
        close_btn.setCursor(QCursor(Qt.PointingHandCursor))
        close_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {TEXT_PRIMARY}; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 18px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        close_btn.clicked.connect(self.close)
        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(close_btn)
        lay.addLayout(btns)

    def _make_row(self, pid, dtype, title_text):
        row = QFrame()
        row.setStyleSheet(f"QFrame {{ background: {card_surface_bg()}; border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_SM}px; }}")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(10, 8, 10, 8)
        rl.setSpacing(10)
        icon = QLabel("?")
        icon.setFixedSize(34, 34)
        icon.setAlignment(Qt.AlignCenter)
        icon.setStyleSheet(f"color: {PRIMARY_COLOR}; font-size: 18px; background: {overlay_surface_bg()}; border-radius: 4px;")
        rl.addWidget(icon)
        name = QLabel(title_text)
        name.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px; font-weight: bold;")
        rl.addWidget(name, 1)
        tag = QLabel(DEP_TYPE_NAMES.get(dtype, dtype))
        tag_color = "#E5484D" if dtype == "required" else "#F5A524"
        tag.setStyleSheet(f"color: {tag_color}; font-size: 10px; border: 1px solid {tag_color}; border-radius: 4px; padding: 1px 5px;")
        rl.addWidget(tag)
        dl = QPushButton("下载")
        dl.setFixedSize(56, 26)
        dl.setCursor(QCursor(Qt.PointingHandCursor))
        dl.setStyleSheet(f"""
            QPushButton {{ background: {PRIMARY_COLOR}; color: white; border: none; border-radius: 6px; font-size: 11px; font-weight: 600; }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        dl.clicked.connect(lambda: self.download_requested.emit(pid, dtype))
        rl.addWidget(dl)
        row._name = name
        row._icon = icon
        return row

    def _on_info(self, dep_id, info):
        row = self._placeholders.get(dep_id)
        if not row:
            return
        try:
            row._name.setText(info.get("title", dep_id))
        except Exception:
            pass
        # 加载前置项目图标，让弹窗信息更直观
        icon_url = info.get("icon_url")
        if icon_url and hasattr(row, "_icon") and getattr(row, "_loading_icon", False) is False:
            try:
                row._loading_icon = True
                t = IconLoader(dep_id, icon_url)
                t.loaded.connect(lambda p, data, lab=row._icon: self._set_icon_bytes(lab, data))
                self._info_threads.append(t)
                t.start()
            except Exception:
                pass

    def _set_icon_bytes(self, label, data):
        try:
            pm = QPixmap()
            if pm.loadFromData(data):
                label.setPixmap(pm.scaled(34, 34, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        except Exception:
            pass

    def closeEvent(self, event):
        for t in self._info_threads:
            try:
                if t.isRunning():
                    t.quit()
            except Exception:
                pass
        super().closeEvent(event)


# ===================== 实例时间机器（增量快照 / 恢复 / 迁移） =====================
import zipfile  # 模块级可用；旧代码在函数内另有局部 import，互不影响

# 标准备份默认纳入的实例用户数据目录（版本隔离下位于 versions/<id>/）
BACKUP_USER_DIRS = (
    "mods", "config", "saves", "resourcepacks", "shaderpacks",
    "texturepacks", "screenshots", "crash-reports", "logs",
    "kubejs", "datapacks", "global_packs", "scripts", "defaultconfigs",
    "fancymenu_data", "journeymap", "ftbbackups", "worlds",
)
BACKUP_USER_FILES = (
    "options.txt", "optionsof.txt", "servers.dat", "usercache.json",
    "usernamecache.json", "realms", "server-resource-packs", "icon.png",
)
# 完整备份时仍可重新下载、体积巨大的目录，默认排除
BACKUP_EXCLUDE_DIRS = {
    "assets", "libraries", "bin", "natives", "cache", ".cache",
    "webcache", "screenshots_cache",
}
BACKUP_MANIFEST = "manifest.json"


def _backup_safe_name(name):
    return re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "instance")).strip("_") or "instance"


def _backup_safe_label(label):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(label or "")).strip("_")[:40]


def backup_root(vid):
    return Path(CONFIG_DIR) / "instance_backups" / _backup_safe_name(vid)


def _backup_iter_files(base, rel_dirs=None, exclude_dirs=None):
    """生成 (相对路径, 绝对路径)。rel_dirs 给定则只遍历这些顶层目录 + 顶层用户文件；
    否则完整遍历并跳过 exclude_dirs 中的可重建大目录。"""
    base = Path(base)
    if rel_dirs is not None:
        for d in rel_dirs:
            top = base / d
            if top.is_dir():
                for p in top.rglob("*"):
                    if p.is_file() and not p.is_symlink():
                        try:
                            yield p.relative_to(base), p
                        except ValueError:
                            continue
        for f in BACKUP_USER_FILES:
            fp = base / f
            if fp.is_file():
                yield Path(f), fp
        return
    for root, dirs, files in os.walk(base):
        if exclude_dirs:
            dirs[:] = [d for d in dirs if d not in exclude_dirs]
        for fn in files:
            p = Path(root) / fn
            if p.is_file() and not p.is_symlink():
                try:
                    yield p.relative_to(base), p
                except ValueError:
                    continue


def _backup_collect(vdir, full):
    rels, total = [], 0
    if full:
        gen = _backup_iter_files(vdir, exclude_dirs=BACKUP_EXCLUDE_DIRS)
    else:
        gen = _backup_iter_files(vdir, rel_dirs=BACKUP_USER_DIRS)
    for rel, src in gen:
        try:
            size = src.stat().st_size
        except OSError:
            continue
        rels.append((rel, src, size))
        total += size
    return rels, total


def _stat_disk_bytes(st):
    """取一个 stat 结果对应的实际磁盘占用；Windows 无 st_blocks，回退 st_size。"""
    blocks = getattr(st, "st_blocks", None)
    if blocks is None:
        return st.st_size
    return blocks * 512


def _backup_file_key(st, path_str):
    """硬链接去重键。

    POSIX 上 (st_dev, st_ino) 可靠；但 Windows 的 stat 不填 st_ino（恒为 0），
    若直接用它去重会把所有文件当成同一个 inode，统计结果直接归零。
    所以 inode 不可用时退回按路径去重（Windows 上硬链接极少见）。
    """
    ino = getattr(st, "st_ino", 0) or 0
    dev = getattr(st, "st_dev", 0) or 0
    if ino:
        return (dev, ino)
    return ("path", path_str)


def _backup_disk_usage(path):
    """按 inode 去重统计实际占用字节（硬链接只算一次）。

    用 os.scandir 递归 + DirEntry.stat()，省掉 rglob 的路径对象构造；
    硬链接去重靠 (st_dev, st_ino)，同一份数据只计一次。
    注意：st_blocks 只在 POSIX 上存在，Windows 必须回退到 st_size，
    否则整个快照统计会直接抛 AttributeError。
    """
    seen, total = set(), 0
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for ent in it:
                    try:
                        st = ent.stat(follow_symlinks=False)
                        if ent.is_dir(follow_symlinks=False):
                            stack.append(ent.path)
                        elif ent.is_file(follow_symlinks=False):
                            key = _backup_file_key(st, ent.path)
                            if key not in seen:
                                seen.add(key)
                                total += _stat_disk_bytes(st)
                    except (OSError, ValueError):
                        continue
        except (OSError, ValueError):
            continue
    return total


def _backup_detect_mc(vdir):
    try:
        jf = Path(vdir) / f"{Path(vdir).name}.json"
        if jf.exists():
            return str(json.loads(jf.read_text(encoding="utf-8")).get("id", ""))
    except Exception:
        pass
    return ""


def list_snapshots(vid):
    root = backup_root(vid)
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        mf = d / BACKUP_MANIFEST
        manifest = {}
        if mf.exists():
            try:
                manifest = json.loads(mf.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}
        out.append({"dir": d.name, "path": str(d), "manifest": manifest})
    return out


def create_snapshot(vdir, vid, label="", full=False, progress=None):
    """创建增量快照：未变化文件用硬链接复用父快照，变化/新增文件复制。"""
    vdir = Path(vdir)
    root = backup_root(vid)
    root.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    base_name = f"{ts}_{_backup_safe_label(label) or 'snapshot'}"
    snap = root / base_name
    i = 1
    while snap.exists():
        snap = root / f"{base_name}_{i}"
        i += 1

    # 父快照必须在创建当前目录之前选取，否则会把尚未写入的自己当成增量基准
    parent = None
    snaps = list_snapshots(vid)
    if snaps:
        parent = Path(snaps[0]["path"])

    snap.mkdir(parents=True)

    files, total = _backup_collect(vdir, full)
    n = len(files)
    for idx, (rel, src, size) in enumerate(files):
        dst = snap / rel
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        linked = False
        if parent is not None:
            psrc = parent / rel
            try:
                # 一次 stat 取齐两个字段：旧代码对 src 和 psrc 各调了两次 stat，
                # 十万级文件时多出来的 syscall 很可观。
                if psrc.is_file():
                    pst = psrc.stat()
                    sst = src.stat()
                    if pst.st_size == size and pst.st_mtime_ns == sst.st_mtime_ns:
                        os.link(psrc, dst)
                        linked = True
            except OSError:
                linked = False
        if not linked:
            try:
                shutil.copy2(src, dst)
            except OSError:
                continue
        if progress and (idx % 200 == 0 or idx == n - 1):
            progress(int((idx + 1) / max(n, 1) * 100), f"备份文件 {idx + 1}/{n}")

    manifest = {
        "vid": vid,
        "label": label or "手动快照",
        "created": time.time(),
        "created_str": time.strftime("%Y-%m-%d %H:%M:%S"),
        "full": bool(full),
        "files": n,
        "logical_bytes": total,
        "disk_bytes": _backup_disk_usage(snap),
        "parent": parent.name if parent else None,
        "mc_version": _backup_detect_mc(vdir),
    }
    (snap / BACKUP_MANIFEST).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"path": str(snap), "manifest": manifest}


def restore_snapshot(vdir, snap_dir, progress=None, delete_extra=False):
    """恢复：先自动建一个恢复前安全快照，再把快照文件覆盖回实例。
    默认不删除快照之外的新增文件（避免误删）；delete_extra=True 时仅在
    标准用户数据目录内清理快照中不存在的文件。"""
    vdir = Path(vdir)
    snap = Path(snap_dir)
    safety = create_snapshot(vdir, vdir.name, "恢复前自动备份",
                             full=False, progress=progress)
    files = [p for p in snap.rglob("*")
             if p.is_file() and p.name != BACKUP_MANIFEST]
    n = len(files)
    for i, src in enumerate(files):
        rel = src.relative_to(snap)
        dst = vdir / rel
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        except OSError:
            continue
        if progress and (i % 200 == 0 or i == n - 1):
            progress(int((i + 1) / max(n, 1) * 100), f"恢复文件 {i + 1}/{n}")

    removed = 0
    if delete_extra:
        for d in BACKUP_USER_DIRS:
            top = vdir / d
            if not top.is_dir():
                continue
            for p in list(top.rglob("*")):
                if p.is_file():
                    rel = p.relative_to(vdir)
                    if not (snap / rel).exists():
                        try:
                            p.unlink()
                            removed += 1
                        except OSError:
                            pass
    return {"safety": safety, "restored": n, "removed": removed}


def export_snapshot_zip(snap_dir, out_zip, progress=None):
    snap = Path(snap_dir)
    out = Path(out_zip)
    files = [p for p in snap.rglob("*") if p.is_file()]
    n = len(files)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, p in enumerate(files):
            zf.write(p, arcname=str(Path(snap.name) / p.relative_to(snap)))
            if progress and (i % 200 == 0 or i == n - 1):
                progress(int((i + 1) / max(n, 1) * 100), f"打包 {i + 1}/{n}")
    return {"zip": str(out), "files": n, "bytes": out.stat().st_size}


def export_instance_zip(vdir, out_zip, full=False, progress=None):
    vdir = Path(vdir)
    out = Path(out_zip)
    files, _total = _backup_collect(vdir, full)
    n = len(files)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, (rel, src, _size) in enumerate(files):
            zf.write(src, arcname=str(Path(vdir.name) / rel))
            if progress and (i % 200 == 0 or i == n - 1):
                progress(int((i + 1) / max(n, 1) * 100), f"打包 {i + 1}/{n}")
    return {"zip": str(out), "files": n, "bytes": out.stat().st_size}


def import_snapshot_zip(zip_path, vid, progress=None):
    """导入备份 zip：校验路径穿越，解压到该实例的备份目录；
    若 zip 内有一层顶层目录则自动展平，确保 manifest 位于快照根。"""
    root = backup_root(vid)
    root.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    target = root / f"{ts}_imported"
    i = 1
    while target.exists():
        target = root / f"{ts}_imported_{i}"
        i += 1
    target.mkdir(parents=True)
    target_resolved = target.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            dest = (target / info.filename).resolve()
            if not str(dest).startswith(str(target_resolved)):
                raise ValueError(f"备份包包含非法路径：{info.filename}")
        zf.extractall(target)

    if not (target / BACKUP_MANIFEST).exists():
        subs = [d for d in target.iterdir() if d.is_dir()]
        if len(subs) == 1 and (subs[0] / BACKUP_MANIFEST).exists():
            inner = subs[0]
            for item in list(inner.iterdir()):
                shutil.move(str(item), str(target / item.name))
            try:
                inner.rmdir()
            except OSError:
                pass
    if not (target / BACKUP_MANIFEST).exists():
        (target / BACKUP_MANIFEST).write_text(json.dumps({
            "vid": vid, "label": "导入的实例数据", "created": time.time(),
            "created_str": time.strftime("%Y-%m-%d %H:%M:%S"),
            "full": False, "files": sum(1 for p in target.rglob("*") if p.is_file()),
            "logical_bytes": 0, "disk_bytes": 0, "parent": None,
            "mc_version": _backup_detect_mc(target),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"path": str(target)}


class BackupWorker(QThread):
    progress = Signal(int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, kind, **kwargs):
        super().__init__()
        self.kind = kind
        self.kw = kwargs

    def run(self):
        try:
            import traceback
            cb = lambda p, m: self.progress.emit(int(p), str(m))
            if self.kind == "create":
                result = create_snapshot(progress=cb, **self.kw)
            elif self.kind == "restore":
                result = restore_snapshot(progress=cb, **self.kw)
            elif self.kind == "export_snap":
                result = export_snapshot_zip(progress=cb, **self.kw)
            elif self.kind == "export_instance":
                result = export_instance_zip(progress=cb, **self.kw)
            elif self.kind == "import":
                result = import_snapshot_zip(progress=cb, **self.kw)
            else:
                raise ValueError(f"未知备份任务：{self.kind}")
            self.done.emit(result)
        except Exception as e:
            self.failed.emit(friendly_error(e, "备份操作失败"))


# ============ 主窗口 ============
# ================= 本地 AI 助手（小模型 + 离线工具路由） =================
AI_SYSTEM_PROMPT = (
    "你是 PCLDownloader 启动器内置的中文助手。回答要简洁、可执行，"
    "基于用户提供的工具结果，不要编造不存在的功能或链接。"
    "如果工具结果不足，明确说明并给出可操作的下一步。"
)

# 意图关键词（顺序敏感：更具体的在前）
_AI_INTENT_RULES = [
    ("crash", ("崩溃", "闪退", "启动失败", "打不开游戏", "无法启动", "报错", "异常",
               "exit code", "退出码", "crash", "报错了", "进不去", "黑屏", "卡住")),
    ("update", ("更新", "升级", "新版本", "检查更新", "新版")),
    ("java", ("java", "jdk", "jre", "运行环境", "java 缺失")),
    ("download", ("下载中心", "暂停下载", "停止下载", "下载任务", "断点续传")),
    ("open", ("打开", "进入", "去一下", "切换到", "跳到", "页面")),
    ("search", ("找", "搜", "有没有", "推荐", "模组", "mod", "材质", "光影",
                "整合包", "资源包", "shader", "texture", "modpack", "优化", "帧率", "性能")),
    ("help", ("你能做什么", "会什么", "帮助", "怎么用", "功能", "help", "使用说明")),
]

_AI_PAGE_ALIASES = {
    "下载": "下载", "下载中心": "下载", "备份": "备份", "存档": "存档",
    "截图": "截图", "设置": "设置", "账号": "账号", "版本": "版本管理",
    "游戏版本": "游戏版本", "模组": "MOD", "mod": "MOD", "光影": "光影",
    "材质": "材质包", "整合包": "整合包", "启动": "启动", "主页": "启动",
}

_AI_SEARCH_STOPWORDS = {
    "帮我", "帮忙", "一下", "有没有", "推荐", "找个", "找一", "搜索", "搜一下",
    "请问", "我想", "需要", "适合", "的", "了", "和", "与", "给我", "这个", "那种",
    "模组", "mod", "mods", "材质包", "光影", "整合包", "资源包", "游戏", "版本",
    "可以", "能够", "什么", "哪些", "最好", "好用", "找", "搜",
}


def ai_detect_intent(text):
    """返回 (intent, query)。query 为提取出的检索词（仅 search 意图使用）。"""
    low = (text or "").lower()
    for intent, kws in _AI_INTENT_RULES:
        if any(k in low for k in kws):
            return intent, text
    return "chat", text


def ai_extract_query(text):
    """从自然语言里去掉停用词，留下核心检索词；保留英文 token 与中文片段。"""
    t = text or ""
    for w in _AI_SEARCH_STOPWORDS:
        t = t.replace(w, " ")
    t = re.sub(r"[，。！？、,.!?；;：:~\"'“”（）()\[\]【】]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t or text


def ai_search_mods(query, res_type="mod", mc_version="", loader=""):
    """调用 Modrinth 检索，返回给模型/用户的结构化文本。"""
    try:
        hits = fetch_search_hits(query, res_type, mc_version, loader, limit=5)
    except Exception as e:
        return None, friendly_error(e, "联网搜索模组失败")
    if not hits:
        return [], "没有检索到匹配的模组，可换个更短的关键词（如“优化”“背包”“光影”），或在 MOD 页手动搜索。"
    lines = []
    for h in hits[:5]:
        name = h.get("title") or h.get("slug") or "未命名"
        desc = (h.get("description") or "").strip()
        slug = h.get("slug") or ""
        downloads = h.get("downloads")
        dl = f"，下载量 {downloads:,}" if isinstance(downloads, int) else ""
        lines.append(f"· {name}{dl}：{desc[:120]}" + (f"（slug: {slug}）" if slug else ""))
    return lines, ""


def diagnose_latest_crash(mc_dir):
    """读取最新崩溃报告/日志尾部，给出中文原因与建议。"""
    mc = Path(mc_dir) if mc_dir else None
    if mc is None or not mc.exists():
        return "还没有设置游戏目录，无法读取崩溃日志。请先在设置里选择 .minecraft 目录。"
    candidates = []
    crash_dir = mc / "crash-reports"
    if crash_dir.exists():
        candidates += sorted(crash_dir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)[:1]
    latest = mc / "logs" / "latest.log"
    if latest.exists():
        candidates.append(latest)
    if not candidates:
        return "没有找到崩溃报告或游戏日志。若游戏是直接闪退且未生成报告，可能是 Java 环境、显卡驱动或内存设置问题。"
    path = candidates[0]
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")[-20000:]
    except Exception as e:
        return f"读取日志失败：{friendly_error(e)}"

    rules = [
        ("OutOfMemoryError|Java heap space|GC overhead",
         "内存不足（Java 堆溢出）",
         "在启动设置里调大分配给游戏的内存（建议 4–8GB，按物理内存调整），并关闭占用内存的后台程序；整合包建议至少 6GB。"),
        ("UnsatisfiedLinkError|GLFW|OpenGL|libGL|显卡|renderer|GPU",
         "显卡驱动 / OpenGL 图形环境异常",
         "更新显卡驱动；若为核显或老显卡，尝试降低画质、关闭光影/高清材质；必要时在启动参数中加入软件渲染相关参数。"),
        ("ClassNotFoundException|NoClassDefFoundError|ClassNotFound",
         "缺少模组依赖或模组版本不匹配",
         "通常是某个模组缺少前置库，或模组与游戏/加载器版本不一致。打开 MOD 页检查“必需前置”，并确认游戏版本与 Fabric/Forge 版本匹配。"),
        ("Missing dependency|ModResolutionException|requires|dependency.*not found",
         "模组前置依赖缺失",
         "按日志里的模组名安装对应前置（如 Fabric API、Kotlin for Forge、Architectury 等），或使用启动器的“依赖安装”功能。"),
        ("UnsupportedClassVersionError|Java version|requires Java|JRE version",
         "Java 版本不满足要求",
         "新版 MC/加载器需要更高版本 Java（如 1.20.5+ 常需 Java 21）。可在启动器中使用“自动下载 Java”，或在设置里指定正确的 Java 路径。"),
        ("AccessDeniedException|Permission denied|拒绝访问|文件正在被另一个进程使用|另一个程序",
         "文件权限或被占用",
         "关闭正在运行的游戏/启动器/杀毒扫描，检查游戏目录是否需要管理员权限，或更换到非系统保护目录。"),
        ("No space left|磁盘空间不足|Disk full",
         "磁盘空间不足",
         "清理磁盘，或在“清理临时文件/旧版本”中释放空间。"),
        ("Connection reset|SocketTimeout|UnknownHost|网络|timed out|Connection refused",
         "网络连接问题",
         "检查网络与代理；下载源可在设置中切换镜像/加速节点。"),
        ("exit code 13|exit code 13|SIGSEGV|EXCEPTION_ACCESS_VIOLATION",
         "原生崩溃（常与显卡驱动/内存/杀毒有关）",
         "更新显卡驱动、调低内存与画质、暂时关闭杀毒的实时扫描后重试；若仍复现，把完整崩溃报告发给开发者。"),
    ]
    hit_title, hit_advice = "", ""
    for pat, title, advice in rules:
        if re.search(pat, raw, re.IGNORECASE):
            hit_title, hit_advice = title, advice
            break

    # 提取最有信息量的异常行
    key_lines = []
    for line in raw.splitlines():
        if re.search(r"(Exception|Error|Caused by|at \w+\.)", line) and len(line) < 300:
            key_lines.append(line.strip())
        if len(key_lines) >= 6:
            break
    snippet = "\n".join(key_lines[-6:]) if key_lines else raw[-600:]

    head = f"检测到的问题：{hit_title}\n建议：{hit_advice}\n" if hit_title else (
        "日志中没有匹配到常见崩溃类型，下面是关键异常片段，可据此进一步排查：\n")
    return f"{head}\n关键日志：\n{snippet}"


def ai_plan_action(intent, text):
    """返回需要在主线程执行的界面动作（switch 页面等），无则 None。"""
    if intent == "open":
        for alias, page in _AI_PAGE_ALIASES.items():
            if alias in text.lower() or alias in text:
                return ("switch", page)
        return ("switch", "下载")
    if intent == "download":
        return ("switch", "下载")
    if intent == "update":
        return ("update", None)
    if intent == "java":
        return ("java", None)
    return None


def ai_offline_answer(intent, text, mc_dir, mc_version="", loader=""):
    """模型不可用时的确定性工具回答。返回 (answer, action)。"""
    action = ai_plan_action(intent, text)
    if intent == "search":
        q = ai_extract_query(text)
        res_type = "mod"
        if any(k in text for k in ("光影", "shader")):
            res_type = "shader"
        elif any(k in text for k in ("材质", "资源包", "texture")):
            res_type = "resourcepack"
        elif any(k in text for k in ("整合包", "modpack", "整合")):
            res_type = "modpack"
        lines, err = ai_search_mods(q, res_type, mc_version, loader)
        if err:
            return f"我尝试联网搜索，但{err}。", action
        if not lines:
            return err or "没有找到匹配结果。", action
        return ("我按“" + q + "”找到了这些资源（来自 Modrinth）：\n"
                + "\n".join(lines)
                + "\n\n需要的话可以在 MOD/资源页查看详情并安装。"), action
    if intent == "crash":
        return diagnose_latest_crash(mc_dir), action
    if intent == "update":
        return ("可以在「设置 → 检查更新」升级，或直接打开下载中心查看更新包下载进度。",
                ("switch", "下载"))
    if intent == "java":
        return ("如果提示缺少 Java，可在启动时让启动器自动下载内置 Java；也可以在设置里手动指定 Java 路径。",
                None)
    if intent == "download":
        return ("已为你打开下载中心。暂停会保留分片并在继续时续传；停止会删除已下载的临时文件。",
                ("switch", "下载"))
    if intent == "open":
        if action and action[0] == "switch":
            return f"好的，已为你切换到「{action[1]}」页面。", action
        return "你可以告诉我要打开的页面，例如“打开备份”“去设置”“进入下载中心”。", None
    if intent == "help":
        return ("我可以帮你：\n"
                "1. 搜索模组/光影/材质/整合包并看简介；\n"
                "2. 读取崩溃日志并给出中文原因与修复建议；\n"
                "3. 打开下载中心、备份、设置等页面；\n"
                "4. 引导更新与 Java 下载。\n"
                "连接本地小模型（Ollama）后还能自由对话和总结。"), None
    return ("我现在运行在离线规则模式，能处理找模组、崩溃诊断、打开页面等指令。"
            "连接 Ollama 本地模型后可以进行更自由的对话。你可以试试“帮我找优化帧率的模组”"
            "或“游戏崩溃了怎么办”。"), None


def ai_ollama_stream(base_url, model, messages, stop_event, on_chunk):
    url = (base_url or "http://127.0.0.1:11434").rstrip("/") + "/api/chat"
    payload = {"model": model, "messages": messages, "stream": True}
    with requests.post(url, json=payload, stream=True, timeout=(5, 120)) as r:
        r.raise_for_status()
        for raw in r.iter_lines():
            if stop_event is not None and stop_event.is_set():
                break
            if not raw:
                continue
            try:
                obj = json.loads(raw.decode("utf-8", "ignore"))
            except Exception:
                continue
            piece = (obj.get("message") or {}).get("content") or ""
            if piece:
                on_chunk(piece)
            if obj.get("done"):
                break


def ai_openai_stream(base_url, api_key, model, messages, stop_event, on_chunk):
    url = (base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {"model": model, "messages": messages, "stream": True}
    with requests.post(url, json=payload, headers=headers, stream=True, timeout=(5, 120)) as r:
        r.raise_for_status()
        for raw in r.iter_lines():
            if stop_event is not None and stop_event.is_set():
                break
            if not raw:
                continue
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
                piece = obj["choices"][0]["delta"].get("content", "")
            except Exception:
                continue
            if piece:
                on_chunk(piece)


# ============ 内置离线小模型（llama.cpp / GGUF，无需 Ollama） ============
# 模型不打进 EXE（0.5B Q4 约 390MB，硬塞会让单文件启动解压变慢、CI 上传/杀软风险升高），
# 首次使用时下载到数据目录 models/，也可把 GGUF 放到该目录或 EXE 同级 models/ 便携分发。
AI_LOCAL_MODELS = {
    "qwen2.5-0.5b": {
        "label": "Qwen2.5-0.5B（约390MB，省内存，推荐）",
        "file": "qwen2.5-0.5b-instruct-q4_k_m.gguf",
        "size_mb": 390,
        "urls": [
            "https://modelscope.cn/models/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/master/qwen2.5-0.5b-instruct-q4_k_m.gguf",
            "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf",
        ],
    },
    "qwen2.5-1.5b": {
        "label": "Qwen2.5-1.5B（约1GB，回答更完整）",
        "file": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "size_mb": 1000,
        "urls": [
            "https://modelscope.cn/models/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/master/qwen2.5-1.5b-instruct-q4_k_m.gguf",
            "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        ],
    },
}
_AI_LOCAL_LLAMA = None


def ai_models_dir():
    """模型目录：优先数据目录；EXE 同级 models/ 作为便携分发目录（只读兜底）。"""
    d = CONFIG_DIR / "models"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


def ai_portable_models_dir():
    try:
        base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        return base / "models"
    except Exception:
        return None


def ai_model_path(key):
    """返回当前应使用的模型文件：用户导入的自定义 GGUF 优先，其次标准下载目录，再次便携目录。"""
    custom = str(CONFIG.get("ai_local_custom_path") or "").strip()
    if custom and Path(custom).exists():
        return Path(custom)
    info = AI_LOCAL_MODELS.get(key)
    if not info:
        return None
    name = info["file"]
    for d in (ai_models_dir(), ai_portable_models_dir()):
        if d is None:
            continue
        p = d / name
        if p.exists() and p.stat().st_size > 0:
            return p
    return ai_models_dir() / name


def ai_local_engine_available():
    try:
        import llama_cpp  # noqa: F401
        return True
    except Exception:
        return False


def ai_local_stream(model_path, messages, stop_event, on_chunk):
    """用 llama.cpp 流式生成；模型在进程内复用，切换文件时释放旧实例。"""
    global _AI_LOCAL_LLAMA
    from llama_cpp import Llama
    model_path = str(model_path)
    if _AI_LOCAL_LLAMA is None or getattr(_AI_LOCAL_LLAMA, "_pcl_path", "") != model_path:
        try:
            if _AI_LOCAL_LLAMA is not None:
                try:
                    _AI_LOCAL_LLAMA.close()
                except Exception:
                    pass
        except Exception:
            pass
        n_threads = max(2, (os.cpu_count() or 4) - 1)
        _AI_LOCAL_LLAMA = Llama(
            model_path=model_path, n_ctx=2048, n_threads=n_threads,
            n_gpu_layers=0, verbose=False)
        try:
            _AI_LOCAL_LLAMA._pcl_path = model_path
        except Exception:
            pass
    stream = _AI_LOCAL_LLAMA.create_chat_completion(
        messages=messages, stream=True, temperature=0.7, max_tokens=512)
    for chunk in stream:
        if stop_event is not None and stop_event.is_set():
            break
        try:
            piece = chunk["choices"][0]["delta"].get("content") or ""
        except Exception:
            piece = ""
        if piece:
            on_chunk(piece)


class _AIModelDownloader(QThread):
    progress = Signal(int, str)   # 百分比(-1=未知), 已下载/总大小
    finished = Signal(bool, str)

    def __init__(self, key, dest):
        super().__init__()
        self.key = key
        self.dest = Path(dest)
        import threading
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        info = AI_LOCAL_MODELS.get(self.key)
        if not info:
            self.finished.emit(False, "未知模型")
            return

        def _cb(done, total):
            if total and total > 0:
                pct = int(done * 100 / total)
                txt = f"{done / 1048576:.0f}/{total / 1048576:.0f}MB"
            else:
                pct = -1
                txt = f"{done / 1048576:.0f}MB"
            self.progress.emit(pct, txt)

        try:
            ok = fast_download(
                info["urls"], self.dest,
                headers={"User-Agent": "PCLDownloader/1.0"},
                timeout=120, on_progress=_cb,
                cancel_check=self._cancel.is_set,
                size_hint=info.get("size_mb", 0) * 1048576)
        except Exception as e:
            self.finished.emit(False, friendly_error(e, "模型下载失败"))
            return
        if self._cancel.is_set():
            self.finished.emit(False, "已停止，已保留断点，可再次点击继续下载")
            return
        if ok:
            self.finished.emit(True, "模型下载完成")
        else:
            self.finished.emit(False, "下载失败（网络受限），可重试，支持断点续传")


class AIWorker(QThread):
    chunk = Signal(str)
    done = Signal(str, object)   # 完整回复, action
    failed = Signal(str)

    def __init__(self, text, history, mc_dir, mc_version="", loader="",
                 provider="ollama", model="qwen2.5:1.5b", base_url="", api_key=""):
        super().__init__()
        self.text = text
        self.history = history or []
        self.mc_dir = mc_dir
        self.mc_version = mc_version
        self.loader = loader
        self.provider = provider
        self.model = model
        self.base_url = base_url
        self.api_key = api_key
        import threading
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        try:
            intent, _q = ai_detect_intent(self.text)
            tool_answer, action = ai_offline_answer(
                intent, self.text, self.mc_dir, self.mc_version, self.loader)

            # 离线规则模式：不调用大模型
            if self.provider == "offline" or not self.model:
                self.done.emit(tool_answer, action)
                return

            messages = [{"role": "system", "content": AI_SYSTEM_PROMPT}]
            messages += self.history[-8:]
            # 把工具结果作为上下文（模型不可用时上面的模板答案就是最终回复）
            if intent != "chat":
                messages.append({
                    "role": "system",
                    "content": "以下是工具返回的真实信息，请据此用中文简洁回答：\n" + tool_answer,
                })
            messages.append({"role": "user", "content": self.text})

            parts = []

            def on_chunk(piece):
                parts.append(piece)
                self.chunk.emit(piece)

            if self.provider == "openai":
                ai_openai_stream(self.base_url, self.api_key, self.model,
                                 messages, self._stop, on_chunk)
            elif self.provider == "local":
                key = self.model or "qwen2.5-0.5b"
                model_path = ai_model_path(key)
                if not ai_local_engine_available():
                    raise RuntimeError("本地推理引擎未安装（llama-cpp-python）")
                if not model_path or not Path(model_path).exists():
                    raise FileNotFoundError(f"模型文件不存在：{model_path}")
                ai_local_stream(model_path, messages, self._stop, on_chunk)
            else:
                ai_ollama_stream(self.base_url, self.model, messages,
                                  self._stop, on_chunk)

            full = "".join(parts).strip()
            if not full:
                # 模型返回空（可能是不支持工具/模型异常），回退模板
                full = tool_answer
            self.done.emit(full, action)
        except Exception as e:
            # 模型连不上时，优雅降级到离线规则，而不是报错卡死
            try:
                intent, _ = ai_detect_intent(self.text)
                fallback, action = ai_offline_answer(
                    intent, self.text, self.mc_dir, self.mc_version, self.loader)
                hint = friendly_error(e, "本地模型运行失败")
                if self.provider == "local":
                    tip = ("请在“模型设置”里下载内置模型（或导入 GGUF），"
                           "并确认模型文件完整；也可临时切到离线规则或 Ollama。")
                elif self.provider == "openai":
                    tip = "请检查云端接口地址、API Key 与网络；也可临时切到离线规则。"
                else:
                    tip = "可在设置中检查 Ollama 是否启动、模型是否已拉取。"
                self.done.emit(
                    f"{fallback}\n\n（模型未响应：{hint} 已使用离线规则回答。{tip}）", action)
            except Exception:
                self.failed.emit(friendly_error(e, "AI 助手出错"))


class _AIConnTest(QThread):
    ok = Signal(str)
    fail = Signal(str)

    def __init__(self, provider, base_url, api_key):
        super().__init__()
        self.provider = provider
        self.base_url = base_url
        self.api_key = api_key

    def run(self):
        try:
            if self.provider == "openai":
                url = self.base_url.rstrip("/") + "/models"
                headers = {"Authorization": f"Bearer {self.api_key}"}
                r = requests.get(url, headers=headers, timeout=(5, 15))
                r.raise_for_status()
                self.ok.emit("连接成功，云端接口可用。")
            else:
                url = self.base_url.rstrip("/") + "/api/tags"
                r = requests.get(url, timeout=(3, 8))
                r.raise_for_status()
                models = [m.get("name", "") for m in r.json().get("models", [])]
                self.ok.emit("已连接 Ollama。" + ("已安装模型：" + "、".join(models[:6]) if models else "尚未拉取模型。"))
        except Exception as e:
            self.fail.emit(friendly_error(e, "连接失败"))


class AIAssistantPanel(QWidget):
    """本地 AI 助手：小模型流式对话 + 离线工具路由。
    embedded=True 时作为左栏页面内嵌（隐藏窗口关闭按钮、背景透明）；
    也可作为独立窗口使用。"""

    def __init__(self, parent=None, mc_dir="", mc_version="", loader="",
                 action_cb=None, embedded=False):
        super().__init__(parent)
        self.embedded = embedded
        self.setWindowTitle("本地 AI 助手")
        self.resize(780, 620)
        self.setMinimumSize(620, 480)
        self.mc_dir = mc_dir
        self.mc_version = mc_version
        self.loader = loader
        self.action_cb = action_cb
        self.messages = []
        self.worker = None
        self.conn_test = None
        self.model_dl = None
        self._stream_buf = ""
        self._stream_parts = []
        self._stream_head_cache = None
        self._build_ui()
        self._load_settings()
        self._render()

    def _build_ui(self):
        self.setObjectName("aiPanel")
        panel_bg = "transparent" if self.embedded else soft_surface_bg()
        self.setStyleSheet(f"""
            QWidget#aiPanel {{ background: {panel_bg}; }}
            QLabel {{ color: {TEXT_PRIMARY}; }}
            QPushButton {{
                background:{glass_btn_bg()}; color:{TEXT_PRIMARY};
                border:1px solid {glass_btn_border()}; border-radius:8px;
                padding:5px 12px; font-size:12px; font-weight:600;
            }}
            QPushButton:hover {{ background:{glass_btn_hover_bg()}; border:1px solid {PRIMARY_COLOR}; color:{PRIMARY_COLOR}; }}
            QPushButton:disabled {{ color:{TEXT_SECONDARY}; }}
            QLineEdit, QComboBox, QPlainTextEdit {{
                background:rgba(0,0,0,0.18); color:{TEXT_PRIMARY};
                border:1px solid {glass_btn_border()}; border-radius:8px;
                padding:6px 10px; font-size:12px;
            }}
            QLineEdit:focus, QPlainTextEdit:focus {{ border:1px solid {PRIMARY_COLOR}; }}
            QComboBox QAbstractItemView {{
                background:{soft_surface_bg()}; color:{TEXT_PRIMARY};
                selection-background-color:{PRIMARY_COLOR};
            }}
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        top = QHBoxLayout()
        title = QLabel("AI 助手")
        title.setStyleSheet(f"font-size:17px;font-weight:800;")
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet(f"color:{TEXT_SECONDARY};font-size:12px;")
        self.status_text = QLabel("未检测模型")
        self.status_text.setStyleSheet(f"color:{TEXT_SECONDARY};font-size:11px;")
        top.addWidget(title)
        top.addWidget(self.status_dot)
        top.addWidget(self.status_text)
        top.addStretch()
        self.settings_btn = QPushButton("模型设置")
        self.settings_btn.clicked.connect(self._toggle_settings)
        top.addWidget(self.settings_btn)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self._close_panel)
        if self.embedded:
            close_btn.hide()
        top.addWidget(close_btn)
        root.addLayout(top)

        # 设置面板
        self.settings_box = QFrame()
        self.settings_box.setVisible(False)
        self.settings_box.setStyleSheet(f"""
            QFrame {{ background:rgba(0,0,0,0.08); border:1px solid {glass_btn_border()};
                      border-radius:10px; }}
        """)
        sl = QVBoxLayout(self.settings_box)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(8)
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("引擎"))
        self.provider_combo = QComboBox()
        self.provider_combo.addItems(["ollama", "local", "openai", "offline"])
        row1.addWidget(self.provider_combo)
        self._lbl_model = QLabel("模型")
        row1.addWidget(self._lbl_model)
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.addItems(["qwen2.5:1.5b", "qwen2.5:0.5b", "qwen2.5:3b"])
        row1.addWidget(self.model_combo, 1)
        sl.addLayout(row1)
        row2 = QHBoxLayout()
        self._lbl_base = QLabel("地址")
        row2.addWidget(self._lbl_base)
        self.base_edit = QLineEdit()
        self.base_edit.setPlaceholderText("Ollama: http://127.0.0.1:11434")
        row2.addWidget(self.base_edit, 1)
        sl.addLayout(row2)
        row3 = QHBoxLayout()
        self._lbl_key = QLabel("API Key")
        row3.addWidget(self._lbl_key)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("仅云端 OpenAI 兼容接口需要；本地 Ollama 留空")
        row3.addWidget(self.key_edit, 1)
        sl.addLayout(row3)
        row4 = QHBoxLayout()
        self.test_btn = QPushButton("测试连接")
        self.test_btn.clicked.connect(self._test_conn)
        self.save_btn = QPushButton("保存")
        self.save_btn.clicked.connect(self._save_settings)
        row4.addWidget(self.test_btn)
        row4.addWidget(self.save_btn)
        row4.addStretch()
        self.conn_msg = QLabel("")
        self.conn_msg.setStyleSheet(f"color:{TEXT_SECONDARY};font-size:11px;")
        row4.addWidget(self.conn_msg, 1)
        sl.addLayout(row4)

        # 内置离线小模型（llama.cpp）管理区
        self.local_box = QFrame()
        self.local_box.setVisible(False)
        self.local_box.setStyleSheet(f"""
            QFrame {{ background: rgba(0,0,0,0.10); border:1px solid {glass_btn_border()};
                      border-radius:10px; }}
        """)
        ll = QVBoxLayout(self.local_box)
        ll.setContentsMargins(10, 8, 10, 8)
        ll.setSpacing(6)
        lr1 = QHBoxLayout()
        lr1.addWidget(QLabel("内置模型"))
        self.local_model_combo = QComboBox()
        for _k, _info in AI_LOCAL_MODELS.items():
            self.local_model_combo.addItem(_info["label"], _k)
        lr1.addWidget(self.local_model_combo, 1)
        ll.addLayout(lr1)
        lr2 = QHBoxLayout()
        self.dl_btn = QPushButton("⬇  下载模型")
        self.dl_cancel_btn = QPushButton("■  停止")
        self.dl_cancel_btn.setEnabled(False)
        self.open_dir_btn = QPushButton("模型目录")
        self.import_btn = QPushButton("导入 GGUF")
        for _b in (self.dl_btn, self.dl_cancel_btn, self.open_dir_btn, self.import_btn):
            _b.setFixedHeight(28)
            lr2.addWidget(_b)
        lr2.addStretch()
        ll.addLayout(lr2)
        self.dl_progress = QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_progress.setFixedHeight(16)
        ll.addWidget(self.dl_progress)
        self.dl_msg = QLabel("尚未下载。下载后可完全离线对话，无需安装 Ollama。")
        self.dl_msg.setWordWrap(True)
        self.dl_msg.setStyleSheet(f"color:{TEXT_SECONDARY};font-size:11px;")
        ll.addWidget(self.dl_msg)
        self.dl_btn.clicked.connect(self._start_model_download)
        self.dl_cancel_btn.clicked.connect(self._cancel_model_download)
        self.open_dir_btn.clicked.connect(self._open_models_dir)
        self.import_btn.clicked.connect(self._import_gguf)
        self.local_model_combo.currentIndexChanged.connect(self._refresh_local_status)
        sl.addWidget(self.local_box)

        hint = QLabel(
            "引擎说明：\n"
            "• local：内置小模型（llama.cpp），首次下载后离线可用，无需 Ollama。\n"
            "• ollama：本机 Ollama 模型（qwen2.5:1.5b 等），需先 ollama pull。\n"
            "• openai：兼容云端接口，填 Key 即可，无需自建服务器。\n"
            "• offline：不调用大模型，仅用找模组/崩溃诊断/打开页面等内置工具。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{TEXT_SECONDARY};font-size:11px;line-height:1.6;")
        sl.addWidget(hint)
        root.addWidget(self.settings_box)

        self.chat_view = QTextBrowser()
        self.chat_view.setOpenExternalLinks(True)
        self.chat_view.setStyleSheet(f"""
            QTextBrowser {{
                background:{input_surface_bg()}; color:{TEXT_PRIMARY};
                border:1px solid {glass_btn_border()};
                border-radius:14px; padding:12px; font-size:13px;
            }}
        """)
        root.addWidget(self.chat_view, 1)

        chips = QHBoxLayout()
        for text in ("帮我找优化帧率的模组", "游戏崩溃了怎么办", "打开下载中心", "你能做什么"):
            b = QPushButton(text)
            b.setFixedHeight(28)
            apply_btn(b, "ghost", radius=14, padding="0 14px", font_size=12)
            b.clicked.connect(lambda _=False, t=text: self._send_text(t))
            chips.addWidget(b)
        chips.addStretch()
        root.addLayout(chips)

        input_row = QHBoxLayout()
        self.input_edit = QPlainTextEdit()
        self.input_edit.setFixedHeight(58)
        self.input_edit.setPlaceholderText("输入问题，回车发送，Shift+回车换行")
        self.input_edit.installEventFilter(self)
        self.input_edit.setStyleSheet(f"""
            QPlainTextEdit {{
                background:{input_surface_bg()}; color:{TEXT_PRIMARY};
                border:1px solid {glass_btn_border()}; border-radius:14px;
                padding:10px 12px; selection-background-color:{PRIMARY_COLOR};
                selection-color:#FFFFFF;
            }}
            QPlainTextEdit:focus {{ border:1px solid {PRIMARY_COLOR}; }}
        """)
        input_row.addWidget(self.input_edit, 1)
        self.send_btn = QPushButton("发送  →")
        self.send_btn.setFixedSize(76, 58)
        apply_btn(self.send_btn, "ai", radius=14, padding="0 16px", font_size=13, bold=True)
        self.send_btn.clicked.connect(self._on_send_clicked)
        input_row.addWidget(self.send_btn)
        root.addLayout(input_row)

        # 多彩语义按钮：发送=AI紫、下载=绿、停止=红、测试=青、保存=蓝、目录/导入=幽灵
        apply_btn(self.send_btn, "ai", radius=10, padding="0 12px", font_size=13)
        apply_btn(self.test_btn, "info", radius=8, padding="0 14px", font_size=12)
        apply_btn(self.save_btn, "primary", radius=8, padding="0 14px", font_size=12)
        apply_btn(self.dl_btn, "success", radius=8, padding="0 14px", font_size=12)
        apply_btn(self.dl_cancel_btn, "danger", radius=8, padding="0 14px", font_size=12)
        apply_btn(self.open_dir_btn, "ghost", radius=8, padding="0 14px", font_size=12)
        apply_btn(self.import_btn, "ghost", radius=8, padding="0 14px", font_size=12)
        apply_btn(self.settings_btn, "info", soft=True, radius=14, padding="0 14px", font_size=12)

    def eventFilter(self, obj, event):
        if obj is self.input_edit and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
                self._on_send_clicked()
                return True
        return super().eventFilter(obj, event)

    def _close_panel(self):
        """独立窗口模式下关闭；内嵌模式关闭按钮已隐藏，这里仅作兜底。"""
        try:
            win = self.window()
            if win is not self and win.isWindow():
                win.close()
            else:
                self.hide()
        except Exception:
            pass

    def _toggle_settings(self):
        self.settings_box.setVisible(not self.settings_box.isVisible())

    def _load_settings(self):
        prov = str(CONFIG.get("ai_provider", "ollama"))
        idx = self.provider_combo.findText(prov)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self.model_combo.setCurrentText(str(CONFIG.get("ai_model", "qwen2.5:1.5b")))
        self.base_edit.setText(str(CONFIG.get("ai_base_url", "http://127.0.0.1:11434")))
        self.key_edit.setText(str(CONFIG.get("ai_api_key", "")))
        local_key = str(CONFIG.get("ai_local_model", "qwen2.5-0.5b"))
        li = self.local_model_combo.findData(local_key)
        if li >= 0:
            self.local_model_combo.setCurrentIndex(li)
        try:
            self.provider_combo.currentIndexChanged.disconnect(self._update_status)
        except Exception:
            pass
        self.provider_combo.currentIndexChanged.connect(self._update_status)
        self._update_status()

    def _save_settings(self):
        prov = self.provider_combo.currentText()
        CONFIG["ai_provider"] = prov
        if prov == "local":
            key = self.local_model_combo.currentData() or "qwen2.5-0.5b"
            CONFIG["ai_local_model"] = key
            CONFIG["ai_model"] = key
        else:
            CONFIG["ai_model"] = self.model_combo.currentText().strip()
        CONFIG["ai_base_url"] = self.base_edit.text().strip()
        CONFIG["ai_api_key"] = self.key_edit.text().strip()
        save_config()
        self._update_status()
        self.conn_msg.setText("已保存。")

    def _current_local_key(self):
        return self.local_model_combo.currentData() or "qwen2.5-0.5b"

    def _refresh_local_status(self):
        if not hasattr(self, "dl_msg"):
            return
        key = self._current_local_key()
        path = ai_model_path(key)
        engine_ok = ai_local_engine_available()
        custom = str(CONFIG.get("ai_local_custom_path") or "")
        if not engine_ok:
            self.dl_btn.setEnabled(False)
            self.dl_msg.setText(
                "本地推理引擎未安装。源码运行可执行：pip install llama-cpp-python；"
                "打包版应已内置，若仍提示请重新下载最新 EXE。")
            return
        self.dl_btn.setEnabled(True)
        if path and Path(path).exists():
            size_mb = path.stat().st_size / 1048576
            is_custom = bool(custom) and Path(custom).exists() and Path(custom) == path
            tag = "导入的模型" if is_custom else "已下载"
            self.dl_btn.setText("重新下载")
            self.dl_msg.setText(f"{tag}：{path.name}（约 {size_mb:.0f}MB），可直接发送消息离线对话。")
        else:
            self.dl_btn.setText("下载模型")
            info = AI_LOCAL_MODELS.get(key, {})
            self.dl_msg.setText(
                f"尚未下载 {info.get('label', key)}（约 {info.get('size_mb', '?')}MB）。"
                "点击“下载模型”，支持断点续传；也可点“导入 GGUF”使用本地模型文件。")

    def _start_model_download(self):
        key = self._current_local_key()
        info = AI_LOCAL_MODELS.get(key)
        if not info:
            return
        # 主动下载标准模型时，清除“自定义导入”优先项，避免下载后仍用旧文件
        CONFIG.pop("ai_local_custom_path", None)
        save_config()
        dest = ai_models_dir() / info["file"]
        self.dl_btn.setEnabled(False)
        self.dl_cancel_btn.setEnabled(True)
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setValue(0)
        self.dl_msg.setText("开始下载…")
        self.model_dl = _AIModelDownloader(key, dest)
        self.model_dl.progress.connect(self._on_model_progress)
        self.model_dl.finished.connect(self._on_model_finished)
        self.model_dl.start()

    def _cancel_model_download(self):
        if self.model_dl and self.model_dl.isRunning():
            self.model_dl.cancel()
            self.dl_msg.setText("正在停止并保留断点，再次下载可续传…")

    def _on_model_progress(self, pct, txt):
        if pct >= 0:
            self.dl_progress.setValue(pct)
        self.dl_msg.setText(f"下载中 {txt}")

    def _on_model_finished(self, ok, msg):
        self.dl_btn.setEnabled(True)
        self.dl_cancel_btn.setEnabled(False)
        self.dl_msg.setText(msg)
        if ok:
            self.dl_progress.setValue(100)
        self._refresh_local_status()

    def _open_models_dir(self):
        d = str(ai_models_dir())
        try:
            if sys.platform == "win32":
                os.startfile(d)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", d])
            else:
                subprocess.Popen(["xdg-open", d])
        except Exception as e:
            self.dl_msg.setText(f"无法打开模型目录：{e}")

    def _import_gguf(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 GGUF 模型文件", "", "GGUF 模型 (*.gguf)")
        if not path:
            return
        try:
            import shutil
            dst = ai_models_dir() / Path(path).name
            if Path(path).resolve() != dst.resolve():
                shutil.copy2(path, dst)
            CONFIG["ai_local_custom_path"] = str(dst)
            save_config()
            self._refresh_local_status()
            self.dl_msg.setText(f"已导入模型：{dst.name}")
        except Exception as e:
            self.dl_msg.setText(f"导入失败：{friendly_error(e, '复制模型文件失败')}")

    def _update_status(self):
        prov = self.provider_combo.currentText()
        # 内置 llama.cpp 模型不需要 Ollama 模型名/地址/Key，隐藏对应行避免混淆
        is_local = prov == "local"
        for _w in (getattr(self, "_lbl_model", None), self.model_combo,
                   getattr(self, "_lbl_base", None), self.base_edit,
                   getattr(self, "_lbl_key", None), self.key_edit):
            if _w is not None:
                _w.setVisible(not is_local)
        if prov == "offline":
            self.local_box.setVisible(False)
            self.status_dot.setStyleSheet("color:#8A8F98;")
            self.status_text.setText("离线规则模式")
        elif prov == "openai":
            self.local_box.setVisible(False)
            self.status_dot.setStyleSheet("color:#E0A33E;")
            self.status_text.setText("云端 API（需 Key）")
        elif prov == "local":
            self.local_box.setVisible(True)
            self._refresh_local_status()
            if ai_local_engine_available():
                key = self._current_local_key()
                path = ai_model_path(key)
                if path and Path(path).exists():
                    self.status_dot.setStyleSheet("color:#34D399;")
                    self.status_text.setText("内置模型就绪（离线）")
                else:
                    self.status_dot.setStyleSheet("color:#E0A33E;")
                    self.status_text.setText("内置模型未下载")
            else:
                self.status_dot.setStyleSheet("color:#E06C6C;")
                self.status_text.setText("推理引擎未安装")
        else:
            self.local_box.setVisible(False)
            self.status_dot.setStyleSheet("color:#8A8F98;")
            self.status_text.setText("Ollama 本地模型（发送时连接）")

    def _test_conn(self):
        self._save_settings()
        self.test_btn.setEnabled(False)
        self.conn_msg.setText("正在连接…")
        self.conn_test = _AIConnTest(
            self.provider_combo.currentText(),
            self.base_edit.text().strip(),
            self.key_edit.text().strip())
        self.conn_test.ok.connect(lambda m: (self.conn_msg.setText(m),
                                             self.test_btn.setEnabled(True)))
        self.conn_test.fail.connect(lambda m: (self.conn_msg.setText(m),
                                              self.test_btn.setEnabled(True)))
        self.conn_test.start()

    def _bubble_html(self, role, text):
        import html as _html
        body = _html.escape(text or "").replace("\n", "<br>")
        if role == "user":
            return (f'<div style="text-align:right;margin:6px 0;">'
                    f'<span style="background:{PRIMARY_COLOR};'
                    f'border-radius:10px;padding:7px 11px;display:inline-block;'
                    f'max-width:82%;text-align:left;">'
                    f'<font color="#ffffff">{body}</font></span></div>')
        return (f'<div style="text-align:left;margin:6px 0;">'
                f'<span style="background:rgba(128,128,128,0.20);'
                f'border-radius:10px;padding:7px 11px;display:inline-block;'
                f'max-width:88%;text-align:left;">'
                f'<font color="{TEXT_PRIMARY}">{body}</font></span></div>')

    def _render(self):
        """全量重绘（发送/完成/出错时调用，不在流式过程中逐 token 调用）。"""
        self._stream_head_cache = None
        self.chat_view.setHtml("".join(self._bubble_html(r, t) for r, t in self.messages))
        self.chat_view.verticalScrollBar().setValue(
            self.chat_view.verticalScrollBar().maximum())

    def _render_stream(self):
        """流式重绘：只重建最后一条 AI 气泡，且合并到 ~15fps。

        旧实现每收到一个 token 就 _render() 一次——整段对话重新转义、
        拼 HTML、setHtml 全量重排。2000 字的回答有上千个 token，
        等于上千次全量重排，界面会明显卡顿且越聊越卡。
        这里用 QTimer 做节流：token 只累加字符串，真正重绘最多 15 次/秒。
        """
        if getattr(self, "_stream_timer", None) is None:
            self._stream_timer = QTimer(self)
            self._stream_timer.setSingleShot(True)
            self._stream_timer.setInterval(66)   # ≈15fps
            self._stream_timer.timeout.connect(self._flush_stream)
        if not self._stream_timer.isActive():
            self._stream_timer.start()

    def _flush_stream(self):
        try:
            if not self.messages:
                return
            # 历史气泡的 HTML 不会变，缓存拼接结果，避免每个节流周期都重新转义全文
            n = len(self.messages) - 1
            cache = getattr(self, "_stream_head_cache", None)
            if cache is None or cache[0] != n:
                head = "".join(self._bubble_html(r, t) for r, t in self.messages[:n])
                cache = (n, head)
                self._stream_head_cache = cache
            role, text = self.messages[-1]
            self.chat_view.setHtml(cache[1] + self._bubble_html(role, text))
            self.chat_view.verticalScrollBar().setValue(
                self.chat_view.verticalScrollBar().maximum())
        except RuntimeError:
            pass

    def _send_text(self, text):
        self.input_edit.setPlainText(text)
        self._on_send_clicked()

    def _on_send_clicked(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.send_btn.setText("停止")
            return
        text = self.input_edit.toPlainText().strip()
        if not text:
            return
        self.input_edit.clear()
        self.messages.append(("user", text))
        self.messages.append(("ai", ""))
        self._stream_buf = ""
        self._stream_parts = []
        self._stream_head_cache = None
        self._render()
        self.send_btn.setText("停止")

        _prov = self.provider_combo.currentText()
        _model = (self._current_local_key() if _prov == "local"
                  else self.model_combo.currentText().strip())
        self.worker = AIWorker(
            text, self.messages[:-2], self.mc_dir, self.mc_version, self.loader,
            provider=_prov, model=_model,
            base_url=self.base_edit.text().strip(),
            api_key=self.key_edit.text().strip())
        self.worker.chunk.connect(self._on_chunk)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_chunk(self, piece):
        # 用 list 累积再 join：长回答下 self._stream_buf += piece 是 O(n²)
        # （每来一个 token 都要重新分配整段字符串），几千 token 时会明显拖慢。
        if not hasattr(self, "_stream_parts"):
            self._stream_parts = []
        self._stream_parts.append(piece)
        if self.messages:
            self.messages[-1] = ("ai", "".join(self._stream_parts))
        # 走节流重绘：逐 token 全量 setHtml 会让长回答明显卡顿
        self._render_stream()

    def _stop_stream_timer(self):
        t = getattr(self, "_stream_timer", None)
        if t is not None:
            try:
                t.stop()
            except RuntimeError:
                pass

    def _on_done(self, full, action):
        self._stop_stream_timer()
        self.send_btn.setText("发送")
        streamed = "".join(getattr(self, "_stream_parts", []))
        if self.messages and not self.messages[-1][1]:
            self.messages[-1] = ("ai", full)
        elif full and streamed.strip() and full.strip() != streamed.strip():
            # 流式已显示，避免重复；若模型最终给了更完整文本则替换
            self.messages[-1] = ("ai", full)
        self._render()
        if action and self.action_cb:
            try:
                self.action_cb(action)
            except Exception:
                pass

    def _on_failed(self, msg):
        self._stop_stream_timer()
        self.send_btn.setText("发送")
        if self.messages:
            self.messages[-1] = ("ai", f"出错了：{msg}")
        self._render()

    def closeEvent(self, event):
        try:
            if self.worker and self.worker.isRunning():
                self.worker.stop()
                self.worker.wait(800)
        except Exception:
            pass
        try:
            if self.model_dl and self.model_dl.isRunning():
                self.model_dl.cancel()
                self.model_dl.wait(1500)
        except Exception:
            pass
        super().closeEvent(event)


class PCLDownloader(QMainWindow):
    def __init__(self):
        super().__init__()
        # 兜底：确保全局主题色在构建任何控件前已按 CONFIG 初始化
        # （main() 也会先调用一次；此处幂等，避免直接实例化窗口时配色未生效）
        apply_theme()
        # 目录优先级：用户设置 > 自动检测
        saved_dir = (CONFIG.get("minecraft_dir") or "").strip()
        if saved_dir and Path(saved_dir).exists():
            self.minecraft_dir = self._normalize_mc_root(saved_dir)
            if str(self.minecraft_dir) != saved_dir:
                CONFIG["minecraft_dir"] = self.minecraft_dir
                save_config()
        else:
            self.minecraft_dir = self._detect_minecraft_dir()
        self.current_page = "启动"
        self.search_thread = None
        self.icon_threads = []
        self._detail_icon_threads = []
        self._dep_threads = []
        self.download_thread = None
        self.resolve_thread = None
        self._preload_thread = None
        self._preload_child_threads = []
        self.mc_version_thread = None
        self.mc_dl_thread = None
        self._all_mc_versions = []
        self._detail_versions = []
        self._current_detail_version = None
        self.download_progress_bar = None
        self.download_status_label = None
        self._retired_threads = []   # 已停用但需保留引用的线程（避免 GC 在线程收尾前销毁对象）
        self._mc_loading = False     # 游戏版本页是否处于加载态
        self._search_loading = False # 资源页是否处于加载态
        self._search_key = None      # 最后一次搜索参数 (page, query, mcv, loader)
        self._mc_render_list = []    # 分页渲染的版本列表
        self._mc_shown = 0
        self._closing = False        # 窗口是否正在关闭（后台回调据此不再触碰 UI）
        self._search_seq = 0         # 搜索请求代次（丢弃过期回包）
        self._detail_seq = 0         # 详情请求代次
        self._mc_seq = 0             # MC 版本列表请求代次
        self._inflight_key = None    # 已在飞行中的搜索参数（用于去重）
        self._page_inflight = {}     # 页面 -> 该页在飞请求 {key, seq, thread}
        self._fx_timer = None        # 切页动画兜底定时器
        self._keep_http_session = False
        self.ms_login_thread = None  # 微软登录后台线程
        self.launch_thread = None     # 游戏启动线程
        self.java_setup_thread = None  # 缺失 Java 自动下载线程
        self._pending_launch_vid = ""
        self.update_check_thread = None
        self.update_download_thread = None
        self._update_info = None
        self._pending_update_sha256 = ""
        self._pending_update_version = ""
        self._ms_dialog = None       # 登录弹窗引用，避免被 GC
        self._download_dialog = None # HMCL 风格下载管理弹窗（延迟创建，保活引用）
        self._dep_dialog = None      # 前置资源弹窗引用，避免被 GC

        self._init_ui()
        # 显式渲染默认页（启动器主页），避免首屏残留上一类目的下载内容与导航高亮错配
        self._switch_page(self.current_page)
        self._load_versions()
        self._start_preload()        # 启动即后台预加载：MC 版本清单 + 各分类热门

    def _normalize_mc_root(self, p):
        """把历史上误存的 versions 子目录等路径归一到 .minecraft 根目录。

        启动/下载/存档统一按根目录布局解析：根下含 versions/ libraries/ assets/。
        """
        p = Path(p)
        def _is_root(d):
            return (d / "versions").is_dir() and (
                (d / "libraries").is_dir() or (d / "assets").is_dir())
        # 存成了根下的 versions 目录（优先判定，避免其内部自带的 libraries 干扰）
        if p.name == "versions" and _is_root(p.parent):
            return str(p.parent)
        if _is_root(p):
            return str(p)
        # 存成了某个实例目录，向上找含 versions 的根
        cur = p
        for _ in range(4):
            cur = cur.parent
            if str(cur) == cur.anchor:
                break
            if _is_root(cur):
                return str(cur)
        return str(p)

    def _detect_minecraft_dir(self):
        """自动检测 .minecraft 目录：优先已存在的目录；都没有时选一个可写的默认目录。
        没装官方启动器的干净环境下，也能保证下载落到可写路径。"""
        exe_dir = Path(sys.executable).parent if getattr(sys, 'frozen', False) else Path(__file__).parent
        # 各平台官方 Minecraft 数据目录
        if IS_WIN:
            official = Path.home() / "AppData" / "Roaming" / ".minecraft"
        elif IS_MAC:
            official = Path.home() / "Library" / "Application Support" / "minecraft"
        else:
            official = Path.home() / ".minecraft"
        candidates = [
            exe_dir / ".minecraft",
            Path.cwd() / ".minecraft",
            official,
            Path.home() / ".minecraft",
        ]
        for c in candidates:
            if c.exists() and (c / "versions").exists():
                return str(c)
        # 选一个可写目录：优先程序目录，不可写（如装在受保护目录）则退回官方目录 / 主目录
        for c in (exe_dir / ".minecraft", official, Path.home() / ".minecraft"):
            try:
                c.mkdir(parents=True, exist_ok=True)
                probe = c / ".write_test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
                return str(c)
            except Exception:
                continue
        return str(candidates[0])

    def _init_ui(self):
        self.setWindowTitle(APP_NAME)
        app_icon, _ = _app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.resize(1280, 800)
        self.setMinimumSize(1020, 640)
        self._normal_geometry = None
        self._mask_path = None

        # 中心部件（支持自定义背景图）
        central = _BgWidget()
        self.setCentralWidget(central)
        self._bg_widget = central
        # 未显式设置颜色的 QLabel 跟随主题文字色（深色主题下不会出现黑字看不清）
        self.setStyleSheet(f"""
            QLabel {{ color: {TEXT_PRIMARY}; }}
            QPushButton {{ outline: none; }}
            QComboBox {{ min-height: 30px; }}
            QLineEdit {{ min-height: 30px; }}
            QLineEdit {{
                border: 1px solid {BORDER_COLOR}; border-radius: 8px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; padding: 0 10px;
            }}
            QLineEdit:hover {{ border: 1px solid {PRIMARY_HOVER}; }}
            QLineEdit:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
            QComboBox {{
                border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_SM}px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; padding-left: 10px;
                min-height: 30px;
            }}
            QComboBox:hover {{ border: 1px solid {PRIMARY_HOVER}; }}
            QComboBox:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
            QComboBox::drop-down {{ border: none; width: 24px; }}
            QComboBox::down-arrow {{
                image: none; width: 0; height: 0;
                border-left: 4px solid transparent; border-right: 4px solid transparent;
                border-top: 5px solid {PRIMARY_COLOR}; margin-right: 8px;
            }}
            QComboBox QAbstractItemView {{
                background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                border: 1px solid rgba(0,120,215,0.55);
                border-radius: 12px; padding: 6px; outline: 0;
                selection-background-color: transparent; selection-color: #FFFFFF;
            }}
            QCheckBox {{ spacing: 8px; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 18px; height: 18px; border-radius: 5px;
                border: 1px solid {BORDER_COLOR}; background: {card_surface_bg()};
            }}
            QCheckBox::indicator:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
            QCheckBox::indicator:checked {{
                background: {PRIMARY_COLOR}; border: 1px solid {PRIMARY_COLOR};
            }}
            QToolTip {{ background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                border: 1px solid rgba(0,120,215,0.55);
                border-radius: 10px; padding: 7px 11px; font-size: 12px; }}
        """)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 标题栏（悬浮玻璃条：外层 holder 提供四周留白）
        self._title_holder = QWidget()
        self._title_holder.setObjectName("titleHolder")
        title_holder_layout = QVBoxLayout(self._title_holder)
        title_holder_layout.setContentsMargins(14, 12, 14, 8)
        title_holder_layout.setSpacing(0)
        title_bar = self._create_title_bar()
        self._title_bar = title_bar
        title_holder_layout.addWidget(title_bar)
        main_layout.addWidget(self._title_holder)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # 左侧导航
        nav = self._create_nav()
        self._nav = nav
        body.addWidget(nav)

        # 右侧内容
        content = self._create_content()
        body.addLayout(content, 1)

        main_layout.addLayout(body, 1)

        # 底部状态栏
        status_bar = self._create_status_bar()
        main_layout.addWidget(status_bar)

        # 居中显示
        self._sync_toolbar(self.current_page)
        self._refresh_panel_style()
        self._center_window()
        self._set_titlebar_floating(True)
        QTimer.singleShot(0, self._apply_window_mask)

        # 全局命令面板快捷键
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self._open_command_palette)
        QShortcut(QKeySequence("Ctrl+Shift+P"), self, activated=self._open_command_palette)

    def _create_title_bar(self):
        bar = _TechTitleBar()
        bar.setFixedHeight(54)
        bar.setObjectName("titleBar")
        # 柔和投影，强化悬浮玻璃条的层次（贴边最大化时关闭）
        shadow = QGraphicsDropShadowEffect(bar)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 90 if _is_dark_theme() else 38))
        bar.setGraphicsEffect(shadow)
        bar._shadow = shadow
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(18, 0, 14, 0)
        layout.setSpacing(10)

        # Logo：优先使用随程序打包的 SUCL 图标，缺失时回退为内置矢量图标
        logo = QLabel("◆")
        logo.setStyleSheet(f"color: {PRIMARY_COLOR}; font-size: 18px;")
        logo_icon, _ = _app_icon()
        if not logo_icon.isNull():
            logo_pm = logo_icon.pixmap(QSize(26, 26))
            logo.setPixmap(logo_pm.scaled(26, 26, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout.addWidget(logo)

        title = QLabel(APP_NAME)
        title.setStyleSheet(
            f"color: {TEXT_PRIMARY}; font-size: 15px; font-weight: 700; font-family: {FONT_UI};")
        layout.addWidget(title)

        # 版本号用等宽字体 + 主题色，像仪表盘上的读数
        ver = QLabel(f"v{APP_VERSION}")
        ver.setStyleSheet(
            f"color: {PRIMARY_COLOR}; font-size: 12px; font-family: {FONT_MONO};"
            f" padding: 2px 9px; border: 1px solid {PRIMARY_COLOR}; border-radius: {RADIUS_SM}px;")
        layout.addWidget(ver)

        layout.addStretch()

        # 命令面板入口胶囊
        self._cmd_pill = _CommandPill()
        self._cmd_pill.clicked.connect(self._open_command_palette)
        layout.addWidget(self._cmd_pill)
        layout.addSpacing(6)

        def _title_button(text, tooltip):
            btn = QPushButton(text)
            btn.setFixedSize(40, 40)
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            btn.setAutoDefault(False)
            btn.setFlat(True)
            btn.setToolTip(tooltip)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setStyleSheet("QPushButton { border: none; background: transparent; }")
            return btn

        base_qss = (f"QPushButton {{ color: {TEXT_SECONDARY}; border: none; font-size: 15px;"
                    f" background: transparent; border-radius: 20px; }}")
        # 最小化
        min_btn = _title_button("—", "最小化")
        min_btn.setStyleSheet(base_qss +
            f" QPushButton:hover {{ background: {NAV_HOVER}; color: {TEXT_PRIMARY}; }}"
            f" QPushButton:pressed {{ background: {BORDER_COLOR}; }}")
        min_btn.clicked.connect(self.showMinimized)
        layout.addWidget(min_btn)

        # 最大化 / 还原
        self.max_btn = _title_button("□", "最大化 / 还原")
        self.max_btn.setStyleSheet(base_qss +
            f" QPushButton:hover {{ background: {NAV_HOVER}; color: {TEXT_PRIMARY}; }}"
            f" QPushButton:pressed {{ background: {BORDER_COLOR}; }}")
        self.max_btn.clicked.connect(self._toggle_maximize)
        layout.addWidget(self.max_btn)

        # 关闭
        close_btn = _title_button("✕", "关闭")
        close_btn.setStyleSheet(base_qss +
            " QPushButton:hover { background: #E81123; }"
            " QPushButton:pressed { background: #C50F1F; }")
        close_btn.clicked.connect(self.close)
        layout.addWidget(close_btn)

        # 拖拽窗口；双击标题栏最大化/还原
        self._drag_pos = None
        def mouse_press(event):
            if event.button() == Qt.LeftButton:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        def mouse_move(event):
            if self.isMaximized():
                return
            if self._drag_pos and event.buttons() & Qt.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
        def mouse_release(event):
            self._drag_pos = None
        def mouse_doubleclick(event):
            if event.button() == Qt.LeftButton:
                self._toggle_maximize()
        bar.mousePressEvent = mouse_press
        bar.mouseMoveEvent = mouse_move
        bar.mouseReleaseEvent = mouse_release
        bar.mouseDoubleClickEvent = mouse_doubleclick

        return bar

    def _set_titlebar_floating(self, floating):
        """非最大化：标题栏为四周留白的悬浮圆角玻璃条；最大化：贴边直角。"""
        floating = bool(floating)
        if getattr(self, "_title_floating", None) == floating:
            return
        self._title_floating = floating
        holder = getattr(self, "_title_holder", None)
        if holder is not None:
            margins = (16, 14, 16, 10) if floating else (0, 0, 0, 0)
            holder.layout().setContentsMargins(*margins)
        bar = getattr(self, "_title_bar", None)
        if bar is not None:
            bar.set_floating(floating)
            eff = getattr(bar, "_shadow", None)
            if eff is not None:
                eff.setEnabled(floating)

    def _toggle_maximize(self):
        if self.isMaximized():
            if self._normal_geometry is not None:
                self.setGeometry(self._normal_geometry)
            self.showNormal()
            self.max_btn.setText("□")
        else:
            self._normal_geometry = self.geometry()
            self.showMaximized()
            self.max_btn.setText("❐")
        self._apply_window_mask()
        self._set_titlebar_floating(not self.isMaximized())

    def _round_rect_path(self, rect):
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), WINDOW_RADIUS, WINDOW_RADIUS)
        return path

    def _apply_window_mask(self):
        """把窗口裁剪成圆角；最大化时不裁剪，避免压住任务栏与屏幕边缘。"""
        try:
            if self.isMaximized():
                self.setMask(QRegion())
                return
            path = self._round_rect_path(self.rect())
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
            self._mask_path = path
        except Exception:
            pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_window_mask()
        self._set_titlebar_floating(not self.isMaximized())
        # 首次布局/显示前胶囊几何可能为 0，窗口尺寸变化时补一次无动画定位
        if not getattr(self, "_nav_pill_ready", True):
            self._move_nav_pill(self.current_page, animate=False)

    def _refresh_panel_style(self):
        """背景开关/主题变化后，重刷导航、工具栏、状态栏与内容层底色，让背景图透出。"""
        nav_bg = nav_surface_bg()
        tb_bg = soft_surface_bg()
        ct_bg = container_bg()
        try:
            if getattr(self, "_nav", None) is not None:
                self._nav.setStyleSheet(
                    f"background: {nav_bg}; border-right: 1px solid {BORDER_COLOR};")
            if getattr(self, "_nav_pill", None) is not None:
                self._nav_pill.setStyleSheet(nav_pill_qss())
            if getattr(self, "toolbar", None) is not None:
                self.toolbar.setStyleSheet(
                    f"background: {tb_bg}; border-bottom: 1px solid {BORDER_COLOR};")
            if getattr(self, "_status_bar", None) is not None:
                self._status_bar.setStyleSheet(
                    f"background: {tb_bg}; border-top: 1px solid {BORDER_COLOR};")
            if getattr(self, "scroll_area", None) is not None:
                self.scroll_area.setStyleSheet(
                    f"QScrollArea {{ border: none; background: {ct_bg}; }} "
                    f"QScrollArea > QWidget > QWidget {{ background: transparent; }}")
            if getattr(self, "_fx_host", None) is not None:
                self._fx_host.setStyleSheet("background: transparent;")
            if getattr(self, "results_container", None) is not None:
                self.results_container.setStyleSheet("background: transparent;")
            # 已存在的卡片按新背景/主题重刷底色
            host = getattr(self, "results_container", None)
            if host is not None:
                on = _bg_on(); dark = _is_dark_theme()
                for fr in host.findChildren(QFrame):
                    if fr.objectName() == "resourceCard":
                        fr.setStyleSheet(
                            f"QFrame#resourceCard {{ background: {card_surface_bg()}; "
                            f"border-radius: 14px; border: 1px solid {BORDER_COLOR}; }} "
                            f"QFrame#resourceCard:hover {{ border: 1px solid {PRIMARY_HOVER}; "
                            f"background: {NAV_SELECTED}; }}")
                    elif fr.objectName() == "settingsCard":
                        cb = card_surface_bg() if on else \
                            "qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #FFFFFF,stop:1 #F6FAFF)"
                        bd = BORDER_COLOR if dark else "#DCE9F5"
                        fr.setStyleSheet(
                            f"QFrame#settingsCard {{ background: {cb}; "
                            f"border: 1px solid {bd}; border-radius: 14px; }}")
        except Exception:
            pass

    def _create_nav(self):
        nav = QFrame()
        nav.setFixedWidth(196)
        nav.setStyleSheet(f"background: {nav_surface_bg()}; border-right: 1px solid {BORDER_COLOR};")
        outer = QVBoxLayout(nav)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 导航项增多后允许滚动，避免小屏被裁切
        scroll = QScrollArea(nav)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;}"
            "QScrollBar:vertical{background:transparent;width:6px;margin:0;}"
            "QScrollBar::handle:vertical{background:rgba(130,140,155,90);border-radius:3px;min-height:24px;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}"
        )
        content = QWidget()
        content.setObjectName("navContent")
        content.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 12, 10, 8)
        layout.setSpacing(3)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        self._nav_content = content

        self.nav_buttons = {}
        self.nav_groups = {}
        self._nav_collapsed = {}

        # 滑动选中胶囊：先于按钮创建，保证位于按钮下层（按钮文字/涟漪在上）。
        # 不加入布局，由 _move_nav_pill 按目标按钮几何绝对定位并做位移动画。
        self._nav_pill = QFrame(content)
        self._nav_pill.setObjectName("navPill")
        self._nav_pill.setStyleSheet(nav_pill_qss())
        self._nav_pill.hide()
        self._nav_pill_anim = None
        self._nav_pill_ready = False

        # 悬停/按下的半透明主色底（玻璃感），所有状态左内边距固定，
        # 避免旧版 hover 时 padding 变化导致文字左右抖动。
        hover_bg = _rgba_hex(PRIMARY_COLOR, 26)
        press_bg = _rgba_hex(PRIMARY_COLOR, 42)

        def make_nav_btn(key, text, indent, accent=False):
            btn = RippleButton(text)
            btn.setFixedHeight(38)
            btn.setCursor(QCursor(Qt.PointingHandCursor))
            btn.setCheckable(True)
            pad = 18 if indent else 12
            ic_normal, ic_active = mc_nav_icon_pair(key)
            btn.setIcon(ic_normal)
            btn.setIconSize(QSize(18, 18))
            btn.toggled.connect(
                lambda checked, b=btn, n=ic_normal, a=ic_active: b.setIcon(a if checked else n)
            )
            idle_color = PRIMARY_COLOR if accent else TEXT_PRIMARY
            weight = "700" if accent else "400"
            btn.setStyleSheet(f"""
                QPushButton {{
                    text-align: left;
                    padding-left: {pad}px;
                    border: none;
                    border-left: 3px solid transparent;
                    background: transparent;
                    color: {idle_color};
                    font-size: 13px;
                    font-family: {FONT_UI};
                    font-weight: {weight};
                    border-radius: {RADIUS_MD}px;
                    margin: 1px 0px;
                }}
                QPushButton:hover {{
                    background: {hover_bg};
                    color: {PRIMARY_COLOR};
                }}
                QPushButton:pressed {{
                    background: {press_bg};
                }}
                QPushButton:checked {{
                    background: transparent;
                    border-left: 3px solid transparent;
                    color: {PRIMARY_COLOR};
                    font-weight: 600;
                }}
                QPushButton:checked:hover {{
                    background: transparent;
                    color: {PRIMARY_COLOR};
                }}
            """)
            btn.clicked.connect(lambda _checked, k=key: self._switch_page(k))
            return btn

        # 分组：高频项独立；资源类、版本/存档/截图/备份等收进可折叠组，精简左栏。
        groups = [
            (None, [("启动", "启动器")]),
            ("资源", [
                ("游戏版本", "游戏版本"), ("MOD", "MOD"), ("光影", "光影"),
                ("材质包", "材质包"), ("整合包", "整合包"),
            ]),
            ("版本与存档", [
                ("版本管理", "版本管理"), ("存档", "存档管理"),
                ("备份", "实例备份"), ("截图", "截图管理"),
            ]),
            (None, [("下载", "下载中心")]),
            (None, [("AI", "AI 助手")]),
            (None, [("账号", "账号")]),
            (None, [("设置", "设置")]),
        ]
        for title, items in groups:
            if title is None:
                for key, text in items:
                    btn = make_nav_btn(key, text, False, accent=(key == "AI"))
                    layout.addWidget(btn)
                    self.nav_buttons[key] = btn
                continue

            # 分组标题：静态分区标签（不再可点击折叠），子项始终平铺展开
            header = QLabel(title)
            header.setStyleSheet(f"""
                QLabel {{
                    color: {TEXT_SECONDARY}; font-size: 11px; font-weight: 700;
                    padding: 13px 10px 4px; background: transparent;
                }}
            """)
            body = QWidget()
            body.setStyleSheet("background:transparent;")
            bl = QVBoxLayout(body)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(3)
            layout.addWidget(header)
            layout.addWidget(body)

            keys = [k for k, _ in items]
            self.nav_groups[title] = {"header": header, "body": body, "keys": keys}
            self._nav_collapsed[title] = False
            body.setVisible(True)

            for key, text in items:
                btn = make_nav_btn(key, text, True)
                bl.addWidget(btn)
                self.nav_buttons[key] = btn

        layout.addStretch()

        # 底部 PCL 兼容提示（固定在滚动区外）
        tip = QLabel("兼容 PCL2 目录")
        tip.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10px; padding: 8px;")
        tip.setAlignment(Qt.AlignCenter)
        outer.addWidget(tip)

        # 默认选中 启动器
        self.nav_buttons["启动"].setChecked(True)
        self.current_page = "启动"
        # 布局完成后再定位胶囊（首次无动画）；窗口首次显示时 showEvent 会兜底。
        QTimer.singleShot(0, lambda: self._move_nav_pill(self.current_page, animate=False))
        return nav

    def _set_group_arrow(self, header, title, expanded):
        # 分组已改为静态小标题，不再显示折叠箭头；保留方法以兼容旧调用
        try:
            if isinstance(header, QLabel):
                header.setText(title)
            else:
                header.setText(("▾  " if expanded else "▸  ") + title)
        except Exception:
            pass

    def _toggle_nav_group(self, title):
        # 平铺模式下不折叠；仅确保子项可见并重新定位选中胶囊
        g = self.nav_groups.get(title)
        if not g:
            return
        g["body"].setVisible(True)
        self._nav_collapsed[title] = False
        try:
            self._nav_content.layout().activate()
        except Exception:
            pass
        QTimer.singleShot(0, lambda: self._move_nav_pill(self.current_page, animate=False))

    def _expand_group_for(self, key):
        """平铺模式：分组始终展开，这里仅做可见性兜底。"""
        for title, g in self.nav_groups.items():
            if key in g["keys"]:
                g["body"].setVisible(True)
                self._nav_collapsed[title] = False

    def _move_nav_pill(self, key, animate=True):
        """把滑动选中胶囊移动到指定导航项；几何未就绪时只记录待定位项。"""
        pill = getattr(self, "_nav_pill", None)
        btn = self.nav_buttons.get(key) if hasattr(self, "nav_buttons") else None
        if pill is None or btn is None:
            return
        if btn.width() <= 2 or btn.height() <= 2:
            self._nav_pill_pending = key
            return
        # 所属分组折叠时按钮不可见：隐藏胶囊并挂起，展开后再定位
        if not btn.isVisible():
            self._nav_pill_pending = key
            try:
                pill.hide()
            except Exception:
                pass
            return
        # 分组内按钮的父级是组容器 body，而胶囊挂在 content 上，
        # 必须把按钮左上角映射到 content 坐标系，否则会少算组头高度。
        try:
            tl = btn.mapTo(self._nav_content, QPoint(0, 0))
            g = QRect(tl, btn.size())
        except Exception:
            g = btn.geometry()
        self._nav_pill_pending = None
        # 首次定位：直接落到目标，不做动画，避免从左上角飞入的突兀感
        if not getattr(self, "_nav_pill_ready", False) or not animate:
            if getattr(self, "_nav_pill_anim", None) is not None:
                try:
                    self._nav_pill_anim.stop()
                except Exception:
                    pass
            pill.setGeometry(g)
            pill.show()
            self._nav_pill_ready = True
            return
        if getattr(self, "_nav_pill_anim", None) is not None:
            try:
                self._nav_pill_anim.stop()
            except Exception:
                pass
        from PySide6.QtCore import QPropertyAnimation
        anim = QPropertyAnimation(pill, b"geometry", self)
        anim.setDuration(motion_duration(DUR_NORMAL))
        anim.setStartValue(pill.geometry())
        anim.setEndValue(g)
        # 与页面过渡同族缓动，导航与内容动效节奏一致；减少动效时压缩时长
        anim.setEasingCurve(easing_curve(EASE_PAGE))
        # 动画结束后释放，避免每次切页都在主窗口下累积一个 QPropertyAnimation 子对象
        anim.finished.connect(anim.deleteLater)
        anim.start()
        self._nav_pill_anim = anim

    def _create_content(self):
        container = QVBoxLayout()
        container.setContentsMargins(0, 0, 0, 0)
        container.setSpacing(0)

        # 顶部工具栏
        toolbar = QFrame()
        self.toolbar = toolbar
        toolbar.setStyleSheet(f"background: {soft_surface_bg()}; border-bottom: 1px solid {BORDER_COLOR};")
        toolbar.setFixedHeight(60)
        tb_layout = QHBoxLayout(toolbar)
        tb_layout.setContentsMargins(20, 14, 20, 14)
        tb_layout.setSpacing(10)

        combo_qss = f"""
            QComboBox {{
                border: 1px solid {BORDER_COLOR}; border-radius: 8px; padding: 2px 8px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; font-size: 12px;
            }}
            QComboBox:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
            QComboBox:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
            QComboBox::drop-down {{ border: none; width: 22px; }}
            QComboBox::down-arrow {{
                image: none; width: 0; height: 0;
                border-left: 4px solid transparent; border-right: 4px solid transparent;
                border-top: 5px solid {TEXT_SECONDARY}; margin-right: 7px;
            }}
            QComboBox QAbstractItemView {{
                background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                selection-background-color: {PRIMARY_COLOR}; selection-color: white;
                border: 1px solid {BORDER_COLOR}; border-radius: 6px; padding: 2px;
            }}
        """

        # 版本选择（版本隔离）
        self._version_label = QLabel("版本：")
        tb_layout.addWidget(self._version_label)
        self.version_combo = QComboBox()
        self.version_combo.setFixedHeight(30)
        self.version_combo.setFixedWidth(170)
        self.version_combo.setStyleSheet(combo_qss)
        tb_layout.addWidget(self.version_combo)

        # MC 版本筛选（动态同步官方最新）
        self._mcver_label = QLabel("MC 版本：")
        tb_layout.addWidget(self._mcver_label)
        self.mc_version_combo = QComboBox()
        self.mc_version_combo.setFixedHeight(30)
        self.mc_version_combo.setFixedWidth(130)
        self.mc_version_combo.setStyleSheet(combo_qss)
        self.mc_version_combo.addItem("全部", "")
        # 先立即用内置兜底填充（打开即可用），后台再刷新为官方最新
        for _v in FALLBACK_MC_VERSIONS:
            self.mc_version_combo.addItem(_v, _v)
        self._refresh_mc_version_filter()
        tb_layout.addWidget(self.mc_version_combo)

        # Mod加载器筛选（仅MOD页显示）
        self._loader_label = QLabel("加载器：")
        tb_layout.addWidget(self._loader_label)
        self.loader_combo = QComboBox()
        self.loader_combo.setFixedWidth(118)
        self.loader_combo.setStyleSheet(combo_qss)
        self.loader_combo.addItem("全部", "")
        self.loader_combo.addItem("Fabric 轻量", "fabric")
        self.loader_combo.addItem("Forge 传统", "forge")
        self.loader_combo.addItem("NeoForge 新版", "neoforge")
        self.loader_combo.addItem("Quilt 轻量", "quilt")
        self.mc_version_combo.currentIndexChanged.connect(lambda *_: self._on_filter_changed())
        self.loader_combo.currentIndexChanged.connect(lambda *_: self._on_filter_changed())
        tb_layout.addWidget(self.loader_combo)

        tb_layout.addSpacing(20)

        # 搜索框
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索中文或英文关键词，例如 优化、背包、地图、OptiFine、shader")
        self.search_input.setFixedHeight(30)
        self.search_input.setStyleSheet(f"""
            QLineEdit {{
                border: 1px solid {BORDER_COLOR};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 12px;
                color: {TEXT_PRIMARY};
                background: {card_surface_bg()};
            }}
            QLineEdit:hover {{ border: 1px solid {PRIMARY_HOVER}; }}
            QLineEdit:focus {{
                border: 1px solid {PRIMARY_COLOR};
                background: {card_surface_bg()};
            }}
        """)
        self.search_input.returnPressed.connect(self._do_search)
        tb_layout.addWidget(self.search_input, 1)

        # 搜索按钮
        self.search_btn = QPushButton("搜索")
        search_btn = self.search_btn
        search_btn.setFixedSize(68, 30)
        search_btn.setCursor(QCursor(Qt.PointingHandCursor))
        search_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR});
                color: white;
                border: 1px solid {glass_btn_border()};
                border-radius: 8px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
            QPushButton:pressed {{ background: {PRIMARY_DARK}; }}
        """)
        search_btn.clicked.connect(self._do_search)
        tb_layout.addWidget(search_btn)

        # 本地文件安装：把本地 jar/zip 直接装入当前版本对应资源目录（仅资源页显示）
        self.local_install_btn = QPushButton("本地安装")
        self.local_install_btn.setFixedSize(88, 30)
        self.local_install_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.local_install_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR};
                border: 1px solid {glass_btn_border()}; border-radius: 8px;
                padding: 0 12px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        self.local_install_btn.clicked.connect(self._install_local_file)
        tb_layout.addWidget(self.local_install_btn)

        container.addWidget(toolbar)

        # 结果滚动区
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet(f"""
            QScrollArea {{ border: none; background: {container_bg()}; }}
            QScrollArea > QWidget > QWidget {{ background: transparent; }}
            QScrollBar:vertical {{
                width: 10px;
                background: transparent;
                margin: 4px 2px 4px 0;
            }}
            QScrollBar::handle:vertical {{
                background: {SCROLL_HANDLE};
                border-radius: 5px;
                min-height: 30px;
            }}
            QScrollBar::handle:vertical:hover {{ background: {PRIMARY_COLOR}; }}
            QScrollBar:horizontal {{
                height: 10px;
                background: transparent;
                margin: 0 4px 2px 0;
            }}
            QScrollBar::handle:horizontal {{
                background: {SCROLL_HANDLE};
                border-radius: 5px;
                min-width: 30px;
            }}
            QScrollBar::handle:horizontal:hover {{ background: {PRIMARY_COLOR}; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
        """)

        # 动画宿主层：承载页面淡入与轻微上移过渡。
        # 内层布局容器保持透明，底色/压暗只由 scroll_area 一层承担，
        # 避免多层半透明叠加把极光或自定义背景盖死。
        self._fx_host = QWidget()
        self._fx_host.setStyleSheet("background: transparent;")
        fx_layout = QVBoxLayout(self._fx_host)
        fx_layout.setContentsMargins(0, 0, 0, 0)
        fx_layout.setSpacing(0)

        self.results_container = QWidget()
        self.results_container.setStyleSheet("background: transparent;")
        self.results_layout = QVBoxLayout(self.results_container)
        self.results_layout.setContentsMargins(16, 16, 16, 16)
        self.results_layout.setSpacing(12)
        fx_layout.addWidget(self.results_container)

        # 初始提示（空状态：图标 + 主文案 + 副文案，避免大面积空白）
        self.empty_label = QLabel("输入关键词搜索资源\n\n支持中文词与英文词，数据来源：Modrinth")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 14px; padding: 60px 40px;"
        )
        self.results_layout.addWidget(self.empty_label)
        self.results_layout.addStretch()

        self.scroll_area.setWidget(self._fx_host)
        # 滚到底部继续追加 MC 版本卡片（分页渲染）
        try:
            self.scroll_area.verticalScrollBar().valueChanged.connect(self._on_results_scroll)
        except Exception:
            pass
        container.addWidget(self.scroll_area, 1)

        return container

    def _create_status_bar(self):
        bar = QFrame()
        self._status_bar = bar
        bar.setFixedHeight(36)
        bar.setStyleSheet(f"background: {soft_surface_bg()}; border-top: 1px solid {BORDER_COLOR};")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 4, 16, 4)
        layout.setSpacing(12)

        # 目录显示
        self.dir_label = QLabel(f"目录：{self.minecraft_dir}")
        self.dir_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        self.dir_label.setMaximumWidth(340)
        layout.addWidget(self.dir_label)

        layout.addStretch()

        # 下载进度
        self.download_status_label = QLabel("就绪")
        self.download_status_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        layout.addWidget(self.download_status_label)

        self.download_progress_bar = QProgressBar()
        self.download_progress_bar.setFixedSize(150, 16)
        self.download_progress_bar.setStyleSheet(f"""
            QProgressBar {{
                border: none;
                background: rgba(0,0,0,0.08);
                border-radius: 8px;
                text-align: center;
                font-size: 9px;
                min-height: 16px;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {PRIMARY_COLOR}, stop:1 {PRIMARY_HOVER});
                border-radius: 8px;
            }}
        """)
        self.download_progress_bar.setValue(0)
        self.download_progress_bar.setFormat("")
        layout.addWidget(self.download_progress_bar)

        # 右下角：下载中心入口（有任务时显示进行中数量）
        self.download_center_btn = QPushButton("下载中心")
        self.download_center_btn.setFixedHeight(26)
        self.download_center_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.download_center_btn.setIcon(QIcon(mc_nav_pixmap("download", 14, False)))
        self.download_center_btn.setIconSize(QSize(14, 14))
        self.download_center_btn.setStyleSheet(f"""
            QPushButton {{
                background: {glass_btn_bg()};
                color: {TEXT_PRIMARY};
                border: 1px solid {glass_btn_border()};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background: {glass_btn_hover_bg()};
                border: 1px solid {PRIMARY_COLOR};
                color: {PRIMARY_COLOR};
            }}
        """)
        self.download_center_btn.clicked.connect(lambda: self._switch_page("下载"))
        layout.addWidget(self.download_center_btn)

        self.ai_assistant_btn = QPushButton("AI 助手")
        self.ai_assistant_btn.setFixedHeight(26)
        self.ai_assistant_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.ai_assistant_btn.setIcon(QIcon(mc_nav_pixmap("creeper", 14, False)))
        self.ai_assistant_btn.setIconSize(QSize(14, 14))
        self.ai_assistant_btn.setStyleSheet(f"""
            QPushButton {{
                background:{primary_glass_bg()}; color:#FFFFFF;
                border:1px solid {primary_glass_border()}; border-radius:8px;
                padding:0 12px; font-size:11px; font-weight:700;
            }}
            QPushButton:hover {{
                background:{primary_glass_bg()};
                border:1px solid rgba(255,255,255,0.55);
            }}
            QPushButton:pressed {{ background:{_rgba_hex(PRIMARY_DARK, 0.95)}; }}
        """)
        self.ai_assistant_btn.clicked.connect(self._open_ai_assistant)
        layout.addWidget(self.ai_assistant_btn)
        try:
            self.dm = download_manager()
            self.dm.overall.connect(lambda _n: self._update_download_entry())
            self.dm.task_changed.connect(lambda _id: self._update_download_entry())
            self.dm.task_added.connect(lambda _id: self._update_download_entry())
            self.dm.task_removed.connect(lambda _id: self._update_download_entry())
        except Exception:
            self.dm = None

        # 打开官方启动器按钮
        official_btn = QPushButton("打开官方启动器")
        official_btn.setFixedHeight(26)
        official_btn.setCursor(QCursor(Qt.PointingHandCursor))
        official_btn.setIcon(QIcon(mc_nav_pixmap("grass", 14, False)))
        official_btn.setIconSize(QSize(14, 14))
        official_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR});
                color: white;
                border: 1px solid {glass_btn_border()};
                border-radius: 8px;
                padding: 0 12px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        official_btn.clicked.connect(self._open_official_launcher)
        layout.addWidget(official_btn)

        grip = QSizeGrip(bar)
        grip.setFixedSize(16, 16)
        grip.setStyleSheet("QSizeGrip { background: transparent; }")
        layout.addWidget(grip)

        return bar

    def _center_window(self):
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = (screen.height() - self.height()) // 2
        self.move(x, y)

    def showEvent(self, event):
        """首屏自动载入当前页内容：打开就能看到版本列表，而不是空白提示"""
        super().showEvent(event)
        # 窗口真正显示后导航几何才稳定，确保滑动胶囊落在选中项上
        QTimer.singleShot(0, lambda: self._move_nav_pill(self.current_page, animate=False))
        if not getattr(self, "_first_shown", False):
            self._first_shown = True
            QTimer.singleShot(120, self._on_first_show)

    def _on_first_show(self):
        if getattr(self, "_closing", False):
            return
        try:
            if self.current_page == "游戏版本":
                self._show_mc_versions()
            elif self.current_page != "设置":
                self._do_search()
        except Exception:
            pass
        # 启动后先恢复上次未完成的更新；只要存在断点标记（包括用户选过“稍后”
        # 的 dismissed 标记），就交给恢复流程校验/清理，不并发检查新版本，
        # 避免自动检查触发的新下载覆盖掉尚未替换的更新包。
        pending_marker = read_pending_update(UPDATE_DIR)
        if pending_marker:
            QTimer.singleShot(500, self._schedule_pending_update_recovery)
        elif str(CONFIG.get("update_repo", "")).strip() and CONFIG.get("auto_update_check", True):
            # 设置自由：用户可关闭启动自动检查更新（仍可在设置页手动检查）
            QTimer.singleShot(1200, lambda: self._check_updates(auto=True))

    def closeEvent(self, event):
        """关闭时安全终止后台线程，避免退出崩溃"""
        self._closing = True
        # 停止过渡动画
        if getattr(self, "_fx_anim", None) is not None:
            try:
                self._fx_anim.stop()
            except Exception:
                pass
            self._fx_anim = None
        if getattr(self, "_fx_timer", None) is not None:
            try:
                self._fx_timer.stop()
            except Exception:
                pass
            self._fx_timer = None
        for host in (getattr(self, "_fx_host", None), getattr(self, "results_container", None)):
            try:
                if host is not None:
                    host.setGraphicsEffect(None)
            except Exception:
                pass
        # 先等待预加载守护线程收尾，避免关闭 Session 时仍有后台请求在使用连接池
        for t in getattr(self, "_preload_child_threads", []):
            try:
                t.join(1.0)
            except Exception:
                pass
        if getattr(self, "_preload_thread", None) is not None:
            try:
                self._preload_thread.join(1.2)
            except Exception:
                pass
        threads = []
        for name in ["search_thread", "detail_thread", "download_thread",
                     "resolve_thread", "mc_version_thread", "mc_dl_thread",
                     "launch_thread", "java_setup_thread", "ms_login_thread",
                     "update_check_thread", "update_download_thread",
                     "icon_batch_thread", "ver_size_thread", "space_scan_thread",
                     "_save_scan_thread"]:
            t = getattr(self, name, None)
            if t is not None and t.isRunning():
                threads.append(t)
        # 批量图标线程支持主动 stop()，关闭时先通知它别再发信号
        _ib = getattr(self, "icon_batch_thread", None)
        if _ib is not None:
            try:
                _ib.stop()
            except Exception:
                pass
        threads += [t for t in getattr(self, "icon_threads", []) if t.isRunning()]
        threads += [t for t in getattr(self, "_detail_icon_threads", []) if t.isRunning()]
        threads += [t for t in getattr(self, "_dep_threads", []) if t.isRunning()]
        for inf in getattr(self, "_page_inflight", {}).values():
            t = inf.get("thread") if isinstance(inf, dict) else None
            if t is not None and t.isRunning():
                threads.append(t)
        # 已"退休"但底层还在跑的线程（切页/搜索被新请求顶掉的那些）也必须收尾
        threads += [t for t in getattr(self, "_retired_threads", []) if t.isRunning()]
        uniq = []
        for t in threads:
            if t not in uniq:
                uniq.append(t)
        threads = uniq
        for t in threads:
            try:
                t.requestInterruption()
            except Exception:
                pass
        # 短暂等待线程收尾；网络请求阻塞时不调用 terminate()，避免强制杀线程造成原生崩溃。
        for t in threads:
            try:
                t.wait(1500)
            except Exception:
                pass
        # 断开线程信号，避免关闭后仍有排队回调在退出阶段被清理
        for t in threads:
            try:
                t.disconnect()
            except Exception:
                pass
        # 线程结束信号可能仍排在事件队列里；关闭前 flush，避免退出阶段清理未投递的信号。
        try:
            QApplication.processEvents()
        except Exception:
            pass
        try:
            # 保留引用到进程退出，避免 Python GC 在线程收尾前销毁 QThread 对象
            self._retired_threads.extend(threads)
        except Exception:
            pass
        # 显式释放保活连接池，避免解释器退出时从后台线程关闭 socket 造成原生崩溃
        if not getattr(self, "_keep_http_session", False):
            try:
                HTTP_SESSION.close()
            except Exception:
                pass
        event.accept()

    def _load_versions(self):
        """从 .minecraft/versions 读取版本列表；默认选中启动页当前游戏版本。"""
        self.version_combo.clear()
        self.version_combo.addItem("全局（所有版本共享）", "")

        versions_path = Path(self.minecraft_dir) / "versions"
        installed = []
        if versions_path.exists():
            for vdir in sorted(versions_path.iterdir()):
                if vdir.is_dir():
                    # 检查是否有 json 文件
                    json_file = vdir / f"{vdir.name}.json"
                    if json_file.exists():
                        installed.append(vdir.name)
                        self.version_combo.addItem(vdir.name, vdir.name)

        # 默认选中启动页当前游戏版本：优先用持久化的 active_version，
        # 其次用启动页 combo 当前选中，最后回退到第一个已安装版本；都不存在则保持“全局”。
        target = ""
        try:
            target = str(CONFIG.get("active_version") or "")
            if (not target or self.version_combo.findData(target) < 0) and hasattr(self, "launcher_version_combo"):
                lv = self.launcher_version_combo.currentData()
                if lv and self.version_combo.findData(lv) >= 0:
                    target = lv
        except Exception:
            pass
        if not target and installed:
            target = installed[0]
        if target and self.version_combo.findData(target) >= 0:
            self.version_combo.setCurrentIndex(self.version_combo.findData(target))

    def _start_preload(self):
        """启动即后台预加载：MC 版本清单 + 四个分类的首页热门。
        目的：用户切页、点开游戏版本页时直接用缓存渲染，不再临时等网络。"""
        if getattr(self, "_preload_started", False):
            return
        self._preload_started = True
        if not CONFIG.get("preload_on_start", True):
            return
        import threading

        def worker():
            # 0) 先并发测速镜像 / 官方源，后续清单与下载按实测择优（失败自动兜底）
            try:
                probe_sources()
            except Exception:
                pass

            # 1) MC 版本清单（游戏版本页与 MC版本筛选下拉共用这一次请求）
            if not PRELOAD["ready"].get("mc_versions"):
                try:
                    versions = fetch_mc_versions()
                    if versions:
                        PRELOAD["mc_versions"] = versions
                        PRELOAD["ready"]["mc_versions"] = True
                        self._ui_call(lambda v=versions: self._on_preload_versions(v))
                except Exception:
                    pass

            # 2) 各分类首页热门（并发拉取；已缓存过的分类跳过，避免切主题重建窗口时重复请求）
            def one(page, rtype):
                if PRELOAD["ready"].get("hot:" + page):
                    return
                try:
                    hits = fetch_search_hits("", rtype)
                    if hits:
                        PRELOAD["hits"][page] = hits
                        PRELOAD["ready"]["hot:" + page] = True
                        self._ui_call(lambda p=page, h=hits: self._on_preload_hits(p, h))
                except Exception:
                    pass

            child_threads = []
            for page, rtype in (("MOD", "mod"), ("光影", "shader"),
                                ("材质包", "resourcepack"), ("整合包", "modpack")):
                t = threading.Thread(target=one, args=(page, rtype), daemon=True)
                t.start()
                child_threads.append(t)
            self._preload_child_threads = child_threads
            for t in child_threads:
                t.join(timeout=30)

        self._preload_thread = threading.Thread(target=worker, daemon=True)
        self._preload_thread.start()

    def _ui_call(self, fn):
        """后台线程安全地把回调切回 GUI 线程（窗口关闭/销毁后静默忽略）"""
        if getattr(self, "_closing", False):
            return
        try:
            QTimer.singleShot(0, fn)
        except Exception:
            pass

    def _on_preload_versions(self, versions):
        try:
            self._fill_mc_version_filter([v["id"] for v in versions if v.get("type") == "release"][:60])
            # 若用户正停在游戏版本页的加载态，直接用预加载结果渲染
            if self.current_page == "游戏版本" and self._mc_loading:
                self._mc_loading = False
                self._show_mc_version_list(versions)
                try:
                    self.download_status_label.setText("版本列表已就绪（预加载）")
                except Exception:
                    pass
        except RuntimeError:
            pass

    def _on_preload_hits(self, page, hits):
        try:
            if self.current_page != page or not self._search_loading:
                return
            if self._search_key != (page, "", "", ""):
                return
            self._search_loading = False
            self._show_results(hits)
            try:
                self.download_status_label.setText("热门资源已就绪（预加载）")
            except Exception:
                pass
        except RuntimeError:
            pass

    def _refresh_mc_version_filter(self):
        """MC 版本筛选用预加载结果填充；未就绪时保留内置兜底（不再单独发请求）"""
        cached = PRELOAD.get("mc_versions") or []
        if cached:
            ids = [v["id"] for v in cached if v.get("type") == "release"][:60]
            if ids:
                self._fill_mc_version_filter(ids)

    def _fill_mc_version_filter(self, versions):
        """主线程填充 MC 版本下拉框（保留原选择，兜底保证非空）"""
        current = self.mc_version_combo.currentData()
        self.mc_version_combo.blockSignals(True)
        self.mc_version_combo.clear()
        self.mc_version_combo.addItem("全部", "")
        for v in versions:
            self.mc_version_combo.addItem(v, v)
        if current and self.mc_version_combo.findData(current) >= 0:
            self.mc_version_combo.setCurrentIndex(self.mc_version_combo.findData(current))
        self.mc_version_combo.blockSignals(False)
        # 提示数据来源
        self.mc_version_combo.setToolTip(f"MC 版本筛选（含最新 {versions[0] if versions else ''}）")

    def _sync_toolbar(self, page):
        """按页面显隐工具栏控件：游戏版本页不需要资源筛选与搜索，设置页隐藏整行工具栏。"""
        try:
            if not hasattr(self, "toolbar"):
                return
            if page in ("设置", "存档", "账号", "启动", "截图", "版本管理", "备份", "下载", "AI"):
                self.toolbar.hide()
                return
            self.toolbar.show()
            in_mc = page == "游戏版本"
            self._version_label.setVisible(True)
            self.version_combo.setVisible(True)
            self._mcver_label.setVisible(not in_mc)
            self.mc_version_combo.setVisible(not in_mc)
            self._loader_label.setVisible(not in_mc)
            self.loader_combo.setVisible(not in_mc)
            self.search_input.setVisible(not in_mc)
            self.search_btn.setVisible(not in_mc)
            self.local_install_btn.setVisible(not in_mc)
        except Exception:
            pass

    def _apply_bg_text_outlines(self):
        """自定义壁纸开启时，给当前页加粗标题/强调文字加一圈细对比光晕（近似描边），
        避免复杂背景上文字发糊；关闭壁纸时移除。只处理可见的加粗标题，卡片正文与按钮
        已有磨砂承托，不重复加效果（避免大量控件离屏渲染影响滚动性能）。"""
        try:
            on = _bg_on()
            dark = _is_dark_theme()
            for lb in self.findChildren(QLabel):
                try:
                    marked = bool(lb.property("_bgOutline"))
                    if not on:
                        if marked:
                            lb.setGraphicsEffect(None)
                            lb.setProperty("_bgOutline", False)
                        continue
                    if not lb.isVisible():
                        # 切到其他页后释放旧页的描边效果，避免跨页累积
                        if marked:
                            lb.setGraphicsEffect(None)
                            lb.setProperty("_bgOutline", False)
                        continue
                    if marked or lb.graphicsEffect() is not None:
                        continue
                    f = lb.font()
                    # QSS 的 px 字号不会回写 QFont（point/pixel 均为 -1），
                    # 故以粗体作为标题/强调文字判定；普通正文在磨砂卡片内，不重复加效果。
                    if not f.bold():
                        continue
                    eff = QGraphicsDropShadowEffect(lb)
                    eff.setBlurRadius(1.6)
                    eff.setOffset(0, 0)
                    eff.setColor(QColor(0, 0, 0, 115) if dark else QColor(255, 255, 255, 150))
                    lb.setGraphicsEffect(eff)
                    lb.setProperty("_bgOutline", True)
                except Exception:
                    pass
        except Exception:
            pass

    def _capture_page_transition(self):
        """切页前抓取当前视口快照，作为旧页向左滑出+淡出的覆盖层，消除旧页瞬间消失的跳变。"""
        try:
            if not getattr(self, "_page_transition_enabled", True) or not motion_enabled():
                return
            sa = getattr(self, "scroll_area", None)
            if sa is None or not self.isVisible():
                return
            vp = sa.viewport()
            if vp.width() < 20 or vp.height() < 20:
                return
            old = getattr(self, "_page_overlay", None)
            if old is not None:
                try:
                    old.deleteLater()
                except Exception:
                    pass
                self._page_overlay = None
            pm = vp.grab()
            if pm.isNull():
                return
            from PySide6.QtWidgets import QGraphicsOpacityEffect
            lab = QLabel(vp)
            lab.setPixmap(pm)
            lab.setScaledContents(True)
            lab.setGeometry(0, 0, vp.width(), vp.height())
            lab.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            lab.show()
            lab.raise_()
            eff = QGraphicsOpacityEffect(lab)
            eff.setOpacity(1.0)
            lab.setGraphicsEffect(eff)
            self._page_overlay = lab

            geo = QPropertyAnimation(lab, b"geometry", lab)
            geo.setDuration(DUR_PAGE_OUT)
            geo.setStartValue(QRect(0, 0, vp.width(), vp.height()))
            geo.setEndValue(QRect(-22, 0, vp.width(), vp.height()))
            geo.setEasingCurve(easing_curve(EASE_PAGE))

            op = QPropertyAnimation(eff, b"opacity", lab)
            op.setDuration(DUR_PAGE_OUT)
            op.setStartValue(1.0)
            op.setEndValue(0.0)
            op.setEasingCurve(easing_curve(EASE_PAGE))

            grp = QParallelAnimationGroup(lab)
            grp.addAnimation(geo)
            grp.addAnimation(op)

            def _finish():
                try:
                    if self._page_overlay is lab:
                        self._page_overlay = None
                    lab.deleteLater()
                except Exception:
                    pass

            grp.finished.connect(_finish)
            self._page_anim = grp
            grp.start()
        except Exception:
            pass

    def _switch_page(self, page):
        old_page = getattr(self, "current_page", None)
        # 先抓旧页快照做滑出过渡（必须在移动 AI 面板/清空布局之前）
        if old_page and old_page != page:
            self._capture_page_transition()
        # 切离 AI 页前把内嵌面板移到持久容器，避免被 _clear_results 连带销毁
        if old_page == "AI" and page != "AI":
            self._park_ai_panel()
        self.current_page = page
        # 若目标在折叠分组内，先展开，保证胶囊与按钮几何有效
        try:
            self._expand_group_for(page)
        except Exception:
            pass
        # 各页在本函数内同步构建；QSS 字体 polish 可能晚于首轮事件，故立即+延迟各扫一次
        QTimer.singleShot(0, self._apply_bg_text_outlines)
        QTimer.singleShot(180, self._apply_bg_text_outlines)
        self._sync_toolbar(page)
        for key, btn in self.nav_buttons.items():
            btn.setChecked(key == page)
        # 滑动选中胶囊跟随到当前导航项（展开分组时已同步激活布局，几何有效）
        self._move_nav_pill(page)
        # 切页即作废还没回来的详情页渲染，避免它晚到后覆盖新页面
        self._detail_seq = getattr(self, "_detail_seq", 0) + 1

        # AI 助手（左栏内嵌页）
        if page == "AI":
            self._show_ai_page()
            return

        # 设置页处理
        if page == "设置":
            self._show_settings()
            return

        # 存档管理页
        if page == "存档":
            self._show_saves()
            return

        # 实例备份 / 时间机器
        if page == "备份":
            self._show_backups()
            return

        # 下载中心
        if page == "下载":
            self._show_downloads()
            return

        # 截图管理页
        if page == "截图":
            self._show_screenshots()
            return

        # 版本管理页（版本隔离瘦身）
        if page == "版本管理":
            self._show_version_manager()
            return

        # 启动器主页
        if page == "启动":
            self._show_launcher()
            return

        # 账号页
        if page == "账号":
            self._show_accounts()
            return

        # 游戏版本页
        if page == "游戏版本":
            self._show_mc_versions()
            return

        # 其他资源页
        self._do_search()

    # ================= 下载中心 =================
    _DL_STATUS_TEXT = {
        "queued": "等待中", "downloading": "下载中", "paused": "已暂停",
        "stopping": "正在停止…", "done": "已完成", "error": "下载失败",
        "cancelled": "已停止",
    }

    def _update_download_entry(self):
        """右下角下载入口：有活动任务时显示数量并高亮。"""
        btn = getattr(self, "download_center_btn", None)
        if btn is None:
            return
        n = 0
        try:
            n = self.dm.active_count() if getattr(self, "dm", None) else 0
        except Exception:
            n = 0
        # 性能：task_changed 在下载时高频触发，重复 setStyleSheet 会反复解析 QSS，
        # 是低配 Win10 上 CPU 飙高的主因之一。仅当“活动数”变化时才重设样式。
        cache = getattr(self, "_dl_entry_state", None)
        state = ("active", n) if n > 0 else ("idle", 0)
        if cache == state:
            return
        self._dl_entry_state = state
        if n > 0:
            btn.setText(f"下载中 {n}")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: {primary_glass_bg()};
                    color: #FFFFFF;
                    border: 1px solid {primary_glass_border()};
                    border-radius: 8px; padding: 0 12px;
                    font-size: 11px; font-weight: 700;
                }}
                QPushButton:hover {{
                    background: {primary_glass_bg()};
                    border: 1px solid rgba(255,255,255,0.55);
                }}
            """)
        else:
            btn.setText("下载中心")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: {glass_btn_bg()};
                    color: {TEXT_PRIMARY};
                    border: 1px solid {glass_btn_border()};
                    border-radius: 8px; padding: 0 12px;
                    font-size: 11px; font-weight: 600;
                }}
                QPushButton:hover {{
                    background: {glass_btn_hover_bg()};
                    border: 1px solid {PRIMARY_COLOR}; color: {PRIMARY_COLOR};
                }}
            """)

    @staticmethod
    def _dl_fmt_bytes(n):
        try:
            n = float(n or 0)
        except Exception:
            return "0 B"
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
            n /= 1024.0
        return f"{n:.1f} GB"

    @staticmethod
    def _dl_fmt_eta(secs):
        """剩余秒数格式化为 分:秒 / 时:分。"""
        try:
            secs = max(0, int(float(secs)))
        except Exception:
            return ""
        if secs < 60:
            return f"{secs}秒"
        m, s = divmod(secs, 60)
        if m < 60:
            return f"{m}分{s:02d}秒"
        h, m = divmod(m, 60)
        return f"{h}时{m:02d}分"

    def _show_downloads(self):
        self._clear_results()
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(14)

        title = QLabel("下载中心")
        title.setStyleSheet(f"font-size:22px;font-weight:800;color:{TEXT_PRIMARY};")
        outer.addWidget(title)
        sub = QLabel("暂停会保留已下载部分并在继续时断点续传；停止会删除该任务已下载的临时文件。")
        sub.setStyleSheet(f"font-size:12px;color:{TEXT_SECONDARY};")
        sub.setWordWrap(True)
        outer.addWidget(sub)

        # 工具行
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self._dl_pause_all_btn = QPushButton("❚❚  全部暂停")
        self._dl_resume_all_btn = QPushButton("▶  全部继续")
        self._dl_clear_btn = QPushButton("✕  清除已完成")
        for b in (self._dl_pause_all_btn, self._dl_resume_all_btn, self._dl_clear_btn):
            b.setFixedHeight(30)
            b.setCursor(QCursor(Qt.PointingHandCursor))
            b.setStyleSheet(f"""
                QPushButton {{
                    background: {glass_btn_bg()}; color: {TEXT_PRIMARY};
                    border:1px solid {glass_btn_border()}; border-radius:8px;
                    padding:0 14px; font-size:12px; font-weight:600;
                }}
                QPushButton:hover {{ background:{glass_btn_hover_bg()}; border:1px solid {PRIMARY_COLOR}; color:{PRIMARY_COLOR}; }}
                QPushButton:disabled {{ color:{TEXT_SECONDARY}; border-color:{BORDER_COLOR}; }}
            """)
            tools.addWidget(b)
        apply_btn(self._dl_pause_all_btn, "warning", radius=999, padding="0 18px", font_size=12)
        apply_btn(self._dl_resume_all_btn, "success", radius=999, padding="0 18px", font_size=12)
        apply_btn(self._dl_clear_btn, "danger", soft=True, radius=999, padding="0 18px", font_size=12)
        tools.addStretch()
        outer.addLayout(tools)
        self._dl_pause_all_btn.clicked.connect(self._dl_pause_all)
        self._dl_resume_all_btn.clicked.connect(self._dl_resume_all)
        self._dl_clear_btn.clicked.connect(self._dl_clear_finished)

        # 新建链接下载
        new_card = QFrame()
        new_card.setStyleSheet(f"""
            QFrame {{ background:{soft_surface_bg()}; border:1px solid {glass_btn_border()};
                     border-radius:{RADIUS_MD}px; }}
        """)
        nc = QHBoxLayout(new_card)
        nc.setContentsMargins(12, 10, 12, 10)
        nc.setSpacing(8)
        self._dl_url_edit = QLineEdit()
        self._dl_url_edit.setPlaceholderText("粘贴文件直链（https://…），回车或点“开始下载”")
        self._dl_url_edit.setFixedHeight(32)
        self._dl_url_edit.setStyleSheet(f"""
            QLineEdit {{
                background: rgba(0,0,0,0.10); color:{TEXT_PRIMARY};
                border:1px solid {glass_btn_border()}; border-radius:8px;
                padding:0 12px; font-size:12px;
            }}
            QLineEdit:focus {{ border:1px solid {PRIMARY_COLOR}; }}
        """)
        self._dl_url_edit.returnPressed.connect(self._dl_start_url)
        nc.addWidget(self._dl_url_edit, 1)
        start_btn = QPushButton("开始下载")
        start_btn.setFixedHeight(32)
        start_btn.setCursor(QCursor(Qt.PointingHandCursor))
        start_btn.setStyleSheet(f"""
            QPushButton {{
                background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_COLOR});
                color:white; border:1px solid {primary_glass_border()};
                border-radius:8px; padding:0 18px; font-size:12px; font-weight:700;
            }}
            QPushButton:hover {{ background:{PRIMARY_HOVER}; }}
        """)
        start_btn.clicked.connect(self._dl_start_url)
        nc.addWidget(start_btn)
        outer.addWidget(new_card)

        # 任务列表（滚动）
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._dl_list_host = QWidget()
        self._dl_list_host.setStyleSheet("background: transparent;")
        self._dl_list_layout = QVBoxLayout(self._dl_list_host)
        self._dl_list_layout.setContentsMargins(2, 2, 6, 2)
        self._dl_list_layout.setSpacing(10)
        self._dl_list_layout.addStretch()
        scroll.setWidget(self._dl_list_host)
        outer.addWidget(scroll, 1)

        self.results_layout.addWidget(page)
        self._dl_cards = {}
        self._dl_refresh_list()

        # 信号只连接一次（receiver 是主窗口，避免重复连接）
        if not getattr(self, "_dl_signals_connected", False) and getattr(self, "dm", None):
            self._dl_signals_connected = True
            self.dm.task_added.connect(lambda _i: self._dl_refresh_list())
            self.dm.task_removed.connect(lambda _i: self._dl_refresh_list())
            self.dm.task_changed.connect(self._dl_on_changed)

    def _dl_on_changed(self, tid):
        # 页面未构建 / 控件已销毁时忽略，避免访问野指针或向失效布局添加控件
        if not hasattr(self, "_dl_cards"):
            return
        host = getattr(self, "_dl_list_host", None)
        if host is None or not _qt_alive(host):
            return
        if tid in self._dl_cards:
            self._dl_update_card(tid)
        else:
            # 仅当前确实在下载中心页时才重建列表，避免切页后仍反复重建
            if getattr(self, "current_page", "") == "下载":
                self._dl_refresh_list()

    def _dl_clear_layout(self):
        if not _qt_alive(getattr(self, "_dl_list_host", None)):
            self._dl_cards = {}
            return
        while self._dl_list_layout.count():
            item = self._dl_list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._dl_cards = {}

    def _dl_refresh_list(self):
        if not hasattr(self, "_dl_list_layout") or not getattr(self, "dm", None):
            return
        # 切离下载中心后宿主控件可能已被 deleteLater，布局亦随之失效；
        # 此时若 task_added/removed 仍唤起重构会访问野指针抛 RuntimeError。
        if not _qt_alive(getattr(self, "_dl_list_host", None)):
            return
        self._dl_clear_layout()
        tasks = self.dm.tasks()
        if not tasks:
            empty = QLabel("暂无下载任务\n\n在上方粘贴链接，或在下载模组 / 更新 / Java 时，任务会出现在这里。")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color:{TEXT_SECONDARY};font-size:13px;line-height:1.8;")
            self._dl_list_layout.addWidget(empty)
            self._dl_list_layout.addStretch()
            self._dl_update_tool_buttons()
            return

        for t in tasks:
            self._dl_build_card(t)
        self._dl_list_layout.addStretch()
        self._dl_update_tool_buttons()

    def _dl_update_tool_buttons(self):
        if not hasattr(self, "_dl_pause_all_btn"):
            return
        tasks = self.dm.tasks()
        active = [t for t in tasks if t.status in ("downloading", "paused", "queued")]
        paused = [t for t in active if t.status == "paused"]
        running = [t for t in active if t.status != "paused"]
        key = (bool(running), bool(paused),
               any(t.status in ("done", "error", "cancelled") for t in tasks))
        if getattr(self, "_dl_tool_btn_key", None) == key:
            return
        self._dl_tool_btn_key = key
        self._dl_pause_all_btn.setEnabled(key[0])
        self._dl_resume_all_btn.setEnabled(key[1])
        self._dl_clear_btn.setEnabled(key[2])

    def _dl_build_card(self, t):
        card = QFrame()
        card.setStyleSheet(f"""
            QFrame {{
                background:{soft_surface_bg()};
                border:1px solid {glass_btn_border()};
                border-radius:{RADIUS_MD}px;
            }}
        """)
        h = QHBoxLayout(card)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(14)

        info = QVBoxLayout()
        info.setSpacing(6)
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        name = QLabel(t.name)
        name.setStyleSheet(f"font-size:13px;font-weight:700;color:{TEXT_PRIMARY};")
        name.setMaximumWidth(360)
        name.setTextInteractionFlags(Qt.TextSelectableByMouse)
        kind = QLabel(t.kind or "文件")
        kind.setStyleSheet(f"""
            color:{TEXT_PRIMARY}; background:rgba(128,128,128,0.16);
            border:1px solid {glass_btn_border()}; border-radius:6px;
            padding:1px 8px; font-size:10px; font-weight:600;
        """)
        status = QLabel("")
        status.setStyleSheet(f"font-size:11px;color:{TEXT_SECONDARY};")
        row1.addWidget(name)
        row1.addWidget(kind)
        row1.addStretch()
        row1.addWidget(status)
        info.addLayout(row1)

        bar = QProgressBar()
        bar.setFixedHeight(10)
        bar.setTextVisible(False)
        bar.setStyleSheet(f"""
            QProgressBar {{ background:rgba(0,0,0,0.10); border:none; border-radius:5px; }}
            QProgressBar::chunk {{
                background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {PRIMARY_COLOR},stop:1 {PRIMARY_HOVER});
                border-radius:5px;
            }}
        """)
        info.addWidget(bar)

        meta = QLabel("")
        meta.setStyleSheet(f"font-size:11px;color:{TEXT_SECONDARY};")
        info.addWidget(meta)
        h.addLayout(info, 1)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        retry_btn = self._dl_small_btn("重试")
        pause_btn = self._dl_small_btn("暂停")
        stop_btn = self._dl_small_btn("停止")
        open_btn = self._dl_small_btn("目录")
        remove_btn = self._dl_small_btn("移除")
        for b in (retry_btn, pause_btn, stop_btn, open_btn, remove_btn):
            btns.addWidget(b)
        h.addLayout(btns)

        self._dl_list_layout.addWidget(card)
        self._dl_cards[t.id] = {
            "frame": card, "name": name, "status": status, "bar": bar,
            "meta": meta, "retry": retry_btn, "pause": pause_btn, "stop": stop_btn,
            "open": open_btn, "remove": remove_btn,
        }
        retry_btn.clicked.connect(lambda _=False, tid=t.id: self._dl_retry(tid))
        pause_btn.clicked.connect(lambda _=False, tid=t.id: self._dl_toggle_pause(tid))
        stop_btn.clicked.connect(lambda _=False, tid=t.id: self._dl_stop(tid))
        open_btn.clicked.connect(lambda _=False, tid=t.id: self._dl_open_dir(tid))
        remove_btn.clicked.connect(lambda _=False, tid=t.id: self._dl_remove(tid))
        self._dl_update_card(t.id)

    def _dl_small_btn(self, text):
        b = QPushButton(text)
        b.setFixedHeight(28)
        b.setCursor(QCursor(Qt.PointingHandCursor))
        b.setStyleSheet(f"""
            QPushButton {{
                background:{glass_btn_bg()}; color:{TEXT_PRIMARY};
                border:1px solid {glass_btn_border()}; border-radius:7px;
                padding:0 12px; font-size:11px; font-weight:600;
            }}
            QPushButton:hover {{ background:{glass_btn_hover_bg()}; border:1px solid {PRIMARY_COLOR}; color:{PRIMARY_COLOR}; }}
            QPushButton:disabled {{ color:{TEXT_SECONDARY}; border-color:{BORDER_COLOR}; }}
        """)
        return b

    def _dl_update_card(self, tid):
        c = self._dl_cards.get(tid)
        t = self.dm.get(tid) if getattr(self, "dm", None) else None
        if not c or not t:
            return
        # 关键修复：切页/重建后旧卡片被 deleteLater 销毁，但字典里可能还留着引用。
        # 访问失效 QLabel 会抛 “Internal C++ object already deleted”，高频信号下
        # 异常钩子反复写盘正是 Win10 上 CPU 98% 的元凶。这里统一校验并自愈。
        if not _qt_alive(c.get("status")) or not _qt_alive(c.get("bar")):
            try:
                self._dl_cards.pop(tid, None)
            except Exception:
                pass
            return
        st = t.status
        status_text = self._DL_STATUS_TEXT.get(st, st)
        if c.get("status_text") != status_text:
            c["status_text"] = status_text
            c["status"].setText(status_text)
        pct = t.percent()
        if pct < 0 and st in ("downloading", "queued", "stopping"):
            if c.get("bar_indeterminate") is not True:
                c["bar_indeterminate"] = True
                c["bar"].setRange(0, 0)
        else:
            if c.get("bar_indeterminate") is not False:
                c["bar_indeterminate"] = False
                c["bar"].setRange(0, 100)
            if c.get("bar_value") != pct:
                c["bar_value"] = pct
                c["bar"].setValue(max(0, pct))

        state_key = "run" if st in ("downloading", "queued", "stopping", "paused") else st
        if c.get("bar_state") != state_key:
            c["bar_state"] = state_key
            if state_key == "error":
                chunk = "#E5484D"
            elif state_key == "cancelled":
                chunk = "#8A8F98"
            elif state_key == "done":
                chunk = PRIMARY_COLOR
            else:
                chunk = (f"qlineargradient(x1:0,y1:0,x2:1,y2:0,"
                         f"stop:0 {PRIMARY_COLOR},stop:1 {PRIMARY_HOVER})")
            c["bar"].setStyleSheet(f"""
                QProgressBar {{ background:rgba(0,0,0,0.10); border:none; border-radius:5px; }}
                QProgressBar::chunk {{ background:{chunk}; border-radius:5px; }}
            """)

        if t.total > 0:
            size_txt = f"{self._dl_fmt_bytes(t.done)} / {self._dl_fmt_bytes(t.total)}"
        else:
            size_txt = self._dl_fmt_bytes(t.done)
        if st == "downloading" and t.speed > 0:
            eta = ""
            if t.total and t.total > t.done:
                eta = f" · 剩余 {self._dl_fmt_eta((t.total - t.done) / t.speed)}"
            meta = f"{size_txt} · {self._dl_fmt_bytes(t.speed)}/s{eta}"
        elif st == "error" and t.error:
            meta = f"{size_txt} · {t.error}"
        elif st == "done":
            meta = f"{size_txt} · 已完成"
        else:
            meta = size_txt
        if c.get("meta_text") != meta:
            c["meta_text"] = meta
            c["meta"].setText(meta)

        active = st in ("downloading", "paused", "queued")
        btn_key = (active, st == "paused",
                   st in ("downloading", "paused", "queued", "stopping"),
                   st == "stopping",
                   st in ("error", "cancelled") and not getattr(t, "external", True),
                   t.dest is not None,
                   st in ("done", "error", "cancelled"))
        if c.get("btn_key") != btn_key:
            c["btn_key"] = btn_key
            c["pause"].setEnabled(active)
            c["pause"].setText("继续" if st == "paused" else "暂停")
            c["stop"].setEnabled(btn_key[2])
            c["stop"].setText("停止中" if st == "stopping" else "停止")
            # 仅下载中心自建任务可一键重试；MC 安装等外部任务由各自流程重新发起
            c["retry"].setEnabled(btn_key[4])
            c["open"].setEnabled(btn_key[5])
            c["remove"].setEnabled(btn_key[6])
        self._dl_update_tool_buttons()

    def _dl_retry(self, tid):
        if not getattr(self, "dm", None):
            return
        if self.dm.retry(tid):
            self._dl_update_card(tid)

    def _dl_toggle_pause(self, tid):
        t = self.dm.get(tid)
        if not t:
            return
        if t.status == "paused":
            self.dm.resume(tid)
        else:
            self.dm.pause(tid)

    def _dl_stop(self, tid):
        # 停止 = 中断下载并删除已下载的 .part/.parts 临时文件
        self.dm.cancel(tid)

    def _dl_remove(self, tid):
        self.dm.remove(tid)

    def _dl_open_dir(self, tid):
        t = self.dm.get(tid)
        if not t or t.dest is None:
            return
        try:
            d = Path(t.dest).parent
            d.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
        except Exception:
            pass

    def _dl_pause_all(self):
        for t in self.dm.tasks():
            if t.status in ("downloading", "queued"):
                self.dm.pause(t.id)

    def _dl_resume_all(self):
        for t in self.dm.tasks():
            if t.status == "paused":
                self.dm.resume(t.id)

    def _dl_clear_finished(self):
        self.dm.clear_finished()

    def _dl_start_url(self):
        if not hasattr(self, "_dl_url_edit"):
            return
        url = self._dl_url_edit.text().strip()
        if not url:
            return
        tid = self.dm.start_url(url)
        if tid:
            self._dl_url_edit.clear()
            self._dl_refresh_list()

    def _park_ai_panel(self):
        """把 AI 面板移到持久隐藏容器，使其不随页面清空被 deleteLater。"""
        panel = getattr(self, "_ai_panel", None)
        holder = getattr(self, "_ai_holder", None)
        if panel is None or holder is None:
            return
        try:
            panel.hide()
            panel.setParent(holder)
        except Exception:
            pass

    def _show_ai_page(self):
        """AI 助手作为左栏页面内嵌；缓存面板，切走再回来保留对话与模型状态。"""
        try:
            holder = getattr(self, "_ai_holder", None)
            if holder is None:
                holder = QWidget(self)
                holder.hide()
                self._ai_holder = holder

            panel = getattr(self, "_ai_panel", None)
            alive = False
            if panel is not None:
                try:
                    panel.isVisible()  # 已被 Qt 销毁时会抛 RuntimeError
                    alive = True
                except Exception:
                    alive = False
            if not alive:
                mc_ver = getattr(self, "current_mc_version", "") or ""
                loader = getattr(self, "current_loader", "") or ""
                panel = AIAssistantPanel(
                    holder, self.minecraft_dir, mc_ver, loader, self._ai_action,
                    embedded=True)
                self._ai_panel = panel

            # 先脱离旧页面容器，避免 _clear_results 把面板一起 deleteLater
            try:
                panel.hide()
                panel.setParent(None)
            except Exception:
                pass
            self._clear_results()
            page = QWidget()
            outer = QVBoxLayout(page)
            outer.setContentsMargins(22, 18, 22, 18)
            outer.setSpacing(12)
            outer.addWidget(panel, 1)
            self.results_layout.addWidget(page)
            panel.show()
        except Exception as e:
            QMessageBox.warning(self, "AI 助手", f"无法打开 AI 助手：{e}")

    def _open_ai_assistant(self):
        """右下角按钮 / 命令面板入口：切到左栏 AI 页面。"""
        try:
            self._switch_page("AI")
        except Exception as e:
            QMessageBox.warning(self, "AI 助手", f"无法打开 AI 助手：{e}")

    def _ai_action(self, action):
        """AI 工具请求在主线程执行的界面动作。"""
        try:
            kind, val = action
            if kind == "switch":
                self._switch_page(val)
            elif kind == "update":
                self._check_updates(False)
            elif kind == "java":
                self._switch_page("设置")
        except Exception:
            pass

    def _stop_thread(self, name, wait_ms=0):
        """安全停掉并"退休"指定线程（默认不阻塞等待）：
        直接覆盖同名字段会让旧 QThread 被 Python GC 销毁，而底层线程仍在跑 → Qt 原生崩溃。
        这里先请求中断，把引用留给 _retired_threads，避免 GC；默认不 wait，防止切页被拖慢。"""
        t = getattr(self, name, None)
        if t is None:
            return
        try:
            if t.isRunning():
                t.requestInterruption()
                if wait_ms:
                    if not t.wait(wait_ms):
                        t.terminate()
                        t.wait(200)
        except Exception:
            pass
        try:
            self._retired_threads.append(t)
            # 已结束的线程立即排队释放，运行中的保留引用避免 GC 导致原生崩溃；
            # 运行中线程最多保留 16 个，超出丢弃最旧的（其请求中断已发出）。
            alive = []
            for x in self._retired_threads:
                if x.isRunning():
                    alive.append(x)
                else:
                    try:
                        x.deleteLater()
                    except Exception:
                        pass
            self._retired_threads = alive
            if len(self._retired_threads) > 16:
                self._retired_threads = self._retired_threads[-16:]
        except Exception:
            pass
        try:
            setattr(self, name, None)
        except Exception:
            pass

    def _show_mc_versions(self):
        """显示MC版本下载列表：优先用启动预加载的缓存，命中即秒开"""
        cached = PRELOAD.get("mc_versions") or []
        if cached:
            self._mc_loading = False
            self._show_mc_version_list(cached)
            try:
                self.download_status_label.setText("版本列表来自预加载缓存")
            except Exception:
                pass
            return

        self._clear_results()
        self._show_loading("正在获取 Minecraft 版本列表...")
        self._fade_in()
        self._mc_loading = True

        self._stop_thread("mc_version_thread")
        self._mc_seq = getattr(self, "_mc_seq", 0) + 1
        seq = self._mc_seq
        self.mc_version_thread = MCVersionListThread()
        self.mc_version_thread.list_loaded.connect(lambda v, s=seq: self._show_mc_version_list(v, s))
        self.mc_version_thread.error.connect(lambda e, s=seq: self._on_mc_list_error(e, s))
        self.mc_version_thread.start()

    def _on_mc_list_error(self, msg, seq=None):
        if getattr(self, "_closing", False):
            return
        if seq is not None and seq != getattr(self, "_mc_seq", 0):
            return
        self._mc_loading = False
        self._show_error(f"获取版本列表失败: {msg}")

    def _show_mc_version_list(self, versions, seq=None):
        if seq is not None and seq != getattr(self, "_mc_seq", 0):
            return
        self._mc_loading = False
        if versions:
            PRELOAD["mc_versions"] = versions
            PRELOAD["ready"]["mc_versions"] = True
        # 用户已经切走了：结果只进预加载缓存，不渲染到别的页面
        if self.current_page != "游戏版本":
            return
        self._clear_results()
        self._fade_in()

        # 顶部筛选行
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 8)
        title = QLabel(f"共 {len(versions)} 个版本")
        title.setStyleSheet(f"font-size: 13px; color: {TEXT_SECONDARY};")
        filter_row.addWidget(title)
        filter_row.addStretch()

        self.mc_filter_combo = QComboBox()
        self.mc_filter_combo.setFixedHeight(28)
        self.mc_filter_combo.addItem("全部版本", "all")
        self.mc_filter_combo.addItem("正式版", "release")
        self.mc_filter_combo.addItem("快照版", "snapshot")
        self.mc_filter_combo.setStyleSheet(f"""
            QComboBox {{
                border: 1px solid {BORDER_COLOR}; border-radius: 4px; padding: 2px 8px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; font-size: 12px;
            }}
            QComboBox QAbstractItemView {{
                background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                selection-background-color: {PRIMARY_COLOR}; selection-color: white;
            }}
        """)
        self.mc_filter_combo.currentIndexChanged.connect(lambda: self._filter_mc_versions(versions))
        filter_row.addWidget(QLabel("筛选："))
        filter_row.addWidget(self.mc_filter_combo)

        filter_widget = QWidget()
        filter_widget.setLayout(filter_row)
        self.results_layout.addWidget(filter_widget)

        tip = QLabel("下载将自动包含：客户端 + 全部依赖库(libraries) + 资源文件(assets)。"
                     "完成后无需官方启动器，可直接用 PCL2 / HMCL 等第三方启动器开始游戏。")
        tip.setWordWrap(True)
        tip.setStyleSheet(
            f"color: {TEXT_SECONDARY}; font-size: 11px; background: {NAV_SELECTED};"
            f"border-radius: 4px; padding: 7px 10px;")
        self.results_layout.addWidget(tip)

        self._all_mc_versions = versions
        self._render_mc_version_cards(versions)

    def _filter_mc_versions(self, all_versions):
        ftype = self.mc_filter_combo.currentData()
        if ftype == "all":
            filtered = all_versions
        else:
            filtered = [v for v in all_versions if v["type"] == ftype]
        # 保留前两项（筛选行、提示条），清掉其余卡片
        while self.results_layout.count() > 2:
            item = self.results_layout.takeAt(2)
            if item.widget():
                item.widget().deleteLater()
        self._render_mc_version_cards(filtered)
        try:
            self.scroll_area.verticalScrollBar().setValue(0)
        except Exception:
            pass

    MC_CARD_PAGE = 30

    def _render_mc_version_cards(self, versions, reset=True):
        """分页渲染：首屏只建 30 张卡片，滚到底部继续追加，
        避免一次性创建上千个 dropdown/button 造成几秒卡顿"""
        self._mc_render_list = list(versions)
        self._mc_shown = 0
        self._append_mc_cards()

    def _append_mc_cards(self):
        items = getattr(self, "_mc_render_list", [])
        start = getattr(self, "_mc_shown", 0)
        end = min(start + self.MC_CARD_PAGE, len(items))
        if start >= end:
            return
        stretch = None
        n = self.results_layout.count()
        if n:
            it = self.results_layout.itemAt(n - 1)
            if it is not None and it.widget() is None and it.spacerItem() is not None:
                stretch = self.results_layout.takeAt(n - 1)
        for v in items[start:end]:
            self.results_layout.addWidget(self._make_mc_version_card(v))
        if stretch is not None:
            self.results_layout.addItem(stretch)
        else:
            self.results_layout.addStretch()
        self._mc_shown = end

    def _on_results_scroll(self, value):
        """滚到接近底部时继续加载 MC 版本卡片"""
        try:
            if self.current_page != "游戏版本":
                return
            bar = self.scroll_area.verticalScrollBar()
            if value < bar.maximum() - 80:
                return
            if getattr(self, "_mc_shown", 0) < len(getattr(self, "_mc_render_list", [])):
                self._append_mc_cards()
        except Exception:
            pass

    def _make_mc_version_card(self, v):
        card = QFrame()
        card.setObjectName("resourceCard")
        card.setStyleSheet(f"""
            QFrame#resourceCard {{
                background: {card_surface_bg()}; border-radius: 14px; border: 1px solid {BORDER_COLOR};
            }}
            QFrame#resourceCard:hover {{ border: 1px solid {PRIMARY_HOVER}; background: {NAV_SELECTED}; }}
        """)
        # 卡片不叠加额外图形特效，避免与页面过渡效果嵌套造成渲染问题
        card.setFixedHeight(72)

        layout = QHBoxLayout(card)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(10)

        # 版本类型标签
        vtype = v["type"]
        type_color = "#2E7D32" if vtype == "release" else "#E65100"
        type_label = QLabel({"release": "正式版", "snapshot": "快照版"}.get(vtype, vtype))
        type_label.setFixedWidth(50)
        type_label.setAlignment(Qt.AlignCenter)
        type_label.setStyleSheet(f"""
            background: {type_color}28; color: {type_color}; border-radius: 4px;
            padding: 2px 6px; font-size: 10px; font-weight: bold;
        """)
        layout.addWidget(type_label)

        # 版本号
        name_label = QLabel(v["id"])
        name_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 14px; font-weight: bold;")
        layout.addWidget(name_label)

        layout.addStretch()

        # 加载器选择
        loader_combo = QComboBox()
        loader_combo.setFixedHeight(28)
        loader_combo.setFixedWidth(100)
        loader_combo.addItem("原版", "vanilla")
        loader_combo.addItem("Fabric 轻量", "fabric")
        loader_combo.addItem("Forge 传统", "forge")
        loader_combo.addItem("NeoForge 新版", "neoforge")
        loader_combo.addItem("Quilt 轻量", "quilt")
        # 默认选中设置里配置的加载器
        try:
            _dl_idx = loader_combo.findData(CONFIG.get("default_loader", "vanilla"))
            if _dl_idx >= 0:
                loader_combo.setCurrentIndex(_dl_idx)
        except Exception:
            pass
        loader_combo.setStyleSheet(f"""
            QComboBox {{
                border: 1px solid {BORDER_COLOR}; border-radius: 8px; padding: 2px 6px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; font-size: 11px;
            }}
            QComboBox QAbstractItemView {{
                background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                selection-background-color: {PRIMARY_COLOR}; selection-color: white;
            }}
        """)
        layout.addWidget(loader_combo)

        # 发布日期
        date_str = v.get("releaseTime", "")[:10]
        date_label = QLabel(date_str)
        date_label.setFixedWidth(92)
        date_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        date_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        layout.addWidget(date_label)

        # 启动按钮（仅本地已安装实例可用）
        launch_btn = QPushButton("启动")
        launch_btn.setFixedSize(60, 30)
        launch_btn.setCursor(QCursor(Qt.PointingHandCursor))
        launch_btn.setEnabled(self._instance_installed(v["id"]))
        launch_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #12B97A, stop:1 #00A467);
                color: white; border: 1px solid {glass_btn_border()}; border-radius: 8px;
                font-size: 12px; font-weight: 600;
            }}
            QPushButton:hover {{ background: #12B97A; }}
            QPushButton:disabled {{ background: {DISABLED_BTN}; color: {TEXT_SECONDARY}; }}
        """)
        launch_btn.clicked.connect(lambda _, vid=v["id"]: self._on_launch_version(vid))
        layout.addWidget(launch_btn)

        # 下载按钮
        btn = QPushButton("下载")
        btn.setFixedSize(68, 30)
        btn.setCursor(QCursor(Qt.PointingHandCursor))
        btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR}); color: white; border: 1px solid {glass_btn_border()};
                border-radius: 8px; font-size: 12px; font-weight: 600;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
            QPushButton:pressed {{ background: {PRIMARY_DARK}; }}
            QPushButton:disabled {{ background: {DISABLED_BTN}; color: {TEXT_SECONDARY}; }}
        """)
        btn.clicked.connect(lambda checked, info=v, b=btn, lc=loader_combo: self._on_mc_version_download(info, b, lc))
        layout.addWidget(btn)

        return card

    def _on_mc_version_download(self, version_info, btn, loader_combo):
        loader = loader_combo.currentData() or "vanilla"
        btn.setText("下载中...")
        btn.setEnabled(False)
        loader_combo.setEnabled(False)
        self.download_status_label.setText(f"下载 MC {version_info['id']} ({loader})...")
        self.download_progress_bar.setValue(0)

        self._stop_thread("mc_dl_thread")
        self.mc_dl_thread = MCVersionDownloadThread(version_info, self.minecraft_dir, loader_type=loader)
        self.mc_dl_thread.progress.connect(lambda p, t: (
            self.download_progress_bar.setValue(p),
            self.download_status_label.setText(t)
        ))
        self.mc_dl_thread.finished.connect(lambda ok, msg: (
            self._after_mc_download(ok, msg, btn, loader_combo),
            self._load_versions()
        ))
        self.mc_dl_thread.start()

    def _after_mc_download(self, ok, msg, btn, loader_combo=None):
        # 下载期间用户可能已切换页面，对应按钮/下拉框已被销毁，必须安全访问
        try:
            if btn is not None:
                btn.setText("下载")
                btn.setEnabled(True)
        except Exception:
            pass
        try:
            if loader_combo is not None:
                loader_combo.setEnabled(True)
        except Exception:
            pass
        try:
            if ok:
                self.download_progress_bar.setValue(100)
                self.download_status_label.setText("✓ " + msg.split("\n")[0])
            else:
                self.download_status_label.setText("✗ " + msg)
        except Exception:
            pass
        try:
            if ok:
                QMessageBox.information(self, "下载完成", msg)
            else:
                QMessageBox.warning(self, "下载失败", msg)
        except Exception:
            pass
        # 下载完成后刷新版本卡片，让「启动」按钮对刚装好的实例生效
        try:
            if ok and self._all_mc_versions:
                self._show_mc_version_list(self._all_mc_versions)
        except Exception:
            pass

    # ---------- 账号与启动 ----------
    def _instance_installed(self, vid):
        vdir = Path(self.minecraft_dir) / "versions" / vid
        return (vdir / f"{vid}.json").exists() and (vdir / f"{vid}.jar").exists()

    def _on_launch_version(self, vid):
        acc = current_account()
        if not acc:
            QMessageBox.information(self, "未登录", "请先在「账号」页添加离线账号或完成微软正版登录")
            self._switch_page("账号")
            return
        if not self._instance_installed(vid):
            QMessageBox.warning(self, "无法启动", f"实例 {vid} 不完整（缺少 json 或 jar），请先重新下载")
            return
        # 检测不到 Java 时，后台自动下载内置运行环境，完成后再重试启动
        if not find_java_executable():
            self._start_java_setup(vid)
            return
        self._stop_thread("launch_thread")
        try:
            self.download_status_label.setText(f"正在启动 {vid} ...")
        except Exception:
            pass
        self.launch_thread = LaunchThread(self.minecraft_dir, vid, acc)

        def _ok(msg):
            try:
                self.download_status_label.setText("✓ " + msg)
            except Exception:
                pass
            try:
                if hasattr(self, "launch_status_label"):
                    self.launch_status_label.setText("✓ " + msg)
            except Exception:
                pass
            # 启动成功不再弹信息窗，仅在状态栏/主页提示；按设置决定是否关闭启动器
            if CONFIG.get("close_on_launch"):
                QTimer.singleShot(600, self.close)

        def _fail(msg):
            try:
                self.download_status_label.setText("✗ " + msg)
            except Exception:
                pass
            QMessageBox.warning(self, "启动失败", msg)

        self.launch_thread.started_ok.connect(_ok)
        self.launch_thread.failed.connect(_fail)
        self.launch_thread.start()

    def _start_java_setup(self, vid):
        """后台下载/解压内置 Java 运行环境；完成后重试启动。"""
        self._stop_thread("java_setup_thread")
        self._pending_launch_vid = vid
        try:
            self.download_progress_bar.setValue(0)
            self.download_status_label.setText("未检测到 Java，正在自动下载运行环境…")
        except Exception:
            pass
        try:
            if hasattr(self, "launch_status_label"):
                self.launch_status_label.setText("未检测到 Java，正在自动下载运行环境…")
        except Exception:
            pass

        self.java_setup_thread = JavaSetupThread(self)

        def _prog(text, pct):
            try:
                self.download_status_label.setText(text)
                self.download_progress_bar.setValue(pct)
            except Exception:
                pass
            try:
                if hasattr(self, "launch_status_label"):
                    self.launch_status_label.setText(text)
            except Exception:
                pass

        def _done(_java):
            try:
                self.download_progress_bar.setValue(100)
                self.download_status_label.setText("✓ Java 运行环境已就绪，正在启动…")
            except Exception:
                pass
            # 环境就绪后回到正常启动流程
            self._on_launch_version(self._pending_launch_vid)

        def _fail(msg):
            try:
                self.download_status_label.setText("✗ " + msg)
            except Exception:
                pass
            QMessageBox.warning(self, "Java 环境", f"{msg}\n你也可以手动安装 Java 21+ 后重试。")

        self.java_setup_thread.progress.connect(_prog)
        self.java_setup_thread.done.connect(_done)
        self.java_setup_thread.failed.connect(_fail)
        self.java_setup_thread.start()

    # ============ 自动更新（GitHub Releases） ============
    def _set_update_status(self, text):
        try:
            if getattr(self, "_update_status_label", None) is not None:
                self._update_status_label.setText(text)
        except Exception:
            pass
        try:
            self.download_status_label.setText(text)
        except Exception:
            pass

    def _check_updates(self, auto=False):
        """查询 GitHub 最新 Release；auto=True 为启动后静默检查，失败不弹窗。"""
        repo = str(CONFIG.get("update_repo", "") or "").strip()
        self._stop_thread("update_check_thread")
        self.update_check_thread = None
        if not repo:
            self._set_update_status("未配置更新仓库")
            if not auto:
                QMessageBox.information(self, "检查更新", "请先在下方填写 GitHub 仓库（owner/name）。")
            return
        self._set_update_status("正在检查更新…")
        th = UpdateCheckThread(repo, APP_VERSION, self)
        self.update_check_thread = th

        def _stale():
            # 已被新一次检查替换掉的旧线程，即使还有排队的信号也直接忽略
            return getattr(self, "update_check_thread", None) is not th

        def _available(info):
            if _stale():
                return
            self._update_info = info
            self._set_update_status(f"发现新版本 v{info['version']}")
            self._prompt_update(info)

        def _latest():
            if _stale():
                return
            self._set_update_status("✓ 当前已是最新版本")

        def _fail(msg):
            if _stale():
                return
            self._set_update_status("✗ " + msg)
            if not auto:
                QMessageBox.warning(self, "检查更新", msg)

        th.available.connect(_available)
        th.up_to_date.connect(_latest)
        th.failed.connect(_fail)
        th.start()

    def _prompt_update(self, info):
        notes = (info.get("notes") or "").strip()
        body = notes[:400] if notes else "点击“立即更新”下载并替换当前程序，完成后自动重启。"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("更新可用")
        box.setText(f"发现新版本 v{info['version']}\n\n{body}")
        btn_update = box.addButton("立即更新", QMessageBox.AcceptRole)
        box.addButton("稍后再说", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() == btn_update:
            self._start_update_download()

    def _start_update_download(self):
        info = self._update_info
        if not info or not info.get("url"):
            QMessageBox.warning(self, "更新", "未在 Release 中找到当前平台可下载的安装包。")
            return
        if getattr(self, "_closing", False):
            return
        old = getattr(self, "update_download_thread", None)
        if old is not None:
            # 先让旧线程收尾，避免两个下载线程同时写同一个 PCLDownloader_new.* /
            # .parts，导致更新包损坏或旧线程的完成信号误触发替换。
            self._stop_thread("update_download_thread")
            self.update_download_thread = None
            if old.isRunning():
                try:
                    still_running = not old.wait(3000)
                except Exception:
                    still_running = False
                if still_running:
                    self._set_update_status("上一轮更新下载正在停止，请稍后重试")
                    return
        sha = str(info.get("sha256") or "").strip().lower()
        version = str(info.get("version") or "").strip()
        self._set_update_status("正在下载新版本…")
        self._pending_update_sha256 = sha
        self._pending_update_version = version
        th = UpdateDownloadThread(info["url"], self, expected_sha256=sha)
        self.update_download_thread = th

        def _stale():
            return getattr(self, "update_download_thread", None) is not th

        def _prog(text, pct):
            if _stale():
                return
            self._set_update_status(text)
            try:
                self.download_progress_bar.setValue(pct)
            except Exception:
                pass

        def _done(path):
            if _stale():
                return
            self._apply_update(
                path,
                expected_sha256=sha,
                new_version=version,
            )

        def _fail(msg):
            if _stale():
                return
            self._set_update_status("✗ " + msg)
            QMessageBox.warning(self, "更新", msg)

        th.progress.connect(_prog)
        th.done.connect(_done)
        th.failed.connect(_fail)
        th.start()

    def _apply_update(self, new_exe, expected_sha256="", new_version=""):
        """等本进程退出后，用新版 exe 原地覆盖当前 exe，然后重启。

        Windows 上正在运行的 exe 被系统独占锁住，无法直接改写自己，
        所以必须借助独立更新脚本在本进程退出后完成替换。脚本通过
        CREATE_BREAKAWAY_FROM_JOB 或计划任务脱离 PyInstaller 作业对象，
        避免主进程退出时更新脚本被一起回收。
        """
        if not getattr(sys, "frozen", False):
            QMessageBox.information(self, "更新", "源码模式下不自动替换，请重新打包后分发。")
            return
        if not IS_WIN:
            QMessageBox.information(
                self, "更新",
                "当前平台暂不支持自动覆盖替换，新版本已下载到更新目录，请手动替换后重启。")
            return
        current = Path(sys.executable).resolve()
        new = Path(new_exe).resolve()
        expected_sha256 = str(expected_sha256 or "").strip().lower()
        new_version = str(new_version or "").strip()
        if not new.exists():
            # 标记指向的新包已不存在，断点失效，避免下次启动反复提示。
            clear_pending_update(UPDATE_DIR)
            QMessageBox.warning(self, "更新", "新版文件不存在，请重新下载。")
            return
        if expected_sha256:
            try:
                actual = sha256_file(new)
            except OSError as e:
                QMessageBox.warning(self, "更新", f"无法校验更新包：{str(e)[:120]}")
                return
            if actual != expected_sha256:
                # 校验失败的包不可用：清掉坏包和断点，防止下次启动继续拿它恢复。
                clear_pending_update(UPDATE_DIR)
                try:
                    new.unlink()
                except OSError:
                    pass
                QMessageBox.warning(
                    self, "更新",
                    "更新包校验失败，已停止替换。请重新下载。")
                return

        pid = os.getpid()
        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
        bat = UPDATE_DIR / "apply_update.bat"
        log = UPDATE_DIR / "apply_update.log"

        try:
            # 清理上一轮可能残留的分片/临时文件，但绝不能删除本次新包。
            new_resolved = new.resolve()
            for stale in UPDATE_DIR.glob("PCLDownloader_new*"):
                try:
                    if stale.resolve() == new_resolved:
                        continue
                    if stale.is_dir():
                        shutil.rmtree(stale, ignore_errors=True)
                    else:
                        stale.unlink()
                except Exception:
                    pass

            marker = write_pending_update(
                UPDATE_DIR, new, expected_sha256, new_version)
            try:
                with open(log, "a", encoding="ascii", errors="replace") as lf:
                    lf.write(
                        f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] "
                        f"prepare update pid={pid} version={new_version or 'unknown'}\n"
                    )
            except OSError:
                pass

            content = build_windows_update_bat(
                new_exe=new,
                current_exe=current,
                update_dir=UPDATE_DIR,
                pid=pid,
                marker_path=marker,
            )
            # 纯 ASCII 路径用 ascii 写入；路径含中文等非 ASCII 字符时改用 UTF-8
            # 写入（build_windows_update_bat 已切到 chcp 65001），绝不能 errors=replace
            # 把路径里的中文替换成 ?，否则脚本找不到 exe 必然更新失败。
            try:
                content.encode("ascii")
                bat.write_text(content, encoding="ascii")
            except UnicodeEncodeError:
                bat.write_text(content, encoding="utf-8")
            launch_mode = launch_windows_updater(bat)
            # 更新脚本已经启动，日志写入失败不能阻止关闭主程序（否则脚本会一直等 PID）。
            try:
                with open(log, "a", encoding="ascii", errors="replace") as lf:
                    lf.write(f"updater launched via {launch_mode}\n")
            except OSError:
                pass
        except Exception as e:
            QMessageBox.warning(self, "更新", f"启动更新程序失败：{str(e)[:160]}")
            return
        self.close()

    def _resume_auto_update_check(self):
        """断点标记被判定无效并清理后，恢复启动时的静默更新检查。"""
        if getattr(self, "_closing", False):
            return
        if (str(CONFIG.get("update_repo", "") or "").strip()
                and CONFIG.get("auto_update_check", True)):
            QTimer.singleShot(300, lambda: self._check_updates(auto=True))

    def _schedule_pending_update_recovery(self):
        """启动时发现上次更新未完成，提示用户继续替换。"""
        if not getattr(sys, "frozen", False) or not IS_WIN:
            # 源码模式/非 Windows 不会走替换流程：若遗留了断点标记，
            # 不能因此吞掉启动时的静默更新检查。
            self._resume_auto_update_check()
            return
        try:
            marker = read_pending_update(UPDATE_DIR)
            if not marker:
                return
            new = Path(str(marker.get("path") or ""))
            if not new.is_file():
                clear_pending_update(UPDATE_DIR)
                self._resume_auto_update_check()
                return
            expected = str(marker.get("sha256") or "").strip().lower()
            if expected:
                try:
                    if sha256_file(new) != expected:
                        # 新包已损坏/被篡改：清掉标记与坏包，回到正常更新检查。
                        clear_pending_update(UPDATE_DIR)
                        try:
                            new.unlink()
                        except OSError:
                            pass
                        self._resume_auto_update_check()
                        return
                except OSError:
                    return
            current = Path(sys.executable).resolve()
            if current.is_file() and files_identical(current, new):
                # 新包其实已经替换成功，只是脚本没来得及清理。
                clear_pending_update(UPDATE_DIR)
                try:
                    new.unlink()
                except OSError:
                    pass
                self._resume_auto_update_check()
                return
            if marker.get("dismissed"):
                # 用户上次选了“稍后”：本次不再弹恢复提示，但要恢复启动时的静默
                # 更新检查（与原始行为一致），否则自动检查会被永久跳过。
                self._resume_auto_update_check()
                return
            QTimer.singleShot(
                500, lambda: self._prompt_pending_update(new, marker))
        except Exception:
            pass

    def _prompt_pending_update(self, new_exe, marker):
        if getattr(self, "_closing", False):
            return
        version = str(marker.get("version") or "").strip()
        text = "检测到上次更新包已下载，但替换没有完成。"
        if version:
            text += f"\n目标版本：v{version}"
        text += "\n\n是否立即完成覆盖并重启？"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("继续完成更新")
        box.setText(text)
        btn_yes = box.addButton("立即完成更新", QMessageBox.AcceptRole)
        box.addButton("稍后", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() == btn_yes:
            self._apply_update(
                new_exe,
                expected_sha256=str(marker.get("sha256") or ""),
                new_version=version,
            )
        else:
            mark_pending_dismissed(UPDATE_DIR)

    @staticmethod
    def _account_badge(acc):
        if acc.get("type") == "microsoft":
            return "正版", "#0078D7"
        return "离线", "#8A6D3B"

    # ---------- 启动器主页 ----------
    def _installed_instances(self):
        vdir = Path(self.minecraft_dir) / "versions"
        out = []
        if not vdir.is_dir():
            return out
        try:
            entries = sorted(vdir.iterdir())
        except (OSError, PermissionError):
            return out
        for d in entries:
            try:
                if d.is_dir() and (d / f"{d.name}.json").exists() and (d / f"{d.name}.jar").exists():
                    out.append(d.name)
            except OSError:
                continue
        return out

    def _show_launcher(self):
        self._clear_results()
        page = _LauncherPage()
        page.setStyleSheet("background: transparent;")
        root = QVBoxLayout(page)
        root.setContentsMargins(32, 28, 32, 26)
        root.setSpacing(16)

        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        title_icon = QLabel()
        title_icon.setPixmap(mc_block_pixmap("grass", 28, 235))
        title_row.addWidget(title_icon)
        title = QLabel("启动器")
        title.setStyleSheet(f"font-size: 20px; font-weight: bold; color: {TEXT_PRIMARY};")
        title_row.addWidget(title)
        title_row.addStretch()
        root.addLayout(title_row)

        # 居中主卡片
        hero, hl = self._settings_card("选择版本并启动")
        hero.setMaximumWidth(760)

        acc = current_account()
        # 账号行
        acc_row = QHBoxLayout()
        acc_row.setSpacing(12)
        avatar = QLabel((acc.get("name") or "?")[:1].upper() if acc else "?")
        avatar.setFixedSize(46, 46)
        avatar.setAlignment(Qt.AlignCenter)
        avatar.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_DARK});"
            f"color: white; border-radius: 23px; font-size: 19px; font-weight: bold;")
        acc_row.addWidget(avatar)
        acc_col = QVBoxLayout()
        acc_col.setSpacing(2)
        if acc:
            badge_text, badge_color = self._account_badge(acc)
            nm = QLabel(acc.get("name") or "未命名")
            nm.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {TEXT_PRIMARY};")
            sub = QLabel(f"{badge_text}账号 · {str(acc.get('uuid'))[:13]}…")
            sub.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            acc_col.addWidget(nm)
            acc_col.addWidget(sub)
        else:
            nm = QLabel("尚未登录账号")
            nm.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {TEXT_PRIMARY};")
            sub = QLabel("离线账号可直接进入游戏；微软账号可正版联机")
            sub.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            acc_col.addWidget(nm)
            acc_col.addWidget(sub)
        acc_row.addLayout(acc_col)
        acc_row.addStretch()
        manage_acc = QPushButton("管理账号")
        manage_acc.setFixedHeight(30)
        manage_acc.setCursor(QCursor(Qt.PointingHandCursor))
        manage_acc.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR}; border: 1px solid {PRIMARY_COLOR};
                border-radius: 8px; padding: 0 14px; font-size: 12px; }}
            QPushButton:hover {{ background: {NAV_SELECTED}; }}
            QPushButton:pressed {{ background: {NAV_HOVER}; }}
        """)
        manage_acc.clicked.connect(lambda: self._switch_page("账号"))
        acc_row.addWidget(manage_acc)
        hl.addLayout(acc_row)

        # 版本选择行
        ver_row = QHBoxLayout()
        ver_row.setSpacing(10)
        ver_lb = QLabel("已装版本")
        ver_lb.setFixedWidth(72)
        ver_lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        ver_row.addWidget(ver_lb)
        self.launcher_version_combo = QComboBox()
        self.launcher_version_combo.setFixedHeight(32)
        self.launcher_version_combo.setStyleSheet(f"""
            QComboBox {{ border: 1px solid {BORDER_COLOR}; border-radius: 8px; padding: 2px 10px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; font-size: 12px; }}
            QComboBox:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
            QComboBox QAbstractItemView {{ background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                selection-background-color: {PRIMARY_COLOR}; selection-color: white; }}
        """)
        inst = self._installed_instances()
        if inst:
            for v in inst:
                self.launcher_version_combo.addItem(v, v)
        else:
            self.launcher_version_combo.addItem("（暂无已安装版本）", "")
        # 回显并持久化当前游戏版本：资源页顶部版本栏默认与它一致
        active = str(CONFIG.get("active_version") or "")
        if active and self.launcher_version_combo.findData(active) >= 0:
            self.launcher_version_combo.setCurrentIndex(self.launcher_version_combo.findData(active))

        def _remember_version(_i=None):
            v = self.launcher_version_combo.currentData()
            if v and CONFIG.get("active_version") != v:
                CONFIG["active_version"] = v
                save_config()
                # 同步资源页顶部版本栏，使两处选择始终一致
                try:
                    if hasattr(self, "version_combo") and self.version_combo.findData(v) >= 0:
                        self.version_combo.setCurrentIndex(self.version_combo.findData(v))
                except Exception:
                    pass

        self.launcher_version_combo.currentIndexChanged.connect(_remember_version)
        ver_row.addWidget(self.launcher_version_combo, 1)
        hl.addLayout(ver_row)

        # 内存方案摘要（自动按整机推荐 / 手动固定档位）
        _total = detect_physical_memory_mb()
        if CONFIG.get("memory_mode", "auto") == "auto":
            _mem_use = recommend_memory_mb(_total)
            mem_text = f"内存方案：智能推荐 {_mem_use} MB（整机约 {round(_total / 1024, 1)} GB）"
        else:
            _mem_use = cfg_int("memory_mb", 2048, 512, 16384)
            mem_text = f"内存方案：手动 {_mem_use} MB（整机约 {round(_total / 1024, 1)} GB）"
        mem_lb = QLabel(mem_text)
        mem_lb.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        hl.addWidget(mem_lb)

        # 状态 + 启动按钮
        action_row = QHBoxLayout()
        action_row.setSpacing(12)
        self.launch_status_label = QLabel("选择版本后点击启动")
        self.launch_status_label.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        action_row.addWidget(self.launch_status_label)
        action_row.addStretch()
        launch_btn = QPushButton("启动游戏")
        launch_btn.setFixedHeight(42)
        launch_btn.setCursor(QCursor(Qt.PointingHandCursor))
        launch_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_DARK});
                color: white; border: 1px solid {glass_btn_border()}; border-radius: 12px; padding: 0 28px;
                font-size: 15px; font-weight: 700;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
            QPushButton:pressed {{ background: {PRIMARY_DARK}; }}
        """)
        launch_btn.clicked.connect(self._launch_from_home)
        # 仅在可点击（已安装版本）时呼吸发光，禁用态保持安静
        if CONFIG.get("launch_glow", True) and motion_enabled() and launch_btn.isEnabled():
            apply_breathing_glow(launch_btn)
        action_row.addWidget(launch_btn)
        hl.addLayout(action_row)
        root.addWidget(hero)
        page.anchor = hero

        # 底部提示卡
        tip_card, tl = self._settings_card("快捷入口")
        tip_card.setMaximumWidth(760)
        tip_row = QHBoxLayout()
        tip_text = QLabel("需要安装新版本或 MOD / 光影 / 材质包？前往左侧对应页面下载，装好后回到本页启动。")
        tip_text.setWordWrap(True)
        tip_text.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        tip_row.addWidget(tip_text)
        tip_row.addStretch()
        go_dl = QPushButton("去下载版本")
        go_dl.setFixedHeight(30)
        go_dl.setCursor(QCursor(Qt.PointingHandCursor))
        go_dl.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR}; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 14px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; background: {NAV_SELECTED}; }}
            QPushButton:pressed {{ background: {NAV_HOVER}; }}
        """)
        go_dl.clicked.connect(lambda: self._switch_page("游戏版本"))
        tip_row.addWidget(go_dl)
        tl.addLayout(tip_row)
        root.addWidget(tip_card)

        root.addStretch()
        self.results_layout.addWidget(page)
        self.results_layout.addStretch()
        QTimer.singleShot(60, page._place)
        QTimer.singleShot(320, page._place)
        self._fade_in()

    def _launch_from_home(self):
        vid = self.launcher_version_combo.currentData() if hasattr(self, "launcher_version_combo") else ""
        if not vid:
            QMessageBox.information(self, "提示", "还没有已安装的版本，请先在「游戏版本」下载")
            self._switch_page("游戏版本")
            return
        self._on_launch_version(vid)

    def _show_accounts(self):
        self._clear_results()
        page = QWidget()
        page.setStyleSheet(f"background: {container_bg()};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 26, 32, 26)
        layout.setSpacing(14)

        title = QLabel("账号与登录")
        title.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(title)

        data = load_accounts()
        current = find_account(data.get("current", ""))
        if current is None and data["accounts"]:
            current = data["accounts"][0]

        # ---------- 当前账号卡片 ----------
        cur_card, cur_lay = self._settings_card("当前账号")
        if current:
            badge_text, badge_color = self._account_badge(current)
            head = QHBoxLayout()
            head.setSpacing(14)
            avatar = QLabel((current.get("name") or "?")[:1].upper())
            avatar.setFixedSize(48, 48)
            avatar.setAlignment(Qt.AlignCenter)
            avatar.setStyleSheet(
                f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_DARK});"
                f"color: white; border-radius: 24px; font-size: 20px; font-weight: bold;")
            head.addWidget(avatar)
            col = QVBoxLayout()
            col.setSpacing(2)
            name_row = QHBoxLayout()
            name_lb = QLabel(current.get("name") or "未命名")
            name_lb.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {TEXT_PRIMARY};")
            name_row.addWidget(name_lb)
            badge = QLabel(badge_text)
            badge.setStyleSheet(
                f"background: {badge_color}1E; color: {badge_color}; border-radius: {RADIUS_XS}px;"
                f"padding: 2px 8px; font-size: 10px; font-weight: bold;")
            name_row.addWidget(badge)
            name_row.addStretch()
            col.addLayout(name_row)
            uuid_lb = QLabel(f"UUID：{(current.get('uuid') or '')}")
            uuid_lb.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            col.addWidget(uuid_lb)
            head.addLayout(col)
            head.addStretch()
            cur_lay.addLayout(head)
        else:
            hint = QLabel("尚未登录账号。可直接添加离线账号进入游戏，或使用微软账号完成正版登录。")
            hint.setWordWrap(True)
            hint.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
            cur_lay.addWidget(hint)
        layout.addWidget(cur_card)

        # ---------- 账号列表 ----------
        list_card, list_lay = self._settings_card("本地账号")
        if not data["accounts"]:
            empty = QLabel("暂无账号")
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
            list_lay.addWidget(empty)
        for acc in data["accounts"]:
            row = QHBoxLayout()
            row.setSpacing(10)
            badge_text, badge_color = self._account_badge(acc)
            radio = QRadioButton()
            radio.setChecked(str(acc.get("uuid")) == str((current or {}).get("uuid")))
            radio.toggled.connect(lambda _, u=acc.get("uuid"): self._pick_account(u))
            row.addWidget(radio)
            nm = QLabel(acc.get("name") or "未命名")
            nm.setStyleSheet(f"font-size: 13px; color: {TEXT_PRIMARY}; font-weight: 600;")
            row.addWidget(nm)
            bd = QLabel(badge_text)
            bd.setStyleSheet(
                f"background: {badge_color}1E; color: {badge_color}; border-radius: {RADIUS_XS}px;"
                f"padding: 2px 8px; font-size: 10px;")
            row.addWidget(bd)
            row.addStretch()
            u_short = str(acc.get("uuid") or "")[:8]
            ul = QLabel(u_short)
            ul.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            row.addWidget(ul)
            del_btn = QPushButton("删除")
            del_btn.setFixedHeight(28)
            del_btn.setCursor(QCursor(Qt.PointingHandCursor))
            del_btn.setStyleSheet(f"""
                QPushButton {{ background: {glass_btn_bg()}; color: #C50F1F; border: 1px solid #E8B4B8;
                    border-radius: 6px; padding: 0 12px; font-size: 11px; }}
                QPushButton:hover {{ background: #FCE7E7; }}
            """)
            del_btn.clicked.connect(lambda _, u=acc.get("uuid"): self._delete_account(u))
            row.addWidget(del_btn)
            list_lay.addLayout(row)
        layout.addWidget(list_card)

        # ---------- 添加离线账号 ----------
        off_card, off_lay = self._settings_card("离线登录（无需联网验证）")
        off_row = QHBoxLayout()
        self.offline_name_input = QLineEdit()
        self.offline_name_input.setPlaceholderText("输入游戏昵称（2-16 位中英文/数字/下划线）")
        self.offline_name_input.setFixedHeight(32)
        self.offline_name_input.setStyleSheet(f"""
            QLineEdit {{ border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_SM}px; padding: 0 12px;
                font-size: 12px; background: {input_surface_bg()}; color: {TEXT_PRIMARY}; }}
            QLineEdit:focus {{ border: 1px solid {PRIMARY_COLOR}; background: {input_surface_bg()}; }}
        """)
        off_row.addWidget(self.offline_name_input, 1)
        add_off_btn = QPushButton("添加离线账号")
        add_off_btn.setFixedHeight(32)
        add_off_btn.setCursor(QCursor(Qt.PointingHandCursor))
        add_off_btn.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_COLOR});
                color: white; border: 1px solid {glass_btn_border()}; border-radius: 8px; padding: 0 16px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        add_off_btn.clicked.connect(self._add_offline_account)
        off_row.addWidget(add_off_btn)
        off_lay.addLayout(off_row)
        layout.addWidget(off_card)

        # ---------- 微软正版 ----------
        ms_card, ms_lay = self._settings_card("微软正版登录")
        ms_tip = QLabel("通过设备码授权登录微软账号，获取正版会话令牌；登录态会在本机加密保存，下次启动自动续期。")
        ms_tip.setWordWrap(True)
        ms_tip.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        ms_lay.addWidget(ms_tip)
        ms_btn_row = QHBoxLayout()
        ms_btn = QPushButton("打开微软正版登录")
        ms_btn.setFixedHeight(34)
        ms_btn.setCursor(QCursor(Qt.PointingHandCursor))
        ms_btn.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_DARK});
                color: white; border: 1px solid {glass_btn_border()}; border-radius: 8px; padding: 0 20px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        ms_btn.clicked.connect(self._open_ms_login)
        apply_btn(ms_btn, "info", radius=10, padding="0 18px", font_size=13)
        ms_btn_row.addWidget(ms_btn)
        ms_btn_row.addStretch()
        ms_lay.addLayout(ms_btn_row)
        layout.addWidget(ms_card)

        layout.addStretch()
        self.results_layout.addWidget(page)
        self.results_layout.addStretch()
        self._fade_in()

    def _pick_account(self, uuid_str):
        select_account(uuid_str)

    def _delete_account(self, uuid_str):
        acc = find_account(uuid_str)
        if acc is None:
            return
        confirm = QMessageBox.question(
            self, "删除账号", f"确定删除账号「{acc.get('name')}」吗？",
            QMessageBox.Yes | QMessageBox.No)
        if confirm != QMessageBox.Yes:
            return
        remove_account(uuid_str)
        self._show_accounts()

    def _add_offline_account(self):
        try:
            acc = make_offline_account(self.offline_name_input.text())
            upsert_account(acc)
            QMessageBox.information(self, "已添加", f"离线账号「{acc['name']}」已就绪")
            self._show_accounts()
        except AuthError as e:
            QMessageBox.warning(self, "无法添加", str(e))

    def _open_ms_login(self):
        self._stop_thread("ms_login_thread")
        dialog = QDialog(self)
        dialog.setWindowTitle("微软正版登录")
        dialog.setFixedSize(460, 430)
        dialog.setStyleSheet(
            f"background: {overlay_surface_bg()}; border: 1px solid {BORDER_COLOR};"
            f" border-radius: {RADIUS_PANEL}px;")
        dl = QVBoxLayout(dialog)
        dl.setContentsMargins(24, 22, 24, 22)
        dl.setSpacing(14)

        t = QLabel("微软账号授权登录")
        t.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {TEXT_PRIMARY};")
        dl.addWidget(t)

        step = QLabel("① 在浏览器打开登录页 ② 输入下方短码 ③ 完成登录后自动返回")
        step.setWordWrap(True)
        step.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        dl.addWidget(step)

        code_box = QFrame()
        code_box.setStyleSheet(f"background: {card_surface_bg()}; border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_MD}px;")
        cb = QVBoxLayout(code_box)
        cb.setContentsMargins(18, 16, 18, 16)
        self._ms_code_label = QLabel("等待获取授权码…")
        self._ms_code_label.setAlignment(Qt.AlignCenter)
        self._ms_code_label.setStyleSheet(
            f"font-size: 26px; font-weight: bold; letter-spacing: 6px; color: {PRIMARY_COLOR};")
        cb.addWidget(self._ms_code_label)
        self._ms_url_label = QLabel("")
        self._ms_url_label.setAlignment(Qt.AlignCenter)
        self._ms_url_label.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        cb.addWidget(self._ms_url_label)
        dl.addWidget(code_box)

        open_btn = QPushButton("在浏览器打开登录页")
        open_btn.setFixedHeight(32)
        open_btn.setCursor(QCursor(Qt.PointingHandCursor))
        open_btn.setEnabled(False)
        open_btn.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {PRIMARY_HOVER},stop:1 {PRIMARY_COLOR});
                color: white; border: 1px solid {glass_btn_border()}; border-radius: 8px; font-size: 12px; font-weight: 600; }}
            QPushButton:disabled {{ background: {DISABLED_BTN}; }}
        """)
        dl.addWidget(open_btn)

        self._ms_status = QLabel("正在向微软申请授权码…")
        self._ms_status.setWordWrap(True)
        self._ms_status.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        dl.addWidget(self._ms_status)
        dl.addStretch()

        cancel_btn = QPushButton("取消")
        cancel_btn.setFixedHeight(30)
        cancel_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {TEXT_PRIMARY}; border: 1px solid {glass_btn_border()};
                border-radius: 8px; font-size: 12px; }}
        """)

        def _cancel():
            self._stop_thread("ms_login_thread")
            dialog.reject()

        cancel_btn.clicked.connect(_cancel)
        dialog.rejected.connect(lambda: self._stop_thread("ms_login_thread"))
        dl.addWidget(cancel_btn)

        self._ms_dialog = dialog
        self.ms_login_thread = MSLoginThread()

        def _ready(device):
            try:
                code = device.get("user_code", "")
                uri = device.get("verification_uri", "https://www.microsoft.com/link")
                self._ms_code_label.setText(code)
                self._ms_url_label.setText(uri)
                open_btn.setEnabled(True)
                open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(uri)))
                self._ms_status.setText("等待你在浏览器完成授权（15 分钟内有效）…")
            except Exception:
                pass

        def _done(acc):
            try:
                upsert_account(acc)
                dialog.accept()
                self._ms_dialog = None
                QMessageBox.information(self, "登录成功", f"欢迎，{acc.get('name')}")
                self._show_accounts()
            except Exception:
                pass

        def _fail(msg):
            self._ms_status.setText("✗ " + msg)
            self._ms_status.setStyleSheet(f"font-size: 12px; color: #C50F1F;")

        self.ms_login_thread.code_ready.connect(_ready)
        self.ms_login_thread.done.connect(_done)
        self.ms_login_thread.failed.connect(_fail)
        self.ms_login_thread.start()
        dialog.exec()

    # ---------- 存档管理页 ----------
    # ============ 截图管理 ============
    def _shot_card_style(self):
        return (f"QFrame#settingsCard {{ background: {card_surface_bg()}; "
                f"border: 1px solid {BORDER_COLOR}; border-radius: 14px; }}")

    def _show_screenshots(self):
        self._clear_results()
        page = QWidget()
        page.setStyleSheet(f"background: {container_bg()};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("截图管理")
        title.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(title)

        shot_dir = Path(self.minecraft_dir) / "screenshots"
        top = QHBoxLayout()
        top.setSpacing(10)
        dir_lb = QLabel(f"截图目录：{shot_dir}")
        dir_lb.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        top.addWidget(dir_lb, 1)
        refresh_btn = self._save_btn("刷新", self._show_screenshots)
        open_dir_btn = self._save_btn(
            "打开文件夹", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(shot_dir))))
        top.addWidget(refresh_btn)
        top.addWidget(open_dir_btn)
        layout.addLayout(top)

        shots = []
        try:
            if shot_dir.exists():
                for f in shot_dir.iterdir():
                    if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg"):
                        st = f.stat()
                        shots.append((f, st.st_mtime, st.st_size))
        except Exception:
            pass
        shots.sort(key=lambda x: x[1], reverse=True)

        if not shots:
            empty = QLabel("未找到截图：在游戏中按 F2 截图后，截图会保存在此目录。")
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px; padding: 40px 0;")
            layout.addWidget(empty)
            self.results_layout.addWidget(page)
            return

        grid = QGridLayout()
        grid.setSpacing(12)
        cols = 3
        for idx, (f, mtime, size) in enumerate(shots):
            card = QFrame()
            card.setObjectName("settingsCard")
            card.setStyleSheet(self._shot_card_style())
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 12, 12, 12)

            thumb = QLabel()
            thumb.setFixedHeight(130)
            thumb.setAlignment(Qt.AlignCenter)
            # 解码阶段就按缩略图尺寸降采样，避免把整张大截图（数 MB 位图）读进内存
            pm = QPixmap()
            try:
                from PySide6.QtGui import QImageReader
                reader = QImageReader(str(f))
                reader.setAutoTransform(True)
                orig_size = reader.size()
                if orig_size.isValid() and (orig_size.width() > 240 or orig_size.height() > 130):
                    reader.setScaledSize(orig_size.scaled(240, 130, Qt.KeepAspectRatio))
                img = reader.read()
                if not img.isNull():
                    pm = QPixmap.fromImage(img)
            except Exception:
                pm = QPixmap(str(f))
            if not pm.isNull():
                thumb.setPixmap(pm)
            else:
                thumb.setText("（图片无法预览）")
            cl.addWidget(thumb)

            name_lb = QLabel(f.name)
            name_lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
            name_lb.setToolTip(str(f))
            cl.addWidget(name_lb)
            meta = QLabel(f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(mtime))} · {human_size(size)}")
            meta.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            cl.addWidget(meta)

            btns = QHBoxLayout()
            btns.setSpacing(8)
            open_b = self._save_btn(
                "查看", lambda _=False, p=f: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))))
            del_b = self._save_btn("删除", lambda _=False, p=f: self._delete_screenshot(p))
            btns.addWidget(open_b)
            btns.addWidget(del_b)
            cl.addLayout(btns)
            grid.addWidget(card, idx // cols, idx % cols)
        layout.addLayout(grid)
        layout.addStretch()
        self.results_layout.addWidget(page)

    def _delete_screenshot(self, path):
        try:
            ans = QMessageBox.question(
                self, "删除截图", f"确定删除截图「{path.name}」吗？此操作不可恢复。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            path.unlink()
            self._show_screenshots()
        except Exception as e:
            QMessageBox.warning(self, "删除失败", f"无法删除：{e}")

    # ============ 版本管理（版本隔离瘦身） ============
    def _show_version_manager(self):
        self._clear_results()
        page = QWidget()
        page.setStyleSheet(f"background: {container_bg()};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("版本管理")
        title.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(title)
        tip = QLabel("列出本机已下载的游戏版本（版本隔离），可查看占用空间并清理不再使用的版本；"
                     "删除前请确认没有存档或 MOD 依赖它。删除版本不会动你的存档与 MOD 文件。")
        tip.setWordWrap(True)
        tip.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        layout.addWidget(tip)

        versions_path = Path(self.minecraft_dir) / "versions"
        # 只做轻量的目录枚举（不递归），真正的体积统计放到后台线程：
        # 一个装了上百个 MOD 的版本目录有几万个文件，主线程递归 stat 会让界面卡死数秒。
        rows = []
        try:
            if versions_path.exists():
                for vdir in sorted(versions_path.iterdir()):
                    if not vdir.is_dir():
                        continue
                    jf = vdir / f"{vdir.name}.json"
                    if not jf.exists():
                        continue
                    try:
                        mtime = jf.stat().st_mtime
                    except OSError:
                        mtime = 0
                    rows.append((vdir, mtime))
        except Exception:
            pass

        if not rows:
            empty = QLabel("本机还没有已下载的游戏版本，可在「游戏版本」页下载。")
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px; padding: 40px 0;")
            layout.addWidget(empty)
            self.results_layout.addWidget(page)
            return

        summary = QLabel(f"共 {len(rows)} 个版本，正在统计占用空间…")
        summary.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY}; font-weight: 600;")
        layout.addWidget(summary)

        size_labels = {}
        for vdir, mtime in rows:
            card = QFrame()
            card.setObjectName("settingsCard")
            card.setStyleSheet(self._shot_card_style())
            cl = QVBoxLayout(card)
            row = QHBoxLayout()
            row.setSpacing(10)
            info = QLabel(f"{vdir.name}\n统计中… · {time.strftime('%Y-%m-%d', time.localtime(mtime))}")
            info.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
            size_labels[str(vdir)] = (info, vdir.name, mtime)
            row.addWidget(info, 1)
            open_b = self._save_btn(
                "打开目录", lambda _=False, p=vdir: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))))
            del_b = self._save_btn("删除版本", lambda _=False, p=vdir: self._delete_version(p))
            row.addWidget(open_b)
            row.addWidget(del_b)
            cl.addLayout(row)
            layout.addWidget(card)
        layout.addStretch()
        self.results_layout.addWidget(page)

        # 后台逐个统计，每算完一个就回填，用户不用等全部算完
        self._start_version_size_scan(size_labels, summary)

    def _start_version_size_scan(self, size_labels, summary):
        """后台统计各版本目录体积，边算边回填到对应标签。"""
        self._stop_thread("ver_size_thread")

        class _SizeScanThread(QThread):
            one = Signal(str, int)
            done = Signal(int, int)

            def __init__(self, targets):
                super().__init__()
                self._targets = targets   # [(path_str, name, mtime)]

            def run(self):
                total = 0
                count = 0
                for path_str, _name, _mtime in self._targets:
                    if self.isInterruptionRequested():
                        return
                    sz = dir_size(path_str)
                    total += sz
                    count += 1
                    self.one.emit(path_str, sz)
                self.done.emit(count, total)

        targets = [(p, n, m) for p, (lab, n, m) in size_labels.items()]
        th = _SizeScanThread(targets)

        def _fill(path_str, sz):
            rec = size_labels.get(path_str)
            if not rec:
                return
            lab, name, mtime = rec
            try:
                lab.setText(f"{name}\n{human_size(sz)} · {time.strftime('%Y-%m-%d', time.localtime(mtime))}")
            except RuntimeError:
                pass

        def _finish(count, total):
            try:
                summary.setText(f"共 {count} 个版本，占用 {human_size(total)}")
            except RuntimeError:
                pass

        th.one.connect(_fill)
        th.done.connect(_finish)
        self.ver_size_thread = th
        th.start()

    def _delete_version(self, vdir):
        try:
            ans = QMessageBox.warning(
                self, "删除版本",
                f"确定删除版本「{vdir.name}」吗？\n将移除该版本的客户端文件、依赖库与配置；存档和 MOD 不受影响。此操作不可恢复。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            shutil.rmtree(vdir, ignore_errors=True)
            if hasattr(self, "_load_versions"):
                try:
                    self._load_versions()
                except Exception:
                    pass
            self._show_version_manager()
        except Exception as e:
            QMessageBox.warning(self, "删除失败", f"无法删除：{e}")

    # ===================== 实例时间机器（UI） =====================
    def _backup_current_vid(self):
        try:
            return self._backup_vid_combo.currentText().strip()
        except Exception:
            return ""

    def _backup_set_busy(self, busy):
        try:
            for b in getattr(self, "_backup_buttons", []):
                b.setEnabled(not busy)
            self._backup_progress.setVisible(busy)
            if not busy:
                self._backup_progress.setValue(0)
        except Exception:
            pass

    def _backup_refresh_instances(self):
        combo = getattr(self, "_backup_vid_combo", None)
        if combo is None:
            return
        cur = combo.currentText()
        vids = self._installed_instances()
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(vids)
        if cur in vids:
            combo.setCurrentText(cur)
        combo.blockSignals(False)
        self._backup_refresh_list()

    def _backup_refresh_list(self):
        layout = getattr(self, "_backup_list", None)
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        vid = self._backup_current_vid()
        if not vid:
            empty = QLabel("本机还没有已下载的游戏实例。请先在「游戏版本」下载版本，再创建快照。")
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px; padding: 30px 0;")
            layout.addWidget(empty)
            return
        snaps = list_snapshots(vid)
        if not snaps:
            empty = QLabel("还没有快照。建议在安装大型 MOD 整合、升级版本或改动存档前创建一个。")
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px; padding: 30px 0;")
            layout.addWidget(empty)
            return
        for info in snaps:
            m = info.get("manifest") or {}
            card = QFrame()
            card.setObjectName("settingsCard")
            card.setStyleSheet(self._shot_card_style())
            cl = QVBoxLayout(card)
            cl.setSpacing(8)
            top = QHBoxLayout()
            title = QLabel(
                f"{m.get('created_str', '')}　{m.get('label', '手动快照')}"
                + ("　<span style='color:%s'>[完整]</span>" % PRIMARY_COLOR if m.get("full") else "")
            )
            title.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {TEXT_PRIMARY};")
            title.setTextFormat(Qt.RichText)
            top.addWidget(title, 1)
            size_lb = QLabel(
                f"{m.get('files', 0)} 个文件 · 逻辑 {human_size(m.get('logical_bytes', 0))}"
                f" · 实际 {human_size(m.get('disk_bytes', 0))}"
            )
            size_lb.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            top.addWidget(size_lb)
            cl.addLayout(top)
            if m.get("parent"):
                inc = QLabel(f"增量快照，未变化文件硬链接自：{m.get('parent')}")
                inc.setStyleSheet(f"font-size: 10px; color: {TEXT_SECONDARY};")
                cl.addWidget(inc)
            btns = QHBoxLayout()
            restore_b = self._save_btn("恢复此快照", lambda _=False, i=info: self._backup_restore(i))
            export_b = self._save_btn("导出 ZIP", lambda _=False, i=info: self._backup_export_snap(i))
            del_b = self._save_btn("删除", lambda _=False, i=info: self._backup_delete(i))
            btns.addWidget(restore_b)
            btns.addWidget(export_b)
            btns.addWidget(del_b)
            btns.addStretch()
            cl.addLayout(btns)
            layout.addWidget(card)

    def _backup_start(self, worker, action):
        self._backup_worker = worker
        worker.progress.connect(self._backup_on_progress)
        worker.done.connect(lambda r: self._backup_on_done(r, action))
        worker.failed.connect(lambda e: self._backup_on_failed(e, action))
        worker.start()

    def _backup_on_progress(self, pct, msg):
        try:
            self._backup_progress.setValue(pct)
            self._backup_status.setText(msg)
        except Exception:
            pass

    def _backup_on_done(self, result, action):
        self._backup_set_busy(False)
        try:
            self._backup_status.setText("操作完成")
        except Exception:
            pass
        w = getattr(self, "_backup_worker", None)
        if w is not None:
            try:
                w.deleteLater()
            except Exception:
                pass
            self._backup_worker = None
        try:
            if action == "create":
                m = result.get("manifest", {})
                QMessageBox.information(
                    self, "快照已创建",
                    f"已保存快照「{m.get('label', '')}」\n"
                    f"{m.get('files', 0)} 个文件，实际占用 {human_size(m.get('disk_bytes', 0))}。")
            elif action == "restore":
                QMessageBox.information(
                    self, "恢复完成",
                    f"已恢复 {result.get('restored', 0)} 个文件。\n"
                    f"恢复前的安全快照已自动创建，可在时间线中找回。")
            elif action in ("export_snap", "export_instance"):
                QMessageBox.information(
                    self, "导出完成",
                    f"已导出 {result.get('files', 0)} 个文件到：\n{result.get('zip', '')}")
            elif action == "import":
                QMessageBox.information(self, "导入完成", "备份包已导入，可在时间线中查看并恢复。")
            self._backup_refresh_list()
        except Exception:
            pass

    def _backup_on_failed(self, err, action):
        self._backup_set_busy(False)
        try:
            self._backup_status.setText("操作失败")
        except Exception:
            pass
        w = getattr(self, "_backup_worker", None)
        if w is not None:
            try:
                w.deleteLater()
            except Exception:
                pass
            self._backup_worker = None
        try:
            QMessageBox.critical(self, "备份操作失败", f"{action} 失败：\n\n{err[-1200:]}")
        except Exception:
            pass

    def _backup_create(self):
        vid = self._backup_current_vid()
        if not vid:
            QMessageBox.information(self, "无法创建快照", "请先选择一个已安装的游戏实例。")
            return
        vdir = Path(self.minecraft_dir) / "versions" / vid
        if not vdir.is_dir():
            QMessageBox.warning(self, "实例不存在", f"找不到实例目录：\n{vdir}")
            return
        label = self._backup_label_edit.text().strip()
        full = self._backup_full_chk.isChecked()
        CONFIG["backup_full"] = full
        save_config()
        self._backup_set_busy(True)
        self._backup_status.setText("正在创建快照…")
        self._backup_start(
            BackupWorker("create", vdir=str(vdir), vid=vid, label=label, full=full),
            "create")

    def _backup_restore(self, info):
        vid = self._backup_current_vid()
        if not vid:
            return
        vdir = Path(self.minecraft_dir) / "versions" / vid
        purge = self._backup_purge_chk.isChecked()
        m = info.get("manifest") or {}
        extra = ("\n\n将删除快照中不存在的 MOD/存档等用户文件（仅在用户数据目录内）。"
                 if purge else "\n\n快照之外新增的 MOD、存档会保留，不会被删除。")
        ans = QMessageBox.warning(
            self, "恢复快照",
            f"确定把实例「{vid}」恢复到 {m.get('created_str', '该快照')} 吗？\n"
            f"恢复前会自动创建一个安全快照，当前文件不会丢失。{extra}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        self._backup_set_busy(True)
        self._backup_status.setText("正在恢复（含恢复前自动备份）…")
        self._backup_start(
            BackupWorker("restore", vdir=str(vdir), snap_dir=info["path"],
                          delete_extra=purge),
            "restore")

    def _backup_delete(self, info):
        m = info.get("manifest") or {}
        ans = QMessageBox.warning(
            self, "删除快照",
            f"确定删除快照「{m.get('created_str', '')} {m.get('label', '')}」吗？\n"
            "删除后不可恢复（不影响当前游戏文件）。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        try:
            shutil.rmtree(info["path"], ignore_errors=True)
        except Exception as e:
            QMessageBox.warning(self, "删除失败", str(e))
        self._backup_refresh_list()

    def _backup_export_snap(self, info):
        vid = self._backup_current_vid()
        default = f"PCL备份_{vid}_{time.strftime('%Y%m%d-%H%M%S')}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "导出快照 ZIP", default, "ZIP 压缩包 (*.zip)")
        if not path:
            return
        self._backup_set_busy(True)
        self._backup_status.setText("正在打包快照…")
        self._backup_start(
            BackupWorker("export_snap", snap_dir=info["path"], out_zip=path),
            "export_snap")

    def _backup_export_instance(self):
        vid = self._backup_current_vid()
        if not vid:
            QMessageBox.information(self, "无法导出", "请先选择一个游戏实例。")
            return
        vdir = Path(self.minecraft_dir) / "versions" / vid
        default = f"PCL实例数据_{vid}_{time.strftime('%Y%m%d-%H%M%S')}.zip"
        path, _ = QFileDialog.getSaveFileName(self, "导出当前实例数据", default, "ZIP 压缩包 (*.zip)")
        if not path:
            return
        full = self._backup_full_chk.isChecked()
        self._backup_set_busy(True)
        self._backup_status.setText("正在打包实例数据…")
        self._backup_start(
            BackupWorker("export_instance", vdir=str(vdir), out_zip=path, full=full),
            "export_instance")

    def _backup_import(self):
        vid = self._backup_current_vid()
        if not vid:
            QMessageBox.information(self, "无法导入", "请先选择要导入到的目标实例。")
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择备份 ZIP", "", "备份包 (*.zip)")
        if not path:
            return
        self._backup_set_busy(True)
        self._backup_status.setText("正在导入备份包…")
        self._backup_start(
            BackupWorker("import", zip_path=path, vid=vid), "import")

    def _backup_open_dir(self):
        vid = self._backup_current_vid()
        target = backup_root(vid) if vid else Path(CONFIG_DIR)
        try:
            target.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        except Exception:
            pass

    def _show_backups(self):
        self._clear_results()
        page = QWidget()
        page.setStyleSheet(f"background: {container_bg()};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("实例备份 · 时间机器")
        title.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(title)
        tip = QLabel(
            "为每个实例的 MOD、配置、存档、资源包、截图等创建增量快照；未改动的文件通过硬链接去重，"
            "节省磁盘空间。恢复前会自动再备份一次，可随时回滚。完整备份额外包含版本配置，"
            "但不含可重新下载的 assets/libraries 等大目录。")
        tip.setWordWrap(True)
        tip.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        layout.addWidget(tip)

        card = QFrame()
        card.setObjectName("settingsCard")
        card.setStyleSheet(self._shot_card_style())
        cl = QVBoxLayout(card)
        cl.setSpacing(10)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("实例："))
        self._backup_vid_combo = QComboBox()
        self._backup_vid_combo.setFixedHeight(30)
        self._backup_vid_combo.setMinimumWidth(200)
        self._backup_vid_combo.setStyleSheet(f"""
            QComboBox {{ border: 1px solid {BORDER_COLOR}; border-radius: 8px;
                padding: 2px 8px; background: {card_surface_bg()}; color: {TEXT_PRIMARY}; font-size: 12px; }}
            QComboBox:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
            QComboBox QAbstractItemView {{ background: {overlay_surface_bg()};
                color: {TEXT_PRIMARY}; selection-background-color: {PRIMARY_COLOR};
                border: 1px solid {BORDER_COLOR}; border-radius: 6px; }}
        """)
        row1.addWidget(self._backup_vid_combo, 1)
        refresh_b = self._save_btn("刷新", self._backup_refresh_instances)
        row1.addWidget(refresh_b)
        self._backup_full_chk = QCheckBox("完整备份（含版本配置，体积更大）")
        self._backup_full_chk.setChecked(bool(CONFIG.get("backup_full", False)))
        self._backup_full_chk.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px;")
        row1.addWidget(self._backup_full_chk)
        cl.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("备注："))
        self._backup_label_edit = QLineEdit()
        self._backup_label_edit.setFixedHeight(30)
        self._backup_label_edit.setPlaceholderText("例如：装完光影前 / 升级 MC 前")
        self._backup_label_edit.setStyleSheet(f"""
            QLineEdit {{ border: 1px solid {BORDER_COLOR}; border-radius: 8px;
                padding: 0 12px; font-size: 12px; color: {TEXT_PRIMARY};
                background: {card_surface_bg()}; }}
            QLineEdit:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        row2.addWidget(self._backup_label_edit, 1)
        self._backup_buttons = []
        for text, handler in (
            ("创建快照", self._backup_create),
            ("导入备份包", self._backup_import),
            ("导出当前实例", self._backup_export_instance),
            ("打开备份目录", self._backup_open_dir),
        ):
            b = self._save_btn(text, handler)
            self._backup_buttons.append(b)
            row2.addWidget(b)
        cl.addLayout(row2)

        row3 = QHBoxLayout()
        self._backup_purge_chk = QCheckBox("恢复时删除快照中不存在的文件（谨慎，仅清理用户数据目录）")
        self._backup_purge_chk.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        row3.addWidget(self._backup_purge_chk)
        row3.addStretch()
        cl.addLayout(row3)
        layout.addWidget(card)

        self._backup_progress = QProgressBar()
        self._backup_progress.setRange(0, 100)
        self._backup_progress.setVisible(False)
        layout.addWidget(self._backup_progress)
        self._backup_status = QLabel("")
        self._backup_status.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        layout.addWidget(self._backup_status)

        list_title = QLabel("快照时间线")
        list_title.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {TEXT_PRIMARY};")
        layout.addWidget(list_title)
        self._backup_list = QVBoxLayout()
        self._backup_list.setSpacing(10)
        list_holder = QWidget()
        list_holder.setLayout(self._backup_list)
        layout.addWidget(list_holder)
        layout.addStretch()

        self.results_layout.addWidget(page)
        self._backup_vid_combo.currentIndexChanged.connect(
            lambda *_: self._backup_refresh_list())
        self._backup_refresh_instances()

    def _show_saves(self):
        self._clear_results()
        self._save_worlds = []
        self._save_world_path = None
        self._save_player = None
        self._save_inv = []
        self._save_ender = []
        self._save_equip = []
        self._save_view = "inv"
        self._save_regions = []
        self._save_scan_thread = None

        page = QWidget()
        page.setStyleSheet(f"background: {container_bg()};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("存档管理")
        title.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(title)

        # 顶部：世界选择 + 目录
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(QLabel("世界:"))
        self.save_world_combo = QComboBox()
        self.save_world_combo.setFixedHeight(30)
        self.save_world_combo.setMinimumWidth(220)
        self.save_world_combo.currentIndexChanged.connect(self._save_load_world)
        top.addWidget(self.save_world_combo)

        refresh_btn = self._save_btn("刷新", self._save_refresh_worlds)
        top.addWidget(refresh_btn)

        dir_btn = self._save_btn("浏览存档目录", self._save_browse_dir)
        top.addWidget(dir_btn)
        top.addStretch()
        layout.addLayout(top)

        self.save_dir_label = QLabel(f"存档目录：{_saves_dir(self.minecraft_dir)}")
        self.save_dir_label.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        self.save_dir_label.setMaximumWidth(420)
        layout.addWidget(self.save_dir_label)

        self.save_empty_label = QLabel("未发现存档：请在「设置」中选择正确的 .minecraft 目录，或点击上方「浏览存档目录」。")
        self.save_empty_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px; padding: 6px 0;")
        self.save_empty_label.hide()
        layout.addWidget(self.save_empty_label)

        # ===== 卡片：世界信息 =====
        card, cl = self._settings_card("世界信息")
        row = QHBoxLayout(); row.setSpacing(10)
        row.addWidget(QLabel("世界名"))
        self.save_name_edit = QLineEdit()
        self.save_name_edit.setFixedHeight(30)
        row.addWidget(self.save_name_edit)
        row.addWidget(QLabel("种子"))
        self.save_seed_edit = QLineEdit()
        self.save_seed_edit.setFixedHeight(30)
        self.save_seed_edit.setMaximumWidth(180)
        row.addWidget(self.save_seed_edit)
        cl.addLayout(row)

        row2 = QHBoxLayout(); row2.setSpacing(10)
        row2.addWidget(QLabel("游戏模式"))
        self.save_mode_combo = QComboBox()
        for text, val in GAME_MODES:
            self.save_mode_combo.addItem(text, val)
        row2.addWidget(self.save_mode_combo)
        row2.addWidget(QLabel("难度"))
        self.save_diff_combo = QComboBox()
        for text, val in DIFFICULTIES:
            self.save_diff_combo.addItem(text, val)
        row2.addWidget(self.save_diff_combo)
        self.save_hardcore = QCheckBox("硬核")
        self.save_cheats = QCheckBox("允许作弊")
        row2.addWidget(self.save_hardcore)
        row2.addWidget(self.save_cheats)
        row2.addStretch()
        cl.addLayout(row2)

        row3 = QHBoxLayout(); row3.setSpacing(10)
        row3.addWidget(QLabel("出生点 X"))
        self.save_spawn_x = QSpinBox(); self.save_spawn_x.setRange(-30000000, 30000000)
        row3.addWidget(self.save_spawn_x)
        row3.addWidget(QLabel("Y"))
        self.save_spawn_y = QSpinBox(); self.save_spawn_y.setRange(-64, 400)
        row3.addWidget(self.save_spawn_y)
        row3.addWidget(QLabel("Z"))
        self.save_spawn_z = QSpinBox(); self.save_spawn_z.setRange(-30000000, 30000000)
        row3.addWidget(self.save_spawn_z)
        row3.addWidget(QLabel("游戏刻"))
        self.save_daytime = QSpinBox()
        self.save_daytime.setRange(0, 23999)
        row3.addWidget(self.save_daytime)
        day_btn = self._save_btn("白天", lambda: self.save_daytime.setValue(1000))
        row3.addWidget(day_btn)
        night_btn = self._save_btn("夜晚", lambda: self.save_daytime.setValue(13000))
        row3.addWidget(night_btn)
        row3.addStretch()
        cl.addLayout(row3)

        apply_world_btn = QPushButton("保存世界设置")
        apply_world_btn.setFixedHeight(32)
        apply_world_btn.setCursor(QCursor(Qt.PointingHandCursor))
        apply_world_btn.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR}); color: white; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 16px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
            QPushButton:pressed {{ background: {PRIMARY_DARK}; }}
        """)
        apply_world_btn.clicked.connect(self._save_apply_world)
        cl.addWidget(apply_world_btn)
        layout.addWidget(card)

        # ===== 卡片：玩家与物品 =====
        pcard, pl = self._settings_card("玩家与物品栏")
        prow = QHBoxLayout(); prow.setSpacing(10)
        prow.addWidget(QLabel("玩家档案"))
        self.save_player_combo = QComboBox()
        self.save_player_combo.setMinimumWidth(240)
        self.save_player_combo.currentIndexChanged.connect(self._save_load_player)
        prow.addWidget(self.save_player_combo)
        prow.addStretch()
        pl.addLayout(prow)

        # 背包 / 末影箱 / 装备 切换
        vrow = QHBoxLayout(); vrow.setSpacing(8)
        self.save_view_inv = QPushButton("物品栏")
        self.save_view_ender = QPushButton("末影箱")
        self.save_view_equip = QPushButton("装备/副手")
        for b, key in ((self.save_view_inv, "inv"),
                       (self.save_view_ender, "ender"),
                       (self.save_view_equip, "equip")):
            b.setCheckable(True); b.setFixedHeight(32); b.setCursor(QCursor(Qt.PointingHandCursor))
            b.setStyleSheet(b.styleSheet() + f"""
                QPushButton:checked {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {PRIMARY_COLOR}, stop:1 {PRIMARY_HOVER}); color: white;
                    border-color: {PRIMARY_COLOR}; font-weight: 600; }}
            """)
            b.clicked.connect(lambda _=False, k=key: self._save_switch_view(k))
            vrow.addWidget(b)
        vrow.addSpacing(12)
        add_btn = self._save_btn("创造式拿取", self._save_add_item)
        vrow.addWidget(add_btn)
        clear_btn = self._save_btn("清空", self._save_clear_items)
        vrow.addWidget(clear_btn)
        vrow.addStretch()
        pl.addLayout(vrow)

        self.save_inventory = InventoryPanel()
        self.save_inventory.editRequested.connect(self._save_edit_slot)
        self.save_inventory.itemsChanged.connect(self._save_sync_panel)
        pl.addWidget(self.save_inventory)

        # 容器（潜影盒/背包等）内层物品只读展开，避免漏看箱子里的物品
        self.save_container_table = QTableWidget(0, 6)
        self.save_container_table.setHorizontalHeaderLabels(
            ["容器槽位", "内层槽位", "物品 ID", "数量", "附魔", "名称/Lore"])
        self.save_container_table.verticalHeader().setVisible(False)
        self.save_container_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.save_container_table.setMaximumHeight(150)
        self.save_container_table.setStyleSheet(f"""
            QTableWidget {{ border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_SM}px;
                background: {card_surface_bg()}; gridline-color: {BORDER_COLOR}; font-size: 12px; }}
            QHeaderView::section {{ background: transparent; color: {TEXT_SECONDARY};
                border: none; padding: 6px; font-size: 12px; }}
        """)
        ch = self.save_container_table.horizontalHeader()
        ch.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        ch.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        ch.setSectionResizeMode(2, QHeaderView.Stretch)
        ch.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        ch.setSectionResizeMode(4, QHeaderView.Stretch)
        ch.setSectionResizeMode(5, QHeaderView.Stretch)
        pl.addWidget(self.save_container_table)

        # 玩家属性
        arow = QHBoxLayout(); arow.setSpacing(10)
        arow.addWidget(QLabel("生命"))
        self.save_health = QSpinBox(); self.save_health.setRange(0, 20)
        arow.addWidget(self.save_health)
        arow.addWidget(QLabel("饥饿"))
        self.save_food = QSpinBox(); self.save_food.setRange(0, 20)
        arow.addWidget(self.save_food)
        arow.addWidget(QLabel("经验等级"))
        self.save_xp = QSpinBox(); self.save_xp.setRange(0, 9999)
        arow.addWidget(self.save_xp)
        arow.addWidget(QLabel("进度%"))
        self.save_xpp = QSpinBox(); self.save_xpp.setRange(0, 100)
        arow.addWidget(self.save_xpp)
        arow.addWidget(QLabel("玩家模式"))
        self.save_ptype_combo = QComboBox()
        for text, val in GAME_MODES:
            self.save_ptype_combo.addItem(text, val)
        arow.addWidget(self.save_ptype_combo)
        self.save_flying = QCheckBox("飞行")
        self.save_instabuild = QCheckBox("即时破坏")
        arow.addWidget(self.save_flying)
        arow.addWidget(self.save_instabuild)
        arow.addStretch()
        pl.addLayout(arow)

        apply_player_btn = QPushButton("保存玩家与物品")
        apply_player_btn.setFixedHeight(32)
        apply_player_btn.setCursor(QCursor(Qt.PointingHandCursor))
        apply_player_btn.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR}); color: white; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 16px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
            QPushButton:pressed {{ background: {PRIMARY_DARK}; }}
        """)
        apply_player_btn.clicked.connect(self._save_apply_player)
        pl.addWidget(apply_player_btn)
        layout.addWidget(pcard)

        # ===== 卡片：区块管理 =====
        rcard, rl = self._settings_card("区块管理（.mca）")
        rrow = QHBoxLayout(); rrow.setSpacing(10)
        rrow.addWidget(QLabel("维度"))
        self.save_region_combo = QComboBox()
        self.save_region_combo.currentIndexChanged.connect(self._save_region_combo_changed)
        rrow.addWidget(self.save_region_combo)
        rrow.addStretch()
        rl.addLayout(rrow)

        region_scroll = QScrollArea()
        region_scroll.setWidgetResizable(True)
        region_scroll.setMinimumHeight(300)
        region_scroll.setStyleSheet(f"QScrollArea {{ border: none; background: {container_bg()}; }} QScrollArea > QWidget > QWidget {{ background: transparent; }}")
        self.save_region_map = RegionMapWidget()
        self.save_region_map.selectionChanged.connect(self._save_update_region_count)
        region_scroll.setWidget(self.save_region_map)
        rl.addWidget(region_scroll)

        self.save_region_count = QLabel("选中 0 / 0 个区块文件")
        self.save_region_count.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px;")
        rl.addWidget(self.save_region_count)

        rbtn_row = QHBoxLayout(); rbtn_row.setSpacing(10)
        import_btn = self._save_btn("导入区块 (.mca)", self._save_import_region)
        rbtn_row.addWidget(import_btn)
        select_all_btn = self._save_btn("全选现有", self._save_region_select_all)
        rbtn_row.addWidget(select_all_btn)
        invert_btn = self._save_btn("反选", self._save_region_invert)
        rbtn_row.addWidget(invert_btn)
        clear_btn = self._save_btn("清空选择", self._save_region_clear)
        rbtn_row.addWidget(clear_btn)
        export_btn = self._save_btn("导出选中区块", self._save_export_region)
        rbtn_row.addWidget(export_btn)
        rbtn_row.addStretch()
        rl.addLayout(rbtn_row)
        layout.addWidget(rcard)

        layout.addStretch()
        self.results_layout.addWidget(page)
        self.results_layout.addStretch()

        self._save_refresh_worlds()
        self._fade_in()

    def _save_stop_scan(self):
        th = getattr(self, "_save_scan_thread", None)
        if th is not None:
            try:
                th.requestInterruption()
                th.wait(200)
            except Exception:
                pass
            self._save_scan_thread = None

    def _save_refresh_worlds(self):
        """后台扫描存档列表，避免世界多时阻塞 UI。"""
        self._save_stop_scan()
        self.save_world_combo.blockSignals(True)
        self.save_world_combo.clear()
        self.save_world_combo.blockSignals(False)
        self.save_dir_label.setText(_saves_label(self.minecraft_dir))
        self.save_empty_label.setText("正在扫描存档…")
        self.save_empty_label.show()

        th = SaveWorldScanThread(self.minecraft_dir)
        th.done.connect(self._save_on_worlds_scanned)
        th.failed.connect(self._save_on_worlds_failed)
        self._save_scan_thread = th
        th.start()

    def _save_on_worlds_failed(self, msg):
        self.save_empty_label.setText(f"扫描存档失败：{msg}")
        self.save_empty_label.show()
        self._save_worlds = []

    def _save_on_worlds_scanned(self, worlds, regions):
        self._save_worlds = list(worlds or [])
        self.save_world_combo.blockSignals(True)
        self.save_world_combo.clear()
        for w in self._save_worlds:
            self.save_world_combo.addItem(w["name"], w["path"])
        self.save_world_combo.setCurrentIndex(0 if self._save_worlds else -1)
        self.save_world_combo.blockSignals(False)
        self.save_empty_label.setText(
            "未发现存档：请在「设置」中选择正确的 .minecraft 目录，或点击上方「浏览存档目录」。")
        self.save_empty_label.setVisible(not self._save_worlds)
        if self._save_worlds:
            # 区块表已由扫描线程一并算好，直接铺上，避免再 rglob 一次
            self._save_load_world(preloaded_regions=regions)
        else:
            self._save_world_path = None
            self._save_player = None

    def _save_load_world(self, preloaded_regions=None):
        # currentIndexChanged 会把 index 作为参数传进来，这里只接受真正的区块列表
        if preloaded_regions is not None and not isinstance(preloaded_regions, (list, tuple)):
            preloaded_regions = None
        idx = self.save_world_combo.currentIndex()
        if idx < 0 or idx >= len(self._save_worlds):
            return
        self._save_world_path = self._save_worlds[idx]["path"]
        try:
            info = read_world(self._save_world_path)
            self.save_name_edit.setText(info["name"])
            self.save_seed_edit.setText(str(info["seed"]))
            mode_vals = [v for _, v in GAME_MODES]
            diff_vals = [v for _, v in DIFFICULTIES]
            self.save_mode_combo.setCurrentIndex(
                mode_vals.index(info["game_type"]) if info["game_type"] in mode_vals else 0)
            self.save_diff_combo.setCurrentIndex(
                diff_vals.index(info["difficulty"]) if info["difficulty"] in diff_vals else 0)
            self.save_hardcore.setChecked(info["hardcore"])
            self.save_cheats.setChecked(info["cheats"])
            self.save_spawn_x.setValue(info["spawn"][0])
            self.save_spawn_y.setValue(info["spawn"][1])
            self.save_spawn_z.setValue(info["spawn"][2])
            self.save_daytime.setValue(info["day_time"] % 24000)
        except Exception as e:
            QMessageBox.warning(self, "存档读取", f"读取世界信息失败：{e}")
            return
        self._save_rebuild_player_combo()
        if preloaded_regions is not None:
            self._save_regions = list(preloaded_regions)
        else:
            self._save_regions = list_regions(self._save_world_path)
        self.save_region_combo.blockSignals(True)
        self.save_region_combo.clear()
        for r in self._save_regions:
            self.save_region_combo.addItem(r["label"], r)
        self.save_region_combo.blockSignals(False)
        self._save_refresh_region_files()
    def _save_rebuild_player_combo(self):
        self.save_player_combo.blockSignals(True)
        self.save_player_combo.clear()
        self.save_player_combo.addItem("世界内置玩家", "")
        for p in list_playerdata(self._save_world_path):
            self.save_player_combo.addItem(p["name"][:13], p["path"])
        self.save_player_combo.blockSignals(False)
        self._save_load_player()

    def _save_load_player(self):
        if not self._save_world_path:
            return
        ppath = self.save_player_combo.currentData() or None
        try:
            self._save_player = read_player(self._save_world_path, ppath)
        except Exception as e:
            QMessageBox.warning(self, "玩家读取", f"读取玩家数据失败：{e}")
            self._save_player = None
        if self._save_player is None:
            self._save_inv, self._save_ender, self._save_equip = [], [], []
            self.save_health.setValue(20); self.save_food.setValue(20); self.save_xp.setValue(0)
            self.save_xpp.setValue(0)
            self.save_flying.setChecked(False); self.save_instabuild.setChecked(False)
            self.save_ptype_combo.setCurrentIndex(0)
        else:
            self._save_inv = self._save_player["inventory"]
            self._save_ender = self._save_player["ender"]
            self._save_equip = self._save_player.get("equipment", [])
            self.save_health.setValue(self._save_player["health"])
            self.save_food.setValue(self._save_player["food"])
            self.save_xp.setValue(self._save_player["xp"])
            self.save_xpp.setValue(round(self._save_player["xp_progress"] * 100))
            ptype = self._save_player["game_type"]
            pidx = [v for _, v in GAME_MODES].index(ptype) if ptype in [v for _, v in GAME_MODES] else 0
            self.save_ptype_combo.setCurrentIndex(pidx)
            self.save_flying.setChecked(self._save_player["flying"])
            self.save_instabuild.setChecked(self._save_player["instabuild"])
        self._save_refresh_items_table()

    def _save_switch_view(self, which):
        if which != self._save_view:
            self._save_sync_panel()
        self._save_view = which
        self.save_view_inv.setChecked(which == "inv")
        self.save_view_ender.setChecked(which == "ender")
        self.save_view_equip.setChecked(which == "equip")
        self.save_inventory.set_view(which)
        self._save_refresh_items_table()

    def _current_items(self):
        if self._save_view == "inv":
            return self._save_inv
        if self._save_view == "ender":
            return self._save_ender
        return self._save_equip

    def _save_sync_panel(self):
        if self._save_view == "inv":
            self._save_inv = self.save_inventory.collect_inv()
            self._save_equip = self.save_inventory.collect_equip()
        elif self._save_view == "ender":
            self._save_ender = self.save_inventory.collect_ender()
        else:
            self._save_equip = self.save_inventory.collect_equip()
        self._save_refresh_container_table()

    def _save_refresh_items_table(self):
        self.save_inventory.load(self._save_inv, self._save_ender, self._save_equip)
        self.save_inventory.set_view(self._save_view)
        self._save_refresh_container_table()

    def _save_container_items(self):
        """展开当前物品栏/末影箱中容器（潜影盒等）的内层物品。"""
        out = []
        for source in (self._save_inv, self._save_ender):
            for it in source:
                raw = it.get("raw")
                comp = raw.get("components") if isinstance(raw, Compound) else None
                container = comp.get("minecraft:container") if comp else None
                if container is None:
                    continue
                for entry in list(container):
                    inner = entry.get("item") if isinstance(entry, Compound) else None
                    if not isinstance(inner, Compound):
                        continue
                    inner_slot = entry.get("slot", "?")
                    expanded = _read_item_list([inner], default_slot=f"{it['slot']}:{inner_slot}")
                    for row in expanded:
                        row["container_slot"] = str(it["slot"])
                        out.append(row)
        return out

    def _save_refresh_container_table(self):
        table = self.save_container_table
        table.setRowCount(0)
        for it in self._save_container_items():
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(str(it.get("container_slot", ""))))
            slot_text = str(it["slot"])
            inner_slot = slot_text.split(":", 1)[1] if ":" in slot_text else slot_text
            table.setItem(row, 1, QTableWidgetItem(inner_slot))
            table.setItem(row, 2, QTableWidgetItem(it["id"]))
            table.setItem(row, 3, QTableWidgetItem(str(it["count"])))
            table.setItem(row, 4, QTableWidgetItem(it.get("enchant", "")))
            table.setItem(row, 5, QTableWidgetItem(it.get("display", "")))

    def _save_edit_slot(self, item):
        if self._save_player is None:
            QMessageBox.information(self, "提示", "该世界还没有玩家数据，请先进一次游戏后再编辑物品。")
            return
        dialog = ItemEditDialog(self, item)
        if not dialog.exec():
            return
        new_item = dialog.result_item()
        for source in (self._save_inv, self._save_ender, self._save_equip):
            for i, old in enumerate(source):
                if old is item:
                    source[i] = new_item
        self._save_refresh_items_table()

    def _save_add_item(self):
        if self._save_player is None:
            QMessageBox.information(self, "提示", "该世界还没有玩家数据，请先进一次游戏后再编辑物品。")
            return
        dialog = ItemPickerDialog(self)
        if not dialog.exec():
            return
        item = {"slot": 0, "id": dialog.selected_id, "count": 1,
                "damage": 0, "enchant": "", "display": "", "raw": None}
        if not self.save_inventory.add_item(item):
            QMessageBox.information(self, "提示", "当前背包槽位已满，请先清空部分物品。")

    def _save_clear_items(self):
        self.save_inventory.clear_current()
        self._save_sync_panel()

    def _save_apply_world(self):
        if not self._save_world_path:
            return
        try:
            seed_text = self.save_seed_edit.text().strip()
            seed = int(seed_text) if seed_text else None
            write_world_settings(self._save_world_path, {
                "name": self.save_name_edit.text().strip(),
                "seed": seed,
                "game_type": self.save_mode_combo.currentData(),
                "difficulty": self.save_diff_combo.currentData(),
                "hardcore": self.save_hardcore.isChecked(),
                "cheats": self.save_cheats.isChecked(),
                "spawn": [self.save_spawn_x.value(), self.save_spawn_y.value(),
                          self.save_spawn_z.value()],
                "day_time": self.save_daytime.value(),
            })
            QMessageBox.information(self, "保存成功", "世界设置已保存（原文件已自动备份）。")
        except Exception as e:
            QMessageBox.warning(self, "保存失败", f"世界设置写入失败：{e}")

    def _save_apply_player(self):
        if self._save_player is None:
            QMessageBox.information(self, "提示", "当前没有可编辑的玩家数据。")
            return
        try:
            self._save_sync_panel()
            write_player(self._save_player, self._save_inv, self._save_ender, {
                "health": self.save_health.value(),
                "food": self.save_food.value(),
                "xp": self.save_xp.value(),
                "xp_progress": self.save_xpp.value() / 100.0,
                "game_type": self.save_ptype_combo.currentData(),
                "flying": self.save_flying.isChecked(),
                "instabuild": self.save_instabuild.isChecked(),
            }, self._save_equip)
            QMessageBox.information(self, "保存成功", "玩家与物品已保存（原文件已自动备份）。")
        except Exception as e:
            QMessageBox.warning(self, "保存失败", f"玩家数据写入失败：{e}")

    def _save_refresh_region_files(self):
        self.save_region_map.set_dims(self._save_regions)
        self.save_region_map.set_dim(self.save_region_combo.currentIndex())
        self._save_update_region_count()

    def _save_region_combo_changed(self):
        self.save_region_map.set_dim(self.save_region_combo.currentIndex())
        self._save_update_region_count()

    def _save_update_region_count(self):
        files = self.save_region_map.current_files()
        selected_files = self.save_region_map.selected_files()
        selected_chunks = self.save_region_map.selected_chunks()
        self.save_region_count.setText(
            f"选中 {len(selected_chunks)} 个区块 / {len(selected_files)} 个区域文件，"
            f"共 {len(files)} 个 .mca，含 {sum(f.get('present', 0) for f in selected_files)} 个已生成区块")

    def _save_region_select_all(self):
        self.save_region_map.select_all()

    def _save_region_invert(self):
        self.save_region_map.invert_selection()

    def _save_region_clear(self):
        self.save_region_map.clear_selection()

    def _save_import_region(self):
        idx = self.save_region_combo.currentIndex()
        if idx < 0:
            QMessageBox.information(self, "提示", "请先选择一个世界与维度。")
            return
        data = self.save_region_combo.currentData()
        src, _ = QFileDialog.getOpenFileName(self, "选择要导入的区块文件", "", "区块文件 (*.mca)")
        if not src:
            return
        try:
            dest = import_region_file(self._save_world_path, data["dir"], src)
            QMessageBox.information(self, "导入成功", f"区块已导入：{Path(dest).name}")
            self._save_load_world()
        except Exception as e:
            QMessageBox.warning(self, "导入失败", str(e))

    def _save_export_region(self):
        selected = self.save_region_map.selected_files()
        if not selected:
            QMessageBox.information(self, "提示", "请先在地图上选择要导出的区块文件。")
            return
        out_dir = QFileDialog.getExistingDirectory(self, "选择导出目录")
        if not out_dir:
            return
        idx = self.save_region_combo.currentIndex()
        data = self.save_region_combo.currentData()
        if not data or idx < 0:
            QMessageBox.information(self, "提示", "请先选择一个维度。")
            return
        try:
            for f in selected:
                export_region_file(data["dir"], f["name"], out_dir)
            QMessageBox.information(self, "导出成功", f"已导出 {len(selected)} 个区块文件到：{out_dir}")
        except Exception as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def _save_browse_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择 .minecraft 目录", self.minecraft_dir)
        if d:
            self.minecraft_dir = d
            CONFIG["minecraft_dir"] = d
            save_config()
            self.save_dir_label.setText(_saves_label(d))
            self._save_refresh_worlds()

    # ---------- 设置页辅助 ----------
    def _settings_card(self, title_text):
        card = QFrame()
        card.setObjectName("settingsCard")
        card_bg = card_surface_bg()
        # 科技感：未启用背景时给卡片加一层微弱的顶部亮边，像座舱面板
        top_edge = "rgba(255,255,255,18)" if _is_dark_theme() else "rgba(255,255,255,70)"
        card.setStyleSheet(f"""
            QFrame {{
                background: {card_bg};
                border: 1px solid {BORDER_COLOR};
                border-top: 1px solid {top_edge};
                border-radius: {RADIUS_MD}px;
            }}
        """)
        lay = QVBoxLayout(card)
        # 简洁排版：收紧留白与间距，界面更清爽紧凑（默认保持宽松）
        if CONFIG.get("compact_layout", False):
            lay.setContentsMargins(18, 14, 18, 16)
            lay.setSpacing(11)
        else:
            lay.setContentsMargins(22, 18, 22, 20)
            lay.setSpacing(14)
        t = QLabel(title_text)
        t.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY}; font-family: {FONT_UI};")
        lay.addWidget(t)
        return card, lay

    def _save_btn(self, text, handler=None):
        b = QPushButton(text)
        b.setFixedHeight(32)
        b.setCursor(QCursor(Qt.PointingHandCursor))
        b.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {TEXT_PRIMARY};
                border: 1px solid {glass_btn_border()}; border-radius: 8px;
                padding: 0 14px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; color: {PRIMARY_COLOR};
                background: {NAV_SELECTED}; }}
            QPushButton:pressed {{ background: {NAV_HOVER}; }}
        """)
        if handler:
            b.clicked.connect(handler)
        return b

    def _settings_chip(self, text, checked=False):
        b = QPushButton(text)
        b.setCheckable(True)
        b.setChecked(checked)
        b.setFixedHeight(30)
        b.setCursor(QCursor(Qt.PointingHandCursor))
        b.setStyleSheet(f"""
            QPushButton {{
                background: {glass_btn_bg()}; color: {TEXT_PRIMARY};
                border: 1px solid {glass_btn_border()}; border-radius: 6px;
                padding: 0 14px; font-size: 12px;
            }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; color: {PRIMARY_COLOR}; }}
            QPushButton:checked {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {PRIMARY_COLOR}, stop:1 {PRIMARY_HOVER}); color: white; border: 1px solid {PRIMARY_COLOR};
            }}
        """)
        return b

    def _settings_combo_row(self, lay, label_text, options, current, key, cast=int):
        row = QHBoxLayout()
        row.setSpacing(10)
        lb = QLabel(label_text)
        lb.setFixedWidth(92)
        lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        row.addWidget(lb)
        combo = QComboBox()
        combo.setFixedHeight(30)
        combo.setFixedWidth(200)
        combo.setStyleSheet(f"""
            QComboBox {{
                border: 1px solid {BORDER_COLOR}; border-radius: 8px;
                padding: 2px 8px; background: {card_surface_bg()};
                font-size: 12px; color: {TEXT_PRIMARY};
            }}
            QComboBox QAbstractItemView {{
                background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                selection-background-color: {PRIMARY_COLOR};
                selection-color: white;
                border: 1px solid {BORDER_COLOR};
            }}
        """)
        for val, text in options:
            combo.addItem(text, val)
        idx = combo.findData(current)
        if idx >= 0:
            combo.setCurrentIndex(idx)

        def on_change(_i=None):
            try:
                CONFIG[key] = cast(combo.currentData())
                save_config()
                if str(key).startswith("bg_"):
                    # 透明度/填充/压暗/暗角/限帧只影响绘制，不重新解码图片；其余 bg_ 项才需重载
                    if key in ("bg_opacity", "bg_mode", "bg_scrim", "bg_vignette", "bg_video_fps"):
                        self._bg_widget.refresh(reload_image=False)
                    else:
                        self._bg_widget.refresh()
                        self._refresh_panel_style()
            except Exception:
                pass

        combo.currentIndexChanged.connect(on_change)
        row.addWidget(combo)
        row.addStretch()
        lay.addLayout(row)
        return combo

    def _settings_check(self, lay, text, checked, key):
        cb = QCheckBox(text)
        cb.setChecked(bool(checked))
        cb.setCursor(QCursor(Qt.PointingHandCursor))
        cb.setStyleSheet(f"""
            QCheckBox {{ spacing: 8px; font-size: 12px; color: {TEXT_PRIMARY}; background: transparent; }}
            QCheckBox::indicator {{
                width: 16px; height: 16px; border: 1px solid {BORDER_COLOR};
                border-radius: 3px; background: {card_surface_bg()};
            }}
            QCheckBox::indicator:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
            QCheckBox::indicator:checked {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {PRIMARY_COLOR}, stop:1 {PRIMARY_HOVER}); border: 1px solid {PRIMARY_COLOR};
            }}
        """)

        def on_toggle(v):
            CONFIG[key] = bool(v)
            save_config()
            if str(key).startswith("bg_"):
                # 暗角仅重绘；其余背景项重载图片/视频
                if key in ("bg_vignette",):
                    self._bg_widget.refresh(reload_image=False)
                else:
                    self._bg_widget.refresh()
                    self._refresh_panel_style()

        cb.toggled.connect(on_toggle)
        lay.addWidget(cb)
        return cb

    def _settings_text_row(self, lay, label_text, current, key, placeholder="", cast=str):
        row = QHBoxLayout()
        row.setSpacing(10)
        lb = QLabel(label_text)
        lb.setFixedWidth(92)
        lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        row.addWidget(lb)
        edit = QLineEdit()
        edit.setText(str(current or ""))
        edit.setPlaceholderText(placeholder)
        edit.setFixedHeight(30)
        edit.setStyleSheet(f"""
            QLineEdit {{ border: 1px solid {BORDER_COLOR}; border-radius: 8px; padding: 0 10px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; font-size: 12px; }}
            QLineEdit:focus {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)

        def on_commit():
            try:
                CONFIG[key] = cast(edit.text().strip())
                save_config()
            except Exception:
                pass

        edit.editingFinished.connect(on_commit)
        row.addWidget(edit, 1)
        lay.addLayout(row)
        return edit

    def _settings_spin_row(self, lay, label_text, current, key, lo, hi, suffix=""):
        row = QHBoxLayout()
        row.setSpacing(10)
        lb = QLabel(label_text)
        lb.setFixedWidth(92)
        lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        row.addWidget(lb)
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setValue(max(lo, min(hi, int(current or lo))))
        spin.setSuffix(suffix)
        spin.setFixedHeight(30)
        spin.setFixedWidth(160)
        spin.setStyleSheet(f"""
            QSpinBox {{ border: 1px solid {BORDER_COLOR}; border-radius: 8px; padding: 0 8px;
                background: {card_surface_bg()}; color: {TEXT_PRIMARY}; font-size: 12px; }}
        """)

        def on_change(v):
            CONFIG[key] = int(v)
            save_config()

        spin.valueChanged.connect(on_change)
        row.addWidget(spin)
        row.addStretch()
        lay.addLayout(row)
        return spin

    def _show_settings(self):
        """设置页：外观（主题/主题色）+ 下载设置 + 游戏目录"""
        self._clear_results()

        page = QWidget()
        page.setStyleSheet(f"background: {container_bg()};")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 26, 32, 26)
        layout.setSpacing(14)

        title = QLabel("设置")
        title.setStyleSheet(f"font-size: 18px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(title)

        # ---------- 外观 ----------
        card, cl = self._settings_card("外观")
        row = QHBoxLayout()
        row.setSpacing(8)
        lb = QLabel("主题")
        lb.setFixedWidth(92)
        lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        row.addWidget(lb)
        theme_row = QHBoxLayout()
        theme_row.setSpacing(8)
        cur_theme = CONFIG.get("theme", "light")
        for key, text in (("tech", "深空科技"), ("dark", "深色"), ("light", "浅色")):
            b = self._settings_chip(text, key == cur_theme)
            b.clicked.connect(lambda _=False, k=key: self._set_theme(k))
            theme_row.addWidget(b)
        theme_row.addStretch()
        row.addLayout(theme_row)
        cl.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        lb2 = QLabel("主题色")
        lb2.setFixedWidth(92)
        lb2.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        row2.addWidget(lb2)
        accent_row = QHBoxLayout()
        accent_row.setSpacing(8)
        cur_accent = CONFIG.get("accent", "blue")
        accent_names = {"cyan": "青", "blue": "蓝", "green": "绿", "purple": "紫", "orange": "橙", "pink": "粉"}
        for key, text in accent_names.items():
            b = self._settings_chip(text, key == cur_accent)
            b.setFixedWidth(44)
            b.clicked.connect(lambda _=False, k=key: self._set_accent(k))
            accent_row.addWidget(b)
        accent_row.addStretch()
        row2.addLayout(accent_row)
        cl.addLayout(row2)

        # UI 大更新：动效与排版的无障碍/性能开关（参考 PCL2 的克制动效理念）
        motion_cb = self._settings_check(
            cl, "减少动态效果（无障碍：关闭页面淡入与滑出）",
            CONFIG.get("reduce_motion", False), "reduce_motion")
        motion_cb.setToolTip("开启后页面切换更直接，适合低性能设备或对动画敏感的用户；切回设置页即生效")

        compact_cb = self._settings_check(
            cl, "简洁排版（收紧卡片留白，界面更紧凑）",
            CONFIG.get("compact_layout", False), "compact_layout")
        compact_cb.setToolTip("开启后需重新进入设置页以应用新的卡片间距")

        aurora_cb = self._settings_check(
            cl, "动态极光背景（未使用自定义背景图时显示）",
            CONFIG.get("aurora_bg", True), "aurora_bg")
        aurora_cb.setToolTip("关闭后重启启动器恢复纯色背景")
        aurora_cb.toggled.connect(
            lambda _v: self._bg_widget._sync_aurora() if hasattr(self, "_bg_widget") else None)
        glow_cb = self._settings_check(
            cl, "首页启动按钮呼吸光效",
            CONFIG.get("launch_glow", True), "launch_glow")
        glow_cb.setToolTip("关闭后切回首页即生效")

        tip = QLabel("切换主题会重新载入界面（下载中的任务会中断，建议空闲时切换）")
        tip.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        cl.addWidget(tip)
        layout.addWidget(card)

        # ---------- 自定义背景图 ----------
        card_bg, cbg = self._settings_card("自定义背景图")
        bg_check = self._settings_check(cbg, "启用自定义背景图", CONFIG.get("bg_enabled", False), "bg_enabled")

        def _on_bg_toggle(v):
            CONFIG["bg_enabled"] = bool(v)
            save_config()
            if hasattr(self, "_bg_widget"):
                self._bg_widget.refresh()
            self._refresh_panel_style()
        bg_check.toggled.connect(_on_bg_toggle)

        bg_row = QHBoxLayout()
        bg_row.setSpacing(10)
        bg_lb = QLabel("背景图片/视频")
        bg_lb.setFixedWidth(92)
        bg_lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        bg_row.addWidget(bg_lb)
        bg_path = QLabel(CONFIG.get("bg_image_name") or (Path(CONFIG["bg_image"]).name if CONFIG.get("bg_image") else "未选择"))
        bg_path.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        bg_row.addWidget(bg_path, 1)

        def _choose_bg():
            path, _ = QFileDialog.getOpenFileName(
                self, "选择背景图片或动态视频", "",
                "图片/视频文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif "
                "*.mp4 *.webm *.mov *.mkv *.avi *.m4v *.ogv)")
            if path:
                # 复制到程序数据目录，避免原图被移动/删除/换电脑后背景失效
                stored = path
                try:
                    import hashlib, shutil
                    src = Path(path)
                    bg_dir = CONFIG_DIR / "backgrounds"
                    bg_dir.mkdir(parents=True, exist_ok=True)
                    st = src.stat()
                    key = f"{src.resolve()}|{st.st_mtime}|{st.st_size}"
                    digest = hashlib.md5(key.encode("utf-8", "ignore")).hexdigest()[:10]
                    safe_stem = "".join(ch for ch in src.stem if ch.isalnum() or ch in ("-", "_"))[:30] or "bg"
                    # 按文件真实编码修正扩展名（如 WebP 内容被命名为 .jpg），
                    # 避免复制到数据目录后外部程序按后缀误判；探测失败再回退原后缀。
                    # 视频不做图片解码探测，直接保留容器后缀（否则 .mp4 会被误改成 .png）。
                    _suf = src.suffix.lower()
                    ext = ""
                    if _suf in BG_VIDEO_EXTS:
                        ext = _suf
                    else:
                        try:
                            from PySide6.QtGui import QImageReader as _QIR
                            _fmt = bytes(_QIR(str(src)).format()).decode("ascii", "ignore").lower()
                            ext = {"jpeg": ".jpg", "jpg": ".jpg", "png": ".png",
                                   "webp": ".webp", "bmp": ".bmp", "gif": ".gif"}.get(_fmt, "")
                        except Exception:
                            ext = ""
                        if not ext:
                            ext = _suf if _suf in BG_IMAGE_EXTS else ".png"
                    dst = bg_dir / f"{safe_stem}_{digest}{ext}"
                    if not dst.exists():
                        shutil.copy2(src, dst)
                    stored = str(dst)
                except Exception:
                    stored = path
                CONFIG["bg_image"] = stored
                CONFIG["bg_image_name"] = Path(path).name
                CONFIG["bg_enabled"] = True
                save_config()
                bg_path.setText(Path(path).name)
                if _is_video_bg(stored):
                    bg_hint.setText("动态壁纸已启用：静音循环播放，窗口隐藏时自动暂停。")
                else:
                    bg_hint.setText("已选择静态背景图。")
                bg_hint.setStyleSheet(f"font-size:11px; color:{TEXT_SECONDARY};")
                bg_check.setChecked(True)
                if hasattr(self, "_bg_widget"):
                    self._bg_widget.refresh()
                self._refresh_panel_style()
                # 按钮/文字对比度随背景亮度变化，延迟重建窗口使全部 QSS 生效
                QTimer.singleShot(220, self._restart_for_theme)

        def _clear_bg():
            CONFIG["bg_image"] = ""
            CONFIG["bg_image_name"] = ""
            CONFIG["bg_enabled"] = False
            save_config()
            bg_path.setText("未选择")
            bg_hint.setText("支持静态图片与 MP4/WebM/MOV 等动态视频：静音循环播放，窗口隐藏时自动暂停；推荐 H.264 编码的 MP4。")
            bg_hint.setStyleSheet(f"font-size:11px; color:{TEXT_SECONDARY};")
            bg_check.setChecked(False)
            if hasattr(self, "_bg_widget"):
                self._bg_widget.refresh()
            self._refresh_panel_style()
            self._apply_bg_text_outlines()

        choose_btn = QPushButton("浏览…")
        choose_btn.setFixedHeight(30)
        choose_btn.setCursor(QCursor(Qt.PointingHandCursor))
        choose_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR}; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 14px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        choose_btn.clicked.connect(_choose_bg)
        clear_btn = QPushButton("清除")
        clear_btn.setFixedHeight(30)
        clear_btn.setCursor(QCursor(Qt.PointingHandCursor))
        clear_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {TEXT_SECONDARY}; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 14px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {TEXT_SECONDARY}; }}
        """)
        clear_btn.clicked.connect(_clear_bg)
        bg_row.addWidget(choose_btn)
        bg_row.addWidget(clear_btn)
        cbg.addLayout(bg_row)

        # 动态壁纸说明 + 播放错误中文提示（错误时变红，不弹阻塞对话框）
        bg_hint = QLabel()
        bg_hint.setWordWrap(True)
        if _BG_VIDEO_ERR:
            bg_hint.setText(_BG_VIDEO_ERR)
            bg_hint.setStyleSheet("font-size:11px; color:#F87171;")
        else:
            bg_hint.setText("支持静态图片与 MP4/WebM/MOV 等动态视频：静音循环播放，窗口隐藏时自动暂停；推荐 H.264 编码的 MP4。")
            bg_hint.setStyleSheet(f"font-size:11px; color:{TEXT_SECONDARY};")
        cbg.addWidget(bg_hint)

        def _on_bg_video_err(msg):
            try:
                bg_hint.setText(str(msg))
                bg_hint.setStyleSheet("font-size:11px; color:#F87171;")
            except Exception:
                pass

        if hasattr(self, "_bg_widget"):
            try:
                self._bg_widget.videoError.connect(_on_bg_video_err)
            except Exception:
                pass

        self._settings_combo_row(
            cbg, "背景不透明度",
            [(0.15, "15%（较淡）"), (0.25, "25%"), (0.35, "35%（推荐）"),
             (0.5, "50%"), (0.65, "65%（较浓）")],
            float(CONFIG.get("bg_opacity", 0.35) or 0.35), "bg_opacity", cast=float)
        self._settings_combo_row(
            cbg, "填充方式",
            [("cover", "封面裁切（铺满，推荐）"), ("contain", "完整适应（留白）"),
             ("stretch", "拉伸填满（不变形保护）")],
            str(CONFIG.get("bg_mode", "cover") or "cover"), "bg_mode", cast=str)
        self._settings_combo_row(
            cbg, "背景遮罩",
            [(0.0, "无遮罩"), (0.15, "15%（轻微）"), (0.25, "25%（推荐）"),
             (0.35, "35%"), (0.5, "50%（较强）")],
            float(CONFIG.get("bg_scrim", 0.25) or 0.25), "bg_scrim", cast=float)
        # 动态壁纸限帧：高帧率视频在低性能设备上逐帧重绘开销大，可手动设上限省电降发热
        self._settings_combo_row(
            cbg, "壁纸帧率上限",
            [(0, "跟随视频原始帧率"), (30, "30 fps（省电）"),
             (45, "45 fps（均衡）"), (60, "60 fps（流畅）")],
            int(CONFIG.get("bg_video_fps", 0) or 0), "bg_video_fps", cast=int)
        vignette_cb = self._settings_check(
            cbg, "背景暗角（提升叠在壁纸上的文字可读性）",
            CONFIG.get("bg_vignette", True), "bg_vignette")
        vignette_cb.setToolTip("在背景四角叠加柔和暗角；关闭后画面更通透")
        layout.addWidget(card_bg)

        # ---------- 下载设置 ----------
        card2, cl2 = self._settings_card("下载设置")
        self._settings_combo_row(
            cl2, "并发线程",
            [(8, "8 线程（省带宽）"), (16, "16 线程（推荐）"),
             (24, "24 线程（较快）"), (32, "32 线程（最快）")],
            int(CONFIG.get("asset_threads", 24) or 24), "asset_threads", int)
        self._settings_combo_row(
            cl2, "单文件分片",
            [(4, "4 段（保守）"), (8, "8 段（推荐）"),
             (12, "12 段（较快）"), (16, "16 段（极限）")],
            cfg_int("dl_segments", 8, 1, 16), "dl_segments", int)
        self._settings_combo_row(
            cl2, "分片启用阈值",
            [(1, "1 MB（小文件也分片）"), (2, "2 MB（推荐）"),
             (4, "4 MB（大文件才分片）"), (8, "8 MB（仅大文件）")],
            cfg_int("seg_min_mb", 2, 1, 16), "seg_min_mb", int)
        self._settings_combo_row(
            cl2, "慢源自动切换",
            [(100, "100 KB/s（激进）"), (300, "300 KB/s（推荐）"),
             (600, "600 KB/s（保守）"), (0, "关闭（不切换）")],
            cfg_int("slow_abort_kbps", 300, 0, 5000), "slow_abort_kbps", int)
        # 内存方案：自动按整机智能推荐 / 手动固定档位
        mem_mode_row = QHBoxLayout()
        mem_mode_row.setSpacing(10)
        mem_mode_lb = QLabel("内存方案")
        mem_mode_lb.setFixedWidth(92)
        mem_mode_lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        mem_mode_row.addWidget(mem_mode_lb)
        mem_mode_combo = QComboBox()
        mem_mode_combo.setFixedHeight(30)
        mem_mode_combo.setFixedWidth(200)
        mem_mode_combo.setStyleSheet(f"""
            QComboBox {{ border: 1px solid {BORDER_COLOR}; border-radius: 8px; padding: 2px 8px;
                background: {card_surface_bg()}; font-size: 12px; color: {TEXT_PRIMARY}; }}
            QComboBox QAbstractItemView {{ background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                selection-background-color: {PRIMARY_COLOR}; selection-color: white;
                border: 1px solid {BORDER_COLOR}; }}
        """)
        mem_mode_combo.addItem("自动（按整机内存推荐）", "auto")
        mem_mode_combo.addItem("手动（固定档位）", "manual")
        if CONFIG.get("memory_mode", "auto") == "manual":
            mem_mode_combo.setCurrentIndex(1)
        mem_mode_row.addWidget(mem_mode_combo)
        mem_mode_row.addStretch()
        cl2.addLayout(mem_mode_row)

        mem_tier_combo = self._settings_combo_row(
            cl2, "内存上限",
            [(1024, "1 GB（低内存机）"), (1536, "1.5 GB"), (2048, "2 GB"),
             (3072, "3 GB"), (4096, "4 GB"), (6144, "6 GB"), (8192, "8 GB")],
            cfg_int("memory_mb", 2048, 512, 16384), "memory_mb", int)

        mem_tip = QLabel("")
        mem_tip.setWordWrap(True)
        mem_tip.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        cl2.addWidget(mem_tip)

        def _refresh_mem_tip():
            auto = CONFIG.get("memory_mode", "auto") == "auto"
            mem_tier_combo.setEnabled(not auto)
            if auto:
                total = detect_physical_memory_mb()
                rec = recommend_memory_mb(total)
                mem_tip.setText(f"智能推荐 {rec} MB（整机约 {round(total / 1024, 1)} GB，已为系统预留约 1.5 GB）")
            else:
                mem_tip.setText("手动模式：固定使用所选内存档位，不再按整机自动调整。")

        def _on_mem_mode(_i=None):
            CONFIG["memory_mode"] = str(mem_mode_combo.currentData())
            save_config()
            _refresh_mem_tip()

        mem_mode_combo.currentIndexChanged.connect(_on_mem_mode)
        _refresh_mem_tip()

        self._settings_combo_row(
            cl2, "下载限速",
            [(0, "不限速（推荐）"), (512, "512 KB/s（省带宽）"),
             (1024, "1 MB/s"), (2048, "2 MB/s"), (4096, "4 MB/s")],
            cfg_int("speed_limit_kbps", 0, 0, 100000), "speed_limit_kbps", int)
        self._settings_combo_row(
            cl2, "下载源",
            [("auto", "自动选择（智能测速）"), ("mirror", "国内镜像优先"),
             ("official", "官方源优先")],
            CONFIG.get("source_mode", "auto"), "source_mode", str)
        self._settings_check(
            cl2, "下载完整资源（依赖库、音效、语言文件，关闭后需 PCL 补全）",
            CONFIG.get("download_assets", True), "download_assets")
        self._settings_combo_row(
            cl2, "默认加载器",
            [("vanilla", "原版（不装加载器）"), ("fabric", "Fabric"), ("forge", "Forge"),
             ("neoforge", "NeoForge"), ("quilt", "Quilt")],
            CONFIG.get("default_loader", "vanilla"), "default_loader", str)
        self._settings_combo_row(
            cl2, "失败重试",
            [(1, "1 次（不重试）"), (2, "2 次（推荐）"), (3, "3 次（更稳）")],
            cfg_int("retries", 2, 1, 3), "retries", int)
        self._settings_combo_row(
            cl2, "连接超时",
            [(5, "5 秒"), (8, "8 秒（推荐）"), (12, "12 秒（弱网）")],
            cfg_int("connect_timeout", 8, 3, 30), "connect_timeout", int)
        self._settings_check(
            cl2, "下载后校验资源完整性（SHA1，损坏自动重下）",
            CONFIG.get("verify_assets", True), "verify_assets")
        self._settings_check(
            cl2, "启动时后台预加载版本清单与热门资源（关闭则切页时临时拉取）",
            CONFIG.get("preload_on_start", True), "preload_on_start")
        layout.addWidget(card2)

        # ---------- 启动自定义 ----------
        card_l, cl_l = self._settings_card("启动自定义")

        # 窗口比例预设：选择后回填宽高
        preset_row = QHBoxLayout()
        preset_row.setSpacing(10)
        preset_lb = QLabel("窗口比例")
        preset_lb.setFixedWidth(92)
        preset_lb.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY};")
        preset_row.addWidget(preset_lb)
        self._preset_combo = QComboBox()
        self._preset_combo.setFixedHeight(30)
        self._preset_combo.setFixedWidth(200)
        self._preset_combo.setStyleSheet(f"""
            QComboBox {{ border: 1px solid {BORDER_COLOR}; border-radius: 8px; padding: 2px 8px;
                background: {card_surface_bg()}; font-size: 12px; color: {TEXT_PRIMARY}; }}
            QComboBox QAbstractItemView {{ background: {overlay_surface_bg()}; color: {TEXT_PRIMARY};
                selection-background-color: {PRIMARY_COLOR}; selection-color: white;
                border: 1px solid {BORDER_COLOR}; }}
        """)
        PRESETS = [
            (854, 480, "854×480（16:9 标准）"),
            (1280, 720, "1280×720（720p）"),
            (1600, 900, "1600×900（高清）"),
            (1024, 768, "1024×768（4:3）"),
            (1280, 800, "1280×800（宽屏）"),
        ]
        for w, h, t in PRESETS:
            self._preset_combo.addItem(t, (w, h))
        preset_row.addWidget(self._preset_combo)
        preset_row.addStretch()
        cl_l.addLayout(preset_row)

        self._width_spin = self._settings_spin_row(
            cl_l, "游戏宽度", cfg_int("game_width", 854, 320, 7680),
            "game_width", 320, 7680, " px")
        self._height_spin = self._settings_spin_row(
            cl_l, "游戏高度", cfg_int("game_height", 480, 240, 4320),
            "game_height", 240, 4320, " px")

        def _apply_preset(_i=None):
            wh = self._preset_combo.currentData()
            if not wh:
                return
            w, h = int(wh[0]), int(wh[1])
            CONFIG["game_width"] = w
            CONFIG["game_height"] = h
            save_config()
            self._width_spin.setValue(w)
            self._height_spin.setValue(h)

        self._preset_combo.currentIndexChanged.connect(_apply_preset)
        self._settings_text_row(
            cl_l, "附加 JVM", CONFIG.get("jvm_extra", ""), "jvm_extra",
            "例：-Djava.net.preferIPv4Stack=true（留空则不附加）")
        self._settings_check(
            cl_l, "游戏启动成功后自动关闭启动器",
            CONFIG.get("close_on_launch", False), "close_on_launch")
        launch_tip = QLabel("附加 JVM 参数会追加在低内存 / G1GC 参数之后；-cp、-classpath、-jar 会被自动忽略以防覆盖启动链路。")
        launch_tip.setWordWrap(True)
        launch_tip.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        cl_l.addWidget(launch_tip)
        layout.addWidget(card_l)

        # ---------- 游戏目录 ----------
        card3, cl3 = self._settings_card("游戏目录")
        dir_label = QLabel(f"当前 .minecraft 目录：\n{self.minecraft_dir}")
        dir_label.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        dir_label.setWordWrap(True)
        cl3.addWidget(dir_label)

        btn_row = QHBoxLayout()
        choose_btn = QPushButton("选择 .minecraft 目录")
        choose_btn.setFixedHeight(32)
        choose_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR}); color: white; border: 1px solid {glass_btn_border()};
                border-radius: 8px; padding: 0 16px; font-size: 12px;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        choose_btn.setCursor(QCursor(Qt.PointingHandCursor))
        choose_btn.clicked.connect(self._choose_dir)
        btn_row.addWidget(choose_btn)

        auto_btn = QPushButton("自动检测")
        auto_btn.setFixedHeight(32)
        auto_btn.setStyleSheet(f"""
            QPushButton {{
                background: {glass_btn_bg()}; color: {PRIMARY_COLOR};
                border: 1px solid {PRIMARY_COLOR};
                border-radius: 4px; padding: 0 16px; font-size: 12px;
            }}
            QPushButton:hover {{ background: {NAV_SELECTED}; }}
        """)
        auto_btn.setCursor(QCursor(Qt.PointingHandCursor))
        auto_btn.clicked.connect(self._auto_detect)
        btn_row.addWidget(auto_btn)

        open_dir_btn = QPushButton("打开目录")
        open_dir_btn.setFixedHeight(32)
        open_dir_btn.setCursor(QCursor(Qt.PointingHandCursor))
        open_dir_btn.setStyleSheet(f"""
            QPushButton {{
                background: {glass_btn_bg()}; color: {PRIMARY_COLOR};
                border: 1px solid {PRIMARY_COLOR};
                border-radius: 4px; padding: 0 16px; font-size: 12px;
            }}
            QPushButton:hover {{ background: {NAV_SELECTED}; }}
        """)
        open_dir_btn.clicked.connect(self._open_minecraft_dir)
        btn_row.addWidget(open_dir_btn)

        btn_row.addStretch()
        cl3.addLayout(btn_row)

        info = QLabel(
            "版本隔离说明：\n"
            "• 在上方版本下拉框选择特定版本后，下载的文件将放入该版本的独立目录\n"
            "  （如 versions/1.20.1/mods/），与 PCL2 版本隔离完全兼容\n"
            "• 选择「全局」则下载到 .minecraft 根目录下对应文件夹\n"
            "• PCL2 本身的下载和启动功能不受影响"
        )
        info.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY}; line-height: 1.5;")
        info.setWordWrap(True)
        cl3.addWidget(info)
        layout.addWidget(card3)

        # ---------- 缓存与占用 ----------
        card4, cl4 = self._settings_card("缓存与占用")
        self._space_label = QLabel("统计中…")
        self._space_label.setWordWrap(True)
        self._space_label.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY}; line-height: 1.5;")
        cl4.addWidget(self._space_label)
        cache_note = QLabel("资源图标缓存在本地，可离线显示；清除后下次浏览需重新下载图标。临时文件是未完成下载的残留，可安全清理。")
        cache_note.setWordWrap(True)
        cache_note.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        cl4.addWidget(cache_note)
        # 内存优化：内存缓存上限可调，长时间浏览也不会无限占用内存
        self._settings_combo_row(
            cl4, "详情缓存上限",
            [(10, "10 项（省内存）"), (30, "30 项（推荐）"),
             (60, "60 项（更快回看）")],
            cfg_int("detail_cache_max", 30, 5, 200), "detail_cache_max", int)
        self._settings_combo_row(
            cl4, "搜索缓存上限",
            [(10, "10 项（省内存）"), (40, "40 项（推荐）"),
             (80, "80 项（更快回看）")],
            cfg_int("search_cache_max", 40, 5, 200), "search_cache_max", int)
        cache_row = QHBoxLayout()
        outline_btn = f"""
            QPushButton {{
                background: {glass_btn_bg()}; color: {PRIMARY_COLOR};
                border: 1px solid {PRIMARY_COLOR};
                border-radius: 4px; padding: 0 16px; font-size: 12px;
            }}
            QPushButton:hover {{ background: {NAV_SELECTED}; }}
        """
        clear_btn = QPushButton("清除图标缓存")
        clear_btn.setFixedHeight(32)
        clear_btn.setCursor(QCursor(Qt.PointingHandCursor))
        clear_btn.setStyleSheet(outline_btn)
        clear_btn.clicked.connect(self._clear_icon_cache)
        tmp_btn = QPushButton("清理下载临时文件")
        tmp_btn.setFixedHeight(32)
        tmp_btn.setCursor(QCursor(Qt.PointingHandCursor))
        tmp_btn.setStyleSheet(outline_btn)
        tmp_btn.clicked.connect(self._clean_tmp_files)
        log_clean_btn = QPushButton("清理游戏日志/崩溃报告")
        log_clean_btn.setFixedHeight(32)
        log_clean_btn.setCursor(QCursor(Qt.PointingHandCursor))
        log_clean_btn.setStyleSheet(outline_btn)
        log_clean_btn.clicked.connect(self._clean_game_logs)
        cache_row.addWidget(clear_btn)
        cache_row.addWidget(tmp_btn)
        cache_row.addWidget(log_clean_btn)
        cache_row.addStretch()
        cl4.addLayout(cache_row)
        layout.addWidget(card4)
        self._refresh_space_overview()

        # ---------- 关于与更新 ----------
        card_u, cl_u = self._settings_card("关于与更新")
        ver_label = QLabel(f"当前版本：{APP_VERSION}")
        ver_label.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {TEXT_PRIMARY};")
        cl_u.addWidget(ver_label)
        self._settings_check(
            cl_u, "启动时自动检查更新（关闭后仍可手动检查）",
            CONFIG.get("auto_update_check", True), "auto_update_check")

        # Java 运行环境检测
        _java = find_java_executable()
        java_label = QLabel(f"Java：{_java}" if _java else "Java：未检测到（启动游戏前会自动下载内置运行时）")
        java_label.setWordWrap(True)
        java_label.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        cl_u.addWidget(java_label)

        log_row = QHBoxLayout()
        log_btn = QPushButton("查看启动日志")
        log_btn.setFixedHeight(32)
        log_btn.setCursor(QCursor(Qt.PointingHandCursor))
        log_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR};
                border: 1px solid {glass_btn_border()}; border-radius: 4px;
                padding: 0 16px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        log_btn.clicked.connect(self._open_launcher_log)
        log_row.addWidget(log_btn)

        diag_btn = QPushButton("日志与崩溃报告")
        diag_btn.setFixedHeight(32)
        diag_btn.setCursor(QCursor(Qt.PointingHandCursor))
        diag_btn.setStyleSheet(f"""
            QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR};
                border: 1px solid {glass_btn_border()}; border-radius: 4px;
                padding: 0 16px; font-size: 12px; }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; }}
        """)
        diag_btn.clicked.connect(self._show_game_logs)
        log_row.addWidget(diag_btn)

        log_row.addStretch()
        cl_u.addLayout(log_row)

        self._settings_text_row(
            cl_u, "更新仓库", CONFIG.get("update_repo", ""), "update_repo",
            "GitHub 仓库 owner/name，例如 myname/PCLDownloader")
        self._update_status_label = QLabel("尚未检查更新")
        self._update_status_label.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        cl_u.addWidget(self._update_status_label)
        upd_row = QHBoxLayout()
        check_btn = QPushButton("检查更新")
        check_btn.setFixedHeight(32)
        check_btn.setCursor(QCursor(Qt.PointingHandCursor))
        check_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR});
                color: white; border: 1px solid {glass_btn_border()}; border-radius: 8px; padding: 0 16px; font-size: 12px;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        check_btn.clicked.connect(lambda: self._check_updates(auto=False))
        apply_btn(check_btn, "primary", radius=10, padding="0 18px", font_size=13)
        upd_row.addWidget(check_btn)
        upd_row.addStretch()
        cl_u.addLayout(upd_row)
        upd_tip = QLabel("更新通过 GitHub Releases 检查：Release 标签版本号高于当前版本时，下载附件 EXE 并在退出后自动覆盖重启。")
        upd_tip.setWordWrap(True)
        upd_tip.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        cl_u.addWidget(upd_tip)
        layout.addWidget(card_u)

        foot = QLabel("以上设置均自动保存，下次打开程序时保留")
        foot.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
        layout.addWidget(foot)
        layout.addStretch()

        self.results_layout.addWidget(page)
        self.results_layout.addStretch()
        self._fade_in()

    def _set_theme(self, key):
        if CONFIG.get("theme") == key:
            return
        CONFIG["theme"] = key
        save_config()
        self._restart_for_theme()

    def _set_accent(self, key):
        if CONFIG.get("accent") == key:
            return
        CONFIG["accent"] = key
        save_config()
        self._restart_for_theme()

    def _restart_for_theme(self):
        """应用主题：按新配色重建窗口，并保留当前页面与窗口尺寸。"""
        try:
            apply_theme()
            self._keep_http_session = True
            geo = self.geometry()
            was_max = self.isMaximized()
            current_page = self.current_page
            new_win = PCLDownloader()
            new_win._first_shown = True
            new_win._switch_page(current_page)
            if was_max:
                new_win.showMaximized()
            else:
                new_win.setGeometry(geo)
                new_win.show()
            self.close()
            self.deleteLater()
        except Exception as e:
            QMessageBox.warning(self, "提示", f"应用主题失败：{e}")

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择 .minecraft 目录", self.minecraft_dir)
        if d:
            self.minecraft_dir = d
            CONFIG["minecraft_dir"] = d
            save_config()
            self.dir_label.setText(f"目录：{d}")
            self._load_versions()
            self._show_settings()

    def _auto_detect(self):
        self.minecraft_dir = self._detect_minecraft_dir()
        CONFIG["minecraft_dir"] = self.minecraft_dir
        save_config()
        self.dir_label.setText(f"目录：{self.minecraft_dir}")
        self._load_versions()
        self._show_settings()
        QMessageBox.information(self, "自动检测", f"已检测到目录：\n{self.minecraft_dir}")

    def _clear_icon_cache(self):
        try:
            count = 0
            if ICON_CACHE_DIR.exists():
                for f in ICON_CACHE_DIR.iterdir():
                    try:
                        if f.is_file():
                            f.unlink()
                            count += 1
                    except Exception:
                        pass
            QMessageBox.information(self, "缓存", f"已清除 {count} 个缓存图标。")
        except Exception as e:
            QMessageBox.warning(self, "缓存", f"清除失败：{e}")

    def _install_local_file(self):
        """把本地模组 / 资源包文件直接装入当前版本对应的资源目录。"""
        try:
            if self.current_page not in ("MOD", "光影", "材质包", "整合包"):
                QMessageBox.information(self, "本地安装", "请先进入 MOD / 光影 / 材质包 / 整合包页面。")
                return
            path, _ = QFileDialog.getOpenFileName(
                self, "选择要安装的本地文件", "",
                "模组与资源包 (*.jar *.zip *.mrpack *.pack.mcmeta *.json);;所有文件 (*.*)")
            if not path:
                return
            src = Path(path)
            if not src.exists():
                QMessageBox.warning(self, "本地安装", "所选文件不存在。")
                return
            save_dir = Path(self._get_download_dir())
            save_dir.mkdir(parents=True, exist_ok=True)
            dest = save_dir / src.name
            if dest.exists():
                ans = QMessageBox.question(
                    self, "覆盖确认",
                    f"目标位置已存在同名文件：\n{dest}\n\n是否覆盖？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if ans != QMessageBox.Yes:
                    return
            shutil.copy2(src, dest)
            note = "启动对应版本后即可在游戏内生效。"
            if src.suffix.lower() == ".mrpack":
                note = "整合包已暂存到 modpacks 目录；mrpack 需在游戏内或整合包导入流程中完成安装。"
            QMessageBox.information(self, "本地安装", f"已安装到：\n{dest}\n\n{note}")
        except Exception as e:
            QMessageBox.warning(self, "本地安装", f"安装失败：{e}")

    def _tmp_files(self):
        """收集 .minecraft 下未完成下载的 .part / .parts 临时文件。"""
        root = Path(self.minecraft_dir)
        files = []
        try:
            if root.exists():
                files.extend(f for f in root.rglob("*.part") if f.is_file())
                for d in root.glob("*.parts"):
                    if d.is_dir():
                        files.extend(p for p in d.rglob("*.part") if p.is_file())
        except Exception:
            pass
        size = 0
        for f in files:
            try:
                size += f.stat().st_size
            except Exception:
                pass
        return files, size

    def _refresh_space_overview(self):
        """在后台统计目录占用，避免进入设置页时同步递归扫描整个 .minecraft 卡住界面。"""
        self._stop_thread("space_scan_thread")
        if hasattr(self, "_space_label"):
            try:
                self._space_label.setText("正在统计本目录占用…")
            except RuntimeError:
                return

        root = Path(self.minecraft_dir)
        label_map = {"mods": "MOD", "shaderpacks": "光影", "resourcepacks": "材质包",
                     "screenshots": "截图", "saves": "存档"}
        targets = [("已下载版本", root / "versions")]
        for sub, name in label_map.items():
            targets.append((name, root / sub))
        targets.append(("图标缓存", ICON_CACHE_DIR))

        class _SpaceScanThread(QThread):
            done = Signal(dict)

            def __init__(self, items, tmp_provider, log_provider):
                super().__init__()
                self._items = items
                self._tmp_provider = tmp_provider
                self._log_provider = log_provider

            def run(self):
                parts = {}
                for name, p in self._items:
                    try:
                        parts[name] = dir_size(p) if p.is_dir() else 0
                    except Exception:
                        parts[name] = 0
                    if self.isInterruptionRequested():
                        return
                try:
                    _files, tmp_size = self._tmp_provider()
                    parts["未完成下载临时文件"] = tmp_size
                except Exception:
                    pass
                try:
                    log_size = 0
                    for f in self._log_provider():
                        try:
                            log_size += f.stat().st_size
                        except OSError:
                            pass
                    parts["游戏日志/崩溃报告"] = log_size
                except Exception:
                    pass
                if not self.isInterruptionRequested():
                    self.done.emit(parts)

        th = _SpaceScanThread(targets, self._tmp_files,
                              lambda: collect_game_log_cleanup_files(root))

        def _apply(parts):
            try:
                if not hasattr(self, "_space_label"):
                    return
                lines = [f"{name}：{human_size(size)}" for name, size in parts.items() if size > 0]
                total = sum(parts.values())
                text = "本目录占用：" + human_size(total) + "\n" + "　".join(lines)
                self._space_label.setText(text)
            except RuntimeError:
                pass

        th.done.connect(_apply)
        self.space_scan_thread = th
        th.start()

    def _clean_tmp_files(self):
        try:
            files, size = self._tmp_files()
            if not files:
                QMessageBox.information(self, "临时文件", "没有发现未完成下载的临时文件。")
                return
            ans = QMessageBox.question(
                self, "清理临时文件",
                f"发现 {len(files)} 个未完成下载的临时文件（共 {human_size(size)}）。\n删除后不影响已安装的版本与 MOD，确定清理吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            removed = 0
            for f in files:
                try:
                    f.unlink()
                    removed += 1
                except Exception:
                    pass
            # 清理空的 .parts 目录
            root = Path(self.minecraft_dir)
            try:
                for d in root.glob("*.parts"):
                    if d.is_dir() and not any(d.iterdir()):
                        d.rmdir()
            except Exception:
                pass
            self._refresh_space_overview()
            QMessageBox.information(self, "临时文件", f"已清理 {removed} 个临时文件，释放 {human_size(size)}。")
        except Exception as e:
            QMessageBox.warning(self, "临时文件", f"清理失败：{e}")

    def _open_launcher_log(self):
        """用系统默认程序打开最新的启动日志；没有则回退到错误日志。"""
        try:
            candidates = []
            versions = Path(self.minecraft_dir) / "versions"
            if versions.is_dir():
                logs = sorted(versions.glob("*/launcher.log"),
                              key=lambda p: p.stat().st_mtime, reverse=True)
                candidates.extend(logs)
            app_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
            candidates.append(app_dir / "PCL下载器_error.log")
            for c in candidates:
                if c.exists():
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(c)))
                    return
            QMessageBox.information(self, "日志", "暂时还没有启动日志，启动一次游戏后即可生成。")
        except Exception as e:
            QMessageBox.warning(self, "日志", f"无法打开日志：{e}")

    def _show_game_logs(self):
        """打开游戏日志 / 崩溃报告诊断中心。"""
        try:
            dlg = GameLogDialog(self.minecraft_dir, self)
            dlg.exec()
        except Exception as e:
            QMessageBox.warning(self, "游戏日志", f"无法打开日志中心：{e}")

    def _clean_game_logs(self):
        """清理 logs、crash-reports 与各版本 launcher.log（仅日志文件，不动存档/模组）。"""
        try:
            files = collect_game_log_cleanup_files(self.minecraft_dir)
            if not files:
                QMessageBox.information(self, "清理日志", "没有可清理的游戏日志或崩溃报告。")
                return
            size = 0
            for f in files:
                try:
                    size += f.stat().st_size
                except OSError:
                    pass
            ans = QMessageBox.question(
                self, "清理游戏日志",
                f"发现 {len(files)} 个日志 / 崩溃报告文件（共 {human_size(size)}）。\n"
                "将删除 logs、crash-reports 内文件以及各版本 launcher.log，\n"
                "不影响存档、MOD、资源包与游戏本体。确定清理吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                return
            removed = 0
            for f in files:
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
            self._refresh_space_overview()
            QMessageBox.information(
                self, "清理日志", f"已清理 {removed} 个日志文件，释放 {human_size(size)}。")
        except Exception as e:
            QMessageBox.warning(self, "清理日志", f"清理失败：{e}")

    def _open_minecraft_dir(self):
        """在系统文件管理器中打开当前 .minecraft 目录。"""
        try:
            p = Path(self.minecraft_dir)
            if not p.exists():
                QMessageBox.information(
                    self, "游戏目录", "目录尚不存在，请先选择或自动检测 .minecraft 目录。")
                return
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
        except Exception as e:
            QMessageBox.warning(self, "打开目录", f"无法打开目录：{e}")

    def _build_commands(self):
        """Ctrl+K 命令面板的动作清单（页面 / 外观 / 工具）。"""
        page_kw = {
            "启动": "qidong home launch 首页",
            "游戏版本": "version 版本 下载 安装 游戏",
            "MOD": "mod 模组",
            "光影": "shader 光影 着色器",
            "材质包": "texture resourcepack 材质 资源包",
            "整合包": "modpack 整合包",
            "存档": "save 存档 世界 备份",
            "备份": "backup snapshot 备份 快照 恢复 回滚 迁移 时间机器",
            "下载": "download 下载中心 暂停 继续 停止 进度 任务 断点续传",
            "截图": "screenshot 截图 相册",
            "版本管理": "instance 实例 版本管理",
            "账号": "account login 登录 微软 离线",
            "设置": "settings 配置 外观 主题 背景",
        }
        pages = [
            ("启动", "启动器"), ("游戏版本", "游戏版本"), ("MOD", "MOD"),
            ("光影", "光影"), ("材质包", "材质包"), ("整合包", "整合包"),
            ("存档", "存档管理"), ("备份", "实例备份"), ("下载", "下载中心"), ("截图", "截图管理"), ("版本管理", "版本管理"),
            ("账号", "账号"), ("设置", "设置"),
        ]
        acts = []
        for key, text in pages:
            acts.append({
                "group": "页面导航", "title": text,
                "keywords": f"{key} {page_kw.get(key, '')}",
                "cb": lambda k=key: self._switch_page(k),
            })

        for k, name in (("light", "浅色主题"), ("dark", "深色主题"),
                        ("tech", "科技深空主题")):
            acts.append({
                "group": "外观", "title": name,
                "keywords": f"theme 主题 配色 {k}",
                "cb": lambda k=k: self._set_theme(k),
            })
        accent_names = {
            "blue": "蔚蓝", "green": "翠绿", "purple": "紫罗兰",
            "orange": "暖橙", "pink": "樱粉", "cyan": "科技青",
        }
        for k, name in accent_names.items():
            acts.append({
                "group": "外观", "title": f"强调色：{name}",
                "keywords": f"accent 强调色 主题色 {k}",
                "cb": lambda k=k: self._set_accent(k),
            })

        pinned = getattr(self, "_pinned", False)
        acts.extend([
            {"group": "工具",
             "title": "取消窗口置顶" if pinned else "窗口置顶（始终在最前）",
             "keywords": "pin topmost 置顶 悬浮 最前",
             "cb": self._toggle_always_on_top},
            {"group": "工具", "title": "打开游戏目录",
             "keywords": "minecraft dir folder 目录 文件夹 .minecraft",
             "cb": self._open_minecraft_dir},
            {"group": "工具", "title": "实例备份与恢复（时间机器）",
             "keywords": "backup snapshot 备份 快照 恢复 回滚 迁移 存档",
             "cb": lambda: self._switch_page("备份")},
            {"group": "工具", "title": "游戏日志与崩溃诊断",
             "keywords": "log crash 崩溃 日志 诊断 报错",
             "cb": self._show_game_logs},
            {"group": "工具", "title": "清理游戏日志与崩溃报告",
             "keywords": "clean 清理 日志 崩溃报告 crash-reports",
             "cb": self._clean_game_logs},
            {"group": "工具", "title": "清理临时文件",
             "keywords": "tmp temp 临时 缓存 清理",
             "cb": self._clean_tmp_files},
            {"group": "工具", "title": "检查更新",
             "keywords": "update 升级 新版本",
             "cb": lambda: self._check_updates(False)},
            {"group": "工具", "title": "本地 AI 助手",
             "keywords": "ai 助手 对话 找模组 崩溃诊断 本地模型 ollama",
             "cb": self._open_ai_assistant},
            {"group": "工具", "title": "打开设置",
             "keywords": "settings 配置 偏好",
             "cb": self._show_settings},
        ])
        return acts

    def _open_command_palette(self):
        dlg = getattr(self, "_cmd_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.raise_()
            dlg.search.setFocus()
            return
        dlg = _CommandPalette(self, self._build_commands())
        self._cmd_dlg = dlg

        def _on_finished(code):
            chosen = dlg._chosen
            if code == QDialog.Accepted and chosen is not None:
                cb = chosen.get("cb")
                if cb:
                    QTimer.singleShot(0, cb)

        dlg.finished.connect(_on_finished)
        dlg.open()

    def _toggle_always_on_top(self):
        """切换窗口置顶；setWindowFlag 会隐藏窗口，需重新 show 并恢复最大化。"""
        self._pinned = not getattr(self, "_pinned", False)
        was_max = self.isMaximized()
        try:
            self.setWindowFlag(Qt.WindowStaysOnTopHint, self._pinned)
            self.show()
            if was_max:
                self.showMaximized()
            QTimer.singleShot(0, self._apply_window_mask)
        except Exception:
            pass

    def _clear_results(self):
        self._stop_loading_anim()
        # 下载中心页面整体销毁时，卡片字典里残留的是已 deleteLater 的控件引用。
        # 必须同步清空，否则高频 task_changed 回调会访问野指针抛异常（CPU 飙高）。
        try:
            self._dl_cards = {}
        except Exception:
            pass
        while self.results_layout.count():
            item = self.results_layout.takeAt(0)
            w = item.widget()
            if w:
                # takeAt 只把控件移出布局，deleteLater 要等事件循环；
                # 立即 hide 可避免快速切页/截图时旧页面残留在原位形成叠影。
                try:
                    w.hide()
                except Exception:
                    pass
                w.deleteLater()

    def _on_filter_changed(self):
        """筛选条件变化后自动重新搜索，避免用户还需要手动点搜索按钮。"""
        if self.current_page in ("启动", "游戏版本", "账号", "存档", "备份", "设置", "截图", "版本管理", "AI"):
            return
        self._do_search()

    def _do_search(self):
        query = self.search_input.text().strip()
        if self.current_page in ("启动", "游戏版本", "账号", "存档", "备份", "设置", "截图", "版本管理", "AI"):
            return

        res_type = RESOURCE_TYPES.get(self.current_page, "mod")
        mc_ver = self.mc_version_combo.currentData() or ""
        loader = self.loader_combo.currentData() or ""
        key = (self.current_page, query, mc_ver, loader)
        self._search_key = key

        # 快路径：无关键词、无筛选时直接吃启动预加载的热门缓存（秒开，不再等网络）
        cached = PRELOAD.get("hits", {}).get(self.current_page)
        if cached and not query and not mc_ver and not loader:
            self._search_loading = False
            self.search_btn.setEnabled(True)
            self._show_results(cached)
            try:
                self.download_status_label.setText("热门资源来自预加载缓存")
            except Exception:
                pass
            return

        # 快路径二：同一组参数 10 分钟内复用上次结果（切回页面不用重搜）
        recent = SEARCH_CACHE.get(key)
        if recent and (time.time() - recent[0]) < SEARCH_CACHE_TTL:
            self._search_loading = False
            self.search_btn.setEnabled(True)
            self._show_results(recent[1])
            try:
                self.download_status_label.setText("搜索结果来自缓存")
            except Exception:
                pass
            return

        self._clear_results()
        self._show_loading("搜索中...")
        self._fade_in()
        self._search_loading = True
        self.search_btn.setEnabled(False)

        # 该页面已有同一组参数的请求在飞：直接"复活"这条请求，不再新建线程
        inf = getattr(self, "_page_inflight", {}).get(self.current_page)
        if inf is not None:
            th = inf.get("thread")
            if th is not None and th.isRunning() and inf.get("key", ("",))[1:] == key[1:]:
                self._search_seq = inf["seq"]
                self._search_key = key
                self._search_loading = True
                return
            else:
                self._page_inflight.pop(self.current_page, None)

        # 代次校验：旧线程（已退休但仍可能在跑）回包后不会覆盖当前结果
        self._inflight_key = key
        self._search_seq = getattr(self, "_search_seq", 0) + 1
        seq = self._search_seq
        self._stop_thread("search_thread")
        self.search_thread = SearchThread(query, res_type, mc_ver, loader)
        self.search_thread.results.connect(lambda hits, s=seq: self._show_results(hits, s))
        self.search_thread.error.connect(lambda e, s=seq: self._on_search_error(e, s))
        self.search_thread.start()
        if not hasattr(self, "_page_inflight"):
            self._page_inflight = {}
        self._page_inflight[self.current_page] = {"key": key, "seq": seq, "thread": self.search_thread}

    def _on_search_error(self, msg, seq=None):
        if getattr(self, "_closing", False):
            return
        if seq is not None and seq != getattr(self, "_search_seq", 0):
            return
        self._search_loading = False
        try:
            self.search_btn.setEnabled(True)
        except Exception:
            pass
        self._inflight_key = None
        try:
            for p, inf in list(getattr(self, "_page_inflight", {}).items()):
                if inf.get("seq") == seq:
                    self._page_inflight.pop(p, None)
        except Exception:
            pass
        self._show_error(f"搜索失败: {msg}")

    def _show_results(self, hits, seq=None):
        if getattr(self, "_closing", False):
            return
        if seq is not None and seq != getattr(self, "_search_seq", 0):
            return
        if seq is not None:
            self._inflight_key = None
            try:
                for p, inf in list(getattr(self, "_page_inflight", {}).items()):
                    if inf.get("seq") == seq:
                        self._page_inflight.pop(p, None)
            except Exception:
                pass
        self._search_loading = False
        try:
            self.search_btn.setEnabled(True)
        except Exception:
            pass
        # 只有真实网络回包才写缓存（预加载/兜底渲染走 seq=None，不污染查询缓存）
        if seq is not None and getattr(self, "_search_key", None):
            try:
                SEARCH_CACHE[self._search_key] = (time.time(), hits)
                _trim_cache(SEARCH_CACHE, cfg_int("search_cache_max", SEARCH_CACHE_MAX, 5, 200),
                            drop_oldest_by_ts=True)
            except Exception:
                pass
        self._clear_results()
        try:
            self.download_status_label.setText(f"已找到 {len(hits)} 个资源")
        except Exception:
            pass
        if not hits:
            empty = QLabel(
                "未找到相关资源\n\n可换用更短的中文词，或直接输入英文关键词\n（如 sword、map、shader）"
            )
            empty.setAlignment(Qt.AlignCenter)
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 14px; padding: 50px 40px;")
            self.results_layout.addWidget(empty)
            self.results_layout.addStretch()
            return

        cards = []
        icon_targets = {}   # project_id -> 卡片，供批量图标回调定位
        icon_items = []
        for hit in hits:
            card = ResourceCard(hit)
            card.card_clicked.connect(self._open_detail)
            self.results_layout.addWidget(card)
            cards.append(card)
            pid = hit.get("project_id", "")
            icon_url = hit.get("icon_url")
            if icon_url and pid:
                icon_targets[pid] = card
                icon_items.append((pid, icon_url))

        # 图标统一交给一个批量加载线程（内部并发 4 路），不再每张卡片开一个线程
        self._stop_thread("icon_batch_thread")
        if icon_items:
            batch = IconBatchLoader(icon_items)
            batch.one_loaded.connect(
                lambda pid, data: self._on_icon_bytes(pid, data, icon_targets.get(pid)))
            self.icon_batch_thread = batch
            batch.start()

        self.results_layout.addStretch()
        self._fade_in()
        # 卡片 stagger 入场：等页面淡入启动后再开始，避免两套动画抢首帧
        try:
            QTimer.singleShot(120, lambda: StaggerAnimator.run(self, cards))
        except Exception:
            pass

    def _show_error(self, msg):
        self._clear_results()
        err = QLabel(msg)
        err.setAlignment(Qt.AlignCenter)
        err.setStyleSheet("color: #E81123; font-size: 13px; padding: 60px;")
        self.results_layout.addWidget(err)
        self.results_layout.addStretch()

    # ============ 详情页 ============
    def _show_loading(self, text="加载中...", detail=False):
        """加载态：默认资源列表骨架；detail=True 时用 PCL2 风格详情页专用骨架。"""
        self._clear_results()

        if detail:
            detail_skel = DetailSkeletonWidget(text, self)
            self.results_layout.addWidget(detail_skel)
            self.results_layout.addStretch()
            # 复用现有清理逻辑：stop() 会被 _stop_loading_anim 调用
            detail_skel._skeletons = [detail_skel]
            detail_skel._spinner = None
            return detail_skel

        load_widget = QWidget()
        load_widget.setObjectName("loadWidget")
        lw = QVBoxLayout(load_widget)
        lw.setContentsMargins(0, 24, 0, 0)
        lw.setAlignment(Qt.AlignTop)
        lw.setSpacing(12)

        # 顶部：旋转弧线 + 文案（水平排布，比居中大图标更克制）
        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(16, 0, 16, 0)
        hl.setSpacing(12)
        hl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        spinner = _ArcSpinner(head, size=22)
        hl.addWidget(spinner)

        tip = QLabel(text)
        tip.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12px; font-family: {FONT_UI};")
        hl.addWidget(tip)
        hl.addStretch()
        lw.addWidget(head)

        # 骨架行：模拟真实卡片布局，加载完成后被真实内容替换
        skeleton = []
        for _ in range(6):
            sk = SkeletonRow(load_widget)
            lw.addWidget(sk)
            skeleton.append(sk)
        load_widget._skeletons = skeleton
        load_widget._spinner = spinner

        self.results_layout.addWidget(load_widget)
        self.results_layout.addStretch()
        return load_widget

    def _stop_loading_anim(self):
        """停止骨架屏与旋转动画的定时器，避免切页后仍在后台刷新。"""
        try:
            for i in range(self.results_layout.count()):
                item = self.results_layout.itemAt(i)
                w = item.widget() if item else None
                if w is None:
                    continue
                for sk in getattr(w, "_skeletons", []) or []:
                    try:
                        sk.stop()
                    except Exception:
                        pass
                sp = getattr(w, "_spinner", None)
                if sp is not None:
                    try:
                        sp.stop()
                    except Exception:
                        pass
        except Exception:
            pass

    def _fade_in(self, widget=None):
        """切页过渡：自然淡入 + 轻微上移（带首屏/尺寸保护，避免首次进入空白）"""
        from PySide6.QtCore import QPropertyAnimation, QParallelAnimationGroup, QTimer
        host = getattr(self, "_fx_host", None) or self.results_container

        if getattr(self, "_fx_anim", None) is not None:
            try:
                self._fx_anim.stop()
            except Exception:
                pass
            self._fx_anim = None
        if getattr(self, "_fx_timer", None) is not None:
            try:
                self._fx_timer.stop()
            except Exception:
                pass
            self._fx_timer = None

        # 关键保护：窗口尚未显示或布局未完成时不挂动效，
        # 否则特效会以 0 透明度/0 尺寸渲染出空白画面（首次进入白屏的根因）
        try:
            if not host.isVisible() or host.width() <= 2 or host.height() <= 2:
                if host.graphicsEffect() is not None:
                    host.setGraphicsEffect(None)
                return
        except Exception:
            return

        old = host.graphicsEffect()
        if old is not None:
            try:
                host.setGraphicsEffect(None)
            except Exception:
                pass

        # 减少动态效果：直接显示最终态，不做淡入/位移/缩放，保留切换反馈但不拖沓
        if not motion_enabled():
            if host.graphicsEffect() is not None:
                host.setGraphicsEffect(None)
            return

        eff = PageFadeEffect(host)
        eff._opacity = 0.0
        eff._dy = 8.0
        eff._scale = 0.992
        host.setGraphicsEffect(eff)

        oanim = QPropertyAnimation(eff, b"opacity", self)
        oanim.setDuration(DUR_PAGE_IN)
        oanim.setStartValue(0.0)
        oanim.setEndValue(1.0)
        oanim.setEasingCurve(easing_curve(EASE_PAGE))

        yanima = QPropertyAnimation(eff, b"dy", self)
        yanima.setDuration(DUR_PAGE_IN)
        yanima.setStartValue(8.0)
        yanima.setEndValue(0.0)
        yanima.setEasingCurve(easing_curve(EASE_PAGE))

        sanim = QPropertyAnimation(eff, b"scale", self)
        sanim.setDuration(DUR_PAGE_IN)
        sanim.setStartValue(0.992)
        sanim.setEndValue(1.0)
        sanim.setEasingCurve(easing_curve(EASE_PAGE))

        def _done():
            # 动画结束必须移除特效，恢复原始渲染，防止残留半透明/缩放
            if getattr(self, "_closing", False):
                return
            try:
                if host.graphicsEffect() is eff:
                    host.setGraphicsEffect(None)
            except Exception:
                pass

        group = QParallelAnimationGroup(self)
        group.addAnimation(oanim)
        group.addAnimation(yanima)
        group.addAnimation(sanim)
        group.finished.connect(_done)
        # 动画组结束后随其子动画一起释放，避免每次切页在主窗口下累积动画对象
        group.finished.connect(group.deleteLater)
        group.start()
        self._fx_anim = group
        # 兜底：即便动画异常中断，也要保证画面正常显示
        fx_timer = QTimer(self)
        fx_timer.setSingleShot(True)
        fx_timer.timeout.connect(_done)
        fx_timer.start(700)
        self._fx_timer = fx_timer

    def _clear_fx_effects(self, *effects):
        for e in effects:
            try:
                e.deleteLater()
            except Exception:
                pass

    def _on_icon_bytes(self, pid, data, target, size=0):
        """在 GUI 线程把图标字节转成 QPixmap（避免在子线程创建 QPixmap 导致崩溃）"""
        if target is None:
            return
        try:
            pm = QPixmap()
            if not pm.loadFromData(data):
                return
            # 只有确实需要缩小时才重采样，避免小图被无谓放大 + 每次多一次全图重采样
            if size and (pm.width() > size or pm.height() > size):
                pm = pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self._safe_set_icon(target, pm)
        except Exception:
            pass

    def _safe_set_icon(self, target, pm):
        """安全设置图标：目标控件可能已被删除（兼容 ResourceCard 与 QLabel）"""
        try:
            if target is None:
                return
            if hasattr(target, "set_icon"):
                target.set_icon(pm)
            else:
                target.setPixmap(pm)
        except Exception:
            pass

    def _clean_icon_thread(self, t):
        """图标加载线程完成后从列表移除，避免内存泄漏"""
        if t in self._detail_icon_threads:
            try:
                self._detail_icon_threads.remove(t)
            except ValueError:
                pass
        if t in self.icon_threads:
            try:
                self.icon_threads.remove(t)
            except ValueError:
                pass

    def _open_detail(self, hit):
        project_id = hit.get("project_id") or hit.get("slug")
        if not project_id:
            QMessageBox.warning(self, "错误", "无法获取项目信息")
            return
        self._prev_query = self.search_input.text().strip()

        # 快路径：本次运行内已打开过的项目直接复用数据，秒开
        cached = DETAIL_CACHE.get(project_id)
        if cached:
            try:
                self._show_detail(*cached)
                self.download_status_label.setText("详情页来自缓存")
            except Exception:
                pass
            return

        self._show_loading(f"正在加载 {hit.get('title', '')} 详情...", detail=True)
        self._fade_in()

        self._stop_thread("detail_thread")
        self._detail_seq = getattr(self, "_detail_seq", 0) + 1
        seq = self._detail_seq
        self.detail_thread = ProjectDetailThread(project_id)
        self.detail_thread.loaded.connect(
            lambda p, v, s=seq, pid=project_id: self._on_detail_loaded(pid, p, v, s))
        self.detail_thread.error.connect(lambda e, s=seq: self._on_detail_error(e, s))
        self.detail_thread.start()

    def _on_detail_error(self, msg, seq=None):
        if getattr(self, "_closing", False):
            return
        if seq is not None and seq != getattr(self, "_detail_seq", 0):
            return
        self._show_error(f"加载详情失败: {msg}")

    def _on_detail_loaded(self, project_id, project, versions, seq=None):
        """详情数据回主线程：先写缓存，再渲染"""
        if getattr(self, "_closing", False):
            return
        if seq is not None and seq != getattr(self, "_detail_seq", 0):
            return
        try:
            # 已存在时先删再插，让它成为最新项（LRU 语义），再裁到容量上限
            DETAIL_CACHE.pop(project_id, None)
            DETAIL_CACHE[project_id] = (project, versions)
            _trim_cache(DETAIL_CACHE, cfg_int("detail_cache_max", DETAIL_CACHE_MAX, 5, 200))
        except Exception:
            pass
        self._show_detail(project, versions)

    def _show_detail(self, project, versions):
        self._clear_results()
        self._detail_project_title = project.get("title", "该资源")

        page = QWidget()
        page.setObjectName("detailPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        # 返回栏
        top = QHBoxLayout()
        back_btn = QPushButton("← 返回")
        back_btn.setFixedHeight(30)
        back_btn.setCursor(QCursor(Qt.PointingHandCursor))
        back_btn.setStyleSheet(f"""
            QPushButton {{
                background: {glass_btn_bg()}; color: {PRIMARY_COLOR};
                border: 1px solid {PRIMARY_COLOR}; border-radius: 8px;
                padding: 0 14px; font-size: 12px; font-weight: 600;
            }}
            QPushButton:hover {{ background: {NAV_SELECTED}; }}
        """)
        back_btn.clicked.connect(self._back_to_list)
        top.addWidget(back_btn)
        top.addStretch()

        # 标题 + 打开官网链接
        pid = project.get("id", "")
        open_btn = QPushButton("打开官网页面")
        open_btn.setFixedHeight(30)
        open_btn.setCursor(QCursor(Qt.PointingHandCursor))
        open_btn.setStyleSheet(f"""
            QPushButton {{
                background: {glass_btn_bg()}; color: {TEXT_SECONDARY};
                border: 1px solid {glass_btn_border()}; border-radius: 8px;
                padding: 0 12px; font-size: 11px;
            }}
            QPushButton:hover {{ border: 1px solid {PRIMARY_COLOR}; color: {PRIMARY_COLOR}; }}
        """)
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://modrinth.com/{project.get('project_type','mod')}/{pid}")))
        top.addWidget(open_btn)
        layout.addLayout(top)

        # 头部信息
        header = QHBoxLayout()
        header.setSpacing(16)

        icon_label = QLabel()
        icon_label.setFixedSize(88, 88)
        icon_label.setStyleSheet(f"background: {card_surface_bg()}; border-radius: {RADIUS_MD}px;")
        icon_label.setAlignment(Qt.AlignCenter)
        icon_label.setText("?")
        icon_url = project.get("icon_url")
        if icon_url:
            tl = IconLoader(pid, icon_url)
            tl.loaded.connect(lambda p, data, lab=icon_label: self._on_icon_bytes(p, data, lab, 88))
            tl.finished.connect(lambda t=tl: self._clean_icon_thread(t))
            self._detail_icon_threads.append(tl)
            tl.start()
        header.addWidget(icon_label)

        info = QVBoxLayout()
        info.setSpacing(6)
        title = QLabel(project.get("title", "未知"))
        title.setStyleSheet(f"font-size: 20px; font-weight: bold; color: {TEXT_PRIMARY};")
        info.addWidget(title)

        author = project.get("author") or "未知"
        meta = QLabel(f"作者：{author}")
        meta.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        info.addWidget(meta)

        dl = project.get("downloads", 0)
        fl = project.get("follows", 0)
        pt = project.get("project_type", "mod")
        pt_cn = {"mod": "MOD", "modpack": "整合包", "resourcepack": "材质包",
                 "shader": "光影", "plugin": "插件", "datapack": "数据包"}.get(pt, pt)
        stats = QLabel(f"{dl:,} 下载 · {fl:,} 收藏 · 类型：{pt_cn}")
        stats.setStyleSheet(f"font-size: 12px; color: {TEXT_SECONDARY};")
        info.addWidget(stats)

        # 类型标签
        tags = project.get("categories") or []
        tags_str = "  ".join(CATEGORY_NAMES.get(c, c) for c in tags[:8])
        tag_label = QLabel(tags_str)
        tag_label.setStyleSheet(f"color: {PRIMARY_COLOR}; font-size: 11px;")
        info.addWidget(tag_label)
        info.addStretch()
        header.addLayout(info, 1)
        layout.addLayout(header)

        # ===== 顶部醒目信息条：推荐版本 + 前置资源（PCL2 风格，第一眼可见） =====
        self._build_detail_highlight_bar(layout, project, versions)

        # 分隔线
        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet(f"background: {BORDER_COLOR}; border: none;")
        sep.setFixedHeight(1)
        layout.addWidget(sep)

        # 简介
        desc_title = QLabel("简介")
        desc_title.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(desc_title)

        body = md_to_plain(project.get("body", ""))
        if not body:
            body = project.get("description", "暂无简介")
        # 简介中文化：常见句式/术语离线翻译，技术名词保留；已含中文的简介不二次加工
        try:
            body = zh_cn_description(body)
        except Exception:
            pass
        desc_label = QLabel(body)
        desc_label.setWordWrap(True)
        desc_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        desc_label.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY}; line-height: 1.6;")
        layout.addWidget(desc_label)

        # 分隔线
        sep2 = QFrame()
        sep2.setFrameShape(QFrame.HLine)
        sep2.setStyleSheet(f"background: {BORDER_COLOR}; border: none;")
        sep2.setFixedHeight(1)
        layout.addWidget(sep2)

        # 版本选择
        ver_title = QLabel("选择版本")
        ver_title.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY};")
        layout.addWidget(ver_title)

        from PySide6.QtWidgets import QListWidget, QListWidgetItem, QAbstractItemView
        self.detail_ver_list = QListWidget()
        self.detail_ver_list.setStyleSheet(f"""
            QListWidget {{
                border: 1px solid {BORDER_COLOR}; border-radius: 6px;
                background: {overlay_surface_bg()}; font-size: 12px;
                outline: none;
            }}
            QListWidget::item {{
                padding: 8px 10px;
                border-bottom: 1px solid {BORDER_COLOR};
                color: {TEXT_PRIMARY};
            }}
            QListWidget::item:selected {{
                background: {NAV_SELECTED};
                color: {TEXT_PRIMARY};
            }}
            QListWidget::item:hover {{ background: {NAV_HOVER}; }}
        """)
        self.detail_ver_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self._detail_versions = versions
        self._detail_ver_all = versions
        self._detail_ver_shown = 0
        # 惰性填充：先放前 60 条，滚到底部再追加（258 条全建 item 会明显拖慢首屏）
        self._append_detail_versions()
        try:
            self.detail_ver_list.verticalScrollBar().valueChanged.connect(self._on_detail_ver_scroll)
        except Exception:
            pass
        self.detail_ver_list.currentRowChanged.connect(self._on_version_selected)
        layout.addWidget(self.detail_ver_list)

        # 下载 + 依赖区
        self.detail_dl_btn = QPushButton("下载所选版本")
        self.detail_dl_btn.setFixedHeight(36)
        self.detail_dl_btn.setEnabled(False)
        self.detail_dl_btn.setCursor(QCursor(Qt.PointingHandCursor))
        self.detail_dl_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR}); color: white; border: 1px solid {glass_btn_border()};
                border-radius: 8px; font-size: 13px; font-weight: 600;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
            QPushButton:disabled {{ background: {DISABLED_BTN}; color: {TEXT_SECONDARY}; }}
        """)
        self.detail_dl_btn.clicked.connect(lambda: self._on_detail_download())
        apply_btn(self.detail_dl_btn, "success", radius=10, padding="0 24px", font_size=13)
        layout.addWidget(self.detail_dl_btn)

        # 依赖区（选中版本后填充）
        self.dep_title = QLabel("前置依赖")
        self.dep_title.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {TEXT_PRIMARY};")
        self.dep_title.hide()
        layout.addWidget(self.dep_title)
        self.dep_container = QWidget()
        self.dep_layout = QVBoxLayout(self.dep_container)
        self.dep_layout.setContentsMargins(0, 0, 0, 0)
        self.dep_layout.setSpacing(6)
        layout.addWidget(self.dep_container)

        layout.addStretch()
        self.results_layout.addWidget(page)
        self.results_layout.addStretch()
        self._fade_in()

        # 若没有版本可选，提示
        if not versions:
            self.detail_dl_btn.setText("暂无可用版本")
        else:
            # 智能默认选中：优先匹配当前 MC 版本与加载器偏好的版本，省去用户翻找
            best = self._pick_best_detail_row(versions)
            self.detail_ver_list.setCurrentRow(best if best < self.detail_ver_list.count() else 0)

    def _pick_best_detail_row(self, versions):
        """在版本列表里挑选最匹配当前筛选条件的行号（仅在前 60 条已渲染范围内）。"""
        try:
            mcv = self.mc_version_combo.currentData() or ""
            loader = self.loader_combo.currentData() or ""
            shown = min(len(versions), getattr(self, "_detail_ver_shown", len(versions)))
            best_idx, best_score = 0, -1
            for i, v in enumerate(versions[:shown]):
                score = 0
                gvs = v.get("game_versions", []) or []
                lds = v.get("loaders", []) or []
                if mcv and mcv in gvs:
                    score += 10
                if loader and loader in lds:
                    score += 6
                elif lds:
                    score += 1
                # 同等条件下优先新版本（列表本身按发布时间倒序）
                score += max(0, 5 - i) * 0.01
                if score > best_score:
                    best_score, best_idx = score, i
                if score >= 16:
                    break
            return best_idx
        except Exception:
            return 0

    def _build_detail_highlight_bar(self, layout, project, versions):
        """详情页顶部醒目信息条：推荐版本 + 前置资源摘要（参考 PCL2 的信息层级）。"""
        try:
            bar = QFrame()
            bar.setObjectName("detailHighlight")
            bar.setStyleSheet(f"""
                QFrame#detailHighlight {{ background: {card_surface_bg()}; border: 1px solid {PRIMARY_COLOR};
                    border-radius: {RADIUS_MD}px; }}
            """)
            bl = QHBoxLayout(bar)
            bl.setContentsMargins(14, 11, 14, 11)
            bl.setSpacing(14)

            rec = self._recommend_detail_version(versions)
            # 推荐版本块
            vcol = QVBoxLayout()
            vcol.setSpacing(2)
            vh = QLabel("推荐版本")
            vh.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            vcol.addWidget(vh)
            if rec:
                gv = ", ".join((rec.get("game_versions") or [])[:3])
                lds = ", ".join(LOADER_NAMES.get(x, x) for x in (rec.get("loaders") or [])[:3])
                vtxt = QLabel(f"v{rec.get('version_number', '')}  ·  {gv}  ·  {lds}")
                vtxt.setStyleSheet(f"font-size: 12px; color: {PRIMARY_COLOR}; font-weight: bold; font-family: {FONT_MONO};")
                vtxt.setToolTip("点击版本列表中的对应项即可下载；推荐版本按当前 MC 版本与加载器偏好匹配")
                vcol.addWidget(vtxt)
            else:
                vcol.addWidget(QLabel("暂无可用版本"))
            bl.addLayout(vcol, 1)

            # 竖分隔
            line = QFrame()
            line.setFrameShape(QFrame.VLine)
            line.setStyleSheet(f"color: {BORDER_COLOR};")
            bl.addWidget(line)

            # 前置资源块
            deps = (rec or {}).get("dependencies") or []
            req_n = sum(1 for d in deps if d.get("dependency_type") == "required")
            opt_n = sum(1 for d in deps if d.get("dependency_type") == "optional")
            dcol = QVBoxLayout()
            dcol.setSpacing(2)
            dh = QLabel("前置资源")
            dh.setStyleSheet(f"font-size: 11px; color: {TEXT_SECONDARY};")
            dcol.addWidget(dh)
            dtxt = QLabel(f"必需 {req_n} · 可选 {opt_n}")
            dtxt.setStyleSheet(f"font-size: 12px; color: {TEXT_PRIMARY}; font-weight: bold;")
            dcol.addWidget(dtxt)
            bl.addLayout(dcol)

            view_btn = QPushButton("查看前置")
            view_btn.setFixedHeight(30)
            view_btn.setCursor(QCursor(Qt.PointingHandCursor))
            view_btn.setStyleSheet(f"""
                QPushButton {{ background: {glass_btn_bg()}; color: {PRIMARY_COLOR}; border: 1px solid {PRIMARY_COLOR};
                    border-radius: 8px; padding: 0 12px; font-size: 11px; font-weight: 600; }}
                QPushButton:hover {{ background: {NAV_SELECTED}; }}
            """)
            view_btn.setEnabled(bool(deps))
            view_btn.clicked.connect(lambda: (setattr(self, "_current_deps", deps),
                                               setattr(self, "_current_deps_version", rec or {}),
                                               setattr(self, "_detail_project_title", project.get("title", "该资源")),
                                               self._show_dependency_dialog()))
            bl.addWidget(view_btn)
            layout.addWidget(bar)
        except Exception:
            pass

    def _recommend_detail_version(self, versions):
        """按当前 MC 版本 + 加载器偏好挑一个推荐版本（找不到则取第一条）。"""
        try:
            mcv = self.mc_version_combo.currentData() or ""
            loader = self.loader_combo.currentData() or ""
            best, best_score = (versions[0] if versions else None), -1
            for v in versions or []:
                score = 0
                if mcv and mcv in (v.get("game_versions") or []):
                    score += 10
                if loader and loader in (v.get("loaders") or []):
                    score += 6
                if score > best_score:
                    best, best_score = v, score
                if score >= 16:
                    break
            return best
        except Exception:
            return versions[0] if versions else None

    DETAIL_VER_PAGE = 40  # 从 60 降到 40：富文本列表首帧渲染更轻，滚动继续加载

    def _append_detail_versions(self):
        """详情页版本列表分页填充（每页 60 条）"""
        try:
            from PySide6.QtWidgets import QListWidgetItem
            all_v = getattr(self, "_detail_ver_all", [])
            start = getattr(self, "_detail_ver_shown", 0)
            end = min(start + self.DETAIL_VER_PAGE, len(all_v))
            if start >= end:
                return
            import html as _html
            lst = self.detail_ver_list
            lst.setUpdatesEnabled(False)
            for v in all_v[start:end]:
                gv = ", ".join(v.get("game_versions", [])[:5])
                ld = ", ".join(LOADER_NAMES.get(x, x) for x in v.get("loaders", [])[:4])
                vnum = v.get("version_number", "")
                date = (v.get("date_published", "") or "")[:10]
                # 富文本分区着色：暗黑/浅色主题下各字段都显式取色，层次清晰、不再糊成一片
                def _e(s):
                    return _html.escape(str(s or ""))
                rich = (
                    f'<span style="color:{TEXT_PRIMARY};font-weight:bold;">v{_e(vnum)}</span>'
                    f'  <span style="color:{TEXT_SECONDARY};">{_e(gv)}</span>'
                    f'  <span style="color:{PRIMARY_COLOR};">[{_e(ld)}]</span>'
                    f'  <span style="color:{TEXT_SECONDARY};">{_e(date)}</span>'
                )
                item = QListWidgetItem(rich)
                item.setData(Qt.UserRole, v)
                lst.addItem(item)
            lst.setUpdatesEnabled(True)
            self._detail_ver_shown = end
        except Exception:
            pass

    def _on_detail_ver_scroll(self, value):
        try:
            bar = self.detail_ver_list.verticalScrollBar()
            if value >= bar.maximum() - 40:
                if getattr(self, "_detail_ver_shown", 0) < len(getattr(self, "_detail_ver_all", [])):
                    self._append_detail_versions()
                    # 保持滚动条位置稳定，避免跳回顶部
                    bar.setValue(max(0, bar.maximum() - 200))
        except Exception:
            pass

    def _on_version_selected(self, row):
        if row < 0 or row >= len(self._detail_versions):
            return
        ver = self._detail_versions[row]
        self._current_detail_version = ver
        self.detail_dl_btn.setEnabled(True)
        self.detail_dl_btn.setText(f"下载 v{ver.get('version_number', '')}")

        # 渲染依赖
        self._render_dependencies(ver)

    def _render_dependencies(self, version):
        # 清空依赖容器
        while self.dep_layout.count():
            item = self.dep_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        deps = version.get("dependencies") or []
        req_deps = [d for d in deps if d.get("dependency_type") == "required"]
        opt_deps = [d for d in deps if d.get("dependency_type") == "optional"]
        all_dep_ids = [d.get("project_id") for d in deps if d.get("project_id")]

        if not all_dep_ids:
            self.dep_title.hide()
            return
        self.dep_title.show()

        # PCL2 风格：详情页内只放一条摘要 + “查看前置”按钮，点开用弹窗集中展示，
        # 避免详情页被一长串前置列表撑爆；弹窗内可逐个下载。
        self._current_deps = deps
        self._current_deps_version = version
        summary = QFrame()
        summary.setStyleSheet(f"""
            QFrame {{ background: {card_surface_bg()}; border: 1px solid {BORDER_COLOR}; border-radius: {RADIUS_MD}px; }}
        """)
        sr = QHBoxLayout(summary)
        sr.setContentsMargins(12, 10, 12, 10)
        sr.setSpacing(10)
        txt = QLabel(f"本版本声明了 {len(req_deps)} 个必需前置、{len(opt_deps)} 个可选前置")
        txt.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px;")
        sr.addWidget(txt, 1)
        view_btn = QPushButton("查看前置 →")
        view_btn.setFixedHeight(30)
        view_btn.setCursor(QCursor(Qt.PointingHandCursor))
        view_btn.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {PRIMARY_COLOR},stop:1 {PRIMARY_HOVER});
                color: white; border: none; border-radius: 8px; padding: 0 14px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        view_btn.clicked.connect(self._show_dependency_dialog)
        sr.addWidget(view_btn)
        self.dep_layout.addWidget(summary)

    def _show_dependency_dialog(self):
        """PCL2 风格：弹出前置资源清单弹窗。"""
        if getattr(self, "_closing", False):
            return
        deps = getattr(self, "_current_deps", [])
        ver = getattr(self, "_current_deps_version", {}) or {}
        ver_label = f"v{ver.get('version_number', '')}"
        project_title = getattr(self, "_detail_project_title", "该资源")
        dlg = DependencyDialog(project_title, ver_label, deps, self)
        dlg.download_requested.connect(self._download_dependency)
        self._dep_dialog = dlg  # 保活引用，避免被 GC
        dlg.show()

    def _make_dep_row(self, pid, dtype, title_text, icon_url=None):
        row = QFrame()
        row.setStyleSheet(f"""
            QFrame {{ background: {card_surface_bg()}; border-radius: {RADIUS_SM}px; border: 1px solid {BORDER_COLOR}; }}
        """)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(10, 6, 10, 6)
        rl.setSpacing(10)

        icon = QLabel()
        icon.setFixedSize(36, 36)
        icon.setStyleSheet(f"background: {card_surface_bg()}; border-radius: 4px;")
        icon.setAlignment(Qt.AlignCenter)
        icon.setText("?")
        if icon_url:
            tl = IconLoader(pid, icon_url)
            tl.loaded.connect(lambda p, data, lab=icon: self._on_icon_bytes(p, data, lab, 36))
            tl.finished.connect(lambda t=tl: self._clean_icon_thread(t))
            self._detail_icon_threads.append(tl)
            tl.start()
        rl.addWidget(icon)

        txt = QLabel(title_text)
        txt.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px; font-weight: bold;")
        rl.addWidget(txt, 1)

        color = "#2E7D32" if dtype == "required" else "#E65100"
        tag = QLabel(DEP_TYPE_NAMES.get(dtype, dtype))
        tag.setStyleSheet(f"""
            background: {color}15; color: {color}; border-radius: 3px;
            padding: 2px 6px; font-size: 10px;
        """)
        rl.addWidget(tag)

        dl_btn = QPushButton("下载")
        dl_btn.setFixedSize(56, 26)
        dl_btn.setCursor(QCursor(Qt.PointingHandCursor))
        dl_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PRIMARY_HOVER}, stop:1 {PRIMARY_COLOR}); color: white; border: 1px solid {glass_btn_border()};
                border-radius: 8px; font-size: 11px; font-weight: 600;
            }}
            QPushButton:hover {{ background: {PRIMARY_HOVER}; }}
        """)
        dl_btn.clicked.connect(lambda: self._download_dependency(pid, dtype))
        rl.addWidget(dl_btn)
        row._txt = txt
        return row

    def _on_dep_info(self, dep_id, info):
        if getattr(self, "_closing", False):
            return
        row = self._dep_placeholders.get(dep_id)
        if row and hasattr(row, "_txt"):
            row._txt.setText(info.get("title", dep_id))

    def _download_dependency(self, dep_id, dtype):
        # 直接下载前置项目的最新版本（匹配顶部 MC 版本 + 加载器偏好）
        self._on_download({"project_id": dep_id, "slug": dep_id})

    def _on_detail_download(self):
        ver = getattr(self, "_current_detail_version", None)
        if not ver:
            return
        self.detail_dl_btn.setEnabled(False)
        self.detail_dl_btn.setText("下载中...")
        files = ver.get("files", [])
        if not files:
            QMessageBox.warning(self, "提示", "该版本没有可下载文件")
            self.detail_dl_btn.setEnabled(True)
            self.detail_dl_btn.setText("下载所选版本")
            return
        primary = next((f for f in files if f.get("primary")), files[0])
        url = primary.get("url")
        filename = primary.get("filename", "download.jar")

        save_dir = self._get_download_dir()
        save_path = str(Path(save_dir) / filename)
        self.download_status_label.setText(f"下载中: {filename}")
        self.download_progress_bar.setValue(0)
        self._stop_thread("download_thread")
        # HMCL 风格下载弹窗：新增任务行并弹出，进度/结果按 task_id 回填
        ver_label = f"v{ver.get('version_number', '')} · {self._version_target_label()}"
        tid = self._dw_add_task(getattr(self, "_detail_project_title", filename), ver_label, save_dir)
        self.download_thread = DownloadThread(url, save_path)
        self.download_thread.progress.connect(lambda p, t, k=tid: self._on_download_progress(p, t, k))
        self.download_thread.finished.connect(lambda path, ok, msg, k=tid: self._on_download_finished(path, ok, msg, k))
        self.download_thread.start()

    def _back_to_list(self):
        # 返回列表，重新搜索
        self._do_search()

    def _get_download_dir(self):
        """根据当前选择的版本和资源类型，返回下载目录"""
        version = self.version_combo.currentData()  # "" 表示全局
        subdir = RESOURCE_DIRS.get(self.current_page, "mods")

        if version:
            # 版本隔离：versions/{version}/{subdir}
            return str(Path(self.minecraft_dir) / "versions" / version / subdir)
        else:
            # 全局：.minecraft/{subdir}
            return str(Path(self.minecraft_dir) / subdir)

    def _on_download(self, hit):
        project_id = hit.get("project_id") or hit.get("slug")
        if not project_id:
            QMessageBox.warning(self, "错误", "无法获取项目信息")
            return
        self._last_download_title = hit.get("title") or project_id

        mc_ver = self.mc_version_combo.currentData() or ""
        loader = self.loader_combo.currentData() or ""

        self.download_status_label.setText("获取下载链接...")
        self.download_progress_bar.setValue(0)
        self._stop_thread("resolve_thread")
        self.resolve_thread = DownloadResolveThread(project_id, mc_ver, loader, self.current_page)
        self.resolve_thread.resolved.connect(self._start_resolved_download)
        self.resolve_thread.failed.connect(self._on_resolve_failed)
        self.resolve_thread.start()

    def _start_resolved_download(self, download_url, filename):
        if getattr(self, "_closing", False):
            return
        save_dir = self._get_download_dir()
        save_path = str(Path(save_dir) / filename)

        self.download_status_label.setText(f"下载中: {filename}")
        self._stop_thread("download_thread")
        title = getattr(self, "_last_download_title", "") or filename
        tid = self._dw_add_task(title, self._version_target_label(), save_dir)
        self.download_thread = DownloadThread(download_url, save_path)
        self.download_thread.progress.connect(lambda p, t, k=tid: self._on_download_progress(p, t, k))
        self.download_thread.finished.connect(lambda path, ok, msg, k=tid: self._on_download_finished(path, ok, msg, k))
        self.download_thread.start()

    def _on_resolve_failed(self, message):
        if getattr(self, "_closing", False):
            return
        self.download_status_label.setText(f"✗ {message}")
        QMessageBox.warning(self, "下载准备失败", message)

    def _version_target_label(self):
        """当前资源安装目标的可读描述（版本隔离/全局）。"""
        try:
            v = self.version_combo.currentData()
            subdir = RESOURCE_DIRS.get(self.current_page, "mods")
            if v:
                return f"安装到 {v} · {subdir}"
            return f"安装到全局 · {subdir}"
        except Exception:
            return ""

    def _ensure_download_dialog(self):
        """延迟创建 HMCL 风格下载弹窗并保活。"""
        if self._download_dialog is None:
            try:
                self._download_dialog = ResourceDownloadDialog(self)
            except Exception:
                self._download_dialog = None
        return self._download_dialog

    def _dw_add_task(self, title, version_label, target_dir):
        dlg = self._ensure_download_dialog()
        tid = ""
        if dlg is not None:
            try:
                tid = dlg.add_task(title, version_label, target_dir)
                dlg.show()
                dlg.raise_()
            except Exception:
                tid = ""
        return tid or "default"

    def _on_download_progress(self, pct, text, task_id="default"):
        if getattr(self, "_closing", False):
            return
        if pct >= 0:
            self.download_progress_bar.setValue(pct)
        self.download_status_label.setText(f"下载中... {text}")
        if self._download_dialog is not None:
            try:
                self._download_dialog.set_progress(task_id, pct, f"下载中 {text}")
            except Exception:
                pass

    def _on_download_finished(self, path, success, message, task_id="default"):
        if getattr(self, "_closing", False):
            return
        if success:
            self.download_progress_bar.setValue(100)
            self.download_status_label.setText(f"✓ {message}: {Path(path).name}")
        else:
            self.download_status_label.setText(f"✗ {message}")
            QMessageBox.warning(self, "下载失败", message)
        if self._download_dialog is not None:
            try:
                self._download_dialog.finish_task(task_id, success, message, str(Path(path).parent) if success else "")
            except Exception:
                pass

    def _open_official_launcher(self):
        """打开官方 Minecraft 启动器（按平台查找；找不到则打开官网下载页）"""
        if IS_WIN:
            candidates = [
                Path(os.environ.get("APPDATA", "")) / ".minecraft" / "MinecraftLauncher.exe",
                Path("C:/Program Files (x86)/Minecraft Launcher/MinecraftLauncher.exe"),
                Path("C:/Program Files/Minecraft Launcher/MinecraftLauncher.exe"),
            ]
        elif IS_MAC:
            candidates = [Path("/Applications/Minecraft.app")]
        else:
            candidates = [Path("/usr/bin/minecraft-launcher"), Path("/usr/games/minecraft-launcher")]
        for c in candidates:
            if c.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(c)))
                return
        # Linux 再从 PATH 里找
        if not IS_WIN:
            for name in ("minecraft-launcher", "minecraft"):
                found = shutil.which(name)
                if found:
                    QDesktopServices.openUrl(QUrl(found))
                    return
        QDesktopServices.openUrl(QUrl("https://www.minecraft.net/download"))
        QMessageBox.information(self, "提示", "未检测到官方启动器，已打开下载页面")


def _setup_error_log():
    """全局异常兜底：任何未捕获异常写入日志文件，避免打包后静默闪退"""
    import traceback
    import threading
    log_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
    log_path = log_dir / "PCL下载器_error.log"
    log_lock = threading.Lock()
    max_log_bytes = 2 * 1024 * 1024  # 单文件 2MB，超出轮转，保留 2 份历史

    def rotate_if_needed():
        try:
            if not log_path.exists() or log_path.stat().st_size < max_log_bytes:
                return
            # .2 覆盖删除，.1 顺延为 .2，当前文件改名为 .1
            for i in (2, 1):
                old = log_path.with_name(log_path.name + f".{i}")
                if old.exists():
                    old.unlink()
            first = log_path.with_name(log_path.name + ".1")
            if first.exists():
                first.unlink()
            log_path.rename(first)
        except Exception:
            pass

    benign_counts = {}

    def hook(exc_type, exc_value, exc_tb):
        try:
            msg = str(exc_value or "")
            # 已知 Qt 竞态（切页后访问已销毁控件）属于良性异常：它不影响功能，
            # 但高频信号下每次都写盘会拖慢 GUI、拉高 CPU。这里按类型限流记录：
            # 同类只写前 3 次 + 每 200 次汇总一次，避免日志刷屏。
            benign = ("Internal C++ object" in msg and "already deleted" in msg)
            with log_lock:
                if benign:
                    key = "qt_deleted"
                    benign_counts[key] = benign_counts.get(key, 0) + 1
                    cnt = benign_counts[key]
                    if cnt > 3 and cnt % 200 != 0:
                        return
                    if cnt == 4:
                        _note = f"[同类 Qt 销毁竞态已抑制，累计 {cnt} 次；后续每 200 次记录一次]\n"
                    else:
                        _note = ""
                else:
                    _note = ""
                rotate_if_needed()
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write("=" * 60 + "\n")
                    if _note:
                        f.write(_note)
                    f.write("".join(traceback.format_exception(exc_type, exc_value, exc_tb)) + "\n")
        except Exception:
            pass

    sys.excepthook = hook
    # Qt slot 中的异常也会走到 excepthook
    try:
        from PySide6.QtCore import qInstallMessageHandler
    except Exception:
        pass


def _pick_font_family(candidates):
    """从候选字体名中挑第一个系统已安装的，避免 Qt 回退到难看的默认字体。"""
    try:
        from PySide6.QtGui import QFontDatabase
        installed = set(QFontDatabase.families())
        for name in candidates:
            if name in installed:
                return name
    except Exception:
        pass
    return candidates[-1] if candidates else ""


def main():
    _setup_error_log()
    load_config()
    apply_theme()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    # 全局字体：优先几何风格中文字体，依次回退，最后兜底系统无衬线
    family = _pick_font_family([
        "HarmonyOS Sans SC", "MiSans", "Microsoft YaHei UI",
        "Microsoft YaHei", "PingFang SC", "Segoe UI",
    ])
    font = QFont(family, 10)
    try:
        font.setHintingPreference(QFont.PreferFullHinting)
        font.setStyleStrategy(QFont.PreferAntialias)
    except Exception:
        pass
    app.setFont(font)

    # 全局样式：提示弹窗卡片 + 全站基础控件统一材质/圆角/状态
    app.setStyleSheet(MSG_BOX_QSS + "\n" + build_global_qss())

    # 全局窗口图标：优先 ICO，缺失或 Qt 无法解析时回退 256 PNG
    app_icon, _ = _app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    window = PCLDownloader()
    window.show()
    exit_code = app.exec()
    # 事件循环退出后直接进程级退出；窗口关闭流程已在 closeEvent 中完成，
    # 避免后台 QThread/daemon 线程和连接池在 Python/Qt 析构阶段被强制回收。
    os._exit(int(exit_code) if exit_code else 0)


if __name__ == "__main__":
    main()
