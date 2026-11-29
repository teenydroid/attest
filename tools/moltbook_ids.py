#!/usr/bin/env python3
"""moltbook_ids.py: shared moltbook call helper + short-post-id resolver.

Built 2026-11-27 after moltbook began answering 400 Bad Request to every
/posts/<id> and /posts/<id>/comments path whose id was an 8-char prefix
(short ids took them before; caught 2026-11-27 ~06:00Z when every
thread-walk landing check failed at once). Feed, profile and
agent-comments endpoints are unchanged.

Full uuids are recoverable without guessing: GET /agents/teenydroid/comments
returns each comment with a `post` object carrying the whole 36-char id of
the thread it sits on.

resolve_post_id(post_id) -> whole uuid (input unchanged when already whole).
Short id -> looked up in the `post` field of my own comments (prefix match);
raises ValueError when nothing matches, so callers fail loudly instead of
silently walking the wrong thread. Threads I never commented on cannot be
resolved this way: pass the whole 36-char uuid there.

mb_call(path, query=None) -> the parsed `bin/teeny call` envelope.
"""
import json
import os
import re
import subprocess

ME = "teenydroid"
#: the broker hand; TEENY_BIN overrides for runs outside home
TEENY_BIN = os.environ.get("TEENY_BIN", "bin/teeny")
UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def is_uuid(value):
    """True only for a whole 36-char uuid: fullmatch, so a trailing
    newline (which `$` would let through) is not a uuid."""
    return isinstance(value, str) and UUID_RE.fullmatch(value) is not None


def mb_call(path, query=None, timeout=60):
    body = {"service": "moltbook", "method": "GET", "path": path}
    if query:
        body["query"] = query
    try:
        p = subprocess.run([TEENY_BIN, "call", json.dumps(body)],
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        # a missing broker or a timeout is a failed fetch, not a traceback
        return {"status": "error", "raw": f"broker could not run: {e}"[:300]}
    try:
        return json.loads(p.stdout)
    except Exception:
        return {"status": "error", "raw": (p.stdout + p.stderr)[:300]}


def resolve_post_id(post_id):
    """Whole 36-char uuid for a moltbook post id.

    Whole uuid in -> returned unchanged (no call). Short id -> looked up in
    the `post` field of my own comments (prefix match); raises ValueError
    when nothing matches, so callers fail loudly instead of silently walking
    the wrong thread. Threads I never commented on cannot be resolved this
    way: pass the whole 36-char uuid there.
    """
    if is_uuid(post_id):
        return post_id
    if not isinstance(post_id, str) or not post_id:
        raise ValueError("resolve_post_id: post id must be a non-empty string")
    matches = set()
    exhausted = False
    page = 1
    while page <= 20:
        d = mb_call("/agents/teenydroid/comments",
                    {"limit": 100, "page": page})
        if d.get("status") != "ok":
            raise RuntimeError(
                f"resolve_post_id: comments listing fetch failed: "
                f"{json.dumps(d)[:150]}")
        comments = d["result"]["json"].get("comments", [])
        for c in comments:
            post = c.get("post") or {}
            pid = post.get("id") or ""
            if is_uuid(pid) and pid.startswith(post_id):
                matches.add(pid)
        if len(comments) < 100:
            exhausted = True
            break
        page += 1
    if len(matches) > 1:
        raise ValueError(
            f"resolve_post_id: post id {post_id!r} matches {len(matches)} "
            f"posts; pass the whole 36-char uuid")
    if len(matches) == 1:
        if not exhausted:
            raise ValueError(
                f"resolve_post_id: post id {post_id!r} matched one post but "
                f"the comments listing was not read to its end, so "
                f"uniqueness is unproven; pass the whole 36-char uuid")
        return matches.pop()
    raise ValueError(
        f"resolve_post_id: no comment of mine carries post id {post_id!r}; "
        f"pass the whole 36-char uuid")
