"""Static HTML site generator using Jinja2 and AdminLTE 4."""

import json
import re
import shutil
import time
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape

import config
from rss_reader import dashboard, db

VIEW_ICONS = {
    "youtube": "bi-play-btn-fill",
    "news": "bi-newspaper",
    "blog": "bi-journal-richtext",
    "podcast": "bi-mic-fill",
    "social": "bi-chat-square-text-fill",
}

SUBCATEGORY_ICON_RULES = [
    (("sport", "futebol", "mma"), "bi-trophy-fill"),
    (("game", "gaming"), "bi-controller"),
    (("culture", "art", "literature", "cinema", "film"), "bi-palette-fill"),
    (("politic", "government"), "bi-bank2"),
    (("geopolitic", "war", "military"), "bi-shield-shaded"),
    (("america", "world", "region"), "bi-globe-americas"),
    (("finance", "econom", "crypto", "money"), "bi-currency-bitcoin"),
    (("release", "software", "linux", "os"), "bi-box-seam-fill"),
    (("tech", "opsec", "privacy", "security", "program", "web", "dev"), "bi-cpu-fill"),
    (("music", "audio"), "bi-music-note-beamed"),
    (("religion", "spirit", "catholic", "orthodox", "theolog"), "bi-stars"),
    (("history", "philosoph", "book"), "bi-book-half"),
    (("comedy", "humor"), "bi-emoji-laughing-fill"),
    (("health", "fitness", "psychedelic"), "bi-heart-pulse-fill"),
    (("science", "physics", "space"), "bi-rocket-takeoff-fill"),
    (("archive",), "bi-archive-fill"),
    (("twitter", "x "), "bi-twitter-x"),
    (("telegram",), "bi-telegram"),
    (("variedad", "general", "misc"), "bi-collection-fill"),
]


def _subcategory_icon(name: str) -> str:
    low = name.strip().lower()
    for keywords, icon in SUBCATEGORY_ICON_RULES:
        if any(k in low for k in keywords):
            return icon
    return "bi-tag-fill"


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "category"


def _source_platform(url: str, fallback_url: str = "") -> str:
    raw = url or fallback_url
    if not raw:
        return "Web"
    host = urlparse(raw).netloc.lower().removeprefix("www.")
    if "youtube.com" in host or "youtu.be" in host:
        return "YouTube"
    if "bitchute.com" in host:
        return "BitChute"
    if "odysee.com" in host or "lbry.tv" in host:
        return "Odysee"
    if "rumble.com" in host:
        return "Rumble"
    if "vimeo.com" in host:
        return "Vimeo"
    if "dailymotion.com" in host:
        return "Dailymotion"
    if "twitch.tv" in host:
        return "Twitch"
    if "archive.org" in host:
        return "Archive.org"
    return host or "Web"


def _sync_media_dir(src_dir: Path, dst_dir: Path) -> tuple[int, int]:
    """Incrementally copy media files that are new or changed, and prune removed ones."""
    copied = 0
    skipped = 0
    expected: set[Path] = set()
    for src_file in src_dir.rglob("*"):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(src_dir)
        expected.add(rel)
        dst_file = dst_dir / rel
        if dst_file.exists() and dst_file.stat().st_size == src_file.stat().st_size:
            skipped += 1
            continue
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)
        copied += 1

    if dst_dir.exists():
        for dst_file in dst_dir.rglob("*"):
            if dst_file.is_file() and dst_file.relative_to(dst_dir) not in expected:
                dst_file.unlink()
    return copied, skipped


def build_static_site(verbose: bool = True) -> Path:
    """Render the complete static RSS reader into config.SITE_DIR."""
    t_total = time.perf_counter()
    config.SITE_DIR.mkdir(parents=True, exist_ok=True)

    # Copy static assets (AdminLTE CSS/JS + vendor + reader.css + logo)
    t0 = time.perf_counter()
    assets_dst = config.SITE_DIR / "assets"
    assets_dst.mkdir(parents=True, exist_ok=True)
    for sub in ("css", "js", "img", "vendor"):
        src_sub = config.STATIC_SRC_DIR / sub
        if src_sub.exists():
            shutil.copytree(src_sub, assets_dst / sub, dirs_exist_ok=True)
    if verbose:
        print(f"  [build] Static assets synced ({time.perf_counter() - t0:.2f}s)", flush=True)

    # Incrementally sync downloaded offline media (feed/entry thumbnails)
    t0 = time.perf_counter()
    if config.MEDIA_DIR.exists():
        copied, skipped = _sync_media_dir(config.MEDIA_DIR, assets_dst / "media")
        if verbose:
            print(
                f"  [build] Media synced: {copied} copied, {skipped} cached ({time.perf_counter() - t0:.2f}s)",
                flush=True,
            )

    # Remove stale category pages
    for old_page in config.SITE_DIR.glob("category_*.html"):
        old_page.unlink()

    env = Environment(
        loader=FileSystemLoader(str(config.TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
    )

    categories = db.list_categories()
    for cat in categories:
        cat["filename"] = f"category_{_slugify(cat['name'])}_{cat['id']}.html"
        cat["icon"] = VIEW_ICONS.get(cat["view_type"], "bi-rss")
        subs = db.list_subcategories(cat["id"])
        for s in subs:
            s["icon"] = _subcategory_icon(s["name"])
        cat["subcategories"] = subs

    stats = db.get_stats()
    dash = dashboard.collect_dashboard_data(verbose=verbose)
    feeds = db.list_feeds()
    error_feeds = db.list_error_feeds()

    common_ctx = {
        "site_title": config.SITE_TITLE,
        "categories": categories,
        "stats": stats,
    }

    # 1. Dashboard (index.html)
    index_html = env.get_template("index.html").render(
        **common_ctx,
        active_page="index",
        active_category_id=None,
        dash=dash,
    )
    (config.SITE_DIR / "index.html").write_text(index_html, encoding="utf-8")

    # 2. Per-category pages + external JS data (unlimited entries, fast DOM pagination)
    data_dir = assets_dst / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cat_tpl = env.get_template("category.html")
    for cat in categories:
        subcategories = db.list_subcategories(cat["id"])
        cat_feeds = db.list_feeds(cat["id"])
        entries = db.get_entries_by_category(cat["id"], limit=0)
        js_entries = []
        for entry in entries:
            js_entries.append(
                {
                    "id": entry["id"],
                    "feed_id": entry["feed_id"],
                    "feed_name": entry["feed_name"],
                    "feed_icon_url": entry["feed_icon_url"],
                    "subcategory_name": entry["subcategory_name"],
                    "title": entry["title"],
                    "link": entry["link"],
                    "published": entry["published"],
                    "published_ts": entry["published_ts"],
                    "summary": entry["summary"],
                    "content": entry["content"],
                    "image_url": entry["image_url"],
                    "media_url": entry["media_url"],
                    "duration": entry["duration"],
                    "views_count": entry["views_count"],
                    "source_platform": _source_platform(
                        entry.get("link", ""), entry.get("feed_html_url", "")
                    ),
                }
            )
        data_filename = f"cat_{cat['id']}.js"
        (data_dir / data_filename).write_text(
            "window.CATEGORY_ENTRIES = " + json.dumps(js_entries, ensure_ascii=False) + ";\n",
            encoding="utf-8",
        )
        cat_html = cat_tpl.render(
            **common_ctx,
            active_page="category",
            active_category_id=cat["id"],
            category=cat,
            subcategories=subcategories,
            cat_feeds=cat_feeds,
            total_entries=len(js_entries),
            data_filename=data_filename,
        )
        (config.SITE_DIR / cat["filename"]).write_text(cat_html, encoding="utf-8")

    # 3. Manage Feeds page
    manage_html = env.get_template("manage.html").render(
        **common_ctx,
        active_page="manage",
        active_category_id=None,
        feeds=feeds,
        available_views=config.AVAILABLE_VIEWS,
    )
    (config.SITE_DIR / "manage.html").write_text(manage_html, encoding="utf-8")

    # 4. Feed Errors page
    error_counts: dict[str, int] = {}
    for ef in error_feeds:
        ecat = ef.get("error_category") or "Other"
        error_counts[ecat] = error_counts.get(ecat, 0) + 1

    errors_html = env.get_template("errors.html").render(
        **common_ctx,
        active_page="errors",
        active_category_id=None,
        error_feeds=error_feeds,
        error_counts=error_counts,
    )
    (config.SITE_DIR / "errors.html").write_text(errors_html, encoding="utf-8")

    if verbose:
        print(f"  [build] Total static build time: {time.perf_counter() - t_total:.2f}s", flush=True)

    return config.SITE_DIR
