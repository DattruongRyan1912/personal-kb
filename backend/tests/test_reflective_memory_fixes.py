"""Regression test suite for comprehensive fixes (Gói 1 + Gói 2):
- NC-PKB-038: memory_tools recent-first fallback, 1-line index, multi-doc AGY-Remote-Hub resolution,
  word-level Vietnamese/English topic scoring
- CognitiveRouter dynamic gotcha resolution, full BẮT BUỘC lines, and no cross-language Python exemplar fallback
- project_brief.py: zero-turn Guardrails Index push + kb_health_line offline warning
- worklog_guard.py: kb-postgres fallback when HTTP :8000 is down + accurate gotcha filenames
- guardrail_pretool.py: Claude PreToolUse source-file injection & Tier-0 exemption
"""

import ast
import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from personal_kb.mcp.server import create_mcp_server, setup_mcp_context
from personal_kb.services.cognitive_router import CognitiveRouter, IntentType
from personal_kb.services.memory_ports import SpecDocument
from personal_kb.tools.base import ToolContext

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str, rel: str):
    path = REPO_ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ----------------------------------------------------------------- Gói 1: memory_tools & cognitive_router


class _MultiDocStore:
    def __init__(self, docs: dict[str, SpecDocument]):
        self._docs = docs

    async def get(self, spec_id: str):
        return self._docs.get(spec_id)

    async def all(self):
        return list(self._docs.values())


class _EmptyRetriever:
    async def search(self, query: str, as_of=None, project_id=None):
        return []


@pytest.mark.asyncio
async def test_recall_guardrails_returns_newest_three_plus_index_when_topic_empty():
    """Bug fix: empty topic must NOT return oldest [:3] hiding NC-PKB-020..038."""
    items = []
    for i in range(1, 12):
        items.append(
            f"- **[FORBIDDEN] [NC-PKB-{i:03d}] [Rule number {i}]:**\n"
            f"  - **CẤM** vi phạm số {i}.\n"
            f"  - **BẮT BUỘC** tuân thủ số {i}.\n"
        )
    store = _MultiDocStore(
        {
            "PKB-GOTCHAS": SpecDocument(
                spec_id="PKB-GOTCHAS",
                title="PKB Gotchas",
                content="---\nid: PKB-GOTCHAS\nproject: Personal-KB\n---\n## Rules\n" + "\n".join(items),
            )
        }
    )
    setup_mcp_context(ToolContext(retriever=_EmptyRetriever(), documents=store))
    server = create_mcp_server()

    res = await server.call_tool("recall_guardrails", {"project": "Personal-KB"})
    assert not res.is_error
    text = res.content[0].text

    # Top-3 detailed items MUST be the newest (011, 010, 009)
    assert "[1] - **[FORBIDDEN] [NC-PKB-011]" in text
    assert "[2] - **[FORBIDDEN] [NC-PKB-010]" in text
    assert "[3] - **[FORBIDDEN] [NC-PKB-009]" in text
    # Older items MUST remain visible in the 1-line index (not invisible!)
    assert "DANH MỤC GUARDRAILS KHÁC" in text
    assert "NC-PKB-001" in text
    assert "NC-PKB-005" in text


@pytest.mark.asyncio
async def test_recall_guardrails_resolves_agy_remote_hub_both_docs_and_word_scoring():
    """Bug fix: AGY-Remote-Hub must resolve AGY-REMOTE-HUB-GOTCHAS AND AGY-GOTCHAS + word-level topic scoring."""
    store = _MultiDocStore(
        {
            "AGY-REMOTE-HUB-GOTCHAS": SpecDocument(
                spec_id="AGY-REMOTE-HUB-GOTCHAS",
                title="AGY Hub Gotchas",
                content=(
                    "---\nid: AGY-REMOTE-HUB-GOTCHAS\nproject: AGY-Remote-Hub\n---\n"
                    "### [GOTCHA-AGY-024] Lệch Pha Ownership & Mobile Keyboard 235px\n"
                    "- **Cách xử lý**: Dùng box-sizing border-box cho bàn phím ảo mobile.\n"
                ),
            ),
            "AGY-GOTCHAS": SpecDocument(
                spec_id="AGY-GOTCHAS",
                title="AGY Security Gotchas",
                content=(
                    "---\nid: AGY-GOTCHAS\nproject: AGY-Remote-Hub\n---\n"
                    "- **[FORBIDDEN] [NC-SEC-001] [Cấm Bỏ Sót Socket Auto-Kill]:**\n"
                    "  - **BẮT BUỘC** đặt Connection: close khi trả về 403.\n"
                ),
            ),
        }
    )
    setup_mcp_context(ToolContext(retriever=_EmptyRetriever(), documents=store))
    server = create_mcp_server()

    res = await server.call_tool(
        "recall_guardrails",
        {"project": "AGY-Remote-Hub", "topic": "lỗi bàn phím mobile 235px"},
    )
    assert not res.is_error
    text = res.content[0].text
    assert "AGY-REMOTE-HUB-GOTCHAS" in text
    assert "GOTCHA-AGY-024" in text
    assert "NC-SEC-001" in text


@pytest.mark.asyncio
async def test_cognitive_router_uses_real_project_guardrails_and_never_forces_python_exemplar():
    """Bug fix: Swift/TS projects must NOT receive PKB-GOTCHAS or Python PKB-EX-001."""
    mock_retriever = MagicMock()
    mock_retriever.search = AsyncMock(return_value=[])
    store = _MultiDocStore(
        {
            "PKB-GOTCHAS": SpecDocument(
                spec_id="PKB-GOTCHAS",
                title="PKB",
                content="- **[FORBIDDEN] [NC-PKB-001] PKB only**\n  - **BẮT BUỘC** rule pkb.",
            ),
            "PKB-EX-001": SpecDocument(
                spec_id="PKB-EX-001",
                title="Python MCP",
                content="---\nproject: Personal-KB\nlanguage: python\n---\n```python\ndef pkb_only(): pass\n```",
            ),
            "MYNOTCH-GOTCHAS": SpecDocument(
                spec_id="MYNOTCH-GOTCHAS",
                title="MyNotch",
                content=(
                    "---\nid: MYNOTCH-GOTCHAS\nproject: MyNotch\n---\n"
                    "- **[FORBIDDEN] [NC-MYN-024] [Apple Development Signing Invariant]:**\n"
                    "  - **CẤM** dùng ad-hoc signing `-` làm mất quyền TCC.\n"
                    "  - **BẮT BUỘC** chạy `bash Tools/deploy-release.sh` với Team ID B394MAY4QN.\n"
                ),
            ),
        }
    )
    router = CognitiveRouter(ToolContext(retriever=mock_retriever, documents=store))
    bundle = await router.route_and_retrieve(
        "implement release signing build script for MyNotch",
        project="MyNotch",
        intent_hint="code",
    )

    assert bundle.intent == IntentType.CODE_IMPLEMENTATION
    assert "NC-MYN-024" in bundle.formatted_context
    assert "deploy-release.sh" in bundle.formatted_context  # BẮT BUỘC body preserved, not header-only!
    assert "NC-PKB-001" not in bundle.formatted_context
    assert bundle.exemplar_applied is None
    assert "PKB-EX-001" not in bundle.formatted_context
    assert "def pkb_only" not in bundle.formatted_context


# ----------------------------------------------------------------- Gói 2: project_brief, worklog_guard, pretool


def test_project_brief_pushes_guardrails_index_and_offline_health_warning(tmp_path):
    pb = _load_script("pb_fix_test", "scripts/project_brief.py")
    repo = tmp_path / "Personal-KB"
    repo.mkdir()
    cfg = tmp_path / "projects.json"
    cfg.write_text(json.dumps({"Personal-KB": {"repo": str(repo), "git_author": "a@b.c"}}))

    kb_dir = tmp_path / "knowledge"
    kb_dir.mkdir()
    (kb_dir / "PKB-GOTCHAS.md").write_text(
        "---\nid: PKB-GOTCHAS\nproject: Personal-KB\n---\n"
        "- **[FORBIDDEN] [NC-PKB-001] [Old Rule]:**\n"
        "- **[FORBIDDEN] [NC-PKB-037] [Passive Logger Anti-Pattern]:**\n"
        "- **[FORBIDDEN] [NC-PKB-038] [Memory Tools Truncation Bug]:**\n",
        encoding="utf-8",
    )

    # Closed port simulates stopped kb-backend
    srv = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    dead_url = f"http://127.0.0.1:{srv.server_address[1]}"
    srv.server_close()

    brief = pb.build_brief(
        repo,
        runtime="agy",
        projects_path=cfg,
        base_url=dead_url,
        user_prompt="sửa lỗi truncation trong memory tools",
        knowledge_dir=kb_dir,
    )
    assert "KB Health: kb-backend offline" in brief
    assert "Guardrails hoạt động" in brief
    assert "NC-PKB-038" in brief
    assert "NC-PKB-037" in brief
    assert len(brief) <= pb.BRIEF_MAX


def test_worklog_guard_falls_back_to_postgres_when_http_offline(monkeypatch, tmp_path):
    wg = _load_script("wg_fix_test", "scripts/worklog_guard.py")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    dead_url = f"http://127.0.0.1:{srv.server_address[1]}"
    srv.server_close()

    inserted = []
    monkeypatch.setattr(wg, "HOOK_LOG_PATH", tmp_path / "hook.log")
    monkeypatch.setattr(wg, "_insert_worklog_postgres", lambda entry, **kw: inserted.append(entry) or True)

    ok = wg.post_worklog({"project": "Personal-KB", "summary": "saved offline"}, base_url=dead_url)
    assert ok is True
    assert len(inserted) == 1
    assert inserted[0]["project"] == "Personal-KB"
    assert (tmp_path / "hook.log").is_file()
    assert "kb-postgres fallback" in (tmp_path / "hook.log").read_text(encoding="utf-8")


def test_worklog_guard_reason_uses_real_gotcha_filename():
    wg = _load_script("wg_fix_test2", "scripts/worklog_guard.py")
    reason = wg._reason("Personal-KB", runtime="agy", rca=True, changed=False)
    assert "knowledge/PKB-GOTCHAS.md" in reason
    assert "PERSONAL-KB-GOTCHAS.md" not in reason


def test_guardrail_pretool_injects_once_for_code_and_skips_tier0_files(tmp_path):
    gp = _load_script("gp_fix_test", "scripts/guardrail_pretool.py")
    repo = tmp_path / "MyNotch"
    repo.mkdir()
    cfg = tmp_path / "projects.json"
    cfg.write_text(json.dumps({"MyNotch": {"repo": str(repo), "git_author": "a@b.c"}}))
    kb_dir = tmp_path / "knowledge"
    kb_dir.mkdir()
    (kb_dir / "MYNOTCH-GOTCHAS.md").write_text(
        "---\nid: MYNOTCH-GOTCHAS\nproject: MyNotch\n---\n"
        "- **[FORBIDDEN] [NC-MYN-024] [Signing Invariant]:**\n",
        encoding="utf-8",
    )
    cache_dir = tmp_path / "cache"

    # 1. Tier-0 markdown edit -> skipped
    res_md = gp.build_pretool_context(
        {"tool_name": "Edit", "session_id": "s1", "tool_input": {"file_path": str(repo / "README.md")}},
        projects_path=cfg,
        knowledge_dir=kb_dir,
        cache_dir=cache_dir,
    )
    assert res_md == {}

    # 2. Source code edit -> injects Top-3 guardrails
    res_swift = gp.build_pretool_context(
        {"tool_name": "Edit", "session_id": "s1", "tool_input": {"file_path": str(repo / "Signing.swift")}},
        projects_path=cfg,
        knowledge_dir=kb_dir,
        cache_dir=cache_dir,
    )
    ctx = res_swift["hookSpecificOutput"]["additionalContext"]
    assert "NC-MYN-024" in ctx
    assert "MyNotch" in ctx

    # 3. Second edit in same session -> already injected, silent {}
    res_again = gp.build_pretool_context(
        {"tool_name": "Edit", "session_id": "s1", "tool_input": {"file_path": str(repo / "Other.swift")}},
        projects_path=cfg,
        knowledge_dir=kb_dir,
        cache_dir=cache_dir,
    )
    assert res_again == {}


def test_guardrail_pretool_parses_as_python39():
    src = (REPO_ROOT / "scripts/guardrail_pretool.py").read_text(encoding="utf-8")
    ast.parse(src, feature_version=(3, 9))


@pytest.mark.asyncio
async def test_h2_gotcha_headings_parsed_and_duplicate_codes_deduplicated(tmp_path):
    """NC-PKB-039: verify `## GOTCHA-*` parsing, header enrichment, and duplicate collapsing."""
    content = (
        "---\nid: AGY-REMOTE-HUB-GOTCHAS\nproject: AGY-Remote-Hub\n---\n"
        "## 1. General Notes\n\n"
        "### [GOTCHA-AGY-011] Mermaid SVG 16x16 trong container display none\n"
        "- **Cách xử lý**: Render khi visible.\n\n"
        "### [GOTCHA-AGY-011] Lỗi Mất Đồng Bộ Điều Hướng Mobile Drawer\n"
        "- **Cách xử lý**: Sync drawer state.\n\n"
        "### [GOTCHA-AGY-046] Trùng step_index trong Transcript & keepPreviousData\n"
        "- **Bối cảnh**: Đè chữ.\n\n"
        "### [GOTCHA-AGY-046] Lỗi Đè Chữ Do Trùng step_index & keepPreviousData\n"
        "- **Bối cảnh**: Bản tóm tắt lặp lại.\n\n"
        "## GOTCHA-AGY-047\n"
        "- **Ngày ghi nhận:** 2026-11-22\n"
        "- **Bối cảnh:** Khởi động đồng thời nhiều phiên agy CLI gây race rename json.tmp.\n\n"
        "## GOTCHA-AGY-048\n"
        "- **Ngày ghi nhận:** 2026-11-22\n"
        "- **Bối cảnh:** Reload Multi-Slot validator chặn dynamic slot >= 3.\n"
    )
    store = _MultiDocStore({"AGY-REMOTE-HUB-GOTCHAS": SpecDocument("AGY-REMOTE-HUB-GOTCHAS", "AGY", content)})
    setup_mcp_context(ToolContext(retriever=_EmptyRetriever(), documents=store))
    server = create_mcp_server()

    res = await server.call_tool("recall_guardrails", {"project": "AGY-Remote-Hub"})
    assert not res.is_error
    text = res.content[0].text
    assert "GOTCHA-AGY-048" in text
    assert "GOTCHA-AGY-047" in text
    assert text.count("GOTCHA-AGY-046") == 1
    assert "Mermaid SVG" in text
    assert "Mobile Drawer" in text  # distinct topics sharing 011 must both survive
    assert "Khởi động đồng thời" in text  # enriched from body snippet

    # Verify project_brief.py sees ## GOTCHA-AGY-047/048 and deduplicates 046
    pb = _load_script("pb_nc039_test", "scripts/project_brief.py")
    repo = tmp_path / "agy"
    repo.mkdir()
    kb_dir = tmp_path / "knowledge"
    kb_dir.mkdir()
    (kb_dir / "AGY-REMOTE-HUB-GOTCHAS.md").write_text(content, encoding="utf-8")
    sec = pb.guardrails_section(pb.Project("AGY-Remote-Hub", repo, ""), knowledge_dir=kb_dir, max_items=5)
    assert "GOTCHA-AGY-048: Reload Multi-Slot" in sec
    assert "GOTCHA-AGY-047: Khởi động đồng thời" in sec
    assert sec.count("GOTCHA-AGY-046") == 1

