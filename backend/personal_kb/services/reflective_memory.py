"""Shared Reflective & Procedural Memory helpers (Guardrails & Golden Exemplars).

Used by both MCP `memory_tools` (`recall_guardrails`, `recall_exemplar`) and
`CognitiveRouter` (`query_cognitive_memory`) so project-to-spec resolution,
constraint parsing, token-level scoring, and recent-first indexing stay 100% consistent.
"""

from __future__ import annotations

import inspect
import re
from typing import Any

from personal_kb.services.chunking import parse_frontmatter
from personal_kb.services.projects import project_of

# Known project families -> ordered list of canonical gotcha spec_ids (primary/newest first).
PROJECT_GOTCHA_ALIASES: list[tuple[tuple[str, ...], list[str]]] = [
    (("HR", "HRM", "DEMO"), ["HR-GOTCHAS"]),
    (("PKB", "PERSONAL"), ["PKB-GOTCHAS"]),
    (("MYNOTCH", "NOTCH"), ["MYNOTCH-GOTCHAS"]),
    (("AGY", "REMOTE", "HUB"), ["AGY-REMOTE-HUB-GOTCHAS", "AGY-GOTCHAS"]),
    (("CYBER",), ["CYBEROS-GOTCHAS"]),
    (("TOEIC",), ["TOEIC-GOTCHAS"]),
]

TOPIC_MAP: dict[str, list[str]] = {
    "payroll": ["lương", "m04", "payroll", "thuế", "bảo hiểm", "decimal", "float", "nc-hr-04", "nc-hr-001"],
    "timesheet": ["chấm công", "m02", "timesheet", "ca đêm", "khóa sổ", "locked", "nc-hr-02"],
    "leave": ["phép", "m03", "leave", "nghỉ", "đơn", "nc-hr-03"],
    "employee": ["nhân sự", "hồ sơ", "m01", "hợp đồng", "delete", "soft delete", "nc-hr-01"],
    "general": ["chung", "cross-cutting", "sql", "float", "timezone", "nc-hr-00"],
    "battery": ["pin", "battery", "smc", "sailing", "chie", "xả", "charge", "discharge", "adapter"],
    "cleaner": ["cleaner", "gỡ cài đặt", "uninstall", "tcc", "trash", "thùng rác"],
    "selection": ["selection", "bôi đen", "chip", "panel", "popup"],
    "mcp": ["mcp", "tool", "server", "guardrails", "recall", "router", "cognitive", "worklog"],
    "docker": ["docker", "container", "postgres", "mount", "port", "8000", "backend", "doctor"],
    "advisor": ["advisor", "neon", "codex", "kiro", "plan", "audit", "triage", "assertion"],
    "ui": ["ui", "slop", "keyboard", "xterm", "mobile", "viewport", "modal", "portal", "css"],
    "equalizer": ["equalizer", "audio", "coreaudio", "dsp", "iso", "loudness", "band"],
    "polling": ["polling", "demand", "featuremodule", "mynotchcore", "notchui", "timer"],
    "reaper": ["reaper", "pty", "ptmx", "tmux", "ttyd", "zombie", "orphan", "gomaxprocs"],
    "quota": ["quota", "pool", "rotator", "keychain", "sticky", "reload", "argon"],
    "pgvector": ["pgvector", "hnsw", "iterative_scan", "rrf", "semantic cache", "dec-116"],
    "worklog": ["worklog", "tsv", "fts", "unaccent", "backup", "jsonl", "launchd"],
}

_CODE_RE = re.compile(r"\b((?:NC|GOTCHA|G)-[A-Z0-9]+-(\d+))\b", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[0-9a-zA-ZÀ-ỹ]{2,}")
_STOPWORDS = {
    "và",
    "của",
    "cho",
    "trong",
    "các",
    "một",
    "những",
    "với",
    "khi",
    "từ",
    "là",
    "được",
    "bị",
    "có",
    "không",
    "the",
    "and",
    "for",
    "with",
    "from",
    "this",
    "that",
    "into",
}


def is_constraint_header(s: str) -> bool:
    """Identify if a line denotes a negative constraint or gotcha header (supports `- **`, `##`, `###`)."""
    s = s.strip()
    if s.startswith(("- **[FORBIDDEN]", "- **[CAUTION]", "- **[MANDATORY]", "- **[INVARIANT]")):
        return True
    if re.match(r"^-\s+\*\*\[?(?:NC-[A-Z0-9]+-\d+|G-[A-Z0-9]+-\d+|GOTCHA-[A-Z0-9]+-\d+)", s, re.IGNORECASE):
        return True
    if re.match(r"^#{2,3}\s+.*\[?(?:NC-[A-Z0-9]+-\d+|G-[A-Z0-9]+-\d+|GOTCHA-[A-Z0-9]+-\d+)\b", s, re.IGNORECASE):
        return True
    if re.match(r"^#{2,3}\s+\[(?:FORBIDDEN|CAUTION|MANDATORY|INVARIANT)\]", s, re.IGNORECASE):
        return True
    if re.match(r"^###\s+Cạm bẫy", s, re.IGNORECASE):
        return True
    return False


def _norm_project(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _project_matches(query_proj: str, doc_proj: str) -> bool:
    qp = _norm_project(query_proj)
    dp = _norm_project(doc_proj)
    if not qp or not dp:
        return False
    return qp == dp or qp in dp or dp in qp


def _doc_project(doc: Any) -> str:
    """Resolve canonical project of a SpecDocument from frontmatter, explicit project_id, or spec_id prefix."""
    meta, _ = parse_frontmatter(getattr(doc, "content", "") or "")
    declared = str(meta.get("project") or meta.get("project_id") or "").strip()
    if declared:
        return declared
    sid = str(getattr(doc, "spec_id", "") or "")
    inferred = project_of(sid, meta)
    stored = str(getattr(doc, "project_id", "") or "").strip()
    if stored and stored != "Personal-KB":
        return stored
    return inferred


async def _safe_all_docs(documents: Any) -> list[Any]:
    """Call documents.all() safely even when unit tests pass partial MagicMocks."""
    if not documents or not hasattr(documents, "all"):
        return []
    try:
        res = documents.all()
        if inspect.isawaitable(res):
            res = await res
        if isinstance(res, (list, tuple)):
            return list(res)
    except Exception:
        return []
    return []


async def resolve_gotcha_docs(documents: Any, project: str) -> list[Any]:
    """Resolve all reflective guardrail/gotcha SpecDocuments for a project (no hardcoded single-doc traps)."""
    if not documents or not project or not project.strip():
        return []

    p_upper = project.strip().upper()
    candidate_ids: list[str] = []
    for keywords, spec_ids in PROJECT_GOTCHA_ALIASES:
        if any(k in p_upper for k in keywords):
            candidate_ids.extend(spec_ids)
            break

    found: list[Any] = []
    seen_ids: set[str] = set()

    # 1. Fetch canonical alias docs first
    for spec_id in candidate_ids:
        doc = await documents.get(spec_id)
        if doc is not None and getattr(doc, "spec_id", None) not in seen_ids:
            found.append(doc)
            seen_ids.add(doc.spec_id)

    # 2. Dynamically discover any matching GOTCHA/GUARDRAIL doc by frontmatter `project` or spec_id
    all_docs = await _safe_all_docs(documents)
    for doc in all_docs:
        sid = getattr(doc, "spec_id", "")
        if not sid or sid in seen_ids:
            continue
        sid_upper = sid.upper()
        if "GOTCHA" not in sid_upper and "GUARDRAIL" not in sid_upper:
            continue
        meta, _ = parse_frontmatter(getattr(doc, "content", "") or "")
        doc_proj = str(meta.get("project") or meta.get("project_id") or "")
        if _project_matches(p_upper, doc_proj) or _project_matches(p_upper, sid_upper.replace("GOTCHAS", "")):
            found.append(doc)
            seen_ids.add(sid)

    return found


def _constraint_identity(header: str) -> tuple[str, str, set[str]]:
    """Extract (code_id, normalized_title, significant_title_words) for duplicate detection."""
    m = _CODE_RE.search(header)
    code = m.group(1).upper() if m else ""
    title = re.sub(r"^#{1,6}\s+|^-\s+", "", header.strip())
    title = _CODE_RE.sub("", title)
    title = re.sub(r"\[(?:FORBIDDEN|CAUTION|MANDATORY|INVARIANT)\]", "", title, flags=re.IGNORECASE)
    title = re.sub(r"[^\w\sÀ-ỹ]", " ", title.lower())
    words = [w for w in title.split() if len(w) >= 3 and w not in _STOPWORDS]
    return code, " ".join(title.split()), set(words)


def _is_duplicate_constraint(a_hdr: str, b_hdr: str) -> bool:
    code_a, title_a, words_a = _constraint_identity(a_hdr)
    code_b, title_b, words_b = _constraint_identity(b_hdr)
    if title_a and title_a == title_b:
        return True
    if words_a and words_b:
        overlap = len(words_a & words_b)
        if code_a and code_a == code_b and overlap >= 2:
            return True
        union = len(words_a | words_b)
        if union >= 4 and (overlap / union) >= 0.7:
            return True
    return False


def _dedupe_constraints(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse copy-pasted or re-summarized duplicate constraints while preserving distinct same-ID rules."""
    kept: list[dict[str, Any]] = []
    for item in items:
        matched_idx: int | None = None
        for idx, existing in enumerate(kept):
            if _is_duplicate_constraint(existing["header"], item["header"]):
                matched_idx = idx
                break
        if matched_idx is None:
            kept.append(item)
        else:
            existing = kept[matched_idx]
            if len(item.get("body", [])) >= len(existing.get("body", [])):
                kept[matched_idx] = item
    return kept


def parse_constraints(docs: list[Any]) -> list[dict[str, Any]]:
    """Parse negative constraints from one or more gotcha SpecDocuments in chronological order.

    If multiple docs exist for one project (e.g. AGY-REMOTE-HUB-GOTCHAS + AGY-GOTCHAS),
    secondary/older docs are placed before primary/newer docs so `order_index` increases with recency.
    """
    ordered_docs = list(reversed(docs)) if len(docs) > 1 else list(docs)
    constraints: list[dict[str, Any]] = []
    order_idx = 0

    for doc in ordered_docs:
        lines = (getattr(doc, "content", "") or "").splitlines()
        current_section = "General"
        current_item: dict[str, Any] | None = None
        spec_id = getattr(doc, "spec_id", "")

        for line in lines:
            stripped = line.strip()
            if is_constraint_header(stripped):
                if current_item:
                    constraints.append(current_item)
                current_item = {
                    "spec_id": spec_id,
                    "section": current_section,
                    "header": stripped,
                    "body": [],
                    "order_index": order_idx,
                }
                order_idx += 1
            elif stripped.startswith("## "):
                current_section = stripped.lstrip("#").strip()
            elif current_item:
                if stripped.startswith("- "):
                    current_item["body"].append(stripped)
                elif stripped.startswith("#### "):
                    current_item["body"].append(stripped)
                elif not stripped.startswith("#") and stripped:
                    current_item["body"].append(stripped)

        if current_item:
            constraints.append(current_item)

    return _dedupe_constraints(constraints)


def format_constraint_summary_line(item: dict[str, Any], max_len: int = 115) -> str:
    """Format a compact 1-line summary for the Active Guardrails Index."""
    raw = item["header"].strip()
    raw = re.sub(r"^#{1,6}\s+", "", raw)
    raw = re.sub(r"^-\s+", "", raw)
    raw = raw.replace("**", "").strip().rstrip(":")
    # Keep code prominent if present
    m = _CODE_RE.search(raw)
    if m and not raw.startswith(f"[{m.group(1)}"):
        cleaned = re.sub(r"^\[(?:FORBIDDEN|CAUTION|MANDATORY|INVARIANT)\]\s*", "", raw, flags=re.IGNORECASE)
        line = cleaned
    else:
        line = raw
    # Enrich code-only headers (e.g., "## GOTCHA-AGY-047") using first meaningful body bullet
    remainder = _CODE_RE.sub("", line).strip(" []:-—")
    if len(remainder) < 5 and item.get("body"):
        for b in item["body"]:
            txt = re.sub(r"^-\s+", "", b).replace("**", "").strip()
            txt = re.sub(
                r"^(?:Ngày ghi nhận|Ngày|Bối cảnh|Hiện tượng(?:\s*&\s*Triệu chứng)?)\s*:\s*",
                "",
                txt,
                flags=re.IGNORECASE,
            ).strip()
            if txt and not re.match(r"^\d{4}-\d{2}-\d{2}$", txt):
                line = f"{line}: {txt}"
                break
    line = " ".join(line.split())
    if len(line) > max_len:
        line = line[: max_len - 1].rstrip() + "…"
    return f"- {line}"


def _tokenize_topic(topic: str) -> list[str]:
    tokens = [tok.lower() for tok in _TOKEN_RE.findall(topic)]
    return [tok for tok in tokens if tok not in _STOPWORDS]


def _recency_key(item: dict[str, Any]) -> tuple[int, int]:
    """Sort key favoring higher numeric NC-*/GOTCHA-* ID regardless of section placement, then file order."""
    m = _CODE_RE.search(item.get("header", ""))
    num = int(m.group(2)) if m else -1
    return (num, item.get("order_index", 0))


def select_constraints(
    constraints: list[dict[str, Any]],
    *,
    topic: str = "",
    limit: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Select top constraints (ADR-003 Top-3 hard cap) plus remaining constraints for a 1-line index.

    - When `topic` is given: expands known topic aliases AND performs word/token-level scoring.
      Ties favor newer constraints (higher numeric NC-*/GOTCHA-* ID, then later file position).
    - When `topic` is empty or yields zero hits: falls back to the NEWEST constraints,
      never the oldest top-of-file items.
    """
    max_items = max(1, min(limit, 3))
    if not constraints:
        return [], [], False

    t = topic.strip().lower()
    matched_topic = False
    selected: list[dict[str, Any]] = []

    if t:
        tokens = _tokenize_topic(t)
        expanded: list[str] = []
        if t in TOPIC_MAP:
            expanded.extend(TOPIC_MAP[t])
        for tok in tokens:
            if tok in TOPIC_MAP:
                expanded.extend(TOPIC_MAP[tok])
            expanded.append(tok)
        # Deduplicate while preserving order
        seen_kw: set[str] = set()
        match_keywords: list[str] = []
        for kw in expanded or [t]:
            if kw and kw not in seen_kw:
                seen_kw.add(kw)
                match_keywords.append(kw)

        scored: list[tuple[int, tuple[int, int], dict[str, Any]]] = []
        for c in constraints:
            score = 0
            sec_lower = c["section"].lower()
            hdr_lower = c["header"].lower()
            body_lower = " ".join(c["body"]).lower()

            if len(t) >= 3:
                if t in sec_lower:
                    score += 20
                if t in hdr_lower:
                    score += 15
                if t in body_lower:
                    score += 5

            for kw in match_keywords:
                if kw in sec_lower:
                    score += 12
                if kw in hdr_lower:
                    score += 10
                if kw in body_lower:
                    score += 2

            if score > 0:
                scored.append((score, _recency_key(c), c))

        if scored:
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            selected = [c for _, _, c in scored[:max_items]]
            matched_topic = True

    newest_first = sorted(constraints, key=_recency_key, reverse=True)
    if not selected:
        selected = newest_first[:max_items]

    selected_ids = {c["order_index"] for c in selected}
    remaining = [c for c in newest_first if c["order_index"] not in selected_ids]
    return selected, remaining, matched_topic


def format_constraint_compact(item: dict[str, Any], max_body_lines: int = 4) -> str:
    """Format a constraint with header + key actionable lines (CẤM / BẮT BUỘC / Cách xử lý) for Triad."""
    lines = [f"  {item['header']}"]
    priority_lines = [
        b
        for b in item["body"]
        if any(
            k in b.upper()
            for k in ("CẤM", "BẮT BUỘC", "CÁCH XỬ LÝ", "QUY CHUẨN", "FORBIDDEN", "MANDATORY")
        )
    ]
    chosen = priority_lines[:max_body_lines] if priority_lines else item["body"][:2]
    for b in chosen:
        trimmed = b if len(b) <= 220 else b[:217].rstrip() + "…"
        lines.append(f"    {trimmed}")
    return "\n".join(lines)


async def resolve_exemplar_doc(documents: Any, project: str, pattern: str = "") -> Any | None:
    """Resolve a Golden Exemplar belonging STRICTLY to the target project (never cross-language fallback)."""
    if not documents or not project or not project.strip():
        return None

    p = project.strip().upper()
    pat = pattern.strip().lower()
    target_spec_id: str | None = None

    if "HR" in p or "HRM" in p or "DEMO" in p:
        if any(k in pat for k in ["timesheet", "chấm công", "locked", "adjustment", "ca kíp", "ex-002"]):
            target_spec_id = "HR-EX-002"
        else:
            target_spec_id = "HR-EX-001"
    elif "PERSONAL" in p or "PKB" in p:
        target_spec_id = "PKB-EX-001"

    if target_spec_id:
        doc = await documents.get(target_spec_id)
        if doc is not None:
            return doc

    # Dynamic lookup across all docs strictly scoped to the same project
    all_docs = await _safe_all_docs(documents)
    candidates: list[tuple[int, Any]] = []
    pat_tokens = _tokenize_topic(pat) if pat else []
    for doc in all_docs:
        sid = getattr(doc, "spec_id", "")
        sid_upper = sid.upper()
        if "EX-" not in sid_upper and "EXEMPLAR" not in sid_upper:
            continue
        meta, _ = parse_frontmatter(getattr(doc, "content", "") or "")
        doc_proj = _doc_project(doc)
        if not _project_matches(p, doc_proj):
            continue
        score = 1
        haystack = f"{sid} {getattr(doc, 'title', '')} {meta.get('tags', '')}".lower()
        for tok in pat_tokens:
            if tok in haystack:
                score += 5
        candidates.append((score, doc))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    return None


async def resolve_adr_docs(documents: Any, project: str) -> list[Any]:
    """Resolve Episodic ADR documents strictly scoped to `project`."""
    if not documents or not project or not project.strip():
        return []
    all_docs = await _safe_all_docs(documents)
    matched: list[Any] = []
    for doc in all_docs:
        sid = str(getattr(doc, "spec_id", "") or "")
        if "ADR-" not in sid.upper():
            continue
        if _project_matches(project, _doc_project(doc)):
            matched.append(doc)
    matched.sort(key=lambda d: str(getattr(d, "spec_id", "")))
    return matched


_ARCH_FALLBACK_IDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("PKB", "PERSONAL"), ("PKB-01",)),
    (("HR", "HRM", "DEMO"), ("HR-PROJECT", "HR-OVERVIEW", "HR-M01")),
    (("MYNOTCH", "NOTCH"), ("MYNOTCH-01",)),
    (("AGY", "REMOTE", "HUB"), ("AGY-01",)),
    (("CYBER",), ("CYBEROS-01", "CYBEROS-03")),
    (("TOEIC",), ("TOEIC-01",)),
)


async def resolve_architecture_fallback_doc(documents: Any, project: str) -> Any | None:
    """Resolve a foundational architecture spec strictly belonging to `project`."""
    if not documents or not project or not project.strip():
        return None
    p_upper = project.strip().upper()
    for keywords, candidate_ids in _ARCH_FALLBACK_IDS:
        if any(k in p_upper for k in keywords):
            for cid in candidate_ids:
                doc = await documents.get(cid)
                if doc is not None and _project_matches(project, _doc_project(doc)):
                    return doc

    all_docs = await _safe_all_docs(documents)
    candidates: list[Any] = []
    for doc in all_docs:
        sid = str(getattr(doc, "spec_id", "") or "")
        sid_up = sid.upper()
        if "GOTCHA" in sid_up or "GUARDRAIL" in sid_up or "EX-" in sid_up:
            continue
        if _project_matches(project, _doc_project(doc)):
            candidates.append(doc)
    if not candidates:
        return None
    candidates.sort(key=lambda d: str(getattr(d, "spec_id", "")))
    return candidates[0]
