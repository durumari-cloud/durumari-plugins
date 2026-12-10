"""A Notion page's links are rewritten in linear time (#569).

Each body below took seconds with the earlier link patterns (minutes at 100,000 characters,
the body limit), on a server worker for a remote connector. Every ID is synthetic.
"""

import time

import pytest

from durumari_mcp.local_import import notion

PAGE = "1f2e3d4c5b6a49788796a5b4c3d2e1f0"
OTHER = "0a1b2c3d4e5f40718293a4b5c6d7e8f9"


@pytest.mark.parametrize(
    ("unit", "size"),
    [('<page url="x"', 20_000), ("<page", 99_970), ("[](http://", 99_970)],
)
def test_unclosed_links_are_read_quickly(unit, size):
    body = (unit * (size // len(unit) + 1))[:size]
    started = time.perf_counter()
    prepared = notion.prepare([{"id": PAGE, "title": "합성", "body": body}], [])
    assert time.perf_counter() - started < 1
    assert prepared.pages and body.strip() in prepared.pages[0]["body"]


def test_links_to_the_batch_are_still_rewritten():
    known = {OTHER: "다른 페이지"}
    body = (
        f"[다음](https://www.notion.so/acme/Next-{OTHER}) "
        f'<mention-page url="https://www.notion.so/{OTHER}">언급</mention-page> '
        f'<page title="t" url="https://www.notion.so/{OTHER}" data-x="1"></page> '
        '[외부](https://example.com/a(b)) <page url="https://example.com/x">밖</page>'
    )
    assert notion._links(body, known) == (
        f"[다음](import:notion:{OTHER}) [언급](import:notion:{OTHER}) "
        f"[다른 페이지](import:notion:{OTHER}) "
        "[외부](https://example.com/a(b)) [밖](https://example.com/x)"
    )


def test_a_body_over_the_limit_is_left_out_before_its_links_are_read(monkeypatch):
    read = []
    monkeypatch.setattr(notion, "_links", lambda body, known: read.append(body) or body)
    prepared = notion.prepare(
        [{"id": PAGE, "title": "합성", "body": "x" * (notion.MAX_BODY_CHARS + 1)}], []
    )
    assert prepared.left_out == 1 and not prepared.pages and read == []
