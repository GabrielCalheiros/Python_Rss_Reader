# Observatorium — Local Offline RSS Reader

![Python](https://img.shields.io/badge/Python-3.12%2B-FFD43B?style=for-the-badge&logo=python&logoColor=blue)
![AdminLTE](https://img.shields.io/badge/AdminLTE-4.10.1-007BFF?style=for-the-badge)
![SQLite](https://img.shields.io/badge/SQLite-Local-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Offline](https://img.shields.io/badge/Mode-100%25_Offline_Static-00BC7D?style=for-the-badge)

**Observatorium** is a local-first, 100% offline static RSS/Atom reader and personal dashboard built with **Python**, **SQLite**, **Jinja2**, and **AdminLTE 4.10.1**.

All assets (Bootstrap 5, Popper, Bootstrap Icons, Chart.js, Flatpickr, and `EB Garamond` Antiqua webfonts) and all downloaded feed/post thumbnails are stored locally — opening `site/index.html` directly via `file://` works with zero external CDN requests and zero authentication.

---

## Screenshots

### Dashboard (`site/index.html`)
Live World Clock with local Sunrise & Sunset, Gold-backed Currency & Crypto Quotes (`USD`, `EUR`, `XMR`, `BTC`, `Ouro`), Mounted Disks, Pending System Package Updates (`checkupdates`), Weather (`wttr.in`), Category Breakdown, Storage Stats, and `neofetch`.

![Dashboard](Documentation/screenshots/dashboard.png)

### Videos — YouTube Clone View (`site/category_videos_*.html`)
16:9 thumbnail grid with channel avatars, source platform badges (`YouTube`, `BitChute`, etc.), embedded player modal, Feed selector, Flatpickr time range (`dd/mm/yyyy hh:mm`), search, and numbered pagination.

![Videos View](Documentation/screenshots/videos.png)

### Podcasts View (`site/category_podcasts_*.html`)
Full-height episode covers (click to open full-resolution lightbox), inline HTML5 `<audio>` player, episode duration badges, and show notes modal.

![Podcasts View](Documentation/screenshots/podcasts.png)

### Blogs View (`site/category_blogs_*.html`)
Magazine card grid with automatic `og:image` extraction, 16:9 black-fill padding for vertical images, and reader modal.

![Blogs View](Documentation/screenshots/blogs.png)

### News View (`site/category_news_*.html`)
Compact newspaper list with thumbnails, source badges, summaries, and reader modal.

![News View](Documentation/screenshots/news.png)

### Feed Errors (`site/errors.html`)
Categorized error tracker (`<Category> - No Thumb`, `No Thumb`, `No Post`, `HTTP Error`, `Timeout`, `Connection / DNS`, `Parse / XML Error`) with quick-filter badges and copyable CLI `--retry` / `--remove` commands.

![Feed Errors](Documentation/screenshots/errors.png)

### Manage Feeds (`site/manage.html`)
DataTables-style feed table with Category/Status/Search filters and a CLI Command Modal (`#cliModal`) that generates copyable `python3 update.py ...` commands for adding, moving, renaming, removing, importing OPML, and changing category views.

![Manage Feeds](Documentation/screenshots/manage.png)

---

## Architecture

```text
Python_Rss_Reader/
├── config.py                    # Paths, category-to-view defaults, WEATHER_LOCATION
├── update.py                    # Main CLI & cronjob entry point
├── build_local_podcast_feeds.py # Generates local RSS 2.0 feed.xml for podcast archives
├── rss_reader/
│   ├── db.py                    # SQLite schema, CRUD, media cleanup, error tracking
│   ├── opml.py                  # 2-level & 3-level OPML import/export (strips category prefixes)
│   ├── fetcher.py               # Concurrent RSS/Atom fetcher, yt-dlp backfill, image downloader/padder
│   ├── dashboard.py             # Neofetch, wttr.in, World Clock, Gold/BRL quotes, disks, checkupdates
│   └── builder.py               # Static HTML + per-category JS data (assets/data/cat_<id>.js) generator
├── templates/                   # Jinja2 templates (AdminLTE 4 + High-Contrast Dark Theme)
├── static/                      # Local AdminLTE CSS/JS, reader.css, logo.svg, vendored libs & fonts
├── Documentation/
│   └── screenshots/             # UI screenshots
├── data/                        # (gitignored) SQLite DB (rss_reader.db) & downloaded media (feeds/, posts/)
└── site/                        # (gitignored) Generated static HTML/CSS/JS site
```

---

## Category Visualizations

Each category in `data/rss_reader.db` maps to a dedicated visualization in [templates/category.html](templates/category.html):

| View Type | Default Category | Layout & Features |
|---|---|---|
| `youtube` | `Videos` | 16:9 video grid, channel avatars, duration, source badge, YouTube embed modal |
| `podcast` | `Podcasts` | Full-height cover art with lightbox zoom, inline `<audio>` player, show notes |
| `blog` | `Blogs` | Multi-column magazine cards, `og:image` fallback, 16:9 vertical padding, reader modal |
| `news` | `News` | Newspaper list view with thumbnails, summaries, and reader modal |
| `social` | `Social Networks` | Compact social timeline cards |

---

## CLI Reference (`update.py`)

Every management action is performed via `update.py` (with verbose terminal progress and timings):

```bash
# Fetch all feeds, download thumbnails, and rebuild site/ (cronjob command)
python3 update.py

# Import feeds from an OPML file and fetch them
python3 update.py --import-opml tmp/All_Feeds.opml

# Add a feed by URL only (supports http(s)://, file://, or local /path/to/feed.xml)
python3 update.py --add-url "https://example.com/feed.xml" --category "Blogs" --subcategory "Technology"

# Rename, move, retry, or remove a feed by ID
python3 update.py --rename 42 "New Name"
python3 update.py --move 42 "Podcasts" "Music"
python3 update.py --retry 42
python3 update.py --remove 42

# Change a category's visualization template
python3 update.py --set-view 4 youtube

# Backfill full YouTube channel catalogs via yt-dlp (0 = entire catalog)
python3 update.py --backfill-youtube
python3 update.py --backfill-youtube --yt-limit 100

# Rebuild static HTML/JS from existing SQLite data without fetching feeds
python3 update.py --build-only
```

### Cronjob Example

```cron
0 * * * * cd /home/gabrielcalheiros/Documentos/Python_Rss_Reader && /usr/bin/python3 update.py >> data/cron.log 2>&1
```

---

## Local Podcast Archives (`build_local_podcast_feeds.py`)

[build_local_podcast_feeds.py](build_local_podcast_feeds.py) builds local RSS 2.0 `feed.xml` files with original release dates (`pubDate`), descriptions, artwork, and `file://` audio enclosures for backed-up podcasts in `/run/media/gabrielcalheiros/Gabriel_FIles/Podcasts/Com_Feed/` (`Nerdcast`, `Hardcore History`, `Máquina do Tempo`, and `Contra Versão`).

---

## Dependencies

- **Python 3.12+** (`sqlite3`, `concurrent.futures`, `xml.etree.ElementTree`, `zoneinfo`)
- **Packages:** `feedparser`, `Jinja2`, `beautifulsoup4`, `requests`, `Pillow`, `psutil`, `yt-dlp`
- **Optional System Tools (Dashboard):** `neofetch`, `checkupdates` (`pacman-contrib`)
