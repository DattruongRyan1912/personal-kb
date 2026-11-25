# Personal-KB — Project Agent Instructions

> Tài liệu cấu hình cục bộ cho `Personal-KB` (Python 3.11 / FastAPI / MCP / PostgreSQL pgvector / Next.js).
> Áp dụng cho mọi runtime (Claude, Gemini, Codex, Kiro). Quy tắc toàn cục nằm tại `~/.agents/GLOBAL.md` — không chép lặp vào file này.

## 1. Stack & Lệnh Kiểm Chứng Thực Tế

- **Stack:** Python (uv) + FastAPI + MCP Server (host `.venv`) + PostgreSQL (`pgvector:pg17`, `:5434`) + Redis (`:6380`) + Reranker (`:8081`) + Next.js (`frontend/`).
- **Full Test Suite (Backend & Hooks):** `uv run --directory backend pytest -q`
- **Lint (Backend):** `uv run --directory backend ruff check .`
- **Health Check Hạ tầng:** `python3 scripts/doctor.py` *(Agent được cấp quyền tự chạy `docker start kb-backend` khi `:8000` tắt; không cần bật `kb-frontend`.)*
- **Kiểm tra Hook (Python 3.9 stdlib):**
  - `/usr/bin/python3 scripts/project_brief.py --runtime agy --cwd "$PWD"`
  - `/usr/bin/python3 scripts/worklog_guard.py < /dev/null`
  - `/usr/bin/python3 scripts/guardrail_pretool.py < /dev/null`
- **Frontend:** `cd frontend && npm run build && npm run lint`

## 2. CodeGraph-First Protocol

- Ưu tiên `kb_code_search` $\rightarrow$ `kb_code_node` $\rightarrow$ `kb_code_callers` với `project_path="/Users/ryantruong/Project/personal-kb"` trước khi grep rộng.
- Sau khi tạo file mới hoặc refactor lớn, chạy `kb_code_index(project_path="/Users/ryantruong/Project/personal-kb")` (hoặc `pkb index-code .`).

## 3. Ràng Buộc Kỹ Thuật Đặc Thù (`knowledge/PKB-GOTCHAS.md`)

- **Host Hooks phải chạy trên `/usr/bin/python3` (Python 3.9, stdlib-only):** Mọi script trong `scripts/project_brief.py`, `scripts/worklog_guard.py`, `scripts/guardrail_pretool.py`, `integrations/agy-brief-plugin/inject.py` KHÔNG được import package bên ngoài hay dùng cú pháp >3.9 chưa có guard (`project_brief.py` cấm `from __future__ import annotations` do `@dataclass` + `exec_module`).
- **Đồng bộ `search_cases.json` (`NC-PKB-036`):** Thêm hoặc đồng bộ spec mới vào `knowledge/` bắt buộc bổ sung case có khóa `"want"` vào `backend/scripts/search_cases.json` và giữ `test_eval_search.py` xanh 100%.
- **Unique `id:` & Không trùng `NC-*` (`NC-PKB-034`, `NC-PKB-036`):** Mỗi tài liệu trong `knowledge/` phải có frontmatter `id:` duy nhất; scan số `NC-*-XXX` lớn nhất trước khi thêm mục mới; commit gọn để `scripts/auto_ingest_hook.sh` đồng bộ Vector DB.
- **Lõi truy xuất Reflective/Cognitive (`NC-PKB-038`):** Dùng chung `backend/personal_kb/services/reflective_memory.py` cho `recall_guardrails`, `recall_exemplar` và `CognitiveRouter`; sắp xếp ưu tiên theo mã `NC-*/GOTCHA-*` mới nhất kèm mục lục 1 dòng; không fallback exemplar khác ngôn ngữ.
- **Không phụ thuộc đơn lẻ HTTP `:8000` trong hooks (`NC-PKB-025`, `NC-PKB-040`):** Đọc/ghi worklog trong `project_brief.py` và `worklog_guard.py` phải có nhánh `kb-postgres:5434` và cảnh báo `KB Health` khi `:8000/health` không phản hồi; `project_brief.py` tự kích hoạt nền `docker start kb-backend` (không bật `kb-frontend`).
