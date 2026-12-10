"""Secret-shaped text never becomes a candidate.

The patterns are the server's own (one source, durumari_mcp.secret_patterns), so a line
the server would refuse is already gone here. The server checks again.
"""

import json
import re
from pathlib import PurePath
from typing import Any

from durumari_mcp import secret_patterns

KOREAN_CREDENTIAL_VALUE = secret_patterns.KOREAN_CREDENTIAL_VALUE
SENSITIVE = secret_patterns.SENSITIVE
CREDENTIAL_KEY = secret_patterns.CREDENTIAL_KEY
# Files that hold credentials by convention are never opened.
SECRET_FILES = re.compile(
    r"^(?:\.env(?:\..*)?|.*\.(?:pem|key|p12|pfx|keystore|jks)|id_[a-z0-9]+|"
    r"credentials(?:\.json)?|secrets?\.(?:json|ya?ml|toml))$",
    re.IGNORECASE,
)


def sensitive(value: Any) -> bool:
    """True when text, or any string inside a JSON-like value, looks like a credential."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if secret_patterns.matches(item):
                return True
        elif isinstance(item, dict):
            for key, child in item.items():
                if isinstance(key, str) and child and (
                    CREDENTIAL_KEY.fullmatch(key) or secret_patterns.labelled_field(key, child)
                ):
                    return True
                pending.extend((key, child))
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return False


def scrub(text: str) -> tuple[str, int]:
    """Drop every line that looks like it holds a credential; count what was dropped."""
    kept, dropped = [], 0
    for line in text.splitlines():
        if secret_patterns.matches(line):
            dropped += 1
            continue
        kept.append(line)
    return "\n".join(kept), dropped


def secret_file(path: PurePath) -> bool:
    return bool(SECRET_FILES.match(path.name))


def json_safe(value: Any) -> bool:
    try:
        return not sensitive(json.loads(json.dumps(value)))
    except (TypeError, ValueError):
        return False
