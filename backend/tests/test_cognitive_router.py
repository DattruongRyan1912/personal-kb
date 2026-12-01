"""Comprehensive tests for CognitiveRouter (Nhóm 1 fixes):
- TC-1.1: Project-scoped ADR resolution (no cross-project ADR leakage)
- TC-1.2: Project-scoped architecture fallback (no cross-project fallback)
- TC-1.3: Chunk snippet formatting preserves formulas/tables up to 1200 chars and splits on newlines
- TC-1.4: Dynamic exemplar pattern inference for non-HRM/non-MCP domains
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from personal_kb.services.cognitive_router import CognitiveRouter, IntentType
from personal_kb.services.memory_ports import SpecDocument
from personal_kb.tools.base import ToolContext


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
async def test_tc_1_1_architecture_adrs_strictly_project_scoped():
    store = _MultiDocStore(
        {
            "ADR-001": SpecDocument(
                spec_id="ADR-001",
                title="ADR-001: Unified Vector Collection",
                project_id="Personal-KB",
                content="---\nid: ADR-001\nproject: Personal-KB\n---\nPersonal-KB vector store ADR.",
            ),
            "MYNOTCH-ADR-001": SpecDocument(
                spec_id="MYNOTCH-ADR-001",
                title="MYNOTCH-ADR-001: Clean-Room FeatureModule",
                project_id="MyNotch",
                content="---\nid: MYNOTCH-ADR-001\nproject: MyNotch\n---\nMyNotch modular FeatureModule ADR.",
            ),
            "HR-PROJECT": SpecDocument(
                spec_id="HR-PROJECT",
                title="HRM Project Overview",
                project_id="HRM-Core",
                content="---\nid: HR-PROJECT\nproject: HRM-Core\n---\nHRM-Core overview.",
            ),
        }
    )
    router = CognitiveRouter(ToolContext(retriever=_EmptyRetriever(), documents=store))
    bundle = await router.route_and_retrieve(
        "thiết kế kiến trúc MyNotch",
        project="MyNotch",
        intent_hint="arch",
    )

    assert bundle.intent == IntentType.ARCHITECTURE_DESIGN
    assert bundle.specs_referenced == ["MYNOTCH-ADR-001"]
    assert "MYNOTCH-ADR-001" in bundle.formatted_context
    assert "### ADR-001:" not in bundle.formatted_context
    assert "Unified Vector Collection" not in bundle.formatted_context
    assert "Personal-KB" not in bundle.formatted_context


@pytest.mark.asyncio
async def test_tc_1_2_architecture_fallback_never_leaks_across_projects():
    store = _MultiDocStore(
        {
            "ADR-001": SpecDocument(
                spec_id="ADR-001",
                title="ADR-001: Unified Vector Collection",
                project_id="Personal-KB",
                content="---\nid: ADR-001\nproject: Personal-KB\n---\nPersonal-KB ADR.",
            ),
            "MYNOTCH-01": SpecDocument(
                spec_id="MYNOTCH-01",
                title="MyNotch Overview",
                project_id="MyNotch",
                content="---\nid: MYNOTCH-01\nproject: MyNotch\n---\nMyNotch core architecture.",
            ),
            "HR-PROJECT": SpecDocument(
                spec_id="HR-PROJECT",
                title="HRM Project",
                project_id="HRM-Core",
                content="---\nid: HR-PROJECT\nproject: HRM-Core\n---\nHRM architecture.",
            ),
        }
    )
    router = CognitiveRouter(ToolContext(retriever=_EmptyRetriever(), documents=store))

    bundle_mynotch = await router.route_and_retrieve(
        "kiến trúc MyNotch",
        project="MyNotch",
        intent_hint="arch",
    )
    assert bundle_mynotch.specs_referenced == ["MYNOTCH-01"]
    assert "ADR-001" not in bundle_mynotch.formatted_context
    assert "HR-PROJECT" not in bundle_mynotch.formatted_context

    bundle_unknown = await router.route_and_retrieve(
        "kiến trúc UnknownProj",
        project="UnknownProj",
        intent_hint="arch",
    )
    assert bundle_unknown.specs_referenced == []
    assert "ADR-001" not in bundle_unknown.formatted_context
    assert "HR-PROJECT" not in bundle_unknown.formatted_context


@pytest.mark.asyncio
async def test_tc_1_3_code_triad_preserves_750_char_table_and_truncates_2500_char_on_newline():
    prefix = "Giới thiệu ngắn gọn về công thức tính lương tháng theo quy chuẩn doanh nghiệp.\n" * 4
    table_lines = [
        "| Bậc | Hệ số | Công thức |",
        "| --- | --- | --- |",
        "| 1 | 1.50 | Net = Gross - BHXH - TNCN_1 |",
        "| 2 | 2.00 | Net = Gross - BHXH - TNCN_2 |",
        "| 3 | 3.00 | FINAL_TABLE_ROW_END_MARKER |",
    ]
    chunk_750 = (prefix + "\n".join(table_lines)).ljust(750, " ")
    assert 700 <= len(chunk_750) <= 850

    mock_retriever = MagicMock()
    mock_retriever.search = AsyncMock(
        return_value=[
            MagicMock(
                spec_ids=["HR-M04"],
                headings=["Công thức"],
                text=chunk_750,
                source="vector",
                score=0.95,
            )
        ]
    )
    router = CognitiveRouter(ToolContext(retriever=mock_retriever, documents=_MultiDocStore({})))
    bundle = await router.route_and_retrieve(
        "implement công thức lương",
        project="HRM-Core",
        intent_hint="code",
    )

    assert "FINAL_TABLE_ROW_END_MARKER" in bundle.formatted_context
    assert "Net = Gross - BHXH - TNCN_2" in bundle.formatted_context

    # Long chunk (> 1200 chars): must truncate at newline boundary and include get_spec_content hint
    lines_long = [f"Line {i:03d}: Quy tắc xử lý bảng công và hệ số phụ cấp chi tiết." for i in range(60)]
    chunk_2500 = "\n".join(lines_long)
    assert len(chunk_2500) > 2500
    mock_retriever.search = AsyncMock(
        return_value=[
            MagicMock(
                spec_ids=["HR-M04"],
                headings=["Chi tiết"],
                text=chunk_2500,
                source="vector",
                score=0.95,
            )
        ]
    )
    bundle_long = await router.route_and_retrieve(
        "implement công thức lương",
        project="HRM-Core",
        intent_hint="code",
    )
    assert "get_spec_content" in bundle_long.formatted_context
    assert "Line 059:" not in bundle_long.formatted_context


@pytest.mark.asyncio
async def test_tc_1_4_dynamic_pattern_inference_for_non_hrm_domains():
    store = _MultiDocStore(
        {
            "MYNOTCH-EX-001": SpecDocument(
                spec_id="MYNOTCH-EX-001",
                title="MyNotch Polling Battery Exemplar",
                project_id="MyNotch",
                content=(
                    "---\nid: MYNOTCH-EX-001\nproject: MyNotch\nlanguage: swift\ntags: [swift, polling, battery]\n---\n"
                    "```swift\nstruct BatteryModule {}\n```"
                ),
            ),
            "MYNOTCH-EX-002": SpecDocument(
                spec_id="MYNOTCH-EX-002",
                title="MyNotch Equalizer Audio Exemplar",
                project_id="MyNotch",
                content=(
                    "---\nid: MYNOTCH-EX-002\nproject: MyNotch\nlanguage: swift\ntags: [swift, audio, equalizer]\n---\n"
                    "```swift\nstruct EqualizerModule {}\n```"
                ),
            ),
        }
    )
    router = CognitiveRouter(ToolContext(retriever=_EmptyRetriever(), documents=store))
    bundle = await router.route_and_retrieve(
        "viết code equalizer audio 10 band cho MyNotch",
        project="MyNotch",
        intent_hint="code",
    )

    assert bundle.exemplar_applied == "MYNOTCH-EX-002"
    assert "EqualizerModule" in bundle.formatted_context
    assert "BatteryModule" not in bundle.formatted_context


def _load_local_exemplars_and_adrs():
    from pathlib import Path

    from personal_kb.services.chunking import parse_frontmatter
    from personal_kb.services.projects import project_of

    kdir = Path(__file__).resolve().parents[2] / "knowledge"
    targets = [
        ("MYNOTCH-EX-001", kdir / "MYNOTCH-EX-001.md", "MyNotch", "swift"),
        ("MYNOTCH-ADR-001", kdir / "MYNOTCH-ADR-001.md", "MyNotch", None),
        ("AGY-EX-001", kdir / "AGY-Remote-Hub" / "AGY-EX-001.md", "AGY-Remote-Hub", "python"),
        ("AGY-ADR-001", kdir / "AGY-Remote-Hub" / "AGY-ADR-001.md", "AGY-Remote-Hub", None),
        ("CYBEROS-EX-001", kdir / "CYBEROS-EX-001.md", "CyberOS", "python"),
        ("CYBEROS-ADR-001", kdir / "CYBEROS-ADR-001.md", "CyberOS", None),
    ]
    if not all(path.is_file() for _, path, _, _ in targets):
        return None, targets
    docs: dict[str, SpecDocument] = {}
    for sid, path, _, _ in targets:
        text = path.read_text(encoding="utf-8")
        meta, _ = parse_frontmatter(text)
        docs[sid] = SpecDocument(
            spec_id=sid,
            title=str(meta.get("title") or sid),
            content=text,
            project_id=project_of(sid, meta, path),
        )
    return docs, targets


@pytest.mark.asyncio
async def test_tc_3_1_real_exemplars_and_adrs_resolve_by_project_when_present():
    from personal_kb.services.chunking import parse_frontmatter
    from personal_kb.services.reflective_memory import resolve_adr_docs, resolve_exemplar_doc

    docs, targets = _load_local_exemplars_and_adrs()
    if docs is None:
        pytest.skip("local-only exemplars/ADRs not present on disk")

    store = _MultiDocStore(docs)

    for sid, _, proj, lang in targets:
        if lang is not None:
            ex = await resolve_exemplar_doc(store, proj, pattern=sid.lower())
            assert ex is not None and ex.spec_id == sid
            ex_meta, _ = parse_frontmatter(ex.content)
            assert ex_meta.get("language") == lang
        else:
            adrs = await resolve_adr_docs(store, proj)
            assert [a.spec_id for a in adrs] == [sid]
