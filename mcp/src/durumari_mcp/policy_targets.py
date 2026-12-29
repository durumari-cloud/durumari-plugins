"""Whether work matches the targets an approved correction Policy names (#899, #900).

The server (`durumari.cloud_context.policy_corrections`) and the plugin's prompt hook both
match with this one function, so a Policy the handoff shows is the one the hook shows. The
server imports this package, so there is no second copy to keep in step.

A target is `keyword:<phrase>` or `path:<glob>`, as the Policy index returns it. Standard
library only, and no I/O: the hook runs it on every message.
"""

import re
import unicodedata
from collections.abc import Sequence
from fnmatch import fnmatchcase

KEYWORD = "keyword:"
PATH = "path:"
_WRAPPING = "`'\"“”‘’()[]{}<>,;"
_LINE_SUFFIX = re.compile(r"(?::\d+){1,2}$")
_STARS = re.compile(r"\*{2,}")
_FOLDERS = re.compile(r"(?:/\*{2,})+/")
_TRAILING_WORD = re.compile(r"(?<![^\x00-\x7f])[^\x00-\x7f]+$")


def normal_text(value: str) -> str:
    """NFC, casefolded, whitespace collapsed: how keywords and the text are compared."""
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _plain(token: str) -> bool:
    return token.isascii() and token.isalnum()


def _has_token(text: str, token: str) -> bool:
    if not _plain(token):
        return token in text
    # A Korean particle may follow at once ("API를"), so only ASCII letters and digits bound.
    return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", text) is not None


def _relative(path: str) -> str:
    while path.startswith("./"):
        path = path[2:]
    return path


def _path_tokens(text: str) -> list[str]:
    """The words of the text that read as a file path, as written (paths keep their case)."""
    found = []
    for word in unicodedata.normalize("NFC", text).split():
        token = _LINE_SUFFIX.sub("", word.lstrip(_WRAPPING + "@").rstrip(_WRAPPING + ".:"))
        # A Korean particle may follow a path at once ("src/app.py를").
        bare = _TRAILING_WORD.sub("", token).rstrip(".:")
        for value in dict.fromkeys((token, bare)):
            if "/" in value or "." in value:
                found.append(_relative(value))
    return found


def _slashed(path: str) -> str:
    """A path as `_glob` patterns read it: rooted, every `/` doubled."""
    return ("/" + path).replace("/", "//")


def _glob(value: str) -> str:
    """The fnmatch pattern of a glob for `_slashed` paths.

    A `**/` segment becomes `/*/` between doubled slashes, so its two single slashes also
    meet with nothing between them: it matches any folders or none, without a regex of our
    own. Any other run of stars is one `*`, which crosses `/`.
    """
    parts = _FOLDERS.split("/" + value)
    return "/*/".join(_STARS.sub("*", part).replace("/", "//") for part in parts)


def matches(targets: Sequence[str], *, text: str, paths: Sequence[str] = ()) -> list[str]:
    """The targets that apply to this text or these paths, in the order given.

    `keyword:` matches when every word of the phrase occurs in the text; a word of ASCII
    letters and digits must stand alone, any other word matches inside a longer one.
    `path:` matches a glob against `paths` and the path-like words of the text, a leading
    `./` ignored: `*` crosses `/`, and `**/` also matches no folder at all, so
    `src/**/*.py` covers `src/app.py`.
    """
    normal = normal_text(text)
    candidates = [_relative(unicodedata.normalize("NFC", path)) for path in paths]
    candidates = [_slashed(path) for path in (*candidates, *_path_tokens(text))]
    matched: list[str] = []
    for target in targets:
        if target in matched:
            continue
        if target.startswith(KEYWORD):
            words = normal_text(target[len(KEYWORD) :]).split()
            hit = bool(words) and all(_has_token(normal, word) for word in words)
        elif target.startswith(PATH):
            glob = _relative(target[len(PATH) :].strip())
            pattern = _glob(glob)
            hit = bool(glob) and any(fnmatchcase(path, pattern) for path in candidates)
        else:
            hit = False
        if hit:
            matched.append(target)
    return matched
