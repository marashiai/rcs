#!/usr/bin/env python3
"""Hold rota's agents to the human's TL;DR rule in the messages they send them.

PreToolUse on Bash: a `rota say`, `rota reply` or `rota ask` whose text breaks the rule is
denied, with the reason, so the agent rewrites it and sends it again. The options and
steps of `rota ask` do not count. A longer message is let through when the human's latest
words (or, for `rota reply <id>`, their message <id>) contain "elaborate".
The same rule, in words, is in ~/.rota/rules.md and ~/.rota/CLAUDE.md.
"""
import json
import re
import shlex
import sys

MAX_WORDS = 110
ASK_VALUE_FLAGS = {"--subject", "--option", "--recommend", "--step", "--importance", "--about"}
SEPARATORS = re.compile(r"^[;&|<>()]+$")

# A note in a prompt or inbox message, at the start of a line (quoted journal lines start with ">").
NOTE = re.compile(
    r"^- \d{4}-\d\d-\d\d(?: \d\d:\d\d)? from the human(?P<kind>, message (?P<id>[\w-]+)| in the team chat)?: "
    r"(?P<text>.*?)(?=^- |\n\n|\Z)",
    re.M | re.S,
)


def messages(command):
    """Each (subcommand, text, reply_id) that the command sends through rota."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        tokens = None
    if tokens is None:
        m = re.search(r"\brota\s+(say|reply|ask)\b(.*)", command, re.S)
        return [(m.group(1), m.group(2), None)] if m else []

    found = []
    for i, token in enumerate(tokens):
        if not (token == "rota" or token.endswith("/rota")) or i + 1 >= len(tokens):
            continue
        sub = tokens[i + 1]
        if sub not in ("say", "reply", "ask"):
            continue
        args = []
        for t in tokens[i + 2:]:
            if SEPARATORS.match(t):
                break
            args.append(t)
        text, reply_id, skip = [], None, False
        for t in args:
            if skip:
                skip = False
                continue
            flag = t.split("=", 1)[0]
            if sub == "ask" and flag in ASK_VALUE_FLAGS:
                skip = "=" not in t
                continue
            if sub == "say" and t == "--end":
                continue
            if sub == "reply" and reply_id is None:
                reply_id = t
                continue
            text.append(t)
        found.append((sub, " ".join(text), reply_id))
    return found


def clean(text):
    text = text.replace("\\n", "\n")
    text = re.sub(r"^\$\(cat <<-?['\"]?(\w+)['\"]?\n(.*)\n\1\s*\)$", r"\2", text, flags=re.S)
    return re.sub(r"```.*?```", " ", text, flags=re.S)


def problems(text):
    prose = clean(text)
    found = []
    words = len(prose.split())
    if words > MAX_WORDS:
        found.append(f"{words} words")
    if "**" in prose:
        found.append("bold")
    if re.search(r"^\s*#{1,6} ", prose, re.M):
        found.append("headers")
    if re.search(r"^\s*\|.*\|\s*$", prose, re.M):
        found.append("a table")
    return found


def human_words(transcript_path):
    """The human's messages to this agent in order, as (message id or None, text)."""
    said = []
    listens = set()
    try:
        lines = open(transcript_path, encoding="utf-8", errors="replace")
    except (OSError, TypeError):
        return said
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") not in ("user", "assistant"):
            continue
        content = (entry.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "tool_use" and block.get("name") == "Bash":
                if re.match(r"\s*rota listen\b", (block.get("input") or {}).get("command", "")):
                    listens.add(block.get("id"))
            elif kind == "tool_result" and block.get("tool_use_id") in listens:
                result = block.get("content")
                if isinstance(result, list):
                    result = " ".join(b.get("text", "") for b in result if isinstance(b, dict))
                if isinstance(result, str) and result.startswith("the human: "):
                    said.append((None, result[len("the human: "):]))
            elif kind == "text" and entry.get("type") == "user":
                for m in NOTE.finditer(block.get("text") or ""):
                    said.append((m.group("id"), m.group("text")))
    return said


def elaborate_asked(transcript_path, reply_id):
    said = human_words(transcript_path)
    if reply_id:
        for message_id, text in reversed(said):
            if message_id == reply_id:
                return "elaborat" in text.lower()
    return bool(said) and "elaborat" in said[-1][1].lower()


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command") or ""
    if not re.search(r"\brota\s+(say|reply|ask)\b", command):
        return
    for sub, text, reply_id in messages(command):
        found = problems(text)
        if not found or elaborate_asked(data.get("transcript_path"), reply_id):
            continue
        extra = " Its options and steps do not count." if sub == "ask" else ""
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                f"Not sent: this rota {sub} message breaks the human's TL;DR rule ({', '.join(found)}). "
                "Rewrite it as one to three plain, connected sentences, about 80 words at most, "
                "plus at most one question with your recommendation, with no bold, headers or tables."
                f"{extra} Put any detail in an issue, a pull request or your reports folder and link it. "
                "Then send it again. A longer message is allowed only when the human's message "
                "you answer contains the word \"elaborate\"."
            ),
        }}))
        return


if __name__ == "__main__":
    main()
