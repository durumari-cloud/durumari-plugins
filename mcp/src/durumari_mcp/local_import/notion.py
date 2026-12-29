"""Notion pages an agent read with its own Notion MCP, as one `notion_export` source (#392).

The agent passes pages and databases it fetched; this module only checks and reshapes them
into the API record shape the server's Notion converter already reads (`notion_import.
api_records`), so the preview shows the same database groups, type choices, typed columns and
relations as a Notion zip or the Notion integration, and `notion:<id>` source IDs skip pages
any of those paths imported before. Nothing is fetched here and nothing is saved: the result
is sealed for one import task and the person picks what to keep in the browser.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from durumari_mcp.local_import.secrets import sensitive

MAX_PAGES = 50  # The server's preview limit for one import.
MAX_DATABASES = 50
MAX_SOURCE_BYTES = 480_000  # Below the server's 500 kB preview input.
MAX_BODY_CHARS = 100_000
MAX_VALUE_CHARS = 2000
MAX_LIST = 50
DASHED_ID = re.compile(
    r"([0-9a-f]{8})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{12})"
)
TEXT_KINDS = frozenset({"text", "url", "email", "phone", "select", "status", "date"})
LIST_KINDS = frozenset({"multi_select", "person", "relation"})
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:/\d{4}-\d{2}-\d{2})?$")
# Notion MCP writes page links as Markdown links or as mention/page tags. Every repeat is
# bounded and stops at the next opener of its kind (a link holds no bare `[`, a tag no `<`),
# so a body of unclosed `[](http://`, `<page` or `<page url="x"` is read in linear time
# instead of once more from each opener (#569).
MAX_URL = 2048
MAX_ATTRIBUTES = 1000
MARKDOWN_LINK = re.compile(rf"\[([^\[\]\n]{{0,300}})\]\((https?://[^)\s\[]{{1,{MAX_URL}}})\)")
PAGE_TAG = re.compile(
    rf"<(mention-page|page)\b[^<>]{{0,{MAX_ATTRIBUTES}}}\burl=\"([^\"<>]{{1,{MAX_URL}}})\""
    rf"[^<>]{{0,{MAX_ATTRIBUTES}}}>([^<]{{0,300}})</\1>",
    re.IGNORECASE,
)


def notion_id(value: str | None) -> str | None:
    """A Notion ID without dashes, from an ID, a page URL or a `collection://` address."""
    if not value:
        return None
    # The last ID in a URL is the page's own (a workspace slug may come first).
    found = DASHED_ID.findall(value.casefold())
    return "".join(found[-1]) if found else None


def _value(kind: str, value: Any) -> Any:
    """The value in the converter's shape, or None when it does not fit the kind."""
    if kind in TEXT_KINDS:
        if not isinstance(value, str) or not value.strip():
            return None
        text = value.strip()[:MAX_VALUE_CHARS]
        if kind == "date":
            # ISO dates only: start, or start/end (Notion MCP gives ISO date-times).
            parts = [part[:10] for part in text.split("/", 1)]
            text = "/".join(parts) if parts[-1] > parts[0] else parts[0]
            return text if DATE.match(text) else None
        return text
    if kind == "number":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and value == value
        return value if ok else None
    if kind == "checkbox":
        return value if isinstance(value, bool) else None
    if kind in LIST_KINDS:
        items = value if isinstance(value, list) else [value]
        if kind == "relation":
            ids = [notion_id(v) for v in items if isinstance(v, str)]
            # A page of this batch or an earlier import becomes a Context relation.
            clean = [f"notion:{i}" for i in dict.fromkeys(ids) if i]
        else:
            clean = [v.strip()[:300] for v in items if isinstance(v, str) and v.strip()]
        return clean[:MAX_LIST] or None
    return None


def _links(body: str, known: dict[str, str]) -> str:
    """Links to pages of this batch become `import:` links; others stay as written."""

    def markdown(match: re.Match[str]) -> str:
        target = notion_id(match[2]) if "notion." in match[2] else None
        if target in known:
            return f"[{match[1] or known[target]}](import:notion:{target})"
        return match[0]

    def tag(match: re.Match[str]) -> str:
        target, text = notion_id(match[2]), match[3].strip()
        if target in known:
            return f"[{text or known[target]}](import:notion:{target})"
        return f"[{text or 'Notion'}]({match[2]})" if match[2].startswith("https://") else text

    return PAGE_TAG.sub(tag, MARKDOWN_LINK.sub(markdown, body))


@dataclass
class Prepared:
    pages: list[dict[str, Any]] = field(default_factory=list)
    databases: list[dict[str, Any]] = field(default_factory=list)
    excluded: int = 0
    invalid: int = 0
    left_out: int = 0
    dropped_properties: int = 0

    def summary(self) -> dict[str, Any]:
        names = {d["id"]: d["title"] for d in self.databases}
        return {
            "pages": len(self.pages),
            "databases": len(self.databases),
            "excluded_for_credentials": self.excluded,
            "invalid_pages": self.invalid,
            "left_out_for_size": self.left_out,
            "dropped_properties": self.dropped_properties,
            "titles": [
                {"title": p["title"], "database": names.get(p["database"] or "")}
                for p in self.pages
            ],
        }

    def content(self) -> str:
        return json.dumps(
            {"pages": self.pages, "databases": self.databases},
            ensure_ascii=False,
            separators=(",", ":"),
        )


def prepare(pages: list[dict[str, Any]], databases: list[dict[str, Any]]) -> Prepared:
    """Checked API records from the agent's pages and databases, within the import limits."""
    result = Prepared()
    for raw in databases[:MAX_DATABASES]:
        identity, title = notion_id(raw.get("id")), (raw.get("title") or "").strip()
        if not identity or not title or any(d["id"] == identity for d in result.databases):
            continue
        if sensitive(title):
            continue
        result.databases.append(
            {"id": identity, "title": title[:200], "parent": notion_id(raw.get("parent"))}
        )
    candidates: list[tuple[str, dict[str, Any]]] = []
    for raw in pages:
        identity, title = notion_id(raw.get("id")), (raw.get("title") or "").strip()
        if not identity or not title or any(i == identity for i, _ in candidates):
            result.invalid += 1
            continue
        candidates.append((identity, raw))
    known = {identity: raw["title"].strip()[:200] for identity, raw in candidates}
    database_ids = {d["id"] for d in result.databases}
    size = 0
    for identity, raw in candidates:
        title = known[identity]
        text = (raw.get("body") or "").strip()
        if len(text) > MAX_BODY_CHARS:
            # Checked before the links are rewritten, not only after (#569).
            result.left_out += 1
            continue
        body = _links(text, known)
        if not body.startswith("# "):
            body = f"# {title}\n\n{body}" if body else f"# {title}"
        properties: dict[str, dict[str, Any]] = {}
        for name, entry in (raw.get("properties") or {}).items():
            kind = entry.get("kind") if isinstance(entry, dict) else None
            value = _value(kind, entry.get("value")) if kind else None
            if not isinstance(name, str) or not name.strip() or value is None:
                result.dropped_properties += 1
                continue
            properties[name.strip()[:100]] = {"kind": kind, "value": value}
        database = notion_id(raw.get("database"))
        page = {
            "id": identity,
            "title": title,
            "body": body.rstrip() + "\n",
            "parent": notion_id(raw.get("parent")),
            "database": database if database in database_ids else None,
            "properties": properties,
        }
        # One page with a credential stays out; the server checks every page again.
        if sensitive({"title": title, "body": page["body"], "properties": properties}):
            result.excluded += 1
            continue
        weight = len(json.dumps(page, ensure_ascii=False).encode()) + 1
        if (
            len(result.pages) >= MAX_PAGES
            or len(page["body"]) > MAX_BODY_CHARS
            or size + weight > MAX_SOURCE_BYTES
        ):
            result.left_out += 1
            continue
        size += weight
        result.pages.append(page)
    return result


def source_for(prepared: Prepared, stamp: str | None = None) -> dict[str, Any]:
    """The single preview source the browser sends after decrypting the bundle."""
    stamp = stamp or datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return {
        "source_id": f"agent-notion:{stamp}",
        "title": "에이전트가 Notion MCP로 읽은 페이지",
        "format": "notion_export",
        "content": prepared.content(),
    }
