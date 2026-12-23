# GetTube Complete Options Guide | الدليل الشامل لخيارات GetTube

> Applies to both **`gettube-gui` (Python / PyQt6)** and **`gettube-rs` (Rust / egui)**.
> ينطبق هذا الدليل على كلا المشروعين: **`gettube-gui` (Python / PyQt6)** و**`gettube-rs` (Rust / egui)**.

**[English](#english-guide)** · **[العربية](#الدليل-العربي)**

---

# English Guide

## 1. Target URL Bar

| Control | Description |
|---|---|
| **URL Input** | Paste or drag a video, playlist, YouTube Music, channel, or any `yt-dlp`-supported website URL. Bare domains like `www.youtube.com/...` or `youtu.be/...` are automatically prefixed with `https://`. |
| **Paste** | Pastes the URL from your clipboard and starts previewing it. |
| **Preview** | Fetches metadata (title, duration, estimated size, archived status) without downloading. |
| **+ Queue** | Adds the current URL to the **Batch URL Queue**. |
| **Batch...** | Opens the **Batch URL Queue** window to manage multiple URLs at once. |

**Hints & Badges:**
- In **Channel** mode, a blue badge shows the detected channel name.
- If you paste a `watch?v=...&list=...` URL while in `video` mode, a hint reminds you to switch **Mode** to `playlist` to download the entire list.

---

## 2. Quick Settings Bar

| Option | Values | Description |
|---|---|---|
| **Mode** | `video`, `playlist`, `channel`, `queue` | Auto-detected when pasting a URL. Use `queue` to download all URLs inside your Batch Queue. |
| **Section** | `playlists`, `videos`, `shorts`, `streams`, `all` | Enabled only in `channel` mode. Chooses which tab(s) of the channel to load and download. `all` loads playlists, general videos, Shorts, and live streams/VODs. |
| **Quality** | `best`, `2160`, `1440`, `1080`, `720`, `480`, `360`, `worst` | Maximum video resolution (disabled when **Audio Only** is checked). `2160` = 4K, `1440` = 2K. |
| **Theme** | `system`, `dark`, `light` | Switches the UI appearance and saves your choice automatically. |
| **▲ / ▼** | — | Collapses or expands the tabbed settings panel to give more room to the downloads list. |

---

## 3. Basic Tab

| Option | Description |
|---|---|
| **Save To** | Destination folder for downloaded files (supports typing, pasting, or dragging a folder). |
| **Browse...** | Opens your OS native folder picker. |
| **Open Folder** | Opens the destination folder in your file manager (`Dolphin`/default on Linux, `Explorer` on Windows). |
| **Parallel** | Number of videos downloaded at the same time (`1`–`12`). Higher values help on playlists/channels with many small files. |
| **Connections** | Concurrent fragment downloads per video (`1`–`16`), also passed as `-x`/`-s` to `aria2c` when active. |
| **Items** | Select specific playlist entries using ranges (e.g. `1-5,8` selects items 1, 2, 3, 4, 5, and 8). Leave empty for all items. |
| **Engine** | `auto`: uses `aria2c` when installed, video mode, `Connections > 1`, no clip range, and ASCII paths; falls back to native `yt-dlp` otherwise. `native`: always uses `yt-dlp`'s built-in downloader (best compatibility & Pause/Cancel). `aria2c`: forces `aria2c` whenever available. |
| **Container** | Output video format when **Audio Only** is off: `mp4` (widest compatibility), `mkv` (flexible for subtitles/codecs), `webm`, or `auto`. |
| **Audio** | Format (`mp3`, `m4a`, `opus`, `flac`, `wav`) and bitrate (`best`/`0` VBR, `320`, `256`, `192`, `128`, `96` kbps) when **Audio Only** is enabled. Bitrate is disabled for lossless `flac`/`wav`. |

**Checkboxes:**
- **Audio Only**: Downloads and extracts audio only instead of video.
- **Numbering**: Prefixes filenames with the item's zero-padded index (e.g. `01 - Title.mp4`). Original numbering is preserved even when archived items are skipped.
- **Subfolders**: Organizes playlists into `<Playlist Name>/` and channels into `<Channel Name>/Videos/<Playlist>/`, `Shorts/`, and `Streams/`.
- **Use Archive**: Tracks completed downloads in `<Save To>/.gettube_archive.txt` and automatically skips them in future runs. Entries are saved **only after verified completion** (`file size > 0`).
- **Embed Cover**: Downloads and embeds the thumbnail inside the media file (automatically skipped for `wav` and `webm`, which do not support embedded thumbnails in `ffmpeg`).
- **Descriptions (.txt)**: Saves each video's description as a `.txt` file.

---

## 4. Media & Subs Tab

### Subtitles
| Option | Description |
|---|---|
| **Subtitles** | Enables downloading subtitle tracks alongside the video. |
| **Auto-Subs** | Falls back to YouTube's auto-generated captions when manual subtitles are unavailable. |
| **Embed Subs** | Muxes subtitles into the video file (video mode only). If unchecked (or in Audio Only mode), saves separate `.srt` files next to the media. |
| **Langs** | Comma-separated subtitle language codes (e.g. `en`, `en,ar,fr`, or `all`). |

### Metadata, Chapters & SponsorBlock
| Option | Description |
|---|---|
| **Embed Metadata** | Writes title, uploader, date, and description tags into the output file. |
| **Embed Chapters** | Embeds chapter markers inside the file so players like VLC can jump between sections. |
| **Split Chapters** | Automatically splits long videos/podcasts/albums into separate files per chapter. |
| **SponsorBlock** | Handles sponsored segments, self-promotion, and interaction reminders:<br>• `none`: disabled (default).<br>• `mark`: marks segments as chapters without deleting them.<br>• `remove`: cuts those segments out automatically. |

### Filenames & Clipping
| Option | Description |
|---|---|
| **Filename** | Output filename template with presets or custom text. Tokens:<br>• `{index}` — zero-padded item number (auto-removed if **Numbering** is off)<br>• `{title}` — sanitized title (Unicode/Arabic & Windows-safe)<br>• `{date}` — upload date (`YYYY-MM-DD`)<br>• `{uploader}` — channel/uploader name<br>• `{id}` — video ID |
| **Max Len** | Maximum character length for the video title (`20`–`180`, default `80`). |
| **Clip Range** | Downloads only a specific segment of a **single video** (e.g. `00:30-02:15`). Leave empty for the full video. Automatically disables `aria2c` while active. |

---

## 5. Network & Retry Tab

| Option | Description |
|---|---|
| **Cookies** | `None` (default), `cookies.txt` (manual file), or a browser name (`firefox`, `chrome`, `brave`, `edge`, `chromium`, `opera`, `vivaldi`). Only needed for sign-in, age-restricted, or members-only videos. |
| **cookies.txt** | Path to a Netscape-format `cookies.txt` file (with **Browse...** button). |
| **Proxy** | Optional HTTP/SOCKS proxy URL (e.g. `socks5://127.0.0.1:1080` or `http://127.0.0.1:8080`). Passed to both `yt-dlp` and `aria2c`. |
| **Speed Limit (KiB/s)** | Caps download bandwidth (`0` = unlimited). Passed to both `yt-dlp` and `aria2c`. |
| **Max Retries** | Automatic retries per item on transient network errors (`0`–`20`, default `3`) with exponential backoff (`2s → 4s → 8s → 16s → 30s`). |
| **Force (∞ Retry)** | Keeps retrying transient errors indefinitely until they succeed. Permanent errors (private, deleted, copyright-claimed, unavailable) are automatically skipped instead of looping forever. |
| **After / Before** | Optional upload-date filter in `YYYYMMDD` format (e.g. `20250101`). |

**Tools & Diagnostics:**
- **Update yt-dlp**: Updates `yt-dlp` (`pip install -U yt-dlp` in Python version, `yt-dlp -U` in Rust version).
- **Open Archive**: Opens `<Save To>/.gettube_archive.txt` if it exists.
- **Reset Settings**: Restores all settings to their defaults.
- **Tool Status**: Shows live detection of `yt-dlp`, `ffmpeg`, and `aria2c` (`OK` / `MISSING`).

---

## 6. Action Bar & Global Progress

| Control | Description |
|---|---|
| **Start Download** | Begins downloading selected items (or the Batch Queue in `queue` mode). |
| **Pause / Resume** | Stops active downloads cleanly and lets you resume from where you stopped (already-completed items are skipped even if Archive is off). |
| **Cancel** | Stops all active downloads immediately (on Windows Rust builds, terminates the full process tree including `ffmpeg.exe`/`aria2c.exe`). |
| **Retry Failed (N)** | Re-runs only the `N` failed items from the last run. |
| **Clear List** | Clears the current table/preview. |
| **Overall Progress Bar** | Shows aggregate progress across all queued/active jobs: `done/total`, failed count, live combined speed, and **ETA**. |
| **Events ▲ / ▼** | Toggles the collapsible timestamped log drawer (**Save Log...** and **Clear Log** inside). |

---

## 7. Preview List, Filter Toolbar & Context Menu

**Toolbar:**
- **Filter Box**: Live search matching video/playlist titles or statuses (e.g. `Failed`, `Archived`, `Done`).
- **New Only**: Checks only items that are **not** in `.gettube_archive.txt`.
- **Invert**: Inverts the current checkbox selection.
- **Expand All / Collapse All**: Expands or collapses all playlists/channel sections.
- **Queue (N)**: Opens the Batch URL Queue window showing how many URLs are queued.

**Columns & Statuses:**
- Click **`✓ Title / Playlist`** header to toggle Select All / Select None.
- **`Duration`** & **`Est. Size`**: Shows item length and approximate download size (updates dynamically when you change Quality or Audio settings).
- **`Progress`** / **`Speed`** / **`Status`**: Color-coded statuses — `Ready`, `Archived`, `Downloading`, `Retry #N`, `Paused`, `Done`, `Skipped`, `Cancelled`, `Failed`, `Unavailable`.

**Right-Click Context Menu:**
- **Open in Browser**: Opens the video/playlist URL.
- **Copy URL** / **Copy Title**: Copies to clipboard.
- **Toggle Check**: Checks or unchecks the row.
- **Open Download Folder**: Opens the destination folder.
- *(Python version also offers **Retry This Item** on failed items.)*

---

## 8. Batch URL Queue Window

- Paste multiple URLs (one per line; lines starting with `#` are ignored) and click **Add Lines**.
- **Import .txt** / **Export .txt**: Load or save URL lists.
- **▲ Up** / **▼ Down** / **Remove Selected** / **Clear Queue**: Reorder or edit the queue.
- **Load Into Table** (`gettube-rs`) / **OK** (`gettube-gui`): Switches to `queue` mode and displays all URLs in the table ready to download.

---

## 9. Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+Enter` | Start download |
| `F5` | Refresh preview |
| `Ctrl+L` | Toggle Events log drawer |
| `Ctrl+F` | Focus filter bar *(Python `gettube-gui`)* |

---

## 10. Config Files & Minor Differences Between Versions

| Item | `gettube-gui` (Python / PyQt6) | `gettube-rs` (Rust / egui) |
|---|---|---|
| **Settings File** | `~/.config/gettube/settings.json` | Portable: `settings.json` beside `gettube-rs.exe` (when `yt-dlp.exe` or `portable.flag` exists), otherwise `%APPDATA%\gettube-rs\settings.json` / `~/.config/gettube-rs/settings.json` |
| **Archive File** | `<Save To>/.gettube_archive.txt` | `<Save To>/.gettube_archive.txt` |
| **Update yt-dlp** | `pip install -U yt-dlp` | `yt-dlp -U` |
| **Default Channel Section** | `videos` | `playlists` |
| **Drag & Drop `.txt` Queue** | Use **Import .txt** inside Batch dialog | Supported directly on the main window |
| **Windows Portable Bundle** | Python + system deps | Bundled `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe`, `aria2c.exe`, `deno.exe` auto-detected |

---
---

# الدليل العربي

## 1. شريط الرابط المستهدف (Target URL)

| العنصر | الشرح |
|---|---|
| **حقل الرابط** | الصق أو اسحب رابط فيديو، قائمة تشغيل، YouTube Music، قناة، أو أي موقع يدعمه `yt-dlp`. إذا كان الرابط يبدأ بـ `www.` أو بدون `https://` يُضاف البروتوكول تلقائياً. |
| **Paste** | يلصق الرابط من الحافظة ويبدأ المعاينة. |
| **Preview** | يجلب معلومات الرابط (العنوان، المدة، الحجم المتوقع، حالة الأرشيف) بدون تنزيل. |
| **+ Queue** | يضيف الرابط الحالي إلى **طابور الروابط المتعددة**. |
| **Batch...** | يفتح نافذة **طابور الروابط المتعددة** لإدارة عدة روابط معاً. |

**التلميحات والشارات:**
- في وضع القناة (`channel`) تظهر شارة زرقاء باسم القناة.
- عند لصق رابط يحتوي على فيديو وقائمة تشغيل (`watch?v=...&list=...`) في وضع `video`، يظهر تنبيه يقترح التحويل إلى `playlist` لتحميل القائمة كاملة.

---

## 2. الشريط السريع للإعدادات

| الخيار | القيم | الشرح |
|---|---|---|
| **Mode** | `video`, `playlist`, `channel`, `queue` | يتعرف عليه البرنامج تلقائياً عند لصق الرابط. اختر `queue` لتحميل كل الروابط الموجودة في الطابور. |
| **Section** | `playlists`, `videos`, `shorts`, `streams`, `all` | يتفعل فقط في وضع `channel` لتحديد أقسام القناة المطلوب جلبها. خيار `all` يجلب القوائم والفيديوهات العامة وShorts والبثوث المباشرة (`streams`). |
| **Quality** | `best`, `2160`, `1440`, `1080`, `720`, `480`, `360`, `worst` | أقصى دقة للفيديو (يُعطّل عند تفعيل **Audio Only**). الرقم `2160` يعني 4K و`1440` يعني 2K. |
| **Theme** | `system`, `dark`, `light` | تغيير مظهر الواجهة (نظام / داكن / فاتح) ويُحفظ تلقائياً. |
| **▲ / ▼** | — | طي أو توسيع لوحة الإعدادات لإعطاء مساحة أكبر لقائمة التنزيلات. |

---

## 3. تبويب Basic (الأساسي)

| الخيار | الشرح |
|---|---|
| **Save To** | مجلد حفظ التنزيلات (يمكن الكتابة أو اللصق أو سحب مجلد وإفلاته). |
| **Browse...** | يفتح نافذة اختيار المجلد الخاصة بالنظام. |
| **Open Folder** | يفتح مجلد الحفظ في مدير الملفات (`Dolphin` على لينكس / `Explorer` على ويندوز). |
| **Parallel** | عدد الفيديوهات التي تُحمّل **بنفس الوقت** (`1`–`12`). مفيد لقوائم التشغيل والقنوات الكبيرة. |
| **Connections** | عدد الاتصالات/الأجزاء المتزامنة لكل فيديو (`1`–`16`)، ويُمرر أيضاً إلى `aria2c` عند تفعيله. |
| **Items** | اختيار أرقام محددة من القائمة مثل `1-5,8` (العناصر من 1 إلى 5 ثم 8). اتركه فارغاً لتحديد الكل. |
| **Engine** | `auto`: يستخدم `aria2c` تلقائياً عندما يكون متوفراً وللفيديوهات فقط ومع أكثر من اتصال ومسار ASCII. `native`: يستخدم محرك `yt-dlp` المدمج (أفضل توافق وتحكم بالإيقاف/الاستئناف). `aria2c`: يُجبر استخدام `aria2c` متى توفر. |
| **Container** | صيغة ملف الفيديو (عند إيقاف Audio Only): `mp4` (الأكثر توافقاً)، `mkv` (الأفضل للترجمات المدمجة)، `webm`، أو `auto`. |
| **Audio** | عند تفعيل **Audio Only**: اختر صيغة الصوت (`mp3`, `m4a`, `opus`, `flac`, `wav`) ومعدل البت (`best`/`0` أفضل VBR، أو `320`–`96` kbps). معدل البت يُعطّل مع `flac`/`wav`. |

**مربعات الاختيار:**
- **Audio Only**: تنزيل الصوت فقط واستخراجه بالصيغة المختارة.
- **Numbering**: إضافة رقم ترتيبي قبل اسم الملف (مثل `01 - Title.mp4`) مع الحفاظ على الترقيم الأصلي حتى عند تخطّي العناصر المؤرشفة.
- **Subfolders**: تنظيم القوائم داخل مجلد `<اسم القائمة>/` والقنوات داخل `<اسم القناة>/Videos/<القائمة>/` و`Shorts/` و`Streams/`.
- **Use Archive**: يسجل الفيديوهات المكتملة في `<Save To>/.gettube_archive.txt` ويتخطاها تلقائياً لاحقاً. لا يُسجل الفيديو **إلا بعد التحقق من اكتماله** (`حجم الملف > 0`).
- **Embed Cover**: دمج الصورة المصغرة كغلاف داخل الملف (يُتخطى تلقائياً لصيغتي `wav` و`webm` لعدم دعم `ffmpeg` لهما).
- **Descriptions (.txt)**: حفظ وصف كل فيديو في ملف `.txt` بجانبه.

---

## 4. تبويب Media & Subs (الوسائط والترجمة)

### الترجمات (Subtitles)
| الخيار | الشرح |
|---|---|
| **Subtitles** | تفعيل تنزيل ملفات الترجمة مع الفيديو. |
| **Auto-Subs** | جلب **الترجمة التلقائية** من يوتيوب إذا لم تتوفر ترجمة يدوية. |
| **Embed Subs** | دمج الترجمة داخل ملف الفيديو (يعمل مع الفيديو فقط). عند إيقافه تُحفظ كملف `.srt` منفصل. |
| **Langs** | رموز اللغات المطلوبة مفصولة بفاصلة مثل `en` أو `en,ar,fr` أو `all` لكل اللغات. |

### البيانات الوصفية والفصول و SponsorBlock
| الخيار | الشرح |
|---|---|
| **Embed Metadata** | كتابة بيانات الفيديو (العنوان، القناة، التاريخ، الوصف) داخل الملف نفسه. |
| **Embed Chapters** | دمج فصول الفيديو للتنقل بينها داخل المشغل (مثل VLC). |
| **Split Chapters** | تقسيم الفيديو/البودكاست الطويل تلقائياً إلى **ملفات منفصلة** حسب كل فصل. |
| **SponsorBlock** | التعامل مع الإعلانات الداخلية والترويج الذاتي وطلبات الاشتراك:<br>• `none`: معطّل (افتراضي).<br>• `mark`: وضع علامات/فصول عند الإعلانات دون حذفها.<br>• `remove`: قص وحذف هذه المقاطع تلقائياً. |

### تسمية الملفات والقص الزمني
| الخيار | الشرح |
|---|---|
| **Filename** | قالب اسم الملف (اختيار جاهز أو كتابة مخصصة) باستخدام الرموز:<br>• `{index}` — رقم العنصر (يُحذف تلقائياً عند إيقاف **Numbering**)<br>• `{title}` — عنوان الفيديو (آمن مع العربية وويندوز)<br>• `{date}` — تاريخ الرفع (`YYYY-MM-DD`)<br>• `{uploader}` — اسم القناة<br>• `{id}` — معرّف الفيديو |
| **Max Len** | أقصى عدد أحرف لعنوان الملف (`20`–`180`، الافتراضي `80`). |
| **Clip Range** | تنزيل **جزء زمني محدد** من فيديو مفرد فقط (مثل `00:30-02:15`). اتركه فارغاً للفيديو الكامل (يُعطل `aria2c` تلقائياً عند استخدامه). |

---

## 5. تبويب Network & Retry (الشبكة والمحاولات)

| الخيار | الشرح |
|---|---|
| **Cookies** | `None` (افتراضي)، `cookies.txt` (ملف يدوي)، أو متصفح (`firefox`, `chrome`, `brave`, `edge`, `chromium`, `opera`, `vivaldi`). لا تحتاجه إلا للفيديوهات المقيدة بالعمر أو الأعضاء. |
| **cookies.txt** | مسار ملف الكوكيز بصيغة Netscape مع زر **Browse...**. |
| **Proxy** | عنوان بروكسي اختياري (`socks5://127.0.0.1:1080` أو `http://...`)، يُمرر إلى `yt-dlp` و`aria2c`. |
| **Speed Limit (KiB/s)** | حد أقصى لسرعة التنزيل (`0` = بدون حد)، يُمرر إلى `yt-dlp` و`aria2c`. |
| **Max Retries** | عدد المحاولات التلقائية عند أخطاء الشبكة المؤقتة (`0`–`20`، الافتراضي `3`) مع تأخير متصاعد (`2s → 4s → 8s → 16s → 30s`). |
| **Force (∞ Retry)** | يستمر بإعادة المحاولة دون حد حتى ينجح التحميل، لكنه **يتخطى الأخطاء الدائمة** تلقائياً (فيديو خاص، محذوف، حقوق نشر، غير متاح). |
| **After / Before** | تصفية الفيديوهات حسب تاريخ الرفع بصيغة `YYYYMMDD` (مثل `20250101`). |

**الأدوات والتشخيص:**
- **Update yt-dlp**: تحديث `yt-dlp` بضغطة زر (`pip install -U yt-dlp` في Python، و`yt-dlp -U` في Rust).
- **Open Archive**: فتح ملف الأرشيف `.gettube_archive.txt` إن وجد.
- **Reset Settings**: إعادة جميع الإعدادات للقيم الافتراضية.
- **مؤشر الأدوات**: يوضح توفر `yt-dlp` و`ffmpeg` و`aria2c` (`OK` أو `MISSING`).

---

## 6. شريط الأزرار والتقدم الإجمالي

| الزر / العنصر | الشرح |
|---|---|
| **Start Download** | بدء تنزيل العناصر المحددة (أو الطابور في وضع `queue`). |
| **Pause / Resume** | إيقاف مؤقت ثم استئناف من حيث توقفت (العناصر المكتملة تُتخطى تلقائياً حتى بدون الأرشيف). |
| **Cancel** | إلغاء كل التحميلات النشطة فوراً (على ويندوز في نسخة Rust يُنهي كامل شجرة العمليات بما فيها `ffmpeg.exe`/`aria2c.exe`). |
| **Retry Failed (N)** | إعادة تنزيل العناصر الفاشلة فقط من آخر عملية. |
| **Clear List** | مسح القائمة الحالية. |
| **شريط التقدم الإجمالي** | يعرض النسبة الكلية، `المكتمل/الإجمالي`، عدد الفشل، السرعة المجمّعة، والوقت المتبقي **ETA**. |
| **Events ▲ / ▼** | إظهار/إخفاء سجل الأحداث المؤرّخ مع أزرار **Save Log...** و**Clear Log**. |

---

## 7. جدول المعاينة وشريط التصفية والقائمة المختصرة

**شريط الأدوات:**
- **Filter**: بحث/تصفية فورية بالعنوان أو الحالة (مثل `Failed`, `Archived`, `Done`).
- **New Only**: تحديد العناصر الجديدة فقط غير الموجودة في الأرشيف.
- **Invert**: عكس التحديد الحالي.
- **Expand All / Collapse All**: توسيع أو طي كل القوائم.
- **Queue (N)**: فتح نافذة طابور الروابط المتعددة مع عرض عدد الروابط المضافة.

**الأعمدة والحالات:**
- اضغط عنوان العمود **`✓ Title / Playlist`** لتحديد الكل أو إلغاء التحديد.
- **`Duration`** و**`Est. Size`**: عرض مدة الفيديو والحجم المتوقع (يتحدث تلقائياً عند تغيير الجودة أو صيغة الصوت).
- **`Progress`** / **`Speed`** / **`Status`**: حالات ملونة واضحة (`Ready`, `Archived`, `Downloading`, `Retry #N`, `Paused`, `Done`, `Skipped`, `Cancelled`, `Failed`, `Unavailable`).

**قائمة كليك يمين على أي صف:**
- **Open in Browser**: فتح الرابط في المتصفح.
- **Copy URL** / **Copy Title**: النسخ إلى الحافظة.
- **Toggle Check**: تبديل التحديد.
- **Open Download Folder**: فتح مجلد الحفظ.
- *(تضيف نسخة Python خيار **Retry This Item** مباشرةً على العناصر الفاشلة.)*

---

## 8. نافذة طابور الروابط المتعددة (Batch URL Queue)

- الصق عدة روابط (رابط في كل سطر؛ الأسطر التي تبدأ بـ `#` تُتجاهل) ثم اضغط **Add Lines**.
- **Import .txt** / **Export .txt**: استيراد أو تصدير قائمة روابط من/إلى ملف نصي.
- **▲ Up** / **▼ Down** / **Remove Selected** / **Clear Queue**: إعادة ترتيب أو حذف الروابط.
- **Load Into Table** (في `gettube-rs`) أو **OK** (في `gettube-gui`): يحوّل الوضع إلى `queue` ويحمّل الروابط داخل الجدول جاهزة للتنزيل.

---

## 9. اختصارات لوحة المفاتيح

| الاختصار | الوظيفة |
|---|---|
| `Ctrl+Enter` | بدء التنزيل |
| `F5` | تحديث المعاينة |
| `Ctrl+L` | إظهار/إخفاء سجل الأحداث |
| `Ctrl+F` | التركيز على شريط التصفية *(نسخة Python `gettube-gui`)* |

---

## 10. ملفات الإعدادات والفروق البسيطة بين النسختين

| البند | `gettube-gui` (Python / PyQt6) | `gettube-rs` (Rust / egui) |
|---|---|---|
| **ملف الإعدادات** | `~/.config/gettube/settings.json` | محمول: `settings.json` بجانب `gettube-rs.exe` (عند وجود `yt-dlp.exe` أو `portable.flag`)، وإلا `%APPDATA%\gettube-rs\settings.json` / `~/.config/gettube-rs/settings.json` |
| **ملف الأرشيف** | `<Save To>/.gettube_archive.txt` | `<Save To>/.gettube_archive.txt` |
| **تحديث yt-dlp** | `pip install -U yt-dlp` | `yt-dlp -U` |
| **القسم الافتراضي للقناة** | `videos` | `playlists` |
| **سحب وإفلات ملف `.txt`** | عبر زر **Import .txt** داخل نافذة Batch | مدعوم مباشرةً بالإفلات على النافذة |
| **نسخة ويندوز المحمولة** | تحتاج Python والمكتبات | تكتشف تلقائياً `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe`, `aria2c.exe`, `deno.exe` بجانب التطبيق |
