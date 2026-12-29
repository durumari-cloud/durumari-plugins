"""The shared credential patterns (durumari-cloud/durumari#302): what the label rule
catches, what it must let through, and what it knowingly misses."""

import base64
import hashlib
import random
import re
import time

import pytest

from durumari_mcp import capture, secret_patterns
from durumari_mcp.local_import import secrets as local_import

# Synthetic values assembled at runtime so this file itself carries no credential shape.
DIGEST = hashlib.sha256(b"durumari synthetic test value").digest()
HEX64 = DIGEST.hex()
HEX40, HEX32 = HEX64[:40], HEX64[:32]
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
MIXED = "".join(ALPHABET[byte % 62] for byte in DIGEST)  # 32 letters and digits
BASE64 = base64.b64encode(hashlib.sha512(b"durumari synthetic").digest()).decode()[:40]
UUID = "0d1d8f6d-88d2-4f3d-ba1d-f69ce2f4470c"
LABELLED = {
    "korean label, no particle": "스테이징 API 키 " + HEX32,
    "english sentence": "The API key for staging is " + MIXED,
    "label inside a variable name": "DB_PASSWORD=" + MIXED,
    "aws secret key": "AWS_SECRET_ACCESS_KEY=" + BASE64,
    "bare token label": "GITHUB_TOKEN: " + MIXED,
    "table cell": "| 토큰 | " + MIXED + " |",
    "value on the next line": "서비스 키\n" + HEX32,
    "bearer without a header name": "Bearer " + MIXED,
    "quoted": 'webhook secret "' + MIXED + '"',
}
ORDINARY = {
    "commit sha": "커밋 " + HEX40,
    "commit that fixed tokens": "토큰 검증을 고친 커밋 " + HEX40,
    "sha256": "sha256: " + HEX64,
    "hash of a password": "password_hash sha256 " + HEX64,
    "fingerprint of a key": "API 키 지문 " + HEX32,
    "hash of a token": "토큰 해시 " + HEX64,
    "image digest": "image: token-service@sha256:" + HEX64,
    "uuid": "문서 " + UUID,
    "uuid of a token": "토큰 ID " + UUID,
    "uuid of a secret": "secret_id " + UUID,
    "paging token": "next_page_token " + MIXED,
    "request key": "request_key exe." + MIXED,
    "cache key": "cache key " + HEX32,
    "model name": "토큰 한도 모델 claude-opus-5-5-20261101",
    "secret name": "API 키 이름 CLOUDFLARE_API_TOKEN_STAGING",
    "path": "비밀값 경로 /api/v2/projects/secrets/list/of/names2",
    "encoded file": "토큰 이미지 " + "A1b2C3d4" * 100,
    "prose": "비밀번호는 8자 이상, 토큰은 15분 뒤 만료",
}
# Out of scope by decision (#302): refusing these would refuse ordinary documents.
MISSED = {
    "no label at all": HEX32,
    "no label, mixed": "값 " + MIXED,
    "unqualified key": "key " + HEX32,
    "label after the value": MIXED + " 가 새 API 키",
    "label far away": "토큰" + " 설명" * 30 + " " + MIXED,
}


def test_the_synthetic_values_have_the_shapes_the_cases_rely_on():
    assert secret_patterns.key_shaped(HEX32) and secret_patterns.key_shaped(MIXED)
    assert secret_patterns.key_shaped(BASE64) and ("+" in BASE64 or "/" in BASE64)
    assert not secret_patterns.key_shaped(UUID)


@pytest.mark.parametrize("case", sorted(LABELLED))
def test_a_key_shaped_value_after_a_credential_label_is_refused(case):
    text = LABELLED[case]
    # The fixed formats alone let every one through; an environment-style name
    # (`DB_PASSWORD=`) is also caught by its own rule, whatever the value looks like.
    assert not secret_patterns.SENSITIVE.search(text)
    assert secret_patterns.matches(text)
    rules = {finding.rule for finding in secret_patterns.find(text)}
    assert "labelled_key" in rules and rules <= {"labelled_key", "assigned_value"}
    assert capture.contains_sensitive(text) and local_import.sensitive(text)


@pytest.mark.parametrize("case", sorted(ORDINARY))
def test_hashes_identifiers_and_prose_still_pass(case):
    text = ORDINARY[case]
    assert not secret_patterns.matches(text)
    assert secret_patterns.find(text) == []
    assert not capture.contains_sensitive(text) and not local_import.sensitive(text)


@pytest.mark.parametrize("case", sorted(MISSED))
def test_what_the_label_rule_knowingly_lets_through(case):
    assert not secret_patterns.matches(MISSED[case])


def test_a_json_field_named_like_a_credential_with_a_key_shaped_value_is_refused():
    assert secret_patterns.labelled_field("db_token", MIXED)
    assert capture.contains_sensitive({"settings": {"db_token": MIXED}})
    assert local_import.sensitive({"settings": {"db_token": MIXED}})
    for key, value in (("db_token", "15m"), ("commit", HEX40), ("token_id", UUID), ("note", MIXED)):
        assert not secret_patterns.labelled_field(key, value)
        assert not capture.contains_sensitive({key: value})


def test_a_finding_is_a_rule_and_a_line_and_never_the_value():
    text = "첫 줄\n" + LABELLED["table cell"] + "\n셋째 줄 password: " + "q" * 9
    found = secret_patterns.find(text)
    assert found == [
        secret_patterns.Finding("labelled_key", 2),
        secret_patterns.Finding("known_format", 3),
    ]
    assert MIXED not in repr(found)
    assert secret_patterns.find((LABELLED["table cell"] + "\n") * 50, limit=3) == [
        secret_patterns.Finding("labelled_key", line) for line in (1, 2, 3)
    ]


def test_the_thresholds_are_length_character_kinds_and_entropy():
    assert not secret_patterns.key_shaped(HEX32[:31])  # hexadecimal under 32
    assert not secret_patterns.key_shaped("0123" * 8)  # hexadecimal, digits only
    assert not secret_patterns.key_shaped("ab12" * 8 + "zz")  # repeats: under 3.5 bits
    assert not secret_patterns.key_shaped(MIXED[:19])  # letters and digits under 20
    assert not secret_patterns.key_shaped("getAccessTokenForUserAccount2")  # one digit
    assert not secret_patterns.key_shaped("sha256WithRSAEncryptionScheme")  # digits together
    assert secret_patterns.key_shaped(MIXED[:20]) == (
        sum(a.isdigit() != b.isdigit() for a, b in zip(MIXED[:20], MIXED[1:20], strict=False)) >= 3
        and sum(c.isdigit() for c in MIXED[:20]) >= 2
    )
    assert round(secret_patterns.entropy("aabb"), 3) == 1.0
    assert secret_patterns.entropy("") == 0.0


def test_both_sides_kept_what_each_caught_before_the_merge():
    # The local capture's own shapes (a spaced label, any Authorization value) ...
    capture_only = ["api key: anything", "Authorization: Basic abc", "access token = x"]
    # ... and the server's (provider prefixes, connection strings, client secrets).
    server_only = [
        "AK" + "IA" + "ABCDEFGHIJKLMNOP",
        "postgresql" + "://app:hunter2x@db.internal:5432/app",
        "client_secret=anything",
        "ey" + "JhbGciOiJIUzI1.ey" + "JzdWIiOiIxMjM0.abcdefghij",
    ]
    for text in capture_only + server_only:
        assert secret_patterns.SENSITIVE.search(text), text
        assert capture.contains_sensitive(text) and local_import.sensitive(text), text


@pytest.mark.parametrize(
    "text",
    [
        ("토큰 " + "a" * 20 + "\n") * 40_000,
        "비밀번호 " + "a1B2" * 250_000,
        ("| 키 | " + HEX32 + " |\n") * 20_000,
        "token " * 170_000,
        # One line with many matches: line numbers were counted from the start per match.
        "PASSWORD=abcd " * 74_000,
        ("token " + "a1B2c3D4e5F6g7H8i9J0kL ") * 20_000,
        # One run with many token starts was read again from each of them (durumari#992).
        "eyJ-" * 250_000,
        "eyJ-abcdefgh." + "eyJ-" * 250_000,
        # Every pair has an edge where a value may start (durumari#1020).
        "값a" * 500_000,
        "값eyJ" * 250_000,
        "값sk-" * 250_000,
    ],
    ids=[
        "labels without keys",
        "one long run",
        "table rows",
        "labels only",
        "one line, many assignments",
        "one line, many labelled keys",
        "one run, many token starts",
        "a first part, then many token starts",
        "an edge at every other letter",
        "token starts between Korean letters",
        "key starts between Korean letters",
    ],
)
def test_large_inputs_are_scanned_in_linear_time(text):
    started = time.monotonic()
    secret_patterns.matches(text)
    secret_patterns.find(text)
    assert time.monotonic() - started < 2


OLD_JWT = re.compile(
    secret_patterns.EDGE
    + r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    + secret_patterns.VALUE_END,
    re.IGNORECASE,
)
START, LONG = "ey" + "J", "a1B2c3D4"
JWT_PARTS = [
    *(START, START.upper(), START + LONG, "." + START + LONG, "." + START + LONG, "." + LONG),
    *(LONG, "-", "_", ".", " ", "가", "x", "\n"),
]


def test_a_json_web_token_is_found_where_it_was_before():
    rng = random.Random(992)
    found = 0
    for _ in range(60_000):
        text = "".join(rng.choices(JWT_PARTS, k=rng.randint(1, 9)))
        old = OLD_JWT.search(text)
        lines = [finding.line for finding in secret_patterns.find(text)]
        assert lines[:1] == ([text.count("\n", 0, old.start()) + 1] if old else []), repr(text)
        found += old is not None
    assert found > 1_000  # the inputs do reach the pattern


# One value of each format that needs an edge before or after it (durumari#1020).
VALUES = {
    "openai": "s" + "k-" + "fake1234" * 3,
    "github": "gh" + "p_" + "fake1234" * 3,
    "github fine-grained": "github" + "_pat_" + "fake1234" * 3,
    "durumari": "mp" + "a_" + "fake1234" * 3,
    "aws": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "aws session": "AS" + "IA" + "ABCDEFGHIJKLMNOP",
    "slack": "xo" + "xb-" + "1234567890-fake",
    "stripe": "s" + "k_live_" + "fake1234" * 2,
    "gitlab": "gl" + "pat-" + "fake1234fake1234fake",
    "hugging face": "h" + "f_" + "fake1234" * 4,
    "npm": "np" + "m_" + "fake12345" * 4,
    "pypi": "py" + "pi-AgE" + "fake1234" * 7,
    "google oauth": "ya" + "29." + "fake1234" * 4,
    "telegram bot": "123456789" + ":AA" + "fake1234" * 4 + "f",
    "jwt": START + "hbGciOiJI." + START + "zdWIiOiIx.c2lnbmF0dXJl",
    "google": "AI" + "za" + "fake1234" * 4 + "fak",
    "connection string": "postgresql" + "://app:hunter2x@db.internal:5432/app",
    "assigned": "pass" + "word=hunter2x",
    "assigned key": "secret" + "_key=hunter2x",
}
SENTENCES = {
    "a particle after it": "운영 키는 {}이고 내일 바꾼다",
    "a particle before it": "값은{} 이다",
    "particles on both sides": "값은{}를 쓴다",
    "blanks": "운영 키는 {} 이고 내일 바꾼다",
    "backticks": "운영 키는 `{}`를 쓴다",
    "brackets": "운영 키({})를 쓴다",
    "a line of its own": "운영 키\n{}\n끝",
    "another script": "clé{}é",
}


@pytest.mark.parametrize("sentence", SENTENCES)
@pytest.mark.parametrize("case", VALUES)
def test_a_value_is_refused_whatever_letters_stand_beside_it(case, sentence):
    text = SENTENCES[sentence].format(VALUES[case])
    assert secret_patterns.matches(text)
    assert capture.contains_sensitive(text) and local_import.sensitive(text)
    line = 2 if "\n" in text else 1
    assert {finding.line for finding in secret_patterns.find(text)} == {line}


# What starts or looks like a credential in a Korean sentence and is none.
NOT_VALUES = [
    *("sk-로 시작하는 키", "AKIA로 시작하는 16자", "ghp_로 시작하는 토큰", "xoxb-는 봇 토큰이다"),
    *("값은task-1234567890abcdef1234이고", "담당은risk-assessment-for-the-launch를 본다"),
    *("키마스크disk-usage-by-container-name이고", "이름은my_ghp_fake1234fake1234fake1234이다"),
    *("문서" + UUID + "를 고쳤다", "커밋" + HEX40 + "이고", "해시는" + HEX64 + "이다"),
    *("링크는https://durumari.cloud/docs/skill-authoring-guide-for-teams를 본다",),
    *("비밀번호는password라는 이름의 칸이다", "브랜치wave1/b2b-1020-secret-particle에"),
]


@pytest.mark.parametrize("text", NOT_VALUES)
def test_a_korean_sentence_about_something_else_still_saves(text):
    assert secret_patterns.find(text) == []
    assert not capture.contains_sensitive(text) and not local_import.sensitive(text)


def test_nothing_refused_with_the_old_edges_passes_now():
    edges = (secret_patterns.EDGE, secret_patterns.VALUE_END)
    source = secret_patterns.SENSITIVE.pattern
    for edge in edges:
        assert edge in source
        source = source.replace(edge, r"\b")
    old = re.compile(source, secret_patterns.SENSITIVE.flags)
    parts = [
        *VALUES.values(),
        "이고",
        "값은",
        "é",
        " ",
        "-",
        "_",
        ".",
        "a",
        "Z",
        "9",
        "'",
        "`",
        "\n",
    ]
    rng = random.Random(1020)
    kept = gained = 0
    for _ in range(40_000):
        text = "".join(rng.choices(parts, k=rng.randint(1, 5)))
        before, now = bool(old.search(text)), bool(secret_patterns.SENSITIVE.search(text))
        assert now or not before, repr(text)
        kept += before
        gained += now and not before
        # Only a letter outside ASCII or a "-" at the end of a value makes a difference.
        assert before == now or not text.isascii() or "-" in text, repr(text)
    assert kept > 1_000 and gained > 1_000


# Moving a code folder or a Notion workspace into Durumari through an AI (onboarding)
# brings `.env` lines and settings pages: a person's own short password is not key-shaped,
# so the label rule alone let these through.
ASSIGNED = {
    "env password": "DB_" + "PASSWORD=" + "hunter2",
    "env password, quoted": "DB_" + 'PASSWORD="' + "hunter2" + '"',
    "env secret": "JWT_" + "SECRET=" + "s3cr3t",
    "env token": "GITHUB_" + "TOKEN=" + "abcd1234",
    "yaml secret key": "secret_" + "key: " + "notsorandom",
    "django": "SECRET_" + "KEY = 'django-insecure-" + "abc123'",
    "digits only": "ADMIN_" + "PASSWORD=" + "123456",
}
PROVIDER = {
    "pgp private key": "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----",
    "gitlab": "gl" + "pat-" + "abcdefghij" * 2,
    "hugging face": "hf" + "_" + "a1" * 17,
    "npm": "np" + "m_" + "a1" * 18,
    "google oauth": "ya" + "29." + "a1" * 16,
    "telegram bot": "123456789" + ":AA" + "a1" * 16 + "b",
    "slack webhook": "https://hooks.slack" + ".com/services/T000/B000/" + "X1" * 12,
    "discord webhook": "https://discord" + ".com/api/webhooks/123456789/" + "a1" * 15,
}
# What a person or an Agent writes instead of a value, and settings that only look close.
STILL_SAVES = {
    "omitted marker": "DB_PASSWORD=" + secret_patterns.OMITTED_VALUE,
    "omitted marker, plain label": "api_key: " + secret_patterns.OMITTED_VALUE,
    "angle placeholder": "OPENAI_API_KEY=<your key>",
    "shell reference": "DB_PASSWORD=${DB_PASSWORD}",
    "code reference": "api_key=os.environ['OPENAI_API_KEY']",
    "korean duration": "access_token: 15분 유효",
    "minimum length": "password_min_length: 12",
    "token limit": "input_token_limit: 8192",
    "plural tokens": "max_tokens=4096",
    "certificate": "-----BEGIN CERTIFICATE-----",
}


@pytest.mark.parametrize("case", sorted(ASSIGNED))
def test_an_environment_style_credential_name_with_any_real_value_is_refused(case):
    text = "설정\n" + ASSIGNED[case] + "\n끝"
    assert secret_patterns.matches(text)
    assert secret_patterns.Finding("assigned_value", 2) in secret_patterns.find(text)
    assert capture.contains_sensitive(text) and local_import.sensitive(text)


@pytest.mark.parametrize("case", sorted(PROVIDER))
def test_more_provider_formats_are_refused(case):
    assert secret_patterns.SENSITIVE.search("메모 " + PROVIDER[case] + " 끝")


@pytest.mark.parametrize("case", sorted(STILL_SAVES))
def test_placeholders_markers_and_settings_still_save(case):
    assert not secret_patterns.matches(STILL_SAVES[case])
