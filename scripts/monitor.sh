#!/usr/bin/env bash
# 서버 점검 결과를 Healthchecks.io에 알린다 ([기-8]). 실패 신호가 가거나 신호가 끊기면 이메일이 온다.
#
#   scripts/monitor.sh site     사이트 접속: 서버·DB 멈춤, 도메인 정지, 인증서 오류   (5분마다)
#   scripts/monitor.sh errors   web 로그의 ERROR 개수                                  (1시간마다)
#   scripts/monitor.sh backup   scripts/backup_db.sh를 실행하고 결과를 알림            (매일)
#   scripts/monitor.sh daily    OpenAI 호출, 디스크, 인증서·도메인 만료                 (매일)
#
# 설정: ~/news_monitor.env (권한 600, git에 넣지 않음. 저장소가 공개라 키를 여기 적지 않는다)
#   PING_KEY=...   Healthchecks.io 프로젝트의 Ping Key. 없으면 결과를 화면에만 보여 준다
# 신호 이름(slug): news-site, news-errors, news-backup, news-daily
#
# 밖으로 보내는 것은 점검 이름·성공 여부·숫자뿐이다. 로그 내용이나 오류 문장은 보내지 않는다.
# 종료 코드: 0 정상, 1 점검 실패, 2 신호를 보내지 못함, 64 점검 이름이 틀림
set -uo pipefail

cd "$(dirname "$0")/.." || exit 64

MONITOR_ENV="${MONITOR_ENV:-$HOME/news_monitor.env}"
# shellcheck disable=SC1090
[ -f "$MONITOR_ENV" ] && . "$MONITOR_ENV"

PING_KEY="${PING_KEY:-}"
SITE_URL="${SITE_URL:-https://news.young-dev.link}"
DOMAIN="${DOMAIN:-young-dev.link}"                 # 만료일을 볼 등록 도메인
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
ERROR_WINDOW="${ERROR_WINDOW:-61m}"                # 1시간마다 돌므로 조금 겹치게
RETRY_DELAY="${RETRY_DELAY:-5}"                      # 사이트 점검을 다시 시도하기 전 기다리는 초
DISK_MAX_PERCENT="${DISK_MAX_PERCENT:-85}"
CERT_MIN_DAYS="${CERT_MIN_DAYS:-14}"
DOMAIN_MIN_DAYS="${DOMAIN_MIN_DAYS:-30}"

report=""
status=0
ok()   { report+="[OK] $*"$'\n'; }
bad()  { report+="[FAIL] $*"$'\n'; status=1; }

check_site() {
    local code rc try
    # 재시작(약 4초)이나 짧은 끊김은 다시 시도해서 넘긴다. curl의 --retry는 쓰지 않는다:
    # 시간 초과 뒤 다른 오류로 끝나면 종료 코드가 0이 되는 경우가 있었다 (curl 8.14.1, 2026-12-28)
    for try in 1 2 3; do
        code="$(curl -fsS -o /dev/null -w '%{http_code}' -m 10 "$SITE_URL/api/news/health/" 2> /dev/null)"
        rc=$?
        [ "$rc" -eq 0 ] && [ "$code" = 200 ] && { ok "사이트 응답 200"; return; }
        [ "$try" -lt 3 ] && sleep "$RETRY_DELAY"
    done
    case "$rc" in
        6)     bad "사이트: 도메인을 찾지 못함" ;;
        7|28)  bad "사이트: 접속되지 않음" ;;
        0|22)  bad "사이트: 오류 응답 $code" ;;
        35|60) bad "사이트: 인증서 오류" ;;
        *)     bad "사이트: 확인 실패 (curl $rc)" ;;
    esac
}

check_errors() {
    local logs count
    if ! logs="$(docker compose -f "$COMPOSE_FILE" logs web --no-log-prefix --since "$ERROR_WINDOW" 2>&1)"; then
        bad "서버 로그를 읽지 못함"
        return
    fi
    # Django 형식 "[시각] ERROR 이름: ..." 과 gunicorn 형식 "[시각] [번호] [ERROR] ..."
    count="$(grep -cE '^\[[^]]+\] (\[[0-9]+\] \[)?(ERROR|CRITICAL)\b' <<< "$logs")"
    if [ "$count" -eq 0 ]; then ok "서버 오류 0건"; else bad "서버 오류 ${count}건 (최근 $ERROR_WINDOW)"; fi
}

check_backup() {
    if scripts/backup_db.sh; then ok "DB 백업"; else bad "DB 백업 실패 (서버의 backup.log 확인)"; fi
}

check_daily() {
    local out names used host days
    # 종합 점검: 설정, DB, 마이그레이션, OpenAI 대화·임베딩 실제 호출. 실패한 항목 이름만 알린다
    if out="$(docker compose -f "$COMPOSE_FILE" exec -T web python backend/manage.py healthcheck --quick --openai < /dev/null 2>&1)"; then
        ok "종합 점검"
    else
        names="$(sed -nE 's/^\[FAIL\] ([^:]+):.*/\1/p' <<< "$out" | paste -sd, -)"
        bad "종합 점검: ${names:-실행되지 않음}"
    fi

    used="$(df -P / | awk 'NR==2 {sub("%", "", $5); print $5}')"
    if [ "${used:-100}" -lt "$DISK_MAX_PERCENT" ]; then ok "디스크 ${used}%"; else bad "디스크 ${used:-?}% 사용"; fi

    host="${SITE_URL#https://}"
    if [ "$host" != "$SITE_URL" ]; then            # http 주소(로컬)는 인증서가 없다
        host="${host%%/*}"
        if openssl s_client -connect "$host:443" -servername "$host" < /dev/null 2> /dev/null \
            | openssl x509 -noout -checkend "$((CERT_MIN_DAYS * 86400))" > /dev/null 2>&1; then
            ok "인증서 ${CERT_MIN_DAYS}일 이상 남음"
        else
            bad "인증서가 ${CERT_MIN_DAYS}일 안에 만료되거나 확인하지 못함"
        fi
    fi

    days="$(curl -fsSL -m 20 --retry 3 "https://rdap.org/domain/$DOMAIN" 2> /dev/null | python3 -I -c '
import json, sys
from datetime import datetime, timezone
date = next(e["eventDate"] for e in json.load(sys.stdin)["events"] if e["eventAction"] == "expiration")
print((datetime.strptime(date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)).days)' 2> /dev/null)"
    if [ -z "$days" ]; then bad "도메인 만료일을 확인하지 못함"
    elif [ "$days" -lt "$DOMAIN_MIN_DAYS" ]; then bad "도메인 만료까지 ${days}일"
    else ok "도메인 만료까지 ${days}일"; fi
}

send_ping() {
    local url reply
    url="https://hc-ping.com/$PING_KEY/news-$1"
    [ "$status" -eq 0 ] || url="$url/fail"
    reply="$(curl -fsS -m 10 --retry 3 --data-raw "$report" "$url" 2> /dev/null)"
    # 이름이 틀려도 200으로 "OK (not found)"가 올 수 있어 본문까지 확인한다
    [ "$reply" = "OK" ] && return
    echo "[$(date '+%F %T')] 신호를 보내지 못함: news-$1 (${reply:-응답 없음})" >&2
    return 1
}

check="${1:-}"
case "$check" in
    site|errors|backup|daily) "check_$check" ;;
    *) echo "사용법: $0 site|errors|backup|daily" >&2; exit 64 ;;
esac

# cron 로그가 쌓이지 않게, 5분·1시간마다 도는 점검은 문제가 있을 때만 적는다
if [ "$status" -ne 0 ] || [ -z "$PING_KEY" ] || [ -t 1 ] || [ "$check" = backup ] || [ "$check" = daily ]; then
    printf '%s' "$report" | sed "s/^/[$(date '+%F %T')] $check /"
fi
if [ -z "$PING_KEY" ]; then
    echo "PING_KEY가 없어 신호는 보내지 않음 ($MONITOR_ENV)"
    exit "$status"
fi
send_ping "$check" || exit 2
exit "$status"
