"""Pages an agent read with its own Notion MCP become one sealed `notion_export` source (#392).

Every page and ID below is synthetic.
"""

import json
from typing import Any

import pytest

from durumari_mcp.local_import import bundle, notion
from durumari_mcp.local_import_tools import FRAGMENT, prepare_notion

SECRET = "sk-" + "SyntheticNotionMcpSecret1234567890"
ROADMAP = "1f2e3d4c5b6a49788796a5b4c3d2e1f0"
DECISION = "0a1b2c3d4e5f40718293a4b5c6d7e8f9"
DATABASE = "aaaabbbbccccddddeeeeffff00001111"
TASK = "11111111-1111-4111-8111-111111111111"


def pages() -> list[dict[str, Any]]:
    return [
        {
            "id": f"https://www.notion.so/acme/Roadmap-{ROADMAP}",
            "title": "로드맵",
            "body": (
                "분기 목표입니다.\n\n"
                f'<mention-page url="https://www.notion.so/{DECISION}">'
                "저장 방식 결정</mention-page>"
                " 참고.\n[외부 문서](https://example.com/spec)"
            ),
        },
        {
            "id": "0a1b2c3d-4e5f-4071-8293-a4b5c6d7e8f9",
            "title": "저장 방식 결정",
            "body": f"[로드맵](https://www.notion.so/Roadmap-{ROADMAP})을 따른다.",
            "parent": ROADMAP,
            "database": f"collection://{DATABASE[:8]}-{DATABASE[8:12]}-{DATABASE[12:16]}-"
            f"{DATABASE[16:20]}-{DATABASE[20:]}",
            "properties": {
                "상태": {"kind": "status", "value": "완료"},
                "결정일": {"kind": "date", "value": "2026-12-01T09:00:00.000+09:00"},
                "관련": {"kind": "relation", "value": [f"https://www.notion.so/{ROADMAP}"]},
                "태그": {"kind": "multi_select", "value": ["저장", " "]},
                "점수": {"kind": "number", "value": "높음"},
            },
        },
        {"id": "not-a-notion-id", "title": "ID 없음", "body": "무시"},
        {"id": "ffffeeeeddddccccbbbbaaaa99998888", "title": "열쇠", "body": f"키: {SECRET}"},
    ]


DATABASES = [{"id": f"https://www.notion.so/{DATABASE}?v=1", "title": "결정 기록"}]


def test_prepare_reshapes_pages_into_converter_records():
    prepared = notion.prepare(pages(), DATABASES)
    roadmap, decision = prepared.pages
    assert roadmap["id"] == ROADMAP and decision["id"] == DECISION
    assert roadmap["body"].startswith("# 로드맵\n\n")
    # Links to pages of the batch become import links; other links stay as written.
    assert f"[저장 방식 결정](import:notion:{DECISION})" in roadmap["body"]
    assert "[외부 문서](https://example.com/spec)" in roadmap["body"]
    assert f"[로드맵](import:notion:{ROADMAP})" in decision["body"]
    assert decision["parent"] == ROADMAP and decision["database"] == DATABASE
    assert decision["properties"] == {
        "상태": {"kind": "status", "value": "완료"},
        "결정일": {"kind": "date", "value": "2026-12-01"},
        "관련": {"kind": "relation", "value": [f"notion:{ROADMAP}"]},
        "태그": {"kind": "multi_select", "value": ["저장"]},
    }
    assert prepared.databases == [{"id": DATABASE, "title": "결정 기록", "parent": None}]
    summary = prepared.summary()
    assert summary["excluded_for_credentials"] == 1
    assert summary["invalid_pages"] == 1 and summary["dropped_properties"] == 1
    assert summary["titles"][1] == {"title": "저장 방식 결정", "database": "결정 기록"}
    assert SECRET not in prepared.content()


def test_prepare_keeps_within_import_limits():
    many = [
        {"id": f"{index:032x}", "title": f"페이지 {index}", "body": "본문"} for index in range(60)
    ]
    prepared = notion.prepare(many, [])
    assert len(prepared.pages) == notion.MAX_PAGES and prepared.left_out == 10
    large = [
        {"id": f"{index:032x}", "title": f"큰 페이지 {index}", "body": "가" * 90_000}
        for index in range(3)
    ]
    sized = notion.prepare(large, [])
    assert len(sized.content().encode()) <= notion.MAX_SOURCE_BYTES and sized.left_out >= 1
    # A row of an unknown database is still a page, without a group.
    orphan = notion.prepare([{"id": ROADMAP, "title": "행", "database": DATABASE}], [])
    assert orphan.pages[0]["database"] is None


def test_prepare_notion_stages_only_ciphertext_for_the_task():
    calls: list[tuple[str, dict[str, Any]]] = []

    def resources(action: str, body: dict[str, Any]) -> dict[str, Any]:
        calls.append((action, body))
        if action == "begin":
            return {"task_ref": TASK, "browser_url": "https://preview.example/r?request=1"}
        return {"staged": True}

    value = prepare_notion(
        resources,
        project_ref="22222222-2222-4222-8222-222222222222",
        request_key="notion-mcp-1",
        pages=pages(),
        databases=DATABASES,
    )
    assert value["status"] == "ready_for_review"
    assert [action for action, _ in calls] == ["begin", "stage"]
    assert calls[0][1]["kind"] == "import" and calls[0][1]["action"] == "manage"
    staged = calls[1][1]
    assert "로드맵" not in json.dumps(staged, ensure_ascii=False)
    url, key = value["browser_url"].split(FRAGMENT)
    source = bundle.open_sealed(staged["ciphertext"], key, TASK)
    assert source["format"] == "notion_export"
    assert source["source_id"].startswith("agent-notion:")
    records = json.loads(source["content"])
    assert [page["id"] for page in records["pages"]] == [ROADMAP, DECISION]
    assert value["summary"]["pages"] == 2 and value["summary"]["databases"] == 1


def test_prepare_notion_opens_no_task_when_nothing_fits():
    empty = prepare_notion(
        lambda action, body: pytest.fail("no task for nothing"),
        project_ref="22222222-2222-4222-8222-222222222222",
        request_key="k",
        pages=[{"id": "x", "title": "ID 없음"}],
        databases=[],
    )
    assert empty["status"] == "nothing_found"
