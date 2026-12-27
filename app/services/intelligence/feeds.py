"""RSS and Atom parsing for official intelligence sources.

The parser is provider-neutral. It accepts RSS 2.0 and Atom, ignores unknown
elements, and normalises every timestamp to UTC. It never fetches the network;
the collector passes the feed text in.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from .contracts import SourceItem

_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")


def _local(tag: str) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


def _text(element: ElementTree.Element | None) -> str:
    if element is None:
        return ""
    return _WHITESPACE.sub(" ", html.unescape("".join(element.itertext()))).strip()


def _clean(value: str) -> str:
    return _WHITESPACE.sub(" ", _TAG.sub(" ", html.unescape(value))).strip()


def _parse_datetime(value: str, fallback: datetime) -> datetime:
    text = str(value or "").strip()
    if not text:
        return fallback
    try:
        parsed = parsedate_to_datetime(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (TypeError, ValueError, IndexError):
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return fallback


def _child(element: ElementTree.Element, *names: str) -> ElementTree.Element | None:
    wanted = {name.lower() for name in names}
    for child in element:
        if _local(child.tag) in wanted:
            return child
    return None


def _link(element: ElementTree.Element) -> str:
    link = _child(element, "link")
    if link is None:
        return ""
    href = link.attrib.get("href") if hasattr(link, "attrib") else None
    if href:
        return href.strip()
    return _text(link)


def parse_feed(
    text: str,
    source_code: str,
    *,
    now: datetime | None = None,
) -> list[SourceItem]:
    """Parse RSS 2.0 or Atom text into SourceItem rows.

    A malformed document raises ``ValueError``. The collector turns that into a
    health error; it does not crash a refresh pass.
    """
    fallback = now or datetime.now(UTC)
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError(f"Invalid feed XML: {exc}") from exc

    items: list[SourceItem] = []
    for element in root.iter():
        if _local(element.tag) not in {"item", "entry"}:
            continue
        title = _text(_child(element, "title"))
        if not title:
            continue
        link = _link(element)
        external = _text(_child(element, "guid", "id"))
        published = _text(_child(element, "pubdate", "published", "updated", "date"))
        summary = _clean(
            _text(_child(element, "description", "summary", "content", "encoded"))
        )
        items.append(
            SourceItem(
                source_code=source_code,
                external_id=external or link or title,
                title=title[:500],
                url=link[:1000],
                published_at=_parse_datetime(published, fallback),
                summary=summary[:4000],
            )
        )
    return items


__all__ = ["parse_feed"]
