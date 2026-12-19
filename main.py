"""
每日一言
Class Widgets 2 每日一言插件：支持「中文一言 / 英文一言 / 诗词」三种来源轮播，
并可开启桌面一言模式（右上角常驻，可编辑位置/大小/颜色/背景）。

- 组件设置页：来源开关、轮播方式（每节课后 / 自定义间隔）、字体大小与同步主程序字体、
  滚动方式（不滚动 / 纵向 / 横向从右到左）、自定义组件框大小。
- 插件设置页：桌面一言模式（展示类型、字体颜色、背景透明度、编辑窗口）。
- 桌面一言编辑窗口：拖动移动 + 八向缩放手柄 + 屏幕吸附 + Esc 取消 / Enter 保存；
  编辑期间窗口临时置顶，避免被其它窗口挡住看不到。
- 实验性液态玻璃背景（默认关闭）：抓取窗口背后的真实桌面（GDI 抓屏 + 窗口排除截屏），
  用 GLSL 做圆角透镜折射 / 边缘色散 / 镜面高光，参考 CW2「液态玻璃」主题与深清 App 的实现。
"""

from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from ClassWidgets.SDK import CW2Plugin, PluginAPI
from PySide6.QtCore import (
    Property, QThread, QTimer, QUrl, Qt, Signal, Slot, QPoint, QMutex, QMutexLocker,
)
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtQuick import QQuickView, QQuickImageProvider

# ── 液态玻璃：Windows GDI 抓屏（只抓窗口背后的桌面，不含本窗口自身）─────────
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0

try:
    import ctypes
    import ctypes.wintypes as _win_t

    _user32 = ctypes.windll.user32
    _gdi32 = ctypes.windll.gdi32
    _user32.SetWindowDisplayAffinity.argtypes = [_win_t.HWND, _win_t.DWORD]
    _user32.SetWindowDisplayAffinity.restype = _win_t.BOOL
    _user32.GetDC.argtypes = [_win_t.HWND]
    _user32.GetDC.restype = _win_t.HDC
    _user32.ReleaseDC.argtypes = [_win_t.HWND, _win_t.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int
    _gdi32.CreateCompatibleDC.argtypes = [_win_t.HDC]
    _gdi32.CreateCompatibleDC.restype = _win_t.HDC
    _gdi32.DeleteDC.argtypes = [_win_t.HDC]
    _gdi32.DeleteDC.restype = _win_t.BOOL
    _gdi32.CreateDIBSection.argtypes = [
        _win_t.HDC, ctypes.c_void_p, _win_t.UINT, ctypes.POINTER(ctypes.c_void_p),
        _win_t.HANDLE, _win_t.DWORD,
    ]
    _gdi32.CreateDIBSection.restype = _win_t.HBITMAP
    _gdi32.SelectObject.argtypes = [_win_t.HDC, ctypes.c_void_p]
    _gdi32.SelectObject.restype = ctypes.c_void_p
    _gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    _gdi32.DeleteObject.restype = _win_t.BOOL
    _gdi32.StretchBlt.argtypes = [
        _win_t.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        _win_t.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        _win_t.DWORD,
    ]
    _gdi32.StretchBlt.restype = _win_t.BOOL
    # 窗口层级（置底/置顶）：Qt 的 StaysOnBottom 在 Windows 上只做一次 HWND_BOTTOM，
    # 窗口被激活/重新显示后可能漂回普通层级；这里用 Win32 强制 Z 序兜底。
    _user32.SetWindowPos.argtypes = [
        _win_t.HWND, _win_t.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, _win_t.UINT,
    ]
    _user32.SetWindowPos.restype = _win_t.BOOL
    _HWND_TOPMOST = _win_t.HWND(-1)
    _HWND_NOTOPMOST = _win_t.HWND(-2)
    _HWND_BOTTOM = _win_t.HWND(1)
    _SWP_NOSIZE = 0x0001
    _SWP_NOMOVE = 0x0002
    _SWP_NOACTIVATE = 0x0010
    _GDI_OK = True
except Exception:
    ctypes = None
    _win_t = None
    _user32 = None
    _gdi32 = None
    _GDI_OK = False


if _GDI_OK:
    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", _win_t.DWORD), ("biWidth", _win_t.LONG), ("biHeight", _win_t.LONG),
            ("biPlanes", _win_t.WORD), ("biBitCount", _win_t.WORD),
            ("biCompression", _win_t.DWORD), ("biSizeImage", _win_t.DWORD),
            ("biXPelsPerMeter", _win_t.LONG), ("biYPelsPerMeter", _win_t.LONG),
            ("biClrUsed", _win_t.DWORD), ("biClrImportant", _win_t.DWORD),
        ]

    class _BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", _win_t.DWORD * 3)]

    class _GlassCapturer:
        """复用 GDI DC/DIB，12 fps 左右的抓屏开销很小。"""

        def __init__(self):
            self._src_dc = None
            self._mem_dc = None
            self._bitmap = None
            self._bits = ctypes.c_void_p()
            self._size = (0, 0)

        def _ensure(self, dw, dh):
            if self._size == (dw, dh) and self._bitmap:
                return True
            self._release()
            self._src_dc = _user32.GetDC(None)
            if not self._src_dc:
                return False
            self._mem_dc = _gdi32.CreateCompatibleDC(self._src_dc)
            bmi = _BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = dw
            bmi.bmiHeader.biHeight = -dh
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0
            self._bits = ctypes.c_void_p()
            self._bitmap = _gdi32.CreateDIBSection(
                self._mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS,
                ctypes.byref(self._bits), None, 0)
            if not self._bitmap:
                self._release()
                return False
            _gdi32.SelectObject(self._mem_dc, self._bitmap)
            self._size = (dw, dh)
            return True

        def capture(self, x, y, w, h, scale):
            if w <= 0 or h <= 0:
                return None
            dw = max(1, int(round(w * scale)))
            dh = max(1, int(round(h * scale)))
            try:
                if not self._ensure(dw, dh):
                    return None
                ok = _gdi32.StretchBlt(self._mem_dc, 0, 0, dw, dh, self._src_dc,
                                       int(x), int(y), int(w), int(h), SRCCOPY)
                if not ok:
                    return None
                addr = ctypes.cast(self._bits, ctypes.POINTER(ctypes.c_ubyte))
                raw = ctypes.string_at(addr, dw * dh * 4)
                return QImage(raw, dw, dh, dw * 4, QImage.Format_ARGB32).copy()
            except Exception:
                return None

        def _release(self):
            try:
                if self._bitmap and _gdi32:
                    _gdi32.DeleteObject(self._bitmap)
                if self._mem_dc and _gdi32:
                    _gdi32.DeleteDC(self._mem_dc)
                if self._src_dc and _user32:
                    _user32.ReleaseDC(None, self._src_dc)
            except Exception:
                pass
            self._bitmap = None
            self._mem_dc = None
            self._src_dc = None
            self._size = (0, 0)

        def release(self):
            self._release()
else:
    class _GlassCapturer:
        """非 Windows（或 GDI 不可用）：抓屏永远失败，液态玻璃自动回退。"""

        def capture(self, *args, **kwargs):
            return None

        def release(self):
            pass


class _BackdropProvider(QQuickImageProvider):
    """把最新一帧「窗口背后的桌面」交给 QML 的 image://dailyquote/backdrop。"""

    def __init__(self):
        super().__init__(QQuickImageProvider.Image)
        self._image = QImage()
        self._lock = QMutex()

    def update(self, image):
        with QMutexLocker(self._lock):
            self._image = image

    def requestImage(self, image_id, size, requested_size):  # noqa: N802
        with QMutexLocker(self._lock):
            image = self._image
        if image.isNull():
            image = QImage(2, 2, QImage.Format_ARGB32)
            image.fill(0)
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        return image

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/91.0.4472.124 Safari/537.36"
    )
}

# 来源 id -> (显示名, 接口)
SOURCES = {
    "cn": ("中文一言", "https://api.codelife.cc/yiyan/info?lang=cn"),
    "en": ("英文一言", "https://apiv3.shanbay.com/weapps/dailyquote/quote/"),
    "poem": ("诗词", "https://v1.jinrishici.com/all.json"),
}

_PLUGIN_DIR = Path(__file__).resolve().parent


def _data_dir() -> Path:
    """插件用户数据目录：<主程序根>/configs/plugins/<插件ID>。

    不能写进插件自己的目录：覆盖更新会把 plugins/<插件ID>/ 整个替换掉，
    桌面一言/轮播的配置会跟着消失。configs/ 归主程序管，更新插件不会动它。
    """
    try:
        d = Path(__file__).resolve().parent.parent.parent / "configs" / "plugins" / "com.daily.quote"
        d.mkdir(parents=True, exist_ok=True)
        return d
    except Exception:
        return Path(__file__).resolve().parent


def _data_file(name: str) -> Path:
    """数据文件路径；顺带把旧版写在插件目录里的同名文件迁移一次。"""
    old = Path(__file__).resolve().parent / name
    new = _data_dir() / name
    try:
        if old.exists() and not new.exists():
            new.parent.mkdir(parents=True, exist_ok=True)
            new.write_bytes(old.read_bytes())
    except Exception:
        pass
    return new


_DESK_CFG = _data_file(".desktop.json")
_ROT_CFG = _data_file(".rotation.json")


def _extract(sid, body):
    """把不同来源的响应统一成 {content, author, translation}。"""
    if sid == "poem":
        return {
            "content": body.get("content", "") or "",
            "author": body.get("author") or body.get("origin") or "佚名",
            "translation": "",
        }
    if sid == "en":
        # 扇贝每日一句：英文短句 + 中文翻译 + 作者
        return {
            "content": body.get("content", "") or "",
            "author": body.get("author", "") or "",
            "translation": body.get("translation", "") or "",
        }
    data = body.get("data") or {}
    return {
        "content": data.get("content", "") or "",
        "author": data.get("author", "") or "",
        "translation": "",
    }


class SourceFetchThread(QThread):
    """后台抓取单个来源（最多重试 2 次）。"""

    done = Signal(str, dict)   # sid, {content, author}
    failed = Signal(str)       # sid

    def __init__(self, sid, url, parent=None):
        super().__init__(parent)
        self.sid = sid
        self.url = url
        self.max_retries = 2

    def run(self):
        for _ in range(self.max_retries):
            try:
                req = urllib.request.Request(self.url, headers=HEADERS)
                with urllib.request.urlopen(req, timeout=15) as response:
                    body = json.loads(response.read().decode("utf-8"))
                data = _extract(self.sid, body)
                if data.get("content"):
                    self.done.emit(self.sid, data)
                    return
            except Exception as e:
                print(f"[daily.quote] {self.sid} 请求失败: {e}")
            self.msleep(1500)
        self.failed.emit(self.sid)


class Plugin(CW2Plugin):
    """每日一言小组件 + 桌面一言。"""

    dailyQuoteChanged = Signal()   # 当前来源内容变化
    desktopChanged = Signal()      # 桌面一言配置变化
    glassChanged = Signal()        # 液态玻璃帧/状态更新（避免每帧重算文本绑定）

    # 桌面一言编辑模式的外扩像素（窗口变大，给 HUD / 手柄留位置）
    EDIT_PAD_TOP = 64
    EDIT_PAD_SIDE = 20
    EDIT_PAD_BOTTOM = 20
    # 液态玻璃：纹理在卡片四周多抓一圈，边缘折射才能采到「卡片外」的内容
    GLASS_PAD = 26
    GLASS_CAPTURE_SCALE = 1.0
    GLASS_FPS = 12

    def __init__(self, api: PluginAPI):
        super().__init__(api)
        self._src = {sid: {"content": "", "author": "", "translation": "", "status": "idle"} for sid in SOURCES}
        self._active = "cn"
        self._enabled = ["cn"]
        self._mode = "lesson"        # lesson / interval
        self._interval = 300000      # 自定义切换间隔（毫秒）
        self._threads = {}
        self._last_update_date = None
        self._rotate_pending = False   # 轮播待切换：等组件播完本条再切
        self._main_font = ""           # 主程序字体（由组件回传），供桌面一言同步

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self.refresh)

        self._rotate_timer = QTimer(self)
        self._rotate_timer.timeout.connect(self._rotate)

        self._daily_timer = QTimer(self)
        self._daily_timer.setSingleShot(True)
        self._daily_timer.timeout.connect(self.daily_update)
        self._setup_daily_timer()

        # 桌面一言窗口
        self._desk_view = None
        self._desk_on = False
        self._desk_pos = None
        self._desk_cfg = {
            "sources": ["cn"], "fontSize": 20, "fontFamily": "",
            "textColor": "#ffffff", "bgEnabled": False, "bgOpacity": 0.5,
            "w": 380, "h": 160, "edit": False, "showAuthor": True,
            "layer": "bottom",   # top / bottom / normal：桌面一言窗口层级（默认贴桌面）
            # 实验性液态玻璃背景（默认关闭）
            "glassEnabled": False, "glassDepth": 0.9,
            "glassFrost": 0.12, "glassTint": 0.14,
        }
        # 进入编辑前的位置/尺寸快照：取消编辑时原样还原
        self._desk_edit_baseline = None
        # 液态玻璃：抓屏状态（provider 由 QQuickView 引擎持有）
        self._glass_provider = None
        self._glass_capturer = _GlassCapturer()
        self._glass_timer = QTimer(self)
        self._glass_timer.setInterval(max(1, int(1000 / self.GLASS_FPS)))
        self._glass_timer.timeout.connect(self._glass_tick)
        self._glass_revision = 0
        self._glass_ready = False
        self._glass_tex = (0, 0, 0, 0)
        self._glass_hwnd = 0
        self._glass_affinity = False
        self._glass_last_sig = None
        self._glass_warned = False
        # 窗口层级兜底：激活/系统重排把置底窗口顶起来时，定时压回去
        self._layer_timer = QTimer(self)
        self._layer_timer.setInterval(1000)
        self._layer_timer.timeout.connect(self._enforce_layer)
        self._load_desktop_cfg()
        self._load_rotation_cfg()

        try:
            self.api.runtime.statusChanged.connect(self._on_status_changed)
        except Exception:
            pass
        try:
            self.api.theme.changed.connect(self._on_theme_changed)
        except Exception:
            pass

        self.refresh()

    # ── QML 可读属性（当前来源）──────────────────────────────
    def _get_content(self):
        return self._src[self._active]["content"]

    def _get_author(self):
        return self._src[self._active]["author"]

    def _get_translation(self):
        return self._src[self._active].get("translation", "")

    def _get_status(self):
        return self._src[self._active]["status"]

    def _get_active(self):
        return self._active

    dailyQuoteContent = Property(str, _get_content, notify=dailyQuoteChanged)
    dailyQuoteAuthor = Property(str, _get_author, notify=dailyQuoteChanged)
    dailyQuoteTranslation = Property(str, _get_translation, notify=dailyQuoteChanged)
    dailyQuoteStatus = Property(str, _get_status, notify=dailyQuoteChanged)
    dailyQuoteSource = Property(str, _get_active, notify=dailyQuoteChanged)

    # ── 桌面一言属性（供桌面窗口 QML 绑定）────────────────────
    deskQuotesJson = Property(str, lambda s: s._desk_quotes_json(), notify=desktopChanged)
    deskFontSize = Property(int, lambda s: int(s._desk_cfg.get("fontSize", 20)), notify=desktopChanged)
    deskFontFamily = Property(str, lambda s: s._desk_cfg.get("fontFamily", ""), notify=desktopChanged)
    deskTextColor = Property(str, lambda s: s._desk_cfg.get("textColor", "#ffffff"), notify=desktopChanged)
    deskBgEnabled = Property(bool, lambda s: bool(s._desk_cfg.get("bgEnabled", False)), notify=desktopChanged)
    deskBgOpacity = Property(float, lambda s: float(s._desk_cfg.get("bgOpacity", 0.5)), notify=desktopChanged)
    deskEdit = Property(bool, lambda s: bool(s._desk_cfg.get("edit", False)), notify=desktopChanged)
    deskShowAuthor = Property(bool, lambda s: bool(s._desk_cfg.get("showAuthor", True)), notify=desktopChanged)
    deskWidth = Property(int, lambda s: int(s._desk_cfg.get("w", 380)), notify=desktopChanged)
    deskHeight = Property(int, lambda s: int(s._desk_cfg.get("h", 160)), notify=desktopChanged)
    # 主程序「字体」设置项（桌面一言直接同步它）
    mainFontFamily = Property(str, lambda s: s._get_main_font(), notify=desktopChanged)

    # ── 桌面一言：编辑窗口几何（QML 用这些做布局）──────────────
    deskEditPadTop = Property(
        int, lambda s: s.EDIT_PAD_TOP if s._desk_cfg.get("edit") else 0, notify=desktopChanged)
    deskEditPadSide = Property(
        int, lambda s: s.EDIT_PAD_SIDE if s._desk_cfg.get("edit") else 0, notify=desktopChanged)
    deskEditPadBottom = Property(
        int, lambda s: s.EDIT_PAD_BOTTOM if s._desk_cfg.get("edit") else 0, notify=desktopChanged)
    deskW = Property(int, lambda s: int(s._desk_cfg.get("w", 380)), notify=desktopChanged)
    deskH = Property(int, lambda s: int(s._desk_cfg.get("h", 160)), notify=desktopChanged)
    deskWidgetX = Property(int, lambda s: int(s._desk_pos[0]) if s._desk_pos else 0, notify=desktopChanged)
    deskWidgetY = Property(int, lambda s: int(s._desk_pos[1]) if s._desk_pos else 0, notify=desktopChanged)
    deskScreenX = Property(int, lambda s: s._screen_geo()[0], notify=desktopChanged)
    deskScreenY = Property(int, lambda s: s._screen_geo()[1], notify=desktopChanged)
    deskScreenW = Property(int, lambda s: s._screen_geo()[2], notify=desktopChanged)
    deskScreenH = Property(int, lambda s: s._screen_geo()[3], notify=desktopChanged)
    # 主程序当前主题的强调色（跟随主题，不写死）
    deskAccentColor = Property(str, lambda s: s._theme_accent(), notify=desktopChanged)

    # ── 实验性液态玻璃背景 ──────────────────────────────────
    deskGlassEnabled = Property(
        bool, lambda s: bool(s._desk_cfg.get("glassEnabled", False)), notify=glassChanged)
    deskGlassDepth = Property(
        float, lambda s: float(s._desk_cfg.get("glassDepth", 0.9)), notify=glassChanged)
    deskGlassFrost = Property(
        float, lambda s: float(s._desk_cfg.get("glassFrost", 0.12)), notify=glassChanged)
    deskGlassTint = Property(
        float, lambda s: float(s._desk_cfg.get("glassTint", 0.14)), notify=glassChanged)
    deskGlassTintColor = Property(str, lambda s: s._glass_tint_color(), notify=glassChanged)
    deskGlassRevision = Property(int, lambda s: s._glass_revision, notify=glassChanged)
    deskGlassReady = Property(bool, lambda s: s._glass_ready, notify=glassChanged)
    deskGlassTexX = Property(int, lambda s: int(s._glass_tex[0]), notify=glassChanged)
    deskGlassTexY = Property(int, lambda s: int(s._glass_tex[1]), notify=glassChanged)
    deskGlassTexW = Property(int, lambda s: int(s._glass_tex[2]), notify=glassChanged)
    deskGlassTexH = Property(int, lambda s: int(s._glass_tex[3]), notify=glassChanged)

    # ── 定时器 ──────────────────────────────────────────────
    def _setup_daily_timer(self):
        now = datetime.now()
        nxt = now.replace(hour=1, minute=0, second=0, microsecond=0)
        if now >= nxt:
            nxt += timedelta(days=1)
        self._daily_timer.start(int((nxt - now).total_seconds() * 1000))

    def daily_update(self):
        if self._last_update_date != datetime.now().date():
            self.refresh()
        self._setup_daily_timer()

    # ── 抓取 ────────────────────────────────────────────────
    def _needed_sources(self):
        """需要抓取的来源 = 组件轮播来源 ∪ 桌面一言来源。

        两者各自独立选择来源。如果只抓 self._enabled，桌面一言勾选的
        英文/诗词就永远没有内容，_desk_quotes_json 会把空内容过滤掉，
        结果桌面只剩中文一言。
        """
        need = set(self._enabled)
        if self._desk_on:
            need |= set(self._desk_cfg.get("sources") or ["cn"])
        return [sid for sid in SOURCES if sid in need]

    @Slot()
    def refresh(self):
        for sid in self._needed_sources():
            self._fetch(sid)

    def _fetch_missing(self):
        """只为还没有内容的来源发起抓取（桌面新增来源时用，避免重复请求）。"""
        for sid in self._needed_sources():
            if not self._src[sid].get("content"):
                self._fetch(sid)

    def _fetch(self, sid):
        t = self._threads.get(sid)
        if t and t.isRunning():
            return
        if not self._src[sid]["content"]:
            self._src[sid]["status"] = "loading"
        if sid == self._active:
            self.dailyQuoteChanged.emit()
        self._retry_timer.stop()
        thread = SourceFetchThread(sid, SOURCES[sid][1], self)
        thread.done.connect(self._on_success)
        thread.failed.connect(self._on_failure)
        thread.finished.connect(lambda s=sid: self._cleanup_thread(s))
        self._threads[sid] = thread
        thread.start()

    def _cleanup_thread(self, sid):
        t = self._threads.pop(sid, None)
        if t:
            t.deleteLater()

    def _on_success(self, sid, data):
        self._src[sid]["content"] = data.get("content", "")
        self._src[sid]["author"] = data.get("author", "")
        self._src[sid]["translation"] = data.get("translation", "")
        self._src[sid]["status"] = "ok"
        self._last_update_date = datetime.now().date()
        if sid == self._active:
            self.dailyQuoteChanged.emit()
        self.desktopChanged.emit()
        print(f"[daily.quote] {sid} 更新成功: {self._src[sid]['author']}")

    def _on_failure(self, sid):
        if not self._src[sid]["content"]:
            self._src[sid]["status"] = "error"
        if sid == self._active:
            self.dailyQuoteChanged.emit()
        print(f"[daily.quote] {sid} 抓取失败，5 分钟后重试")
        self._retry_timer.start(5 * 60 * 1000)

    # ── 来源轮播 ────────────────────────────────────────────
    @Slot(result="QVariantList")
    def enabledSources(self):
        """当前启用的来源列表（供 QML 比较，避免重复同步）。"""
        return list(self._enabled)

    @Slot(list, str, int)
    def setRotationConfig(self, enabled, mode, interval):
        en = [s for s in (enabled or []) if s in SOURCES]
        self._enabled = en or ["cn"]
        self._mode = mode if mode in ("interval", "lesson") else "lesson"
        self._interval = max(3000, int(interval or 300000))
        if self._active not in self._enabled:
            self._active = self._enabled[0]
            self.dailyQuoteChanged.emit()
        self._update_rotate_timer()
        self._save_rotation_cfg()
        self.refresh()

    def _set_active(self, sid):
        if sid == self._active:
            return
        self._active = sid
        self.dailyQuoteChanged.emit()

    @Slot(str)
    def setActiveSource(self, sid):
        """设置页打开某来源时立即切换到它展示，不等待轮播时机。

        用户「打开英文/诗词」后立刻看到它（抓取中→内容），而不是等下一节课。
        容错：即使此刻轮播配置还没同步到该来源，也把它纳入启用列表并切换，
        避免"勾选了却始终显示中文"。
        """
        if sid not in SOURCES:
            return
        if sid not in self._enabled:
            self._enabled.append(sid)
            self._update_rotate_timer()
        if sid != self._active:
            self._set_active(sid)
        self._fetch(sid)
        print(f"[daily.quote] 切换到来源: {SOURCES[sid][0]}")

    def _rotate(self):
        """轮播定时到点：只标记待切换，等组件报告「本条播放完毕」再真正切换。"""
        if len(self._enabled) <= 1:
            return
        self._rotate_pending = True

    @Slot()
    def onQuotePlaybackFinished(self):
        """QML 每播完一条（滚完一轮 / 静止展示一段）调用一次。

        有轮播待切换时在此刻切换，保证「当前一言播放完毕后」才切下一条。
        """
        if not self._rotate_pending:
            return
        self._rotate_pending = False
        if len(self._enabled) <= 1:
            return
        i = self._enabled.index(self._active) if self._active in self._enabled else -1
        nxt = self._enabled[(i + 1) % len(self._enabled)]
        self._set_active(nxt)
        self._fetch(nxt)          # 切换时刷新，展示新的句子
        self.desktopChanged.emit()

    def _update_rotate_timer(self):
        if self._mode == "interval" and len(self._enabled) > 1:
            self._rotate_timer.start(self._interval)
        else:
            self._rotate_timer.stop()

    def _on_status_changed(self, *args):
        """下课/放学边界切换来源（轮播方式 = 每节课后）。"""
        try:
            status = args[0] if args else None
            if self._mode == "lesson" and status in ("break", "free", "activity"):
                self._rotate()
        except Exception:
            pass

    # ── 桌面一言 ────────────────────────────────────────────
    def _desk_quotes_json(self):
        out = []
        for sid in self._desk_cfg.get("sources", []):
            st = self._src.get(sid)
            if st and st.get("content"):
                out.append({"source": SOURCES[sid][0], "content": st["content"],
                            "author": st["author"], "translation": st.get("translation", "")})
        return json.dumps(out, ensure_ascii=False)

    def _load_desktop_cfg(self):
        try:
            if _DESK_CFG.is_file():
                cfg = json.loads(_DESK_CFG.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    self._desk_on = bool(cfg.get("enabled", False))
                    for k, v in (cfg.get("config") or {}).items():
                        self._desk_cfg[k] = v
                    pos = cfg.get("pos")
                    if isinstance(pos, list) and len(pos) == 2:
                        self._desk_pos = [int(pos[0]), int(pos[1])]
        except Exception as e:
            print(f"[daily.quote] 读取桌面配置失败: {e}")
        # 编辑是临时状态：上次退出时若停在编辑态，启动后一律回到普通显示
        self._desk_cfg["edit"] = False

    def _save_desktop_cfg(self):
        try:
            _DESK_CFG.write_text(json.dumps({
                "enabled": self._desk_on,
                "config": self._desk_cfg,
                "pos": self._desk_pos,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"[daily.quote] 保存桌面配置失败: {e}")

    def _load_rotation_cfg(self):
        """启动时读回用户保存的轮播来源，避免「设置英文却播中文」。"""
        try:
            if _ROT_CFG.is_file():
                cfg = json.loads(_ROT_CFG.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    en = [s for s in (cfg.get("sources") or []) if s in SOURCES]
                    if en:
                        self._enabled = en
                        if self._active not in en:
                            self._active = en[0]
                    if cfg.get("mode") in ("lesson", "interval"):
                        self._mode = cfg["mode"]
                    self._interval = max(3000, int(cfg.get("interval") or 300000))
        except Exception as e:
            print(f"[daily.quote] 读取轮播配置失败: {e}")

    def _save_rotation_cfg(self):
        try:
            _ROT_CFG.write_text(json.dumps({
                "sources": self._enabled,
                "mode": self._mode,
                "interval": self._interval,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"[daily.quote] 保存轮播配置失败: {e}")

    @Slot(bool)
    def setDesktopEnabled(self, on):
        self._desk_on = bool(on)
        self._desk_cfg["edit"] = False
        self._desk_edit_baseline = None
        self._save_desktop_cfg()
        self._fetch_missing()      # 桌面来源可能还没被抓取过
        self._sync_desktop()
        if not self._desk_on:
            self._update_glass()
        self.desktopChanged.emit()

    @Slot(str)
    def setDesktopConfigJson(self, js):
        try:
            cfg = json.loads(js or "{}")
            if isinstance(cfg, dict):
                self._desk_cfg.update(cfg)
        except Exception as e:
            print(f"[daily.quote] 桌面配置解析失败: {e}")
        self._save_desktop_cfg()
        self._fetch_missing()      # 新勾选的来源需要立刻抓取
        self._sync_desktop()
        self.desktopChanged.emit()

    # ── 编辑窗口 ────────────────────────────────────────────
    @Slot(bool)
    def setDesktopEditMode(self, on):
        """旧入口（早期设置页用）：进入/退出编辑模式。"""
        if on:
            self.beginDesktopEdit()
        else:
            self.cancelDesktopEdit()

    @Slot()
    def beginDesktopEdit(self):
        """进入桌面编辑：窗口按 EDIT_PAD_* 外扩，并临时置顶到所有窗口之上。

        桌面一言平时是「贴桌面」层级，设置窗口打开时会把它完全挡住——
        这里临时置顶，用户才能看到并拖动/缩放它，退出编辑后再恢复原层级。
        """
        if not self._desk_on:
            return
        if self._desk_edit_baseline is None:
            self._desk_edit_baseline = {
                "pos": list(self._desk_pos) if self._desk_pos else None,
                "w": int(self._desk_cfg.get("w", 380)),
                "h": int(self._desk_cfg.get("h", 160)),
                "layer": self._desk_cfg.get("layer", "bottom"),
            }
        self._desk_cfg["edit"] = True
        self._sync_desktop()
        view = self._desk_view
        if view is not None:
            try:
                view.raise_()
                view.requestActivate()
            except Exception:
                pass
        self.desktopChanged.emit()

    @Slot()
    def cancelDesktopEdit(self):
        """取消编辑：位置/尺寸/层级恢复到进入编辑前。"""
        base = self._desk_edit_baseline or {}
        self._desk_cfg["edit"] = False
        self._desk_edit_baseline = None
        if base:
            if base.get("pos") is not None:
                self._desk_pos = list(base["pos"])
            self._desk_cfg["w"] = int(base.get("w", 380))
            self._desk_cfg["h"] = int(base.get("h", 160))
            self._desk_cfg["layer"] = base.get("layer", self._desk_cfg.get("layer", "bottom"))
        if self._desk_on:
            self._sync_desktop()
        self.desktopChanged.emit()

    @Slot()
    def confirmDesktopEdit(self):
        self._desk_cfg["edit"] = False
        self._desk_edit_baseline = None
        self._save_desktop_cfg()
        self._sync_desktop()
        self.desktopChanged.emit()

    @Slot(int, int, int, int)
    def previewDesktopRect(self, x, y, w, h):
        """拖动/缩放过程中逐帧调用：只移动窗口，不落盘（松手时 commit）。"""
        x, y, w, h = self._clamp_rect(x, y, w, h)
        self._desk_pos = [x, y]
        self._desk_cfg["w"] = w
        self._desk_cfg["h"] = h
        self._apply_view_geometry()
        self.desktopChanged.emit()

    @Slot()
    def commitDesktopRect(self):
        self._save_desktop_cfg()
        self.desktopChanged.emit()

    @Slot(int, int)
    def nudgeDesktop(self, dx, dy):
        """键盘微调：方向键 1px，Shift+方向键 10px。"""
        w = int(self._desk_cfg.get("w", 380))
        h = int(self._desk_cfg.get("h", 160))
        self._ensure_default_pos()
        self.previewDesktopRect(int(self._desk_pos[0]) + int(dx),
                                int(self._desk_pos[1]) + int(dy), w, h)
        self.commitDesktopRect()

    @Slot()
    def resetDesktopDefaults(self):
        """位置/尺寸恢复默认（编辑中保持编辑状态）。"""
        self._desk_pos = None
        self._desk_cfg["w"] = 380
        self._desk_cfg["h"] = 160
        self._ensure_default_pos()
        self._apply_view_geometry()
        self._save_desktop_cfg()
        self.desktopChanged.emit()

    @Slot(int, int)
    def moveDesktopBy(self, dx, dy):
        if self._desk_view is None or not self._desk_cfg.get("edit"):
            return
        w = int(self._desk_cfg.get("w", 380))
        h = int(self._desk_cfg.get("h", 160))
        self._ensure_default_pos()
        self.previewDesktopRect(int(self._desk_pos[0]) + int(dx),
                                int(self._desk_pos[1]) + int(dy), w, h)

    @Slot()
    def resetDesktopPos(self):
        """把桌面一言窗口重置回右上角（清除已保存位置）。"""
        self._desk_edit_baseline = None
        self._desk_pos = None
        self._ensure_default_pos()
        self._save_desktop_cfg()
        if self._desk_on:
            self._sync_desktop()
        else:
            self.desktopChanged.emit()

    @Slot(int, int)
    def resizeDesktop(self, w, h):
        if self._desk_view is None:
            return
        self._ensure_default_pos()
        self.previewDesktopRect(int(self._desk_pos[0]), int(self._desk_pos[1]), int(w), int(h))
        self.commitDesktopRect()

    @Slot(result=str)
    def getDesktopConfigJson(self):
        return json.dumps({"enabled": self._desk_on, "config": self._desk_cfg}, ensure_ascii=False)

    # ── 几何辅助（编辑窗口 / 抓屏都用到）────────────────────
    def _screen_for(self, x, y):
        try:
            scr = QGuiApplication.screenAt(QPoint(int(x), int(y)))
        except Exception:
            scr = None
        return scr or QGuiApplication.primaryScreen()

    def _screen_geo(self):
        """当前内容区所在屏幕的 availableGeometry：(x, y, w, h)，屏幕逻辑坐标。"""
        self._ensure_default_pos()
        x, y = self._desk_pos if self._desk_pos else (0, 0)
        w = int(self._desk_cfg.get("w", 380))
        h = int(self._desk_cfg.get("h", 160))
        scr = self._screen_for(x + w // 2, y + h // 2)
        g = scr.availableGeometry() if scr else None
        if g is None:
            return (0, 0, 1920, 1080)
        return (int(g.x()), int(g.y()), int(g.width()), int(g.height()))

    def _ensure_default_pos(self):
        if self._desk_pos is not None:
            return
        w = int(self._desk_cfg.get("w", 380))
        h = int(self._desk_cfg.get("h", 160))
        scr = QGuiApplication.primaryScreen()
        g = scr.availableGeometry() if scr else None
        if g is None:
            self._desk_pos = [24, 24]
        else:
            self._desk_pos = [int(g.right() - w - 23), int(g.top() + 24)]
        x, y, w, h = self._clamp_rect(self._desk_pos[0], self._desk_pos[1], w, h)
        self._desk_pos = [x, y]
        self._desk_cfg["w"] = w
        self._desk_cfg["h"] = h

    def _clamp_rect(self, x, y, w, h):
        """把内容区矩形夹进所在屏幕，最小 160x60。"""
        x, y, w, h = int(x), int(y), int(w), int(h)
        scr = self._screen_for(x + w // 2, y + h // 2)
        g = scr.availableGeometry() if scr else None
        if g is None:
            return x, y, max(160, w), max(60, h)
        w = max(160, min(int(g.width()), w))
        h = max(60, min(int(g.height()), h))
        x = max(int(g.x()), min(int(g.x() + g.width() - w), x))
        y = max(int(g.y()), min(int(g.y() + g.height() - h), y))
        return x, y, w, h

    def _edit_pads(self):
        if not self._desk_cfg.get("edit"):
            return 0, 0, 0
        return self.EDIT_PAD_TOP, self.EDIT_PAD_SIDE, self.EDIT_PAD_BOTTOM

    def _apply_view_geometry(self):
        """按「内容区矩形 + 编辑外扩」设置窗口几何。"""
        view = self._desk_view
        if view is None:
            return
        self._ensure_default_pos()
        w = int(self._desk_cfg.get("w", 380))
        h = int(self._desk_cfg.get("h", 160))
        top, side, bottom = self._edit_pads()
        x, y = self._desk_pos
        view.setX(int(x - side))
        view.setY(int(y - top))
        view.setWidth(int(w + side * 2))
        view.setHeight(int(h + top + bottom))

    @Slot(str)
    def setMainFont(self, family):
        """组件把「主程序字体」回传进来（读不到主程序配置时的兜底）。"""
        family = family or ""
        if family != self._main_font:
            self._main_font = family
            self.desktopChanged.emit()

    def _get_main_font(self):
        """主程序「字体」设置项：读到就用它，否则回退到组件回传的字体。"""
        try:
            f = self.api.globalconfig.configs.preferences.font
            if f:
                return str(f)
        except Exception:
            pass
        return self._main_font

    # ── 主题 / 颜色 ─────────────────────────────────────────
    def _theme_accent(self):
        """主程序当前主题的强调色；读不到时退回 CW2 默认主题色。"""
        try:
            tid = ""
            try:
                tid = str(self.api.theme.current() or "")
            except Exception:
                tid = ""
            app = getattr(self.api, "_app", None)
            tm = getattr(app, "themeManager", None) if app is not None else None
            if tm is None:
                tm = getattr(app, "theme_manager", None) if app is not None else None
            if not tid and tm is not None:
                tid = str(getattr(tm, "currentTheme", "") or "")
            if tm is not None and tid:
                meta = tm.getThemeById(tid)
                if meta:
                    color = meta.get("color")
                    if color:
                        return str(color)
        except Exception:
            pass
        return "#4099b2"

    def _on_theme_changed(self, theme_id=""):
        # 编辑 chrome / 玻璃 tint 都跟随主题色，主题切走后刷新一次
        self.desktopChanged.emit()

    def _glass_tint_color(self):
        """按文字亮度选玻璃 tint：浅色字配深色玻璃，深色字配浅色玻璃。"""
        try:
            from PySide6.QtGui import QColor
            col = QColor(str(self._desk_cfg.get("textColor", "#ffffff")))
            if not col.isValid():
                col = QColor("#ffffff")
            lum = 0.2126 * col.redF() + 0.7152 * col.greenF() + 0.0722 * col.blueF()
            return "#0B1220" if lum > 0.55 else "#FFFFFF"
        except Exception:
            return "#0B1220"

    # ── 实验性液态玻璃：抓取窗口背后的真实桌面 ─────────────────
    def _glass_active(self):
        return bool(self._desk_on and self._desk_cfg.get("glassEnabled")
                    and self._desk_view is not None and self._desk_view.isVisible())

    def _update_glass(self):
        if self._glass_active():
            if not self._glass_timer.isActive():
                self._glass_timer.start()
        else:
            self._stop_glass()

    def _set_affinity(self, hwnd, enable):
        """把窗口标记为「不参与截屏」，这样抓到的就是窗口背后真正的桌面内容。"""
        if not _GDI_OK or not hwnd:
            return False
        try:
            flag = WDA_EXCLUDEFROMCAPTURE if enable else WDA_NONE
            return bool(_user32.SetWindowDisplayAffinity(_win_t.HWND(int(hwnd)), flag))
        except Exception:
            return False

    def _stop_glass(self):
        try:
            self._glass_timer.stop()
        except Exception:
            pass
        if self._glass_affinity and self._glass_hwnd:
            self._set_affinity(self._glass_hwnd, False)
        self._glass_affinity = False
        self._glass_hwnd = 0
        self._glass_last_sig = None
        if self._glass_ready:
            self._glass_ready = False
            self.glassChanged.emit()

    def _glass_tick(self):
        """12 fps：抓窗口背后的桌面区域 → image provider → QML 玻璃 shader。"""
        if not self._glass_active():
            self._stop_glass()
            return
        view = self._desk_view
        try:
            hwnd = int(view.winId() or 0)
        except Exception:
            hwnd = 0
        if not hwnd:
            return
        # 改窗口 flag / 重新 show 会重建原生窗口，HWND 变了要重新打标记
        if hwnd != self._glass_hwnd:
            if self._glass_affinity and self._glass_hwnd:
                self._set_affinity(self._glass_hwnd, False)
            self._glass_hwnd = hwnd
            self._glass_affinity = self._set_affinity(hwnd, True)
            if not self._glass_affinity:
                if not self._glass_warned:
                    self._glass_warned = True
                    print("[daily.quote] 液态玻璃：当前系统不支持窗口排除截屏，已回退到普通背景")
                if self._glass_ready:
                    self._glass_ready = False
                    self.glassChanged.emit()
                return
        if not self._glass_affinity:
            return

        self._ensure_default_pos()
        w = int(self._desk_cfg.get("w", 380))
        h = int(self._desk_cfg.get("h", 160))
        x, y = int(self._desk_pos[0]), int(self._desk_pos[1])
        scr = self._screen_for(x + w // 2, y + h // 2)
        g = scr.geometry() if scr else None
        dpr = float(scr.devicePixelRatio()) if scr else 1.0
        if g is None:
            return
        left = max(int(g.x()), x - self.GLASS_PAD)
        top = max(int(g.y()), y - self.GLASS_PAD)
        right = min(int(g.x() + g.width()), x + w + self.GLASS_PAD)
        bottom = min(int(g.y() + g.height()), y + h + self.GLASS_PAD)
        tw, th = int(right - left), int(bottom - top)
        if tw < 4 or th < 4:
            return
        if (left, top, tw, th) != self._glass_tex:
            self._glass_tex = (left, top, tw, th)
            if self._glass_ready:
                self.glassChanged.emit()

        image = self._glass_capturer.capture(
            int(round(left * dpr)), int(round(top * dpr)),
            int(round(tw * dpr)), int(round(th * dpr)),
            self.GLASS_CAPTURE_SCALE)
        if image is None or image.isNull():
            return

        # 便宜的签名：静态桌面时跳过纹理更新，动态内容（视频/壁纸动画）才持续刷新
        sig = [left, top, image.width(), image.height()]
        step_x = max(1, image.width() // 8)
        step_y = max(1, image.height() // 4)
        acc = 0
        try:
            for gy in range(0, image.height(), step_y):
                for gx in range(0, image.width(), step_x):
                    acc = (acc * 131 + image.pixel(gx, gy)) & 0xFFFFFFFF
        except Exception:
            pass
        sig.append(acc)
        sig = tuple(sig)
        if sig == self._glass_last_sig:
            return
        self._glass_last_sig = sig
        if self._glass_provider is not None:
            self._glass_provider.update(image)
        self._glass_revision += 1
        if not self._glass_ready:
            self._glass_ready = True
            print("[daily.quote] 液态玻璃背景已启用（开启期间本窗口不会出现在截屏/录屏里）")
        self.glassChanged.emit()

    def _ensure_desk_view(self):
        if self._desk_view is not None:
            return self._desk_view
        qml = _PLUGIN_DIR / "qml" / "daily-quote-desktop.qml"
        try:
            view = QQuickView()
            # 初始不带置顶/置底 flag，统一由 _sync_desktop 按 layer 配置设置，
            # 避免窗口创建瞬间短暂置顶再被按下造成闪烁
            view.setFlags(Qt.FramelessWindowHint | Qt.Tool)
            view.setColor(Qt.transparent)
            view.setResizeMode(QQuickView.SizeRootObjectToView)
            # 液态玻璃的实时背景纹理
            try:
                self._glass_provider = _BackdropProvider()
                view.engine().addImageProvider("dailyquote", self._glass_provider)
            except Exception as e:
                self._glass_provider = None
                print(f"[daily.quote] 注册液态玻璃图像提供者失败: {e}")
            view.rootContext().setContextProperty("quoteBackend", self)
            view.setSource(QUrl.fromLocalFile(str(qml)))
            self._desk_view = view
        except Exception as e:
            print(f"[daily.quote] 创建桌面窗口失败: {e}")
            self._desk_view = None
        return self._desk_view

    def _sync_desktop(self):
        if not self._desk_on:
            self._desk_cfg["edit"] = False
            self._desk_edit_baseline = None
            try:
                self._layer_timer.stop()
            except Exception:
                pass
            if self._desk_view:
                self._desk_view.hide()
            self._update_glass()
            return
        view = self._ensure_desk_view()
        if view is None:
            return
        try:
            self._ensure_default_pos()
            x, y, w, h = self._clamp_rect(
                int(self._desk_pos[0]), int(self._desk_pos[1]),
                int(self._desk_cfg.get("w", 380)), int(self._desk_cfg.get("h", 160)))
            self._desk_pos = [x, y]
            self._desk_cfg["w"] = w
            self._desk_cfg["h"] = h
            # 按用户选择的层级显式设置窗口 flag，避免 Qt.Tool 无父窗口时层级漂移
            # （平时被压到下面、编辑后又冒到顶上）。编辑期间临时置顶，退出后恢复。
            editing = bool(self._desk_cfg.get("edit"))
            layer = self._desk_cfg.get("layer", "bottom") or "bottom"
            # 一次性 setFlags：不要「先加 top、再清 bottom」，否则中间会出现
            # 同时置顶+置底的冲突状态，Windows 上可能两个都不生效。
            flags = Qt.FramelessWindowHint | Qt.Tool
            if editing or layer == "top":
                flags |= Qt.WindowStaysOnTopHint
            elif layer == "bottom":
                flags |= Qt.WindowStaysOnBottomHint
            if not editing:
                # 平时是「桌面挂件」：鼠标穿透 + 不抢焦点，点不到、也不会被激活顶到前面
                flags |= Qt.WindowTransparentForInput
                flags |= Qt.WindowDoesNotAcceptFocus
            view.setFlags(flags)
            self._apply_view_geometry()
            view.show()
            if not editing:
                if layer == "bottom":
                    view.lower()
                else:
                    view.raise_()
            # Win32 强制 Z 序（Qt 的 hint 在 Windows 上不总是可靠）
            self._apply_layer_native(layer, editing)
            self._update_layer_timer()
            self._update_glass()
        except Exception as e:
            print(f"[daily.quote] 显示桌面窗口失败: {e}")
    # ── 窗口层级（置底 / 置顶 / 普通）──────────────────────────
    def _apply_layer_native(self, layer, editing):
        """用 Win32 强制窗口的 Z 序位置。

        - 编辑中 / layer=top：HWND_TOPMOST（浮于所有窗口之上，编辑时才看得见）
        - layer=bottom：HWND_BOTTOM（沉到所有普通窗口之下，贴桌面）
        - layer=normal：HWND_NOTOPMOST（保持普通层级，不置顶）
        """
        if not _GDI_OK or self._desk_view is None:
            return
        try:
            hwnd = int(self._desk_view.winId() or 0)
            if not hwnd:
                return
            if editing or layer == "top":
                target = _HWND_TOPMOST
            elif layer == "bottom":
                target = _HWND_BOTTOM
            else:
                target = _HWND_NOTOPMOST
            _user32.SetWindowPos(
                _win_t.HWND(hwnd), target, 0, 0, 0, 0,
                _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE)
        except Exception:
            pass

    def _enforce_layer(self):
        """1s 兜底：层级被激活/系统重排打乱后压回去。"""
        if not self._desk_on or self._desk_view is None or not self._desk_view.isVisible():
            self._layer_timer.stop()
            return
        layer = self._desk_cfg.get("layer", "bottom") or "bottom"
        editing = bool(self._desk_cfg.get("edit"))
        if editing or layer in ("top", "bottom"):
            self._apply_layer_native(layer, editing)

    def _update_layer_timer(self):
        want = bool(
            self._desk_on and self._desk_view is not None
            and self._desk_view.isVisible()
            and (self._desk_cfg.get("edit")
                 or (self._desk_cfg.get("layer", "bottom") or "bottom") in ("top", "bottom")))
        if want:
            if not self._layer_timer.isActive():
                self._layer_timer.start()
        else:
            self._layer_timer.stop()

    # ── 生命周期 ────────────────────────────────────────────
    def on_load(self):
        # 主程序 CW2Plugin.on_load() 会 logger.debug(self.meta)，其中 meta["icon"] 是
        # QUrl.fromLocalFile(...)；插件目录含中文（如二次测试程序）时 PySide6 的
        # QUrl.__repr__ 会抛 UnicodeDecodeError，打断基类 on_load（此时注册已完成、
        # initialized 还没发）。捕获后补发 initialized，再继续插件自己的加载。
        try:
            super().on_load()
        except UnicodeDecodeError:
            try:
                self.initialized.emit()
            except Exception:
                pass
        self.api.widgets.register(
            widget_id="com.daily.quote.component",
            name="每日一言",
            qml_path="qml/daily-quote.qml",
            backend_obj=self,
            settings_qml="qml/daily-quote-settings.qml",
            default_settings={
                "auto_scroll": True,       # 纵向滚动
                "scroll_speed": 40,        # 滚动速度（像素/秒）
                "scroll_pause": 1200,      # 每轮停留（毫秒）
                "scroll_mode": "auto",     # auto / none / hscroll
                "font_size": 16,           # 正文字号（px）
                "translation_font_size": 0,  # 译文字号（px，0 = 按正文字号自动推算）
                "translation_after": True,   # 英文一言：先播完原文再播译文（否则原文/译文双行同屏）
                "sync_main_font": True,    # 同步主程序字体
                "font_family": "",         # 自定义字体（不同步时生效）
                "box_width": 0,            # 自定义宽（0 = 默认 380）
                "box_height": 0,           # 自定义高（0 = 默认）
                "sources": ["cn"],         # 启用的来源
                "switch_mode": "lesson",   # lesson / interval
                "switch_interval": 300000, # 自定义切换间隔（毫秒）
            },
        )

        try:
            settings_qml = str(_PLUGIN_DIR / "qml" / "daily-quote-plugin-settings.qml")
            self.api.ui.register_settings_page(
                qml_path=settings_qml,
                title="每日一言",
                icon="ic_fluent_text_quote_20_regular",
            )
        except Exception as e:
            print(f"[daily.quote] 注册插件设置页失败: {e}")

        if self._desk_on:
            self._sync_desktop()
        # 启动即抓取：构造期发起的那次可能早于运行时/组件就绪，这里补一次（幂等）
        self.refresh()
        print("[daily.quote] 插件已加载")

    def on_unload(self):
        self._retry_timer.stop()
        self._daily_timer.stop()
        self._rotate_timer.stop()
        try:
            self.api.runtime.statusChanged.disconnect(self._on_status_changed)
        except Exception:
            pass
        try:
            self.api.theme.changed.disconnect(self._on_theme_changed)
        except Exception:
            pass
        for sid, t in list(self._threads.items()):
            try:
                t.requestInterruption()
                if t.isRunning():
                    t.wait(15000)
            except Exception:
                pass
        self._threads.clear()
        try:
            self._layer_timer.stop()
        except Exception:
            pass
        self._stop_glass()
        if self._glass_capturer is not None:
            try:
                self._glass_capturer.release()
            except Exception:
                pass
            self._glass_capturer = None
        # provider 归 QQuickView 的引擎所有，删窗口前先丢掉 Python 引用
        self._glass_provider = None
        if self._desk_view:
            try:
                self._desk_view.hide()
                self._desk_view.deleteLater()
            except Exception:
                pass
            self._desk_view = None
        print("[daily.quote] 插件已卸载")
