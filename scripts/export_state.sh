#!/usr/bin/env bash
# 서버 이전 1/2 (옛 서버에서 실행): 옮길 것을 파일 하나로 묶는다.
#   - DB 덤프 (scripts/backup_db.sh로 만들고 검사)
#   - .env (비밀 값)
#   - data/, letsencrypt/ (Nginx Proxy Manager 설정과 HTTPS 인증서, root 소유라 sudo로 묶음)
#
# 사용: scripts/export_state.sh [--stop-web]
#   --stop-web  덤프 전에 web을 멈춘다. 전환 당일에 써서 이후 데이터가 새로 쌓이지 않게 한다.
#               (리허설 때는 빼고 실행. 서비스는 계속 돈다)
# 환경변수: OUT_DIR (기본 ~/migration), COMPOSE_FILE (기본 docker-compose.prod.yml)
#
# 결과: $OUT_DIR/news_state_<날짜_시각>.tar (권한 600) 와 sha256 값.
#       새 서버로 옮긴 뒤 scripts/import_state.sh 로 푼다.
#       이 파일에는 비밀 키와 사용자 정보가 들어 있다. 옮긴 뒤에는 지운다.
set -euo pipefail

cd "$(dirname "$0")/.."

OUT_DIR="${OUT_DIR:-$HOME/migration}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
SUDO="${SUDO-sudo}"   # root로 실행하거나 시험할 때는 SUDO= 로 비운다

stop_web=0
case "${1:-}" in
    --stop-web) stop_web=1 ;;
    "") ;;
    *) echo "알 수 없는 옵션: $1" >&2; exit 2 ;;
esac

for f in .env data letsencrypt; do
    if [ ! -e "$f" ]; then
        echo "옮길 대상이 없습니다: $f (프로젝트 폴더에서 실행했는지 확인)" >&2
        exit 1
    fi
done

log() { echo "[$(date '+%F %T')] $*"; }
sha256() { if command -v sha256sum > /dev/null; then sha256sum "$@"; else shasum -a 256 "$@"; fi; }

mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR"
name="news_state_$(date +%F_%H%M%S)"
work="$OUT_DIR/$name"
mkdir "$work"
trap 'rm -rf "$work"' EXIT

if [ "$stop_web" = 1 ]; then
    log "web을 멈춥니다 (이 시점부터 사이트는 502)"
    docker compose -f "$COMPOSE_FILE" stop web
fi

log "DB 덤프"
BACKUP_DIR="$work" COMPOSE_FILE="$COMPOSE_FILE" scripts/backup_db.sh

log ".env 복사"
install -m 600 .env "$work/env"

log "NPM 설정·인증서 묶기 (소유자·권한 유지)"
$SUDO tar -czpf "$work/npm.tar.gz" data letsencrypt
$SUDO chown "$(id -u):$(id -g)" "$work/npm.tar.gz"

tar -C "$OUT_DIR" -cf "$OUT_DIR/$name.tar" "$name"
chmod 600 "$OUT_DIR/$name.tar"

log "완료: $OUT_DIR/$name.tar ($(du -h "$OUT_DIR/$name.tar" | cut -f1))"
echo
echo "새 서버에서 같은 값이 나오는지 확인하세요 (전송 중 손상 확인):"
sha256 "$OUT_DIR/$name.tar"
if [ "$stop_web" = 1 ]; then
    echo
    echo "web은 멈춘 상태입니다. 이전을 취소하려면: docker compose -f $COMPOSE_FILE start web"
fi
