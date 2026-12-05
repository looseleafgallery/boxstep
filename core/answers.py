"""The form an operator's answer to a numbered item takes in what they type.

  go 3            no 3            go 1, 4 and 6       Go 3.
  3: use the second option        drop #3: no longer needed        discuss #3: say it again
  go 3@2          3@2: b          the same, for version 2 of #3 and no other

Only a line that is wholly in answer form counts, so prose that happens to hold a verb and a
number ("don't go 3 yet", "no go 3", "go 3?") answers nothing. This grammar is part of boxstep's
contract (core/CARD.md): whoever tells a session how to read its operator uses the same one.

Standard library only.
"""
import re

VERB = r"(?:go|no|drop|discuss)"
NUM = r"#?\d+(?:@\d+)?"  # `3`, `#3`, or `3@2`: thread 3 as its version 2 put it
GO_LIST = r"%s\s+%s(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)%s)*" % (VERB, NUM, NUM)
# The part of a line before any `3: text` answer: empty, or go lists joined by , or ; and nothing else.
HEAD = re.compile(r"(?i)^\s*(?:%s(?:\s*[,;]\s*(?:and\s+)?%s)*\s*[.!]?)?\s*$" % (GO_LIST, GO_LIST))
# `3: text`, `drop #3: reason` or `discuss #3: text`, at the line's start or after a , or ;. Its text
# runs to the next one.
TEXT_START = re.compile(r"(?i)(?:^|[,;])\s*(?:and\s+)?(?:(%s)\s+)?#?(\d+)(?:@(\d+))?\s*:" % VERB)


def line_answers(line):
    """[(number, verb, text, version)] when the whole line is in answer form, else []. verb is
    go, no, drop, discuss or answer; text is what follows `n:`, empty for a bare go or no;
    version is the number after `@`, or None when the answer names none."""
    starts = list(TEXT_START.finditer(line))
    head = line[:starts[0].start()] if starts else line
    if not HEAD.match(head) or not (head.strip() or starts):
        return []
    found = []
    for m in re.finditer(r"(?i)\b(%s)\s+(%s(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+)%s)*)" % (VERB, NUM, NUM), head):
        for n, version in re.findall(r"(\d+)(?:@(\d+))?", m.group(2)):
            found.append((n, m.group(1).lower(), "", int(version) if version else None))
    for i, m in enumerate(starts):
        verb = (m.group(1) or "").lower()
        end = starts[i + 1].start() if i + 1 < len(starts) else len(line)
        found.append((m.group(2), verb if verb in ("drop", "discuss") else "answer", line[m.end():end].strip(),
                      int(m.group(3)) if m.group(3) else None))
    return found


PROSE = re.compile(r"(?i)\b(go|no|drop)\s+#?(\d+)(?:@(\d+))?\b")


def in_prose(text, numbers=None):
    """[(number, verb, version)] for numbers a line names after go, no or drop without being in
    answer form, each once, with the verb the line used and the version it named, if any. Such a line answers nothing; this is for
    telling whoever typed it. A number answered properly on another line is left out."""
    lines = (text or "").splitlines()
    done = {n for line in lines for n, _, _, _ in line_answers(line)}
    seen, out = set(done), []
    for line in lines:
        if line_answers(line):
            continue
        for m in PROSE.finditer(line):
            n, verb = m.group(2), m.group(1).lower()
            if (numbers is None or n in numbers) and n not in seen:
                seen.add(n)
                out.append((n, verb, int(m.group(3)) if m.group(3) else None))
    return out


def answered(text, numbers=None):
    """[(number, verb, text, line, version)] for the numbers the operator's words answer, each
    once, in the order typed. `numbers` limits it to those; `line` is the line it was on, as
    typed; `version` is the version the answer names, or None."""
    seen, out = set(), []
    for line in (text or "").splitlines():
        for n, verb, said, version in line_answers(line):
            if (numbers is None or n in numbers) and n not in seen:
                seen.add(n)
                out.append((n, verb, said, line.strip(), version))
    return out
