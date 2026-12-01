#!/bin/bash
# Back up the worklog (agent progress) to docs/worklog/worklog.jsonl: the one table not rebuilt from knowledge/.
# Note: docs/worklog/ is gitignored as local operational state (use LaunchAgent for periodic snapshots).
# Restore: docker exec -i kb-backend python -m scripts.worklog_backup restore < docs/worklog/worklog.jsonl
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:${HOME}/.local/bin:${PATH}"

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$DIR/docs/worklog/worklog.jsonl"
mkdir -p "$(dirname "$OUT")"

if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -q "^kb-backend$"; then
  docker exec kb-backend python -m scripts.worklog_backup export > "$OUT.tmp"
elif [ -x "$DIR/backend/.venv/bin/python" ]; then
  if [ -f "$DIR/.env" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$DIR/.env"
    set +a
  fi
  export POSTGRES_URL="postgresql://${PG_USER:-kb_user}:${PG_PASSWORD:-kb_secret_password_2026}@127.0.0.1:${PG_PORT:-5434}/${PG_DATABASE:-knowledge_db}"
  export POSTGRES_SCHEMA=public
  export PROJECTS_CONFIG="$DIR/config/projects.json"
  (cd "$DIR/backend" && "$DIR/backend/.venv/bin/python" -m scripts.worklog_backup export) > "$OUT.tmp"
else
  echo "error: neither kb-backend container nor backend/.venv is available" >&2
  exit 1
fi

# fewer entries than the last backup means a reset database: keep the backup (FORCE=1 to replace it anyway)
if [ -f "$OUT" ] && [ "$(wc -l < "$OUT.tmp")" -lt "$(wc -l < "$OUT")" ] && [ "${FORCE:-0}" != "1" ]; then
  rm -f "$OUT.tmp"
  echo "refused: the database has fewer worklog entries than ${OUT#"$DIR/"}; restore it first, or FORCE=1" >&2
  exit 1
fi
mv "$OUT.tmp" "$OUT"
echo "worklog: $(wc -l < "$OUT" | tr -d ' ') entries -> ${OUT#"$DIR/"}"
