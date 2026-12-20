#!/usr/bin/env python3
"""
gettube-gui.py (v2.5.5) - Standalone PyQt6 desktop downloader for YouTube,
YouTube Music, and hierarchical Channel Backups powered by yt-dlp + optional aria2c.
Features expandable QTreeWidget playlists for both Channel and Playlist modes,
lazy/progressive video loading, clickable '✓ Title / Playlist' header for Select All/None,
tri-state per-video checkboxes, live total selected size, Preview button,
auto-https URL normalization, collapsible Download Settings (▲/▼),
live progress/speed updates, Unicode/Arabic-safe MP3 handling, post-verification
archive saving, Force (Retry) with Parallel support, Pause/Resume, collapsible
Events drawer, and --install checks.
"""

__version__ = "2.5.5"

import os
import re
import shutil
import stat
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

APP_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect x="8" y="22" width="112" height="84" rx="22" ry="22" fill="#FF0000"/>
  <path d="M56 42h16v26h14L64 90 42 68h14V42z" fill="#FFFFFF"/>
</svg>
"""


def check_missing_deps() -> List[Tuple[str, str]]:
    """Check required dependencies; return list of (name, reason)."""
    missing = []
    try:
        import PyQt6  # noqa: F401
    except ImportError:
        missing.append(("PyQt6", "Required for the GUI window"))

    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        missing.append(("yt-dlp", "Required to fetch and download videos"))

    if not shutil.which("ffmpeg"):
        missing.append(("ffmpeg", "Required to merge video/audio (4K/1080p) and convert MP3"))

    return missing


def detect_install_hint(missing_names: List[str]) -> str:
    """Return the right install command for Arch, Debian/Ubuntu, or Fedora."""
    if shutil.which("pacman"):
        pkg_map = {"PyQt6": "python-pyqt6", "yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg"}
        pkgs = " ".join(pkg_map[m] for m in missing_names if m in pkg_map)
        return f"sudo pacman -S {pkgs}"
    if shutil.which("apt"):
        pkg_map = {"PyQt6": "python3-pyqt6", "yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg"}
        pkgs = " ".join(pkg_map[m] for m in missing_names if m in pkg_map)
        return f"sudo apt install {pkgs}"
    if shutil.which("dnf"):
        pkg_map = {"PyQt6": "python3-pyqt6", "yt-dlp": "yt-dlp", "ffmpeg": "ffmpeg"}
        pkgs = " ".join(pkg_map[m] for m in missing_names if m in pkg_map)
        return f"sudo dnf install {pkgs}"
    return "pip install PyQt6 yt-dlp   (and install ffmpeg via your package manager)"


def install_desktop_app() -> None:
    """Install gettube-gui, its SVG icon, and .desktop entry into ~/.local (no sudo needed)."""
    src = Path(__file__).resolve()
    bin_dir = Path.home() / ".local" / "bin"
    icon_dir = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    app_dir = Path.home() / ".local" / "share" / "applications"

    bin_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)
    app_dir.mkdir(parents=True, exist_ok=True)

    target_bin = bin_dir / "gettube-gui"
    target_icon = icon_dir / "gettube-gui.svg"
    target_desktop = app_dir / "gettube-gui.desktop"

    shutil.copy2(src, target_bin)
    target_bin.chmod(target_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    target_icon.write_text(APP_ICON_SVG, encoding="utf-8")

    desktop_content = f"""[Desktop Entry]
Type=Application
Name=gettube
GenericName=YouTube Downloader
Comment=Download videos, playlists, audio, and channel backups from YouTube
Exec={target_bin}
Icon={target_icon}
Terminal=false
Categories=Network;AudioVideo;
StartupWMClass=gettube-gui
StartupNotify=true
"""
    target_desktop.write_text(desktop_content, encoding="utf-8")

    print(f"✔ Installed script : {target_bin}")
    print(f"✔ Installed icon   : {target_icon}")
    print(f"✔ Installed menu   : {target_desktop}")

    missing = check_missing_deps()
    if missing:
        names = [m[0] for m in missing]
        cmd = detect_install_hint(names)
        print("\n[!] Error: Missing required dependencies:")
        for name, reason in missing:
            print(f"    - {name}: {reason}")
        print(f"\nPlease install them by running:\n    {cmd}\n")
        sys.exit(1)

    print("✔ All required dependencies are installed.")
    print("Note: 'gettube' should now appear in your application menu.")
    sys.exit(0)


if "--install" in sys.argv:
    install_desktop_app()

try:
    from PyQt6.QtCore import QByteArray, QObject, Qt, QTimer, QUrl, pyqtSignal
    from PyQt6.QtGui import QDesktopServices, QIcon, QPixmap
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPlainTextEdit,
        QProgressBar,
        QPushButton,
        QSpinBox,
        QTreeWidget,
        QTreeWidgetItem,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    print("Error: PyQt6 is not installed.")
    print("  Arch Linux   : sudo pacman -S python-pyqt6")
    print("  Debian/Ubuntu: sudo apt install python3-pyqt6")
    print("  Fedora       : sudo dnf install python3-pyqt6")
    sys.exit(1)

try:
    import yt_dlp
except ImportError:
    yt_dlp = None


# ── Custom Signals ───────────────────────────────────────────────────────────

class DownloadPaused(Exception):
    pass


class DownloadCancelled(Exception):
    pass


class WorkerSignals(QObject):
    log = pyqtSignal(str)
    status = pyqtSignal(str)
    # key, title, size_str, pct(-1=keep), speed, status_str, state
    row_update = pyqtSignal(str, str, str, int, str, str, str)
    finished = pyqtSignal(bool, bool, int)  # paused, cancelled, failures
    # Lazy preview signals
    channel_skeleton = pyqtSignal(int, str, list)      # gen, ch_name, group_shells
    group_loaded = pyqtSignal(int, str, list)          # gen, group_tag, items
    flat_preview = pyqtSignal(int, str, str, list)     # gen, kind('playlist'|'video'|'error'), name, entries


# ── Helpers ──────────────────────────────────────────────────────────────────

def normalize_url(raw: str) -> str:
    """Prepend https:// if the user pasted a URL starting with www. or a bare YouTube domain."""
    url = raw.strip()
    if not url:
        return ""
    if re.match(r"^https?://", url, re.IGNORECASE):
        return url
    if re.match(r"^(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/", url, re.IGNORECASE) or url.lower().startswith("www."):
        return f"https://{url}"
    return url


def sanitize(name: str, max_len: int = 80, fallback: str = "Untitled") -> str:
    if not name:
        return fallback
    cleaned = re.sub(r'[\u200b-\u200f\u202a-\u202e\u2066-\u2069]', "", name)
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().strip(".")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip().strip(".")
    return cleaned if cleaned else fallback


def fmt_speed(bps: Optional[float]) -> str:
    if not bps or bps <= 0:
        return "0.0 B/s"
    for unit in ("B/s", "KiB/s", "MiB/s", "GiB/s"):
        if bps < 1024.0 or unit == "GiB/s":
            return f"{bps:.1f} {unit}"
        bps /= 1024.0
    return "0.0 B/s"


def fmt_bytes(size: Optional[float]) -> str:
    if not size or size <= 0:
        return "—"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024.0 or unit == "TiB":
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return "—"


def is_yt_music(url: str) -> bool:
    return "music.youtube.com" in url.lower()


def is_channel_url(url: str) -> bool:
    return bool(re.search(r"youtube\.com/(@|channel/|c/|user/)", url, re.IGNORECASE))


def is_playlist_url(url: str) -> bool:
    return "list=" in url.lower() and "/playlist" in url.lower()


def format_index_ranges(indices: List[int]) -> str:
    if not indices:
        return ""
    nums = sorted(set(indices))
    ranges = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = n
    ranges.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(ranges)


def parse_index_ranges(spec: str) -> set:
    res = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            if bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                a, b = int(bounds[0].strip()), int(bounds[1].strip())
                if a <= b:
                    res.update(range(a, b + 1))
        elif part.isdigit():
            res.add(int(part))
    return res


def base_channel_url(raw_url: str) -> str:
    parsed = urlparse(normalize_url(raw_url))
    path = parsed.path.rstrip("/")
    path = re.sub(
        r"/(videos|shorts|streams|playlists|featured|community)$",
        "",
        path,
        flags=re.IGNORECASE,
    )
    return f"{parsed.scheme or 'https'}://{parsed.netloc or 'www.youtube.com'}{path}"


def build_format(quality: str, audio_only: bool) -> str:
    if audio_only:
        return "bestaudio/best"
    q = quality.lower().strip()
    if q == "best":
        return "bestvideo+bestaudio/best"
    if q == "worst":
        return "worstvideo+worstaudio/worst"
    if q.isdigit():
        return (
            f"bestvideo[height<={q}]+bestaudio/"
            f"bestvideo[width<={q}][height>{q}]+bestaudio/"
            f"best[height<={q}]/best"
        )
    return "bestvideo+bestaudio/best"


def estimate_bytes_by_quality(duration_sec: float, quality: str, audio_only: bool) -> int:
    if not duration_sec or duration_sec <= 0:
        return 0
    if audio_only:
        return int((192 * 1000 / 8.0) * duration_sec)
    q = quality.lower().strip()
    bitrate_kbps = {
        "2160": 14000,
        "1440": 7500,
        "1080": 3200,
        "720": 1600,
        "480": 900,
        "360": 500,
        "worst": 250,
        "best": 4500,
    }.get(q, 3200)
    return int((bitrate_kbps * 1000 / 8.0) * duration_sec)


def extract_stream_size(info: Dict[str, Any], quality: str = "best", audio_only: bool = False) -> int:
    dur = float(info.get("duration") or 0)
    size = info.get("filesize") or info.get("filesize_approx") or 0
    if size and size > 0:
        return int(size)
    req = info.get("requested_formats") or []
    if req:
        total = 0
        for fmt in req:
            fs = fmt.get("filesize") or fmt.get("filesize_approx") or 0
            if not fs and dur > 0:
                tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr") or 0
                if tbr > 0:
                    fs = (tbr * 1000 / 8.0) * dur
            total += int(fs)
        if total > 0:
            return total
    tbr = info.get("tbr") or info.get("vbr") or info.get("abr") or 0
    if tbr > 0 and dur > 0:
        return int((tbr * 1000 / 8.0) * dur)
    return estimate_bytes_by_quality(dur, quality, audio_only)


def disk_bytes(item_dir: Path, base_name: str) -> int:
    total = 0
    try:
        for p in item_dir.iterdir():
            if (
                p.is_file()
                and p.name.startswith(base_name)
                and not p.name.endswith((".aria2", ".txt", ".jpg", ".webp", ".png"))
            ):
                total += p.stat().st_size
    except OSError:
        pass
    return total


def load_archive(archive_file: Path) -> set:
    ids = set()
    if archive_file.is_file():
        try:
            for line in archive_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.strip().split()
                if len(parts) >= 2:
                    ids.add(parts[1])
        except OSError:
            pass
    return ids


def save_to_archive(archive_file: Path, vid_id: str) -> None:
    """Append a video ID to the archive ONLY after verified completion."""
    if not vid_id or vid_id == "N/A":
        return
    try:
        with archive_file.open("a", encoding="utf-8") as f:
            f.write(f"youtube {vid_id}\n")
    except OSError:
        pass


def make_app_icon() -> QIcon:
    pixmap = QPixmap()
    pixmap.loadFromData(QByteArray(APP_ICON_SVG.encode("utf-8")), "SVG")
    return QIcon(pixmap)


class QuietLogger:
    def __init__(self, log_fn):
        self.log_fn = log_fn

    def debug(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        clean = msg.replace("ERROR:", "").strip()
        self.log_fn(f"[Error] {clean}")


# ── Custom Drag-and-Drop LineEdits ───────────────────────────────────────────

class DropPathEdit(QLineEdit):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            path = Path(urls[0].toLocalFile())
            if path.is_dir():
                self.setText(str(path))
            elif path.is_file():
                self.setText(str(path.parent))
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class DropUrlEdit(QLineEdit):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        md = event.mimeData()
        if md.hasUrls():
            self.setText(md.urls()[0].toString().strip())
            event.acceptProposedAction()
        elif md.hasText():
            self.setText(md.text().strip())
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


# ── Main PyQt6 Window ────────────────────────────────────────────────────────

class GetTubeWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"gettube v{__version__}")
        self.setWindowIcon(make_app_icon())
        self.resize(1020, 680)
        self.setMinimumSize(840, 560)

        self.signals = WorkerSignals()
        self.signals.log.connect(self._append_log)
        self.signals.status.connect(self.set_status_text)
        self.signals.row_update.connect(self._upsert_row)
        self.signals.finished.connect(self._on_worker_finished)
        self.signals.channel_skeleton.connect(self._on_channel_skeleton)
        self.signals.group_loaded.connect(self._on_group_loaded)
        self.signals.flat_preview.connect(self._on_flat_preview)

        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.worker_thread: Optional[threading.Thread] = None
        self.active_cfg: Optional[Dict[str, Any]] = None

        self.item_map: Dict[str, QTreeWidgetItem] = {}       # key -> QTreeWidgetItem
        self.preview_groups: Dict[str, Dict[str, Any]] = {}  # group_tag -> shell/data
        self.video_meta: Dict[str, Dict[str, Any]] = {}      # video_key -> item metadata
        self._syncing = False
        self._all_selected = True
        self._last_preview_key = ""
        self._preview_gen = 0
        self._lazy_priority_queue: List[str] = []
        self._lazy_lock = threading.Lock()
        self._archive_lock = threading.Lock()

        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(650)
        self.preview_timer.timeout.connect(self._trigger_preview)

        self._build_ui()
        self._check_startup_deps()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(10)

        # URL Group with Paste + Preview buttons
        url_group = QGroupBox("Target URL (Video, Playlist, YouTube Music, or Channel)")
        url_outer = QVBoxLayout(url_group)
        url_outer.setSpacing(4)

        url_layout = QHBoxLayout()
        self.url_edit = DropUrlEdit()
        self.url_edit.setPlaceholderText("Paste or drag a YouTube URL here (https:// or www.)...")
        self.url_edit.textChanged.connect(self._on_url_changed)

        paste_btn = QPushButton("Paste")
        paste_btn.clicked.connect(self._paste_url)

        preview_btn = QPushButton("Preview")
        preview_btn.setToolTip("Refresh list based on current URL and options")
        preview_btn.clicked.connect(self._force_preview)

        url_layout.addWidget(self.url_edit, 1)
        url_layout.addWidget(paste_btn)
        url_layout.addWidget(preview_btn)
        url_outer.addLayout(url_layout)

        self.channel_badge = QLabel("")
        self.channel_badge.setStyleSheet("color: #1565c0; font-weight: bold; padding-left: 2px;")
        self.channel_badge.setVisible(False)
        url_outer.addWidget(self.channel_badge)

        main_layout.addWidget(url_group)

        # Settings Group (with elegant collapse toggle ▲ / ▼)
        opt_group = QGroupBox("Download Settings")
        opt_outer = QVBoxLayout(opt_group)
        opt_outer.setContentsMargins(10, 8, 10, 8)
        opt_outer.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        top_row.addWidget(QLabel("Mode:"))
        self.mode_cb = QComboBox()
        self.mode_cb.addItems(["video", "playlist", "channel"])
        self.mode_cb.currentTextChanged.connect(self._on_mode_change)
        top_row.addWidget(self.mode_cb, 1)

        top_row.addWidget(QLabel("Channel Type:"))
        self.type_cb = QComboBox()
        self.type_cb.addItems(["videos", "shorts", "all"])
        self.type_cb.setEnabled(False)
        self.type_cb.currentTextChanged.connect(lambda _: self._schedule_preview())
        top_row.addWidget(self.type_cb, 1)

        top_row.addWidget(QLabel("Quality:"))
        self.quality_cb = QComboBox()
        self.quality_cb.setEditable(True)
        self.quality_cb.addItems(["best", "2160", "1440", "1080", "720", "480", "360", "worst"])
        self.quality_cb.currentTextChanged.connect(lambda _: self._schedule_preview())
        top_row.addWidget(self.quality_cb, 1)

        self.settings_toggle_btn = QPushButton("▲")
        self.settings_toggle_btn.setCheckable(True)
        self.settings_toggle_btn.setChecked(False)
        self.settings_toggle_btn.setFixedSize(28, 28)
        self.settings_toggle_btn.setFlat(True)
        self.settings_toggle_btn.setToolTip("Minimize settings")
        self.settings_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_toggle_btn.setStyleSheet(
            "QPushButton { font-size: 11px; border-radius: 4px; }"
            "QPushButton:hover { background-color: palette(midlight); }"
        )
        self.settings_toggle_btn.toggled.connect(self._toggle_settings_panel)
        top_row.addWidget(self.settings_toggle_btn)

        opt_outer.addLayout(top_row)

        self.extra_opts_widget = QWidget()
        grid = QGridLayout(self.extra_opts_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)

        grid.addWidget(QLabel("Save To:"), 0, 0)
        self.dest_edit = DropPathEdit(str(Path.home() / "Videos"))
        self.dest_edit.setPlaceholderText("Choose or drag a folder here...")
        grid.addWidget(self.dest_edit, 0, 1, 1, 3)

        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_dir)
        grid.addWidget(browse_btn, 0, 4)

        open_btn = QPushButton("Open Folder")
        open_btn.clicked.connect(self._open_dest_folder)
        grid.addWidget(open_btn, 0, 5)

        grid.addWidget(QLabel("Parallel:"), 1, 0)
        self.jobs_spin = QSpinBox()
        self.jobs_spin.setRange(1, 10)
        self.jobs_spin.setValue(2)
        grid.addWidget(self.jobs_spin, 1, 1)

        grid.addWidget(QLabel("Connections:"), 1, 2)
        self.conn_spin = QSpinBox()
        self.conn_spin.setRange(1, 16)
        self.conn_spin.setValue(4)
        grid.addWidget(self.conn_spin, 1, 3)

        grid.addWidget(QLabel("Items:"), 1, 4)
        self.items_edit = QLineEdit()
        self.items_edit.setPlaceholderText("e.g. 1-5,8")
        self.items_edit.textEdited.connect(self._on_items_text_edited)
        grid.addWidget(self.items_edit, 1, 5)

        grid.addWidget(QLabel("Cookies:"), 2, 0)
        self.cookies_cb = QComboBox()
        self.cookies_cb.addItems(["None", "firefox", "chrome", "brave", "edge", "chromium"])
        grid.addWidget(self.cookies_cb, 2, 1)

        hint_lbl = QLabel("Leave Cookies on 'None' unless a video requires sign-in / age verification.")
        hint_lbl.setStyleSheet("color: gray;")
        grid.addWidget(hint_lbl, 2, 2, 1, 4)

        chk_layout = QHBoxLayout()
        self.audio_chk = QCheckBox("Audio Only (MP3)")
        self.audio_chk.toggled.connect(lambda _: self._schedule_preview())
        self.number_chk = QCheckBox("Numbering")
        self.number_chk.setChecked(True)
        self.desc_chk = QCheckBox("Descriptions (.txt)")
        self.cover_chk = QCheckBox("Embed Cover")
        self.cover_chk.setChecked(True)
        self.archive_chk = QCheckBox("Use Archive")
        self.archive_chk.setChecked(True)
        self.subfolder_chk = QCheckBox("Create Subfolders")
        self.subfolder_chk.setChecked(True)
        self.force_chk = QCheckBox("Force (Retry)")
        self.force_chk.setToolTip(
            "Keep retrying failed downloads every 3 seconds until they succeed (works with Parallel)"
        )

        for chk in (
            self.audio_chk,
            self.number_chk,
            self.desc_chk,
            self.cover_chk,
            self.archive_chk,
            self.subfolder_chk,
            self.force_chk,
        ):
            chk_layout.addWidget(chk)
        chk_layout.addStretch(1)
        grid.addLayout(chk_layout, 3, 0, 1, 6)

        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        opt_outer.addWidget(self.extra_opts_widget)
        main_layout.addWidget(opt_group)

        # Action Buttons Bar
        btn_layout = QHBoxLayout()
        self.start_btn = QPushButton("Start Download")
        self.start_btn.setDefault(True)
        self.start_btn.setMinimumHeight(34)
        self.start_btn.clicked.connect(self._start_download)

        self.pause_btn = QPushButton("Pause")
        self.pause_btn.setEnabled(False)
        self.pause_btn.setMinimumHeight(34)
        self.pause_btn.clicked.connect(self._toggle_pause)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setMinimumHeight(34)
        self.cancel_btn.clicked.connect(self._cancel_download)

        clear_btn = QPushButton("Clear List")
        clear_btn.setMinimumHeight(34)
        clear_btn.clicked.connect(lambda: self._clear_tree(keep_items=False))

        self.status_lbl = QLabel("Ready")
        font = self.status_lbl.font()
        font.setBold(True)
        self.status_lbl.setFont(font)

        self.log_toggle_btn = QPushButton("Events ▼")
        self.log_toggle_btn.setCheckable(True)
        self.log_toggle_btn.setChecked(False)
        self.log_toggle_btn.setMinimumHeight(34)
        self.log_toggle_btn.toggled.connect(self._toggle_log_panel)

        btn_layout.addWidget(self.start_btn)
        btn_layout.addWidget(self.pause_btn)
        btn_layout.addWidget(self.cancel_btn)
        btn_layout.addWidget(clear_btn)
        btn_layout.addStretch(1)
        btn_layout.addWidget(self.status_lbl)
        btn_layout.addWidget(self.log_toggle_btn)
        main_layout.addLayout(btn_layout)

        # Expandable Downloads Tree (clickable '✓ Title / Playlist' header acts as Select All/None)
        self.tree_group = QGroupBox("Downloads — Selected Est. Size: —")
        tree_layout = QVBoxLayout(self.tree_group)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["✓  Title / Playlist", "Est. Size", "Progress", "Avg Speed", "Status"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.itemChanged.connect(self._on_tree_item_changed)
        self.tree.itemExpanded.connect(self._on_tree_item_expanded)

        header = self.tree.header()
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._on_header_clicked)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(1, 95)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(2, 130)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(3, 105)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(4, 155)

        tree_layout.addWidget(self.tree)
        main_layout.addWidget(self.tree_group, 1)

        # Collapsible Events / Log Drawer
        self.log_group = QGroupBox("Events")
        log_layout = QVBoxLayout(self.log_group)
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumHeight(140)
        log_layout.addWidget(self.log_edit)
        self.log_group.setVisible(False)
        main_layout.addWidget(self.log_group)

    def _toggle_log_panel(self, visible: bool) -> None:
        self.log_group.setVisible(visible)
        self.log_toggle_btn.setText("Events ▲" if visible else "Events ▼")

    def _toggle_settings_panel(self, minimized: bool) -> None:
        self.extra_opts_widget.setVisible(not minimized)
        self.settings_toggle_btn.setText("▼" if minimized else "▲")
        self.settings_toggle_btn.setToolTip("Expand settings" if minimized else "Minimize settings")

    def _on_header_clicked(self, logical_index: int) -> None:
        if logical_index != 0 or self.tree.topLevelItemCount() == 0:
            return
        self._all_selected = not self._all_selected
        self._toggle_select_all(self._all_selected)
        symbol = "✓" if self._all_selected else "☐"
        self.tree.headerItem().setText(0, f"{symbol}  Title / Playlist")

    def _toggle_select_all(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self._syncing = True
        try:
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                if top.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                    top.setCheckState(0, state)
                for c in range(top.childCount()):
                    child = top.child(c)
                    if child.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                        child.setCheckState(0, state)
        finally:
            self._syncing = False
        self._update_total_selected_size()
        if self.mode_cb.currentText() != "channel" and self.tree.topLevelItemCount() > 0:
            self._sync_items_box_from_tree()

    def _sync_items_box_from_tree(self) -> None:
        checked_indices = []
        for key, node in self.item_map.items():
            if key.startswith("#") and node.checkState(0) == Qt.CheckState.Checked:
                raw = key.lstrip("#").strip()
                if raw.isdigit():
                    checked_indices.append(int(raw))
        self._syncing = True
        try:
            self.items_edit.setText(format_index_ranges(checked_indices))
        finally:
            self._syncing = False

    def _on_mode_change(self, mode: str) -> None:
        self.type_cb.setEnabled(mode == "channel")
        self._schedule_preview()

    def _paste_url(self) -> None:
        cb = QApplication.clipboard()
        if cb:
            self.url_edit.setText(normalize_url(cb.text()))

    def _force_preview(self) -> None:
        url = normalize_url(self.url_edit.text())
        if not url:
            QMessageBox.warning(self, "Missing URL", "Please enter a YouTube, YouTube Music, or Channel URL.")
            return
        if url != self.url_edit.text().strip():
            self.url_edit.blockSignals(True)
            self.url_edit.setText(url)
            self.url_edit.blockSignals(False)
        self._last_preview_key = ""
        self.preview_timer.stop()
        self._trigger_preview()

    def _on_url_changed(self, text: str) -> None:
        url = normalize_url(text)
        if not url or not url.startswith(("http://", "https://")):
            self.channel_badge.setVisible(False)
            self.preview_timer.stop()
            return
        if url != text.strip():
            cursor = self.url_edit.cursorPosition()
            self.url_edit.blockSignals(True)
            self.url_edit.setText(url)
            self.url_edit.setCursorPosition(cursor + len("https://"))
            self.url_edit.blockSignals(False)
        if is_channel_url(url) and self.mode_cb.currentText() != "channel":
            self.mode_cb.setCurrentText("channel")
        elif is_playlist_url(url) and self.mode_cb.currentText() == "video":
            self.mode_cb.setCurrentText("playlist")
        self._schedule_preview()

    def _schedule_preview(self) -> None:
        url = normalize_url(self.url_edit.text())
        if url and url.startswith(("http://", "https://")):
            self.preview_timer.start()

    def _update_total_selected_size(self) -> None:
        total_bytes = 0
        selected_count = 0

        if self.preview_groups:
            for i in range(self.tree.topLevelItemCount()):
                top = self.tree.topLevelItem(i)
                tag = top.data(0, Qt.ItemDataRole.UserRole)
                if tag not in self.preview_groups:
                    continue
                if top.checkState(0) == Qt.CheckState.Unchecked:
                    continue
                g = self.preview_groups[tag]
                if not g.get("loaded"):
                    continue
                for c in range(top.childCount()):
                    child = top.child(c)
                    vkey = child.data(0, Qt.ItemDataRole.UserRole)
                    if vkey in self.video_meta and child.checkState(0) == Qt.CheckState.Checked:
                        total_bytes += int(self.video_meta[vkey].get("est_bytes") or 0)
                        selected_count += 1
        else:
            for key, meta in self.video_meta.items():
                item = self.item_map.get(key)
                if item and item.checkState(0) == Qt.CheckState.Checked:
                    total_bytes += int(meta.get("est_bytes") or 0)
                    selected_count += 1

        if selected_count > 0 and total_bytes > 0:
            self.tree_group.setTitle(
                f"Downloads — Selected: {selected_count} item(s) | Est. Size: ~{fmt_bytes(total_bytes)}"
            )
        elif selected_count > 0:
            self.tree_group.setTitle(f"Downloads — Selected: {selected_count} item(s) | Est. Size: —")
        else:
            self.tree_group.setTitle("Downloads — Selected Est. Size: —")

    def _recalc_preview_sizes(self) -> None:
        quality = self.quality_cb.currentText().strip() or "best"
        audio = self.audio_chk.isChecked()
        self._syncing = True
        try:
            for tag, g in self.preview_groups.items():
                if not g.get("loaded"):
                    continue
                total_est = 0
                for idx, it in enumerate(g.get("items", []), start=1):
                    est = estimate_bytes_by_quality(it.get("duration", 0), quality, audio)
                    it["est_bytes"] = est
                    total_est += est
                    vkey = f"{tag}:{idx}"
                    if vkey in self.item_map:
                        self.item_map[vkey].setText(1, f"~{fmt_bytes(est)}" if est > 0 else "—")
                g["est_bytes"] = total_est
                if tag in self.item_map:
                    self.item_map[tag].setText(1, f"~{fmt_bytes(total_est)}" if total_est > 0 else "—")

            pl_total = 0
            for vkey, meta in self.video_meta.items():
                if ":" in vkey:
                    continue
                est = estimate_bytes_by_quality(meta.get("duration", 0), quality, audio)
                meta["est_bytes"] = est
                pl_total += est
                if vkey in self.item_map:
                    self.item_map[vkey].setText(1, f"~{fmt_bytes(est)}" if est > 0 else "—")
            if "PL_ROOT" in self.item_map:
                self.item_map["PL_ROOT"].setText(1, f"~{fmt_bytes(pl_total)}" if pl_total > 0 else "—")
        finally:
            self._syncing = False
        self._update_total_selected_size()

    def _trigger_preview(self) -> None:
        if yt_dlp is None:
            return
        if self.worker_thread and self.worker_thread.is_alive():
            return
        url = normalize_url(self.url_edit.text())
        if not url:
            return
        ch_type = self.type_cb.currentText()
        quality = self.quality_cb.currentText().strip() or "best"
        audio = self.audio_chk.isChecked()

        key = f"{url}|{ch_type}"
        if key == self._last_preview_key:
            self._recalc_preview_sizes()
            return
        self._last_preview_key = key

        self._preview_gen += 1
        gen = self._preview_gen
        with self._lazy_lock:
            self._lazy_priority_queue.clear()

        self.status_lbl.setText("Fetching list...")
        cookie_choice = self.cookies_cb.currentText()
        cookies = None if cookie_choice == "None" else cookie_choice
        threading.Thread(
            target=self._fetch_preview_worker,
            args=(gen, url, ch_type, quality, audio, cookies),
            daemon=True,
        ).start()

    def _fetch_preview_worker(
        self, gen: int, url: str, ch_type: str, quality: str, audio: bool, cookies: Optional[str]
    ) -> None:
        opts: Dict[str, Any] = {
            "extract_flat": "in_playlist",
            "skip_download": True,
            "ignoreerrors": True,
            "quiet": True,
            "extractor_args": {"youtube": {"skip": ["dash", "hls"]}},
            "logger": QuietLogger(self.signals.log.emit),
        }
        if cookies:
            opts["cookiesfrombrowser"] = (cookies,)

        try:
            if is_channel_url(url):
                base = base_channel_url(url)
                ch_name = "Channel"
                shells: List[Dict[str, Any]] = []
                idx_counter = 1

                if ch_type in ("videos", "all"):
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        pl_index_info = ydl.extract_info(f"{base}/playlists", download=False)
                    if gen != self._preview_gen:
                        return
                    if pl_index_info:
                        raw_ch = pl_index_info.get("channel") or pl_index_info.get("uploader") or ch_name
                        ch_name = re.sub(
                            r"\s*-\s*(Videos|Shorts|Streams|Playlists)$", "", raw_ch, flags=re.IGNORECASE
                        ).strip()
                        for pl in pl_index_info.get("entries") or []:
                            if not pl:
                                continue
                            pl_url = pl.get("url") or pl.get("webpage_url")
                            if not pl_url:
                                continue
                            if not pl_url.startswith("http"):
                                pl_url = f"https://www.youtube.com/playlist?list={pl_url}"
                            pl_title = pl.get("title") or "Playlist"
                            tag = f"G{idx_counter:02d}"
                            idx_counter += 1
                            shells.append({
                                "tag": tag,
                                "kind": "playlist",
                                "title": pl_title,
                                "folder": sanitize(pl_title, max_len=80),
                                "url": pl_url,
                                "loaded": False,
                                "items": [],
                                "est_bytes": 0,
                            })

                    tag = f"G{idx_counter:02d}"
                    idx_counter += 1
                    shells.append({
                        "tag": tag,
                        "kind": "general",
                        "title": "General Videos",
                        "folder": "General Videos",
                        "url": f"{base}/videos",
                        "loaded": False,
                        "items": [],
                        "est_bytes": 0,
                    })

                if ch_type in ("shorts", "all"):
                    tag = f"G{idx_counter:02d}"
                    idx_counter += 1
                    shells.append({
                        "tag": tag,
                        "kind": "shorts",
                        "title": "Shorts",
                        "folder": "Shorts",
                        "url": f"{base}/shorts",
                        "loaded": False,
                        "items": [],
                        "est_bytes": 0,
                    })

                self.signals.channel_skeleton.emit(gen, ch_name, shells)

                pending = [s for s in shells]
                playlist_video_ids = set()

                while pending and gen == self._preview_gen:
                    next_shell = None
                    with self._lazy_lock:
                        while self._lazy_priority_queue:
                            prio_tag = self._lazy_priority_queue.pop(0)
                            match = next((s for s in pending if s["tag"] == prio_tag), None)
                            if match:
                                next_shell = match
                                break
                    if next_shell is None:
                        next_shell = pending[0]
                    pending.remove(next_shell)

                    kind = next_shell["kind"]
                    self.signals.status.emit(f"Loading: {next_shell['title']}...")

                    with yt_dlp.YoutubeDL(opts) as ydl:
                        pdata = ydl.extract_info(next_shell["url"], download=False)
                    if gen != self._preview_gen:
                        return

                    items: List[Dict[str, Any]] = []
                    if pdata:
                        for i, e in enumerate(pdata.get("entries") or [], start=1):
                            if not e:
                                continue
                            vid = e.get("id") or ""
                            if kind == "playlist" and vid:
                                playlist_video_ids.add(vid)
                            if kind == "general" and vid and vid in playlist_video_ids:
                                continue
                            dur = float(e.get("duration") or (45 if kind == "shorts" else 0))
                            est = estimate_bytes_by_quality(dur, quality, audio)
                            iurl = e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
                            if not iurl.startswith("http"):
                                iurl = f"https://www.youtube.com/watch?v={iurl}"
                            items.append({
                                "id": vid,
                                "title": e.get("title") or f"Video_{i}",
                                "url": iurl,
                                "duration": dur,
                                "est_bytes": est,
                                "is_short": kind == "shorts",
                            })

                    self.signals.group_loaded.emit(gen, next_shell["tag"], items)

                if gen == self._preview_gen:
                    self.signals.status.emit(f"Channel ready ({len(shells)} section(s))")
                return

            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if gen != self._preview_gen:
                return
            if not info:
                self.signals.flat_preview.emit(gen, "error", "", [])
                return

            if "entries" in info and info["entries"] is not None:
                entries = []
                for idx, e in enumerate(info["entries"], start=1):
                    if not e:
                        continue
                    dur = float(e.get("duration") or 0)
                    entries.append({
                        "index": e.get("playlist_index") or idx,
                        "title": e.get("title") or f"Video_{idx}",
                        "duration": dur,
                        "est_bytes": estimate_bytes_by_quality(dur, quality, audio),
                    })
                self.signals.flat_preview.emit(gen, "playlist", info.get("title") or "Playlist", entries)
            else:
                dur = float(info.get("duration") or 0)
                est = extract_stream_size(info, quality, audio) if dur >= 0 else 0
                self.signals.flat_preview.emit(
                    gen,
                    "video",
                    info.get("title") or "Video",
                    [{"index": 1, "title": info.get("title") or "Video", "duration": dur, "est_bytes": est}],
                )
        except Exception:
            if gen == self._preview_gen:
                self.signals.flat_preview.emit(gen, "error", "", [])

    def _make_progress_bar(self, value: int = 0) -> QProgressBar:
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(max(0, value))
        bar.setTextVisible(True)
        return bar

    def _on_channel_skeleton(self, gen: int, ch_name: str, shells: list) -> None:
        if gen != self._preview_gen:
            return
        self._clear_tree(keep_items=False)
        self.channel_badge.setText(f"Channel: {ch_name}")
        self.channel_badge.setVisible(True)
        self.items_edit.clear()

        self._syncing = True
        try:
            for g in shells:
                tag = g["tag"]
                self.preview_groups[tag] = g

                node = QTreeWidgetItem(self.tree)
                node.setText(0, g["title"])
                node.setText(1, "—")
                node.setText(3, "-")
                node.setText(4, "Loading list...")
                node.setData(0, Qt.ItemDataRole.UserRole, tag)
                node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
                node.setCheckState(0, Qt.CheckState.Checked)
                node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)

                placeholder = QTreeWidgetItem(node)
                placeholder.setText(0, "Loading videos...")
                placeholder.setDisabled(True)

                self.tree.setItemWidget(node, 2, self._make_progress_bar(0))
                self.item_map[tag] = node
        finally:
            self._syncing = False
        self._all_selected = True
        self.tree.headerItem().setText(0, "✓  Title / Playlist")
        self._update_total_selected_size()

    def _on_group_loaded(self, gen: int, tag: str, items: list) -> None:
        if gen != self._preview_gen or tag not in self.preview_groups or tag not in self.item_map:
            return
        g = self.preview_groups[tag]
        g["loaded"] = True
        g["items"] = items
        quality = self.quality_cb.currentText().strip() or "best"
        audio = self.audio_chk.isChecked()

        total_est = 0
        node = self.item_map[tag]
        parent_state = node.checkState(0)
        default_child_state = (
            Qt.CheckState.Unchecked if parent_state == Qt.CheckState.Unchecked else Qt.CheckState.Checked
        )

        self._syncing = True
        try:
            node.takeChildren()

            for idx, it in enumerate(items, start=1):
                est = estimate_bytes_by_quality(it.get("duration", 0), quality, audio)
                it["est_bytes"] = est
                total_est += est

                vkey = f"{tag}:{idx}"
                child = QTreeWidgetItem(node)
                child.setText(0, f"{idx:03d} - {sanitize(it['title'], max_len=64)}")
                child.setText(1, f"~{fmt_bytes(est)}" if est > 0 else "—")
                child.setText(3, "-")
                child.setText(4, "Ready")
                child.setData(0, Qt.ItemDataRole.UserRole, vkey)
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, default_child_state)

                self.tree.setItemWidget(child, 2, self._make_progress_bar(0))
                self.item_map[vkey] = child
                self.video_meta[vkey] = it

            g["est_bytes"] = total_est
            node.setText(0, f"{g['title']} ({len(items)})")
            node.setText(1, f"~{fmt_bytes(total_est)}" if total_est > 0 else "—")
            node.setText(4, "Ready" if items else "Empty")
            if not items:
                node.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicator)
        finally:
            self._syncing = False
        self._update_total_selected_size()

    def _on_tree_item_expanded(self, item: QTreeWidgetItem) -> None:
        key = item.data(0, Qt.ItemDataRole.UserRole)
        if key in self.preview_groups and not self.preview_groups[key].get("loaded"):
            with self._lazy_lock:
                if key not in self._lazy_priority_queue:
                    self._lazy_priority_queue.insert(0, key)

    def _on_flat_preview(self, gen: int, kind: str, name: str, entries: list) -> None:
        if gen != self._preview_gen:
            return
        if kind == "error":
            self.channel_badge.setVisible(False)
            self.status_lbl.setText("Ready")
            self._update_total_selected_size()
            return

        self._clear_tree(keep_items=False)
        self.channel_badge.setVisible(False)

        self._syncing = True
        try:
            if kind == "playlist":
                parent = QTreeWidgetItem(self.tree)
                parent_key = "PL_ROOT"
                total_est = sum(int(e.get("est_bytes") or 0) for e in entries)
                parent.setText(0, f"{name} ({len(entries)})")
                parent.setText(1, f"~{fmt_bytes(total_est)}" if total_est > 0 else "—")
                parent.setText(3, "-")
                parent.setText(4, "Ready")
                parent.setData(0, Qt.ItemDataRole.UserRole, parent_key)
                parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
                parent.setCheckState(0, Qt.CheckState.Checked)
                self.tree.setItemWidget(parent, 2, self._make_progress_bar(0))
                self.item_map[parent_key] = parent

                for e in entries:
                    idx = e["index"]
                    key = f"#{idx:02d}"
                    child = QTreeWidgetItem(parent)
                    child.setText(0, f"{idx:02d} - {sanitize(e['title'], max_len=64)}")
                    est = e.get("est_bytes") or 0
                    child.setText(1, f"~{fmt_bytes(est)}" if est > 0 else "—")
                    child.setText(3, "-")
                    child.setText(4, "Ready")
                    child.setData(0, Qt.ItemDataRole.UserRole, key)
                    child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    child.setCheckState(0, Qt.CheckState.Checked)

                    self.tree.setItemWidget(child, 2, self._make_progress_bar(0))
                    self.item_map[key] = child
                    self.video_meta[key] = e

                self.items_edit.setText(format_index_ranges([e["index"] for e in entries]))
                self.status_lbl.setText(f"Preview: {len(entries)} video(s)")
            else:
                for e in entries:
                    idx = e["index"]
                    key = f"#{idx:02d}"
                    node = QTreeWidgetItem(self.tree)
                    node.setText(0, f"{idx:02d} - {sanitize(e['title'], max_len=64)}")
                    est = e.get("est_bytes") or 0
                    node.setText(1, f"~{fmt_bytes(est)}" if est > 0 else "—")
                    node.setText(3, "-")
                    node.setText(4, "Ready")
                    node.setData(0, Qt.ItemDataRole.UserRole, key)
                    node.setFlags(node.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    node.setCheckState(0, Qt.CheckState.Checked)

                    self.tree.setItemWidget(node, 2, self._make_progress_bar(0))
                    self.item_map[key] = node
                    self.video_meta[key] = e
                self.items_edit.clear()
                self.status_lbl.setText("Video ready")
        finally:
            self._syncing = False
        self._all_selected = True
        self.tree.headerItem().setText(0, "✓  Title / Playlist")
        self._update_total_selected_size()

    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._syncing or column != 0:
            return
        if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
            return
        self._update_total_selected_size()
        if self.mode_cb.currentText() == "channel":
            return
        self._sync_items_box_from_tree()

    def _on_items_text_edited(self, text: str) -> None:
        if self._syncing or not self.item_map or self.mode_cb.currentText() == "channel":
            return
        selected = parse_index_ranges(text)
        self._syncing = True
        try:
            for key, node in self.item_map.items():
                if key.startswith("#"):
                    raw = key.lstrip("#").strip()
                    if raw.isdigit():
                        idx = int(raw)
                        node.setCheckState(
                            0,
                            Qt.CheckState.Checked if (not text.strip() or idx in selected) else Qt.CheckState.Unchecked,
                        )
        finally:
            self._syncing = False
        self._update_total_selected_size()

    def _browse_dir(self) -> None:
        current = self.dest_edit.text().strip()
        init_dir = str(Path(current).expanduser()) if current and Path(current).expanduser().is_dir() else str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Select Download Folder", init_dir)
        if chosen:
            self.dest_edit.setText(chosen)

    def _open_dest_folder(self) -> None:
        path = Path(self.dest_edit.text().strip() or ".").expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _clear_tree(self, keep_items: bool = False) -> None:
        self._syncing = True
        try:
            self.tree.clear()
            self.item_map.clear()
            self.preview_groups.clear()
            self.video_meta.clear()
            if not keep_items:
                self.items_edit.clear()
        finally:
            self._syncing = False
        self._all_selected = True
        self.tree.headerItem().setText(0, "✓  Title / Playlist")
        self._update_total_selected_size()

    def _append_log(self, msg: str) -> None:
        self.log_edit.appendPlainText(msg)

    def set_status_text(self, text: str) -> None:
        self.status_lbl.setText(text)

    def _upsert_row(
        self, key: str, title: str, size_str: str, pct: int, speed: str, status: str, state: str
    ) -> None:
        prev_sync = self._syncing
        self._syncing = True
        try:
            item = self.item_map.get(key)
            if item is None:
                item = QTreeWidgetItem(self.tree)
                item.setData(0, Qt.ItemDataRole.UserRole, key)
                self.tree.setItemWidget(item, 2, self._make_progress_bar(max(0, pct)))
                self.item_map[key] = item

            if title:
                item.setText(0, title)
            if size_str:
                item.setText(1, size_str)
            bar = self.tree.itemWidget(item, 2)
            if isinstance(bar, QProgressBar) and pct >= 0:
                bar.setValue(min(100, pct))
            if speed:
                item.setText(3, speed)
            if status:
                item.setText(4, status)

            if state == "done":
                item.setForeground(4, Qt.GlobalColor.darkGreen)
            elif state == "fail":
                item.setForeground(4, Qt.GlobalColor.red)
            elif state == "paused":
                item.setForeground(4, Qt.GlobalColor.darkYellow)
            else:
                item.setForeground(4, self.palette().text().color())
        finally:
            self._syncing = prev_sync

    def _check_startup_deps(self) -> None:
        engine = "aria2c + native fallback" if shutil.which("aria2c") else "native"
        self.signals.log.emit(f"gettube v{__version__} (PyQt6) ready — engine: {engine}.")

    def _toggle_pause(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            if not self.pause_event.is_set():
                self.pause_event.set()
                self.pause_btn.setText("Resume")
                self.status_lbl.setText("Paused")
                self.signals.log.emit("Paused — click Resume to continue from where it stopped.")
        elif self.active_cfg:
            self.pause_event.clear()
            self.cancel_event.clear()
            self.pause_btn.setText("Pause")
            self.pause_btn.setEnabled(True)
            self.start_btn.setEnabled(False)
            self.cancel_btn.setEnabled(True)
            self.status_lbl.setText("Resuming...")
            self.signals.log.emit("Resuming download...")
            self.worker_thread = threading.Thread(target=self._run_worker, args=(self.active_cfg,), daemon=True)
            self.worker_thread.start()

    def _cancel_download(self) -> None:
        self.cancel_event.set()
        self.pause_event.clear()
        self.status_lbl.setText("Cancelling...")
        self.signals.log.emit("Cancel requested — stopping.")

    def _selected_channel_groups(self) -> List[Dict[str, Any]]:
        selected = []
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            tag = top.data(0, Qt.ItemDataRole.UserRole)
            if tag not in self.preview_groups:
                continue
            state = top.checkState(0)
            if state == Qt.CheckState.Unchecked:
                continue

            g = dict(self.preview_groups[tag])
            if g.get("loaded"):
                checked_items = []
                for c in range(top.childCount()):
                    child = top.child(c)
                    vkey = child.data(0, Qt.ItemDataRole.UserRole)
                    if vkey in self.video_meta and child.checkState(0) == Qt.CheckState.Checked:
                        item_copy = dict(self.video_meta[vkey])
                        item_copy["_vkey"] = vkey
                        checked_items.append(item_copy)
                g["items"] = checked_items
                if not checked_items:
                    continue
            selected.append(g)

        order = {"playlist": 0, "general": 1, "shorts": 2}
        selected.sort(key=lambda grp: order.get(grp["kind"], 1))
        return selected

    def _start_download(self) -> None:
        if yt_dlp is None:
            QMessageBox.critical(self, "Missing Dependency", "Python module 'yt_dlp' is not installed.")
            return

        url = normalize_url(self.url_edit.text())
        if not url:
            QMessageBox.warning(self, "Missing URL", "Please enter a YouTube, YouTube Music, or Channel URL.")
            return
        if url != self.url_edit.text().strip():
            self.url_edit.blockSignals(True)
            self.url_edit.setText(url)
            self.url_edit.blockSignals(False)

        dest = Path(self.dest_edit.text().strip() or ".").expanduser().resolve()
        dest.mkdir(parents=True, exist_ok=True)

        self.cancel_event.clear()
        self.pause_event.clear()
        self.start_btn.setEnabled(False)
        self.pause_btn.setText("Pause")
        self.pause_btn.setEnabled(True)
        self.cancel_btn.setEnabled(True)
        self.status_lbl.setText("Preparing download...")

        cookie_choice = self.cookies_cb.currentText()
        cfg = {
            "url": url,
            "mode": self.mode_cb.currentText(),
            "ch_type": self.type_cb.currentText(),
            "quality": self.quality_cb.currentText().strip() or "best",
            "dest": dest,
            "jobs": self.jobs_spin.value(),
            "channels": self.conn_spin.value(),
            "items": self.items_edit.text().strip(),
            "cookies": None if cookie_choice == "None" else cookie_choice,
            "audio": self.audio_chk.isChecked(),
            "number": self.number_chk.isChecked(),
            "description": self.desc_chk.isChecked(),
            "no_cover": not self.cover_chk.isChecked(),
            "no_archive": not self.archive_chk.isChecked(),
            "no_subfolder": not self.subfolder_chk.isChecked(),
            "force": self.force_chk.isChecked(),
            "length": 80,
            "channel_name": self.channel_badge.text().replace("Channel:", "").strip() or "Channel",
            "selected_groups": self._selected_channel_groups() if self.mode_cb.currentText() == "channel" else [],
        }
        self.active_cfg = cfg

        self.worker_thread = threading.Thread(target=self._run_worker, args=(cfg,), daemon=True)
        self.worker_thread.start()

    def _on_worker_finished(self, paused: bool, cancelled: bool, failures: int) -> None:
        if paused:
            self.start_btn.setEnabled(True)
            self.pause_btn.setText("Resume")
            self.pause_btn.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            self.status_lbl.setText("Paused")
        else:
            self.start_btn.setEnabled(True)
            self.pause_btn.setText("Pause")
            self.pause_btn.setEnabled(False)
            self.cancel_btn.setEnabled(False)
            if cancelled:
                self.status_lbl.setText("Cancelled")
            elif failures == 0:
                self.status_lbl.setText("Completed ✔")
            else:
                self.status_lbl.setText(f"Done ({failures} failed)")

    def _build_ydl_opts(self, cfg: Dict[str, Any], base_dest: Path, use_aria2: bool = True) -> Dict[str, Any]:
        opts: Dict[str, Any] = {
            "format": build_format(cfg["quality"], cfg["audio"]),
            "ignoreerrors": False,
            "no_mtime": True,
            "continuedl": True,
            "concurrent_fragment_downloads": cfg["channels"],
            "logger": QuietLogger(self.signals.log.emit),
            "noprogress": True,
            "postprocessors": [],
        }
        if cfg.get("cookies"):
            opts["cookiesfrombrowser"] = (cfg["cookies"],)
        else:
            opts["extractor_args"] = {"youtube": {"player_client": ["android", "web"]}}

        # download_archive is intentionally omitted here; IDs are written manually
        # via save_to_archive() ONLY after verified completion (fbytes > 0).

        if cfg["audio"]:
            opts["postprocessors"].append(
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"}
            )
            opts["postprocessors"].append({"key": "FFmpegMetadata"})
        else:
            opts["merge_output_format"] = "mp4"

        if not cfg["no_cover"]:
            opts["writethumbnail"] = True
            opts["postprocessors"].append({"key": "EmbedThumbnail"})

        if use_aria2 and not cfg["audio"] and shutil.which("aria2c") and cfg["channels"] > 1:
            opts["external_downloader"] = "aria2c"
            opts["external_downloader_args"] = {
                "aria2c": [
                    "-c",
                    "-x", str(cfg["channels"]),
                    "-s", str(cfg["channels"]),
                    "-k", "1M",
                    "--summary-interval=0",
                    "--show-console-readout=false",
                    "--console-log-level=error",
                ]
            }
        return opts

    def _run_channel_groups(self, cfg: Dict[str, Any]) -> int:
        groups = cfg["selected_groups"]
        if not groups:
            self.signals.log.emit("[Warning] No channel sections or videos selected.")
            return 0

        base_dest: Path = cfg["dest"]
        ch_folder = sanitize(cfg["channel_name"], max_len=cfg["length"], fallback="Channel")
        ch_root = base_dest if cfg["no_subfolder"] else (base_dest / ch_folder)
        ch_root.mkdir(parents=True, exist_ok=True)
        archive_file = base_dest / ".gettube_archive.txt"
        archived = set() if cfg["no_archive"] else load_archive(archive_file)

        failures = 0
        for g in groups:
            if self.cancel_event.is_set() or self.pause_event.is_set():
                break

            tag = g["tag"]
            kind = g["kind"]
            g_title = g["title"]
            items = [it for it in g.get("items", []) if it["id"] not in archived]
            total = len(items)
            if total == 0:
                self.signals.row_update.emit(tag, "", "", 100, "-", "Up to date", "done")
                self.signals.log.emit(f"[{g_title}] All selected items already in archive.")
                continue

            if cfg["no_subfolder"]:
                target_dir = ch_root
            elif kind == "shorts":
                target_dir = ch_root / "Shorts"
            else:
                target_dir = ch_root / "Videos" / g["folder"]
            target_dir.mkdir(parents=True, exist_ok=True)

            self.signals.status.emit(f"Downloading {g_title} (0/{total})...")
            self.signals.row_update.emit(tag, "", "", 0, "0.0 B/s", f"0/{total}", "active")

            done_count = 0
            g_start = time.monotonic()
            g_bytes = 0
            g_lock = threading.Lock()

            def download_group_item(idx: int, it: Dict[str, Any]) -> bool:
                nonlocal done_count, g_bytes
                vkey = it.get("_vkey")
                attempt = 0

                while not (self.cancel_event.is_set() or self.pause_event.is_set()):
                    safe_t = sanitize(it["title"], max_len=cfg["length"])
                    base_name = f"{idx:03d} - {safe_t}" if cfg["number"] else safe_t
                    has_non_ascii = any(ord(ch) > 127 for ch in str(target_dir / base_name))
                    use_aria2 = (
                        (not cfg["audio"])
                        and (not has_non_ascii)
                        and (shutil.which("aria2c") is not None)
                        and (cfg["channels"] > 1)
                    )

                    opts = self._build_ydl_opts(cfg, base_dest, use_aria2=use_aria2)
                    opts["outtmpl"] = str(target_dir / f"{base_name}.%(ext)s")
                    opts["noplaylist"] = True

                    start_t = time.monotonic()
                    est_total = int(it.get("est_bytes") or 0)
                    stop_mon = threading.Event()

                    if vkey:
                        status_txt = "Downloading" if attempt == 0 else f"Retry #{attempt}..."
                        self.signals.row_update.emit(vkey, "", "", 0, "0.0 B/s", status_txt, "active")

                    def watcher() -> None:
                        while not stop_mon.wait(0.5):
                            if self.cancel_event.is_set() or self.pause_event.is_set():
                                continue
                            cur = disk_bytes(target_dir, base_name)
                            if cur > 0:
                                elapsed = max(time.monotonic() - start_t, 0.1)
                                spd_v = fmt_speed(cur / elapsed)
                                if est_total > 0 and vkey:
                                    pct_v = int(max(0.0, min(99.0, (cur / est_total) * 100.0)))
                                    self.signals.row_update.emit(vkey, "", "", pct_v, spd_v, "Downloading", "active")
                                self.signals.row_update.emit(tag, "", "", -1, spd_v, f"{done_count}/{total}", "active")

                    def hook(d: Dict[str, Any]) -> None:
                        if self.cancel_event.is_set():
                            raise DownloadCancelled()
                        if self.pause_event.is_set():
                            raise DownloadPaused()
                        if d.get("status") == "downloading":
                            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or est_total
                            dl = d.get("downloaded_bytes") or 0
                            elapsed = max(time.monotonic() - start_t, 0.1)
                            spd_v = fmt_speed(dl / elapsed if dl > 0 else 0)
                            if tot > 0 and vkey:
                                pct_v = int(max(0.0, min(99.0, (dl / tot) * 100.0)))
                                self.signals.row_update.emit(vkey, "", "", pct_v, spd_v, "Downloading", "active")
                            self.signals.row_update.emit(tag, "", "", -1, spd_v, f"{done_count}/{total}", "active")

                    opts["progress_hooks"] = [hook]
                    mon_thread = threading.Thread(target=watcher, daemon=True) if use_aria2 else None
                    if mon_thread:
                        mon_thread.start()

                    try:
                        with yt_dlp.YoutubeDL(opts) as ydl:
                            info = ydl.extract_info(it["url"], download=True)
                            if cfg["description"] and isinstance(info, dict):
                                desc = (info.get("description") or "").strip() or "(No description available)"
                                desc_dir = target_dir / "Descriptions"
                                desc_dir.mkdir(parents=True, exist_ok=True)
                                (desc_dir / f"{base_name}.txt").write_text(desc, encoding="utf-8")

                        stop_mon.set()
                        if mon_thread:
                            mon_thread.join(timeout=1.0)

                        fbytes = disk_bytes(target_dir, base_name)
                        if not cfg["no_archive"] and fbytes > 0 and it.get("id"):
                            with self._archive_lock:
                                save_to_archive(archive_file, it["id"])

                        if vkey:
                            self.signals.row_update.emit(vkey, "", fmt_bytes(fbytes), 100, "-", "Done", "done")
                        with g_lock:
                            done_count += 1
                            g_bytes += fbytes
                            pct = int((done_count / total) * 100)
                            elapsed = max(time.monotonic() - g_start, 0.1)
                            spd = fmt_speed(g_bytes / elapsed if g_bytes > 0 else 0)
                            self.signals.row_update.emit(tag, "", "", pct, spd, f"{done_count}/{total}", "active")
                            self.signals.status.emit(f"Downloading {g_title} ({done_count}/{total})...")
                        prefix = "Short" if kind == "shorts" else "Video"
                        self.signals.log.emit(f"[{prefix}] ✔ {g_title} → {it['title']} ({fmt_bytes(fbytes)})")
                        return True
                    except DownloadPaused:
                        stop_mon.set()
                        if vkey:
                            self.signals.row_update.emit(vkey, "", "", -1, "-", "Paused", "paused")
                        return False
                    except DownloadCancelled:
                        stop_mon.set()
                        if vkey:
                            self.signals.row_update.emit(vkey, "", "", -1, "-", "Cancelled", "fail")
                        return False
                    except Exception as exc:
                        stop_mon.set()
                        if mon_thread:
                            mon_thread.join(timeout=1.0)
                        if not cfg.get("force"):
                            if vkey:
                                self.signals.row_update.emit(vkey, "", "", -1, "-", "Failed", "fail")
                            prefix = "Short" if kind == "shorts" else "Video"
                            self.signals.log.emit(f"[{prefix}] ✘ {g_title} → {it['title']}: {exc}")
                            return False
                        attempt += 1
                        if vkey:
                            self.signals.row_update.emit(vkey, "", "", -1, "-", f"Retry #{attempt}...", "paused")
                        self.signals.log.emit(f"[Force] Retry #{attempt} in 3s → {it['title']} ({exc})")
                        if self.cancel_event.wait(3.0) or self.pause_event.is_set():
                            return False

                return False

            jobs = cfg["jobs"] if total > 1 else 1
            if jobs > 1:
                with ThreadPoolExecutor(max_workers=jobs) as ex:
                    futs = [ex.submit(download_group_item, i, it) for i, it in enumerate(items, start=1)]
                    for fut in as_completed(futs):
                        if not fut.result():
                            failures += 1
            else:
                for i, it in enumerate(items, start=1):
                    if self.cancel_event.is_set() or self.pause_event.is_set():
                        break
                    if not download_group_item(i, it):
                        failures += 1

            if self.pause_event.is_set():
                self.signals.row_update.emit(tag, "", "", -1, "-", f"Paused ({done_count}/{total})", "paused")
            elif self.cancel_event.is_set():
                self.signals.row_update.emit(tag, "", "", -1, "-", f"Cancelled ({done_count}/{total})", "fail")
            else:
                elapsed = max(time.monotonic() - g_start, 0.1)
                spd = fmt_speed(g_bytes / elapsed if g_bytes > 0 else 0)
                self.signals.row_update.emit(
                    tag,
                    "",
                    fmt_bytes(g_bytes) if g_bytes > 0 else "",
                    100,
                    spd,
                    f"Done ({done_count}/{total})",
                    "done",
                )

        return failures

    def _resolve_entries(self, cfg: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
        url = cfg["url"]
        mode = cfg["mode"]
        music = is_yt_music(url)
        host = "https://music.youtube.com" if music else "https://www.youtube.com"

        opts: Dict[str, Any] = {
            "extract_flat": "in_playlist",
            "ignoreerrors": True,
            "noplaylist": mode != "playlist",
            "logger": QuietLogger(self.signals.log.emit),
        }
        if cfg.get("cookies"):
            opts["cookiesfrombrowser"] = (cfg["cookies"],)
        if mode == "playlist" and cfg["items"]:
            opts["playlist_items"] = cfg["items"]

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            return "Playlist", []

        if "entries" in info and info["entries"] is not None:
            pl_title = info.get("title") or ("Album" if music else "Playlist")
            res = []
            for idx, e in enumerate(info["entries"], start=1):
                if not e:
                    continue
                iurl = e.get("url") or e.get("webpage_url")
                if iurl and not iurl.startswith("http"):
                    iurl = f"{host}/watch?v={iurl}"
                res.append({
                    "index": e.get("playlist_index") or idx,
                    "id": e.get("id") or "N/A",
                    "title": e.get("title") or f"Track_{idx}",
                    "duration_sec": e.get("duration") or 0,
                    "url": iurl,
                })
            return pl_title, res

        return "Single", [{
            "index": 1,
            "id": info.get("id") or "N/A",
            "title": info.get("title") or "Media",
            "duration_sec": info.get("duration") or 0,
            "url": info.get("webpage_url") or url,
        }]

    def _download_one(
        self,
        entry: Dict[str, Any],
        cfg: Dict[str, Any],
        base_dest: Path,
        target_dir: Path,
        is_batch: bool,
    ) -> bool:
        if self.cancel_event.is_set() or self.pause_event.is_set():
            return False

        idx = entry["index"]
        raw_title = entry["title"]
        url = entry["url"]
        tag = f"#{idx:02d}"
        short = sanitize(raw_title, max_len=52)

        safe_title = sanitize(raw_title, max_len=cfg["length"])
        base_name = f"{idx:02d} - {safe_title}" if cfg["number"] else safe_title
        has_non_ascii = any(ord(ch) > 127 for ch in str(target_dir / base_name))
        use_aria2 = (
            (not cfg["audio"])
            and (not has_non_ascii)
            and (shutil.which("aria2c") is not None)
            and (cfg["channels"] > 1)
        )

        opts = self._build_ydl_opts(cfg, base_dest, use_aria2=use_aria2)
        opts["outtmpl"] = str(target_dir / f"{base_name}.%(ext)s")
        opts["noplaylist"] = True

        self.signals.row_update.emit(tag, f"{idx:02d} - {short}", "", 0, "0.0 B/s", "Downloading", "active")

        start_t = time.monotonic()
        est_total = 0
        stop_mon = threading.Event()
        done_flag = False
        lock = threading.Lock()
        archive_file = base_dest / ".gettube_archive.txt"

        def aria2_watcher() -> None:
            while not stop_mon.wait(0.5):
                if self.cancel_event.is_set() or self.pause_event.is_set() or est_total <= 0:
                    continue
                cur = disk_bytes(target_dir, base_name)
                if cur > 0:
                    elapsed = max(time.monotonic() - start_t, 0.1)
                    pct = int(max(0.0, min(99.0, (cur / est_total) * 100.0)))
                    self.signals.row_update.emit(tag, "", "", pct, fmt_speed(cur / elapsed), "Downloading", "active")

        def hook(d: Dict[str, Any]) -> None:
            nonlocal done_flag
            if self.cancel_event.is_set():
                raise DownloadCancelled()
            if self.pause_event.is_set():
                raise DownloadPaused()

            st = d.get("status")
            if st == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or est_total
                dl = d.get("downloaded_bytes") or 0
                if total > 0:
                    elapsed = max(time.monotonic() - start_t, 0.1)
                    pct = int(max(0.0, min(99.0, (dl / total) * 100.0)))
                    self.signals.row_update.emit(tag, "", "", pct, fmt_speed(dl / elapsed), "Downloading", "active")
            elif st == "finished":
                with lock:
                    if done_flag:
                        return
                    done_flag = True
                stop_mon.set()
                elapsed = max(time.monotonic() - start_t, 0.01)
                tbytes = d.get("total_bytes") or d.get("downloaded_bytes") or disk_bytes(target_dir, base_name)
                self.signals.row_update.emit(
                    tag,
                    "",
                    fmt_bytes(tbytes),
                    100,
                    fmt_speed(tbytes / elapsed if tbytes > 0 else 0),
                    "Done",
                    "done",
                )

        opts["progress_hooks"] = [hook]
        mon_thread: Optional[threading.Thread] = None

        try:
            if use_aria2:
                try:
                    p_opts = dict(opts)
                    p_opts["progress_hooks"] = []
                    with yt_dlp.YoutubeDL(p_opts) as py:
                        pinfo = py.extract_info(url, download=False)
                    if isinstance(pinfo, dict):
                        est_total = extract_stream_size(pinfo, cfg["quality"], cfg["audio"])
                except Exception:
                    est_total = 0
                if est_total > 0:
                    self.signals.row_update.emit(tag, "", f"~{fmt_bytes(est_total)}", -1, "-", "Downloading", "active")
                    mon_thread = threading.Thread(target=aria2_watcher, daemon=True)
                    mon_thread.start()

            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if cfg["description"] and isinstance(info, dict):
                    desc = (info.get("description") or "").strip() or "(No description available)"
                    desc_dir = (target_dir / "Descriptions") if is_batch else target_dir
                    desc_dir.mkdir(parents=True, exist_ok=True)
                    (desc_dir / f"{base_name}.txt").write_text(desc, encoding="utf-8")

            stop_mon.set()
            if mon_thread:
                mon_thread.join(timeout=1.0)

            fbytes = disk_bytes(target_dir, base_name)
            if not cfg["no_archive"] and fbytes > 0 and entry.get("id"):
                with self._archive_lock:
                    save_to_archive(archive_file, entry["id"])

            with lock:
                if not done_flag:
                    done_flag = True
                    elapsed = max(time.monotonic() - start_t, 0.01)
                    self.signals.row_update.emit(
                        tag,
                        "",
                        fmt_bytes(fbytes),
                        100,
                        fmt_speed(fbytes / elapsed if fbytes > 0 else 0),
                        "Done",
                        "done",
                    )
            return True
        except DownloadPaused:
            stop_mon.set()
            if mon_thread:
                mon_thread.join(timeout=1.0)
            self.signals.row_update.emit(tag, "", "", -1, "-", "Paused", "paused")
            return False
        except DownloadCancelled:
            stop_mon.set()
            if mon_thread:
                mon_thread.join(timeout=1.0)
            self.signals.row_update.emit(tag, "", "", -1, "-", "Cancelled", "fail")
            return False
        except Exception as exc:
            stop_mon.set()
            if mon_thread:
                mon_thread.join(timeout=1.0)
            self.signals.row_update.emit(tag, "", "", -1, "-", "Failed", "fail")
            self.signals.log.emit(f"{tag} Failed ({short}): {exc}")
            return False

    def _run_worker(self, cfg: Dict[str, Any]) -> None:
        failures = 0
        try:
            if cfg["mode"] == "channel" and cfg.get("selected_groups"):
                failures = self._run_channel_groups(cfg)
                return

            title, entries = self._resolve_entries(cfg)
            if not entries:
                self.signals.log.emit(
                    "[Error] No downloadable items found. If age-restricted, choose your browser under Cookies."
                )
                self.signals.status.emit("No items found")
                return

            base_dest: Path = cfg["dest"]
            archive_file = base_dest / ".gettube_archive.txt"
            archived = set() if cfg["no_archive"] else load_archive(archive_file)
            entries = [e for e in entries if e["id"] not in archived]
            if not entries:
                self.signals.log.emit("All selected items are already in archive.")
                self.signals.status.emit("Up to date")
                return

            is_batch = cfg["mode"] == "playlist"
            if is_batch and not cfg["no_subfolder"]:
                safe_folder = sanitize(title, max_len=cfg["length"], fallback="Download")
                target_dir = base_dest / safe_folder
                target_dir.mkdir(parents=True, exist_ok=True)
            else:
                target_dir = base_dest

            self.signals.log.emit(f"Found {len(entries)} item(s) — saving to {target_dir}")
            self.signals.status.emit(f"Downloading ({len(entries)} item(s))...")

            def download_with_force(e: Dict[str, Any]) -> bool:
                attempt = 0
                while not (self.cancel_event.is_set() or self.pause_event.is_set()):
                    if self._download_one(e, cfg, base_dest, target_dir, is_batch):
                        return True
                    if not cfg.get("force") or self.cancel_event.is_set() or self.pause_event.is_set():
                        return False
                    attempt += 1
                    tag = f"#{e['index']:02d}"
                    self.signals.row_update.emit(tag, "", "", -1, "-", f"Retry #{attempt}...", "paused")
                    self.signals.log.emit(f"[Force] Retry #{attempt} in 3s → {e['title']}")
                    if self.cancel_event.wait(3.0) or self.pause_event.is_set():
                        return False
                return False

            jobs = cfg["jobs"] if (is_batch and len(entries) > 1) else 1
            if jobs > 1:
                with ThreadPoolExecutor(max_workers=jobs) as ex:
                    futs = [ex.submit(download_with_force, e) for e in entries]
                    for fut in as_completed(futs):
                        if not fut.result():
                            failures += 1
            else:
                for e in entries:
                    if self.cancel_event.is_set() or self.pause_event.is_set():
                        break
                    if not download_with_force(e):
                        failures += 1

            if not self.pause_event.is_set() and not self.cancel_event.is_set():
                if failures == 0:
                    self.signals.log.emit("All downloads completed successfully.")
                else:
                    self.signals.log.emit(f"Finished with {failures} failed/skipped item(s).")
        except Exception as exc:
            self.signals.log.emit(f"[Error] {exc}")
            self.signals.status.emit("Error")
        finally:
            self.signals.finished.emit(self.pause_event.is_set(), self.cancel_event.is_set(), failures)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("gettube")
    app.setDesktopFileName("gettube-gui")
    app.setWindowIcon(make_app_icon())
    win = GetTubeWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
