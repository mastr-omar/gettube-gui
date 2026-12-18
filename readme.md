# gettube GUI

![Version](https://img.shields.io/badge/version-2.4.1-blue)
![Python](https://img.shields.io/badge/python-3.8%2B-green)
![PyQt6](https://img.shields.io/badge/GUI-PyQt6-41CD52)
![Platform](https://img.shields.io/badge/platform-Linux-lightgrey)

A standalone, cross-distro **PyQt6** desktop downloader for YouTube, YouTube Music, playlists, and hierarchical channel backups — powered by `yt-dlp` and `ffmpeg` (with optional `aria2c` acceleration).

Designed to integrate natively with **KDE Plasma** while working seamlessly across other Linux desktop environments (GNOME, XFCE, Cinnamon, etc.).

---

## Features

- **High-Resolution Downloads:** Supports `best`, `4K (2160p)`, `1440p`, `1080p`, `720p`, `480p`, `360p`, and `worst`, plus **Audio Only (MP3)** extraction with embedded thumbnails and metadata.
- **Fast Parallel Channel Preview:** Automatically scans channels in parallel (`ThreadPoolExecutor`) and groups content into:
  - Individual **Playlists**
  - **General Videos** (uncategorized long-form videos)
  - **Shorts**
- **Long-Form First Priority:** In channel mode, playlists and `General Videos` are downloaded before `Shorts`.
- **Pre-Download Size Estimation:** Displays estimated file/section sizes (`Est. Size`) based on the selected quality and recalculates **locally** when you change quality or audio mode (no re-fetching).
- **Interactive Selection:** Checkboxes beside every video/playlist synced two-way with the `Items` input (e.g., `1-3,5`).
- **Native Desktop Integration:**
  - Built-in SVG icon (YouTube-style rounded badge with a white download arrow)
  - One-command installer (`--install`) that sets up `~/.local/bin/gettube-gui`, the icon, and the `.desktop` launcher (no `sudo` required)
  - Drag & Drop support for both URLs and destination folders (e.g., directly from Dolphin)
  - Native folder picker and `Open Folder` shortcut
- **Pause / Resume & Cancel:** Cleanly pause active downloads and resume later from partial files.
- **Age-Restricted / Sign-In Support:** Optional browser cookie selector (`firefox`, `chrome`, `brave`, `edge`, `chromium`) — leave on `None` unless needed.
- **Collapsible Events Drawer:** Clean main table showing per-video or per-playlist progress and cumulative average speed (`Avg Speed`), with a corner **`Events ▼ / ▲`** button for detailed per-video logs.
- **Smart Archiving & Subfolders:** Optionally tracks downloaded IDs in `.gettube_archive.txt`, saves video descriptions (`.txt`), numbers files, and organizes downloads into subfolders.

---

## Requirements

- **Python 3.8+**
- **PyQt6** — GUI framework
- **yt-dlp** — core downloader engine
- **ffmpeg** — merging video/audio streams (1080p/4K) and MP3 conversion
- **aria2c** *(optional)* — faster multi-connection downloads

### Installing Dependencies

**Arch Linux:**
```bash
sudo pacman -S python-pyqt6 yt-dlp ffmpeg
# Optional for faster parallel downloads:
sudo pacman -S aria2
