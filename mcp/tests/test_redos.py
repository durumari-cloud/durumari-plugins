"""Commands, session logs, vault notes and instruction files are read in linear time (#992).

`test_regex_growth.py` times every pattern of the plugin. Here are the parts that no longer
rest on one pattern, and the patterns they replaced: on short texts the results are the same.
"""

import itertools
import random
import re
import time

import pytest

from durumari_mcp import capture, instruction_files, onboarding
from durumari_mcp import secret_guard_hook as guard
from durumari_mcp.legacy import tool_pattern
from durumari_mcp.local_import import documents, sessions

OLD_AMBIENT = re.compile(r"<([a-z-]+)[^>]*>.*?</\1>", re.DOTALL)
OLD_BLOCK = re.compile(
    re.escape(onboarding.START) + r".*?" + re.escape(onboarding.END), re.DOTALL
)
OLD_WIKI_LINK = re.compile(r"(!?)\[\[([^\]\|#\^]+)(?:[#\^][^\]\|]*)?(?:\|[^\]]*)?\]\]")
OLD_SECRET_TOOLS = re.compile(tool_pattern(
    r"(?:durumari_use_secret|durumari_sign_payload|secret.*(?:reveal|resolve|use)|"
    r"(?:get|read|reveal).*secret|(?:login|credential|password)|"
    r"durumari_context_(?:read|query)|durumari_read_context)"),
    re.IGNORECASE,
)
OLD_VARIABLE = re.compile(
    r"\$(?:\{[#!]?([A-Za-z_][A-Za-z0-9_]*)[^}]*\}|([A-Za-z_][A-Za-z0-9_]*))"
)
OLD_GREP_QUIET = re.compile(
    r"^-[A-Za-z]*[qclL][A-Za-z]*$|^--(?:quiet|silent|count|files-with(?:out)?-matches)$"
)


def texts(parts, longest=10, count=30_000):
    """Every text of up to three of these parts, then seeded random ones of up to `longest`."""
    for size in range(4):
        yield from map("".join, itertools.product(parts, repeat=size))
    rng = random.Random(992)
    for _ in range(count):
        yield "".join(rng.choices(parts, k=rng.randint(4, longest)))


def test_a_blocked_command_is_found_beside_a_long_one():
    started = time.thread_time()
    finding = guard.analyze_command("cat .env; echo " + "${A" * 150_000)
    # The hook has 5 seconds, then the command runs unchecked.
    assert time.thread_time() - started < 2
    assert finding and finding.rule == "sensitive-file"


def test_the_guard_reads_variables_and_options_as_before():
    for text in texts(["$", "{", "}", "#", "!", "A", "b1", "_", ":-", " ", '"', "${A}", "$B"]):
        old = [match[1] or match[2] for match in OLD_VARIABLE.finditer(text)]
        new = guard.variables_in(text)
        # Now also the name after a `${` that is not closed, or that holds another one.
        if not re.search(r"\$\{[^}]*(?:\$|\Z)", text):
            assert new == old, repr(text)
        assert not set(old) - set(new), repr(text)
    for text in texts(["-", "q", "c", "L", "w", "a", "1", "\n", "quiet", "count"], 6):
        assert bool(guard.GREP_QUIET.match(text)) == bool(OLD_GREP_QUIET.match(text)), repr(text)
        flags = ["find-generic-password", text]
        assert guard._issued("security", flags) == bool(
            text.startswith("-") and re.fullmatch(r"-[A-Za-z]*[wg][A-Za-z]*", text)
        ), repr(text)
        script = guard._shell_script("bash", [text, "echo"])
        assert (script == "echo") == bool(re.fullmatch(r"-[a-z]*c[a-z]*", text)), repr(text)


def test_a_first_request_loses_the_same_context_blocks():
    parts = ["<a>", "</a>", "<b-c x='1'>", "</b-c>", "<a", ">", "<", "</", "1", " ", "\n", "말"]
    for text in texts(parts):
        assert sessions._without_ambient(text) == OLD_AMBIENT.sub("", text), repr(text)


@pytest.mark.parametrize("unit", ["<a>", "<a> </a", "<a", "<"])
def test_unclosed_context_blocks_are_read_quickly(unit):
    text = unit * (400_000 // len(unit))
    started = time.thread_time()
    assert sessions._without_ambient(text) == text
    assert time.thread_time() - started < 1


def test_many_unclosed_context_blocks_are_read_quickly():
    names = ("".join(name) for name in itertools.product("abcdefghij", repeat=5))
    text = "".join(f"<{name}>" for name in names)
    started = time.thread_time()
    assert sessions._without_ambient(text) == text
    assert time.thread_time() - started < 1


def test_managed_blocks_are_removed_as_before():
    start, end = onboarding.START, onboarding.END
    for text in texts([start, end, start[:9], end[:9], "a", "\n"], 9, 5_000):
        assert instruction_files.without_blocks(text) == OLD_BLOCK.sub("", text), repr(text)


def test_wiki_links_have_the_same_targets():
    for text in texts(["[[", "]]", "[", "]", "!", "a", "나.md", "|", "#", "^", " ", "\n"]):
        found = [link for link in documents.WIKI_LINK.findall(text) if link[1]]
        assert found == OLD_WIKI_LINK.findall(text), repr(text)


def test_tools_that_give_out_secrets_are_recognised_as_before():
    parts = ["secret", "secre", "use", "reveal", "resolve", "get", "read", "_", "\n", "durumari_"]
    for text in texts([*parts, "context_", "query", "login"]):
        assert bool(capture.SECRET_TOOLS.search(text)) == bool(OLD_SECRET_TOOLS.search(text)), text
