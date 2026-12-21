"""The one matcher of correction Policy targets, shared by the hook and the server (#900)."""

import pytest

from durumari_mcp.policy_targets import matches


@pytest.mark.parametrize(
    "target,text,expected",
    [
        ("keyword:merge queue", "Put the PR in the Merge  Queue", True),
        ("keyword:merge queue", "queue it after the merge", True),
        ("keyword:merge queue", "merge it", False),
        # A plain ASCII word stands alone; a Korean particle may follow it at once.
        ("keyword:pr", "improve the prompt", False),
        ("keyword:pr", "PR을 올린다", True),
        ("keyword:api", "the api_key and API-v2", True),
        ("keyword:api2", "use api2.", True),
        ("keyword:api", "rapid", False),
        # Any other word matches inside a longer one.
        ("keyword:마이그레이션 번호", "마이그레이션의 번호를 정한다", True),
        ("keyword:마이그레이션 번호", "마이그레이션을 만든다", False),
        ("keyword:c++", "C++로 다시 쓴다", True),
        ("keyword:café", "cafe\u0301 메뉴", True),
        ("keyword:", "anything", False),
        ("note:merge", "merge", False),
    ],
)
def test_keywords_match_words_of_the_text(target, text, expected):
    assert bool(matches([target], text=text)) is expected


@pytest.mark.parametrize(
    "target,text,expected",
    [
        (
            "path:backend/migrations/versions/*.py",
            "edit backend/migrations/versions/0210_x.py",
            True,
        ),
        (
            "path:backend/migrations/versions/*.py",
            "`./backend/migrations/versions/0210_x.py`.",
            True,
        ),
        (
            "path:backend/migrations/versions/*.py",
            "@backend/migrations/versions/a.py:12:3 봐 줘",
            True,
        ),
        ("path:backend/migrations/versions/*.py", "backend/migrations/versions/a.py를 고쳐", True),
        ("path:backend/migrations/versions/*.py", "backend/migrations/env.py", False),
        ("path:backend/**/*.py", "see backend/src/durumari/core/app.py", True),
        ("path:./web/src/**", "web/src/features/work-logs/api.ts", True),
        # `**/` is any folders or none; a single `*/` still needs one.
        ("path:web/src/**/*.tsx", "web/src/App.tsx", True),
        ("path:web/src/**/*.tsx", "web/src/features/a/App.tsx", True),
        ("path:web/src/**/*.tsx", "web/srcs/App.tsx", False),
        ("path:**/pricing.md", "pricing.md", True),
        ("path:**/pricing.md", "docs/ko/pricing.md", True),
        ("path:**/pricing.md", "docs/old-pricing.md", False),
        ("path:docs/**/**/pricing.md", "docs/pricing.md", True),
        ("path:a/**/b/**/c.py", "a/b/x/c.py", True),
        ("path:a/**/b/**/c.py", "a/x/c.py", False),
        ("path:web/*/App.tsx", "web/App.tsx", False),
        ("path:web/*/App.tsx", "web/src/a/App.tsx", True),
        ("path:*.md", "README.md 고쳐 줘", True),
        ("path:*.md", "readme 고쳐 줘", False),
        # Paths keep their case.
        ("path:docs/README.md", "docs/readme.md", False),
        ("path:backend/*", "the backend folder", False),
        ("path:", "a/b", False),
    ],
)
def test_paths_match_the_path_like_words_of_the_text(target, text, expected):
    assert bool(matches([target], text=text)) is expected


def test_given_paths_match_without_being_in_the_text_and_order_is_kept():
    targets = ["path:plugins/**", "keyword:훅", "path:web/*", "keyword:훅", "keyword:배포"]
    found = matches(targets, text="훅을 고친다", paths=["./plugins/durumari-mcp/src/a.py"])
    assert found == ["path:plugins/**", "keyword:훅"]
    assert matches(targets, text="") == []
    assert matches([], text="훅", paths=["web/a"]) == []


def test_a_glob_full_of_stars_stays_fast_on_a_long_prompt():
    text = " ".join(["a/" * 40 + "b"] * 200)
    assert matches(["path:" + "*a" * 29 + "*c"], text=text) == []
    assert matches(["path:" + "**/a/" * 11 + "c"], text=text) == []
