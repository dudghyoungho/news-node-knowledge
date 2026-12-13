#!/usr/bin/env bash
# 서버 이전 2/2 (새 서버에서 실행): export_state.sh가 만든 파일을 풀고 DB를 복원한다.
#
# 사용: scripts/import_state.sh <news_state_*.tar> [--yes]
#   --yes  DB 복원 확인 질문을 건너뛴다
# 환경변수: COMPOSE_FILE (기본 docker-compose.prod.yml), BACKUP_DIR (덤프 사본 보관, 기본 ~/backups)
#
# 하는 일
#   1. .env를 놓는다. 이미 있으면 이전 파일과 내용이 같을 때만 그대로 쓴다(중간에 실패한 뒤 다시 실행하는 경우).
#   2. db를 띄워 덤프를 복원한다 (scripts/restore_db.sh).
#   3. data/, letsencrypt/ 를 푼다. 이미 있고 비어 있지 않으면 덮어쓰지 않고 멈춘다.
# web과 NPM은 띄우지 않는다. 확인한 뒤 직접 `docker compose -f ... up -d` 한다.
set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
SUDO="${SUDO-sudo}"   # root로 실행하거나 시험할 때는 SUDO= 로 비운다

archive="${1:-}"
assume_yes="${2:-}"
if [ -z "$archive" ] || [ ! -s "$archive" ]; then
    echo "이전 파일이 없습니다: ${archive:-<지정 안 함>}" >&2
    echo "사용: scripts/import_state.sh <news_state_*.tar> [--yes]" >&2
    exit 1
fi

for d in data letsencrypt; do
    if [ -e "$d" ] && [ -n "$(ls -A "$d" 2>/dev/null)" ]; then
        echo "$d/ 가 이미 있고 비어 있지 않습니다. 옮겨 두고 다시 실행하세요: $SUDO mv $d $d.old" >&2
        exit 1
    fi
done

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
tar -C "$tmp" -xf "$archive"
src="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d -name 'news_state_*' | head -1)"
dump="$(find "$src" -maxdepth 1 -name 'news_db_*.dump' | head -1)"
if [ -z "$src" ] || [ ! -s "$src/env" ] || [ ! -s "$src/npm.tar.gz" ] || [ -z "$dump" ]; then
    echo "이전 파일 구성이 맞지 않습니다 (env, npm.tar.gz, news_db_*.dump 필요)" >&2
    exit 1
fi

echo "1) .env 놓기"
if [ -e .env ]; then
    if cmp -s .env "$src/env"; then
        echo "이미 같은 .env가 있어 그대로 씀"
    else
        echo ".env가 이미 있고 내용이 다릅니다. 덮어쓰지 않습니다. 옮겨 두고 다시 실행하세요: mv .env .env.old" >&2
        exit 1
    fi
else
    install -m 600 "$src/env" .env
fi

echo "2) DB 복원"
COMPOSE_FILE="$COMPOSE_FILE" scripts/restore_db.sh "$dump" $assume_yes

echo "3) NPM 설정·인증서 풀기 (소유자·권한 유지)"
$SUDO tar -xzpf "$src/npm.tar.gz"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
cp "$dump" "$BACKUP_DIR/"
echo
echo "가져오기 완료. 덤프 사본: $BACKUP_DIR/$(basename "$dump")"
echo "다음: docker compose -f $COMPOSE_FILE up -d  →  로그 확인"
