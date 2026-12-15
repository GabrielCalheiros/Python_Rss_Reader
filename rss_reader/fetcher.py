"""Concurrent RSS/Atom feed fetcher and normalizer."""

import calendar
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import io
import mimetypes
from pathlib import Path
import re
import shutil
from typing import Any
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup
import feedparser
from PIL import Image
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def _safe_get(url: str, timeout: int = 8) -> requests.Response:
    """GET a URL, falling back to verify=False if an external site has an expired/broken SSL cert."""
    try:
        return requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
    except requests.exceptions.SSLError:
        return requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT}, verify=False)

import config
from rss_reader import db

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def _strip_html(raw_html: str, max_len: int = 280) -> str:
    if not raw_html:
        return ""
    text = BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def _extract_first_image(raw_html: str, base_url: str = "") -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    for img in soup.find_all("img"):
        src = (img.get("src") or "").strip()
        if not src or src.startswith("data:"):
            continue
        resolved = urljoin(base_url, src) if base_url else src
        if resolved.startswith(("http://", "https://")):
            return resolved
    return ""


def _extract_post_image_from_page(post_url: str) -> str:
    """Fetch a post's HTML page and extract og:image, twitter:image, or first article <img>."""
    if not post_url or not post_url.startswith(("http://", "https://")):
        return ""
    try:
        r = _safe_get(post_url, timeout=8)
        if not r.ok:
            return ""
        soup = BeautifulSoup(r.text, "html.parser")
        for attr in ({"property": "og:image"}, {"name": "og:image"}, {"name": "twitter:image"}, {"property": "twitter:image"}):
            meta = soup.find("meta", attrs=attr)
            if meta and meta.get("content"):
                return urljoin(r.url, meta["content"].strip())
        container = soup.find("article") or soup.find("main") or soup.body
        if container:
            return _extract_first_image(str(container), base_url=r.url)
    except Exception:
        return ""
    return ""


def _parse_timestamp(entry: Any) -> tuple[str, int]:
    parsed = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
    if parsed:
        ts = int(calendar.timegm(parsed))
        dt = datetime.fromtimestamp(ts)
        return dt.strftime("%d/%m/%Y %H:%M:%S"), ts
    raw = getattr(entry, "published", "") or getattr(entry, "updated", "") or ""
    return str(raw)[:32], 0


def _extract_entry(entry: Any, feed_name: str) -> dict[str, Any]:
    title = str(getattr(entry, "title", "") or "Untitled").strip()
    link = str(getattr(entry, "link", "") or "").strip()
    guid = str(getattr(entry, "id", "") or link or title).strip()

    author = str(getattr(entry, "author", "") or "").strip()
    if not author and hasattr(entry, "authors") and entry.authors:
        author = str(entry.authors[0].get("name", "")).strip()
    if not author:
        author = feed_name

    published, published_ts = _parse_timestamp(entry)

    raw_content = ""
    if hasattr(entry, "content") and entry.content:
        raw_content = str(entry.content[0].get("value", ""))
    raw_summary = str(getattr(entry, "summary", "") or getattr(entry, "description", "") or "")
    content = raw_content or raw_summary
    summary = _strip_html(raw_summary or raw_content, max_len=260)

    # Image & media extraction
    image_url = ""
    media_url = ""
    yt_videoid = getattr(entry, "yt_videoid", None)
    if yt_videoid:
        image_url = f"https://img.youtube.com/vi/{yt_videoid}/hqdefault.jpg"
        media_url = f"https://www.youtube.com/embed/{yt_videoid}"

    if not image_url and hasattr(entry, "media_thumbnail") and entry.media_thumbnail:
        image_url = str(entry.media_thumbnail[0].get("url", ""))

    if not image_url and hasattr(entry, "image") and isinstance(entry.image, dict):
        image_url = str(entry.image.get("href", ""))

    if hasattr(entry, "media_content") and entry.media_content:
        for mc in entry.media_content:
            mc_url = str(mc.get("url", ""))
            mc_type = str(mc.get("type", ""))
            if not image_url and (mc_type.startswith("image/") or mc.get("medium") == "image"):
                image_url = mc_url
            if not media_url and (mc_type.startswith("audio/") or mc_type.startswith("video/")):
                media_url = mc_url

    if hasattr(entry, "enclosures") and entry.enclosures:
        for enc in entry.enclosures:
            enc_url = str(enc.get("href") or enc.get("url") or "")
            enc_type = str(enc.get("type", ""))
            clean_enc = enc_url.lower().split("?")[0]
            if not media_url and (
                enc_type.startswith("audio/")
                or clean_enc.endswith((".mp3", ".m4a", ".ogg", ".opus", ".wav"))
            ):
                media_url = enc_url
            if not image_url and (
                enc_type.startswith("image/")
                or clean_enc.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))
            ):
                image_url = enc_url

    if not image_url:
        image_url = _extract_first_image(content, base_url=link)

    duration = str(getattr(entry, "itunes_duration", "") or "").strip()

    views_count = ""
    if hasattr(entry, "media_statistics") and isinstance(entry.media_statistics, dict):
        views_count = str(entry.media_statistics.get("views", "")).strip()

    return {
        "guid": guid,
        "title": title,
        "link": link,
        "author": author,
        "published": published,
        "published_ts": published_ts,
        "summary": summary,
        "content": content,
        "image_url": image_url,
        "media_url": media_url,
        "duration": duration,
        "views_count": views_count,
    }


def _extract_feed_icon_candidates(parsed: Any, feed: dict[str, Any]) -> list[str]:
    """Return candidate feed thumbnail/favicon URLs (or local asset fallbacks) in priority order."""
    candidates: list[str] = []

    if feed.get("icon_url") and str(feed["icon_url"]).startswith("assets/"):
        candidates.append(str(feed["icon_url"]).strip())

    feed_meta = getattr(parsed, "feed", None)
    is_wordpress = False
    github_owners: list[str] = []

    if feed_meta:
        gen = str(feed_meta.get("generator", "") or "").lower()
        if "wordpress" in gen:
            is_wordpress = True
        img = feed_meta.get("image")
        if isinstance(img, dict) and img.get("href"):
            candidates.append(str(img["href"]).strip())
        for key in ("icon", "logo", "itunes_image"):
            val = feed_meta.get(key)
            if isinstance(val, dict) and val.get("href"):
                candidates.append(str(val["href"]).strip())
            elif isinstance(val, str) and val.strip():
                candidates.append(val.strip())

    site_url = (feed.get("html_url") or (feed_meta.get("link") if feed_meta else "") or "").strip()
    if not site_url.startswith(("http://", "https://")):
        xml_u = str(feed.get("xml_url", ""))
        if xml_u.startswith(("http://", "https://")):
            p = urlparse(xml_u)
            site_url = f"{p.scheme}://{p.netloc}/"

    if site_url.startswith(("http://", "https://")):
        page_imgs: list[str] = []
        try:
            r = requests.get(site_url, timeout=6, headers={"User-Agent": USER_AGENT})
            if r.ok:
                html_lower = r.text.lower()
                if "wp-content" in html_lower or "wordpress" in html_lower:
                    is_wordpress = True
                soup = BeautifulSoup(r.text, "html.parser")
                og = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "og:image"})
                if og and og.get("content"):
                    candidates.append(urljoin(r.url, og["content"].strip()))
                for rel in ("apple-touch-icon", "icon", "shortcut icon"):
                    link_tag = soup.find(
                        "link",
                        rel=lambda v: v and rel in (" ".join(v).lower() if isinstance(v, list) else v.lower()),
                    )
                    if link_tag and link_tag.get("href"):
                        href = link_tag["href"].strip()
                        if not href.startswith("data:"):
                            candidates.append(urljoin(r.url, href))
                for img_tag in soup.find_all("img"):
                    src = (img_tag.get("src") or "").strip()
                    if src and not src.startswith("data:"):
                        page_imgs.append(urljoin(r.url, src))
                for a_tag in soup.find_all("a", href=True):
                    m = re.search(r"https?://github\.com/([a-zA-Z0-9_.-]+)", a_tag["href"])
                    if m and m.group(1).lower() not in ("features", "pricing", "about", "login", "signup"):
                        github_owners.append(m.group(1))
        except Exception:
            pass
        candidates.append(urljoin(site_url, "/favicon.ico"))
        candidates.extend(page_imgs[:5])
        for owner in github_owners[:2]:
            candidates.append(f"https://github.com/{owner}.png?size=200")

    if is_wordpress:
        candidates.append("assets/img/wordpress.svg")
    if github_owners:
        candidates.append("assets/img/github.svg")

    seen: set[str] = set()
    unique: list[str] = []
    for c in candidates:
        if c and c not in seen:
            seen.add(c)
            unique.append(c)
    return unique


_EXT_MAP = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "image/x-icon": ".ico",
    "image/vnd.microsoft.icon": ".ico",
}


def _pad_vertical_to_16_9(raw_bytes: bytes) -> bytes | None:
    """If image is vertical/narrow (width/height < 1.35), pad with black sides to 16:9."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            w, h = img.size
            if w <= 0 or h <= 0:
                return None
            if (w / h) >= 1.35:
                return None
            target_w = max(w, round(h * 16 / 9))
            canvas = Image.new("RGB", (target_w, h), (0, 0, 0))
            rgb = img.convert("RGB")
            canvas.paste(rgb, ((target_w - w) // 2, 0))
            out = io.BytesIO()
            canvas.save(out, format="JPEG", quality=90)
            return out.getvalue()
    except Exception:
        return None


def _feed_folder_name(feed: dict[str, Any]) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(feed.get("name") or "feed")).strip("_")[:50]
    return f"{feed['id']}_{slug or 'feed'}"


def _download_image(url: str, kind: str = "post", feed_folder: str = "") -> tuple[str, str]:
    """
    Download an image URL into FEED_MEDIA_DIR (kind='feed') or
    POST_MEDIA_DIR / <feed_folder> (kind='post').
    Returns (relative_path, status) where status is 'cached', 'downloaded', 'empty', or 'failed'.
    """
    if not url:
        return "", "empty"

    if url.startswith("assets/img/"):
        static_file = config.STATIC_SRC_DIR / url.removeprefix("assets/")
        return (url, "cached") if static_file.exists() else ("", "failed")

    if url.startswith("file://"):
        src_path = Path(unquote(urlparse(url).path))
        if not src_path.exists() or not src_path.is_file():
            return "", "failed"
        sub_folder = "feeds" if kind == "feed" else (f"posts/{feed_folder}" if feed_folder else "posts")
        target_dir = config.FEED_MEDIA_DIR if kind == "feed" else (config.POST_MEDIA_DIR / feed_folder if feed_folder else config.POST_MEDIA_DIR)
        target_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        ext = src_path.suffix.lower() or ".jpg"
        data_bytes = src_path.read_bytes()
        if kind == "post" and ext not in (".svg", ".gif"):
            padded = _pad_vertical_to_16_9(data_bytes)
            if padded is not None:
                data_bytes = padded
                ext = ".jpg"
        filename = f"{digest}{ext}"
        (target_dir / filename).write_bytes(data_bytes)
        return f"assets/media/{sub_folder}/{filename}", "downloaded"

    sub_folder = "feeds" if kind == "feed" else (f"posts/{feed_folder}" if feed_folder else "posts")
    target_dir = config.FEED_MEDIA_DIR if kind == "feed" else (config.POST_MEDIA_DIR / feed_folder if feed_folder else config.POST_MEDIA_DIR)
    rel_prefix = f"assets/media/{sub_folder}/"

    if url.startswith("assets/media/"):
        local_file = config.MEDIA_DIR / url.removeprefix("assets/media/")
        if local_file.exists() and local_file.stat().st_size > 0:
            return url, "cached"
        return "", "failed"

    if not url.startswith(("http://", "https://")):
        return "", "empty"

    target_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]

    for existing in target_dir.glob(f"{digest}.*"):
        if existing.stat().st_size > 0:
            return f"{rel_prefix}{existing.name}", "cached"

    try:
        r = _safe_get(url, timeout=8)
        if not r.ok or not r.content:
            return "", "failed"
        ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype.startswith("text/"):
            return "", "failed"
        ext = _EXT_MAP.get(ctype)
        if not ext:
            guessed = mimetypes.guess_extension(ctype) if ctype else None
            ext = guessed if guessed in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".ico") else ".jpg"

        data_bytes = r.content
        if kind == "post" and ext not in (".svg", ".gif"):
            padded = _pad_vertical_to_16_9(data_bytes)
            if padded is not None:
                data_bytes = padded
                ext = ".jpg"

        filename = f"{digest}{ext}"
        (target_dir / filename).write_bytes(data_bytes)
        return f"{rel_prefix}{filename}", "downloaded"
    except Exception:
        return "", "failed"


def _classify_exception(exc: Exception) -> str:
    msg = str(exc).lower()
    if isinstance(exc, requests.Timeout) or "timed out" in msg or "timeout" in msg:
        return "Timeout"
    if isinstance(exc, requests.HTTPError) or "http" in msg and any(c in msg for c in ("403", "404", "429", "500", "502", "503", "client error", "server error")):
        return "HTTP Error"
    if isinstance(exc, requests.ConnectionError) or any(k in msg for k in ("name resolution", "dns", "connection", "ssl", "certificate")):
        return "Connection / DNS"
    if any(k in msg for k in ("xml", "syntax", "encoding", "parse")):
        return "Parse / XML Error"
    return "Other"


def resolve_feed_url(raw_url: str) -> tuple[str, str]:
    """
    Resolve a user-supplied URL (e.g. YouTube @handle, /channel/, or blog homepage)
    into (xml_url, html_url).
    """
    url = raw_url.strip()
    if not url.startswith(("http://", "https://")):
        return url, ""

    parsed_u = urlparse(url)
    host = parsed_u.netloc.lower()

    # 1. Direct YouTube channel_id URL -> RSS
    if "youtube.com" in host and "feeds/videos.xml" not in parsed_u.path:
        m_direct = re.search(r"/channel/(UC[a-zA-Z0-9_-]+)", parsed_u.path)
        if m_direct:
            cid = m_direct.group(1)
            return f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", f"https://www.youtube.com/channel/{cid}"
        try:
            r = _safe_get(url, timeout=10)
            if r.ok:
                m_cid = (
                    re.search(r'"channelId":"(UC[a-zA-Z0-9_-]+)"', r.text)
                    or re.search(r'channel_id=(UC[a-zA-Z0-9_-]+)', r.text)
                )
                if m_cid:
                    cid = m_cid.group(1)
                    return f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", f"https://www.youtube.com/channel/{cid}"
        except Exception:
            pass

    # 1b. BitChute channel URL -> canonical channel URL (handled via BitChute API)
    if "bitchute.com" in host:
        m_bc = re.search(r"/(?:channel|feeds/rss/channel)/([a-zA-Z0-9_-]+)", parsed_u.path)
        if m_bc:
            cid = m_bc.group(1)
            canon = f"https://www.bitchute.com/channel/{cid}/"
            return canon, canon

    # 2. Generic HTML page -> check <link rel="alternate" type="application/rss+xml|atom+xml">
    try:
        r = _safe_get(url, timeout=10)
        ctype = (r.headers.get("Content-Type") or "").lower()
        if r.ok and "html" in ctype:
            soup = BeautifulSoup(r.text, "html.parser")
            for link in soup.find_all("link", rel=lambda v: v and "alternate" in str(v).lower()):
                t = (link.get("type") or "").lower()
                href = (link.get("href") or "").strip()
                if href and ("rss" in t or "atom" in t):
                    return urljoin(r.url, href), r.url
    except Exception:
        pass

    return url, ""


def _fetch_bitchute_api(
    feed: dict[str, Any], channel_id: str, limit: int = 50, verbose: bool = False, prefix: str = ""
) -> tuple[int, int, str | None]:
    """Fetch BitChute channel metadata and videos via api.bitchute.com/api/beta."""
    feed_id = feed["id"]
    feed_folder = _feed_folder_name(feed)
    try:
        ch_r = requests.post(
            "https://api.bitchute.com/api/beta/channel",
            json={"channel_id": channel_id},
            timeout=config.FETCH_TIMEOUT_SECONDS,
            headers={"User-Agent": USER_AGENT},
        )
        ch_r.raise_for_status()
        ch_data = ch_r.json()
        ch_name = str(ch_data.get("channel_name") or "").strip()
        if ch_name and feed.get("name") == feed.get("xml_url"):
            db.update_feed_metadata(feed_id, name=ch_name, html_url=f"https://www.bitchute.com/channel/{channel_id}/")
            feed["name"] = ch_name
            feed_folder = _feed_folder_name(feed)

        all_videos: list[dict[str, Any]] = []
        offset = 0
        batch_size = 50
        while True:
            to_fetch = batch_size if limit <= 0 else min(batch_size, limit - len(all_videos))
            if to_fetch <= 0:
                break
            vr = requests.post(
                "https://api.bitchute.com/api/beta/channel/videos",
                json={"channel_id": channel_id, "limit": to_fetch, "offset": offset},
                timeout=config.FETCH_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT},
            )
            vr.raise_for_status()
            vids = vr.json().get("videos") or []
            if not vids:
                break
            all_videos.extend(vids)
            if len(vids) < to_fetch:
                break
            offset += len(vids)

        if not all_videos:
            err_msg = "Feed returned 0 entries"
            db.update_feed_status(feed_id, error=err_msg, error_category="No Post")
            return feed_id, 0, err_msg

        normalized = []
        total_vids = len(all_videos)
        for idx, v in enumerate(all_videos, start=1):
            vid = str(v.get("video_id") or "").strip()
            if not vid:
                continue
            title = str(v.get("video_name") or "Untitled").strip()
            raw_dt = str(v.get("date_published") or "").strip()
            ts, pub_str = 0, ""
            if raw_dt:
                try:
                    dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
                    ts = int(dt.timestamp())
                    pub_str = dt.astimezone().strftime("%d/%m/%Y %H:%M:%S")
                except Exception:
                    pass
            thumb_url = str(v.get("thumbnail_url") or "").strip()
            local_img, img_status = _download_image(thumb_url, kind="post", feed_folder=feed_folder) if thumb_url else ("", "no image")
            if verbose:
                short_title = title[:60] + ("…" if len(title) > 60 else "")
                print(f"    -> [{idx}/{total_vids}] BitChute: \"{short_title}\" (thumb: {img_status})", flush=True)
            normalized.append(
                {
                    "guid": f"https://www.bitchute.com/video/{vid}/",
                    "title": title,
                    "link": f"https://www.bitchute.com/video/{vid}/",
                    "author": feed["name"],
                    "published": pub_str,
                    "published_ts": ts,
                    "summary": _strip_html(str(v.get("description") or ""), max_len=260),
                    "content": str(v.get("description") or ""),
                    "image_url": local_img,
                    "media_url": f"https://www.bitchute.com/embed/{vid}/",
                    "duration": str(v.get("duration") or ""),
                    "views_count": str(v.get("view_count") or ""),
                }
            )

        inserted = db.upsert_entries(feed_id, normalized)

        # Download channel thumbnail
        raw_icon = str(ch_data.get("thumbnail_url") or "").strip()
        if not raw_icon and normalized:
            raw_icon = normalized[0]["image_url"]
        local_icon, _ = _download_image(raw_icon, kind="feed") if raw_icon else ("", "empty")
        if local_icon and local_icon != feed.get("icon_url"):
            db.update_feed_icon(feed_id, local_icon)

        db.update_feed_status(feed_id, error=None, error_category=None)
        if verbose:
            print(f"{prefix}OK {feed['name']}: +{inserted} BitChute videos (scanned {total_vids})", flush=True)
        return feed_id, inserted, None
    except Exception as exc:
        err_msg = str(exc)[:300]
        err_cat = _classify_exception(exc)
        db.update_feed_status(feed_id, error=err_msg, error_category=err_cat)
        if verbose:
            print(f"{prefix}ERROR [{err_cat}] {feed['name']}: {err_msg}", flush=True)
        return feed_id, 0, err_msg


def fetch_single_feed(
    feed: dict[str, Any], verbose: bool = False, prefix: str = ""
) -> tuple[int, int, str | None]:
    """Fetch one feed, download thumbnails locally, and store new entries."""
    feed_id = feed["id"]
    xml_url = feed["xml_url"]
    if verbose:
        print(f"{prefix}Fetching {feed['name']} ({xml_url})...", flush=True)
    m_bc = re.search(r"bitchute\.com/(?:channel|feeds/rss/channel)/([a-zA-Z0-9_-]+)", xml_url)
    if m_bc:
        return _fetch_bitchute_api(feed, m_bc.group(1), limit=50, verbose=verbose, prefix=prefix)
    try:
        if xml_url.startswith("file://"):
            local_xml = Path(unquote(urlparse(xml_url).path))
            parsed = feedparser.parse(local_xml.read_bytes())
        else:
            resp = requests.get(
                xml_url,
                timeout=config.FETCH_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT},
            )
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)

        # Auto-populate feed name / html_url if feed was added with URL only
        feed_meta = getattr(parsed, "feed", None)
        if feed_meta:
            auto_name = str(feed_meta.get("title", "")).strip() if feed.get("name") == xml_url else None
            auto_html = str(feed_meta.get("link", "")).strip() if not feed.get("html_url") else None
            if auto_name or auto_html:
                db.update_feed_metadata(feed_id, name=auto_name, html_url=auto_html)
                if auto_name:
                    feed["name"] = auto_name
                if auto_html:
                    feed["html_url"] = auto_html

        if not parsed.entries:
            err_msg = "Feed returned 0 entries"
            db.update_feed_status(feed_id, error=err_msg, error_category="No Post")
            if verbose:
                print(f"    -> ERROR [No Post]: {err_msg}", flush=True)
            return feed_id, 0, err_msg

        raw_entries = (
            parsed.entries[: config.MAX_ENTRIES_PER_FEED]
            if config.MAX_ENTRIES_PER_FEED and config.MAX_ENTRIES_PER_FEED > 0
            else parsed.entries
        )
        total_posts = len(raw_entries)
        cat_lower = str(feed.get("category_name", "")).strip().lower()
        is_video_feed = feed.get("view_type") == "youtube" or cat_lower == "videos"
        is_blog_feed = feed.get("view_type") == "blog" or cat_lower == "blogs"
        existing_imgs = db.get_existing_entry_images(feed_id)

        feed_folder = _feed_folder_name(feed)
        missing_post_thumbs: list[str] = []
        normalized = []
        for idx, e in enumerate(raw_entries, start=1):
            item = _extract_entry(e, feed["name"])
            cached_img = existing_imgs.get(item["guid"], "")
            if cached_img and not item["image_url"]:
                item["image_url"] = cached_img
            elif not item["image_url"] and item["link"]:
                item["image_url"] = _extract_post_image_from_page(item["link"])

            if item["image_url"]:
                local_img, img_status = _download_image(item["image_url"], kind="post", feed_folder=feed_folder)
                item["image_url"] = local_img
            else:
                img_status = "no image"

            if not item["image_url"]:
                missing_post_thumbs.append(item["title"][:40])
            if verbose:
                short_title = item["title"][:60] + ("…" if len(item["title"]) > 60 else "")
                print(f"    -> [{idx}/{total_posts}] Post: \"{short_title}\" (thumb: {img_status})", flush=True)
            normalized.append(item)

        inserted = db.upsert_entries(feed_id, normalized)

        # Download feed-level thumbnail/avatar locally (with favicon fallback)
        candidates = _extract_feed_icon_candidates(parsed, feed)
        local_icon = ""
        icon_status = "empty"
        for cand in candidates:
            local_icon, icon_status = _download_image(cand, kind="feed")
            if local_icon:
                break
        if verbose:
            print(f"    -> Feed thumb: {icon_status}", flush=True)

        if not local_icon:
            err_msg = (
                "Could not find feed thumbnail"
                if not candidates
                else f"Could not download feed thumbnail ({candidates[0]})"
            )
            db.update_feed_status(feed_id, error=err_msg, error_category="No Thumb")
            if verbose:
                print(f"    -> ERROR [No Thumb]: {err_msg}", flush=True)
            return feed_id, inserted, err_msg

        if local_icon != feed.get("icon_url"):
            db.update_feed_icon(feed_id, local_icon)

        if missing_post_thumbs:
            cat_name = str(feed.get("category_name") or "General").strip()
            err_cat = f"{cat_name} - No Thumb"
            err_msg = f"{len(missing_post_thumbs)} post(s) missing thumbnail (e.g. {missing_post_thumbs[0]})"
            db.update_feed_status(feed_id, error=err_msg, error_category=err_cat)
            if verbose:
                print(f"    -> ERROR [{err_cat}]: {err_msg}", flush=True)
            return feed_id, inserted, err_msg

        db.update_feed_status(feed_id, error=None, error_category=None)
        if verbose:
            print(f"    -> OK {feed['name']}: +{inserted} new entries", flush=True)
        return feed_id, inserted, None
    except Exception as exc:
        err_msg = str(exc)[:300]
        err_cat = _classify_exception(exc)
        db.update_feed_status(feed_id, error=err_msg, error_category=err_cat)
        if verbose:
            print(f"    -> ERROR [{err_cat}] {feed['name']}: {err_msg}", flush=True)
        return feed_id, 0, err_msg


def update_all_feeds(verbose: bool = True) -> dict[str, Any]:
    """Fetch all feeds concurrently and return a summary dict."""
    feeds = db.list_feeds()
    total = len(feeds)
    if total == 0:
        return {"total_feeds": 0, "new_entries": 0, "errors": 0}

    new_entries = 0
    errors = 0
    with ThreadPoolExecutor(max_workers=config.FETCH_MAX_WORKERS) as pool:
        future_map = {
            pool.submit(fetch_single_feed, f, verbose, f"[{i}/{total}] "): f
            for i, f in enumerate(feeds, start=1)
        }
        for future in as_completed(future_map):
            _, inserted, err = future.result()
            new_entries += inserted
            if err:
                errors += 1

    return {"total_feeds": total, "new_entries": new_entries, "errors": errors}


def _format_duration(seconds: Any) -> str:
    if not seconds:
        return ""
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return ""
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def backfill_youtube_channel(
    feed: dict[str, Any], limit: int = 0, verbose: bool = True, prefix: str = ""
) -> tuple[int, int, str | None]:
    """Fetch full (or limited) video catalog for a YouTube RSS feed using yt-dlp."""
    import yt_dlp

    xml_url = feed.get("xml_url", "")
    m = re.search(r"channel_id=(UC[a-zA-Z0-9_-]+)", xml_url)
    if not m:
        return feed["id"], 0, "Not a YouTube channel_id feed"

    channel_id = m.group(1)
    channel_url = f"https://www.youtube.com/channel/{channel_id}/videos"
    if verbose:
        print(f"{prefix}Backfilling YouTube catalog: {feed['name']} ({channel_url})...", flush=True)

    opts: dict[str, Any] = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
        "extractor_args": {"youtubetab": {"approximate_date": ["1"]}},
    }
    if limit > 0:
        opts["playlistend"] = limit

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(channel_url, download=False)
        raw_entries = info.get("entries") or []
        total_vids = len(raw_entries)
        feed_folder = _feed_folder_name(feed)
        normalized = []
        for idx, e in enumerate(raw_entries, start=1):
            vid = e.get("id")
            if not vid:
                continue
            title = str(e.get("title") or "Untitled").strip()
            thumb_url = f"https://img.youtube.com/vi/{vid}/hqdefault.jpg"
            local_img, img_status = _download_image(thumb_url, kind="post", feed_folder=feed_folder)
            if verbose:
                short_title = title[:60] + ("…" if len(title) > 60 else "")
                print(f"    -> [{idx}/{total_vids}] Video: \"{short_title}\" (thumb: {img_status})", flush=True)
            ts = int(e.get("timestamp") or 0)
            pub_str = datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M:%S") if ts else ""
            normalized.append(
                {
                    "guid": f"yt:video:{vid}",
                    "title": title,
                    "link": f"https://www.youtube.com/watch?v={vid}",
                    "author": feed["name"],
                    "published": pub_str,
                    "published_ts": ts,
                    "summary": "",
                    "content": "",
                    "image_url": local_img,
                    "media_url": f"https://www.youtube.com/embed/{vid}",
                    "duration": _format_duration(e.get("duration")),
                    "views_count": str(e.get("view_count") or ""),
                }
            )
        inserted = db.upsert_entries(feed["id"], normalized)
        if verbose:
            print(f"    -> OK {feed['name']}: +{inserted} backfilled videos (total scanned: {total_vids})", flush=True)
        return feed["id"], inserted, None
    except Exception as exc:
        err = str(exc)[:300]
        if verbose:
            print(f"    -> ERROR {feed['name']}: {err}", flush=True)
        return feed["id"], 0, err


def backfill_all_youtube(limit: int = 0, verbose: bool = True) -> dict[str, Any]:
    """Backfill full YouTube catalogs for all YouTube channel feeds in DB."""
    yt_feeds = [f for f in db.list_feeds() if "youtube.com/feeds/videos.xml?channel_id=" in f.get("xml_url", "")]
    total = len(yt_feeds)
    new_entries = 0
    errors = 0
    for idx, feed in enumerate(yt_feeds, start=1):
        _, inserted, err = backfill_youtube_channel(feed, limit=limit, verbose=verbose, prefix=f"[{idx}/{total}] ")
        new_entries += inserted
        if err:
            errors += 1
    return {"total_channels": total, "new_entries": new_entries, "errors": errors}


def backfill_all_bitchute(limit: int = 0, verbose: bool = True) -> dict[str, Any]:
    """Backfill full BitChute catalogs for all BitChute channel feeds in DB."""
    bc_feeds = [
        f for f in db.list_feeds()
        if "bitchute.com/channel/" in f.get("xml_url", "")
        or "api.bitchute.com/feeds/rss/channel/" in f.get("xml_url", "")
    ]
    total = len(bc_feeds)
    new_entries = 0
    errors = 0
    for idx, feed in enumerate(bc_feeds, start=1):
        m = re.search(r"/(?:channel|feeds/rss/channel)/([a-zA-Z0-9_-]+)", feed["xml_url"])
        if not m:
            continue
        _, inserted, err = _fetch_bitchute_api(feed, m.group(1), limit=limit, verbose=verbose, prefix=f"[{idx}/{total}] ")
        new_entries += inserted
        if err:
            errors += 1
    return {"total_channels": total, "new_entries": new_entries, "errors": errors}
