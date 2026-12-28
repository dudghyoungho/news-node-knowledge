import logging

from django.db import connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

logger = logging.getLogger(__name__)


@never_cache
@require_safe
def health(request):
    """
    점검용 주소 ([기-8], scripts/monitor.sh가 5분마다 부름). 로그인 없이 열리므로 상태만 알린다.
    첫 화면은 DB를 읽지 않아 DB가 멈춰도 200이다. 여기서는 DB에 짧은 질의를 한 번 보낸다.
    """
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception:
        logger.exception("점검 실패: DB에 연결할 수 없음")
        return JsonResponse({"status": "error"}, status=503)
    return JsonResponse({"status": "ok"})
