"""Writing-rule help on Context receipts."""

from durumari_mcp.context_client import Receipt

BASE = {
    "status": "stored",
    "project_id": "project-1",
    "context_id": "context-1",
    "revision": 1,
    "request_key": "APP-1-result",
    "replayed": False,
}


def test_receipts_from_older_servers_keep_their_shape():
    assert Receipt.model_validate(BASE).model_dump(exclude_none=True) == BASE


def test_added_tags_and_warnings_reach_the_agent():
    value = {
        **BASE,
        "added_tags": ["APP-12"],
        "warnings": [{"code": "summary_missing", "message": "요약이 비어 있습니다."}],
    }
    assert Receipt.model_validate(value).model_dump(exclude_none=True) == value


def test_malformed_help_never_rejects_a_stored_write():
    value = {
        **BASE,
        "added_tags": ["APP-12", 7, "bad tag with spaces", "x" * 41, "APP-13\n"],
        "warnings": [
            {"code": "title_length", "message": "m" * 400},
            {"code": "Not A Code", "message": "dropped"},
            {"code": "summary_missing\n", "message": "dropped"},
            "not an object",
        ],
    }
    saved = Receipt.model_validate(value).model_dump(exclude_none=True)
    assert saved["added_tags"] == ["APP-12"]
    assert saved["warnings"] == [{"code": "title_length", "message": "m" * 300}]
    assert Receipt.model_validate({**BASE, "warnings": "oops"}).warnings is None


def test_a_changed_value_warning_keeps_the_documents_to_fix():
    """The local receipt names the same documents as the server's (#518)."""
    document = {
        "context_id": "66867783-dd74-447c-aecd-e2daf5264993",
        "title": "Figma 동기화 목록 — 기준 파일",
        "revision": 4,
        "in_summary": True,
    }
    warning = {
        "code": "changed_value_elsewhere",
        "message": "고친 줄에 있던 값이 다른 문서에 남아 있습니다. " + "가" * 460,
        "values": [{"value": "3PmQZDjpbsBAT9QNYrjySD", "count": 2, "documents": [document]}],
    }
    saved = Receipt.model_validate({**BASE, "warnings": [warning]}).model_dump(exclude_none=True)
    (kept,) = saved["warnings"]
    assert kept["values"] == warning["values"]
    # The server writes up to 500 characters; the titles to look at come last.
    assert kept["message"] == warning["message"][:500] and len(kept["message"]) > 300

    noisy = {
        **warning,
        "values": [
            {"value": "v" * 300, "count": 9, "documents": [document] * 9 + ["x", {"title": "t"}]},
            {"value": "", "count": 1, "documents": []},
            {"value": "key", "count": "2", "documents": []},
            "not an object",
            {"value": "second", "count": 1, "documents": "oops"},
            {"value": "fifth", "count": 1, "documents": []},
        ],
        "extra": {"anything": "dropped"},
    }
    (bounded,) = Receipt.model_validate({**BASE, "warnings": [noisy]}).warnings
    assert set(bounded) == {"code", "message", "values"}
    assert [item["value"] for item in bounded["values"]] == ["v" * 200]
    assert len(bounded["values"][0]["documents"]) == 5
    # Other warnings keep only their code and message.
    other = {"code": "summary_missing", "message": "요약", "values": warning["values"]}
    assert Receipt.model_validate({**BASE, "warnings": [other]}).warnings == [
        {"code": "summary_missing", "message": "요약"}
    ]
