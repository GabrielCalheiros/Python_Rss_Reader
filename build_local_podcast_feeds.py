#!/usr/bin/env python3
"""
Generates local RSS 2.0 XML feeds (feed.xml) with accurate release dates,
descriptions, thumbnails, and file:// audio enclosures for backed-up podcasts in
/run/media/gabrielcalheiros/Gabriel_FIles/Podcasts/Com_Feed/.
"""

from datetime import datetime, timezone
from email.utils import format_datetime
import json
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import feedparser
import requests

PODCASTS_ROOT = Path("/run/media/gabrielcalheiros/Gabriel_FIles/Podcasts")
ACTIVE_ROOT = PODCASTS_ROOT / "Com_Feed"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}


def _rfc2822(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return format_datetime(dt)


def _write_rss(
    out_path: Path,
    title: str,
    link: str,
    description: str,
    image_url: str,
    items: list[dict],
) -> None:
    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
            "xmlns:media": "http://search.yahoo.com/mrss/",
        },
    )
    ch = ET.SubElement(rss, "channel")
    ET.SubElement(ch, "title").text = title
    ET.SubElement(ch, "link").text = link
    ET.SubElement(ch, "description").text = description
    if image_url:
        img_el = ET.SubElement(ch, "image")
        ET.SubElement(img_el, "url").text = image_url
        ET.SubElement(img_el, "title").text = title
        ET.SubElement(img_el, "link").text = link
        ET.SubElement(ch, "itunes:image", {"href": image_url})

    for it in items:
        el = ET.SubElement(ch, "item")
        ET.SubElement(el, "title").text = it["title"]
        ET.SubElement(el, "guid").text = it["guid"]
        ET.SubElement(el, "link").text = it.get("link", it["enclosure_url"])
        if it.get("pubDate"):
            ET.SubElement(el, "pubDate").text = it["pubDate"]
        ET.SubElement(el, "description").text = it.get("description", "")
        if it.get("duration"):
            ET.SubElement(el, "itunes:duration").text = str(it["duration"])
        if it.get("image_url"):
            ET.SubElement(el, "itunes:image", {"href": it["image_url"]})
            ET.SubElement(el, "media:thumbnail", {"url": it["image_url"]})
        ET.SubElement(
            el,
            "enclosure",
            {
                "url": it["enclosure_url"],
                "length": str(it.get("length", 0)),
                "type": it.get("mime", "audio/mpeg"),
            },
        )

    ET.indent(rss, space="  ")
    out_path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode"), encoding="utf-8")
    print(f"Wrote {out_path} ({len(items)} episodes)", flush=True)


def build_nerdcast(folder: Path) -> None:
    print("Building Nerdcast (Arquivo) feed...", flush=True)
    mp3s = sorted(folder.glob("nerdcast_*.mp3"))
    ep_map: dict[str, Path] = {}
    for p in mp3s:
        m = re.match(r"nerdcast_(\d+)", p.stem, re.I)
        if m:
            ep_map[str(int(m.group(1)))] = p

    r = requests.get("https://jovemnerd.com.br/feed-nerdcast/", headers=HEADERS, timeout=20)
    r.raise_for_status()
    parsed = feedparser.parse(r.content)
    feed_img = (parsed.feed.get("image") or {}).get("href", "")

    # Fetch real per-episode artwork from Jovem Nerd WP API
    api_images: dict[str, str] = {}
    for page in range(1, 30):
        try:
            ar = requests.get(
                f"https://api.jovemnerd.com.br/wp-json/jovemnerd/v1/nerdcasts?per_page=100&page={page}",
                headers=HEADERS,
                timeout=15,
            )
            if not ar.ok:
                break
            batch = ar.json()
            if not batch:
                break
            for ep in batch:
                if ep.get("product") not in (None, "nerdcast", "NerdCast"):
                    continue
                ep_num = str(ep.get("episode") or "").strip()
                if ep_num.isdigit():
                    num_key = str(int(ep_num))
                    if num_key not in api_images and ep.get("image"):
                        api_images[num_key] = ep["image"]
        except Exception:
            break
    print(f"  Loaded {len(api_images)} episode covers from Jovem Nerd API", flush=True)

    items = []
    matched = set()
    for e in parsed.entries:
        title = str(e.get("title", ""))
        m = re.search(r"nerdcast\s+(\d+)", title, re.I)
        if not m:
            continue
        num = str(int(m.group(1)))
        if num not in ep_map or num in matched:
            continue
        matched.add(num)
        local_mp3 = ep_map[num]
        img = ""
        if e.get("image") and isinstance(e["image"], dict):
            img = e["image"].get("href", "")
        if not img:
            img = api_images.get(num, "")
        items.append(
            {
                "title": title,
                "guid": f"nerdcast-local-{num}",
                "link": e.get("link", ""),
                "pubDate": e.get("published", ""),
                "description": e.get("summary", ""),
                "duration": e.get("itunes_duration", ""),
                "image_url": img,
                "enclosure_url": local_mp3.as_uri(),
                "length": local_mp3.stat().st_size,
                "mime": "audio/mpeg",
            }
        )

    _write_rss(
        folder / "feed.xml",
        "NerdCast (Arquivo Local)",
        "https://jovemnerd.com.br/nerdcast/",
        "Arquivo local dos episódios clássicos do NerdCast.",
        feed_img,
        items,
    )


def _hh_norm(s: str) -> str:
    s = re.sub(r"^\d{4}-\d{2}-\d{2}\s*-\s*", "", s)
    s = re.sub(r"^(?:episode\s*\d+|\d+(?:_\d+)?(?:\s*extra)?)\s*[-_]*\s*", "", s, flags=re.I)
    s = re.sub(r"^\(?(?:blitz|extra)\)?\s*", "", s, flags=re.I)
    return re.sub(r"[^a-z0-9]", "", s.lower())


def build_hardcore_history(folder: Path) -> None:
    print("Building Hardcore History feed...", flush=True)
    r = requests.get("https://archive.org/metadata/hh-archive-anon-v3", timeout=20)
    r.raise_for_status()
    arch_dates: dict[str, str] = {}
    for f in r.json().get("files", []):
        name = f.get("name", "")
        if name.lower().endswith(".mp3"):
            m = re.match(r"^(\d{4}-\d{2}-\d{2})\s*-\s*(.+)\.mp3$", name, re.I)
            if m:
                arch_dates[_hh_norm(m.group(2))] = m.group(1)

    items = []
    for mp3 in sorted(folder.glob("*.mp3")):
        date_str = ""
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\s*-\s*", mp3.stem)
        if m:
            date_str = m.group(1)
        else:
            date_str = arch_dates.get(_hh_norm(mp3.stem), "")
        pub_date = ""
        if date_str:
            dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            pub_date = _rfc2822(dt)
        thumb = folder / f"{mp3.name}_thumb.jpg"
        if not thumb.exists():
            thumb = folder / f"{mp3.stem}.png"
        items.append(
            {
                "title": mp3.stem,
                "guid": f"hh-local-{_hh_norm(mp3.stem)}",
                "pubDate": pub_date,
                "description": f"Dan Carlin's Hardcore History — {mp3.stem}",
                "image_url": thumb.as_uri() if thumb.exists() else "",
                "enclosure_url": mp3.as_uri(),
                "length": mp3.stat().st_size,
                "mime": "audio/mpeg",
            }
        )

    feed_img = items[0]["image_url"] if items else ""
    _write_rss(
        folder / "feed.xml",
        "Hardcore History (Arquivo Local)",
        "https://www.dancarlin.com/hardcore-history-series/",
        "Arquivo local do Hardcore History com datas de lançamento originais.",
        feed_img,
        items,
    )


def build_maquina_do_tempo(folder: Path) -> None:
    print("Building Máquina do Tempo feed (scraping ocktock.com.br)...", flush=True)
    ep_meta: dict[str, dict] = {}
    feed_img = ""
    page = 1
    while page <= 25:
        url = (
            "https://ocktock.com.br/category/maquina-do-tempo/"
            if page == 1
            else f"https://ocktock.com.br/category/maquina-do-tempo/page/{page}/"
        )
        r = requests.get(url, headers=HEADERS, timeout=15)
        if r.status_code == 404:
            break
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        articles = soup.find_all("article")
        if not articles:
            break
        for art in articles:
            h = art.find(["h1", "h2", "h3"])
            if not h:
                continue
            title = h.get_text(" ", strip=True)
            m = re.search(r"#(\d+)", title)
            if not m:
                continue
            num = str(int(m.group(1)))
            a_tag = h.find("a", href=True)
            link = a_tag["href"] if a_tag else ""
            t_tag = art.find("time")
            pub_date = ""
            if t_tag and t_tag.get("datetime"):
                try:
                    dt = datetime.fromisoformat(t_tag["datetime"].replace("Z", "+00:00"))
                    pub_date = _rfc2822(dt)
                except Exception:
                    pass
            img_tag = art.find("img")
            img_url = (img_tag.get("src") or img_tag.get("data-src") or "") if img_tag else ""
            if img_url and not feed_img:
                feed_img = img_url
            p_tag = art.find("p")
            desc = p_tag.get_text(" ", strip=True) if p_tag else title
            ep_meta[num] = {
                "title": title,
                "link": link,
                "pubDate": pub_date,
                "image_url": img_url,
                "description": desc,
            }
        page += 1

    items = []
    for mp3 in sorted(folder.glob("maquina*.mp3")):
        m = re.search(r"maquina(\d+)", mp3.stem, re.I)
        num = str(int(m.group(1))) if m else mp3.stem
        meta = ep_meta.get(num, {})
        items.append(
            {
                "title": meta.get("title") or f"Máquina do Tempo #{num}",
                "guid": f"maquina-local-{num}",
                "link": meta.get("link", ""),
                "pubDate": meta.get("pubDate", ""),
                "description": meta.get("description", ""),
                "image_url": meta.get("image_url", "") or feed_img,
                "enclosure_url": mp3.as_uri(),
                "length": mp3.stat().st_size,
                "mime": "audio/mpeg",
            }
        )

    _write_rss(
        folder / "feed.xml",
        "Máquina do Tempo (Arquivo Local)",
        "https://ocktock.com.br/category/maquina-do-tempo/",
        "Arquivo local do podcast Máquina do Tempo.",
        feed_img,
        items,
    )


def build_contra_versao(folder: Path) -> None:
    print("Building Contra Versão feed (reading m4a tags)...", flush=True)
    items = []
    feed_img = ""
    for audio in sorted(folder.glob("*.m4a")):
        proc = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(audio)],
            capture_output=True,
            text=True,
            check=False,
        )
        fmt = json.loads(proc.stdout or "{}").get("format", {})
        tags = fmt.get("tags", {})
        title = tags.get("title") or audio.stem
        comment = tags.get("comment", "")
        duration = int(float(fmt.get("duration", 0))) if fmt.get("duration") else 0
        img_url = ""
        m = re.search(r"(?:v=|youtu\.be/)([a-zA-Z0-9_-]{11})", comment)
        if m:
            img_url = f"https://img.youtube.com/vi/{m.group(1)}/hqdefault.jpg"
            if not feed_img:
                feed_img = img_url
        date_tag = str(tags.get("date", "")).strip()
        pub_date = ""
        if re.fullmatch(r"\d{4}", date_tag):
            pub_date = _rfc2822(datetime(int(date_tag), 1, 1, tzinfo=timezone.utc))
        elif re.fullmatch(r"\d{8}", date_tag):
            pub_date = _rfc2822(datetime.strptime(date_tag, "%Y%m%d").replace(tzinfo=timezone.utc))
        items.append(
            {
                "title": title,
                "guid": f"contraversao-local-{audio.stem}",
                "link": comment,
                "pubDate": pub_date,
                "description": f"{title} — {tags.get('artist', 'Nova Vertente')}",
                "duration": duration,
                "image_url": img_url,
                "enclosure_url": audio.as_uri(),
                "length": audio.stat().st_size,
                "mime": "audio/mp4",
            }
        )

    _write_rss(
        folder / "feed.xml",
        "Contra Versão (Arquivo Local)",
        "https://www.youtube.com/",
        "Arquivo local do podcast Contra Versão.",
        feed_img,
        items,
    )


def archive_from_rss(rss_url: str, folder: Path) -> None:
    """Download all audio episodes and cover art from a live RSS feed into folder/ and build local feed.xml."""
    folder.mkdir(parents=True, exist_ok=True)
    print(f"Archiving {rss_url} -> {folder}...", flush=True)
    r = requests.get(rss_url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    parsed = feedparser.parse(r.content)

    feed_title = str(parsed.feed.get("title") or folder.name)
    feed_link = str(parsed.feed.get("link") or rss_url)
    feed_desc = str(parsed.feed.get("subtitle") or parsed.feed.get("description") or feed_title)
    feed_img_url = (parsed.feed.get("image") or {}).get("href", "")

    local_feed_img = ""
    if feed_img_url:
        try:
            ir = requests.get(feed_img_url, headers=HEADERS, timeout=15)
            if ir.ok and ir.content:
                ext = ".png" if "png" in ir.headers.get("Content-Type", "").lower() else ".jpg"
                cov_path = folder / f"cover{ext}"
                cov_path.write_bytes(ir.content)
                local_feed_img = cov_path.as_uri()
        except Exception:
            pass

    items = []
    total = len(parsed.entries)
    for idx, e in enumerate(parsed.entries, start=1):
        title = str(e.get("title") or f"Episode {idx}").strip()
        safe_name = re.sub(r'[\\/:*?"<>|]+', "_", title)[:90].strip()
        enc = (e.get("enclosures") or [{}])[0]
        audio_url = str(enc.get("href") or enc.get("url") or "")
        mime = str(enc.get("type") or "audio/mpeg")
        if not audio_url:
            continue
        ext = ".m4a" if ("mp4" in mime or ".m4a" in audio_url.lower()) else ".mp3"
        local_audio = folder / f"{idx:03d} - {safe_name}{ext}"
        if not local_audio.exists() or local_audio.stat().st_size == 0:
            print(f"  [{idx}/{total}] Downloading {local_audio.name}...", flush=True)
            ar = requests.get(audio_url, headers=HEADERS, timeout=120, stream=True)
            ar.raise_for_status()
            with local_audio.open("wb") as fh:
                for chunk in ar.iter_content(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
        else:
            print(f"  [{idx}/{total}] Cached {local_audio.name}", flush=True)

        ep_img = ""
        if e.get("image") and isinstance(e["image"], dict):
            ep_img = e["image"].get("href", "")
        items.append(
            {
                "title": title,
                "guid": str(e.get("id") or f"{folder.name}-{idx}"),
                "link": str(e.get("link") or ""),
                "pubDate": str(e.get("published") or ""),
                "description": str(e.get("summary") or ""),
                "duration": str(e.get("itunes_duration") or ""),
                "image_url": ep_img or local_feed_img,
                "enclosure_url": local_audio.as_uri(),
                "length": local_audio.stat().st_size,
                "mime": mime,
            }
        )

    _write_rss(folder / "feed.xml", f"{feed_title} (Arquivo Local)", feed_link, feed_desc, local_feed_img, items)


def main() -> None:
    if (ACTIVE_ROOT / "Nerdcast").exists():
        build_nerdcast(ACTIVE_ROOT / "Nerdcast")
    if (ACTIVE_ROOT / "Hardcore History").exists():
        build_hardcore_history(ACTIVE_ROOT / "Hardcore History")
    if (ACTIVE_ROOT / "Máquina do Tempo").exists():
        build_maquina_do_tempo(ACTIVE_ROOT / "Máquina do Tempo")
    if (ACTIVE_ROOT / "Contra Versão").exists():
        build_contra_versao(ACTIVE_ROOT / "Contra Versão")


if __name__ == "__main__":
    main()
