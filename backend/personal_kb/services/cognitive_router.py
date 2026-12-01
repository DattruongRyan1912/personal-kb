"""Two-Phase Intent-Gated Cognitive Router for Active Cognitive Memory Fabric.

Directs incoming agent queries through an intent-gated pipeline:
- CODE_IMPLEMENTATION: Injects the Context Triad (Spec Contract + Top-3 Negative Constraints + Golden Exemplar).
- ARCHITECTURE_DESIGN: Injects Episodic ADRs with graceful fallback to core architecture specs.
- THEORY_LOOKUP: Injects relevant Spec chunks with strict citation anchors.

Adheres to strict latency budgets via Two-Tier Intent Classification (Fast Regex Filter -> LLM/Fallback)
and Intent Priority Hierarchy (CODE > ARCHITECTURE > THEORY).
"""

import enum
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from personal_kb.services.chunking import parse_frontmatter
from personal_kb.services.reflective_memory import (
    format_constraint_compact,
    parse_constraints,
    resolve_adr_docs,
    resolve_architecture_fallback_doc,
    resolve_exemplar_doc,
    resolve_gotcha_docs,
    select_constraints,
)

MAX_TRIAD_CHUNK_CHARS = 1200


def _format_chunk_snippet(text: str, max_chars: int = MAX_TRIAD_CHUNK_CHARS) -> str:
    """Keep chunk formulas/tables intact up to `max_chars`, truncating cleanly on line boundaries."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    window = cleaned[:max_chars]
    cut = window.rfind("\n")
    if cut >= max_chars // 3:
        snippet = window[:cut].rstrip()
    else:
        space_cut = window.rfind(" ")
        snippet = window[:space_cut].rstrip() if space_cut >= max_chars // 3 else window.rstrip()
    return f"{snippet}\n... (đã rút gọn — gọi get_spec_content để xem toàn văn)"

log = logging.getLogger(__name__)


class IntentType(str, enum.Enum):  # noqa: UP042 - StrEnum would change str() of the members
    CODE_IMPLEMENTATION = "CODE_IMPLEMENTATION"
    ARCHITECTURE_DESIGN = "ARCHITECTURE_DESIGN"
    THEORY_LOOKUP = "THEORY_LOOKUP"


@dataclass
class CERMetrics:
    estimated_baseline_tokens: int  # Raw URD full text tokens
    actual_context_tokens: int  # Triad / routed tokens
    cer_ratio: float  # actual / baseline
    token_savings_pct: float  # (1 - cer_ratio) * 100


@dataclass
class CognitiveBundle:
    intent: IntentType
    project: str
    query: str
    formatted_context: str
    specs_referenced: list[str] = field(default_factory=list)
    guardrails_applied: list[str] = field(default_factory=list)
    exemplar_applied: str | None = None
    cer_metrics: CERMetrics | None = None


# Fast Rule Regex Patterns
CODE_PATTERNS = [
    r"\b(def |class |function |hàm|viết code|sinh code|triển khai|lập trình|script|unit test|test case|fix bug)\b",
    r"\b(code|implementation|implement|algorithm|thuật toán|tính toán|calculate|compute)\b",
    r"\b(python|typescript|javascript|golang|rust|sql|pydantic|fastapi)\b",
]

ARCH_PATTERNS = [
    r"\b(kiến trúc|adr|thiết kế hệ thống|schema|giao thức|tổng thể|mô hình|topology)\b",
    r"\b(architecture|system design|database design|database schema|data pipeline|protocol)\b",
    r"\b(tombstone|vector store|graph store|payload filter|lifecycle)\b",
]

THEORY_PATTERNS = [
    r"\b(là gì|như thế nào|quy định|chính sách|công thức|điều kiện|quy trình|nghiệp vụ)\b",
    r"\b(spec|đặc tả|urd|sdd|mã lỗi|status|kỳ công|nghỉ phép|phụ cấp|thuế tncn)\b",
]


def classify_intent(query: str, hint: str = "auto") -> IntentType:
    """Classify user query into an architectural intent using Fast Rule Hierarchy."""
    h = hint.strip().lower()
    if h in ("code", "implementation", "coder"):
        return IntentType.CODE_IMPLEMENTATION
    if h in ("arch", "architecture", "adr"):
        return IntentType.ARCHITECTURE_DESIGN
    if h in ("theory", "spec", "lookup"):
        return IntentType.THEORY_LOOKUP

    q_lower = query.lower()

    # Priority 1: CODE_IMPLEMENTATION (Highest priority: any code request must have guardrails)
    for pat in CODE_PATTERNS:
        if re.search(pat, q_lower):
            return IntentType.CODE_IMPLEMENTATION

    # Priority 2: ARCHITECTURE_DESIGN
    for pat in ARCH_PATTERNS:
        if re.search(pat, q_lower):
            return IntentType.ARCHITECTURE_DESIGN

    # Priority 3: THEORY_LOOKUP (Default fallback)
    for pat in THEORY_PATTERNS:
        if re.search(pat, q_lower):
            return IntentType.THEORY_LOOKUP

    return IntentType.THEORY_LOOKUP


class CognitiveRouter:
    """Orchestrates multi-tiered cognitive memory retrieval."""

    def __init__(self, tool_context: Any) -> None:
        self.ctx = tool_context

    async def route_and_retrieve(
        self,
        query: str,
        *,
        project: str = "Demo-Core",
        intent_hint: str = "auto",
    ) -> CognitiveBundle:
        """Route query and package appropriate cognitive memory layers."""
        intent = classify_intent(query, hint=intent_hint)
        log.info("[CognitiveRouter] Query: '%s' -> Routed Intent: %s (Project: %s)", query, intent.value, project)

        if intent == IntentType.CODE_IMPLEMENTATION:
            return await self._build_code_triad(query, project)
        elif intent == IntentType.ARCHITECTURE_DESIGN:
            return await self._build_architecture_context(query, project)
        else:
            return await self._build_theory_context(query, project)

    async def _build_code_triad(self, query: str, project: str) -> CognitiveBundle:
        """Build Context Triad: Spec Contract + Top-3 Negative Constraints + Golden Exemplar."""
        # 1. Spec Contract / Chunks
        spec_text = ""
        specs_ref: list[str] = []
        try:
            results = await self.ctx.retriever.search(query, project_id=project)
            if results:
                active = results[:2]
                specs_ref = list({s for r in active for s in r.spec_ids})
                spec_lines = [f"- [{', '.join(r.spec_ids)}] {_format_chunk_snippet(r.text)}" for r in active]
                spec_text = "\n".join(spec_lines)
        except Exception as e:
            log.warning("[CognitiveRouter] Vector search failed in Triad, falling back: %s", e)

        # Infer topic while preserving full query tokens for dynamic project exemplar matching
        q_lower = query.lower()
        pattern = query
        if any(k in q_lower for k in ["lương", "salary", "payroll", "thuế", "pit"]):
            pattern = f"payroll {query}"
        elif any(k in q_lower for k in ["công", "timesheet", "locked", "ca kíp", "attendance"]):
            pattern = f"timesheet {query}"
        elif any(k in q_lower for k in ["mcp", "tool", "server"]):
            pattern = f"mcp {query}"

        # 2. Reflective Memory (Guardrails - Top 3 with actionable BẮT BUỘC/CẤM details)
        guardrails_applied: list[str] = []
        guardrails_text = ""
        gotcha_doc_ids: list[str] = []
        if self.ctx.documents:
            gotcha_docs = await resolve_gotcha_docs(self.ctx.documents, project)
            gotcha_doc_ids = [d.spec_id for d in gotcha_docs]
            constraints = parse_constraints(gotcha_docs)
            selected, _, _ = select_constraints(constraints, topic=query, limit=3)
            if selected:
                guardrails_applied = [c["header"] for c in selected]
                guardrails_text = "\n".join(format_constraint_compact(c) for c in selected)

        if not guardrails_text:
            guardrails_text = "  - [FORBIDDEN] Không vi phạm kiểu dữ liệu và ràng buộc kiến trúc."
            guardrails_applied = ["Default Guardrails"]

        # 3. Procedural Memory (Golden Exemplar — strictly project-scoped, never cross-language fallback)
        exemplar_text = ""
        exemplar_lang = "python"
        target_ex_id: str | None = None
        if self.ctx.documents:
            ex_doc = await resolve_exemplar_doc(self.ctx.documents, project, pattern=pattern or query)
            if ex_doc:
                target_ex_id = ex_doc.spec_id
                ex_meta, ex_body = parse_frontmatter(ex_doc.content)
                exemplar_lang = str(ex_meta.get("language") or "python")
                code_match = re.search(r"```[a-zA-Z0-9_+-]*\n(.*?)```", ex_body, re.DOTALL)
                if code_match:
                    exemplar_text = code_match.group(1).strip()
                else:
                    exemplar_text = ex_body[:500]

        # Calculate CER
        # Average URD spec has ~18,000 tokens. The Triad context is tightly compressed into ~850 tokens.
        est_baseline = 18500
        actual_tokens = max(200, (len(spec_text) + len(guardrails_text) + len(exemplar_text)) // 4)
        cer = round(actual_tokens / est_baseline, 4)
        savings = round((1.0 - cer) * 100, 1)

        if target_ex_id and exemplar_text:
            exemplar_section = (
                "3️⃣ [MÃ NGUỒN MẪU CHUẨN SẢN XUẤT / GOLDEN EXEMPLAR "
                f"({target_ex_id})]:\n```{exemplar_lang}\n{exemplar_text[:1200]}\n```"
            )
        else:
            exemplar_section = (
                "3️⃣ [MÃ NGUỒN MẪU CHUẨN SẢN XUẤT / GOLDEN EXEMPLAR]:\n"
                f"(Chưa có Golden Exemplar riêng cho dự án '{project}' — không ép mẫu từ ngôn ngữ khác.)"
            )

        formatted = (
            f"🧠 [COGNITIVE MEMORY TRIAD: CODE IMPLEMENTATION]\n"
            f"Dự án: {project} | Intent: CODE_IMPLEMENTATION | CER Token Savings: {savings}%\n\n"
            f"1️⃣ [TIÊU CHUẨN ĐẶC TẢ / SPEC CONTRACT]:\n{spec_text or 'Tra cứu đặc tả liên quan...'}\n\n"
            f"2️⃣ [RÀNG BUỘC CẤM KỴ / NEGATIVE CONSTRAINTS (TOP-3)]:\n{guardrails_text}\n\n"
            f"{exemplar_section}\n\n"
            "⚠️ CHỈ THỊ THI CÔNG: Bắt buộc tuân thủ 100% các điều cấm kỵ và đối chiếu mẫu chuẩn trước khi sinh mã "
            "nguồn."
        )

        fallback_refs = [*gotcha_doc_ids, *([target_ex_id] if target_ex_id else [])]
        return CognitiveBundle(
            intent=IntentType.CODE_IMPLEMENTATION,
            project=project,
            query=query,
            formatted_context=formatted,
            specs_referenced=specs_ref or fallback_refs,
            guardrails_applied=guardrails_applied,
            exemplar_applied=target_ex_id,
            cer_metrics=CERMetrics(
                estimated_baseline_tokens=est_baseline,
                actual_context_tokens=actual_tokens,
                cer_ratio=cer,
                token_savings_pct=savings,
            ),
        )

    async def _build_architecture_context(self, query: str, project: str) -> CognitiveBundle:
        """Build Architecture Context: project-scoped Episodic ADRs with project-scoped fallback."""
        adr_texts: list[str] = []
        specs_ref: list[str] = []

        if self.ctx.documents:
            adrs = await resolve_adr_docs(self.ctx.documents, project)
            for doc in adrs:
                adr_texts.append(f"### {doc.spec_id}: {doc.title}\n{_format_chunk_snippet(doc.content, max_chars=800)}")
                specs_ref.append(doc.spec_id)

            if not adr_texts:
                fallback_doc = await resolve_architecture_fallback_doc(self.ctx.documents, project)
                if fallback_doc is not None:
                    adr_texts.append(
                        f"### {fallback_doc.spec_id}: {fallback_doc.title} (Foundational Architecture)\n"
                        f"{_format_chunk_snippet(fallback_doc.content, max_chars=800)}"
                    )
                    specs_ref.append(fallback_doc.spec_id)

        combined = "\n\n".join(adr_texts) or f"(Chưa có ADR hay tài liệu kiến trúc nào cho dự án '{project}'.)"
        formatted = (
            f"🏛️ [EPISODIC MEMORY: ARCHITECTURAL DECISIONS & ADRs]\n"
            f"Dự án: {project} | Intent: ARCHITECTURE_DESIGN\n\n"
            f"{combined}\n\n"
            "💡 HƯỚNG DẪN KIẾN TRÚC: Đối chiếu các đánh đổi (Trade-offs) và quyết định cốt lõi trên khi thiết kế hệ "
            "thống."
        )

        return CognitiveBundle(
            intent=IntentType.ARCHITECTURE_DESIGN,
            project=project,
            query=query,
            formatted_context=formatted,
            specs_referenced=specs_ref,
        )

    async def _build_theory_context(self, query: str, project: str) -> CognitiveBundle:
        """Build Theory Context: Focused Spec chunks with citation anchors."""
        specs_ref: list[str] = []
        lines = ["📖 [SEMANTIC MEMORY: THEORY & SPECIFICATIONS]"]
        lines.append(f"Dự án: {project} | Intent: THEORY_LOOKUP\n")

        try:
            results = await self.ctx.retriever.search(query, project_id=project)
            if results:
                for idx, r in enumerate(results[:4], 1):
                    specs_ref.extend(r.spec_ids)
                    where = f" > {' > '.join(r.headings)}" if r.headings else ""
                    lines.append(f"[{idx}] [Spec: {', '.join(r.spec_ids)}]{where}")
                    lines.append(f"Nội dung: {r.text}\n")
            else:
                lines.append(f"Không tìm thấy đoạn trích đặc tả phù hợp cho query: '{query}'.")
        except Exception as e:
            lines.append(f"Lỗi khi tra cứu đặc tả: {e}")

        lines.append("📌 NGUYÊN TẮC: Mọi câu trả lời nghiệp vụ phải kèm mã Spec ID ở cuối câu.")
        return CognitiveBundle(
            intent=IntentType.THEORY_LOOKUP,
            project=project,
            query=query,
            formatted_context="\n".join(lines),
            specs_referenced=list(set(specs_ref)),
        )
