"""SQLite database layer for Python RSS Reader."""

from contextlib import contextmanager
from datetime import datetime, timezone
import sqlite3
from typing import Any

import config


def _default_view_for(category_name: str) -> str:
    return config.DEFAULT_CATEGORY_VIEWS.get(category_name.strip().lower(), "news")


@contextmanager
def get_conn():
    """Yield a SQLite connection with row_factory and foreign keys enabled."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create database tables and indexes if they do not exist."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                view_type TEXT NOT NULL DEFAULT 'news'
            );

            CREATE TABLE IF NOT EXISTS subcategories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                UNIQUE(category_id, name),
                FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS feeds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_id INTEGER NOT NULL,
                subcategory_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                html_url TEXT NOT NULL DEFAULT '',
                xml_url TEXT NOT NULL UNIQUE,
                icon_url TEXT NOT NULL DEFAULT '',
                last_fetched TEXT DEFAULT NULL,
                last_error TEXT DEFAULT NULL,
                error_category TEXT DEFAULT NULL,
                FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE,
                FOREIGN KEY (subcategory_id) REFERENCES subcategories(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                feed_id INTEGER NOT NULL,
                guid TEXT NOT NULL,
                title TEXT NOT NULL,
                link TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                published TEXT NOT NULL DEFAULT '',
                published_ts INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                image_url TEXT NOT NULL DEFAULT '',
                media_url TEXT NOT NULL DEFAULT '',
                duration TEXT NOT NULL DEFAULT '',
                views_count TEXT NOT NULL DEFAULT '',
                UNIQUE(feed_id, guid),
                FOREIGN KEY (feed_id) REFERENCES feeds(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_entries_feed_ts
                ON entries(feed_id, published_ts DESC);
            """
        )
        # Lightweight migration for existing databases
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(feeds)").fetchall()}
        if "error_category" not in cols:
            conn.execute("ALTER TABLE feeds ADD COLUMN error_category TEXT DEFAULT NULL")


def get_or_create_category(conn: sqlite3.Connection, name: str, view_type: str | None = None) -> int:
    clean_name = name.strip() or "Uncategorized"
    row = conn.execute("SELECT id FROM categories WHERE name = ?", (clean_name,)).fetchone()
    if row:
        return row["id"]
    resolved_view = view_type or _default_view_for(clean_name)
    cur = conn.execute(
        "INSERT INTO categories (name, view_type) VALUES (?, ?)",
        (clean_name, resolved_view),
    )
    return cur.lastrowid


def get_or_create_subcategory(conn: sqlite3.Connection, category_id: int, name: str) -> int:
    clean_name = name.strip() or "General"
    row = conn.execute(
        "SELECT id FROM subcategories WHERE category_id = ? AND name = ?",
        (category_id, clean_name),
    ).fetchone()
    if row:
        return row["id"]
    cur = conn.execute(
        "INSERT INTO subcategories (category_id, name) VALUES (?, ?)",
        (category_id, clean_name),
    )
    return cur.lastrowid


def add_feed(
    category_name: str,
    subcategory_name: str,
    name: str,
    xml_url: str,
    html_url: str = "",
    icon_url: str = "",
) -> int:
    """Insert or update a feed and return its ID."""
    clean_xml = xml_url.strip()
    if not clean_xml:
        raise ValueError("xml_url cannot be empty")
    with get_conn() as conn:
        cat_id = get_or_create_category(conn, category_name)
        sub_id = get_or_create_subcategory(conn, cat_id, subcategory_name or "General")
        existing = conn.execute("SELECT id FROM feeds WHERE xml_url = ?", (clean_xml,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE feeds
                SET category_id = ?, subcategory_id = ?, name = ?, html_url = ?, icon_url = ?
                WHERE id = ?
                """,
                (cat_id, sub_id, name.strip() or clean_xml, html_url.strip(), icon_url.strip(), existing["id"]),
            )
            return existing["id"]
        cur = conn.execute(
            """
            INSERT INTO feeds (category_id, subcategory_id, name, html_url, xml_url, icon_url)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (cat_id, sub_id, name.strip() or clean_xml, html_url.strip(), clean_xml, icon_url.strip()),
        )
        return cur.lastrowid


def remove_feed(identifier: str | int) -> bool:
    """Remove a feed by numeric ID or xml_url, pruning empty categories and orphaned media files."""
    media_to_check: list[str] = []
    with get_conn() as conn:
        if isinstance(identifier, int) or str(identifier).isdigit():
            row = conn.execute("SELECT id, icon_url FROM feeds WHERE id = ?", (int(identifier),)).fetchone()
        else:
            row = conn.execute("SELECT id, icon_url FROM feeds WHERE xml_url = ?", (str(identifier).strip(),)).fetchone()
        if not row:
            return False

        feed_id = row["id"]
        if row["icon_url"] and str(row["icon_url"]).startswith("assets/media/"):
            media_to_check.append(row["icon_url"])
        for erow in conn.execute("SELECT image_url FROM entries WHERE feed_id = ?", (feed_id,)).fetchall():
            if erow["image_url"] and str(erow["image_url"]).startswith("assets/media/"):
                media_to_check.append(erow["image_url"])

        conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
        conn.execute(
            "DELETE FROM subcategories WHERE id NOT IN (SELECT DISTINCT subcategory_id FROM feeds)"
        )
        conn.execute(
            "DELETE FROM categories WHERE id NOT IN (SELECT DISTINCT category_id FROM feeds)"
        )

        # Delete local media files no longer referenced by any remaining feed or entry
        for rel_path in set(media_to_check):
            still_used = conn.execute(
                """
                SELECT 1 FROM feeds WHERE icon_url = ?
                UNION ALL
                SELECT 1 FROM entries WHERE image_url = ?
                LIMIT 1
                """,
                (rel_path, rel_path),
            ).fetchone()
            if not still_used:
                local_file = config.MEDIA_DIR / rel_path.removeprefix("assets/media/")
                if local_file.exists():
                    local_file.unlink()
    return True


def set_category_view(category_id: int, view_type: str) -> bool:
    """Update the visualization type for a category."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE categories SET view_type = ? WHERE id = ?",
            (view_type.strip(), category_id),
        )
        return cur.rowcount > 0


def list_categories() -> list[dict[str, Any]]:
    """Return all categories with feed and entry counts."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                c.id,
                c.name,
                c.view_type,
                COUNT(DISTINCT f.id) AS feed_count,
                COUNT(e.id) AS entry_count
            FROM categories c
            LEFT JOIN feeds f ON f.category_id = c.id
            LEFT JOIN entries e ON e.feed_id = f.id
            GROUP BY c.id
            ORDER BY c.name COLLATE NOCASE
            """
        ).fetchall()
        return [dict(r) for r in rows]


def list_subcategories(category_id: int) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.name, COUNT(f.id) AS feed_count
            FROM subcategories s
            LEFT JOIN feeds f ON f.subcategory_id = s.id
            WHERE s.category_id = ?
            GROUP BY s.id
            ORDER BY s.name COLLATE NOCASE
            """,
            (category_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_feeds(category_id: int | None = None) -> list[dict[str, Any]]:
    """Return feeds joined with category and subcategory names."""
    query = """
        SELECT
            f.*,
            c.name AS category_name,
            c.view_type AS view_type,
            s.name AS subcategory_name,
            (SELECT COUNT(*) FROM entries e WHERE e.feed_id = f.id) AS entry_count
        FROM feeds f
        JOIN categories c ON c.id = f.category_id
        JOIN subcategories s ON s.id = f.subcategory_id
    """
    params: tuple[Any, ...] = ()
    if category_id is not None:
        query += " WHERE f.category_id = ?"
        params = (category_id,)
    query += " ORDER BY c.name COLLATE NOCASE, s.name COLLATE NOCASE, f.name COLLATE NOCASE"
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(query, params).fetchall()]


def upsert_entries(feed_id: int, entries: list[dict[str, Any]]) -> int:
    """Insert new entries for a feed (or update missing image_url). Returns inserted count."""
    if not entries:
        return 0
    inserted = 0
    with get_conn() as conn:
        for item in entries:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO entries (
                    feed_id, guid, title, link, author, published, published_ts,
                    summary, content, image_url, media_url, duration, views_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feed_id,
                    item["guid"],
                    item["title"],
                    item["link"],
                    item["author"],
                    item["published"],
                    item["published_ts"],
                    item["summary"],
                    item["content"],
                    item["image_url"],
                    item["media_url"],
                    item["duration"],
                    item["views_count"],
                ),
            )
            inserted += cur.rowcount
            if cur.rowcount == 0:
                if item["image_url"]:
                    conn.execute(
                        "UPDATE entries SET image_url = ? WHERE feed_id = ? AND guid = ? AND (image_url = '' OR image_url IS NULL)",
                        (item["image_url"], feed_id, item["guid"]),
                    )
                if item["published"]:
                    conn.execute(
                        "UPDATE entries SET published = ?, published_ts = ? WHERE feed_id = ? AND guid = ? AND (published = '' OR published IS NULL)",
                        (item["published"], item["published_ts"], feed_id, item["guid"]),
                    )
    return inserted


def get_existing_entry_images(feed_id: int) -> dict[str, str]:
    """Return {guid: image_url} for entries already stored for a feed."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT guid, image_url FROM entries WHERE feed_id = ?",
            (feed_id,),
        ).fetchall()
        return {r["guid"]: r["image_url"] for r in rows}


def update_feed_status(
    feed_id: int, error: str | None = None, error_category: str | None = None
) -> None:
    now = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    with get_conn() as conn:
        conn.execute(
            "UPDATE feeds SET last_fetched = ?, last_error = ?, error_category = ? WHERE id = ?",
            (now, error, error_category if error else None, feed_id),
        )


def update_feed_icon(feed_id: int, icon_url: str) -> None:
    if not icon_url:
        return
    with get_conn() as conn:
        conn.execute(
            "UPDATE feeds SET icon_url = ? WHERE id = ?",
            (icon_url.strip(), feed_id),
        )


def rename_feed(feed_id: int, new_name: str) -> bool:
    clean = new_name.strip()
    if not clean:
        return False
    with get_conn() as conn:
        cur = conn.execute("UPDATE feeds SET name = ? WHERE id = ?", (clean, feed_id))
        return cur.rowcount > 0


def move_feed(feed_id: int, category_name: str, subcategory_name: str) -> bool:
    """Move a feed to another category/subcategory and prune empty ones."""
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM feeds WHERE id = ?", (feed_id,)).fetchone()
        if not row:
            return False
        cat_id = get_or_create_category(conn, category_name)
        sub_id = get_or_create_subcategory(conn, cat_id, subcategory_name or "General")
        conn.execute(
            "UPDATE feeds SET category_id = ?, subcategory_id = ? WHERE id = ?",
            (cat_id, sub_id, feed_id),
        )
        conn.execute(
            "DELETE FROM subcategories WHERE id NOT IN (SELECT DISTINCT subcategory_id FROM feeds)"
        )
        conn.execute(
            "DELETE FROM categories WHERE id NOT IN (SELECT DISTINCT category_id FROM feeds)"
        )
        return True


def update_feed_metadata(feed_id: int, name: str | None = None, html_url: str | None = None) -> None:
    with get_conn() as conn:
        if name and name.strip():
            conn.execute("UPDATE feeds SET name = ? WHERE id = ?", (name.strip(), feed_id))
        if html_url and html_url.strip():
            conn.execute("UPDATE feeds SET html_url = ? WHERE id = ?", (html_url.strip(), feed_id))


def get_entries_by_category(category_id: int, limit: int = 0) -> list[dict[str, Any]]:
    query = """
        SELECT
            e.*,
            f.name AS feed_name,
            f.html_url AS feed_html_url,
            f.icon_url AS feed_icon_url,
            s.id AS subcategory_id,
            s.name AS subcategory_name
        FROM entries e
        JOIN feeds f ON f.id = e.feed_id
        JOIN subcategories s ON s.id = f.subcategory_id
        WHERE f.category_id = ?
        ORDER BY e.published_ts DESC, e.id DESC
    """
    params: tuple[Any, ...] = (category_id,)
    if limit and limit > 0:
        query += " LIMIT ?"
        params = (category_id, limit)
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


def get_recent_entries(limit: int = 24) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                e.*,
                f.name AS feed_name,
                f.icon_url AS feed_icon_url,
                c.id AS category_id,
                c.name AS category_name,
                c.view_type AS view_type,
                s.name AS subcategory_name
            FROM entries e
            JOIN feeds f ON f.id = e.feed_id
            JOIN categories c ON c.id = f.category_id
            JOIN subcategories s ON s.id = f.subcategory_id
            ORDER BY e.published_ts DESC, e.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_error_feeds() -> list[dict[str, Any]]:
    """Return all feeds that failed on their last fetch."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                f.*,
                c.name AS category_name,
                s.name AS subcategory_name
            FROM feeds f
            JOIN categories c ON c.id = f.category_id
            JOIN subcategories s ON s.id = f.subcategory_id
            WHERE f.last_error IS NOT NULL AND f.last_error != ''
            ORDER BY f.error_category COLLATE NOCASE, c.name COLLATE NOCASE, f.name COLLATE NOCASE
            """
        ).fetchall()
        return [dict(r) for r in rows]


def get_feed(feed_id: int) -> dict[str, Any] | None:
    """Return a single feed by ID with category and subcategory info."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT f.*, c.name AS category_name, c.view_type AS view_type, s.name AS subcategory_name
            FROM feeds f
            JOIN categories c ON c.id = f.category_id
            JOIN subcategories s ON s.id = f.subcategory_id
            WHERE f.id = ?
            """,
            (feed_id,),
        ).fetchone()
        return dict(row) if row else None


def get_stats() -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM categories) AS categories,
                (SELECT COUNT(*) FROM feeds) AS feeds,
                (SELECT COUNT(*) FROM entries) AS entries,
                (SELECT COUNT(*) FROM feeds WHERE last_error IS NOT NULL AND last_error != '') AS error_count,
                (SELECT MAX(last_fetched) FROM feeds) AS last_updated
            """
        ).fetchone()
        return dict(row) if row else {
            "categories": 0,
            "feeds": 0,
            "entries": 0,
            "error_count": 0,
            "last_updated": None,
        }
