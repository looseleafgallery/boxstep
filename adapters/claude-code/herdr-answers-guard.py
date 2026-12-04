#!/usr/bin/env python3
"""Claude Code PreToolUse hook: keeps Claude sessions from writing herdr-inbox answer drafts.

The herdr inbox pane writes answers/<id>.json under ~/.cache/herdr-inbox (or
$XDG_CACHE_HOME/herdr-inbox), and under each named source folder in it, such
as ~/.cache/herdr-inbox/personal/answers. A draft there is meant to be the
operator's own answer, so no Claude session may create, change, move in or
delete anything under any answers/ folder.

Allowed:
- Bash commands that only read, such as cat, ls, jq, grep or find without
  -delete or -exec.
- mv of named files sitting directly in answers/ into answers/applied/ or
  answers/failed/ of the same answers/. One or more sources, literal paths,
  no globs.
- mkdir of answers/applied or answers/failed.

Refused, with exit 2 and a reason on stderr:
- Write, Edit, MultiEdit and NotebookEdit on any path under answers/.
- Bash commands that redirect into answers/, or run anything other than a
  reader with an argument under answers/, or run anything other than a reader
  while cd'd into answers/.

Not stopped: a script file that writes there when run without naming the path,
a path built at run time, such as from base64 or string joins split across
words, and any process that does not go through a Claude Code tool call.
The check is a guard against mistakes and casual forgery, not a sandbox.
"""
import json
import os
import re
import shlex
import sys

TOOLS_WITH_PATH = {
    "Write": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
}
# Commands that cannot write a file except through a shell redirect.
READERS = {
    "cat", "ls", "head", "tail", "jq", "grep", "egrep", "fgrep", "rg", "wc",
    "stat", "file", "less", "more", "test", "[", "readlink", "realpath",
    "basename", "dirname", "diff", "cmp", "shasum", "sha256sum", "md5",
    "md5sum", "echo", "printf", "true", "false", "pwd", "date", "cut", "tr",
    "cd", "pushd", "popd", ":",
}
FIND_WRITES = {
    "-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0",
    "-fprintf", "-fls",
}
INTERPRETERS = re.compile(
    r"^(sh|bash|zsh|fish|dash|ksh|eval|exec|env|sudo|xargs|nohup|time|command|"
    r"python[0-9.]*|perl|ruby|node|deno|bun|osascript|awk|gawk|sed)$"
)
SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "|&", ";;"}
MV_FLAGS = set("fnvi")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# "answers" as a name of its own, such as /answers/ or 'answers', but not inside a longer name
# such as herdr-answers-guard.py.
ANSWERS_WORD = re.compile(r"(?<![\w.-])answers(?![\w.-])")


def cache_dir(env):
    base = env.get("XDG_CACHE_HOME") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".cache")
    return os.path.join(base, "herdr-inbox")


def fold(path):
    # macOS volumes are case-insensitive by default, so compare case-folded.
    return os.path.realpath(path).casefold()


class Guard:
    def __init__(self, env):
        self.env = env
        self.home = env.get("HOME") or os.path.expanduser("~")
        self.inbox = fold(cache_dir(env))

    def expand(self, word):
        for name in ("HOME", "XDG_CACHE_HOME"):
            value = self.env.get(name)
            if value:
                word = word.replace("${%s}" % name, value).replace("$" + name, value)
        if word == "~" or word.startswith("~/"):
            word = self.home + word[1:]
        return word

    def resolve(self, word, cwd):
        word = self.expand(word)
        if not os.path.isabs(word):
            word = os.path.join(cwd or "/", word)
        return fold(word)

    def answers_of(self, folded):
        """The answers/ folder a path is at or under: the default source's, or a named source's. Else None."""
        if not folded.startswith(self.inbox + "/"):
            return None
        parts = folded[len(self.inbox) + 1:].split("/")
        if parts[0] == "answers":
            return self.inbox + "/answers"
        if len(parts) > 1 and parts[1] == "answers":
            return "%s/%s/answers" % (self.inbox, parts[0])
        return None

    def under(self, folded):
        return self.answers_of(folded) is not None

    def parked(self, folded):
        """True for an answers/applied or answers/failed folder itself."""
        answers = self.answers_of(folded)
        return answers is not None and folded in (answers + "/applied", answers + "/failed")

    def touches(self, word, cwd):
        """True when a word names a path at or under an answers/ folder, or plainly mentions one."""
        flat = re.sub(r"/(\./)+", "/", re.sub(r"/{2,}", "/", word)).casefold()
        if re.search(r"herdr-inbox/([^/\s]+/)?answers", flat):
            return True
        for piece in {word} | set(re.split(r"[=:]", word)):
            if piece and not re.search(r"[`$]", self.expand(piece)) and self.under(self.resolve(piece, cwd)):
                return True
        return False

    # File tools -----------------------------------------------------------

    def check_path(self, path, cwd):
        if path and self.under(self.resolve(path, cwd)):
            return "refused: %s is under the herdr-inbox answers folder, which only the inbox pane writes" % path
        return None

    # Bash -----------------------------------------------------------------

    def check_bash(self, command, cwd):
        lower = command.casefold()
        if "herdr-inbox" not in lower and not (cwd and self.under(fold(cwd))):
            return None
        try:
            lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            tokens = list(lexer)
        except ValueError:
            return "refused: cannot parse a command that mentions herdr-inbox"
        segment = []
        for tok in tokens + [";"]:
            if tok in SEPARATORS:
                if segment:
                    reason, cwd = self.check_segment(segment, cwd)
                    if reason:
                        return reason
                segment = []
            else:
                segment.append(tok)
        return None

    def check_segment(self, words, cwd):
        """Returns (reason or None, cwd after the segment)."""
        args, redirects = [], []
        i = 0
        while i < len(words):
            w = words[i]
            if re.fullmatch(r"[0-9]*(>|>>|>\||>&|&>|&>>|<>)", w):
                target = words[i + 1] if i + 1 < len(words) else ""
                redirects.append(target)
                i += 2
                continue
            if re.fullmatch(r"[0-9]*(<|<<|<<<)", w):
                i += 2
                continue
            args.append(w)
            i += 1
        while args and ASSIGNMENT.match(args[0]):
            args.pop(0)
        for target in redirects:
            if re.fullmatch(r"&?[0-9-]", target):
                continue
            relative = not os.path.isabs(self.expand(target))
            if self.touches(target, cwd) or (relative and cwd and self.under(fold(cwd))):
                return "refused: a redirect writes into the herdr-inbox answers folder", cwd
            if re.search(r"[`$]", self.expand(target)) or (relative and cwd_unknown(cwd)):
                return (
                    "refused: can't resolve where the redirect to %s writes, in a command that mentions "
                    "herdr-inbox; use a literal path" % target
                ), cwd
        if not args:
            return None, cwd
        name = os.path.basename(args[0])
        rest = args[1:]

        if name in ("cd", "pushd"):
            target = rest[-1] if rest else self.home
            if re.search(r"[`$]", self.expand(target)) or target == "-":
                return None, None
            return None, self.resolve(target, cwd)

        in_answers = bool(cwd) and self.under(fold(cwd))
        if name in READERS:
            return None, cwd
        if name == "find" and not FIND_WRITES.intersection(rest):
            return None, cwd
        if name == "mv" and self.allowed_mv(rest, cwd):
            return None, cwd
        if name == "mkdir" and self.allowed_mkdir(rest, cwd):
            return None, cwd
        if in_answers or cwd_unknown(cwd):
            return "refused: %s may write while the working folder is unknown or inside herdr-inbox answers" % name, cwd
        if any(self.touches(a, cwd) for a in args):
            return "refused: %s names a path under the herdr-inbox answers folder; only reads and moves to applied/ or failed/ are allowed" % name, cwd
        if INTERPRETERS.match(name) and any(ANSWERS_WORD.search(a.casefold()) for a in rest):
            return "refused: %s runs code that mentions herdr-inbox answers" % name, cwd
        return None, cwd

    def literal(self, word):
        return not re.search(r"[`$*?\[\]{}]", self.expand(word))

    def allowed_mv(self, rest, cwd):
        operands = []
        for i, a in enumerate(rest):
            if a == "--":
                operands.extend(rest[i + 1:])
                break
            if a.startswith("-"):
                if not (len(a) > 1 and set(a[1:]) <= MV_FLAGS):
                    return False
                continue
            operands.append(a)
        if len(operands) < 2 or not all(self.literal(o) for o in operands):
            return False
        dest = self.resolve(operands[-1], cwd)
        if self.parked(dest):
            folder = dest
        elif self.parked(os.path.dirname(dest)) and len(operands) == 2:
            folder = os.path.dirname(dest)
        else:
            return False
        answers = os.path.dirname(folder)
        for src in operands[:-1]:
            s = self.resolve(src, cwd)
            if os.path.dirname(s) != answers or self.parked(s):
                return False
        return True

    def allowed_mkdir(self, rest, cwd):
        operands = [a for a in rest if a not in ("-p", "-v", "-pv", "-vp")]
        if len(operands) != len(rest) - sum(a.startswith("-") for a in rest):
            return False
        return bool(operands) and all(
            self.literal(o) and self.parked(self.resolve(o, cwd)) for o in operands
        )


def cwd_unknown(cwd):
    return cwd is None


def decide(payload, env):
    guard = Guard(env)
    tool = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    cwd = payload.get("cwd") or env.get("PWD") or os.getcwd()
    if tool in TOOLS_WITH_PATH:
        return guard.check_path(tool_input.get(TOOLS_WITH_PATH[tool]) or "", cwd)
    if tool == "Bash":
        return guard.check_bash(tool_input.get("command") or "", cwd)
    return None


def main():
    raw = sys.stdin.read()
    try:
        reason = decide(json.loads(raw), os.environ)
    except Exception as exc:  # fail closed only when the call could concern the inbox
        if "herdr-inbox" in raw.casefold():
            reason = "refused: answers guard failed (%s) on a call that mentions herdr-inbox" % type(exc).__name__
        else:
            return 0
    if reason:
        sys.stderr.write(reason + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
