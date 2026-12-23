# gettube-gui (v3.0.0)

A fast, flexible, single-file **PyQt6** desktop downloader for YouTube, YouTube Music, hierarchical channel backups, and other `yt-dlp`-supported websites — with optional **aria2c** acceleration.

Repository: https://github.com/mastr-omar/gettube-gui

---

## Highlights

- **Single standalone script (`gettube-gui.py`)** — no complex packaging; run directly or install to your Linux app menu with `--install`.
- **All download modes in one place**: single video, playlist, full channel backup (`videos`, `shorts`, `streams`, `playlists`, or `all`), and multi-URL **Batch Queue**.
- **Interactive preview tree**: expandable playlists & channel sections, lazy/priority loading, `Duration` & estimated size columns, **Archived** badges, live search/filter bar, **New Only / Invert / Expand All / Collapse All**, clickable header Select All/None, and right-click context menu.
- **Unified engine & live dashboard**: throttled UI updates (~10 Hz), overall progress bar with `done/total`, combined speed, and live **ETA**.
- **Resilient retries & resume**:
  - One-click **Retry Failed (N)** button (including right-click retry on individual failed items).
  - Exponential backoff (`2s → 4s → 8s → … → 30s`) with configurable **Max Retries** and optional **Force (∞ Retry)**.
  - Permanent error detection (private, deleted, unavailable, copyright-claimed, etc.) prevents infinite retry loops.
  - In-session resume tracking skips already-completed items on **Pause → Resume**, even when Archive is disabled.
- **Rich media options**:
  - Video containers: `mp4`, `mkv`, `webm`, `auto` (`best`, `2160`, `1440`, `1080`, `720`, `480`, `360`, `worst`, or custom height).
  - Audio extraction: `mp3`, `m4a`, `opus`, `flac`, `wav` with configurable bitrate (`0` = best VBR, `320`–`96` kbps).
  - **Subtitles**: language selection (e.g. `en`, `en,ar,fr`, or `all`), auto-generated subtitles, embed into video or convert to `.srt`.
  - **Metadata, Chapters & SponsorBlock**: embed metadata, embed or split chapters, SponsorBlock (`none`, `mark`, `remove`), embed cover art (auto-skipped for `wav`/`webm`), and save descriptions (`.txt`).
  - **Custom filename templates** (`{index}`, `{title}`, `{date}`, `{uploader}`, `{id}`) with Unicode/Arabic-safe sanitization and configurable max length.
  - **Clip trimming** for single videos (e.g. `00:30-02:15`).
- **Network & auth controls**:
  - Download engine selector (`auto`, `native`, `aria2c`) with parallel jobs & fragment connections.
  - Browser cookies (`firefox`, `chrome`, `brave`, `edge`, `chromium`, `opera`, `vivaldi`) or Netscape `cookies.txt` file.
  - Proxy support (`http://...`, `socks5://...`), bandwidth speed limit (`KiB/s`), and upload-date filters (`YYYYMMDD`).
- **Quality of life**:
  - Persistent settings stored in `~/.config/gettube/settings.json` (`$XDG_CONFIG_HOME/gettube/settings.json`).
  - **System / Dark / Light** themes.
  - Timestamped **Events** drawer with deduplicated warnings, **Save Log…**, **Clear Log**, and a built-in **Update yt-dlp** button.
  - Drag-and-drop for URLs and destination folders.

---

## Requirements

- **Python 3.9+**
- **PyQt6** (GUI)
- **yt-dlp** (media extraction & downloading)
- **ffmpeg** (merging HD video/audio, audio conversion, subtitles, chapters, metadata)
- **aria2c** *(optional)* — multi-connection acceleration for direct HTTP video downloads

### Install Dependencies

**Arch Linux**
```bash
sudo pacman -S python-pyqt6 yt-dlp ffmpeg
# Optional:
sudo pacman -S aria2
```

**Debian / Ubuntu**
```bash
sudo apt install python3-pyqt6 yt-dlp ffmpeg
# Optional:
sudo apt install aria2
```

**Fedora**
```bash
sudo dnf install python3-pyqt6 yt-dlp ffmpeg
# Optional:
sudo dnf install aria2
```

**pip (cross-platform fallback)**
```bash
pip install PyQt6 yt-dlp
# Install ffmpeg (and optionally aria2) via your OS package manager.
```

---

## Usage

### Run directly
```bash
git clone https://github.com/mastr-omar/gettube-gui.git
cd gettube-gui
python3 gettube-gui.py
```

### Install to Linux application menu (no `sudo`)
```bash
python3 gettube-gui.py --install
```
This installs:
- Executable script: `~/.local/bin/gettube-gui`
- SVG icon: `~/.local/share/icons/hicolor/scalable/apps/gettube-gui.svg`
- Desktop entry: `~/.local/share/applications/gettube-gui.desktop`

It also checks for missing dependencies and prints the exact install command for your distro.

### CLI Flags
```bash
python3 gettube-gui.py --version   # Print version
python3 gettube-gui.py --install   # Install launcher & verify dependencies
```

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+Enter` | Start download |
| `F5` | Refresh preview |
| `Ctrl+F` | Focus filter bar |
| `Ctrl+L` | Toggle Events log drawer |

---

## Filename Templates

Choose a preset or type your own template in **Settings → Media & Subs → Filename**:

| Token | Description |
|---|---|
| `{index}` | Zero-padded item index (removed automatically if Numbering is off) |
| `{title}` | Sanitized video title (Unicode/Arabic safe) |
| `{date}` | Upload date (`YYYY-MM-DD`) |
| `{uploader}` | Channel / uploader name |
| `{id}` | Video ID |

Examples:
- `{index} - {title}`
- `{date} - {uploader} - {title}`
- `{title} [{id}]`

---

## Output Structure & Archive

- **Archive file**: `<Save To>/.gettube_archive.txt` — records `<extractor> <id>` only after verified completion (`bytes > 0`) to prevent duplicates across runs.
- **Channel backups** (with *Subfolders* enabled):
  ```text
  <Save To>/
  ├── .gettube_archive.txt
  └── <Channel Name>/
      ├── Videos/
      │   ├── <Playlist Name>/
      │   │   ├── 001 - Video.mp4
      │   │   └── Descriptions/
      │   └── General Videos/
      ├── Shorts/
      └── Streams/
  ```
- **Playlists** (with *Subfolders* enabled): saved under `<Save To>/<Playlist Name>/`.
- **Settings**: saved automatically on download start and exit to `~/.config/gettube/settings.json`.

---

## Batch Queue

Click **+ Queue** to append the current URL, or **Batch…** to:
- Paste multiple URLs at once (one per line; `#` comments ignored)
- Import or export `.txt` URL lists
- Reorder items (`Up` / `Down`), remove entries, or clear the queue

Queued playlists expand cleanly under their parent queue row so progress can be tracked per item.

---

## What's New in v3.0.0

- Unified download engine with throttled progress updates, overall progress bar, combined speed, and ETA.
- Added multi-URL **Batch Queue** with `.txt` import/export and nested playlist progress rows.
- Added **Retry Failed (N)** button, exponential backoff, and permanent-error detection.
- Added automatic fetching for unloaded lazy channel sections when starting a download early.
- Added in-session resume tracking (works even with Archive disabled) and preserved original numbering after skipping archived items.
- Fixed prefix-collision bug in disk byte tracking (`base_name.`), separated partial vs. final media bytes, and disabled `aria2c` pre-allocation for accurate progress.
- Added **Duration** column, **Archived** badges, live filter bar, **New Only / Invert / Expand / Collapse**, and right-click context menu.
- Added video containers (`mp4`/`mkv`/`webm`/`auto`), audio formats (`mp3`/`m4a`/`opus`/`flac`/`wav` + bitrate), subtitles, chapters (embed/split), metadata, SponsorBlock, filename templates, and single-video clip trimming.
- Added `cookies.txt` file picker, proxy, speed limit, date filters, Dark/Light/System themes, persistent JSON settings, `SmartLogger` warning deduplication, timestamped saveable logs, and a built-in **Update yt-dlp** tool.
- Added `streams` and `playlists` to Channel sections and cleaned up `podcasts`/`releases` URL normalization.
- Auto-skips `EmbedThumbnail` on `wav` and `webm` outputs where `ffmpeg` cannot embed cover art.
- Separated pure-Python core helpers from the `PyQt6` import so core logic can be imported and unit-tested headlessly.

---

## License

Use and modify freely according to the repository's license.
