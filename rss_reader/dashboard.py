"""Collects system, weather, world clock, package updates, archive stats, and quotes widgets."""

from datetime import datetime, timedelta, timezone
import math
import re
import shutil
import subprocess
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import psutil
import requests

import config
from rss_reader import db

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
TROY_OZ_TO_GRAMS = 31.1034768

WORLD_CITIES = [
    {"name": "Maringá", "tz": "America/Sao_Paulo", "lat": -23.4205, "lon": -51.9333},
    {"name": "Italy (Rome)", "tz": "Europe/Rome", "lat": 41.9028, "lon": 12.4964},
    {"name": "Moscow", "tz": "Europe/Moscow", "lat": 55.7558, "lon": 37.6173},
    {"name": "Tokyo", "tz": "Asia/Tokyo", "lat": 35.6762, "lon": 139.6503},
    {"name": "New York", "tz": "America/New_York", "lat": 40.7128, "lon": -74.0060},
]


def _calc_sun_times(lat: float, lon: float, tz_name: str) -> dict[str, str]:
    """Compute today's local sunrise & sunset (HH:MM) via NOAA solar equations."""
    try:
        tz = ZoneInfo(tz_name)
        now_local = datetime.now(tz)
        n = now_local.timetuple().tm_yday
        rad = math.pi / 180.0
        deg = 180.0 / math.pi
        lng_hour = lon / 15.0
        utc_midnight = datetime(now_local.year, now_local.month, now_local.day, tzinfo=timezone.utc)

        def solve(is_sunrise: bool) -> str:
            t = n + (((6.0 if is_sunrise else 18.0) - lng_hour) / 24.0)
            m = (0.9856 * t) - 3.289
            l_sun = (m + (1.916 * math.sin(m * rad)) + (0.020 * math.sin(2 * m * rad)) + 282.634) % 360.0
            ra = (deg * math.atan(0.91764 * math.tan(l_sun * rad))) % 360.0
            ra += (math.floor(l_sun / 90.0) * 90.0) - (math.floor(ra / 90.0) * 90.0)
            ra /= 15.0
            sin_dec = 0.39782 * math.sin(l_sun * rad)
            cos_dec = math.cos(math.asin(sin_dec))
            cos_h = (math.cos(90.833 * rad) - (sin_dec * math.sin(lat * rad))) / (cos_dec * math.cos(lat * rad))
            if cos_h < -1.0:
                return "24h"
            if cos_h > 1.0:
                return "--:--"
            h_deg = deg * math.acos(cos_h)
            h = (360.0 - h_deg) / 15.0 if is_sunrise else h_deg / 15.0
            t_local = h + ra - (0.06571 * t) - 6.622
            ut = (t_local - lng_hour) % 24.0
            return (utc_midnight + timedelta(hours=ut)).astimezone(tz).strftime("%H:%M")

        return {"sunrise": solve(True), "sunset": solve(False)}
    except Exception:
        return {"sunrise": "--:--", "sunset": "--:--"}


def get_world_clocks() -> list[dict[str, str]]:
    """Return city timezone configs with calculated local sunrise & sunset."""
    clocks = []
    for c in WORLD_CITIES:
        sun = _calc_sun_times(c["lat"], c["lon"], c["tz"])
        clocks.append(
            {
                "name": c["name"],
                "tz": c["tz"],
                "sunrise": sun["sunrise"],
                "sunset": sun["sunset"],
            }
        )
    return clocks


def get_neofetch_info() -> dict[str, Any]:
    """Run `neofetch --stdout` if installed, otherwise report not installed."""
    if not shutil.which("neofetch"):
        return {"installed": False, "error": "neofetch is not installed on this system.", "header": "", "items": []}
    try:
        proc = subprocess.run(["neofetch", "--stdout"], capture_output=True, text=True, timeout=10, check=False)
        raw = _ANSI_RE.sub("", proc.stdout or "").strip()
        if not raw:
            return {"installed": True, "error": proc.stderr.strip() or "neofetch returned empty output.", "header": "", "items": []}
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        header = lines[0] if lines else ""
        items = []
        for ln in lines[1:]:
            if set(ln) <= {"-", "="}:
                continue
            if ":" in ln:
                k, v = ln.split(":", 1)
                items.append({"key": k.strip(), "value": v.strip()})
        return {"installed": True, "error": None, "header": header, "items": items}
    except Exception as exc:
        return {"installed": True, "error": str(exc), "header": "", "items": []}


def get_weather_info() -> dict[str, Any]:
    """Fetch structured weather from wttr.in for config.WEATHER_LOCATION with dd/mm/yyyy dates."""
    loc = (getattr(config, "WEATHER_LOCATION", "") or "").strip()
    loc_path = quote(loc) if loc else ""
    try:
        r = requests.get(f"https://wttr.in/{loc_path}?format=j1", timeout=10)
        r.raise_for_status()
        data = r.json()
        cur = (data.get("current_condition") or [{}])[0]
        area = (data.get("nearest_area") or [{}])[0]
        area_name = ((area.get("areaName") or [{}])[0]).get("value", loc or "Local")
        region = ((area.get("region") or [{}])[0]).get("value", "")
        country = ((area.get("country") or [{}])[0]).get("value", "")
        desc = ((cur.get("weatherDesc") or [{}])[0]).get("value", "")

        forecast = []
        for day in (data.get("weather") or [])[:3]:
            raw_date = day.get("date", "")
            try:
                fmt_date = datetime.strptime(raw_date, "%Y-%m-%d").strftime("%d/%m/%Y")
            except ValueError:
                fmt_date = raw_date
            forecast.append({"date": fmt_date, "min_c": day.get("mintempC", ""), "max_c": day.get("maxtempC", "")})

        return {
            "available": True,
            "error": None,
            "location": ", ".join(p for p in (area_name, region, country) if p),
            "temp_c": cur.get("temp_C", ""),
            "feels_like_c": cur.get("FeelsLikeC", ""),
            "humidity": cur.get("humidity", ""),
            "wind_kmph": cur.get("windspeedKmph", ""),
            "condition": desc,
            "forecast": forecast,
        }
    except Exception as exc:
        return {"available": False, "error": f"Could not fetch weather: {exc}"}


def get_quotes_info() -> dict[str, Any]:
    """Fetch Ouro, Real, Dólar, Euro, Monero (XMR), and Bitcoin in R$ + Gold (Au) comparison."""
    try:
        r = requests.get(
            "https://economia.awesomeapi.com.br/last/XAU-BRL,USD-BRL,EUR-BRL,BTC-BRL",
            timeout=10,
        )
        r.raise_for_status()
        raw = r.json()

        xau_oz_brl = float((raw.get("XAUBRL") or {}).get("bid", 0))
        xau_g_brl = xau_oz_brl / TROY_OZ_TO_GRAMS if xau_oz_brl else 0.0
        xau_pct = float((raw.get("XAUBRL") or {}).get("pctChange", 0))

        # Fetch XMR (Monero) from CoinGecko
        xmr_brl, xmr_pct = 0.0, 0.0
        try:
            xr = requests.get(
                "https://api.coingecko.com/api/v3/simple/price?ids=monero&vs_currencies=brl&include_24hr_change=true",
                timeout=10,
            )
            if xr.ok:
                m_data = xr.json().get("monero", {})
                xmr_brl = float(m_data.get("brl", 0))
                xmr_pct = float(m_data.get("brl_24h_change", 0))
        except Exception:
            pass

        # Fetch 30-day daily histories (BRL)
        daily_brl: dict[str, dict[str, float]] = {}
        for key, pair in [("XAUBRL", "XAU-BRL"), ("USDBRL", "USD-BRL"), ("EURBRL", "EUR-BRL"), ("BTCBRL", "BTC-BRL")]:
            try:
                hr = requests.get(f"https://economia.awesomeapi.com.br/json/daily/{pair}/30", timeout=10)
                if hr.ok:
                    pts: dict[str, float] = {}
                    for pt in reversed(hr.json()):
                        ts = int(pt.get("timestamp", 0))
                        dt_lbl = datetime.fromtimestamp(ts).strftime("%d/%m") if ts else ""
                        if dt_lbl:
                            val = float(pt.get("bid", 0))
                            pts[dt_lbl] = (val / TROY_OZ_TO_GRAMS) if key == "XAUBRL" else val
                    daily_brl[key] = pts
            except Exception:
                daily_brl[key] = {}

        # XMR 30-day history from CoinGecko
        daily_brl["XMRBRL"] = {}
        try:
            xhr = requests.get(
                "https://api.coingecko.com/api/v3/coins/monero/market_chart?vs_currency=brl&days=30&interval=daily",
                timeout=10,
            )
            if xhr.ok:
                for ts_ms, price in xhr.json().get("prices", []):
                    dt_lbl = datetime.fromtimestamp(ts_ms / 1000.0).strftime("%d/%m")
                    daily_brl["XMRBRL"][dt_lbl] = float(price)
        except Exception:
            pass

        quotes = []
        if xau_g_brl > 0:
            quotes.append({
                "key": "XAUBRL",
                "label": "Ouro (1g)",
                "icon": "bi-gem",
                "brl_val": f"R$ {xau_g_brl:,.2f}",
                "gold_val": "Referência (1 g Au)",
                "pct": f"{xau_pct:+.2f}%",
                "positive": xau_pct >= 0,
            })
            quotes.append({
                "key": "BRL",
                "label": "Real (R$ 100)",
                "icon": "bi-cash-coin",
                "brl_val": "R$ 100,00",
                "gold_val": f"= {(100.0 / xau_g_brl) * 1000:.2f} mg de Ouro",
                "pct": f"{-xau_pct:+.2f}%",
                "positive": -xau_pct >= 0,
            })

        for key, label, icon, bid, pct, unit in [
            ("USDBRL", "Dólar (1 USD)", "bi-currency-dollar", float((raw.get("USDBRL") or {}).get("bid", 0)), float((raw.get("USDBRL") or {}).get("pctChange", 0)), "mg"),
            ("EURBRL", "Euro (1 EUR)", "bi-currency-euro", float((raw.get("EURBRL") or {}).get("bid", 0)), float((raw.get("EURBRL") or {}).get("pctChange", 0)), "mg"),
            ("XMRBRL", "Monero (1 XMR)", "bi-shield-lock-fill", xmr_brl, xmr_pct, "g"),
            ("BTCBRL", "Bitcoin (1 BTC)", "bi-currency-bitcoin", float((raw.get("BTCBRL") or {}).get("bid", 0)), float((raw.get("BTCBRL") or {}).get("pctChange", 0)), "g"),
        ]:
            if bid <= 0:
                continue
            gold_g = (bid / xau_g_brl) if xau_g_brl > 0 else 0.0
            gold_str = f"= {gold_g * 1000:.2f} mg de Ouro" if unit == "mg" else f"= {gold_g:,.2f} g de Ouro"
            brl_str = f"R$ {bid:,.2f}" if key != "BTCBRL" else f"R$ {bid:,.0f}"
            quotes.append({
                "key": key,
                "label": label,
                "icon": icon,
                "brl_val": brl_str,
                "gold_val": gold_str,
                "pct": f"{pct:+.2f}%",
                "positive": pct >= 0,
            })

        # Build Chart.js histories in BOTH R$ and Gold (Au)
        xau_hist = daily_brl.get("XAUBRL", {})
        history_brl: dict[str, list[dict[str, Any]]] = {}
        history_gold: dict[str, list[dict[str, Any]]] = {}
        for k, pts in daily_brl.items():
            history_brl[k] = [{"date": d, "value": round(v, 2)} for d, v in pts.items()]
            if k == "XAUBRL":
                continue
            mult = 1000.0 if k in ("USDBRL", "EURBRL") else 1.0
            g_pts = []
            for d, v in pts.items():
                g_price = xau_hist.get(d) or xau_g_brl
                if g_price > 0:
                    g_pts.append({"date": d, "value": round((v / g_price) * mult, 2)})
            history_gold[k] = g_pts

        return {
            "available": True,
            "error": None,
            "quotes": quotes,
            "history_brl": history_brl,
            "history_gold": history_gold,
        }
    except Exception as exc:
        return {"available": False, "error": f"Could not fetch quotes: {exc}", "quotes": [], "history_brl": {}, "history_gold": {}}


def get_system_stats() -> dict[str, Any]:
    """Return per-mount disk usage via psutil."""
    disks = []
    seen_mounts: set[str] = set()
    for part in psutil.disk_partitions(all=False):
        if part.mountpoint in seen_mounts or part.fstype in ("squashfs", "tmpfs", "devtmpfs"):
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except Exception:
            continue
        seen_mounts.add(part.mountpoint)
        disks.append({
            "device": part.device,
            "mountpoint": part.mountpoint,
            "fstype": part.fstype,
            "percent": usage.percent,
            "used_gb": f"{usage.used / (1024**3):.1f}",
            "free_gb": f"{usage.free / (1024**3):.1f}",
            "total_gb": f"{usage.total / (1024**3):.1f}",
        })
    return {"disks": disks}


def get_package_updates() -> dict[str, Any]:
    """Check pending system package updates via checkupdates (pacman/Arch)."""
    if not shutil.which("checkupdates"):
        return {"available": False, "error": "checkupdates is not installed.", "packages": []}
    try:
        proc = subprocess.run(["checkupdates"], capture_output=True, text=True, timeout=15, check=False)
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        packages = []
        for ln in lines:
            parts = ln.split()
            if len(parts) >= 4 and parts[2] == "->":
                packages.append({"name": parts[0], "old": parts[1], "new": parts[3]})
            else:
                packages.append({"name": ln, "old": "", "new": ""})
        return {"available": True, "error": None, "packages": packages}
    except Exception as exc:
        return {"available": False, "error": str(exc), "packages": []}


def get_archive_stats() -> dict[str, Any]:
    """Return local media/DB storage sizes and entry breakdown by category."""
    media_bytes = 0
    media_files = 0
    if config.MEDIA_DIR.exists():
        for p in config.MEDIA_DIR.rglob("*"):
            if p.is_file():
                media_files += 1
                media_bytes += p.stat().st_size
    db_bytes = config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0
    cats = [{"name": c["name"], "entries": c["entry_count"], "feeds": c["feed_count"]} for c in db.list_categories()]
    return {
        "media_mb": f"{media_bytes / (1024**2):.1f}",
        "media_files": media_files,
        "db_mb": f"{db_bytes / (1024**2):.1f}",
        "categories": cats,
    }


def collect_dashboard_data(verbose: bool = True) -> dict[str, Any]:
    """Collect all dashboard widgets."""
    if verbose:
        print("  [build] Collecting dashboard widgets (weather, clocks, quotes, disks, updates, archive, neofetch)...", flush=True)
    return {
        "neofetch": get_neofetch_info(),
        "weather": get_weather_info(),
        "clocks": get_world_clocks(),
        "quotes": get_quotes_info(),
        "system": get_system_stats(),
        "updates": get_package_updates(),
        "archive": get_archive_stats(),
    }
