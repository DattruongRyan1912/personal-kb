#!/usr/bin/env python3
"""Stop hook for Claude Code and Antigravity (AGY): a turn that changed code in a mapped repo leaves a worklog entry.

A prompt rule alone was not enough: of the sessions that changed code since 2026-10-24, MyNotch logged 3 of 7 and
CyberOS 0 of 1. So when the last turn edited files or committed without calling log_progress, the hook holds the stop
once and asks the agent to log (and to propose any spec its change made wrong). If the agent stops again still without
logging, the hook writes a minimal entry itself through the worklog API. Claude marks the second stop with
stop_hook_active and is held with {"decision": "block"}. AGY counts the stops of a turn in executionNum (0 on the
first), is held with {"decision": "continue"} (its hooks.json Stop contract) and reads "{}" as "let it stop".

Stdlib only, runs on /usr/bin/python3 (3.9). Never fails the agent: any error lets the stop through.
Claude settings: {"hooks": {"Stop": [{"hooks": [{"type": "command", "command":
  "/usr/bin/python3 <repo>/scripts/worklog_guard.py", "timeout": 10}]}]}}
AGY plugin hooks.json: {"kb-brief": {"Stop": [{"type": "command", "command": "...same...", "timeout": 10}]}}
"""

from __future__ import annotations  # /usr/bin/python3 is 3.9: annotations stay strings

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import project_brief as pb  # noqa: E402  (shared: project map, transcript parsing, git)

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
AGY_EDIT_TOOLS = {"edit_file", "write_file"}
AGY_NORMAL_STOP = {"", "NO_TOOL_CALL"}  # cancelled, failed or out of budget: not the time to ask for anything
SUMMARY_MAX = 1900
POST_TIMEOUT = 3.0

_RCA_TEXT_RE = re.compile(
    r"\b(rca|root[\s_-]?cause|nguyên nhân gốc|nguyên nhân cốt lõi|cạm bẫy|gotcha|post[\s_-]?mortem|"
    r"designated requirement|ad[\s_-]?hoc signing|code[\s_-]?sign(?:ature)?|cdhash|tccutil|"
    r"sigkill|deadlock|race condition|desync|hỏng chữ ký|mất quyền tcc)\b",
    re.IGNORECASE,
)
_RCA_CMD_RE = re.compile(
    r"\b(codesign\s+-[dv]|spctl\s+--assess|tccutil\b|security\s+find-identity)",
    re.IGNORECASE,
)
_RCA_PROMPT_CUE_RE = re.compile(
    r"\b(lỗi|bug|fail\w*|crash\w*|tại\s+sao|vì\s+sao|nguyên\s+nhân|rca|root[\s_-]?cause|"
    r"sự\s+cố|hỏng|mất\s+quyền|deadlock|desync|treo|kẹt|khắc\s+phục|debug|kiểm\s+tra\s+lỗi)\b",
    re.IGNORECASE,
)
_GOTCHA_FILENAME_RE = re.compile(r"\b[A-Z0-9_-]*GOTCHAS?\.md\b", re.IGNORECASE)
INGEST_STAMP_PATH = Path("/tmp/pkb-last-ingest.stamp")
INGEST_ATTEMPT_STAMP_PATH = Path("/tmp/pkb-ingest-attempt.stamp")
INGEST_COOLDOWN_SEC = 60.0


class Turn:
    def __init__(self) -> None:
        self.prompt = ""
        self.started_at = ""
        self.files: list[str] = []
        self.committed = False
        self.logged = False
        self.reply = ""
        self.gotcha_logged = False
        self.gotcha_proposed = False
        self.rca_command = False

    @property
    def changed(self) -> bool:
        return bool(self.files) or self.committed

    @property
    def is_rca(self) -> bool:
        if self.rca_command:
            return True
        clean_prompt = _GOTCHA_FILENAME_RE.sub("", self.prompt)
        clean_reply = _GOTCHA_FILENAME_RE.sub("", self.reply)
        if self.changed:
            return bool(_RCA_TEXT_RE.search(clean_prompt) or _RCA_TEXT_RE.search(clean_reply))
        return bool(
            (_RCA_TEXT_RE.search(clean_prompt) or _RCA_PROMPT_CUE_RE.search(clean_prompt))
            and (_RCA_TEXT_RE.search(clean_prompt) or _RCA_TEXT_RE.search(clean_reply))
        )

    @property
    def gotcha_captured(self) -> bool:
        return bool(
            self.gotcha_logged
            or self.gotcha_proposed
            or any("gotcha" in f.lower() for f in self.files)
        )


def _prompt_text(obj: dict) -> str:
    """The text of a prompt the person typed; '' for tool results, reminders-only and command noise."""
    if obj.get("type") != "user" or obj.get("isSidechain") or obj.get("isMeta"):
        return ""
    text = pb._REMINDER.sub("", pb._claude_text(obj.get("message"))).strip()
    return "" if not text or pb._is_noise_user(obj, text) else text


def last_turn(transcript: Path) -> Turn:
    """What the Claude agent did since the last prompt the person typed."""
    turn = Turn()
    with open(transcript, encoding="utf-8", errors="replace") as lines:
        for raw in lines:
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            prompt = _prompt_text(obj)
            if prompt:
                turn = Turn()
                turn.prompt, turn.started_at = prompt, str(obj.get("timestamp") or "")
                continue
            if obj.get("type") != "assistant" or obj.get("isSidechain"):
                continue
            content = (obj.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text", "").strip():
                    turn.reply = block["text"].strip()
                if block.get("type") != "tool_use":
                    continue
                name, args = str(block.get("name", "")), block.get("input") or {}
                if name in EDIT_TOOLS and args.get("file_path"):
                    fpath = str(args.get("file_path") or args.get("notebook_path"))
                    turn.files.append(fpath)
                    if "gotcha" in fpath.lower():
                        turn.gotcha_proposed = True
                elif name == "Bash":
                    cmd = str(args.get("command", ""))
                    if "git commit" in cmd:
                        turn.committed = True
                    if _RCA_CMD_RE.search(cmd):
                        turn.rca_command = True
                elif name.endswith("log_progress"):
                    turn.logged = True
                    if str(args.get("kind") or "").strip().lower() == "gotcha":
                        turn.gotcha_logged = True
                elif name.endswith("propose_knowledge_update"):
                    turn.gotcha_proposed = True
    return turn


def _agy_dict(value: object) -> dict:
    """AGY may pass Arguments as dict, or as a JSON string (possibly escaped)."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, str):
                nested = json.loads(parsed)
                if isinstance(nested, dict):
                    return nested
        except Exception:
            return {}
    return {}


def _agy_arg(value: object) -> str:
    """AGY stores each tool argument JSON-encoded: '"personal-kb"' is personal-kb."""
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except ValueError:
            return value
        return decoded if isinstance(decoded, str) else value
    return "" if value is None else str(value)


def agy_turn(transcript: Path) -> Turn:
    """What the AGY agent did since the last prompt the person typed: USER_EXPLICIT input, not the SYSTEM_SDK brief
    or the hook's SYSTEM_MESSAGE."""
    turn = Turn()
    with open(transcript, encoding="utf-8", errors="replace") as lines:
        for raw in lines:
            try:
                step = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(step, dict):
                continue
            if step.get("type") == "USER_INPUT" and step.get("source") == "USER_EXPLICIT":
                turn = Turn()
                text = str(step.get("content") or "")
                turn.prompt = text.replace("<USER_REQUEST>", "").replace("</USER_REQUEST>", "").strip()
                turn.started_at = str(step.get("created_at") or "")
                continue
            if step.get("source") != "MODEL" or step.get("type") != "PLANNER_RESPONSE":
                continue
            if str(step.get("content") or "").strip():
                turn.reply = str(step["content"]).strip()
            for call in step.get("tool_calls") or []:
                name, args = str(call.get("name", "")), call.get("args") or {}
                if name in AGY_EDIT_TOOLS and args.get("Path"):
                    fpath = _agy_arg(args["Path"])
                    turn.files.append(fpath)
                    if "gotcha" in fpath.lower():
                        turn.gotcha_proposed = True
                elif name == "run_command":
                    cmd = _agy_arg(args.get("CommandLine"))
                    if "git commit" in cmd:
                        turn.committed = True
                    if _RCA_CMD_RE.search(cmd):
                        turn.rca_command = True
                elif name == "call_mcp_tool":
                    tool_name = _agy_arg(args.get("ToolName"))
                    if tool_name.endswith("log_progress"):
                        turn.logged = True
                        mcp_args = _agy_dict(args.get("Arguments"))
                        if str(mcp_args.get("kind") or "").strip().lower() == "gotcha":
                            turn.gotcha_logged = True
                    elif tool_name.endswith("propose_knowledge_update"):
                        turn.gotcha_proposed = True
    return turn


def _gotcha_filename(project: str) -> str:
    p = project.strip().upper()
    if "PERSONAL" in p or "PKB" in p:
        return "knowledge/PKB-GOTCHAS.md"
    if "HR" in p or "HRM" in p:
        return "knowledge/HRM-Core/HR-GOTCHAS.md"
    if "AGY" in p:
        return "knowledge/AGY-REMOTE-HUB-GOTCHAS.md"
    return f"knowledge/{p}-GOTCHAS.md"


def _reason(project: str, runtime: str = "claude", rca: bool = False, changed: bool = True) -> str:
    how = (
        '`call_mcp_tool` với ServerName "personal-kb", ToolName "log_progress"'
        if runtime == "agy"
        else "MCP personal-kb `log_progress`"
    )
    if rca and changed:
        lead = (
            f"Lượt này đã điều tra lỗi / nguyên nhân gốc rễ (RCA) và sửa code trong {project} nhưng chưa nạp cạm bẫy vào kho tri thức. "
            "Trước khi kết thúc:"
        )
    elif rca:
        lead = (
            f"Lượt này đã phát hiện cạm bẫy kỹ thuật / nguyên nhân gốc rễ (RCA) trong {project} nhưng chưa lưu trữ. "
            "Trước khi kết thúc:"
        )
    else:
        lead = f"Lượt này đã sửa code trong {project} nhưng chưa ghi worklog. Trước khi kết thúc:"

    if rca:
        gotcha_file = _gotcha_filename(project)
        step1 = (
            f'1. Gọi {how} với project="{project}", kind="gotcha", summary: nguyên nhân gốc rễ (RCA) và cạm bẫy kỹ thuật, '
            "next_steps: việc tiếp theo."
        )
        step2 = (
            f"2. Nạp cạm bẫy vào `{gotcha_file}` bằng cách cập nhật trực tiếp "
            f"`{gotcha_file}` hoặc qua `propose_knowledge_update` (hệ thống tự động áp dụng)."
        )
    else:
        step1 = (
            f'1. Gọi {how} với project="{project}", kind "progress" (hoặc "handoff" nếu '
            "dừng phiên), summary: đã làm gì và vì sao, next_steps: việc còn dở."
        )
        step2 = (
            f"2. Nếu thay đổi làm một spec của {project} trong Personal-KB không còn đúng, hãy cập nhật trực tiếp "
            f"`knowledge/` hoặc qua `propose_knowledge_update` (tự động áp dụng vào tài liệu, không cần chờ duyệt)."
        )

    return (
        f"{lead}\n"
        f"{step1}\n"
        f"{step2}\n"
        "Nếu MCP không dùng được, nói rõ một câu rồi kết thúc: hook sẽ tự ghi một mục tối thiểu."
    )


def _git(repo: Path, *args: str) -> str:
    try:
        return pb._run_git(repo, *args)
    except Exception:  # noqa: BLE001 - not a repo, git missing or slow: the entry is written without it
        return ""


def _changed_since(repo: Path, started_at: str) -> list[str]:
    """Files git sees as changed (tracked or new) and written after the turn began: catches edits made with shell
    commands, which never show as Edit/Write tool calls."""
    start = pb._parse_dt(started_at)
    if start is None:
        return []
    since = start.timestamp()
    changed = []
    for line in _git(repo, "status", "--porcelain", "--untracked-files=all").splitlines():
        name = line[3:].split(" -> ")[-1].strip().strip('"')
        path = repo / name
        try:
            if name and path.is_file() and path.stat().st_mtime >= since:
                changed.append(str(path))
        except OSError:
            continue
    return changed


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _fallback(project: pb.Project, turn: Turn, session_id: str, runtime: str = "claude") -> dict:
    names = []
    for f in turn.files:
        path = Path(f)
        rel = str(path.relative_to(project.repo)) if path.is_absolute() and project.repo in path.parents else path.name
        if rel not in names:
            names.append(rel)
    commits = []
    if turn.started_at:
        log = _git(project.repo, "log", f"--since={turn.started_at}", "--format=%s", "-n", "5")
        commits = [line for line in log.splitlines() if line.strip()]
    lead_tag = "[tự động RCA/Gotcha]" if turn.is_rca else "[tự động]"
    parts = [f"{lead_tag} Phiên kết thúc mà agent không ghi worklog.", f"Yêu cầu: {_short(turn.prompt, 200)}"]
    if names:
        parts.append(f"Đã sửa: {', '.join(names[:8])}{f' (+{len(names) - 8})' if len(names) > 8 else ''}")
    if commits:
        parts.append(f"Commit: {'; '.join(_short(c, 80) for c in commits)}")
    if turn.reply:
        parts.append(f"Kết: {_short(turn.reply, 300)}")
    branch = _git(project.repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    return {
        "project": project.name,
        "kind": "gotcha" if turn.is_rca else "progress",
        "summary": _short(" | ".join(parts), SUMMARY_MAX),
        "next_steps": "",
        "agent": f"{runtime} (hook)",
        "session_id": session_id,
        "branch": branch,
    }


def decide(hook: dict, config: Path, post: Callable[[dict], object] | None) -> dict | None:
    """The Stop hook's verdict: Claude {"decision": "block", ...} / AGY {"decision": "continue", ...} to hold the
    stop, None to let it through."""
    runtime = "agy" if "transcriptPath" in hook else "claude"
    if runtime == "agy":
        if str(hook.get("terminationReason") or "") not in AGY_NORMAL_STOP:
            return None
        cwd, transcript = (hook.get("workspacePaths") or ["."])[0], hook.get("transcriptPath")
        asked, session_id = int(hook.get("executionNum") or 0) > 0, str(hook.get("conversationId") or "")
    else:
        cwd, transcript = hook.get("cwd") or ".", hook.get("transcript_path")
        asked, session_id = bool(hook.get("stop_hook_active")), str(hook.get("session_id") or "")
    try:
        project = pb.resolve_project(Path(cwd), pb.load_projects(config))
        if project is None or not transcript:
            return None
        turn = (agy_turn if runtime == "agy" else last_turn)(Path(transcript))
    except (OSError, KeyError, ValueError, TypeError):
        return None

    turn.files += [f for f in _changed_since(project.repo, turn.started_at) if f not in turn.files]
    needs_worklog = turn.changed and not turn.logged
    needs_gotcha = turn.is_rca and not turn.gotcha_captured
    if not needs_worklog and not needs_gotcha:
        return None
    if not asked:
        return {
            "decision": "continue" if runtime == "agy" else "block",
            "reason": _reason(project.name, runtime, rca=needs_gotcha, changed=needs_worklog),
        }
    if post is not None and not turn.logged:  # asked once already: write the entry rather than hold the agent again
        post(_fallback(project, turn, session_id, runtime))
    return None


HOOK_LOG_PATH = Path.home() / ".cache" / "personal-kb" / "worklog_guard.log"


def _log_hook_warning(message: str) -> None:
    try:
        HOOK_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(HOOK_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {message}\n")
    except OSError:
        pass


def _sql_literal(value: object) -> str:
    return "'" + str(value or "").replace("'", "''") + "'"


def _insert_worklog_postgres(entry: dict, *, timeout: float = 2.0) -> bool:
    """Direct fallback insert into kb-postgres when kb-backend HTTP (:8000) is offline (NC-PKB-025/038)."""
    sql = (
        "INSERT INTO worklog_entries (project, kind, summary, next_steps, agent, session_id, branch) VALUES ("
        f"{_sql_literal(entry.get('project'))}, "
        f"{_sql_literal(entry.get('kind') or 'progress')}, "
        f"{_sql_literal(entry.get('summary'))}, "
        f"{_sql_literal(entry.get('next_steps'))}, "
        f"{_sql_literal(entry.get('agent'))}, "
        f"{_sql_literal(entry.get('session_id'))}, "
        f"{_sql_literal(entry.get('branch'))}"
        ");"
    )
    try:
        proc = subprocess.Popen(
            ["docker", "exec", "kb-postgres", "psql", "-U", "kb_user", "-d", "knowledge_db", "-v", "ON_ERROR_STOP=1", "-c", sql],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            _, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.communicate()
            _log_hook_warning("kb-postgres fallback timed out")
            return False
        if proc.returncode == 0:
            return True
        _log_hook_warning(f"kb-postgres fallback failed (rc={proc.returncode}): {err.strip()[:200]}")
        return False
    except OSError as exc:
        _log_hook_warning(f"kb-postgres fallback error: {exc}")
        return False


def post_worklog(entry: dict, *, base_url: str, allow_pg_fallback: bool = True) -> bool:
    request = urllib.request.Request(
        base_url.rstrip("/") + "/api/v1/agent/worklog",
        data=json.dumps(entry).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(request, timeout=POST_TIMEOUT).read()
        return True
    except OSError as exc:
        if allow_pg_fallback and _insert_worklog_postgres(entry):
            _log_hook_warning(
                f"HTTP worklog API unreachable ({base_url}: {exc}); saved via kb-postgres fallback for {entry.get('project')}"
            )
            return True
        _log_hook_warning(
            f"Worklog write failed on both HTTP ({base_url}: {exc}) and kb-postgres for {entry.get('project')}"
        )
        return False


def _maybe_trigger_background_ingest(
    knowledge_dir: Path = pb.DEFAULT_KNOWLEDGE,
    stamp_path: Path = INGEST_STAMP_PATH,
    attempt_stamp_path: Path = INGEST_ATTEMPT_STAMP_PATH,
    cooldown_sec: float = INGEST_COOLDOWN_SEC,
    *,
    force_in_test: bool = False,
) -> bool:
    """Trigger scripts/ingest.sh in background when any knowledge/*.md (incl. gitignored) is newer than stamp."""
    if (not force_in_test and "PYTEST_CURRENT_TEST" in os.environ) or os.environ.get("KB_AUTO_INGEST", "1") == "0":
        return False
    if not knowledge_dir.is_dir():
        return False
    ingest_script = knowledge_dir.parent / "scripts" / "ingest.sh"
    if not ingest_script.is_file():
        return False
    max_mtime = 0.0
    for md in knowledge_dir.rglob("*.md"):
        if "proposals" in md.parts or "templates" in md.parts or md.name.startswith("."):
            continue
        try:
            mt = md.stat().st_mtime
            if mt > max_mtime:
                max_mtime = mt
        except OSError:
            continue
    if max_mtime <= 0.0:
        return False
    try:
        stamp_mtime = stamp_path.stat().st_mtime if stamp_path.is_file() else 0.0
    except OSError:
        stamp_mtime = 0.0
    if max_mtime <= stamp_mtime + 2.0:
        return False
    now_ts = time.time()
    try:
        if attempt_stamp_path.is_file() and (now_ts - attempt_stamp_path.stat().st_mtime) < cooldown_sec:
            return False
    except OSError:
        pass
    try:
        HOOK_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        log_fh = open(str(HOOK_LOG_PATH.parent / "auto_ingest.log"), "a", encoding="utf-8")
        try:
            subprocess.Popen(
                ["/bin/bash", str(ingest_script)],
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        finally:
            log_fh.close()
        try:
            attempt_stamp_path.write_text(str(now_ts), encoding="utf-8")
        except OSError:
            pass
        return True
    except OSError as exc:
        _log_hook_warning(f"auto-ingest trigger failed: {exc}")
        return False


def main() -> None:
    try:
        hook = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return
    base_url = os.environ.get("KB_API_URL", pb.DEFAULT_BASE_URL)
    verdict = decide(hook, pb.DEFAULT_PROJECTS, post=lambda entry: post_worklog(entry, base_url=base_url))
    if verdict is None:
        _maybe_trigger_background_ingest()
    if verdict:
        print(json.dumps(verdict, ensure_ascii=False))  # noqa: T201 - the hook answers on stdout
    elif "transcriptPath" in hook:
        print("{}")  # noqa: T201 - AGY reads a JSON object: an empty one lets the agent stop


if __name__ == "__main__":
    main()
