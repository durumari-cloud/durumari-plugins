"""Local import: sessions, vault and folder documents become drafts; nothing raw leaves.

All fixtures are synthetic files under a temporary home folder (durumari#352).
"""

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag

from durumari_mcp.credentials import AdapterError
from durumari_mcp.local_import import bundle, documents, sessions
from durumari_mcp.local_import.drafts import session_drafts
from durumari_mcp.local_import_tools import FRAGMENT, approved_folder, prepare

SECRET = "sk-" + "SyntheticLocalImportSecret1234567890"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def jsonl(path: Path, records: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        encoding="utf-8", data="\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
    )
    return path


def turn(kind: str, content: Any, when: str, **extra: Any) -> dict[str, Any]:
    return {
        "type": kind,
        "timestamp": when,
        "sessionId": "cc-session-1",
        "cwd": "/work/demo-app",
        "isSidechain": False,
        "message": {"role": kind, "content": content},
        **extra,
    }


def tool(name: str, ident: str, value: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": ident, "name": name, "input": value}


def result(ident: str, text: str) -> dict[str, Any]:
    return {"type": "tool_result", "tool_use_id": ident, "content": text}


QUESTION = {
    "question": "후보 전달 방식을 어떻게 할까요?",
    "header": "전달 방식",
    "options": [
        {"label": "암호화 묶음 (Recommended)", "description": "열쇠는 주소 조각에만 둔다"},
        {"label": "파일 고르기", "description": "단계가 하나 늘어난다"},
    ],
}


@pytest.fixture
def home(tmp_path: Path) -> Path:
    root = tmp_path / "home"
    claude = root / ".claude" / "projects" / "-work-demo-app"
    jsonl(
        claude / "cc-session-1.jsonl",
        [
            {"type": "custom-title", "customTitle": "데모 가져오기 구현", "sessionId": "cc"},
            turn("user", "가져오기 기능을 만들어 줘", "2026-12-03T01:00:00Z"),
            turn(
                "assistant",
                [
                    {"type": "thinking", "thinking": "결정: 생각 속 문장은 쓰지 않는다"},
                    {"type": "text", "text": "결정: 미리보기에서 고른 것만 저장한다\n다른 줄"},
                    tool("AskUserQuestion", "q1", {"questions": [QUESTION]}),
                ],
                "2026-12-03T01:01:00Z",
            ),
            turn(
                "user",
                [result("q1", 'answered: "후보 전달 방식을 어떻게 할까요?"="암호화 묶음"')],
                "2026-12-03T01:02:00Z",
                toolUseResult={
                    "questions": [QUESTION],
                    "answers": {QUESTION["question"]: "암호화 묶음 (Recommended)"},
                },
            ),
            turn(
                "assistant",
                [tool("ExitPlanMode", "p1", {"plan": "# 로컬 가져오기 계획\n\n1. 수집기"})],
                "2026-12-03T01:03:00Z",
            ),
            turn(
                "user",
                [result("p1", "User has approved your plan. You can now start coding.")],
                "2026-12-03T01:04:00Z",
            ),
            turn(
                "assistant",
                [
                    tool(
                        "mcp__ccd_turn__update_plan",
                        "u1",
                        {
                            "items": [
                                {"content": "이슈 열기", "status": "in_progress"},
                                {"content": "수집기 만들기", "status": "pending"},
                                {"content": "시험", "status": "pending"},
                            ]
                        },
                    ),
                    tool("mcp__ccd_turn__update_plan", "u2", {"advance": True}),
                    {"type": "text", "text": f"Decision: token is {SECRET}"},
                    tool(
                        "Bash",
                        "b1",
                        {"command": "cat notes.txt"},
                    ),
                ],
                "2026-12-03T01:05:00Z",
            ),
            turn(
                "user",
                [result("b1", "결정: 도구 출력 속 문장은 결정이 아니다")],
                "2026-12-03T01:06:00Z",
            ),
            turn(
                "assistant",
                [{"type": "text", "text": "결정: 하위 에이전트 결정"}],
                "2026-12-03T01:07:00Z",
                isSidechain=True,
            ),
        ],
    )
    # A finished session: wrap_up checks the list off, so no work log.
    jsonl(
        claude / "cc-session-2.jsonl",
        [
            turn(
                "assistant",
                [
                    tool(
                        "TodoWrite", "t1", {"todos": [{"content": "끝낼 일", "status": "pending"}]}
                    ),
                    tool("mcp__ccd_turn__wrap_up", "w1", {"recap": "다 끝났어요."}),
                ],
                "2026-12-02T01:00:00Z",
                sessionId="cc-session-2",
            )
        ],
    )
    jsonl(
        root / ".codex" / "sessions" / "2026" / "12" / "02" / "rollout-2026-12-02T10-00-00-"
        "01a23445-6f7f-70d1-9436-cd5de07d78f5.jsonl",
        [
            {
                "type": "session_meta",
                "timestamp": "2026-12-02T10:00:00Z",
                "payload": {
                    "id": "codex-1",
                    "cwd": "/work/other",
                    "timestamp": "2026-12-02T10:00Z",
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-02T10:01:00Z",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "<env>x</env>배포 정리해 줘"}],
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-02T10:02:00Z",
                "payload": {
                    "type": "function_call",
                    "name": "update_plan",
                    "arguments": json.dumps(
                        {
                            "plan": [
                                {"step": "점검", "status": "completed"},
                                {"step": "배포", "status": "pending"},
                            ]
                        }
                    ),
                },
            },
            {
                "type": "response_item",
                "timestamp": "2026-12-02T10:03:00Z",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "- **Decision**: 배포는 금요일에 하지 않는다",
                        }
                    ],
                },
            },
        ],
    )
    gemini = root / ".gemini" / "tmp" / "abc123"
    gemini.mkdir(parents=True)
    (gemini / ".project_root").write_text(encoding="utf-8", data="/work/gem")
    (gemini / "chats").mkdir()
    (gemini / "chats" / "session-2026-12-01T09-00-aaaa.json").write_text(
        encoding="utf-8",
        data=json.dumps(
            {
                "sessionId": "gem-1",
                "startTime": "2026-12-01T09:00:00Z",
                "messages": [
                    {"type": "user", "content": "문서 정리", "timestamp": "2026-12-01T09:00:00Z"},
                    {
                        "type": "gemini",
                        "content": "정리 중이에요.",
                        "timestamp": "2026-12-01T09:01:00Z",
                        "toolCalls": [
                            {
                                "name": "write_todos",
                                "args": {
                                    "todos": [{"description": "목차", "status": "in_progress"}]
                                },
                            }
                        ],
                    },
                ],
            }
        ),
    )
    grok = root / ".grok" / "sessions" / "%2Fwork%2Fgrok" / "g-uuid-1"
    grok.mkdir(parents=True)
    (grok / "summary.json").write_text(
        encoding="utf-8", data=json.dumps({"title": "Grok 작업", "cwd": "/work/grok"})
    )
    jsonl(
        grok / "updates.jsonl",
        [
            {
                "params": {
                    "update": {
                        "sessionUpdate": "user_message_chunk",
                        "content": {"type": "text", "text": "해 줘"},
                    }
                }
            },
            {
                "params": {
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "결정: Grok도 "},
                    }
                }
            },
            {
                "params": {
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "같은 형식을 쓴다"},
                    }
                }
            },
            {
                "params": {
                    "update": {
                        "sessionUpdate": "plan",
                        "entries": [{"content": "남은 단계", "status": "pending"}],
                    }
                }
            },
        ],
    )
    now = time.time()
    for path in root.rglob("*"):
        os.utime(path, (now, now))
    return root


def test_claude_code_digest_keeps_signals_and_skips_raw_material(home: Path):
    path = home / ".claude/projects/-work-demo-app/cc-session-1.jsonl"
    digest = sessions.claude_code(path)
    assert digest is not None
    assert digest.title == "데모 가져오기 구현" and digest.cwd == "/work/demo-app"
    keys = [d.key.split(":")[0] for d in digest.decisions]
    assert keys == ["line", "answer", "plan", "line"]
    assert digest.decisions[1].title == "전달 방식: 암호화 묶음"
    assert "열쇠는 주소 조각에만 둔다" in digest.decisions[1].body
    assert digest.plan == [
        ("이슈 열기", "completed"),
        ("수집기 만들기", "in_progress"),
        ("시험", "pending"),
    ]
    text = json.dumps([d.__dict__ for d in digest.decisions], ensure_ascii=False)
    for absent in ("생각 속", "도구 출력", "하위 에이전트", "가져오기 기능을 만들어 줘"):
        assert absent not in text


def test_session_drafts_drop_secret_lines_and_build_a_work_log(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # CI may put tmp_path under the real home (GitHub runner.temp), so pin home elsewhere.
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "real-home")
    digest = sessions.claude_code(home / ".claude/projects/-work-demo-app/cc-session-1.jsonl")
    assert digest is not None
    drafts = session_drafts(digest, NOW)
    text = json.dumps(drafts, ensure_ascii=False)
    assert SECRET not in text
    kinds = [d["kind"] for d in drafts]
    assert kinds == ["decision", "decision", "decision", "work_log"]
    work_log = drafts[-1]
    assert work_log["title"] == "데모 가져오기 구현"  # The session's own title.
    assert work_log["work_log_status"] == "in_progress"
    assert "## 남은 일\n- 수집기 만들기\n- 시험" in work_log["body"]
    assert "## 다음 작업\n- 수집기 만들기" in work_log["body"]
    assert work_log["origin"]["label"].startswith("~/") is False  # tmp home is not ~
    assert drafts[0]["properties"] == {"decision.date": "2026-12-03"}
    assert all(d["source_id"].startswith("claude_code:cc-session-1:") for d in drafts)
    assert session_drafts(digest, NOW) == drafts  # Same session, same IDs.
    finished = sessions.claude_code(home / ".claude/projects/-work-demo-app/cc-session-2.jsonl")
    assert finished is not None and session_drafts(finished, NOW) == []


def test_claude_code_task_tools_build_the_plan(tmp_path: Path):
    path = jsonl(
        tmp_path / "s.jsonl",
        [
            turn(
                "assistant",
                [
                    tool("TaskCreate", "c1", {"subject": "화면 만들기"}),
                    tool("TaskCreate", "c2", {"subject": "정렬 추가"}),
                    tool("TaskCreate", "c3", {"subject": "지울 일"}),
                    tool("TaskUpdate", "u1", {"taskId": "1", "status": "completed"}),
                    tool("TaskUpdate", "u2", {"taskId": "2", "status": "in_progress"}),
                    tool("TaskUpdate", "u3", {"taskId": "3", "status": "deleted"}),
                ],
                "2026-12-04T01:00:00Z",
            )
        ],
    )
    digest = sessions.claude_code(path)
    assert digest is not None
    assert digest.plan == [("화면 만들기", "completed"), ("정렬 추가", "in_progress")]
    work_log = session_drafts(digest, NOW)[-1]
    assert work_log["kind"] == "work_log"
    # Without a session title: the folder and the step in progress, never the first request.
    assert work_log["title"] == "demo-app — 정렬 추가"


def test_codex_gemini_and_grok_readers(home: Path):
    codex_path = next((home / ".codex/sessions").rglob("rollout-*.jsonl"))
    codex = sessions.codex(codex_path)
    assert codex is not None and codex.session_id == "codex-1" and codex.cwd == "/work/other"
    assert codex.first_prompt == "배포 정리해 줘"
    assert codex.plan == [("점검", "completed"), ("배포", "pending")]
    assert [d.title for d in codex.decisions] == ["배포는 금요일에 하지 않는다"]
    gemini = sessions.gemini(next((home / ".gemini/tmp").rglob("session-*.json")))
    assert (
        gemini is not None
        and gemini.cwd == "/work/gem"
        and gemini.plan == [("목차", "in_progress")]
    )
    grok = sessions.grok(next((home / ".grok/sessions").rglob("updates.jsonl")))
    assert grok is not None and grok.title == "Grok 작업"
    assert [d.title for d in grok.decisions] == ["Grok도 같은 형식을 쓴다"]
    assert grok.plan == [("남은 단계", "pending")]


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    root = tmp_path / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / "Decisions").mkdir()
    (root / "Decisions" / "Queue.md").write_text(
        encoding="utf-8",
        data="---\ntype: decision\ndate: 2026-11-30\ntags: [infra]\n---\n"
        "# 큐\n\nSKIP LOCKED를 쓴다.\n",
    )
    (root / "Roadmap.md").write_text(
        encoding="utf-8",
        data="---\ntitle: 2027 로드맵\ntags: plan, roadmap\n---\n"
        "[[Queue]] 참고, ![[Spec Note]] 포함, "
        "![[diagram.png]] 그림, [[없는 노트]] #idea\n\n```\n#not-a-tag\n```\n",
    )
    (root / "Spec Note.md").write_text(
        encoding="utf-8", data="---\ncategory: spec\n---\n명세 본문\n"
    )
    (root / "Leaky.md").write_text(encoding="utf-8", data=f"api_key = {SECRET}\n")
    (root / ".env").write_text(encoding="utf-8", data=f"TOKEN={SECRET}\n")
    (root / ".obsidian" / "app.json").write_text(encoding="utf-8", data="{}")
    return root


def test_vault_maps_front_matter_tags_and_links(vault: Path):
    drafts, excluded = documents.vault_drafts(vault)
    assert excluded == 1
    by_title = {d["title"]: d for d in drafts}
    assert set(by_title) == {"큐", "2027 로드맵", "Spec Note"}
    queue = by_title["큐"]
    assert queue["kind"] == "decision" and queue["properties"] == {"decision.date": "2026-11-30"}
    assert queue["tags"] == ["obsidian", "infra"]
    roadmap = by_title["2027 로드맵"]
    assert roadmap["tags"] == ["obsidian", "plan", "roadmap", "idea"]
    assert roadmap["relations"] == [queue["source_id"], by_title["Spec Note"]["source_id"]]
    assert not roadmap["body"].startswith("---")
    assert by_title["Spec Note"]["document_type"] == "spec"
    assert SECRET not in json.dumps(drafts)


def test_folder_documents_classify_adr_spec_and_instructions(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "docs" / "adr").mkdir(parents=True)
    (root / "docs" / "specs").mkdir()
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "CLAUDE.md").write_text(encoding="utf-8", data="# 규칙\n테스트를 먼저 쓴다.\n")
    (root / "README.md").write_text(encoding="utf-8", data="# Demo\n소개\n")
    (root / "docs" / "adr" / "0001-queue.md").write_text(
        encoding="utf-8", data="# ADR 1: 큐\n결정 내용\n"
    )
    (root / "docs" / "specs" / "import.md").write_text(encoding="utf-8", data="# 가져오기 명세\n")
    (root / "docs" / ".env").write_text(encoding="utf-8", data=f"KEY={SECRET}")
    (root / "node_modules" / "x" / "README.md").write_text(encoding="utf-8", data="# vendored\n")
    drafts, excluded = documents.folder_drafts(root)
    assert excluded == 0
    by_title = {d["title"]: d for d in drafts}
    assert set(by_title) == {"repo — CLAUDE.md", "Demo", "ADR 1: 큐", "가져오기 명세"}
    assert by_title["ADR 1: 큐"]["kind"] == "decision"
    assert by_title["가져오기 명세"]["document_type"] == "spec"
    assert "agent-instructions" in by_title["repo — CLAUDE.md"]["tags"]
    assert by_title["Demo"]["origin"]["provider"] == "folder"
    # The folder's name and the path inside it, never the absolute path (#352 Preview check).
    assert by_title["Demo"]["origin"]["label"] == "repo/README.md"
    assert by_title["ADR 1: 큐"]["origin"]["label"] == "repo/docs/adr/0001-queue.md"


def test_collect_respects_sources_limits_and_session_folder(home: Path, vault: Path):
    everything = bundle.collect(list(bundle.PROVIDERS), 14, [vault], home=home, now=NOW)
    summary = everything.summary()
    assert summary["sessions_read"] == {"claude_code": 1, "codex": 1, "gemini": 1, "grok": 1}
    assert summary["documents"] == 2 and summary["excluded_for_credentials"] == 1
    assert summary["work_logs"] == 4
    only_claude = bundle.collect(["claude_code"], 14, home=home, now=NOW)
    assert set(only_claude.summary()["by_origin"]) == {"claude_code"}
    inside = bundle.collect(
        list(bundle.PROVIDERS), 14, session_folder=Path("/work/other"), home=home, now=NOW
    )
    assert inside.summary()["sessions_read"] == {"codex": 1}
    assert len(bundle.bundle_json(everything.drafts).encode()) <= bundle.MAX_BUNDLE_BYTES


def test_discover_reads_no_content(home: Path, monkeypatch: pytest.MonkeyPatch):
    opened: list[str] = []
    real_open = Path.open

    def spy(self: Path, *args: Any, **kwargs: Any) -> Any:
        opened.append(str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy)
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: opened.append(str(self)) or "")
    result = bundle.discover(14, home=home)
    counts = {place["source"]: place["files"] for place in result["places"]}
    assert counts == {"claude_code": 2, "codex": 1, "gemini": 1, "grok": 1}
    assert not [path for path in opened if "sessions" in path or "projects" in path]


def test_seal_binds_the_task_and_prepare_stages_only_ciphertext(home: Path):
    calls: list[tuple[str, dict[str, Any]]] = []

    def resources(action: str, body: dict[str, Any]) -> dict[str, Any]:
        calls.append((action, body))
        if action == "begin":
            return {
                "task_ref": "11111111-1111-4111-8111-111111111111",
                "browser_url": "https://preview.example/connect/resource?request=1111",
                "expires_at": "2026-12-04T13:00:00Z",
            }
        return {"staged": True}

    value = prepare(
        resources,
        project_ref="22222222-2222-4222-8222-222222222222",
        request_key="local-import-1",
        sources=["claude_code", "codex"],
        home=home,
    )
    assert value["status"] == "ready_for_review"
    assert [action for action, _ in calls] == ["begin", "stage"]
    staged = calls[1][1]
    assert "암호화" not in json.dumps(staged, ensure_ascii=False)
    url, key = value["browser_url"].split(FRAGMENT)
    assert url == "https://preview.example/connect/resource?request=1111"
    source = bundle.open_sealed(staged["ciphertext"], key, staged["task_ref"])
    assert source["format"] == "draft_bundle"
    drafts = json.loads(source["content"])["drafts"]
    assert {d["origin"]["provider"] for d in drafts} == {"claude_code", "codex"}
    with pytest.raises(InvalidTag):
        bundle.open_sealed(staged["ciphertext"], key, "33333333-3333-4333-8333-333333333333")
    assert value["summary"]["decisions"] == 4 and value["summary"]["work_logs"] == 2


def test_prepare_refuses_broad_folders_and_reports_nothing_found(tmp_path: Path):
    with pytest.raises(AdapterError, match="local_import_folder_too_broad"):
        approved_folder(str(Path.home()))
    with pytest.raises(AdapterError, match="local_import_folder_missing"):
        approved_folder(str(tmp_path / "missing"))
    empty = prepare(
        lambda action, body: pytest.fail("no task for nothing"),
        project_ref="22222222-2222-4222-8222-222222222222",
        request_key="k",
        sources=["claude_code"],
        home=tmp_path,
    )
    assert empty["status"] == "nothing_found"
