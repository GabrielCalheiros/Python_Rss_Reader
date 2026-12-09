"""OPML import and export helpers."""

from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET


def parse_opml(source: str | Path) -> list[dict[str, str]]:
    """
    Parse an OPML file (or XML string) into a list of feed dicts:
    [{category, subcategory, name, html_url, xml_url}].
    Supports both 2-level (Category -> Feed) and 3-level (Category -> Subcategory -> Feed).
    """
    if isinstance(source, Path) or (isinstance(source, str) and not source.lstrip().startswith("<")):
        tree = ET.parse(source)
        root = tree.getroot()
    else:
        root = ET.fromstring(source)

    body = root.find("body")
    if body is None:
        return []

    feeds: list[dict[str, str]] = []
    for top in body.findall("outline"):
        # Direct feed at root level
        if top.attrib.get("xmlUrl"):
            feeds.append(
                {
                    "category": "Uncategorized",
                    "subcategory": "General",
                    "name": top.attrib.get("text") or top.attrib.get("title") or "Unknown Feed",
                    "html_url": top.attrib.get("htmlUrl", ""),
                    "xml_url": top.attrib["xmlUrl"],
                }
            )
            continue

        category_name = top.attrib.get("text") or top.attrib.get("title") or "Uncategorized"
        for child in top.findall("outline"):
            if child.attrib.get("xmlUrl"):
                # 2-level: Category -> Feed
                feeds.append(
                    {
                        "category": category_name,
                        "subcategory": "General",
                        "name": child.attrib.get("text") or child.attrib.get("title") or "Unknown Feed",
                        "html_url": child.attrib.get("htmlUrl", ""),
                        "xml_url": child.attrib["xmlUrl"],
                    }
                )
            else:
                # 3-level: Category -> Subcategory -> Feed
                subcategory_name = child.attrib.get("text") or child.attrib.get("title") or "General"
                prefix = f"{category_name} - "
                if subcategory_name.lower().startswith(prefix.lower()):
                    subcategory_name = subcategory_name[len(prefix) :].strip() or "General"
                for feed_el in child.findall(".//outline[@xmlUrl]"):
                    feeds.append(
                        {
                            "category": category_name,
                            "subcategory": subcategory_name,
                            "name": feed_el.attrib.get("text") or feed_el.attrib.get("title") or "Unknown Feed",
                            "html_url": feed_el.attrib.get("htmlUrl", ""),
                            "xml_url": feed_el.attrib["xmlUrl"],
                        }
                    )
    return feeds


def export_opml(feeds: list[dict[str, Any]], title: str = "Python RSS Reader Feeds") -> str:
    """Export feed records to an OPML 2.0 XML string."""
    opml = ET.Element("opml", version="2.0")
    head = ET.SubElement(opml, "head")
    ET.SubElement(head, "title").text = title
    body = ET.SubElement(opml, "body")

    tree_map: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for feed in feeds:
        cat = feed.get("category_name", "Uncategorized")
        sub = feed.get("subcategory_name", "General")
        tree_map.setdefault(cat, {}).setdefault(sub, []).append(feed)

    for cat_name, sub_map in tree_map.items():
        cat_el = ET.SubElement(body, "outline", text=cat_name)
        for sub_name, sub_feeds in sub_map.items():
            sub_el = ET.SubElement(cat_el, "outline", text=sub_name)
            for f in sub_feeds:
                ET.SubElement(
                    sub_el,
                    "outline",
                    text=f.get("name", ""),
                    type="rss",
                    htmlUrl=f.get("html_url", ""),
                    xmlUrl=f.get("xml_url", ""),
                )

    ET.indent(opml, space="    ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(opml, encoding="unicode")
