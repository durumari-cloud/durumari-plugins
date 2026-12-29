"""The one source of the plaintext-credential patterns (durumari-cloud/durumari#302).

The server (`durumari.continuity.service`), the local capture (`durumari_mcp.capture`) and
the local import (`durumari_mcp.local_import.secrets`) all read the patterns from here, so
a text one of them refuses is refused by the others. The server imports this package, so
there is no second copy to keep in step.

Three kinds of finding:

- `known_format`: a credential with a fixed shape (a provider prefix, a private key block,
  a connection string with a password, a credential label followed by `:`/`=` and a value).
- `assigned_value`: an environment-style credential name (`DB_PASSWORD=`, `GITHUB_TOKEN:`)
  with a value that is not a placeholder, however short: `.env` files and settings pages.
- `labelled_key`: a long random-looking string within a few words after a credential label
  ("API key for staging is ...", `DB_PASSWORD=...`, a table cell next to "토큰"). The label
  is required: a bare random string, a hash, a commit SHA or a UUID is not refused, since
  refusing those would stop ordinary documents from being saved.

Nothing here returns, logs or stores the matched value: a finding carries only its rule and
its line number.
"""

import math
import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

# `\b` for credentials: the edge of a run of ASCII letters, digits and underscores. A plain `\b`
# counts a Korean letter as part of the word, so it saw no edge between a value and a particle
# ("<value>이고", "값은<value>", durumari#1020). The server's other credential patterns use it too.
EDGE = r"(?a:\b)"
# After a value that may end in "-", where there is no edge. `\b` stays: what it refused still is.
VALUE_END = r"(?:(?![A-Za-z0-9_])|\b)"
# A Korean credential label followed by a key-shaped value. Unlike the English labels it
# also takes a particle ("키는 ...") and only counts when the value looks like a key (8+
# ASCII with a letter and a digit), so prose such as "비밀번호는 8자 이상" or "토큰: 15분"
# still saves.
KOREAN_LABEL = (
    r"(?:비밀 ?번호|패스 ?워드|암호|비밀 ?값|비밀 ?키|시크릿|API ?키|인증 ?키|"
    r"(?:(?:액세스|접근|리프레시|갱신) ?)?토큰)(?: ?값)?"
    r"[ \t]{0,3}(?:(?:은|는|이|가|을|를)[ \t]{0,3}[:=]?|[:=])[ \t]{0,3}[\"'`]?"
)
KOREAN_LABELLED_VALUE = (
    r"(?=[A-Za-z0-9_+/=.~!@#$%^&*-]*[A-Za-z])(?=[A-Za-z0-9_+/=.~!@#$%^&*-]*[0-9])"
    r"[A-Za-z0-9_+/=.~!@#$%^&*-]{8,}"
)
KOREAN_CREDENTIAL_VALUE = KOREAN_LABEL + KOREAN_LABELLED_VALUE
# The English labels that count when `:` or `=` and any value follow, and as a JSON key
# with a value. The union of what the server and the local capture each carried.
_LABELS = (
    r"password|passwd|api[_ -]?key|access[_ -]?token|refresh[_ -]?token|"
    r"client[_ -]?secret|secret|authorization"
)
# A value that only stands in for a credential: a placeholder, a reference to where the
# real value lives, or the marker an Agent writes where it left a value out
# (`OMITTED_VALUE`). "15분"-style durations are settings, not passwords.
OMITTED_VALUE = "[비밀값 제외]"
_PLACEHOLDER = (
    r"(?!<|\$\{|\$[A-Za-z_]|%[A-Za-z_]|\{\{|\[|\*{3}|x{4}|\.{3}|"
    r"(?:your|my|the)[_-]|(?:changeme|example|placeholder|redacted|masked)(?![^\s\"'`,;])|"
    r"(?:none|null|undefined)(?![A-Za-z0-9])|\d+[ \t]*[가-힣]|"
    r"os\.|process\.env|getenv|environ|env\(|settings\.|config\.|self\.|secrets\.)"
)
SENSITIVE = re.compile(
    r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY(?: BLOCK)?-----|"
    + EDGE
    + r"(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|"
    r"github_pat_[A-Za-z0-9_]{16,}|mp[acgr]_[A-Za-z0-9_-]{16,}|"
    # Cloud and collaboration providers with fixed, high-confidence prefixes.
    r"(?:AKIA|ASIA)[0-9A-Z]{16}|xox[abposr]-[A-Za-z0-9-]{10,}|"
    r"[sr]k_(?:live|test)_[0-9A-Za-z]{16,}|glpat-[A-Za-z0-9_-]{20}|hf_[A-Za-z0-9]{30,}|"
    r"npm_[A-Za-z0-9]{36}|pypi-AgE[A-Za-z0-9_-]{50,}|ya29\.[0-9A-Za-z_-]{30,}|"
    r"\d{8,10}:AA[0-9A-Za-z_-]{33})" + VALUE_END + "|"
    # A JWT, read from the start of its run at the first "eyJ" in it: starting at every "eyJ"
    # read a long run of them once each (durumari#992).
    r"(?<![A-Za-z0-9_-])(?>[A-Za-z0-9_-]*?" + EDGE + r"eyJ)[A-Za-z0-9_-]{8,}+"
    r"\.eyJ[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}" + VALUE_END + "|"
    r"AIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])|"
    # Connection strings that embed a password.
     + EDGE + r"[a-z][a-z0-9+.-]{1,20}://[^\s/:@]{0,64}:[^\s/@?#:]{3,}@[^\s/]+|"
    # Webhook URLs carry their secret in the path.
    r"hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/_-]{20,}|"
    r"discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]{20,}|"
    + EDGE
    + r"(?:"
    + _LABELS
    + r")[\"']?\s*[=:]\s*[\"']?"
    + _PLACEHOLDER
    + r"\S+|"
    + KOREAN_CREDENTIAL_VALUE,
    re.IGNORECASE,
)
CREDENTIAL_KEY = re.compile(r"(?:" + _LABELS + r")", re.IGNORECASE)
# An environment-style name that holds a credential (`DB_PASSWORD=`, `AWS_SECRET_ACCESS_KEY:`,
# `GITHUB_TOKEN=`), as `.env` files and settings pages write them, with any value that is
# not a placeholder: a short password a person chose is not key-shaped, so the label rule
# below never sees it. Names are UPPER_CASE (or one of a few unambiguous lower-case names)
# so code (`secret_id: str`, `lease_token = token`) still saves; the value needs four
# characters with a letter, or six of any, so `PASSWORD_MIN=12` or `TOKEN: 15분` still save.
_ASSIGNED_VALUE = r"[A-Za-z0-9_+/=.~!@#$%^&*?|,;:(){}\\-]"
_TYPE_NAME = (
    r"(?!(?:str|bytes|int|bool|float|dict|list|Any|SecretStr|SecretBytes|Optional|Mapped|"
    r"Field|Uuid|UUID|string|number|boolean)(?![A-Za-z0-9]))"
)
ASSIGNED_NAME = re.compile(
    r"(?:(?<![A-Za-z0-9_])[A-Z0-9_]{0,40}?"
    r"(?:PASSWORD|PASSWD|PASSPHRASE|SECRET|TOKEN|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY)"
    r"(?:_(?:KEY|ACCESS_KEY|KEY_BASE))?|"
    r"(?i:" + EDGE + r"(?:secret[_-]?key|private[_-]?key|auth[_-]?token|api[_-]?token|"
    r"db[_-]?password|passphrase)))(?![A-Za-z0-9_])"
    r"[\"']?[ \t]{0,3}[=:][ \t]{0,3}[\"'`]?"
    + _PLACEHOLDER
    + _TYPE_NAME
    + r"(?:(?="
    + _ASSIGNED_VALUE
    + r"{0,64}[A-Za-z])"
    + _ASSIGNED_VALUE
    + r"{4,}|"
    + _ASSIGNED_VALUE
    + r"{6,})"
)

# ----- A random-looking string near a credential label

# What may be a key: one run of the characters keys are written in ("=" only as padding,
# so `NAME=value` is a name and a value). Longer runs are encoded files, not keys.
_CANDIDATE = re.compile(r"[A-Za-z0-9+/_-]{20,}={0,2}")
_CANDIDATE_MAX = 512
# How far before the value its label may stand, on the same line (or at the end of the
# line above, when the value starts its own line).
_WINDOW = 64
# A bare "key" is not a label ("request key", "cache key", "primary key" are not
# credentials): it counts only with a qualifier that makes it one.
_LABEL = re.compile(
    r"(?<![A-Za-z])(?:passwords?|passwd|pwd|passphrase|secrets?|tokens?|credentials?|bearer|"
    r"authorization|(?:api|access|secret|private|signing|encryption|auth|license|licence|"
    r"master|service|client|app|webhook|session|deploy)[ _-]?keys?)(?![A-Za-z])|"
    r"비밀 ?번호|패스 ?워드|암호(?!화)|비밀 ?값|시크릿|토큰|"
    r"(?:비밀|인증|API|접근|액세스|서비스|개인|서명|암호화|라이선스|마스터) ?키",
    re.IGNORECASE,
)
# Words that say the string after the label is not the credential itself: a hash of it, an
# identifier, a commit, or a token that only pages a list.
_NOT_A_CREDENTIAL = re.compile(
    r"hash|sha-?(?:1|256|384|512)?(?![A-Za-z])|md5|digest|checksum|fingerprint|commit|"
    r"revision|etag|uuid|(?<![A-Za-z])ids?(?![A-Za-z])|"
    r"(?:page|next|continuation|cursor|sync|csrf|xsrf|idempotency|request)[ _-]?tokens?|"
    r"해시|체크섬|지문|커밋|리비전|식별자|아이디",
    re.IGNORECASE,
)
_HEX = re.compile(r"[0-9a-fA-F]+")
_ALNUM_RUN = re.compile(r"[A-Za-z0-9]+")
_BASE64_ONLY = re.compile(r"[A-Za-z0-9+/=]+")
# Thresholds (bits per character are Shannon entropy over the string's own characters).
HEX_MIN_LENGTH = 32
HEX_MIN_ENTROPY = 3.0
MIXED_MIN_LENGTH = 20
MIXED_MIN_ENTROPY = 3.5
BASE64_MIN_LENGTH = 32
BASE64_MIN_ENTROPY = 4.0


def entropy(text: str) -> float:
    """Shannon entropy in bits per character."""
    if not text:
        return 0.0
    total = len(text)
    return -sum(n / total * math.log2(n / total) for n in Counter(text).values())


def _classes(text: str) -> tuple[int, int, int]:
    upper = sum(1 for c in text if "A" <= c <= "Z")
    lower = sum(1 for c in text if "a" <= c <= "z")
    digit = sum(1 for c in text if "0" <= c <= "9")
    return upper, lower, digit


def key_shaped(token: str) -> bool:
    """Whether a string has the length, character kinds and entropy of a generated key.

    Judged on its longest run of letters and digits, so a UUID (runs of at most 12), a
    dashed model name or a snake_case identifier is not one:
    - hexadecimal: 32+ characters with letters and digits, 3.0+ bits per character;
    - letters and digits: 20+ characters, 4+ letters, 2+ digits that are spread out (3+
      changes between a letter and a digit), 3.5+ bits per character;
    - base64 with `+` or `/`: 32+ characters with 3+ upper case, 3+ lower case and 2+
      digits, 4.0+ bits per character.
    """
    if len(token) > _CANDIDATE_MAX:
        return False
    core = max(_ALNUM_RUN.findall(token), key=len, default="")
    upper, lower, digit = _classes(core)
    if _HEX.fullmatch(core):
        return (
            len(core) >= HEX_MIN_LENGTH
            and digit > 0
            and upper + lower > 0
            and entropy(core.lower()) >= HEX_MIN_ENTROPY
        )
    if len(core) >= MIXED_MIN_LENGTH and upper + lower >= 4 and digit >= 2:
        changes = sum(1 for a, b in zip(core, core[1:], strict=False) if a.isdigit() != b.isdigit())
        if changes >= 3 and entropy(core) >= MIXED_MIN_ENTROPY:
            return True
    if ("+" in token or "/" in token) and _BASE64_ONLY.fullmatch(token):
        squeezed = re.sub(r"[+/=]", "", token)
        upper, lower, digit = _classes(squeezed)
        return (
            len(token) >= BASE64_MIN_LENGTH
            and upper >= 3
            and lower >= 3
            and digit >= 2
            and entropy(squeezed) >= BASE64_MIN_ENTROPY
        )
    return False


def credential_label(text: str) -> bool:
    """Whether the text ends in a credential label with nothing after it that says the
    value is only a hash, an identifier or a commit."""
    labels = list(_LABEL.finditer(text))
    if not labels:
        return False
    start = labels[-1].start()
    return not any(other.end() > start for other in _NOT_A_CREDENTIAL.finditer(text))


def _newlines(text: str) -> list[int]:
    """Offsets of every line break, found once: line lookups bisect it instead of counting
    or searching back from each match, which was quadratic on one long line."""
    return [match.start() for match in re.finditer("\n", text)]


def _line_start(newlines: list[int], offset: int) -> int:
    """The start of the line holding `offset` (`text.rfind("\\n", 0, offset) + 1`)."""
    index = bisect_left(newlines, offset)
    return newlines[index - 1] + 1 if index else 0


def _before(text: str, start: int, newlines: list[int]) -> str:
    line = _line_start(newlines, start)
    window = text[max(line, start - _WINDOW) : start]
    if line and not window.strip(" \t\"'`|:=>*-"):
        # The value starts its line: its label is the end of the line above.
        above = _line_start(newlines, line - 1)
        window = text[max(above, line - 1 - _WINDOW) : line - 1] + " "
    return window


def _labelled_keys(text: str) -> Iterator[int]:
    """Start offsets of key-shaped strings that follow a credential label."""
    if not _LABEL.search(text):
        return
    newlines: list[int] | None = None
    for match in _CANDIDATE.finditer(text):
        if len(match.group()) > _CANDIDATE_MAX:
            continue
        if newlines is None:
            newlines = _newlines(text)
        if credential_label(_before(text, match.start(), newlines)) and key_shaped(match.group()):
            yield match.start()


def matches(text: str) -> bool:
    """Whether the text holds something that looks like a plaintext credential."""
    return (
        bool(SENSITIVE.search(text))
        or bool(ASSIGNED_NAME.search(text))
        or next(_labelled_keys(text), None) is not None
    )


def labelled_field(key: str, value: object) -> bool:
    """Whether a JSON-like field reads as a credential label holding a key-shaped value
    (`{"db_token": "<random>"}`); the fixed keys are `CREDENTIAL_KEY`."""
    return isinstance(value, str) and credential_label(key) and key_shaped(value.strip())


@dataclass(frozen=True)
class Finding:
    """Where a credential-looking string is, never what it is."""

    rule: str
    line: int


def find(text: str, limit: int = 20) -> list[Finding]:
    """The findings in a text, in order, as rule and 1-based line number only."""
    newlines = _newlines(text)

    def line_of(start: int) -> int:  # 0-based: the line breaks before `start`
        return bisect_left(newlines, start)

    starts = [(match.start(), "known_format") for match in SENSITIVE.finditer(text)]
    # A line a fixed format already names is not named again for its assignment.
    known = {line_of(start) for start, _ in starts}
    starts += [
        (match.start(), "assigned_value")
        for match in ASSIGNED_NAME.finditer(text)
        if line_of(match.start()) not in known
    ]
    starts += [(start, "labelled_key") for start in _labelled_keys(text)]
    seen: set[tuple[str, int]] = set()
    found: list[Finding] = []
    for start, rule in sorted(starts):
        line = line_of(start) + 1
        if (rule, line) not in seen:
            seen.add((rule, line))
            found.append(Finding(rule, line))
        if len(found) >= limit:
            break
    return found
