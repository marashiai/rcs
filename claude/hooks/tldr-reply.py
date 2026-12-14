#!/usr/bin/env python3
"""Keep Claude's chat replies to a TL;DR unless the user writes "elaborate".

UserPromptSubmit: puts the rule next to each message the user sends.
Stop: if the reply breaks it, asks once for a rewrite.
Only interactive sessions: rota's headless agents (CLAUDE_CODE_SESSION_ATTENDED=0) are left alone.
"""
import json
import os
import re
import sys

STATE = os.path.expanduser("~/.claude/hooks/state")
MAX_WORDS = 110

RULE = (
    "Ground rule for this reply: a TL;DR. One to three plain, connected sentences, "
    "about 80 words at most, plus at most one question with your recommendation. "
    "No bold, no headers, no tables, no lists of findings. This holds for broad asks too, "
    "such as 'list all', 'check everything', 'why' or 'explain': give the conclusion and "
    "offer the detail in a few words. Long, structured text goes into files, issues or PRs, "
    "never into the chat reply."
)
ELABORATE = (
    "The user wrote 'elaborate': a longer answer is allowed, on the point they asked about only, "
    "in plain connected prose. Go back to a TL;DR on the next reply."
)


def flag_path(session):
    return os.path.join(STATE, re.sub(r"[^A-Za-z0-9_-]", "", session or "none") + ".elaborate")


def last_reply(data):
    text = data.get("last_assistant_message")
    if isinstance(text, str) and text.strip():
        return text
    path = data.get("transcript_path")
    if not path or not os.path.exists(path):
        return ""
    parts = []
    for line in open(path, encoding="utf-8", errors="replace"):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") == "assistant" and isinstance(content, list):
            texts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
            if any(c.get("type") == "tool_use" for c in content if isinstance(c, dict)):
                parts = []
            parts += texts
        elif entry.get("type") == "user" and not entry.get("isMeta"):
            if isinstance(content, str) or any(
                isinstance(c, dict) and c.get("type") == "text" for c in content or []
            ):
                parts = []
    return "\n".join(parts)


def problems(text):
    prose = re.sub(r"```.*?```", " ", text, flags=re.S)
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


def main():
    if os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") != "1":
        return
    data = json.load(sys.stdin)
    if (data.get("cwd") or "").startswith(os.path.expanduser("~/.rota")):
        return
    event = data.get("hook_event_name")
    flag = flag_path(data.get("session_id"))

    if event == "UserPromptSubmit":
        os.makedirs(STATE, exist_ok=True)
        elaborate = "elaborat" in (data.get("prompt") or "").lower()
        if elaborate:
            open(flag, "w").close()
        elif os.path.exists(flag):
            os.remove(flag)
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": ELABORATE if elaborate else RULE,
        }}))
        return

    if event == "Stop":
        if data.get("stop_hook_active") or os.path.exists(flag):
            return
        found = problems(last_reply(data))
        if found:
            print(json.dumps({
                "decision": "block",
                "reason": (
                    f"Your last reply breaks the user's TL;DR rule ({', '.join(found)}). "
                    "Send it again as a TL;DR: one to three plain sentences, about 80 words at most, "
                    "plus at most one question with your recommendation, with no bold, headers or tables. "
                    "Don't apologise or mention this check."
                ),
            }))


if __name__ == "__main__":
    main()
