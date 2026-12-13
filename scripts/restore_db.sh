#!/usr/bin/env bash
# DB 복원: 덤프 파일(scripts/backup_db.sh가 만든 custom 형식)로 compose의 DB 내용을 통째로 바꾼다.
#
# 사용: scripts/restore_db.sh <덤프 파일> [--yes]
#   --yes  확인 질문 없이 진행 (서버 이전 스크립트에서 사용)
# 환경변수: COMPOSE_FILE (기본 docker-compose.prod.yml)
#
# - 지금 DB에 있는 표는 지우고(--clean) 덤프 내용으로 다시 만든다.
# - 한 트랜잭션으로 실행한다. 중간에 실패하면 아무것도 바뀌지 않는다.
# - web이 떠 있으면 연결이 표를 잡고 있어 멈출 수 있으므로, web을 먼저 멈춰야 진행한다.
set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
dc() { docker compose -f "$COMPOSE_FILE" "$@"; }

file="${1:-}"
assume_yes="${2:-}"

if [ -z "$file" ] || [ ! -s "$file" ]; then
    echo "복원할 덤프 파일이 없거나 비어 있습니다: ${file:-<지정 안 함>}" >&2
    echo "사용: scripts/restore_db.sh <덤프 파일> [--yes]" >&2
    exit 1
fi
if [ -n "$assume_yes" ] && [ "$assume_yes" != "--yes" ]; then
    echo "알 수 없는 옵션: $assume_yes" >&2
    exit 2
fi

if [ -n "$(dc ps -q --status running web 2>/dev/null)" ]; then
    echo "web이 실행 중입니다. 먼저 멈추세요: docker compose -f $COMPOSE_FILE stop web" >&2
    exit 1
fi

echo "DB를 띄우고 준비될 때까지 기다립니다..."
dc up -d db < /dev/null > /dev/null
for _ in $(seq 1 60); do
    dc exec -T db sh -c 'pg_isready -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < /dev/null && break
    sleep 1
done

# 파일이 읽히는지 먼저 검사 (깨진 덤프로 기존 DB를 지우지 않게)
if ! dc exec -T db pg_restore --list < "$file" > /dev/null; then
    echo "덤프 파일을 읽을 수 없습니다: $file" >&2
    exit 1
fi

count_query="select 'auth_user' as t, count(*) from auth_user
union all select 'news_article', count(*) from news_article
union all select 'news_useractionlog', count(*) from news_useractionlog
union all select 'news_userprofile', count(*) from news_userprofile"
counts() {
    dc exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F " : " -c "$1" 2>/dev/null' _ "$count_query" < /dev/null || echo "(표 없음)"
}

echo
echo "== 복원 전 DB"
counts
echo
echo "덤프 파일: $file ($(du -h "$file" | cut -f1))"

if [ "$assume_yes" != "--yes" ]; then
    answer=""
    read -r -p "지금 DB 내용을 이 덤프로 바꿉니다. 계속하려면 RESTORE 를 입력하세요: " answer || true
    if [ "$answer" != "RESTORE" ]; then
        echo "취소했습니다."
        exit 1
    fi
fi

dc exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --single-transaction --exit-on-error' < "$file"

echo
echo "== 복원 후 DB"
counts
echo
echo "복원 완료. web을 띄우려면: docker compose -f $COMPOSE_FILE up -d"
