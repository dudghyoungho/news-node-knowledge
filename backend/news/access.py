# backend/news/access.py
"""
사용자가 볼 수 있는 기사 범위.

- 내가 저장한 기사 (source=USER, user=나)
- RSS로 수집한 공용 기사 (source=RSS, 관리자 소유)

다른 사용자가 저장한 기사는 개인 서재이므로 조회·추천·Bridge 후보 어디에도 쓰지 않는다.
기사를 id나 url로 찾거나 후보군을 만들 때는 Article.objects 대신 이 함수를 쓴다.
"""
import secrets

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Q

from .models import Article, UserActionLog


def visible_articles(user):
    return Article.objects.filter(Q(user=user) | Q(source=Article.Source.RSS_CRAWLED))


def my_articles(user, seen_ids=None):
    """
    "내 기사": 내가 저장한 기사 + 내가 정독·저장한 공용 RSS 기사. 그래프와 서재 검색이 같은 기준을 쓴다.
    요약만 하고 저장하지 않은 기사(PENDING)와 남의 개인 기사는 들어가지 않는다.
    """
    if seen_ids is None:
        seen_ids = UserActionLog.seen_article_ids(user)
    return Article.objects.filter(
        Q(user=user, status=Article.Status.SAVED) | Q(id__in=seen_ids, source=Article.Source.RSS_CRAWLED)
    )


# 데모 계정: 랜딩 "View Live Demo"와 확장의 데모 로그인이 공유하는 계정
DEMO_USERNAME = 'demo_guest'


def is_demo_user(user):
    return bool(user) and getattr(user, 'username', None) == DEMO_USERNAME


# ---------------------------------------------------------------------------
# 대시보드 진입용 일회용 코드 ([보-5])
# ---------------------------------------------------------------------------
# 예전에는 확장·랜딩이 /dashboard/?token=<영구 API 토큰>으로 열었다. 서버가 바로 주소에서 지우지만,
# 그 한 번의 요청이 브라우저 기록과 프록시(NPM) 접근 로그에 영구 토큰으로 남는다.
# 이제는 토큰으로 60초짜리 일회용 코드를 받아 ?code=로 연다. 기록에 남아도 이미 쓴 코드라 쓸모가 없다.
# 코드는 settings.CACHES(프로세스 메모리)에 둔다. gunicorn 워커 1개 전제 (호출 제한과 같음).
DASHBOARD_CODE_SECONDS = 60


def issue_dashboard_code(user):
    code = secrets.token_urlsafe(24)
    cache.set(f"dashcode:{code}", user.pk, DASHBOARD_CODE_SECONDS)
    return code


def redeem_dashboard_code(code):
    """코드를 한 번만 쓸 수 있게 지우고, 주인 사용자를 돌려준다. 없거나 만료·이미 사용이면 None."""
    if not code or len(code) > 100:
        return None
    key = f"dashcode:{code}"
    user_id = cache.get(key)
    if user_id is None:
        return None
    cache.delete(key)
    return get_user_model().objects.filter(pk=user_id, is_active=True).first()
