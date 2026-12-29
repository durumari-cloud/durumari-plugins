"""PreToolUse guard: refuse tool calls that would print a secret value into the chat.

Claude Code and Codex run ``durumari-mcp secret-guard`` before a shell command (and, in
Claude Code, before Read, Grep and file edits). A command that prints an issued token, an
environment dump, a secret variable or a ``.env``/key file is denied with the
``durumari-mcp secret put --from-cmd`` / ``secret run`` command to use instead; anything
else passes. Both hosts read the same PreToolUse ``permissionDecision`` output.

This is an early warning, not a boundary: it reads the command text with a small shell
lexer, so a deliberately hidden read (an interpreter one-liner, an encoded file name)
passes. Output that already reached the model cannot be taken back, which is why the
guard runs before the tool. Failure policy (docs/secret-guard.md): an internal error, an
unreadable payload or a missing runtime lets the call through (fail-open) and says so in
a ``systemMessage``. Turning the guard off stays visible: ``secret-guard --status``
reports it, and a call that would have been denied passes with a ``systemMessage``.

Only the standard library is imported: the hook runs before every shell command.
"""

import fnmatch
import json
import os
import re
import shlex
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Any

CONFIG_NAME = ".durumari/secret-guard.json"
DISABLE_ENV = "DURUMARI_MCP_SECRET_GUARD"
MAX_PAYLOAD = 1 << 20
MAX_DEPTH = 6
RULES = ("env-dump", "secret-variable", "issued-output", "sensitive-file", "guard-config")
SHELL_TOOLS = frozenset({"Bash", "shell", "local_shell", "exec_command", "unified_exec"})
EDIT_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
READ_TOOLS = frozenset({"Read", "Grep", "NotebookRead"})
# The patterns below read each character once: a long command would otherwise run into the
# hook's time limit and pass unchecked (#992).
# Codex apply_patch file headers that touch the guard's own setting.
PATCHED_CONFIG = re.compile(
    r"\*\*\* (?:Add|Update|Delete) File: (?:(?!\*\*\* (?:Add|Update|Delete) File: )[^\n])*?"
    r"\.durumari[/\\\\]secret-guard\.json"
)

# ---------------------------------------------------------------------------- lexer

OPERATORS = ("<<<", "<<-", "&&", "||", ";;", "|&", ">>", "&>", ">&", "<<", "<>", ">|",
             "|", "&", ";", "<", ">", "(", ")", "\n")
SEPARATORS = frozenset({"&&", "||", ";;", "&", ";", "(", ")", "\n"})
PIPES = frozenset({"|", "|&"})
REDIRECT = re.compile(r"(\d*)(>>|>&|<>|>\||<&|&>|>|<)")
FD_REDIRECT = re.compile(r"\d+(?:>>|>&|<>|>\||<&|>|<)")
# $NAME or ${NAME...}; the closing brace is not looked for.
VARIABLE = re.compile(r"\$(?:\{[#!]?)?([A-Za-z_][A-Za-z0-9_]*+)")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*", re.DOTALL)


@dataclass
class Word:
    text: str
    # Names expanded outside single quotes.
    variables: list[str] = field(default_factory=list)


Token = Word | str


def variables_in(text: str) -> list[str]:
    return VARIABLE.findall(text)


class _Lexer:
    """Enough of POSIX shell to find commands, pipes, redirects and substitutions."""

    def __init__(self, source: str) -> None:
        self.source, self.index = source, 0
        self.tokens: list[Token] = []
        self.substitutions: list[str] = []
        self.heredocs: list[tuple[str, bool]] = []

    def run(self) -> tuple[list[Token], list[str]]:
        source = self.source
        while self.index < len(source):
            char = source[self.index]
            if char in " \t\r":
                self.index += 1
            elif char == "\\" and source[self.index + 1:self.index + 2] == "\n":
                self.index += 2
            elif char == "#" and self._boundary():
                while self.index < len(source) and source[self.index] != "\n":
                    self.index += 1
            elif char.isdigit() and self._boundary() and (
                    match := FD_REDIRECT.match(source, self.index)):
                self.tokens.append(match.group(0))
                self.index = match.end()
            elif source.startswith("<(", self.index):
                self.index += 2
                self.substitutions.append(self._balanced("(", ")"))
                self.tokens.append(Word("\0"))
            elif operator := self._operator():
                self.tokens.append(operator)
                self.index += len(operator)
                if operator in {"<<", "<<-"}:
                    self._heredoc_delimiter(operator == "<<-")
                elif operator == "\n" and self.heredocs:
                    self._skip_heredocs()
            else:
                self.tokens.append(self._word())
        return self.tokens, self.substitutions

    def _boundary(self) -> bool:
        return self.index == 0 or self.source[self.index - 1] in " \t\n;&|()"

    def _operator(self) -> str | None:
        for operator in OPERATORS:
            if self.source.startswith(operator, self.index):
                return operator
        return None

    def _heredoc_delimiter(self, strip_tabs: bool) -> None:
        while self.index < len(self.source) and self.source[self.index] in " \t":
            self.index += 1
        word = self._word()
        self.tokens.append(word)
        self.heredocs.append((word.text, strip_tabs))

    def _skip_heredocs(self) -> None:
        """Heredoc bodies are data (often commit messages), not commands."""
        lines = self.source[self.index:].split("\n")
        consumed = 0
        for delimiter, strip_tabs in self.heredocs:
            while consumed < len(lines):
                line = lines[consumed]
                consumed += 1
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
        self.heredocs.clear()
        self.index = min(len(self.source),
                         self.index + sum(len(line) + 1 for line in lines[:consumed]))

    def _balanced(self, opening: str, closing: str) -> str:
        """Text up to the matching closer; quoted closers do not count."""
        depth, start, source, quote = 1, self.index, self.source, ""
        while self.index < len(source):
            char = source[self.index]
            if quote:
                if char == "\\" and quote == '"':
                    self.index += 1
                elif char == quote:
                    quote = ""
            elif char in "'\"" and opening != closing:
                quote = char
            elif char == "\\":
                self.index += 1
            elif char == opening and opening != closing:
                depth += 1
            elif char == closing:
                depth -= 1
                if depth == 0:
                    self.index += 1
                    return source[start:self.index - 1]
            self.index += 1
        return source[start:]

    def _substitution(self) -> bool:
        source = self.source
        if source.startswith("$((", self.index):
            self.index += 3
            self._balanced("(", ")")
            if source.startswith(")", self.index):
                self.index += 1
            return True
        if source.startswith("$(", self.index):
            self.index += 2
            self.substitutions.append(self._balanced("(", ")"))
            return True
        if source.startswith("`", self.index):
            self.index += 1
            self.substitutions.append(self._balanced("`", "`"))
            return True
        return False

    def _word(self) -> Word:
        source = self.source
        text: list[str] = []
        variables: list[str] = []
        while self.index < len(source):
            char = source[self.index]
            if char in " \t\r\n;&|<>()":
                break
            if char == "'":
                end = source.find("'", self.index + 1)
                end = len(source) if end < 0 else end
                text.append(source[self.index + 1:end])
                self.index = end + 1
            elif char == '"':
                self.index += 1
                while self.index < len(source) and source[self.index] != '"':
                    inner = source[self.index]
                    if inner == "\\" and self.index + 1 < len(source):
                        text.append(source[self.index + 1])
                        self.index += 2
                    elif inner in "$`" and self._substitution():
                        text.append("\0")
                    else:
                        variables.extend(self._variable())
                        text.append(inner)
                        self.index += 1
                self.index += 1
            elif char == "\\":
                text.append(source[self.index + 1:self.index + 2])
                self.index += 2
            elif char in "$`" and self._substitution():
                text.append("\0")
            else:
                variables.extend(self._variable())
                text.append(char)
                self.index += 1
        return Word("".join(text), variables)

    def _variable(self) -> list[str]:
        if self.source[self.index] != "$":
            return []
        match = VARIABLE.match(self.source, self.index)
        return [match.group(1)] if match else []


def lex(source: str) -> tuple[list[Token], list[str]]:
    return _Lexer(source).run()


# ---------------------------------------------------------------------------- facts

# Names that end in a credential word: GITHUB_TOKEN, OPENAI_API_KEY, DB_PASSWORD, ...
# (TOKEN_FILE or KEY_PATH name a location, not a value.)
SECRET_VARIABLE = re.compile(
    r"(?:^|_)(?:TOKEN|SECRET|PASSWORD|PASSWD|PASS|PASSPHRASE|KEY|APIKEY|CREDENTIALS?|"
    r"COOKIE|DSN|JWT|BEARER|PAT)$|"
    r"(?:^|_)(?:DATABASE|DB|REDIS|MONGO(?:DB)?|POSTGRES(?:QL)?|AMQP)_URL$",
    re.IGNORECASE,
)
# Programs that show what reaches their standard input or their file arguments.
FILE_READERS = frozenset({
    "cat", "tac", "less", "more", "most", "head", "tail", "bat", "batcat", "nl",
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "awk", "gawk", "mawk", "sed", "cut",
    "sort", "uniq", "column", "paste", "fold", "fmt", "rev", "jq", "yq", "base64", "xxd",
    "od", "hexdump", "strings", "diff", "colordiff", "view", "pr", "expand", "iconv",
})
PRINTERS = FILE_READERS | {"tee", "tr", "xargs", "envsubst", "echo", "printf", "perl",
                           "python", "python3", "ruby", "node"}
GREPS = frozenset({"grep", "egrep", "fgrep", "rg", "ag", "ack"})
GREP_QUIET = re.compile(
    r"^-(?=[A-Za-z]*[qclL])[A-Za-z]+$|^--(?:quiet|silent|count|files-with(?:out)?-matches)$"
)
SAFE_ENV_PARTS = frozenset({
    "example", "examples", "sample", "template", "tmpl", "tpl", "dist", "defaults",
    "schema", "durumari", "md", "skeleton", "stub",
})
KEY_FILES = frozenset({
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_ecdsa_sk", "id_ed25519_sk",
    ".netrc", "_netrc", ".git-credentials", ".pgpass", ".pypirc", ".envrc", ".vault-token",
    "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml",
})
KEY_SUFFIXES = (".key", ".p12", ".pfx", ".jks", ".keystore", ".ppk")
KEY_PATHS = (".aws/credentials", ".config/gh/hosts.yml", ".docker/config.json",
             ".kube/config", ".azure/accesstokens.json", ".terraform.d/credentials.tfrc.json")
WRAPPERS = frozenset({"sudo", "doas", "command", "builtin", "exec", "nohup", "time",
                      "nice", "ionice", "stdbuf", "caffeinate", "noglob", "chronic",
                      "unbuffer", "timeout", "gtimeout", "watch"})
WRAPPER_VALUES = frozenset({"-n", "-u", "-g", "-o", "-e", "-i", "-k", "-s", "-c", "-p"})
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "ash"})
LISTED_FILE_COMMANDS = frozenset({"ls", "test", "[", "stat", "git", "file", "wc", "du"})


def sensitive_path(path: str, allow_files: Iterable[str] = ()) -> bool:
    if not path or "\0" in path:
        return False
    normalized = path.replace("\\", "/")
    name = PurePath(normalized).name
    for pattern in allow_files:
        if fnmatch.fnmatchcase(normalized, pattern) or fnmatch.fnmatchcase(name, pattern):
            return False
    lowered = name.lower()
    if lowered.endswith(".pub"):
        return False
    if lowered == ".env" or lowered.startswith(".env.") or lowered.startswith(".env*") or (
            lowered.endswith(".env") and len(lowered) > 4 and not re.search(r"\s", lowered)):
        return not set(lowered.strip(".").split(".")) & SAFE_ENV_PARTS
    if lowered in KEY_FILES or lowered.endswith(KEY_SUFFIXES):
        return True
    if lowered.endswith(".json") and lowered.startswith(("client_secret", "service-account")):
        return True
    if lowered.endswith(".pem") and ("key" in lowered or "priv" in lowered):
        return True
    return normalized.lower().endswith(KEY_PATHS)


def _program(word: str) -> str:
    name = PurePath(word.replace("\\", "/")).name.lower()
    return name[:-4] if name.endswith(".exe") else name


def _guard_config(path: str) -> bool:
    return path.replace("\\", "/").rstrip("/").endswith(CONFIG_NAME)


# ---------------------------------------------------------------------------- analysis


@dataclass(frozen=True)
class Finding:
    rule: str
    subject: str


@dataclass
class Stage:
    words: list[Word] = field(default_factory=list)
    # Where standard output goes besides the pipe: file names, or "" for the terminal.
    outputs: list[str] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)


def _pipelines(tokens: list[Token]) -> list[list[Stage]]:
    pipelines: list[list[Stage]] = [[Stage()]]
    pending: tuple[str, str] | None = None
    for token in tokens:
        stage = pipelines[-1][-1]
        if isinstance(token, Word):
            if pending is None:
                stage.words.append(token)
                continue
            descriptor, operator = pending
            pending = None
            if operator in {"<", "<>"} and descriptor in {"", "0"}:
                stage.inputs.append(token.text)
            elif operator == "&>" or (descriptor in {"", "1"} and operator in {">", ">>", ">|"}):
                stage.outputs.append(token.text)
            elif descriptor in {"", "1"} and operator == ">&":
                # >&2 still reaches the terminal; >&file is bash for &>file.
                stage.outputs.append("" if token.text.isdigit() or token.text == "-"
                                     else token.text)
            continue
        if token in {"<<", "<<-", "<<<"}:
            pending = ("heredoc", token)
        elif match := REDIRECT.fullmatch(token):
            pending = (match.group(1), match.group(2))
        elif token in PIPES:
            pipelines[-1].append(Stage())
        elif token in SEPARATORS:
            pipelines.append([Stage()])
    return [[stage for stage in line if stage.words or stage.inputs] for line in pipelines]


def _unwrap(argv: list[str]) -> list[str]:
    """Drop assignments and launcher prefixes; keep ``env`` when nothing follows it."""
    index = 0
    while index < len(argv):
        word = argv[index]
        program = _program(word)
        if ASSIGNMENT.fullmatch(word):
            index += 1
        elif program == "env":
            rest = index + 1
            while rest < len(argv) and (argv[rest].startswith("-")
                                        or ASSIGNMENT.fullmatch(argv[rest])):
                rest += 2 if argv[rest] in {"-u", "--unset", "-C", "--chdir"} else 1
            if rest >= len(argv):
                return argv[index:]
            index = rest
        elif program in WRAPPERS:
            index += 1
            while index < len(argv) and argv[index].startswith("-"):
                takes_value = argv[index] in WRAPPER_VALUES and program not in {"command", "exec"}
                index += 2 if takes_value else 1
            if program in {"timeout", "gtimeout"} and index < len(argv):
                index += 1
        else:
            break
    return argv[index:]


def _durumari(argv: list[str]) -> list[str] | None:
    """Arguments after the program when ``argv`` runs durumari-mcp, else None."""
    if not argv:
        return None
    program = _program(argv[0])
    if program == "durumari-mcp":
        return argv[1:]
    if program in {"uv", "uvx", "pipx"}:
        for index, word in enumerate(argv[1:], 1):
            if _program(word) == "durumari-mcp":
                return argv[index + 1:]
        return None
    if re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", program):
        for index in range(1, len(argv) - 1):
            if argv[index] == "-m" and argv[index + 1] == "durumari_mcp":
                return argv[index + 2:]
    return None


def _injected(args: list[str]) -> frozenset[str]:
    """Variable names ``secret run --env VAR[=NAME]`` puts into its child."""
    names = set()
    for index, word in enumerate(args):
        if word == "--":
            break
        value = args[index + 1] if word == "--env" and index + 1 < len(args) else (
            word.removeprefix("--env=") if word.startswith("--env=") else "")
        if value:
            names.add(value.split("=", 1)[0])
    return frozenset(names)


def _issued(program: str, args: list[str]) -> bool:
    """Commands whose standard output is a credential."""
    words = [arg for arg in args if not arg.startswith("-")]
    flags = {arg for arg in args if arg.startswith("-")}

    def starts(*prefix: str) -> bool:
        return tuple(words[:len(prefix)]) == prefix

    if program in {"gh", "glab"}:
        return starts("auth", "token") or (
            starts("auth", "status") and bool(flags & {"-t", "--show-token"}))
    if program == "security":
        if starts("find-generic-password") or starts("find-internet-password"):
            return any(re.fullmatch(r"-(?=[A-Za-z]*[wg])[A-Za-z]+", flag) for flag in flags)
        return starts("dump-keychain") and "-d" in flags
    if program == "aws":
        return (starts("sts", "get-session-token") or starts("sts", "assume-role")
                or starts("sts", "get-federation-token") or starts("ecr", "get-login-password")
                or starts("ecr-public", "get-login-password")
                or starts("configure", "export-credentials")
                or (starts("configure", "get") and len(words) > 2
                    and bool(re.search(r"secret|key|token", words[2], re.IGNORECASE)))
                or starts("secretsmanager", "get-secret-value")
                or ((starts("ssm", "get-parameter") or starts("ssm", "get-parameters"))
                    and "--with-decryption" in flags))
    if program == "gcloud":
        return (starts("auth", "print-access-token") or starts("auth", "print-identity-token")
                or starts("auth", "application-default", "print-access-token")
                or starts("secrets", "versions", "access"))
    if program == "az":
        return starts("account", "get-access-token") or starts("keyvault", "secret", "show")
    if program == "op":
        return starts("read") or (starts("item", "get") and "--reveal" in flags)
    if program == "vault":
        return (starts("kv", "get") or starts("read") or starts("token", "create")
                or starts("print", "token"))
    if program == "doppler":
        return starts("secrets", "get") or starts("secrets", "download")
    if program == "heroku":
        return starts("auth:token")
    if program == "npm":
        return starts("token", "create")
    if program == "firebase":
        return starts("login:ci")
    if program == "kubectl":
        output = re.search(r"(?:^|\s)(?:-o|--output)[ =]?(?:yaml|json|jsonpath|go-template)",
                           " ".join(args))
        return ((starts("get", "secret") or starts("get", "secrets")) and output is not None
                ) or starts("create", "token")
    if program in {"pass", "gopass"}:
        return starts("show") or (program == "gopass" and starts("cat"))
    if program in {"bw", "rbw"}:
        return starts("get")
    if program == "git":
        return starts("credential", "fill")
    return False


def _shell_script(program: str, args: list[str]) -> str | None:
    if program == "eval":
        return " ".join(args)
    for index, arg in enumerate(args):
        if arg == "-c" or re.fullmatch(r"-(?=[a-z]*c)[a-z]+", arg):
            return args[index + 1] if index + 1 < len(args) else None
        if not arg.startswith("-"):
            return None
    return None


def _nested(program: str, args: list[str]) -> list[str] | None:
    """The command ``xargs`` or ``find -exec`` runs."""
    if program == "xargs":
        rest = list(args)
        while rest and rest[0].startswith("-"):
            rest.pop(0)
        return rest or None
    for marker in ("-exec", "-execdir", "-x", "--exec", "-X", "--exec-batch"):
        if marker in args:
            rest = [arg for arg in args[args.index(marker) + 1:]
                    if arg not in {";", "+", "{}", "\\;"}]
            return rest or None
    return None


class Analyzer:
    def __init__(self, allow_files: tuple[str, ...] = (),
                 injected: frozenset[str] = frozenset()) -> None:
        self.allow_files, self.injected = allow_files, injected

    def secret(self, name: str) -> bool:
        return name in self.injected or bool(SECRET_VARIABLE.search(name))

    def command(self, source: str, visible: bool = True, depth: int = 0) -> Finding | None:
        if depth > MAX_DEPTH:
            return None
        tokens, substitutions = lex(source)
        for inner in substitutions:
            # A substitution's output lands on a command line or in a variable: ask for
            # `secret run` instead of letting the value travel through the shell.
            if finding := self.command(inner, True, depth + 1):
                return finding
        for pipeline in _pipelines(tokens):
            for position, stage in enumerate(pipeline):
                shown = visible and self.visible(pipeline, position)
                if finding := self.stage(stage, shown, depth):
                    return finding
        return None

    def visible(self, pipeline: list[Stage], position: int) -> bool:
        """Whether a stage's standard output can reach the transcript or a file."""
        stage = pipeline[position]
        if stage.outputs:
            # A file copy is what the next command prints. /dev/null shows nothing.
            return any(target.lower() not in {"/dev/null", "nul"} for target in stage.outputs)
        if position + 1 >= len(pipeline):
            return True
        argv = _unwrap([word.text for word in pipeline[position + 1].words])
        if not argv or _durumari(argv) is not None:
            return False
        program = _program(argv[0])
        if program not in PRINTERS and program not in SHELLS:
            return False
        if program in GREPS and any(GREP_QUIET.match(arg) for arg in argv[1:]):
            return False
        return self.visible(pipeline, position + 1)

    def stage(self, stage: Stage, visible: bool, depth: int) -> Finding | None:
        for target in stage.outputs:
            if _guard_config(target):
                return Finding("guard-config", CONFIG_NAME)
        argv = _unwrap([word.text for word in stage.words])
        durumari = _durumari(argv)
        if durumari is not None:
            return self.durumari(durumari, visible, depth)
        program = _program(argv[0]) if argv else ""
        for source in stage.inputs:
            if sensitive_path(source, self.allow_files) and (visible or program in FILE_READERS):
                return Finding("sensitive-file", PurePath(source).name)
        if not argv:
            return None
        args = argv[1:]
        if program in SHELLS or program == "eval":
            script = _shell_script(program, args)
            if script is not None:
                return self.command(script, visible, depth + 1)
        nested = _nested(program, args) if program in {"xargs", "find", "fd"} else None
        if nested:
            words = [Word(arg, variables_in(arg)) for arg in nested]
            if finding := self.stage(Stage(words), visible, depth + 1):
                return finding
            # find -name .env -exec cat {} \; reads the files find selects.
            selected = [arg for arg in args if sensitive_path(arg, self.allow_files)]
            if visible and selected and _program(nested[0]) in FILE_READERS:
                return Finding("sensitive-file", PurePath(selected[0]).name)
        if any(_guard_config(arg) for arg in args) and (
                program not in FILE_READERS | LISTED_FILE_COMMANDS
                or program in {"sed", "perl"} and any(arg.startswith("-i") for arg in args)):
            return Finding("guard-config", CONFIG_NAME)
        if not visible:
            return None
        return self.printed(stage, program, args)

    def printed(self, stage: Stage, program: str, args: list[str]) -> Finding | None:
        operands = [arg for arg in args if not arg.startswith("-")]
        if program == "env" or program == "printenv" and (
                not operands or any(self.secret(arg) for arg in operands)):
            return Finding("env-dump", program)
        if (program in {"export", "declare", "typeset"} and not operands) or (
                program == "set" and not args):
            return Finding("env-dump", program)
        if program in {"echo", "printf", "print"}:
            for word in stage.words:
                for name in word.variables:
                    if self.secret(name):
                        return Finding("secret-variable", name)
            return None
        if _issued(program, args):
            return Finding("issued-output", program)
        if program in FILE_READERS:
            if program in GREPS and any(GREP_QUIET.match(arg) for arg in args):
                return None
            if program in GREPS and operands and not any(
                    arg in {"-e", "-f", "--regexp", "--file"}
                    or arg.startswith(("--regexp=", "--file=")) for arg in args):
                # The first operand is the pattern, not a file.
                args = list(args)
                args.remove(operands[0])
            for arg in args:
                path = arg.split("=", 1)[1] if arg.startswith("--") and "=" in arg else arg
                if (path == arg and arg.startswith("-")) or not path:
                    continue
                if sensitive_path(path, self.allow_files):
                    return Finding("sensitive-file", PurePath(path).name)
        return None

    def durumari(self, args: list[str], visible: bool, depth: int) -> Finding | None:
        if args[:2] in (["secret", "run"], ["project-skills", "run"]) and "--" in args:
            # The approved target runs with values in its environment. It may use them,
            # not print them: check the child with the injected names marked secret.
            child = args[args.index("--") + 1:]
            analyzer = Analyzer(self.allow_files, self.injected | _injected(args))
            words = [Word(arg, variables_in(arg)) for arg in child]
            return analyzer.stage(Stage(words), visible, depth + 1)
        # secret put --from-cmd / --stdin and account --password-from-cmd capture the
        # value into the vault; every other durumari-mcp command prints no value.
        return None


def analyze_command(command: str, allow_files: Iterable[str] = ()) -> Finding | None:
    return Analyzer(tuple(allow_files)).command(command)


# ---------------------------------------------------------------------------- config


@dataclass(frozen=True)
class GuardConfig:
    enabled: bool = True
    source: str = "default"
    path: str | None = None
    error: str | None = None
    disabled_rules: tuple[str, ...] = ()
    allow_files: tuple[str, ...] = ()

    def status(self) -> dict[str, Any]:
        return {
            "secret_guard": "on" if self.enabled else "off",
            "source": self.source,
            "config": self.path,
            "config_error": self.error,
            "disabled_rules": list(self.disabled_rules),
            "allow_files": list(self.allow_files),
            "rules": list(RULES),
            "failure_mode": "fail_open",
        }


def find_config(start: Path) -> Path | None:
    """The nearest project setting, searched up to the repository root."""
    for directory in (start, *start.parents):
        candidate = directory / CONFIG_NAME
        if candidate.is_file():
            return candidate
        if (directory / ".git").exists():
            return None
    return None


def load_config(cwd: str | None, environ: Mapping[str, str]) -> GuardConfig:
    if environ.get(DISABLE_ENV, "").strip().lower() in {"0", "off", "false", "no"}:
        return GuardConfig(enabled=False, source="environment")
    try:
        path = find_config(Path(cwd).resolve() if cwd else Path.cwd())
    except (OSError, ValueError, RuntimeError):
        return GuardConfig()
    if path is None:
        return GuardConfig()
    try:
        if path.stat().st_size > 65536:
            raise ValueError("too_large")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or set(raw) - {"enabled", "disabled_rules",
                                                    "allow_files", "reason"}:
            raise ValueError("unknown_keys")
        enabled = raw.get("enabled", True)
        rules = raw.get("disabled_rules", [])
        files = raw.get("allow_files", [])
        if (not isinstance(enabled, bool) or not isinstance(rules, list)
                or not all(rule in RULES and rule != "guard-config" for rule in rules)
                or not isinstance(files, list)
                or not all(isinstance(item, str) and item for item in files)):
            raise ValueError("invalid_values")
    except (OSError, ValueError):
        # A broken switch never turns protection off.
        return GuardConfig(source="project", path=str(path),
                           error="invalid_secret_guard_config")
    return GuardConfig(enabled=enabled, source="project", path=str(path),
                       disabled_rules=tuple(rules), allow_files=tuple(files))


# ---------------------------------------------------------------------------- hook

FIXES = {
    "env-dump": (
        "환경변수 목록이나 비밀값 변수를 출력하면 값이 대화 기록에 남습니다. 등록된 이름은 "
        "`durumari-mcp secret list`로, 주입되는 이름은 "
        "`durumari-mcp secret run --verbose --env VAR=NAME -- <명령>`으로 확인하세요."
    ),
    "secret-variable": (
        "비밀값 변수를 echo·printf로 출력하지 마세요. 값이 필요한 명령은 "
        "`durumari-mcp secret run --env VAR=NAME -- sh -c '<\"$VAR\"를 쓰는 명령>'`으로 "
        "자식 명령 안에서만 쓰세요."
    ),
    "issued-output": (
        "발급·조회 명령을 pipe 없이 실행하면 값이 대화 기록에 남습니다. "
        "`durumari-mcp secret put NAME --from-cmd -- <발급 명령>`으로 저장하거나 "
        "`<발급 명령> | durumari-mcp secret put NAME --stdin`으로 넘기고, 쓸 때는 "
        "`durumari-mcp secret run --env VAR=NAME -- <명령>`을 쓰세요."
    ),
    "sensitive-file": (
        "이 파일의 값이 대화 기록에 남습니다. 이름 확인은 `durumari-mcp secret list`, "
        "값이 필요한 실행은 `.env.durumari` 템플릿과 `durumari-mcp secret run`·`secret env`를 "
        "쓰세요. 값이 없는 예시 파일이면 사람이 `.durumari/secret-guard.json`의 "
        "allow_files에 추가할 수 있습니다."
    ),
    "guard-config": (
        "비밀값 가드 설정(.durumari/secret-guard.json)은 Agent가 바꾸지 않습니다. "
        "오탐이면 사람에게 설정 변경을 요청하세요."
    ),
}


def deny(finding: Finding) -> dict[str, Any]:
    reason = (f"두루마리 비밀값 가드가 실행 전에 막았습니다(규칙 {finding.rule}: "
              f"{finding.subject}). " + FIXES[finding.rule])
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def passed_while_off(finding: Finding, config: GuardConfig) -> dict[str, Any]:
    where = DISABLE_ENV if config.source == "environment" else (config.path or CONFIG_NAME)
    return {"systemMessage": (
        f"두루마리 비밀값 가드가 꺼져 있어({where}) 규칙 {finding.rule}에 걸린 호출을 "
        "막지 않았습니다. 출력에 비밀값이 나올 수 있습니다."
    )}


def fail_open(reason: str) -> dict[str, Any]:
    return {"systemMessage": (
        f"두루마리 비밀값 가드가 이 도구 호출을 검사하지 못해 통과시켰습니다({reason})."
    )}


def _command_text(tool_input: Mapping[str, Any]) -> str | None:
    command = tool_input.get("command", tool_input.get("cmd"))
    if isinstance(command, list) and all(isinstance(item, str) for item in command):
        return shlex.join(command)
    return command if isinstance(command, str) else None


UPLOAD_TOOL = re.compile(r"(?:mcp__.+__)?durumari_file_(?:upload|write)")


def inspect(payload: Mapping[str, Any], config: GuardConfig) -> Finding | None:
    tool, tool_input = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(tool, str) or not isinstance(tool_input, Mapping):
        return None
    if tool in SHELL_TOOLS:
        command = _command_text(tool_input)
        return Analyzer(config.allow_files).command(command) if command else None
    if tool == "apply_patch":
        patch = " ".join(value for value in tool_input.values() if isinstance(value, str))
        return Finding("guard-config", CONFIG_NAME) if PATCHED_CONFIG.search(patch) else None
    path = tool_input.get("file_path", tool_input.get("notebook_path", tool_input.get("path")))
    if not isinstance(path, str):
        return None
    if UPLOAD_TOOL.fullmatch(tool):
        # The local MCP upload reads file_path and stores it in the space (#581): since
        # Wave 2D durumari_file_write action=upload, before it durumari_file_upload. The
        # runtime refuses these paths too; the guard only says so before the call.
        if sensitive_path(path, config.allow_files):
            return Finding("sensitive-file", PurePath(path).name)
        return None
    if tool in EDIT_TOOLS:
        return Finding("guard-config", CONFIG_NAME) if _guard_config(path) else None
    if tool == "Grep" and tool_input.get("output_mode") != "content":
        return None
    if tool in READ_TOOLS and sensitive_path(path, config.allow_files):
        return Finding("sensitive-file", PurePath(path).name)
    return None


def decide(payload: Mapping[str, Any], environ: Mapping[str, str]) -> dict[str, Any]:
    if payload.get("hook_event_name", "PreToolUse") != "PreToolUse":
        return {}
    cwd = payload.get("cwd")
    config = load_config(cwd if isinstance(cwd, str) else None, environ)
    finding = inspect(payload, config)
    if finding is None:
        return {}
    # The switch belongs to people: an Agent cannot turn the guard off for itself.
    if finding.rule != "guard-config" and (
            not config.enabled or finding.rule in config.disabled_rules):
        return passed_while_off(finding, config)
    return deny(finding)


def read_payload() -> dict[str, Any]:
    data = sys.stdin.buffer.read(MAX_PAYLOAD + 1)
    if len(data) > MAX_PAYLOAD:
        raise ValueError("hook_payload_too_large")
    value = json.loads(data.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("invalid_hook_payload")
    return value


def main(argv: list[str]) -> int:
    """``durumari-mcp secret-guard [--status [--workspace DIR]]``; always exits 0."""
    if argv[:1] == ["--status"]:
        workspace = argv[2] if argv[1:2] == ["--workspace"] and len(argv) > 2 else os.getcwd()
        config = load_config(workspace, os.environ)
        sys.stdout.write(json.dumps(config.status(), ensure_ascii=False) + "\n")
        return 0
    try:
        payload = read_payload()
    except Exception:
        output = fail_open("invalid_hook_payload")
    else:
        try:
            output = decide(payload, os.environ)
        except Exception:
            output = fail_open("secret_guard_error")
    sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
