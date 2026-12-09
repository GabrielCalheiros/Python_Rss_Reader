"""Configuration for the local Python RSS Reader."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MEDIA_DIR = DATA_DIR / "media"
FEED_MEDIA_DIR = MEDIA_DIR / "feeds"
POST_MEDIA_DIR = MEDIA_DIR / "posts"
SITE_DIR = BASE_DIR / "site"
DB_PATH = DATA_DIR / "rss_reader.db"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_SRC_DIR = BASE_DIR / "static"

# Default mapping from category name (case-insensitive) to visualization type.
# Supported views: "youtube", "news", "blog", "podcast", "social"
DEFAULT_CATEGORY_VIEWS = {
    "videos": "youtube",
    "news": "news",
    "blogs": "blog",
    "podcasts": "podcast",
    "social networks": "social",
}

AVAILABLE_VIEWS = [
    ("youtube", "YouTube Grid (Videos)"),
    ("news", "News Feed (Articles)"),
    ("blog", "Blog Reader (Cards)"),
    ("podcast", "Podcast Player (Audio)"),
    ("social", "Social Timeline (Posts)"),
]

FETCH_TIMEOUT_SECONDS = 15
FETCH_MAX_WORKERS = 12
MAX_ENTRIES_PER_FEED = 0  # 0 = unlimited
SITE_TITLE = "Observatorium"

# Weather location for wttr.in (e.g. "Maringa", "Curitiba", or "" for auto-detect)
WEATHER_LOCATION = "Maringa"
