"""
오늘의 지면: 하루 한 장을 서비스가 차려 놓고 사용자가 세 칸(연결·한 줄·고르기)을 채운다.

- 구성은 이미 있는 기능으로 만든다: 추천(recommend_mixed_portfolio), 오늘의 복습(review_past_knowledge),
  내 기사 중 가장 가까운 기사(벡터 거리). 새 GPT 호출은 없다(복습 질문은 하루 한 번, 그 함수가 캐시한다).
- 그날 처음 열 때 한 번 정하고 DailyPage에 저장한다. 다시 열어도 바뀌지 않는다.
- 데모 계정은 여러 방문자가 함께 쓰므로 저장하지 않는다(구성만 하루 동안 캐시, 채운 내용은 브라우저에만).
"""
import re
from datetime import timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone
from pgvector.django import CosineDistance

from .access import is_demo_user, my_articles, visible_articles
from .models import Article, DailyPage, UserActionLog
from .rag_service import recommend_mixed_portfolio, review_past_knowledge
from .recommendation import WEIGHT_SAVE, update_user_vector

LINE_MAX = 120
REGIONS = {Article.Region.KR, Article.Region.AU}
SLOTS = ('link_new', 'link_mine', 'remind_article', 'pick_a', 'pick_b')
DEMO_CACHE_SECONDS = 26 * 3600


class TodayError(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 입력 오류."""


def clean_region(region):
    return region if region in REGIONS else Article.Region.KR


def _nearest_of_mine(user, article):
    """내 기사 중 이 기사와 가장 가까운 것. 관계가 있는지는 사용자가 정한다."""
    if article is None or article.embedding is None:
        return None
    return (my_articles(user).exclude(id=article.id).filter(embedding__isnull=False)
            .annotate(distance=CosineDistance('embedding', article.embedding)).order_by('distance').first())


def compose(user, region):
    """오늘 지면에 올릴 기사와 질문을 고른다. {칸 이름: Article 또는 None, 'question': 글}"""
    ids = [r['id'] for r in recommend_mixed_portfolio(user, region=region, limit=3)]
    found = visible_articles(user).in_bulk(ids)
    recs = [found[i] for i in ids if i in found]

    parts = dict.fromkeys(SLOTS)
    parts['question'] = ''
    mine = _nearest_of_mine(user, recs[0]) if recs else None
    if mine:
        parts['link_new'], parts['link_mine'] = recs[0], mine
        recs = recs[1:]
    if len(recs) >= 2:
        parts['pick_a'], parts['pick_b'] = recs[0], recs[1]

    review = review_past_knowledge(user, region=region)
    if review.get('article'):
        parts['remind_article'] = review['article']
        # 복습 문구 앞의 "🧩 [퀴즈] " 같은 머리표는 지면에 싣지 않는다
        parts['question'] = re.sub(r'^[^\[\w]*\[[^\]]{1,12}\]\s*', '', review.get('comment') or '').strip()
    return parts


def get_page(user, region):
    """오늘의 지면(없으면 만든다). 데모 계정은 저장하지 않은 객체를 돌려준다."""
    region, today = clean_region(region), timezone.localdate()
    if is_demo_user(user):
        key = f"today-demo:{region}:{today.isoformat()}"
        saved = cache.get(key)
        if saved is None:
            parts = compose(user, region)
            saved = {k: (parts[k].id if parts[k] else None) for k in SLOTS} | {'question': parts['question']}
            cache.set(key, saved, DEMO_CACHE_SECONDS)
        found = visible_articles(user).in_bulk([v for k, v in saved.items() if k in SLOTS and v])
        return DailyPage(user=user, region=region, date=today, question=saved['question'],
                         **{k: found.get(saved[k]) for k in SLOTS})

    page = DailyPage.objects.filter(user=user, region=region, date=today).first()
    if page:
        return page
    parts = compose(user, region)
    try:
        with transaction.atomic():
            return DailyPage.objects.create(user=user, region=region, date=today, **parts)
    except IntegrityError:          # 두 탭이 동시에 열었을 때: 먼저 만들어진 것을 쓴다
        return DailyPage.objects.get(user=user, region=region, date=today)


def fill(user, region, link=None, line=None, pick=None):
    """
    칸을 채운다. 연결과 한 줄은 고칠 수 있고, 고르기는 한 번 정하면 바꾸지 못한다
    (고른 기사는 내 서재에 들어가고 취향에 반영되기 때문).
    """
    if is_demo_user(user):
        return get_page(user, region)           # 데모는 저장하지 않는다
    page = get_page(user, region)

    if link is not None:
        if link not in DailyPage.LinkChoice.values or not (page.link_new_id and page.link_mine_id):
            raise TodayError("연결할 기사가 없습니다.")
        page.link_choice = link
    if line is not None:
        text = re.sub(r'\s+', ' ', str(line)).strip()
        if len(text) > LINE_MAX:
            raise TodayError(f"한 줄은 {LINE_MAX}자까지 쓸 수 있습니다.")
        if not page.remind_article_id:
            raise TodayError("오늘은 한 줄을 쓸 기사가 없습니다.")
        page.line = text
    if pick is not None and pick != page.pick_choice:
        if pick not in DailyPage.PickChoice.values or not (page.pick_a_id and page.pick_b_id):
            raise TodayError("고를 기사가 없습니다.")
        if page.pick_choice:
            raise TodayError("오늘은 이미 골랐습니다.")
        page.pick_choice = pick
        chosen = {DailyPage.PickChoice.A: page.pick_a, DailyPage.PickChoice.B: page.pick_b}.get(pick)
        if chosen:
            _keep(user, chosen, page.region)
    page.save()
    return page


def _keep(user, article, region):
    """고른 기사를 내 서재에 넣는다: 저장 로그를 남기고(→ my_articles에 들어감) 취향 벡터에 반영한다."""
    UserActionLog.objects.create(
        user=user, article=article, article_url=article.url, action=UserActionLog.ActionType.SAVE,
        region=region, title=article.title[:500], category=article.category, is_valid_view=True,
    )
    if article.embedding is not None:
        update_user_vector(user, article.embedding, weight=WEIGHT_SAVE)


def _article(article, mine):
    if article is None:
        return None
    return {
        "id": article.id, "title": article.title, "url": article.url, "summary": article.summary or "",
        "thumbnail": article.thumbnail_url or "", "date": article.created_at.strftime('%Y-%m-%d'), "mine": mine,
    }


def _week(user, region, today):
    monday = today - timedelta(days=today.weekday())
    pages = {}
    if not is_demo_user(user):
        pages = {p.date: p for p in DailyPage.objects.filter(user=user, region=region, date__gte=monday, date__lte=today)}
    days = []
    for i in range(7):
        day, p = monday + timedelta(days=i), pages.get(monday + timedelta(days=i))
        days.append({"date": day.isoformat(), "today": day == today, "link": bool(p and p.link_choice),
                     "line": bool(p and p.line), "pick": bool(p and p.pick_choice)})
    return days


def serialize(page):
    user, demo = page.user, is_demo_user(page.user)
    has_link, has_remind, has_pick = bool(page.link_new_id and page.link_mine_id), bool(page.remind_article_id), bool(page.pick_a_id and page.pick_b_id)
    done = ((not has_link or bool(page.link_choice)) and (not has_remind or bool(page.line))
            and (not has_pick or bool(page.pick_choice)) and (has_link or has_remind or has_pick))
    return {
        "date": page.date.isoformat(),
        "region": page.region,
        "issue": 1 if demo else DailyPage.objects.filter(user=user, region=page.region, date__lte=page.date).count(),
        "persist": not demo,
        "link": {"new": _article(page.link_new, False), "mine": _article(page.link_mine, True),
                 "choice": page.link_choice} if has_link else None,
        "remind": {"article": _article(page.remind_article, True), "question": page.question,
                   "line": page.line, "max": LINE_MAX} if has_remind else None,
        "pick": {"a": _article(page.pick_a, False), "b": _article(page.pick_b, False),
                 "choice": page.pick_choice} if has_pick else None,
        "week": _week(user, page.region, page.date),
        "done": done,
    }
