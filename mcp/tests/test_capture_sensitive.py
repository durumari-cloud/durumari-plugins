import pytest

from durumari_mcp.capture import contains_sensitive

# Values are assembled at runtime so this file itself carries no credential shape.
KEYLIKE = "Fa" + "ke" + "1234" + "5678"


@pytest.mark.parametrize(
    "text",
    [
        "비밀번호: " + KEYLIKE,
        "발급된 API 키는 " + "0123456789abcdef" * 2,
        "액세스 토큰 = " + KEYLIKE,
        "sk" + "_test_" + "a1b2c3d4e5f6g7h8",
        "rk" + "_live_" + "a1b2c3d4e5f6g7h8",
    ],
)
def test_korean_labels_and_stripe_keys_are_held_back(text):
    assert contains_sensitive(text)


@pytest.mark.parametrize(
    "text",
    [
        "비밀번호는 8자 이상",
        "토큰: 15분",
        "API 키는 OPENAI_API_KEY 환경변수로",
        "암호화: AES256GCM1",
    ],
)
def test_korean_prose_about_credentials_passes(text):
    assert not contains_sensitive(text)


def test_a_mebibyte_of_spaces_scans_quickly():
    import time

    started = time.monotonic()
    assert not contains_sensitive(" " * 1_048_000)
    assert time.monotonic() - started < 2
