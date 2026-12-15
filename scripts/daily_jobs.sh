#!/usr/bin/env bash
# 매일 데이터 작업 ([기-1], [버-6]): RSS 수집(GPT 분류 상한) → 임베딩이 빠진 기사 채우기
#
# cron 예시 (서버 시간대 UTC 기준. 19:00 UTC = 한국 04:00, DB 백업(03:30) 뒤):
#   0 19 * * * $HOME/news-node-knowledge/scripts/daily_jobs.sh >> $HOME/logs/daily_jobs.log 2>&1
#
# 환경변수 (모두 선택)
#   RSS_MAX_NEW   한 번에 GPT로 분류할 새 기사 수 상한 (기본 300, gpt-4o-mini 기준 하루 약 $0.1)
#   COMPOSE_FILE  compose 파일 (기본 docker-compose.prod.yml)
#
# - 저장 직후 백그라운드 스레드가 임베딩을 못 만들고 사라진 기사도 여기서 다시 채워진다([버-6]).
# - vectorize는 OpenAI 임베딩 API로 100개씩 변환한다(text-embedding-3-large, 하루 300개면 몇 센트). 예전 모델 벡터도 바꾼다.
# - 같은 작업이 겹쳐 돌지 않게 잠금을 건다. 한 단계가 실패해도 다음 단계는 돌고, 하나라도 실패하면 종료 코드 1.
set -uo pipefail

cd "$(dirname "$0")/.."

RSS_MAX_NEW="${RSS_MAX_NEW:-300}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
LOCK_FILE="${LOCK_FILE:-/tmp/news_daily_jobs.lock}"

log() { echo "[$(date '+%F %T')] $*"; }
manage() { docker compose -f "$COMPOSE_FILE" exec -T web python backend/manage.py "$@" < /dev/null; }

if command -v flock > /dev/null; then
    exec 9> "$LOCK_FILE"
    if ! flock -n 9; then
        log "이전 작업이 아직 돌고 있어 건너뜀"
        exit 0
    fi
fi

status=0
log "시작 (RSS 상한 ${RSS_MAX_NEW}건)"

if manage collect_rss --max-new "$RSS_MAX_NEW"; then
    log "RSS 수집 끝"
else
    log "실패: RSS 수집"
    status=1
fi

if manage vectorize_articles; then
    log "임베딩 채우기 끝"
else
    log "실패: 임베딩 채우기"
    status=1
fi

log "종료 (status=$status)"
exit "$status"
