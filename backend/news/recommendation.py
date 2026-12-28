from datetime import timedelta

import numpy as np
from django.db.models import Q

from .ai_service import SAME_STORY_MAX_DISTANCE, SAME_TEXT_MAX_DISTANCE
from .models import Article, UserActionLog, UserProfile

SAME_STORY_DAYS = 7       # 이보다 떨어진 비슷한 기사는 새 소식으로 본다 (예: 몇 달 뒤의 금리 인상)

# 읽기 기록 → 취향 벡터에 반영하는 비율. 로그 API(views/log_views.py)와 다시 만들기가 같은 값을 쓴다.
SUMMARY_DWELL = 999       # 확장에서 "요약" 버튼을 누르면 체류 시간을 이 값으로 보낸다
READ_MIN_DWELL = 15       # 이 초보다 오래 머물면 정독(READ)
WEIGHT_SUMMARY = 0.5
WEIGHT_READ = 0.05
WEIGHT_SAVE = 0.2


def classify_dwell(dwell_time):
    """체류 시간 → (행동, 반영 비율). 7~15초 클릭은 기록만 하고 취향에 반영하지 않는다."""
    if dwell_time == SUMMARY_DWELL:
        return UserActionLog.ActionType.READ, WEIGHT_SUMMARY
    if dwell_time > READ_MIN_DWELL:
        return UserActionLog.ActionType.READ, WEIGHT_READ
    return UserActionLog.ActionType.CLICK, 0.0


def log_weight(log):
    """저장된 로그 하나의 반영 비율 (다시 만들기용)."""
    if log.action == UserActionLog.ActionType.SAVE:
        return WEIGHT_SAVE
    if log.action == UserActionLog.ActionType.READ:
        return classify_dwell(log.dwell_time or 0)[1]
    return 0.0


def seen_stories(user):
    """이미 본 것: (내 기사 + 정독·저장한 기사 목록, 정독·저장한 주소 집합)."""
    logs = UserActionLog.objects.filter(user=user, action__in=UserActionLog.SEEN_ACTIONS)
    articles = Article.objects.filter(Q(user=user) | Q(id__in=UserActionLog.seen_article_ids(user))).only(
        "id", "url", "embedding", "embedding_model", "published_at", "created_at")
    return list(articles), set(logs.values_list("article_url", flat=True))


def drop_repeated_stories(candidates, seen=(), seen_urls=()):
    """
    후보에서 이미 본 사건과, 앞에 나온 후보와 같은 사건을 뺀다. 순서는 그대로 둔다 ([기-2]).
    같은 사건: 주소가 같거나, 거의 같은 글이거나, 가까운 글이면서 날짜 차이가 SAME_STORY_DAYS 이내.
    벡터가 없거나 임베딩 모델이 다르면 주소로만 비교한다.
    """
    articles = [*seen, *candidates]
    if not candidates:
        return []
    size = next((len(a.embedding) for a in articles if a.embedding is not None), 1)
    vectors = np.zeros((len(articles), size), dtype=np.float32)      # 벡터가 없으면 0 → 거리 1
    for i, a in enumerate(articles):
        if a.embedding is not None:
            v = np.asarray(a.embedding, dtype=np.float32)
            vectors[i] = v / (np.linalg.norm(v) or 1)
    models = np.array([a.embedding_model or "" for a in articles])
    dates = [a.published_at or a.created_at for a in articles]

    urls = {a.url for a in seen} | set(seen_urls)
    compare_with, kept = list(range(len(seen))), []
    for i in range(len(seen), len(articles)):
        article = articles[i]
        if article.url in urls:
            continue
        distances = 1 - vectors[compare_with] @ vectors[i]
        close = np.where((distances < SAME_STORY_MAX_DISTANCE) & (models[compare_with] == models[i]))[0]
        if any(distances[c] < SAME_TEXT_MAX_DISTANCE
               or abs(dates[compare_with[c]] - dates[i]) <= timedelta(days=SAME_STORY_DAYS) for c in close):
            continue
        urls.add(article.url)
        compare_with.append(i)
        kept.append(article)
    return kept


def moving_average(current, article_vector, weight):
    """New = Old * (1-w) + New * w. 아직 벡터가 없으면 기사 벡터로 시작한다."""
    if current is None:
        return np.asarray(article_vector, dtype=float)
    return np.asarray(current, dtype=float) * (1 - weight) + np.asarray(article_vector, dtype=float) * weight


def rebuild_user_vectors(embed=None):
    """
    읽기 기록을 시간순으로 다시 따라가 모든 사용자의 취향 벡터를 새로 만든다.
    임베딩 모델을 바꾼 뒤에 부른다 (예전 모델 공간의 취향 벡터는 새 기사 벡터와 비교할 수 없다).

    - 내부 기사 로그: 그 기사의 지금 벡터를 쓴다.
    - 외부 기사 로그(기사 연결 없음): 로그에 남은 제목·설명을 임베딩한다 (embed: 글 목록 → 벡터 목록).
    - 반영할 기록이 없는 사용자는 벡터를 비운다(처음 사용자처럼 최신 기사를 추천받음).
    돌려주는 값: {"users": 바뀐 사용자 수, "logs": 반영한 로그 수, "external": 새로 임베딩한 외부 기사 수}
    """
    from . import ai_service
    embed = embed or ai_service.embed_texts

    logs = [log for log in UserActionLog.objects.select_related("article").order_by("timestamp", "id")
            if log_weight(log) > 0]
    external = [log for log in logs if log.article_id is None or log.article.embedding is None]
    texts = [ai_service.embedding_input(log.title, log.description) for log in external]
    wanted = [i for i, t in enumerate(texts) if len((external[i].title or "")) > 2 or len(external[i].description or "") > 10]
    vectors = dict(zip(wanted, embed([texts[i] for i in wanted]))) if wanted else {}
    external_vec = {external[i].id: v for i, v in vectors.items()}

    per_user, used = {}, 0
    for log in logs:
        vec = log.article.embedding if log.article_id and log.article.embedding is not None else external_vec.get(log.id)
        if vec is None:
            continue
        per_user[log.user_id] = moving_average(per_user.get(log.user_id), vec, log_weight(log))
        used += 1

    changed = 0
    for profile in UserProfile.objects.all():
        new = per_user.pop(profile.user_id, None)
        profile.embedding_user = None if new is None else new.tolist()
        profile.save(update_fields=["embedding_user", "updated_at"])
        changed += 1
    for user_id, new in per_user.items():
        UserProfile.objects.create(user_id=user_id, embedding_user=new.tolist())
        changed += 1
    return {"users": changed, "logs": used, "external": len(external_vec)}


def update_user_vector(user, article_vector, weight=0.1):
    """
    유저가 기사를 읽거나 저장했을 때, 유저의 취향 벡터를 업데이트합니다.
    weight: 반영 비율 (CLICK=0.01, READ=0.05, SAVE=0.2 추천)
    """
    if article_vector is None or len(article_vector) == 0:
        return

    profile, created = UserProfile.objects.get_or_create(user=user)
    
    # 1. 아직 유저 벡터가 없으면 -> 기사 벡터 그대로 복사 (초기화)
    if profile.embedding_user is None:
        profile.embedding_user = article_vector
        profile.save()
        print(f"✨ [Profile] Initialized for {user.username}")
        return

    # 2. 이동 평균 (Moving Average) 계산
    new_vec = moving_average(profile.embedding_user, article_vector, weight)
    
    # 벡터 저장
    profile.embedding_user = new_vec.tolist()
    profile.save()
    print(f"📈 [Profile] Updated for {user.username} (Weight: {weight})")



# [Scoring Weights] 비즈니스 로직에 따라 조절
WEIGHTS = {
    'VECTOR': 0.4,   # 의미적 유사성 (기본)
    'ENTITY': 0.4,   # [중요] 키워드/인물 일치 (환각 방지 핵심)
    'RECENCY': 0.1,  # 최신성 (너무 옛날 기사는 점수 깎기)
    'CATEGORY': 0.1  # 같은 카테고리 여부
}

def calculate_hybrid_score(anchor, target):
    """
    앵커 기사와 타겟 기사 간의 하이브리드 추천 점수를 계산 (0.0 ~ 1.0)
    """
    scores = {}

    # 1. Vector Score (Cosine Distance -> Similarity)
    # distance가 0.1이면 similarity는 0.9
    # DB에서 이미 distance를 계산해서 가져왔다고 가정
    vec_dist = getattr(target, 'distance', 1.0) 
    scores['vector'] = max(0, 1 - vec_dist)

    # 2. Entity Score (Jaccard Similarity)
    # 두 기사의 등장인물/조직이 얼마나 겹치는지
    anchor_ents = set(parse_entities(anchor.entities))
    target_ents = set(parse_entities(target.entities))
    
    if anchor_ents and target_ents:
        intersection = len(anchor_ents & target_ents)
        union = len(anchor_ents | target_ents)
        scores['entity'] = intersection / union if union > 0 else 0
        
        # [Bonus] 만약 교집합이 하나라도 있으면 최소 점수 보장 (스포츠 기사 억지 연결 방지)
        if intersection > 0:
            scores['entity'] = max(scores['entity'], 0.5) 
    else:
        scores['entity'] = 0.0

    # 3. Recency Score (Time Decay)
    # 날짜 차이가 클수록 점수가 낮아짐 (반감기 적용)
    days_diff = abs((anchor.created_at - target.created_at).days)
    # 예: 0일차=1.0, 30일차=0.5, 90일차=0.25 ...
    scores['recency'] = 1 / (1 + (days_diff / 30)) 

    # 4. Category Score
    scores['category'] = 1.0 if anchor.category == target.category else 0.0

    # 5. 최종 가중치 합산
    final_score = (
        scores['vector'] * WEIGHTS['VECTOR'] +
        scores['entity'] * WEIGHTS['ENTITY'] +
        scores['recency'] * WEIGHTS['RECENCY'] +
        scores['category'] * WEIGHTS['CATEGORY']
    )
    
    return final_score

# [Helper] 엔티티 파싱 (JSONField 구조에 따라 수정 필요)
def parse_entities(entity_data):
    if not entity_data:
        return []
    # 예: {'PERSON': ['손흥민', '클린스만'], 'ORG': ['토트넘']}
    all_values = []
    if isinstance(entity_data, dict):
        for key, val_list in entity_data.items():
            if isinstance(val_list, list):
                all_values.extend(val_list)
    return all_values