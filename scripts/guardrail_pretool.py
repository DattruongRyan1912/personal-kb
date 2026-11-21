#!/usr/bin/env python3
"""Lightweight PreToolUse hook for Claude Code (Edit|Write|MultiEdit).

Programmatically pushes Top-3 file/module-matched Negative Constraints into
`additionalContext` ONCE per (session, project) when editing source code files,
while auto-exempting Tier-0 non-code files (.md, .env, .txt, .json, .css, etc.).

Stdlib only, Python 3.9 compatible, <15ms runtime, strictly fail-open ({} on any error).
"""

import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import project_brief as pb  # noqa: E402

TIER0_EXTENSIONS = frozenset({
    ".md", ".markdown", ".txt", ".rst", ".env", ".example",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".lock",
    ".css", ".scss", ".less", ".svg", ".png", ".jpg", ".jpeg", ".webp",
})
CODE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
TOKEN_RE = re.compile(r"[0-9a-zA-Z]{3,}")
CACHE_DIR = Path(tempfile.gettempdir()) / "pkb-pretool-guard"


def _is_tier0_file(path: Path) -> bool:
    name = path.name.lower()
    if name == ".env" or name.startswith(".env."):
        return True
    return path.suffix.lower() in TIER0_EXTENSIONS


def _marker_path(session_id: str, project_name: str) -> Path:
    key = hashlib.sha256(f"{session_id}:{project_name}".encode("utf-8")).hexdigest()[:16]
    return CACHE_DIR / f"seen-{key}.flag"


def _already_injected(session_id: str, project_name: str, *, cache_dir: Optional[Path] = None) -> bool:
    if not session_id:
        return False
    base = cache_dir or CACHE_DIR
    key = hashlib.sha256(f"{session_id}:{project_name}".encode("utf-8")).hexdigest()[:16]
    return (base / f"seen-{key}.flag").is_file()


def _mark_injected(session_id: str, project_name: str, *, cache_dir: Optional[Path] = None) -> None:
    if not session_id:
        return
    base = cache_dir or CACHE_DIR
    try:
        base.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(f"{session_id}:{project_name}".encode("utf-8")).hexdigest()[:16]
        (base / f"seen-{key}.flag").write_text("1", encoding="utf-8")
    except OSError:
        pass


def build_pretool_context(
    payload: dict,
    *,
    projects_path: Path = pb.DEFAULT_PROJECTS,
    knowledge_dir: Path = pb.DEFAULT_KNOWLEDGE,
    cache_dir: Optional[Path] = None,
) -> dict:
    tool_name = str(payload.get("tool_name") or "")
    if tool_name and tool_name not in CODE_TOOLS:
        return {}
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return {}
    raw_path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path") or "").strip()
    if not raw_path:
        return {}

    target = Path(raw_path).expanduser()
    if _is_tier0_file(target):
        return {}

    try:
        projects = pb.load_projects(projects_path)
    except (OSError, ValueError):
        return {}

    cwd_str = str(payload.get("cwd") or "")
    project = pb.resolve_project(target.parent if not target.is_dir() else target, projects)
    if project is None and cwd_str:
        project = pb.resolve_project(Path(cwd_str), projects)
    if project is None:
        return {}

    session_id = str(payload.get("session_id") or "")
    if _already_injected(session_id, project.name, cache_dir=cache_dir):
        return {}

    # Derive topic hints from target file stem and parent folders
    path_tokens = " ".join(TOKEN_RE.findall(f"{target.parent.name} {target.stem}"))
    section = pb.guardrails_section(
        project,
        knowledge_dir=knowledge_dir,
        user_prompt=path_tokens,
        max_items=3,
    )
    if not section:
        return {}

    _mark_injected(session_id, project.name, cache_dir=cache_dir)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": (
                f"[Personal-KB Auto-Guardrail — {project.name} / {target.name}]\n"
                f"{section}"
            ),
        }
    }


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw or "{}")
        if not isinstance(payload, dict):
            print("{}")
            return 0
        out = build_pretool_context(payload)
        print(json.dumps(out, ensure_ascii=False))
    except Exception:
        print("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
