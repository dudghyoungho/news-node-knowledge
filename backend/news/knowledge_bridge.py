"""
Knowledge Bridge: 기사 상세 창에서 현재 기사 옆에 놓는 두 기사(발단 칸, 검증 칸)를 고른다.

- 고르는 기준은 벡터 거리와 개체명 겹침뿐이다. 그래서 설명 문장은 두 기사가 '함께 다루는 것'만 말하고,
  한 기사가 다른 기사의 원인·결과·배경이라고 단정하지 않는다 (docs/DIRECTION.md 원칙 9).
- 날짜는 발행일(published_at)을 먼저 쓰고, 모르면 수집·저장 시각(created_at)을 쓴다. 어느 쪽인지 응답의
  date_source('published' / 'collected')에 싣는다. 두 기사 모두 발행일을 알 때만 '앞선 기사'라고 부른다.
"""
import logging
from datetime import timedelta

from django.db.models.functions import Coalesce
from pgvector.django import CosineDistance

# UserActionLog를 포함하여 필요한 모델 임포트
from .models import Article, UserActionLog
from .access import visible_articles
from .ai_service import BRIDGE_CANDIDATE_MAX_DISTANCE, BRIDGE_STRICT_MAX_DISTANCE, get_completion_cached

logger = logging.getLogger(__name__)

WHEN = Coalesce('published_at', 'created_at')      # 기사 날짜: 발행일, 모르면 수집·저장 시각
ORIGIN_WINDOW_DAYS = 90


def article_when(article):
    return article.published_at or article.created_at


def date_fields(article):
    """응답에 싣는 날짜와 그 출처."""
    return {"date": article_when(article).strftime('%Y-%m-%d'),
            "date_source": "published" if article.published_at else "collected"}


# [Helper] 교집합 추출 (유지)
def calculate_real_matches(anchor, target):
    if not anchor or not target:
        return []
    if not anchor.entities or not target.entities:
        return []
    
    matches = set()
    for label in ['PERSON', 'ORG', 'GPE']:
        a_vals = set(anchor.entities.get(label, []))
        t_vals = set(target.entities.get(label, []))
        matches.update(a_vals & t_vals) 
    return list(matches)[:3]

def get_knowledge_bridge(user, current_article_id, region='KR'):
    # 1. 사용자 데이터 조회
    user_article_ids = UserActionLog.seen_article_ids(user)
    
    authored_ids = list(Article.objects.filter(user=user).values_list('id', flat=True))
    combined_user_ids = list(set(user_article_ids + authored_ids))

    try:
        # 내 기사 또는 RSS 공용 기사만 기준으로 삼을 수 있음 (남의 기사 id면 None)
        anchor = visible_articles(user).get(id=current_article_id)
    except Article.DoesNotExist:
        return None

    # 2. Slot A (Origin) 실행 - 배경 지식
    slot_a = get_slot_a_origin(user, anchor, region, combined_user_ids)
    
    # 3. 중복 방지 (Anchor + Slot A 제외)
    exclude_ids = [anchor.id]
    if slot_a and slot_a.get('article'):
        exclude_ids.append(slot_a['article']['id'])

    # 4. Slot B (Verdict) 실행 - 검증/대조
    slot_b = get_slot_b_verdict(user, anchor, region, combined_user_ids, exclude_ids)
    
    return {
        "anchor": {
            "title": anchor.title,
            "summary": anchor.summary,
            **date_fields(anchor),
            "category": anchor.category or "General"
        },
        "slot_a": slot_a,
        "slot_b": slot_b
    }

# =========================================================
# Slot A: [The Origin] 앞선 관련 기사 찾기 (인과는 말하지 않는다)
# =========================================================
def get_slot_a_origin(user, anchor, region, combined_user_ids):

    anchor_when = article_when(anchor)

    # 1. 현재 기사보다 앞선 기사만 후보다 (내 기사 + RSS 공용 기사). 날짜는 발행일 우선.
    earlier = visible_articles(user).annotate(when=WHEN).filter(
        region=region,
        when__lt=anchor_when,
        embedding__isnull=False
    ).exclude(id=anchor.id)

    # 2. 최근 90일 안에서 먼저 찾고, 없으면 더 오래된 기사까지 본다.
    #    (예전에는 여기서 전체 기사로 넓혀, 현재 기사보다 나중 기사가 '과거 기사'로 나갈 수 있었다)
    candidates = earlier.filter(when__gte=anchor_when - timedelta(days=ORIGIN_WINDOW_DAYS))
    if not candidates.exists():
        candidates = earlier

    if not candidates.exists():
        return None

    # 벡터 검색
    top_candidates = candidates.annotate(
        distance=CosineDistance('embedding', anchor.embedding)
    ).order_by('distance')[:5] # [변경] 상위 5개 가져옴

    final_target = None

    for cand in top_candidates:
        # 3-1. 거리 체크
        if cand.distance is None or cand.distance > BRIDGE_CANDIDATE_MAX_DISTANCE:
            continue

        # 3-2. 엔티티 교집합 확인 (calculate_real_matches 함수 재사용)
        # matches 리스트가 비어있지 않으면(공통 키워드가 있으면) 합격
        matches = calculate_real_matches(anchor, cand)
        
        # [Soft News] 스포츠/연예는 엔티티 일치가 더 중요함
        if anchor.category in ['Sports', 'Entertainment']:
            if len(matches) > 0:
                final_target = cand
                break # 찾았으면 루프 종료
        else:
            # 정치/사회는 엔티티가 달라도 주제가 같으면(벡터 유사도 높으면) 의미 있을 수 있음
            # 하지만 여기서는 안전하게 엔티티 있으면 우선 선택, 없으면 가장 가까운 놈
            if len(matches) > 0:
                final_target = cand
                break
    
    # 엔티티 겹치는 게 하나도 없으면, 그냥 벡터 1등을 쓸지 말지 결정
    # (여기서는 엄격하게 '없으면 안 보여준다'로 설정하거나, 1등을 Fallback으로 사용)
    if not final_target and top_candidates:
         # 스포츠면 엔티티 없으면 아예 포기 (억지 연결 방지)
         if anchor.category in ['Sports', 'Entertainment']:
             return None
         
         # 정치는 엔티티 없어도 벡터 1등 사용 (추상적 주제 연결 가능)
         if top_candidates[0].distance <= BRIDGE_STRICT_MAX_DISTANCE: # 개체명 확인 없이 쓰므로 더 엄격하게
             final_target = top_candidates[0]

    if not final_target:
        return None

    target = final_target

    # ---------------------------------------------------------
    # 프롬프트: 분야별(Hard vs Soft)로 말투만 다르고, 어느 쪽도 원인·결과를 말하지 않는다
    # ---------------------------------------------------------
    category = anchor.category if anchor.category else "General"
    is_soft_news = category in ['Sports', 'Entertainment', 'Life', 'Health', 'Travel']
    # 두 기사 모두 발행일을 알 때만 '앞선 기사'라고 부른다. 수집 시각만으로는 선후를 확정하지 않는다.
    order_known = bool(anchor.published_at and target.published_at)

    if region == 'KR':
        other = "앞선 기사" if order_known else "관련 기사"
        if is_soft_news:
            system_role = "너는 스포츠 및 연예계 소식을 전하는 '전문 캐스터'야."
            example = (f"'한편 [{other} 핵심] 소식도 있었는데, 이번에는 [현재 기사 핵심] 상황입니다'" if order_known
                       else f"'[{other} 핵심] 소식과 함께, 이번 기사는 [현재 기사 핵심]을 전합니다'")
            instruction = (
                "두 기사는 같은 팀, 인물, 혹은 비슷한 상황을 다루고 있어.\n"
                f"억지로 원인을 찾지 말고, {example} 처럼 자연스럽게 연결해줘."
            )
        else:
            system_role = "너는 뉴스 기사 두 건이 무엇을 함께 다루는지 짚어 주는 '저널리즘 에디터'야."
            instruction = (
                "두 기사가 공통으로 다루는 대상이나 쟁점을 설명해줘.\n"
                "한 기사가 다른 기사의 원인·결과·배경이라고 단정하지 마. 요약에 없는 사실을 덧붙이지 마.\n"
                f"'두 기사 모두 [공통 대상]을 다루며, {other}는 [핵심]을, 현재 기사는 [핵심]을 전합니다' 처럼 작성해."
            )

        # 공통 제약
        prompt = (
            f"[{other}]: {target.title}\n(요약: {target.summary})\n\n"
            f"[현재 기사]: {anchor.title}\n(요약: {anchor.summary})\n\n"
            f"[지시사항]\n{instruction}\n\n"
            f"절대 '기사 A', '기사 B'라고 부르지 마.\n"
            f"조건: 1문장, 한국어."
        )
    else: # Global (English)
        other = "Earlier Article" if order_known else "Related Article"
        if is_soft_news:
            system_role = "You are a Sports & Entertainment Commentator."
            example = ("'While [Earlier Article point] happened, now [Current Article point] is drawing attention.'"
                       if order_known else "'Alongside [Related Article point], this article reports [Current Article point].'")
            instruction = (
                "These articles are about the same team, player, or similar vibe.\n"
                f"Don't force causality. Just connect them like: {example}"
            )
        else:
            system_role = "You are a Journalism Editor who points out what two articles have in common."
            instruction = (
                "State the subject or issue that both articles cover.\n"
                "Do not claim that one caused, led to, or explains the other, and do not add facts that are not in the summaries.\n"
                f"Use a flow like 'Both cover [shared subject]: the {other.lower()} reports [point], the current one reports [point].'"
            )

        prompt = (
            f"[{other}]: {target.title}\n(Summary: {target.summary})\n\n"
            f"[Current Article]: {anchor.title}\n(Summary: {anchor.summary})\n\n"
            f"[Instruction]\n{instruction}\n\n"
            f"Do NOT use 'Article A/B'. Constraint: One sentence, English."
        )

    try:
        comment = get_completion_cached(prompt, system_role=system_role)
    except Exception:
        comment = "관련된 소식입니다." if region == 'KR' else "Related news."

    return {
        "article": {
            "id": target.id,
            "title": target.title,
            "url": target.url,
            **date_fields(target),
            "summary": target.summary,
            "thumbnail": target.thumbnail_url,
            "category": target.category or "General",
            "source": target.source,
            "entities": target.entities 
        },
        "comment": comment,
        "is_global": True,
        "type": "ORIGIN",
        "matches": calculate_real_matches(anchor, target)
    }


# =========================================================
# Slot B: [The Verdict] 검증하기 (비교/평가 중심)
# =========================================================
def get_slot_b_verdict(user, anchor, region, combined_user_ids, exclude_ids):
    # 1. 후보군 조회 (중복 제외, 내 기사 + RSS 공용 기사)
    candidates = visible_articles(user).filter(
        region=region,
        embedding__isnull=False
    ).exclude(id__in=exclude_ids)

    if not candidates.exists():
        return None

    # 2. 벡터 검색
    target = candidates.annotate(
        distance=CosineDistance('embedding', anchor.embedding)
    ).order_by('distance').first()

    # [Safe Guard] distance 체크
    # 개체명 확인 없이 벡터 1등만 쓰므로 엄격한 문턱 (예전 0.65는 무관한 기사가 대부분 통과했음)
    if not target or target.distance is None or target.distance > BRIDGE_STRICT_MAX_DISTANCE:
        return None

    # ---------------------------------------------------------
    # 프롬프트: 두 기사를 나란히 비교만 한다. 이 칸은 날짜를 보지 않고 고르므로 '이전·과거'라고 부르지 않고,
    # 원인·결과나 "우려가 현실이 됐다" 같은 평가도 시키지 않는다.
    # ---------------------------------------------------------
    category = anchor.category if anchor.category else "General"
    is_soft_news = category in ['Sports', 'Entertainment', 'Life', 'Health', 'Travel']

    if region == 'KR':
        if is_soft_news:
            system_role = "너는 스포츠 및 대중문화 트렌드를 읽어주는 '에디터'야."
            instruction = (
                "두 기사의 분위기나 선수/팀의 상황을 가볍게 비교해줘.\n"
                "'[비교 대상 핵심]과 마찬가지로, 이번 기사도 [현재 기사 핵심]을 전합니다' "
                "또는 '[비교 대상 핵심]과 달리 이번 기사는 [현재 기사 핵심] 상황입니다' 형태로 작성해."
            )
        else:
            system_role = "너는 같은 주제를 다룬 두 기사를 나란히 비교하는 '에디터'야."
            instruction = (
                "두 기사가 같은 대상을 어떻게 다르게 다루는지 비교해줘.\n"
                "원인·결과나 예측이 맞았는지를 단정하지 마. 요약에 없는 사실을 덧붙이지 마.\n"
                "'[비교 대상 핵심]을 전한 기사와 달리, 이번 기사는 [현재 기사 핵심]을 전합니다' 처럼 작성해."
            )

        prompt = (
            f"[비교 대상]: {target.title}\n(요약: {target.summary})\n\n"
            f"[현재 이슈]: {anchor.title}\n(요약: {anchor.summary})\n\n"
            f"[지시사항]\n{instruction}\n\n"
            f"절대 '기사 A/B'라고 지칭하지 마.\n"
            f"조건: 1문장, 한국어."
        )

    else: # Global (English)
        if is_soft_news:
            system_role = "You are a Sports & Culture Columnist."
            instruction = (
                "Compare the vibe or situation of the team/player.\n"
                "Say something like: 'Like [the other article's point], this article reports [its point].'"
            )
        else:
            system_role = "You are an editor who compares two articles on the same subject side by side."
            instruction = (
                "Compare how the two articles cover the subject.\n"
                "Do not claim cause and effect or that an earlier concern came true, and do not add facts that are not in the summaries.\n"
                "Use a flow like 'While the other article reports [point], this one reports [point].'"
            )

        prompt = (
            f"[Comparative Context]: {target.title}\n(Summary: {target.summary})\n\n"
            f"[Current Issue]: {anchor.title}\n(Summary: {anchor.summary})\n\n"
            f"[Instruction]\n{instruction}\n\n"
            f"Do NOT use 'Article A/B'. Constraint: One sentence, English."
        )

    try:
        comment = get_completion_cached(prompt, system_role=system_role)
    except Exception:
        comment = "흥미로운 비교 기사입니다." if region == 'KR' else "Interesting comparison."

    return {
        "article": {
            "id": target.id,
            "title": target.title,
            "url": target.url,
            **date_fields(target),
            "summary": target.summary,
            "thumbnail": target.thumbnail_url,
            "category": target.category or "General",
            "source": target.source,
            "entities": target.entities
        },
        "comment": comment,
        "is_global": True,
        "type": "VERDICT",
        "matches": calculate_real_matches(anchor, target)
    }