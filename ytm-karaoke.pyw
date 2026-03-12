"""
YTM Karaoke — YouTube Music 桌面 KTV 歌詞疊層
by 小蝦米 for 凱
"""
import sys, os, json, re, time, asyncio, hashlib, threading, ctypes
from datetime import datetime, timedelta
from pathlib import Path

import requests
try:
    from opencc import OpenCC
    _s2t = OpenCC('s2t').convert
except ImportError:
    _s2t = lambda x: x  # fallback: no conversion
from PyQt5.QtWidgets import (
    QApplication, QWidget, QSystemTrayIcon, QMenu, QAction,
    QSlider, QLabel, QHBoxLayout, QVBoxLayout, QWidgetAction,
    QColorDialog,
)
from PyQt5.QtCore import (
    Qt, QTimer, QPoint, QRectF, pyqtSignal, QObject,
)
from PyQt5.QtGui import (
    QPainter, QFont, QColor, QPainterPath, QFontMetrics,
    QIcon, QLinearGradient, QBrush, QPen, QCursor, QPixmap,
)

# ─── Win32 for reliable click-through ─────────────────────────
GWL_EXSTYLE     = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED     = 0x00080000
WS_EX_NOACTIVATE  = 0x08000000
user32 = ctypes.windll.user32
GetWindowLong  = user32.GetWindowLongW
SetWindowLong  = user32.SetWindowLongW

# ─── Config ────────────────────────────────────────────────────
APP_DIR            = Path(__file__).parent
POLL_INTERVAL_MS   = 500
RENDER_FPS         = 30
LYRICS_CACHE_DIR   = APP_DIR / "lyrics_cache"
LYRICS_CACHE_DIR.mkdir(exist_ok=True)
SETTINGS_FILE      = APP_DIR / "settings.json"

# Defaults
DEFAULTS = {
    "font_size": 32,
    "offset_ms": 0,
    "color_preset": 0,
    "font_family": "Microsoft JhengHei",
    "pos_x": -1,
    "pos_y": -1,
}

FONT_CHOICES = [
    ("微軟正黑體", "Microsoft JhengHei"),
    ("標楷體", "DFKai-SB"),
    ("新細明體", "PMingLiU"),
    ("思源黑體", "Noto Sans TC"),
    ("微軟雅黑", "Microsoft YaHei"),
    ("Arial", "Arial"),
]

COLOR_PRESETS = [
    ("經典藍白", (0, 200, 255), (255, 255, 255)),
    ("金白",    (255, 215, 0),  (255, 255, 255)),
    ("粉白",    (255, 105, 180),(255, 255, 255)),
    ("綠白",    (0, 255, 127),  (255, 255, 255)),
    ("紅白",    (255, 80, 80),  (255, 255, 255)),
]
OUTLINE_COLOR_SUNG = QColor(255, 255, 255, 240)   # 已唱描邊 — 白
OUTLINE_COLOR_UNSUNG = QColor(0, 0, 0, 200)       # 未唱描邊 — 黑
OUTLINE_COLOR_NEXT = QColor(0, 0, 0, 160)          # 下一行描邊 — 暗
OUTLINE_WIDTH = 3

# ─── Settings ──────────────────────────────────────────────────

def load_settings() -> dict:
    try:
        return {**DEFAULTS, **json.loads(SETTINGS_FILE.read_text('utf-8'))}
    except Exception:
        return dict(DEFAULTS)

def save_settings(s: dict):
    SETTINGS_FILE.write_text(json.dumps(s, indent=2), 'utf-8')


# ─── LRC Parser ────────────────────────────────────────────────

class LrcLine:
    __slots__ = ('time_ms', 'text')
    def __init__(self, time_ms: int, text: str):
        self.time_ms = time_ms
        self.text = text

def parse_lrc(lrc_text: str, to_traditional: bool = True) -> list[LrcLine]:
    lines = []
    pattern = re.compile(r'\[(\d{1,3}):(\d{2})(?:[.:])(\d{2,3})\](.*)')
    for raw in lrc_text.splitlines():
        m = pattern.match(raw.strip())
        if m:
            mins, secs, ms_part, text = m.groups()
            ms = int(ms_part)
            if len(ms_part) == 2:
                ms *= 10
            total_ms = int(mins) * 60000 + int(secs) * 1000 + ms
            text = text.strip()
            if text:
                if to_traditional:
                    text = _s2t(text)
                lines.append(LrcLine(total_ms, text))
    lines.sort(key=lambda l: l.time_ms)
    return lines


# ─── Lyrics Engine (multi-source) ─────────────────────────────

def _clean_title(title: str) -> str:
    junk = [
        r'\(Official\s*(Music\s*)?Video\)', r'\(Official\s*Audio\)',
        r'\(Lyrics?\s*(Video)?\)', r'\(MV\)', r'\[MV\]', r'\[Official\]',
        r'\(Live\)', r'\(Audio\)', r'【.*?】', r'\|\s*.*$',
        r'ft\.?\s*.*$', r'feat\.?\s*.*$',
    ]
    cleaned = title
    for pat in junk:
        cleaned = re.sub(pat, '', cleaned, flags=re.IGNORECASE)
    return cleaned.strip().strip('-').strip()

def _cache_key(title: str, artist: str) -> str:
    return hashlib.md5(f"{title}||{artist}".lower().encode('utf-8')).hexdigest()

def _load_cache(title: str, artist: str) -> str | None:
    path = LYRICS_CACHE_DIR / f"{_cache_key(title, artist)}.lrc"
    return path.read_text('utf-8') if path.exists() else None

def _save_cache(title: str, artist: str, lrc: str):
    (LYRICS_CACHE_DIR / f"{_cache_key(title, artist)}.lrc").write_text(lrc, 'utf-8')


def fetch_lrclib(title: str, artist: str) -> str | None:
    try:
        # Try exact match first (get endpoint)
        resp = requests.get("https://lrclib.net/api/get",
                           params={"track_name": title, "artist_name": artist},
                           timeout=8, headers={"User-Agent": "YTM-Karaoke/1.0"})
        if resp.status_code == 200:
            data = resp.json()
            if data.get("syncedLyrics"):
                return data["syncedLyrics"]

        # Fallback to search with artist matching
        resp = requests.get("https://lrclib.net/api/search",
                           params={"track_name": title, "artist_name": artist},
                           timeout=8, headers={"User-Agent": "YTM-Karaoke/1.0"})
        if resp.status_code != 200:
            return None
        artist_lower = artist.lower()
        results = resp.json()
        # Prefer results where artist matches
        for r in results:
            if r.get("syncedLyrics") and artist_lower in r.get("artistName", "").lower():
                return r["syncedLyrics"]
        # Fallback: any synced result
        for r in results:
            if r.get("syncedLyrics"):
                return r["syncedLyrics"]
    except Exception:
        pass
    return None


def _has_synced_lines(lrc: str) -> bool:
    """Check if LRC text actually has timestamped lyrics (not just metadata)."""
    import re
    ts_lines = re.findall(r'\[\d{2}:\d{2}[.:]\d{2,3}\].+', lrc)
    # Filter out metadata lines (作词/作曲/编曲 etc.)
    real = [l for l in ts_lines if not re.search(r'作[词曲]|编曲|制作|混音|母带|录音|吉他|贝斯', l)]
    return len(real) >= 5

def fetch_netease(title: str, artist: str) -> str | None:
    try:
        headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://music.163.com"}
        # Try multiple search queries
        queries = [f"{title} {artist}", title]
        artist_lower = artist.lower()
        for q in queries:
            resp = requests.get("https://music.163.com/api/search/get",
                               params={"s": q, "type": 1, "limit": 15},
                               headers=headers, timeout=8)
            if resp.status_code != 200:
                continue
            songs = resp.json().get("result", {}).get("songs", [])
            if not songs:
                continue
            # Prefer songs where artist name is a clean match (not "artist-/remix")
            best = None
            for s in songs:
                s_artists = [a["name"] for a in s.get("artists", [])]
                joined = "/".join(s_artists).lower()
                # Skip entries with suspicious patterns (remixes, AI covers)
                if any(c in joined for c in ["-/", "/-"]):
                    continue
                if artist_lower in joined or any(artist_lower in a.lower() for a in s_artists):
                    best = s
                    break
            if not best and songs:
                # Fallback to first result without suspicious patterns
                for s in songs:
                    joined = "/".join(a["name"] for a in s.get("artists", [])).lower()
                    if not any(c in joined for c in ["-/", "/-"]):
                        best = s
                        break
            if not best:
                continue
            resp2 = requests.get(
                f"https://music.163.com/api/song/lyric?id={best['id']}&lv=1",
                headers=headers, timeout=8)
            if resp2.status_code != 200:
                continue
            lrc = resp2.json().get("lrc", {}).get("lyric", "")
            if lrc and _has_synced_lines(lrc):
                return lrc
        return None
    except Exception:
        return None


def get_synced_lyrics(title: str, artist: str) -> list[LrcLine]:
    cached = _load_cache(title, artist)
    if cached:
        lines = parse_lrc(cached)
        if lines:
            return lines

    clean = _clean_title(title)
    lrc = fetch_lrclib(clean, artist) or fetch_lrclib(title, artist)
    if not lrc:
        lrc = fetch_netease(clean, artist) or fetch_netease(title, artist)
    if lrc:
        _save_cache(title, artist, lrc)
        return parse_lrc(lrc)
    return []


# ─── Demo lyrics ───────────────────────────────────────────────

DEMO_LYRICS = parse_lrc("""[00:00.00]YTM Karaoke 測試模式
[00:03.00]歌詞會像這樣跟著節奏跑
[00:06.50]一次顯示兩行 方便唱歌
[00:10.00]顏色從左到右慢慢變化
[00:13.50]就像 KTV 的效果一樣
[00:17.00]可以用系統匣調整字體大小
[00:21.00]也可以調整歌詞的時間偏移
[00:25.00]拖曳移動位置 放在你喜歡的地方
[00:29.00]播放 YouTube Music 會自動抓歌詞
[00:33.00]支援中文歌 英文歌 日文歌
[00:37.00]凱開 這個禮物送給你
[00:41.00]測試結束 開始唱歌吧
""")


# ─── Media Monitor (GSMTC via WinRT) ──────────────────────────

class MediaInfo:
    __slots__ = ('title', 'artist', 'position_ms', 'duration_ms',
                 'is_playing', 'source', 'last_update')
    def __init__(self):
        self.title = ""
        self.artist = ""
        self.position_ms = 0
        self.duration_ms = 0
        self.is_playing = False
        self.source = ""
        self.last_update = time.time()


class MediaMonitor(QObject):
    media_changed = pyqtSignal(str, str)
    playback_state_changed = pyqtSignal(bool)

    def __init__(self):
        super().__init__()
        self._info = MediaInfo()
        self._last_title = ""
        self._last_artist = ""
        self._last_playing = None
        self._base_position_ms = 0    # position at base_time
        self._base_time = 0.0         # UTC epoch when position was reported
        self._demo_mode = False
        self._demo_start = 0.0

    @property
    def info(self):
        return self._info

    def start(self):
        threading.Thread(target=self._run_loop, daemon=True).start()

    def _run_loop(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(self._poll_forever())

    async def _poll_forever(self):
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as SM,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PS,
        )
        manager = await SM.request_async()

        while True:
            if self._demo_mode:
                await asyncio.sleep(0.5)
                continue
            try:
                session = manager.get_current_session()
                if session:
                    props = await session.try_get_media_properties_async()
                    title = props.title or ""
                    artist = props.artist or ""

                    playback = session.get_playback_info()
                    is_playing = (playback.playback_status == PS.PLAYING)

                    timeline = session.get_timeline_properties()
                    raw_pos = int(timeline.position.total_seconds() * 1000)
                    end_td = timeline.end_time
                    dur_ms = int(end_td.total_seconds() * 1000) if end_td else 0

                    # Use GSMTC's own last_updated_time for precise interpolation
                    # This is the key: Chrome only updates position on events,
                    # but last_updated_time tells us exactly WHEN that position was valid
                    try:
                        lut = timeline.last_updated_time
                        base_t = lut.timestamp()  # UTC epoch float
                    except Exception:
                        base_t = time.time()
                    self._base_position_ms = raw_pos
                    self._base_time = base_t
                    pos_ms = raw_pos

                    self._info.title = title
                    self._info.artist = artist
                    self._info.position_ms = pos_ms
                    self._info.duration_ms = dur_ms
                    self._info.is_playing = is_playing
                    self._info.source = session.source_app_user_model_id or ""
                    self._info.last_update = time.time()

                    if title != self._last_title or artist != self._last_artist:
                        self._last_title = title
                        self._last_artist = artist
                        self.media_changed.emit(title, artist)

                    if is_playing != self._last_playing:
                        self._last_playing = is_playing
                        self.playback_state_changed.emit(is_playing)
                else:
                    # No session — if was playing, signal stop
                    if self._last_playing:
                        self._last_playing = False
                        self._info.is_playing = False
                        self.playback_state_changed.emit(False)
            except Exception:
                pass

            await asyncio.sleep(POLL_INTERVAL_MS / 1000)

    def get_interpolated_position_ms(self) -> int:
        if self._demo_mode:
            return int((time.time() - self._demo_start) * 1000)
        if not self._info.is_playing:
            return self._base_position_ms
        # Interpolate: base_position + time elapsed since GSMTC's last_updated_time
        elapsed = time.time() - self._base_time
        pos = self._base_position_ms + int(elapsed * 1000)
        # Clamp to duration
        if self._info.duration_ms > 0:
            pos = min(pos, self._info.duration_ms)
        return max(0, pos)

    def start_demo(self):
        self._demo_mode = True
        self._demo_start = time.time()
        self._info.is_playing = True

    def stop_demo(self):
        self._demo_mode = False
        self._info.is_playing = False
        self._base_position_ms = 0
        self._demo_start = 0


# ─── KTV Overlay Widget ───────────────────────────────────────

class KaraokeOverlay(QWidget):
    def __init__(self, monitor: MediaMonitor):
        super().__init__()
        self.monitor = monitor
        self.lyrics: list[LrcLine] = []
        self.current_idx = 0
        self._settings = load_settings()
        self.offset_ms = self._settings["offset_ms"]
        self.font_size = self._settings["font_size"]
        self._color_idx = self._settings["color_preset"]
        self._is_locked = True
        self._drag_pos = None
        self._loading = False
        self._no_lyrics = False
        self._current_title = ""
        self._current_artist = ""
        self._demo_active = False
        self._startup_alpha = 255  # fade-out counter for startup msg
        self._show_startup = True
        if self._color_idx >= 0 and self._color_idx < len(COLOR_PRESETS):
            self._color_sung = QColor(*COLOR_PRESETS[self._color_idx][1])
            self._color_unsong = QColor(*COLOR_PRESETS[self._color_idx][2])
        else:
            self._color_sung = QColor(self._settings.get("custom_sung", "#00c8ff"))
            self._color_unsong = QColor(self._settings.get("custom_unsong", "#ffffff"))
        self._font_family = self._settings.get("font_family", DEFAULTS["font_family"])

        self._setup_window()
        self._setup_font()
        self._setup_tray()

        # Render timer
        self._render_timer = QTimer(self)
        self._render_timer.timeout.connect(self._tick)
        self._render_timer.start(int(1000 / RENDER_FPS))

        # Startup fade timer
        self._startup_timer = QTimer(self)
        self._startup_timer.timeout.connect(self._fade_startup)
        self._startup_timer.start(50)
        QTimer.singleShot(3000, self._begin_startup_fade)

        # Signals
        monitor.media_changed.connect(self._on_media_changed)
        monitor.playback_state_changed.connect(self._on_playback_changed)

    def _setup_window(self):
        self.setWindowTitle("YTM Karaoke")
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)

        screen = QApplication.primaryScreen().geometry()
        w, h = 1100, 140
        sx, sy = self._settings["pos_x"], self._settings["pos_y"]
        if sx >= 0 and sy >= 0:
            x, y = sx, sy
        else:
            x = (screen.width() - w) // 2
            y = screen.height() - h - 160  # above taskbar
        self.setGeometry(x, y, w, h)

    def _apply_click_through(self, through: bool):
        """Use Win32 API for reliable click-through."""
        hwnd = int(self.winId())
        style = GetWindowLong(hwnd, GWL_EXSTYLE)
        if through:
            SetWindowLong(hwnd, GWL_EXSTYLE,
                         style | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE)
        else:
            SetWindowLong(hwnd, GWL_EXSTYLE,
                         (style & ~WS_EX_TRANSPARENT) | WS_EX_LAYERED)
        self._is_locked = through

    def _setup_font(self):
        self._font = QFont(self._font_family, self.font_size, QFont.Bold)
        self._font_next = QFont(self._font_family, self.font_size, QFont.Bold)  # same size
        self._font_status = QFont(self._font_family, int(self.font_size * 0.6))

    def _setup_tray(self):
        self._tray = QSystemTrayIcon(self)
        self._tray.setIcon(self._make_icon())
        self._tray.setToolTip("YTM Karaoke")

        menu = QMenu()

        # Demo
        self._demo_action = QAction("Demo 測試", menu)
        self._demo_action.triggered.connect(self._toggle_demo)
        menu.addAction(self._demo_action)

        menu.addSeparator()

        # Lock/unlock
        self._lock_action = QAction("解鎖拖曳", menu)
        self._lock_action.triggered.connect(self._toggle_lock)
        menu.addAction(self._lock_action)

        menu.addSeparator()

        # Font size
        font_label = QAction("字體大小", menu)
        font_label.setEnabled(False)
        menu.addAction(font_label)
        fw = QWidget(); fl = QHBoxLayout(fw); fl.setContentsMargins(16, 4, 16, 4)
        self._font_slider = QSlider(Qt.Horizontal)
        self._font_slider.setRange(18, 64)
        self._font_slider.setValue(self.font_size)
        self._font_slider.valueChanged.connect(self._on_font_size_changed)
        self._font_size_label = QLabel(f"{self.font_size}")
        fl.addWidget(self._font_slider); fl.addWidget(self._font_size_label)
        fa = QWidgetAction(menu); fa.setDefaultWidget(fw); menu.addAction(fa)

        menu.addSeparator()

        # Offset
        off_label = QAction("歌詞偏移 (ms)", menu)
        off_label.setEnabled(False)
        menu.addAction(off_label)
        ow = QWidget(); ol = QHBoxLayout(ow); ol.setContentsMargins(16, 4, 16, 4)
        self._offset_slider = QSlider(Qt.Horizontal)
        self._offset_slider.setRange(-5000, 5000)
        self._offset_slider.setValue(self.offset_ms)
        self._offset_slider.setSingleStep(100)
        self._offset_slider.valueChanged.connect(self._on_offset_changed)
        self._offset_label = QLabel(f"{self.offset_ms:+d}")
        ol.addWidget(self._offset_slider); ol.addWidget(self._offset_label)
        oa = QWidgetAction(menu); oa.setDefaultWidget(ow); menu.addAction(oa)

        menu.addSeparator()

        # Font family
        font_menu = menu.addMenu("字體")
        for display_name, family in FONT_CHOICES:
            a = QAction(display_name, font_menu)
            a.triggered.connect(lambda checked, f=family: self._set_font_family(f))
            font_menu.addAction(a)

        menu.addSeparator()

        # Color presets + custom
        color_menu = menu.addMenu("配色")
        for i, (name, sung_rgb, unsong_rgb) in enumerate(COLOR_PRESETS):
            a = QAction(name, color_menu)
            a.triggered.connect(lambda checked, idx=i: self._set_color_preset(idx))
            color_menu.addAction(a)
        color_menu.addSeparator()
        custom_sung = QAction("自訂已唱顏色...", color_menu)
        custom_sung.triggered.connect(self._pick_sung_color)
        color_menu.addAction(custom_sung)
        custom_unsong = QAction("自訂未唱顏色...", color_menu)
        custom_unsong.triggered.connect(self._pick_unsong_color)
        color_menu.addAction(custom_unsong)

        menu.addSeparator()
        quit_action = QAction("結束", menu)
        quit_action.triggered.connect(self._quit)
        menu.addAction(quit_action)

        self._tray.setContextMenu(menu)
        self._tray.show()

    def _make_icon(self) -> QIcon:
        pm = QPixmap(32, 32)
        pm.fill(QColor(0, 200, 255))
        p = QPainter(pm)
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.setFont(QFont("Arial", 18, QFont.Bold))
        p.drawText(pm.rect(), Qt.AlignCenter, "K")
        p.end()
        return QIcon(pm)

    # ── Tray actions ──

    def _toggle_demo(self):
        if self._demo_active:
            self._demo_active = False
            self.monitor.stop_demo()
            self.lyrics = []
            self._demo_action.setText("Demo 測試")
        else:
            self._demo_active = True
            self._show_startup = False
            self.lyrics = list(DEMO_LYRICS)
            self.current_idx = 0
            self.monitor.start_demo()
            self._demo_action.setText("停止 Demo")

    def _toggle_lock(self):
        if self._is_locked:
            self._apply_click_through(False)
            self._lock_action.setText("鎖定 (穿透)")
        else:
            self._apply_click_through(True)
            self._lock_action.setText("解鎖拖曳")

    def _on_font_size_changed(self, val):
        self.font_size = val
        self._font_size_label.setText(f"{val}")
        self._setup_font()
        self._save()

    def _on_offset_changed(self, val):
        self.offset_ms = val
        self._offset_label.setText(f"{val:+d}")
        self._save()

    def _set_font_family(self, family: str):
        self._font_family = family
        self._setup_font()
        self._save()

    def _set_color_preset(self, idx: int):
        self._color_idx = idx
        self._color_sung = QColor(*COLOR_PRESETS[idx][1])
        self._color_unsong = QColor(*COLOR_PRESETS[idx][2])
        self._save()

    def _pick_sung_color(self):
        c = QColorDialog.getColor(self._color_sung, None, "選擇已唱顏色")
        if c.isValid():
            self._color_sung = c
            self._color_idx = -1
            self._save()

    def _pick_unsong_color(self):
        c = QColorDialog.getColor(self._color_unsong, None, "選擇未唱顏色")
        if c.isValid():
            self._color_unsong = c
            self._color_idx = -1
            self._save()

    def _save(self):
        pos = self.pos()
        s = {
            "font_size": self.font_size,
            "offset_ms": self.offset_ms,
            "color_preset": self._color_idx,
            "font_family": self._font_family,
            "pos_x": pos.x(),
            "pos_y": pos.y(),
        }
        if self._color_idx == -1:
            s["custom_sung"] = self._color_sung.name()
            s["custom_unsong"] = self._color_unsong.name()
        save_settings(s)

    def _quit(self):
        self._save()
        QApplication.quit()

    # ── Startup fade ──

    def _begin_startup_fade(self):
        self._show_startup = False  # triggers fade

    def _fade_startup(self):
        if not self._show_startup and self._startup_alpha > 0:
            self._startup_alpha = max(0, self._startup_alpha - 8)
        if self._startup_alpha <= 0:
            self._startup_timer.stop()

    # ── Media events ──

    def _on_media_changed(self, title: str, artist: str):
        if self._demo_active:
            return
        if title == self._current_title and artist == self._current_artist:
            return
        self._current_title = title
        self._current_artist = artist
        self._show_startup = False
        self._startup_alpha = 0
        self._loading = True
        self._no_lyrics = False
        self.lyrics = []
        self.current_idx = 0
        self.update()
        threading.Thread(target=self._fetch_lyrics_bg,
                        args=(title, artist), daemon=True).start()

    def _fetch_lyrics_bg(self, title: str, artist: str):
        lines = get_synced_lyrics(title, artist)
        if title == self._current_title and artist == self._current_artist:
            self.lyrics = lines
            self._loading = False
            self._no_lyrics = len(lines) == 0

    def _on_playback_changed(self, is_playing: bool):
        pass

    # ── Render loop ──

    def _tick(self):
        if not self.lyrics:
            if self._startup_alpha > 0 or self._loading:
                self.update()
            return
        pos_ms = self.monitor.get_interpolated_position_ms() + self.offset_ms

        # Demo loop
        if self._demo_active and self.lyrics:
            last_line_end = self.lyrics[-1].time_ms + 4000
            if pos_ms > last_line_end:
                self.monitor._demo_start = time.time()
                self.current_idx = 0
                self.update()
                return

        idx = 0
        for i, line in enumerate(self.lyrics):
            if line.time_ms <= pos_ms:
                idx = i
            else:
                break
        self.current_idx = idx
        self.update()

    # ── Paint ──

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        # Startup message
        if self._startup_alpha > 0 and not self.lyrics and not self._loading:
            c = QColor(0, 200, 255, self._startup_alpha)
            oc = QColor(0, 0, 0, self._startup_alpha)
            self._draw_outlined_text(p, "YTM Karaoke", self._font,
                                    self.width() / 2, self.height() * 0.45, c, oc)
            p.end()
            return

        if self._loading:
            self._draw_status(p, "搜尋歌詞中...")
            p.end()
            return

        if not self.lyrics:
            p.end()
            return

        pos_ms = self.monitor.get_interpolated_position_ms() + self.offset_ms
        line = self.lyrics[self.current_idx]

        # Sweep progress
        next_time = (self.lyrics[self.current_idx + 1].time_ms
                     if self.current_idx + 1 < len(self.lyrics)
                     else line.time_ms + 5000)
        line_dur = max(1, next_time - line.time_ms)
        progress = max(0.0, min(1.0, (pos_ms - line.time_ms) / line_dur))

        # KTV layout: even lines top-left, odd lines bottom-right
        # Current line sings in place, the OTHER slot shows next-next line
        is_top = (self.current_idx % 2 == 0)
        margin = 30
        top_y = self.height() * 0.25
        bot_y = self.height() * 0.72

        if is_top:
            # Current singing: top-left
            self._draw_ktv_line(p, line.text, progress, self._font,
                               margin, top_y, align_left=True)
            # Next line: bottom-right (waiting)
            if self.current_idx + 1 < len(self.lyrics):
                next_text = self.lyrics[self.current_idx + 1].text
                self._draw_waiting_line(p, next_text, self._font_next,
                                       self.width() - margin, bot_y, align_left=False)
        else:
            # Current singing: bottom-right
            self._draw_ktv_line(p, line.text, progress, self._font,
                               self.width() - margin, bot_y, align_left=False)
            # Next line: top-left (waiting)
            if self.current_idx + 1 < len(self.lyrics):
                next_text = self.lyrics[self.current_idx + 1].text
                self._draw_waiting_line(p, next_text, self._font_next,
                                       margin, top_y, align_left=True)
        p.end()

    @staticmethod
    def _char_weight(ch: str) -> float:
        """Weight for time distribution: CJK chars get more time than spaces."""
        if ch in ' \t':
            return 0.3
        cp = ord(ch)
        # CJK ranges
        if (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or
            0x3040 <= cp <= 0x30FF or 0xAC00 <= cp <= 0xD7AF):
            return 1.0
        if ch in '.,;:!?，。；：！？、…—~～':
            return 0.2
        return 0.7  # Latin letters etc.

    def _weighted_sweep_x(self, text: str, progress: float,
                         fm: QFontMetrics, sx: float) -> float:
        """Convert time progress to pixel position using character weights."""
        if not text:
            return sx
        weights = [self._char_weight(ch) for ch in text]
        total_weight = sum(weights)
        if total_weight <= 0:
            return sx + fm.horizontalAdvance(text) * progress
        target = total_weight * progress
        cumulative = 0.0
        x = sx
        for i, ch in enumerate(text):
            w = weights[i]
            cw = fm.horizontalAdvance(ch)
            if cumulative + w >= target:
                # Partial within this character
                frac = (target - cumulative) / w if w > 0 else 1.0
                return x + cw * frac
            cumulative += w
            x += cw
        return x

    def _draw_ktv_line(self, painter: QPainter, text: str, progress: float,
                       font: QFont, x_anchor: float, cy: float,
                       align_left: bool = True):
        """KTV sweep with dual outlines: white on sung, dark on unsung."""
        painter.setFont(font)
        fm = QFontMetrics(font)
        total_w = fm.horizontalAdvance(text)
        sx = x_anchor if align_left else (x_anchor - total_w)
        ty = cy + fm.ascent() / 2
        sweep_x = self._weighted_sweep_x(text, progress, fm, sx)

        path = QPainterPath()
        path.addText(sx, ty, font, text)

        # Layer 1: Unsung portion — dark outline + unsung color
        painter.save()
        painter.setClipRect(QRectF(sweep_x, cy - fm.height(), total_w * 2, fm.height() * 3))
        painter.setPen(QPen(OUTLINE_COLOR_UNSUNG, OUTLINE_WIDTH,
                           Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(self._color_unsong))
        painter.drawPath(path)
        painter.restore()

        # Layer 2: Sung portion — white outline + sung color
        painter.save()
        painter.setClipRect(QRectF(sx - 2, cy - fm.height(), sweep_x - sx + 2, fm.height() * 3))
        painter.setPen(QPen(OUTLINE_COLOR_SUNG, OUTLINE_WIDTH,
                           Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(self._color_sung))
        painter.drawPath(path)
        painter.restore()

    def _draw_waiting_line(self, painter: QPainter, text: str, font: QFont,
                          x_anchor: float, cy: float, align_left: bool = True):
        """Draw the waiting (next) line with subdued style."""
        painter.setFont(font)
        fm = QFontMetrics(font)
        total_w = fm.horizontalAdvance(text)
        sx = x_anchor if align_left else (x_anchor - total_w)
        ty = cy + fm.ascent() / 2
        path = QPainterPath()
        path.addText(sx, ty, font, text)
        painter.setPen(QPen(OUTLINE_COLOR_NEXT, OUTLINE_WIDTH - 1,
                           Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(200, 200, 200, 180)))
        painter.drawPath(path)

    def _draw_outlined_text(self, painter: QPainter, text: str, font: QFont,
                           cx: float, cy: float,
                           fill: QColor, outline: QColor):
        painter.setFont(font)
        fm = QFontMetrics(font)
        x = cx - fm.horizontalAdvance(text) / 2
        path = QPainterPath()
        path.addText(x, cy + fm.ascent() / 2, font, text)
        painter.setPen(QPen(outline, OUTLINE_WIDTH - 1,
                           Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(fill))
        painter.drawPath(path)

    def _draw_status(self, painter: QPainter, text: str):
        if not text:
            return
        c = QColor(180, 180, 180, 180)
        self._draw_outlined_text(painter, text, self._font_status,
                                self.width() / 2, self.height() / 2,
                                c, OUTLINE_COLOR_UNSUNG)

    # ── Drag ──

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self._is_locked:
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_pos and not self._is_locked:
            self.move(event.globalPos() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        if self._drag_pos:
            self._drag_pos = None
            self._save()

    def showEvent(self, event):
        super().showEvent(event)
        # Apply click-through after window is shown
        QTimer.singleShot(100, lambda: self._apply_click_through(True))


# ─── Main ──────────────────────────────────────────────────────

def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    monitor = MediaMonitor()
    monitor.start()

    overlay = KaraokeOverlay(monitor)
    overlay.show()

    # --demo flag: auto-start demo mode
    if "--demo" in sys.argv:
        QTimer.singleShot(500, overlay._toggle_demo)

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
