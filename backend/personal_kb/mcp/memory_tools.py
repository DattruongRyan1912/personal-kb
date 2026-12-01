"""MCP tools for the reflective and procedural memory: guardrails, golden exemplars, the cognitive router."""

import logging
import re

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from personal_kb.mcp.context import context_holder
from personal_kb.services.chunking import parse_frontmatter
from personal_kb.services.reflective_memory import (
    format_constraint_summary_line,
    is_constraint_header,
    parse_constraints,
    resolve_exemplar_doc,
    resolve_gotcha_docs,
    select_constraints,
)

__all__ = ["is_constraint_header", "register_memory_tools"]

log = logging.getLogger(__name__)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    openWorldHint=False,
)

MAX_INDEX_LINES = 30


def register_memory_tools(server: MCPServer) -> None:
    @server.tool(
        name="recall_guardrails",
        annotations=READ_ONLY_ANNOTATIONS,
        description=(
            "Truy xuất các Ràng buộc phủ định (Negative Constraints) và Cạm bẫy kiến trúc (Gotchas) "
            "bắt buộc phải tuân thủ cho một dự án cụ thể ('Demo-Core', 'Personal-KB', 'MyNotch', 'AGY-Remote-Hub'). "
            "Dùng TRƯỚC KHI sinh mã nguồn, viết hàm tính toán, hoặc thiết kế schema/API. "
            "Có thể chỉ định 'topic' (ví dụ: 'payroll', 'timesheet', 'docker', 'mcp', 'battery') "
            "để chấm điểm theo từ khóa. Trả về Top-3 chi tiết (ưu tiên mới nhất khi không khớp) "
            "kèm danh mục 1 dòng toàn bộ các mã NC-* còn lại."
        ),
    )
    async def recall_guardrails(project: str, topic: str = "", limit: int = 3) -> str:
        """Recall top negative constraints and architectural guardrails for a project."""
        ctx = context_holder.get()
        p = project.strip()
        if not p:
            return "Lỗi: Tham số 'project' không được để trống (ví dụ: 'Demo-Core', 'Personal-KB')."

        docs = await resolve_gotcha_docs(ctx.documents, p)
        if not docs:
            return f"Hiện tại chưa có tài liệu Guardrails/Gotchas được cấu hình cho dự án '{project}'."

        constraints = parse_constraints(docs)
        selected, remaining, matched_topic = select_constraints(constraints, topic=topic, limit=limit)
        source_label = ", ".join(doc.spec_id for doc in docs)

        out = [
            "🛡️ [REFLECTIVE MEMORY] ACTIVE GUARDRAILS & NEGATIVE CONSTRAINTS",
            f"Dự án: {project} | Nguồn: {source_label} | Chủ đề: {topic or 'Toàn dự án'}",
            f"Số lượng áp dụng: {len(selected)} (Áp dụng luật Top-3 Hard Limit để bảo vệ Context Window)",
        ]
        if topic.strip() and not matched_topic:
            out.append(
                f"(Không khớp trực tiếp chủ đề '{topic.strip()}' — hiển thị {len(selected)} mục mới nhất + danh mục)"
            )
        out.append("")

        for idx, item in enumerate(selected, 1):
            out.append(f"[{idx}] {item['header']}")
            for b in item["body"]:
                out.append(f"    {b}")
            out.append("")

        if remaining:
            shown = remaining[:MAX_INDEX_LINES]
            extra = len(remaining) - len(shown)
            out.append(
                f"📋 DANH MỤC GUARDRAILS KHÁC ({len(remaining)} mục — truyền `topic` để xem chi tiết):"
            )
            for item in shown:
                out.append(format_constraint_summary_line(item))
            if extra > 0:
                out.append(f"- ... (+{extra} mục cũ hơn; dùng `search_knowledge` để tra sâu)")
            out.append("")

        out.append("⚠️ BẮT BUỘC: Mọi mã nguồn hoặc thiết kế phải tuân thủ 100% các điều cấm trên. Không vi phạm.")
        return "\n".join(out)

    @server.tool(
        name="recall_exemplar",
        annotations=READ_ONLY_ANNOTATIONS,
        description=(
            "Truy xuất Mã nguồn Mẫu Chuẩn mực (Golden Few-Shot Exemplar) phục vụ sinh code và triển khai. "
            "Dùng khi Agent cần viết code (tính lương, chấm công, viết MCP tool, v.v.) để tham chiếu "
            "mã nguồn mẫu chuẩn sản xuất (Production-Grade Code) thay vì tự suy đoán. "
            "Tham số: 'project' (ví dụ: 'Demo-Core', 'Personal-KB') và 'pattern' "
            "(ví dụ: 'payroll', 'timesheet', 'mcp')."
        ),
    )
    async def recall_exemplar(project: str, pattern: str = "") -> str:
        """Retrieve production-grade code exemplars for implementation guidance."""
        ctx = context_holder.get()
        p = project.strip()
        if not p:
            return "Lỗi: Tham số 'project' không được để trống (ví dụ: 'Demo-Core', 'Personal-KB')."

        doc = await resolve_exemplar_doc(ctx.documents, p, pattern=pattern)
        if not doc:
            return f"Không tìm thấy Golden Exemplar nào cho dự án '{project}' với pattern '{pattern}'."

        target_spec_id = doc.spec_id
        meta, body = parse_frontmatter(doc.content)
        language = meta.get("language") or "python"

        # Extract code block if present
        code_match = re.search(r"```[a-zA-Z0-9_+-]*\n(.*?)```", body, re.DOTALL)
        code_content = code_match.group(1).strip() if code_match else body.strip()

        # Format clean, high-signal response
        lines = [
            f"📦 [GOLDEN EXEMPLAR] MÃ NGUỒN MẪU CHUẨN MỰC: {doc.title or target_spec_id}",
            f"- Mã tài liệu: {target_spec_id} | Dự án: {meta.get('project', project)} | Ngôn ngữ: {language}",
            "- Tầng trí nhớ: Procedural Memory (Production Pattern)",
            "",
            f"```{language}",
            code_content,
            "```",
            "",
            "💡 HƯỚNG DẪN DÀNH CHO AGENT:",
            "- Hãy đối chiếu logic, cấu trúc type hints và các ràng buộc phủ định trong đoạn code mẫu trên.",
            "- Áp dụng trực tiếp vào giải pháp của bạn; không tự ý hạ cấp sang kiểu dữ liệu kém an toàn (như float).",
        ]
        return "\n".join(lines)

    @server.tool(
        name="query_cognitive_memory",
        annotations=READ_ONLY_ANNOTATIONS,
        description=(
            "Công cụ Hợp nhất Nhận thức (Active Cognitive Memory Fabric). Tự động phân luồng (Two-Phase Intent-Gated "
            "Router): "
            "- Nếu viết code/triển khai: Đóng gói Context Triad (Spec Contract + Top-3 Negative Constraints + Golden "
            "Exemplar cùng dự án nếu có). "
            "- Nếu kiến trúc/hệ thống: Nạp các quyết định kiến trúc (Episodic ADRs). "
            "- Nếu tra cứu lý thuyết: Nạp các đoạn trích Spec kèm trích dẫn chính xác. "
            "Tham số: 'query' (câu hỏi/yêu cầu), 'project' ('Demo-Core', 'Personal-KB', 'MyNotch', 'AGY-Remote-Hub') "
            "và 'intent_hint' ('auto', 'code', 'architecture', 'theory')."
        ),
    )
    async def query_cognitive_memory(query: str, project: str = "Demo-Core", intent_hint: str = "auto") -> str:
        """Route query and return multi-tier cognitive memory bundle."""
        from personal_kb.services.cognitive_router import CognitiveRouter

        ctx = context_holder.get()
        if not query or not query.strip():
            return "Lỗi: query không được để trống."

        router = CognitiveRouter(ctx)
        bundle = await router.route_and_retrieve(
            query.strip(), project=project.strip(), intent_hint=intent_hint.strip()
        )
        return bundle.formatted_context
