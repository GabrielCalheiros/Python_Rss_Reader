#!/usr/bin/env python3
"""
CLI & cronjob entry point for OBSERVATORIO (Static RSS Reader).

Examples:
  python3 update.py                              # Fetch all feeds and rebuild static site
  python3 update.py --import-opml tmp/All_Feeds.opml
  python3 update.py --add-url "https://example.com/feed.xml" --category Blogs --subcategory Tech
  python3 update.py --rename 12 "New Feed Name"
  python3 update.py --remove 12
  python3 update.py --retry 12
  python3 update.py --set-view 4 youtube
  python3 update.py --backfill-youtube
  python3 update.py --build-only
"""

import argparse
from pathlib import Path
import time

from rss_reader import builder, db, fetcher, opml


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage feeds, fetch RSS updates, and build static OBSERVATORIO.")
    parser.add_argument("--import-opml", type=Path, help="Import feeds from an OPML file.")
    parser.add_argument("--add-url", metavar="XML_URL", help="Add a feed by URL (name & thumb fetched automatically).")
    parser.add_argument("--add", nargs=2, metavar=("NAME", "XML_URL"), help="Add a feed with explicit name and URL.")
    parser.add_argument("--category", default="News", help="Category for --add / --add-url (default: News).")
    parser.add_argument("--subcategory", default="General", help="Subcategory for --add / --add-url (default: General).")
    parser.add_argument("--html-url", default="", help="Website URL for --add.")
    parser.add_argument("--rename", nargs=2, metavar=("FEED_ID", "NEW_NAME"), help="Rename a feed by ID.")
    parser.add_argument("--move", nargs=3, metavar=("FEED_ID", "CATEGORY", "SUBCATEGORY"), help="Move a feed to a different category/subcategory.")
    parser.add_argument("--remove", metavar="ID_OR_URL", help="Remove a feed by ID or XML URL.")
    parser.add_argument("--retry", type=int, metavar="FEED_ID", help="Retry fetching a single feed by ID.")
    parser.add_argument("--set-view", nargs=2, metavar=("CATEGORY_ID", "VIEW_TYPE"), help="Set category visualization (youtube, news, blog, podcast, social).")
    parser.add_argument("--backfill-youtube", action="store_true", help="Use yt-dlp to fetch full YouTube channel catalogs.")
    parser.add_argument("--backfill-bitchute", action="store_true", help="Fetch full BitChute channel catalogs via BitChute API.")
    parser.add_argument("--yt-limit", type=int, default=0, help="Max videos per channel for --backfill-youtube (0 = entire catalog).")
    parser.add_argument("--build-only", action="store_true", help="Rebuild static site without fetching.")
    parser.add_argument("--no-build", action="store_true", help="Run action without rebuilding site.")
    args = parser.parse_args()

    t_start = time.perf_counter()
    print("[1/3] Initializing database...", flush=True)
    db.init_db()

    if args.import_opml:
        t0 = time.perf_counter()
        feeds = opml.parse_opml(args.import_opml)
        for f in feeds:
            db.add_feed(
                category_name=f["category"],
                subcategory_name=f["subcategory"],
                name=f["name"],
                xml_url=f["xml_url"],
                html_url=f["html_url"],
            )
        print(f"Imported {len(feeds)} feeds from {args.import_opml} ({time.perf_counter() - t0:.2f}s)", flush=True)

    if args.add_url:
        t0 = time.perf_counter()
        raw_url = args.add_url.strip()
        if raw_url.startswith("/"):
            raw_url = Path(raw_url).resolve().as_uri()
            resolved_xml, resolved_html = raw_url, ""
        else:
            print(f"[2/3] Resolving feed URL {raw_url}...", flush=True)
            resolved_xml, resolved_html = fetcher.resolve_feed_url(raw_url)
            if resolved_xml != raw_url:
                print(f"  Resolved -> {resolved_xml}", flush=True)
        is_new_feed = not any(f["xml_url"] == resolved_xml for f in db.list_feeds())
        print(f"[2/3] Adding feed {resolved_xml} to {args.category} / {args.subcategory}...", flush=True)
        feed_id = db.add_feed(
            category_name=args.category,
            subcategory_name=args.subcategory,
            name=resolved_xml,
            xml_url=resolved_xml,
            html_url=resolved_html,
        )
        feed = db.get_feed(feed_id)
        if feed and not args.build_only:
            _, inserted, err = fetcher.fetch_single_feed(feed, verbose=True)
            feed = db.get_feed(feed_id)
            print(
                f"Added feed #{feed_id}: {feed['name']} (+{inserted} entries, "
                f"status={'ERROR: ' + err if err else 'OK'}) ({time.perf_counter() - t0:.2f}s)",
                flush=True,
            )
            if is_new_feed and "youtube.com/feeds/videos.xml?channel_id=" in resolved_xml:
                print(f"[2/3] First-time YouTube feed detected — backfilling full catalog...", flush=True)
                _, yt_ins, yt_err = fetcher.backfill_youtube_channel(feed, limit=args.yt_limit, verbose=True)
                if yt_err:
                    print(f"  Backfill warning: {yt_err}", flush=True)
                else:
                    print(f"  Backfill added +{yt_ins} older videos.", flush=True)
            elif is_new_feed and "bitchute.com/channel/" in resolved_xml:
                print(f"[2/3] First-time BitChute feed detected — backfilling full catalog...", flush=True)
                m_bc = __import__("re").search(r"/channel/([a-zA-Z0-9_-]+)", resolved_xml)
                if m_bc:
                    _, bc_ins, bc_err = fetcher._fetch_bitchute_api(feed, m_bc.group(1), limit=0, verbose=True)
                    print(f"  Backfill {'warning: ' + bc_err if bc_err else f'added +{bc_ins} videos.'}", flush=True)

    if args.add:
        t0 = time.perf_counter()
        name, xml_url = args.add
        print(f"[2/3] Adding feed {name} ({xml_url})...", flush=True)
        feed_id = db.add_feed(
            category_name=args.category,
            subcategory_name=args.subcategory,
            name=name,
            xml_url=xml_url,
            html_url=args.html_url,
        )
        print(f"Added/updated feed #{feed_id} ({time.perf_counter() - t0:.2f}s)", flush=True)

    if args.rename:
        t0 = time.perf_counter()
        feed_id_str, new_name = args.rename
        print(f"[2/3] Renaming feed #{feed_id_str} -> \"{new_name}\"...", flush=True)
        if db.rename_feed(int(feed_id_str), new_name):
            print(f"Renamed feed #{feed_id_str} ({time.perf_counter() - t0:.2f}s)", flush=True)
        else:
            print(f"Feed #{feed_id_str} not found.", flush=True)

    if args.move:
        t0 = time.perf_counter()
        feed_id_str, cat_name, sub_name = args.move
        print(f"[2/3] Moving feed #{feed_id_str} -> {cat_name} / {sub_name}...", flush=True)
        if db.move_feed(int(feed_id_str), cat_name, sub_name):
            print(f"Moved feed #{feed_id_str} ({time.perf_counter() - t0:.2f}s)", flush=True)
        else:
            print(f"Feed #{feed_id_str} not found.", flush=True)

    if args.remove:
        t0 = time.perf_counter()
        print(f"[2/3] Removing feed {args.remove} and its entries...", flush=True)
        if db.remove_feed(args.remove):
            print(f"Removed feed {args.remove} ({time.perf_counter() - t0:.2f}s)", flush=True)
        else:
            print(f"Feed not found: {args.remove}", flush=True)

    if args.retry is not None:
        t0 = time.perf_counter()
        feed = db.get_feed(args.retry)
        if not feed:
            print(f"Feed #{args.retry} not found.", flush=True)
        else:
            print(f"[2/3] Retrying feed #{args.retry}: {feed['name']}...", flush=True)
            _, inserted, err = fetcher.fetch_single_feed(feed, verbose=True)
            print(
                f"Retry finished (+{inserted} entries, status={'ERROR: ' + err if err else 'OK'}) "
                f"({time.perf_counter() - t0:.2f}s)",
                flush=True,
            )

    if args.set_view:
        t0 = time.perf_counter()
        cat_id_str, view_type = args.set_view
        print(f"[2/3] Setting category #{cat_id_str} view -> {view_type}...", flush=True)
        if db.set_category_view(int(cat_id_str), view_type):
            print(f"Updated category #{cat_id_str} ({time.perf_counter() - t0:.2f}s)", flush=True)
        else:
            print(f"Category #{cat_id_str} not found.", flush=True)

    is_single_action = any([args.add_url, args.add, args.rename, args.move, args.remove, args.retry is not None, args.set_view])

    if args.backfill_youtube:
        yt_summary = fetcher.backfill_all_youtube(limit=args.yt_limit, verbose=True)
        print(
            f"YouTube backfill complete: {yt_summary['total_channels']} channels, "
            f"+{yt_summary['new_entries']} videos, {yt_summary['errors']} errors.",
            flush=True,
        )
    elif args.backfill_bitchute:
        bc_summary = fetcher.backfill_all_bitchute(limit=0, verbose=True)
        print(
            f"BitChute backfill complete: {bc_summary['total_channels']} channels, "
            f"+{bc_summary['new_entries']} videos, {bc_summary['errors']} errors.",
            flush=True,
        )
    elif not args.build_only and not is_single_action:
        print("[2/3] Fetching all RSS feeds...", flush=True)
        summary = fetcher.update_all_feeds(verbose=True)
        print(
            f"Fetch complete: {summary['total_feeds']} feeds, "
            f"+{summary['new_entries']} new entries, {summary['errors']} errors.",
            flush=True,
        )

    if not args.no_build:
        print("[3/3] Rebuilding static site...", flush=True)
        out_dir = builder.build_static_site(verbose=True)
        print(f"Static site built at: {out_dir / 'index.html'} (total elapsed: {time.perf_counter() - t_start:.2f}s)", flush=True)


if __name__ == "__main__":
    main()
