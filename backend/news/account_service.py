"""
내 데이터 내려받기·계정 삭제 ([기-6]).

개인정보처리방침의 "열람·삭제 권리"를 메일 요청 대신 사용자가 직접 할 수 있게 한다.
- 내려받기: 내가 저장한 기사, 읽기 기록, 계정 정보. 기사 본문과 벡터, API 토큰은 넣지 않는다.
- 삭제: 계정과 그 계정의 기사·읽기 기록·취향 벡터·토큰을 지운다 (외래 키 CASCADE).
  공용 데모 계정과 관리자 계정(RSS 공용 기사의 주인)은 지울 수 없다.
"""
from django.utils import timezone

from .access import is_demo_user
from .models import Article, DailyPage, UserActionLog, UserProfile

EXPORT_VERSION = 2   # 2: daily_pages(오늘의 지면) 추가


def _iso(dt):
    return dt.isoformat() if dt else None


def export_user_data(user):
    articles = Article.objects.filter(user=user).order_by("created_at").values(
        "id", "url", "title", "summary", "category", "article_type", "region", "status", "source",
        "entities", "created_at", "published_at",
    )
    logs = UserActionLog.objects.filter(user=user).order_by("timestamp").values(
        "article_url", "title", "action", "dwell_time", "scroll_depth", "region", "timestamp",
    )
    profile = UserProfile.objects.filter(user=user).first()
    return {
        "format": "news-node-knowledge/export",
        "version": EXPORT_VERSION,
        "exported_at": timezone.now().isoformat(),
        "account": {
            "username": user.username,
            "email": user.email,
            "date_joined": _iso(user.date_joined),
            "last_login": _iso(user.last_login),
        },
        "taste_profile": {
            "has_vector": bool(profile and profile.embedding_user is not None),
            "updated_at": _iso(profile.updated_at) if profile else None,
        },
        "articles": [
            {**a, "created_at": _iso(a["created_at"]), "published_at": _iso(a["published_at"])} for a in articles
        ],
        "reading_logs": [{**l, "timestamp": _iso(l["timestamp"])} for l in logs],
        "daily_pages": [
            {"date": p["date"].isoformat(), "region": p["region"], "link_choice": p["link_choice"],
             "linked_new": p["link_new__url"], "linked_mine": p["link_mine__url"],
             "question": p["question"], "line": p["line"], "about": p["remind_article__url"],
             "pick_choice": p["pick_choice"], "pick_a": p["pick_a__url"], "pick_b": p["pick_b__url"]}
            for p in DailyPage.objects.filter(user=user).order_by("date").values(
                "date", "region", "link_choice", "link_new__url", "link_mine__url", "question", "line",
                "remind_article__url", "pick_choice", "pick_a__url", "pick_b__url")
        ],
    }


def deletion_refusal(user):
    """지울 수 없는 계정이면 이유(문장)를, 지울 수 있으면 None을 돌려준다."""
    if is_demo_user(user):
        return "데모 계정은 여러 방문자가 함께 쓰는 계정이라 삭제할 수 없습니다."
    if user.is_staff or user.is_superuser:
        return "관리자 계정은 RSS 공용 기사의 주인이라 여기서 삭제할 수 없습니다."
    return None


def delete_user_account(user):
    """계정과 딸린 데이터를 지우고, 지운 개수를 돌려준다. 호출 전에 deletion_refusal()을 확인한다."""
    counts = {
        "articles": Article.objects.filter(user=user).count(),
        "reading_logs": UserActionLog.objects.filter(user=user).count(),
        "daily_pages": DailyPage.objects.filter(user=user).count(),
    }
    user.delete()   # Article·UserActionLog·UserProfile·DailyPage·Token 모두 CASCADE
    return counts
