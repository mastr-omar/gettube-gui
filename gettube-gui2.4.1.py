#!/usr/bin/env python3
"""
gettube-gui.py (v2.4.1) - Standalone PyQt6 desktop downloader for YouTube,
YouTube Music, and hierarchical Channel Backups powered by yt-dlp + optional aria2c.
Features fast parallel channel preview, local size recalculation on quality change,
playlist-grouped channel view (Playlists, General Videos, Shorts), long-form-first
priority, live playlist progress, Pause/Resume, collapsible Events drawer, and
dependency checking during --install only.
"""

__version__ = "2.4.1"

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
        QTableWidget,
        QTableWidgetItem,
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
    # tag, title, size_str, pct(-1=keep), speed, status_str, state
    row_update = pyqtSignal(str, str, str, int, str, str, str)
    finished = pyqtSignal(bool, bool, int)  # paused, cancelled, failures
    # kind ('channel'|'playlist'|'video'|'error'), name, entries
    preview_ready = pyqtSignal(str, str, list)


# ── Helpers ──────────────────────────────────────────────────────────────────

def sanitize(name: str, max_len: int = 80, fallback: str = "Untitled") -> str:
    if not name:
        return fallback
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name)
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
    parsed = urlparse(raw_url.strip())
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
    """Fast heuristic size estimate in bytes when exact filesize metadata is missing."""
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
        self.resize(980, 660)
        self.setMinimumSize(820, 540)

        self.signals = WorkerSignals()
        self.signals.log.connect(self._append_log)
        self.signals.status.connect(self.set_status_text)
        self.signals.row_update.connect(self._upsert_row)
        self.signals.finished.connect(self._on_worker_finished)
        self.signals.preview_ready.connect(self._on_preview_ready)

        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.worker_thread: Optional[threading.Thread] = None
        self.active_cfg: Optional[Dict[str, Any]] = None
        self.row_map: Dict[str, int] = {}
        self.preview_groups: Dict[str, Dict[str, Any]] = {}
        self._syncing_items = False
        self._last_preview_key = ""

        # Debounce timer for automatic URL preview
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

        # URL Group with subtle channel-name badge
        url_group = QGroupBox("Target URL (Video, Playlist, YouTube Music, or Channel)")
        url_outer = QVBoxLayout(url_group)
        url_outer.setSpacing(4)

        url_layout = QHBoxLayout()
        self.url_edit = DropUrlEdit()
        self.url_edit.setPlaceholderText("Paste or drag a YouTube URL here...")
        self.url_edit.textChanged.connect(self._on_url_changed)

        paste_btn = QPushButton("Paste")
        paste_btn.clicked.connect(self._paste_url)

        url_layout.addWidget(self.url_edit, 1)
        url_layout.addWidget(paste_btn)
        url_outer.addLayout(url_layout)

        self.channel_badge = QLabel("")
        self.channel_badge.setStyleSheet("color: #1565c0; font-weight: bold; padding-left: 2px;")
        self.channel_badge.setVisible(False)
        url_outer.addWidget(self.channel_badge)

        main_layout.addWidget(url_group)

        # Settings Group
        opt_group = QGroupBox("Download Settings")
        grid = QGridLayout(opt_group)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)

        # Row 0: Mode, Channel Type, Quality
        grid.addWidget(QLabel("Mode:"), 0, 0)
        self.mode_cb = QComboBox()
        self.mode_cb.addItems(["video", "playlist", "channel"])
        self.mode_cb.currentTextChanged.connect(self._on_mode_change)
        grid.addWidget(self.mode_cb, 0, 1)

        grid.addWidget(QLabel("Channel Type:"), 0, 2)
        self.type_cb = QComboBox()
        self.type_cb.addItems(["videos", "shorts", "all"])
        self.type_cb.setEnabled(False)
        self.type_cb.currentTextChanged.connect(lambda _: self._schedule_preview())
        grid.addWidget(self.type_cb, 0, 3)

        grid.addWidget(QLabel("Quality:"), 0, 4)
        self.quality_cb = QComboBox()
        self.quality_cb.setEditable(True)
        self.quality_cb.addItems(["best", "2160", "1440", "1080", "720", "480", "360", "worst"])
        self.quality_cb.currentTextChanged.connect(lambda _: self._schedule_preview())
        grid.addWidget(self.quality_cb, 0, 5)

        # Row 1: Save To
        grid.addWidget(QLabel("Save To:"), 1, 0)
        self.dest_edit = DropPathEdit(str(Path.home() / "Videos"))
        self.dest_edit.setPlaceholderText("Choose or drag a folder here...")
        grid.addWidget(self.dest_edit, 1, 1, 1, 3)

        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_dir)
        grid.addWidget(browse_btn, 1, 4)

        open_btn = QPushButton("Open Folder")
        open_btn.clicked.connect(self._open_dest_folder)
        grid.addWidget(open_btn, 1, 5)

        # Row 2: Parallel, Connections, Items
        grid.addWidget(QLabel("Parallel:"), 2, 0)
        self.jobs_spin = QSpinBox()
        self.jobs_spin.setRange(1, 10)
        self.jobs_spin.setValue(2)
        grid.addWidget(self.jobs_spin, 2, 1)

        grid.addWidget(QLabel("Connections:"), 2, 2)
        self.conn_spin = QSpinBox()
        self.conn_spin.setRange(1, 16)
        self.conn_spin.setValue(4)
        grid.addWidget(self.conn_spin, 2, 3)

        grid.addWidget(QLabel("Items:"), 2, 4)
        self.items_edit = QLineEdit()
        self.items_edit.setPlaceholderText("e.g. 1-5,8")
        self.items_edit.textEdited.connect(self._on_items_text_edited)
        grid.addWidget(self.items_edit, 2, 5)

        # Row 3: Cookies
        grid.addWidget(QLabel("Cookies:"), 3, 0)
        self.cookies_cb = QComboBox()
        self.cookies_cb.addItems(["None", "firefox", "chrome", "brave", "edge", "chromium"])
        grid.addWidget(self.cookies_cb, 3, 1)

        hint_lbl = QLabel("Leave Cookies on 'None' unless a video requires sign-in / age verification.")
        hint_lbl.setStyleSheet("color: gray;")
        grid.addWidget(hint_lbl, 3, 2, 1, 4)

        # Row 4: Clean Checkboxes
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

        for chk in (
            self.audio_chk,
            self.number_chk,
            self.desc_chk,
            self.cover_chk,
            self.archive_chk,
            self.subfolder_chk,
        ):
            chk_layout.addWidget(chk)
        chk_layout.addStretch(1)
        grid.addLayout(chk_layout, 4, 0, 1, 6)

        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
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
        clear_btn.clicked.connect(lambda: self._clear_table(keep_items=False))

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

        # Downloads Table: #, Title, Size, Progress, Avg Speed, Status
        table_group = QGroupBox("Downloads")
        table_layout = QVBoxLayout(table_group)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["✓  #", "Title / Playlist", "Est. Size", "Progress", "Avg Speed", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.itemChanged.connect(self._on_table_item_changed)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 95)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 130)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(4, 105)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(5, 145)

        table_layout.addWidget(self.table)
        main_layout.addWidget(table_group, 1)

        # Collapsible Events / Log Drawer (hidden by default)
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

    def _on_mode_change(self, mode: str) -> None:
        self.type_cb.setEnabled(mode == "channel")
        self._schedule_preview()

    def _paste_url(self) -> None:
        cb = QApplication.clipboard()
        if cb:
            self.url_edit.setText(cb.text().strip())

    def _on_url_changed(self, text: str) -> None:
        url = text.strip()
        if not url or not url.startswith(("http://", "https://")):
            self.channel_badge.setVisible(False)
            self.preview_timer.stop()
            return
        if is_channel_url(url) and self.mode_cb.currentText() != "channel":
            self.mode_cb.setCurrentText("channel")
        elif is_playlist_url(url) and self.mode_cb.currentText() == "video":
            self.mode_cb.setCurrentText("playlist")
        self._schedule_preview()

    def _schedule_preview(self) -> None:
        url = self.url_edit.text().strip()
        if url and url.startswith(("http://", "https://")):
            self.preview_timer.start()

    def _recalc_preview_sizes(self) -> None:
        """Recalculate Est. Size locally without re-fetching from YouTube."""
        quality = self.quality_cb.currentText().strip() or "best"
        audio = self.audio_chk.isChecked()
        for tag, g in self.preview_groups.items():
            total_est = sum(estimate_bytes_by_quality(it.get("duration", 0), quality, audio) for it in g["items"])
            g["est_bytes"] = total_est
            size_str = f"~{fmt_bytes(total_est)}" if total_est > 0 else "—"
            self.signals.row_update.emit(tag, "", size_str, -1, "-", "Ready", "")

    def _trigger_preview(self) -> None:
        if yt_dlp is None:
            return
        if self.worker_thread and self.worker_thread.is_alive():
            return
        url = self.url_edit.text().strip()
        if not url:
            return
        ch_type = self.type_cb.currentText()
        quality = self.quality_cb.currentText().strip() or "best"
        audio = self.audio_chk.isChecked()

        # Key depends ONLY on URL and channel type — changing quality/audio recalculates locally!
        key = f"{url}|{ch_type}"
        if key == self._last_preview_key:
            if self.preview_groups:
                self._recalc_preview_sizes()
            return
        self._last_preview_key = key

        self.status_lbl.setText("Fetching preview...")
        cookie_choice = self.cookies_cb.currentText()
        cookies = None if cookie_choice == "None" else cookie_choice
        threading.Thread(
            target=self._fetch_preview_worker,
            args=(url, ch_type, quality, audio, cookies),
            daemon=True,
        ).start()

    def _fetch_preview_worker(
        self, url: str, ch_type: str, quality: str, audio: bool, cookies: Optional[str]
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

        def fetch_single_playlist(pl_entry: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], set]:
            pl_url = pl_entry.get("url") or pl_entry.get("webpage_url")
            pl_title = pl_entry.get("title") or "Playlist"
            if not pl_url:
                return None, set()
            if not pl_url.startswith("http"):
                pl_url = f"https://www.youtube.com/playlist?list={pl_url}"
            with yt_dlp.YoutubeDL(opts) as ydl:
                pdata = ydl.extract_info(pl_url, download=False)
            if not pdata:
                return None, set()
            items, ids, total_est = [], set(), 0
            for idx, e in enumerate(pdata.get("entries") or [], start=1):
                if not e:
                    continue
                vid = e.get("id") or ""
                if vid:
                    ids.add(vid)
                dur = float(e.get("duration") or 0)
                est = estimate_bytes_by_quality(dur, quality, audio)
                total_est += est
                iurl = e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
                if not iurl.startswith("http"):
                    iurl = f"https://www.youtube.com/watch?v={iurl}"
                items.append({
                    "id": vid, "title": e.get("title") or f"Video_{idx}",
                    "url": iurl, "duration": dur, "est_bytes": est, "is_short": False,
                })
            if not items:
                return None, ids
            return {
                "kind": "playlist", "title": pl_title,
                "folder": sanitize(pl_title, max_len=80),
                "items": items, "est_bytes": total_est,
            }, ids

        try:
            if is_channel_url(url):
                base = base_channel_url(url)
                ch_name = "Channel"
                groups: List[Dict[str, Any]] = []
                playlist_video_ids = set()

                if ch_type in ("videos", "all"):
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        pl_index_info = ydl.extract_info(f"{base}/playlists", download=False)
                    if pl_index_info:
                        raw_ch = pl_index_info.get("channel") or pl_index_info.get("uploader") or ch_name
                        ch_name = re.sub(r"\s*-\s*(Videos|Shorts|Streams|Playlists)$", "", raw_ch, flags=re.IGNORECASE).strip()
                        pl_entries = [p for p in (pl_index_info.get("entries") or []) if p]
                        # Parallel playlist fetching
                        with ThreadPoolExecutor(max_workers=6) as ex:
                            for grp, ids in ex.map(fetch_single_playlist, pl_entries):
                                playlist_video_ids.update(ids)
                                if grp:
                                    groups.append(grp)

                    with yt_dlp.YoutubeDL(opts) as ydl:
                        v_info = ydl.extract_info(f"{base}/videos", download=False)
                    if v_info:
                        raw_ch = v_info.get("channel") or v_info.get("uploader") or ch_name
                        ch_name = re.sub(r"\s*-\s*(Videos|Shorts|Streams|Playlists)$", "", raw_ch, flags=re.IGNORECASE).strip()
                        general_items, gen_est = [], 0
                        for idx, e in enumerate(v_info.get("entries") or [], start=1):
                            if not e:
                                continue
                            vid = e.get("id") or ""
                            if vid and vid in playlist_video_ids:
                                continue
                            dur = float(e.get("duration") or 0)
                            est = estimate_bytes_by_quality(dur, quality, audio)
                            gen_est += est
                            iurl = e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
                            if not iurl.startswith("http"):
                                iurl = f"https://www.youtube.com/watch?v={iurl}"
                            general_items.append({
                                "id": vid, "title": e.get("title") or f"Video_{idx}",
                                "url": iurl, "duration": dur, "est_bytes": est, "is_short": False,
                            })
                        if general_items:
                            groups.append({
                                "kind": "general", "title": "General Videos",
                                "folder": "General Videos", "items": general_items, "est_bytes": gen_est,
                            })

                if ch_type in ("shorts", "all"):
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        s_info = ydl.extract_info(f"{base}/shorts", download=False)
                    if s_info:
                        raw_ch = s_info.get("channel") or s_info.get("uploader") or ch_name
                        ch_name = re.sub(r"\s*-\s*(Videos|Shorts|Streams|Playlists)$", "", raw_ch, flags=re.IGNORECASE).strip()
                        short_items, short_est = [], 0
                        for idx, e in enumerate(s_info.get("entries") or [], start=1):
                            if not e:
                                continue
                            vid = e.get("id") or ""
                            dur = float(e.get("duration") or 45)
                            est = estimate_bytes_by_quality(dur, quality, audio)
                            short_est += est
                            iurl = e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={vid}"
                            if not iurl.startswith("http"):
                                iurl = f"https://www.youtube.com/watch?v={iurl}"
                            short_items.append({
                                "id": vid, "title": e.get("title") or f"Short_{idx}",
                                "url": iurl, "duration": dur, "est_bytes": est, "is_short": True,
                            })
                        if short_items:
                            groups.append({
                                "kind": "shorts", "title": "Shorts",
                                "folder": "Shorts", "items": short_items, "est_bytes": short_est,
                            })

                self.signals.preview_ready.emit("channel", ch_name, groups)
                return

            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if not info:
                self.signals.preview_ready.emit("error", "", [])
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
                        "est_bytes": estimate_bytes_by_quality(dur, quality, audio),
                    })
                self.signals.preview_ready.emit("playlist", info.get("title") or "Playlist", entries)
            else:
                dur = float(info.get("duration") or 0)
                est = extract_stream_size(info, quality, audio) if dur >= 0 else 0
                self.signals.preview_ready.emit(
                    "video", info.get("title") or "Video",
                    [{"index": 1, "title": info.get("title") or "Video", "est_bytes": est}],
                )
        except Exception:
            self.signals.preview_ready.emit("error", "", [])

    def _on_preview_ready(self, kind: str, name: str, entries: list) -> None:
        if kind == "error":
            self.channel_badge.setVisible(False)
            self.status_lbl.setText("Ready")
            return

        self._clear_table(keep_items=False)
        self.preview_groups.clear()

        if kind == "channel":
            self.channel_badge.setText(f"Channel: {name}")
            self.channel_badge.setVisible(True)
            self._syncing_items = True
            try:
                for i, g in enumerate(entries, start=1):
                    tag = f"#{i:02d}"
                    g["tag"] = tag
                    self.preview_groups[tag] = g
                    count = len(g["items"])
                    label = f"{g['title']} ({count})"
                    self._upsert_row(
                        tag,
                        label,
                        f"~{fmt_bytes(g['est_bytes'])}" if g["est_bytes"] > 0 else "—",
                        0,
                        "-",
                        "Ready",
                        "",
                        checkable=True,
                        checked=True,
                    )
                self.items_edit.clear()
                self.status_lbl.setText(f"Channel ready ({len(entries)} section(s))")
            finally:
                self._syncing_items = False
            return

        self.channel_badge.setVisible(False)
        self._syncing_items = True
        try:
            for e in entries:
                idx = e["index"]
                tag = f"#{idx:02d}"
                short = sanitize(e["title"], max_len=56)
                size_str = f"~{fmt_bytes(e.get('est_bytes'))}" if e.get("est_bytes") else "—"
                self._upsert_row(tag, short, size_str, 0, "-", "Ready", "", checkable=True, checked=True)
            if kind == "playlist":
                self.items_edit.setText(format_index_ranges([e["index"] for e in entries]))
                self.status_lbl.setText(f"Preview: {len(entries)} video(s)")
            else:
                self.items_edit.clear()
                self.status_lbl.setText("Video ready")
        finally:
            self._syncing_items = False

    def _on_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing_items or item.column() != 0:
            return
        if not (item.flags() & Qt.ItemFlag.ItemIsUserCheckable):
            return
        if self.mode_cb.currentText() == "channel":
            return
        checked_indices = []
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 0)
            if cell and cell.checkState() == Qt.CheckState.Checked:
                raw = cell.text().lstrip("#").strip()
                if raw.isdigit():
                    checked_indices.append(int(raw))
        self._syncing_items = True
        try:
            self.items_edit.setText(format_index_ranges(checked_indices))
        finally:
            self._syncing_items = False

    def _on_items_text_edited(self, text: str) -> None:
        if self._syncing_items or self.table.rowCount() == 0 or self.mode_cb.currentText() == "channel":
            return
        selected = parse_index_ranges(text)
        self._syncing_items = True
        try:
            for row in range(self.table.rowCount()):
                cell = self.table.item(row, 0)
                if not cell or not (cell.flags() & Qt.ItemFlag.ItemIsUserCheckable):
                    continue
                raw = cell.text().lstrip("#").strip()
                if raw.isdigit():
                    idx = int(raw)
                    cell.setCheckState(
                        Qt.CheckState.Checked if (not text.strip() or idx in selected) else Qt.CheckState.Unchecked
                    )
        finally:
            self._syncing_items = False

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

    def _clear_table(self, keep_items: bool = False) -> None:
        self._syncing_items = True
        try:
            self.table.setRowCount(0)
            self.row_map.clear()
            self.preview_groups.clear()
            if not keep_items:
                self.items_edit.clear()
        finally:
            self._syncing_items = False

    def _append_log(self, msg: str) -> None:
        self.log_edit.appendPlainText(msg)

    def set_status_text(self, text: str) -> None:
        self.status_lbl.setText(text)

    def _upsert_row(
        self,
        tag: str,
        title: str,
        size_str: str,
        pct: int,
        speed: str,
        status: str,
        state: str,
        checkable: bool = False,
        checked: bool = True,
    ) -> None:
        prev_sync = self._syncing_items
        self._syncing_items = True
        try:
            if tag not in self.row_map:
                row = self.table.rowCount()
                self.table.insertRow(row)
                self.row_map[tag] = row

                id_item = QTableWidgetItem(tag)
                id_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if checkable:
                    id_item.setFlags(id_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    id_item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                self.table.setItem(row, 0, id_item)

                self.table.setItem(row, 1, QTableWidgetItem(title))

                sz_item = QTableWidgetItem(size_str)
                sz_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 2, sz_item)

                bar = QProgressBar()
                bar.setRange(0, 100)
                bar.setValue(max(0, pct))
                bar.setTextVisible(True)
                self.table.setCellWidget(row, 3, bar)

                spd_item = QTableWidgetItem(speed)
                spd_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 4, spd_item)

                st_item = QTableWidgetItem(status)
                st_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 5, st_item)
            else:
                row = self.row_map[tag]
                if title:
                    self.table.item(row, 1).setText(title)
                if size_str:
                    self.table.item(row, 2).setText(size_str)
                bar = self.table.cellWidget(row, 3)
                if isinstance(bar, QProgressBar) and pct >= 0:
                    bar.setValue(min(100, pct))
                self.table.item(row, 4).setText(speed)
                self.table.item(row, 5).setText(status)

            st_item = self.table.item(row, 5)
            if state == "done":
                st_item.setForeground(Qt.GlobalColor.darkGreen)
            elif state == "fail":
                st_item.setForeground(Qt.GlobalColor.red)
            elif state == "paused":
                st_item.setForeground(Qt.GlobalColor.darkYellow)
            else:
                st_item.setForeground(self.palette().text().color())
        finally:
            self._syncing_items = prev_sync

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
        for row in range(self.table.rowCount()):
            cell = self.table.item(row, 0)
            if not cell:
                continue
            tag = cell.text().strip()
            if tag in self.preview_groups and cell.checkState() == Qt.CheckState.Checked:
                selected.append(self.preview_groups[tag])
        order = {"playlist": 0, "general": 1, "shorts": 2}
        selected.sort(key=lambda g: order.get(g["kind"], 1))
        return selected

    def _start_download(self) -> None:
        if yt_dlp is None:
            QMessageBox.critical(self, "Missing Dependency", "Python module 'yt_dlp' is not installed.")
            return

        url = self.url_edit.text().strip()
        if not url:
            QMessageBox.warning(self, "Missing URL", "Please enter a YouTube, YouTube Music, or Channel URL.")
            return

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

    def _build_ydl_opts(self, cfg: Dict[str, Any], base_dest: Path) -> Dict[str, Any]:
        opts: Dict[str, Any] = {
            "format": build_format(cfg["quality"], cfg["audio"]),
            "windowsfilenames": True,
            "ignoreerrors": True,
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

        if not cfg["no_archive"]:
            opts["download_archive"] = str(base_dest / ".gettube_archive.txt")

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

        if shutil.which("aria2c") and cfg["channels"] > 1:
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
            self.signals.log.emit("[Warning] No channel sections selected.")
            return 0

        base_dest: Path = cfg["dest"]
        ch_folder = sanitize(cfg["channel_name"], max_len=cfg["length"], fallback="Channel")
        ch_root = base_dest if cfg["no_subfolder"] else (base_dest / ch_folder)
        ch_root.mkdir(parents=True, exist_ok=True)
        archived = set() if cfg["no_archive"] else load_archive(base_dest / ".gettube_archive.txt")

        failures = 0
        for g in groups:
            if self.cancel_event.is_set() or self.pause_event.is_set():
                break

            tag = g["tag"]
            kind = g["kind"]
            g_title = g["title"]
            items = [it for it in g["items"] if it["id"] not in archived]
            total = len(items)
            if total == 0:
                self.signals.row_update.emit(tag, "", "", 100, "-", "Up to date", "done")
                self.signals.log.emit(f"[{g_title}] All items already in archive.")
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
                if self.cancel_event.is_set() or self.pause_event.is_set():
                    return False

                safe_t = sanitize(it["title"], max_len=cfg["length"])
                base_name = f"{idx:03d} - {safe_t}" if cfg["number"] else safe_t
                opts = self._build_ydl_opts(cfg, base_dest)
                opts["outtmpl"] = str(target_dir / f"{base_name}.%(ext)s")
                opts["noplaylist"] = True

                def hook(d: Dict[str, Any]) -> None:
                    if self.cancel_event.is_set():
                        raise DownloadCancelled()
                    if self.pause_event.is_set():
                        raise DownloadPaused()

                opts["progress_hooks"] = [hook]
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(it["url"], download=True)
                        if cfg["description"] and isinstance(info, dict):
                            desc = (info.get("description") or "").strip() or "(No description available)"
                            desc_dir = target_dir / "Descriptions"
                            desc_dir.mkdir(parents=True, exist_ok=True)
                            (desc_dir / f"{base_name}.txt").write_text(desc, encoding="utf-8")

                    fbytes = disk_bytes(target_dir, base_name)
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
                except (DownloadPaused, DownloadCancelled):
                    return False
                except Exception as exc:
                    prefix = "Short" if kind == "shorts" else "Video"
                    self.signals.log.emit(f"[{prefix}] ✘ {g_title} → {it['title']}: {exc}")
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

        opts = self._build_ydl_opts(cfg, base_dest)
        opts["outtmpl"] = str(target_dir / f"{base_name}.%(ext)s")
        opts["noplaylist"] = True

        self.signals.row_update.emit(tag, short, "", 0, "0.0 B/s", "Downloading", "active")

        use_aria2 = shutil.which("aria2c") is not None and cfg["channels"] > 1
        start_t = time.monotonic()
        est_total = 0
        stop_mon = threading.Event()
        done_flag = False
        lock = threading.Lock()

        def aria2_watcher() -> None:
            while not stop_mon.wait(0.5):
                if self.cancel_event.is_set() or self.pause_event.is_set() or est_total <= 0:
                    continue
                cur = disk_bytes(target_dir, base_name)
                if cur > 0:
                    elapsed = max(time.monotonic() - start_t, 0.1)
                    pct = int(max(0.0, min(99.0, (cur / est_total) * 100.0)))
                    self.signals.row_update.emit(tag, short, "", pct, fmt_speed(cur / elapsed), "Downloading", "active")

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
                    self.signals.row_update.emit(tag, short, "", pct, fmt_speed(dl / elapsed), "Downloading", "active")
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
                    short,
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
                    self.signals.row_update.emit(tag, short, f"~{fmt_bytes(est_total)}", -1, "-", "Downloading", "active")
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

            with lock:
                if not done_flag:
                    done_flag = True
                    elapsed = max(time.monotonic() - start_t, 0.01)
                    fbytes = disk_bytes(target_dir, base_name)
                    self.signals.row_update.emit(
                        tag,
                        short,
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
            self.signals.row_update.emit(tag, short, "", -1, "-", "Paused", "paused")
            return False
        except DownloadCancelled:
            stop_mon.set()
            if mon_thread:
                mon_thread.join(timeout=1.0)
            self.signals.row_update.emit(tag, short, "", -1, "-", "Cancelled", "fail")
            return False
        except Exception as exc:
            stop_mon.set()
            if mon_thread:
                mon_thread.join(timeout=1.0)
            self.signals.row_update.emit(tag, short, "", -1, "-", "Failed", "fail")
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
            is_batch = cfg["mode"] == "playlist"
            if is_batch and not cfg["no_subfolder"]:
                safe_folder = sanitize(title, max_len=cfg["length"], fallback="Download")
                target_dir = base_dest / safe_folder
                target_dir.mkdir(parents=True, exist_ok=True)
            else:
                target_dir = base_dest

            self.signals.log.emit(f"Found {len(entries)} item(s) — saving to {target_dir}")
            self.signals.status.emit(f"Downloading ({len(entries)} item(s))...")

            jobs = cfg["jobs"] if (is_batch and len(entries) > 1) else 1
            if jobs > 1:
                with ThreadPoolExecutor(max_workers=jobs) as ex:
                    futs = [ex.submit(self._download_one, e, cfg, base_dest, target_dir, is_batch) for e in entries]
                    for fut in as_completed(futs):
                        if not fut.result():
                            failures += 1
            else:
                for e in entries:
                    if self.cancel_event.is_set() or self.pause_event.is_set():
                        break
                    if not self._download_one(e, cfg, base_dest, target_dir, is_batch):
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
