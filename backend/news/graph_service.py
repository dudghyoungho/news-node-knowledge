"""지식 그래프 계산.

2026-12-15 개편 (재점검 노트 25절, 그래프 개선 제안 1~3단계 + RSS 배경)
- 노드는 세 종류다.
  - 내 기사: 내가 저장한 기사 + 내가 정독(READ)·저장(SAVE) 기록을 남긴 공용 RSS 기사
  - 개체: 내 기사 2개 이상에 나온 인물·기관·장소. 카테고리 허브 대신 화면의 묶음 역할을 한다
  - 배경 기사: 내 기사와 벡터가 가까운 공용 RSS 기사. 흐리게 깔리는 "세상의 다른 기사"
- 개체는 '먼저 나온 5개'가 아니라 제목·빈도로 고른다. 언론사 이름은 빼고, 한·영 이름은 합친다.
- 벡터 비교는 같은 임베딩 모델끼리만 한다(Article.embedding_model).
"""
import math
import re
from collections import Counter, defaultdict

import numpy as np
from django.db import connection
from django.db.models import Max
from django.utils import timezone

from .access import my_articles
from .ai_service import EMBEDDING_MODEL, GRAPH_LINK_MAX_DISTANCE
from .models import Article, UserActionLog

DISTANCE_THRESHOLD = GRAPH_LINK_MAX_DISTANCE   # 코사인 거리 (임베딩 모델에 맞춘 값, ai_service 참고)
MAX_SEMANTIC_LINKS = 1          # 내 기사마다 가장 가까운 내 기사 하나만

MAX_ENTITIES_PER_ARTICLE = 6    # 기사마다 중요도 상위 몇 개의 개체를 쓸지
MIN_ARTICLES_PER_ENTITY = 2     # 개체 노드가 되려면 내 기사 몇 개에 나와야 하는지 (1개짜리는 점만 늘린다)
MAX_ENTITY_NODES = 40           # 화면에 띄울 개체 노드 수 상한

BACKGROUND_PER_ARTICLE = 2      # 내 기사마다 붙일 가까운 공용 기사 수
MAX_BACKGROUND_NODES = 120      # 배경 기사 전체 상한 (가까운 것부터)
RECENCY_DAYS = 30               # 최근성: exp(-지난 날수 / 30). 한 달 전이면 약 0.37

ENTITY_TYPES = ("PERSON", "ORG", "GPE")

# ---------------------------------------------------------------------------
# 개체 정리 규칙
# ---------------------------------------------------------------------------
# 같은 대상의 한·영 표기. 왼쪽이 대표 이름(키), 오른쪽은 별칭. 비교는 소문자·공백 제거 후.
# 운영 DB 상위 개체(2026-12-15)에서 실제로 갈려 있던 것부터 넣었다. 늘릴 때는 여기에만 추가한다.
_ALIAS_GROUPS = {
    "미국": ["US", "U.S.", "USA", "United States", "America", "미 정부"],
    "한국": ["South Korea", "Korea", "대한민국", "Republic of Korea"],
    "호주": ["Australia", "오스트레일리아"],
    "중국": ["China"], "일본": ["Japan"], "북한": ["North Korea"], "러시아": ["Russia"],
    "우크라이나": ["Ukraine"], "영국": ["UK", "Britain", "United Kingdom"], "유럽연합": ["EU", "European Union"],
    "트럼프": ["Trump", "Donald Trump", "도널드 트럼프", "트럼프 대통령"],
    "바이든": ["Biden", "Joe Biden", "조 바이든"],
    "시진핑": ["Xi Jinping", "Xi"], "푸틴": ["Putin", "Vladimir Putin"],
    "이재명": ["Lee Jae-myung", "Lee Jae Myung"], "윤석열": ["Yoon Suk Yeol", "Yoon Suk-yeol"],
    "앨버니지": ["Albanese", "Anthony Albanese"],
    "일론 머스크": ["Elon Musk", "Musk", "머스크"],
    "삼성전자": ["Samsung Electronics", "Samsung", "삼성"],
    "SK하이닉스": ["SK hynix", "SK Hynix", "하이닉스"],
    "엔비디아": ["NVIDIA", "Nvidia"], "애플": ["Apple"], "구글": ["Google"], "테슬라": ["Tesla"],
    "마이크로소프트": ["Microsoft", "MS"], "오픈AI": ["OpenAI", "Open AI"], "메타": ["Meta"],
    "아마존": ["Amazon"], "TSMC": ["대만 TSMC"],
    "한국은행": ["Bank of Korea", "한은"], "연준": ["Federal Reserve", "Fed", "미 연준"],
    "호주중앙은행": ["Reserve Bank of Australia", "RBA", "Reserve Bank"],
    "서울": ["Seoul"], "시드니": ["Sydney"], "멜버른": ["Melbourne"],
}
_ALIASES = {}
for _canonical, _others in _ALIAS_GROUPS.items():
    for _name in [_canonical, *_others]:
        _ALIASES[re.sub(r"\s+", "", _name).lower()] = _canonical

# 언론사·통신사 이름: 거의 모든 기사에 나와 의미 없는 선을 만든다 (운영 DB 상위 잡음 1~5위)
_MEDIA = {
    "연합뉴스", "뉴스1", "뉴시스", "YTN", "KBS", "KBS뉴스", "KBS제보", "MBC", "SBS", "SBS뉴스", "JTBC", "채널A",
    "MBN", "TV조선", "조선일보", "중앙일보", "동아일보", "한겨레", "경향신문", "매일경제", "매경", "한국경제",
    "머니투데이", "이데일리", "전자신문", "노컷뉴스", "CBS", "블로터", "지디넷코리아", "ZDNet", "한국일보",
    "ABC", "ABC News", "SBS News", "Guardian", "The Guardian", "Reuters", "AP", "AAP", "AFP", "BBC", "CNN",
    "Bloomberg", "The Conversation", "News.com.au", "Sky News", "Nine", "SMH", "Sydney Morning Herald",
    "iTnews", "GeekNews", "Getty Images", "게티이미지", "게티이미지코리아", "뉴스펭귄",
}
_MEDIA_KEYS = {re.sub(r"\s+", "", m).lower() for m in _MEDIA}

# 어디에나 나오는 큰 장소·기관: 제목에 직접 나온 기사에서만 살린다 (예: "미국 대선" 기사의 미국)
_GENERIC = {"미국", "한국", "호주", "정부", "국회", "청와대", "대통령실"}

# 기사 속 익명 표기: 'A씨', 'B 씨', '김모씨', '이모 씨'. 기사마다 다른 사람이라 하나로 묶으면 틀린 선이 생긴다
_ANONYMOUS = re.compile(r"^(?:[A-Za-z]{1,2}|[가-힣]모)\s*씨$")


def _key(name):
    return re.sub(r"\s+", "", name).lower()


def canonical_entity(name):
    """개체 이름 → 비교용 대표 이름. 별칭 표에 없으면 공백 정리한 원래 이름."""
    name = re.sub(r"\s+", " ", str(name)).strip()
    return _ALIASES.get(_key(name), name)


# 별칭 표에서 가장 긴 이름의 낱말 수 (검색어를 묶을 때 씀)
MAX_ALIAS_WORDS = max(len(n.split()) for c, others in _ALIAS_GROUPS.items() for n in [c, *others])


def entity_aliases(name):
    """같은 대상의 모든 이름(대표 이름 먼저). 별칭 표에 없으면 빈 목록. 서재 검색이 쓴다."""
    canonical = _ALIASES.get(_key(name))
    return [canonical, *_ALIAS_GROUPS[canonical]] if canonical else []


def _mentions(text, name):
    if not text or not name:
        return 0
    return text.count(name)


def rank_entities(title, content, entities):
    """
    기사의 개체를 중요도 순으로 [(대표 이름, 화면 이름, 유형), ...] 최대 MAX_ENTITIES_PER_ARTICLE개.
    중요도 = 제목에 나오면 +3, 본문 앞 3000자에 나온 횟수(별칭 포함 최대 5). 같으면 원래 순서.
    언론사 이름은 빼고, _GENERIC은 제목에 나온 경우만 남긴다.
    """
    if not isinstance(entities, dict):
        return []
    title = title or ""
    body = (content or "")[:3000]
    best = {}
    order = 0
    for etype, names in entities.items():
        if etype not in ENTITY_TYPES or not isinstance(names, list):
            continue
        for raw in names:
            if not isinstance(raw, str):
                continue
            label = re.sub(r"\s+", " ", raw).strip()
            if len(label) < 2 or _key(label) in _MEDIA_KEYS or _ANONYMOUS.match(label):
                continue
            canonical = canonical_entity(label)
            in_title = label in title or canonical in title
            if canonical in _GENERIC and not in_title:
                continue
            score = (3 if in_title else 0) + min(5, _mentions(body, label) + (
                _mentions(body, canonical) if canonical != label else 0))
            order += 1
            prev = best.get(canonical)
            if prev is None or score > prev[0]:
                best[canonical] = (score, -order if prev is None else prev[1], label, etype)
    ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))
    return [(canonical, label, etype) for canonical, (_, _, label, etype) in ranked[:MAX_ENTITIES_PER_ARTICLE]]


# ---------------------------------------------------------------------------
# 벡터
# ---------------------------------------------------------------------------
def nearest_semantic_pairs(vectors, threshold, max_links=1):
    """
    vectors: [(article_id, 768차원 벡터), ...]
    각 기사마다 코사인 거리가 threshold 미만인 가장 가까운 기사 max_links개를 고르고,
    (작은 id, 큰 id, 거리) 쌍으로 돌려준다. 예전 코드처럼 '내 id < 상대 id'일 때만 연결을 만든다.
    """
    if len(vectors) < 2:
        return []
    ids = [article_id for article_id, _ in vectors]
    matrix = np.asarray([np.asarray(v, dtype=np.float64) for _, v in vectors])
    norms = np.linalg.norm(matrix, axis=1)
    norms[norms == 0] = 1.0                       # 0벡터는 거리 1(무관)로 취급
    unit = matrix / norms[:, None]
    distance = 1.0 - unit @ unit.T                # 코사인 거리 = 1 - 코사인 유사도
    np.fill_diagonal(distance, np.inf)            # 자기 자신 제외

    pairs = []
    for i, article_id in enumerate(ids):
        order = np.argsort(distance[i], kind="stable")[:max_links]
        for j in order:
            d = float(distance[i, j])
            if d < threshold and article_id < ids[j]:
                pairs.append((article_id, ids[j], d))
    return pairs


def nearest_background(mine_ids, per_article, threshold):
    """
    내 기사마다 가장 가까운 공용 RSS 기사 per_article개를 한 번의 쿼리로 찾는다.
    [(내 기사 id, 공용 기사 id, 거리), ...] (거리 오름차순).
    공용 기사 전용 HNSW 부분 인덱스(article_rss_embedding_hnsw)를 쓴다. 인덱스 조건과 맞도록
    source 값은 매개변수가 아니라 SQL 상수로 넣는다(코드 상수라 안전). 결과는 근사값(가장 가까운 것을 드물게 놓칠 수 있음).
    """
    if not mine_ids:
        return []
    table = Article._meta.db_table
    sql = f"""
        SELECT m.id, r.id, r.dist
        FROM {table} m
        CROSS JOIN LATERAL (
            SELECT a.id, a.embedding <=> m.embedding AS dist
            FROM {table} a
            WHERE a.source = '{Article.Source.RSS_CRAWLED.value}' AND a.embedding IS NOT NULL AND a.embedding_model = %s
              AND NOT (a.id = ANY(%s))
            ORDER BY a.embedding <=> m.embedding
            LIMIT %s
        ) r
        WHERE m.id = ANY(%s) AND m.embedding IS NOT NULL AND m.embedding_model = %s AND r.dist < %s
        ORDER BY r.dist
    """
    with connection.cursor() as cursor:
        cursor.execute(sql, [EMBEDDING_MODEL, list(mine_ids), per_article,
                             list(mine_ids), EMBEDDING_MODEL, threshold])
        return [(a, b, float(d)) for a, b, d in cursor.fetchall()]


# ---------------------------------------------------------------------------
# 그래프
# ---------------------------------------------------------------------------
def _recency(when, now):
    if not when:
        return 0.0
    days = max(0.0, (now - when).total_seconds() / 86400)
    return round(math.exp(-days / RECENCY_DAYS), 3)


def _article_node(article, mine, read_at, now, labels=()):
    when = article.published_at or article.created_at
    return {
        "id": f"article_{article.id}", "kind": "article", "mine": mine,
        "name": article.title, "url": article.url,
        "summary": (article.summary or "")[:600] if mine else "",
        "img": article.thumbnail_url if mine else None,
        "category": article.category or "", "atype": article.article_type,
        "region": article.region,
        "date": when.date().isoformat() if when else None,
        "read_at": read_at.date().isoformat() if read_at else None,
        "recency": _recency(read_at, now) if mine else 0.0,
        "entities": list(labels),
    }


def build_knowledge_graph(user, days=None, background=True):
    """
    user의 지식 그래프. days가 있으면 그 기간 안에 읽은(저장한) 내 기사만.
    돌려주는 값: {"nodes": [...], "links": [...], "meta": {...}}
    쿼리 수는 기사 수와 상관없이 일정하다 (로그 1, 내 기사 1, 배경 후보 1, 배경 기사 1).
    """
    now = timezone.now()

    # 1. 내가 읽은 공용 기사(로그)와 마지막으로 읽은 시각
    logged = dict(
        UserActionLog.objects.filter(user=user, action__in=UserActionLog.SEEN_ACTIONS, article__isnull=False)
        .values("article_id").annotate(last=Max("timestamp")).values_list("article_id", "last")
    )

    # 2. 내 기사: 내가 저장한 기사 + 읽은 공용 기사 (남의 개인 기사는 로그가 있어도 제외)
    mine_qs = my_articles(user, seen_ids=list(logged)).only("id", "user_id", "title", "url", "summary", "thumbnail_url", "category", "entities", "content",
           "article_type", "region", "created_at", "published_at", "embedding", "embedding_model", "source")
    mine = []
    for article in mine_qs:
        read_at = logged.get(article.id)
        if article.user_id == user.id and article.source != Article.Source.RSS_CRAWLED:
            read_at = max(filter(None, [read_at, article.created_at]))
        elif read_at is None:
            read_at = article.created_at
        if days and read_at < now - timezone.timedelta(days=days):
            continue
        mine.append((article, read_at))

    # 3. 개체: 기사마다 중요도 상위 개체 → 내 기사 2개 이상에 나온 것만 노드
    per_article = {}
    entity_articles = defaultdict(list)
    entity_labels = defaultdict(Counter)
    entity_types = defaultdict(Counter)
    for article, _ in mine:
        ranked = rank_entities(article.title, article.content, article.entities)
        per_article[article.id] = ranked
        for canonical, label, etype in ranked:
            entity_articles[canonical].append(article.id)
            entity_labels[canonical][label] += 1
            entity_types[canonical][etype] += 1
    read_time = {article.id: read_at for article, read_at in mine}
    chosen = sorted(
        (c for c, ids in entity_articles.items() if len(ids) >= MIN_ARTICLES_PER_ENTITY),
        key=lambda c: (-len(entity_articles[c]), c),
    )[:MAX_ENTITY_NODES]
    entity_ids = {c: f"entity_{i}" for i, c in enumerate(chosen)}

    nodes, links = [], []
    for article, read_at in mine:
        labels = [label for _, label, _ in per_article.get(article.id, [])]
        nodes.append(_article_node(article, True, read_at, now, labels))
    for canonical in chosen:
        ids = entity_articles[canonical]
        last = max(read_time[i] for i in ids)
        nodes.append({
            "id": entity_ids[canonical], "kind": "entity",
            "name": entity_labels[canonical].most_common(1)[0][0],
            "etype": entity_types[canonical].most_common(1)[0][0],
            "count": len(ids), "recency": _recency(last, now),
        })
        for article_id in ids:
            links.append({"source": f"article_{article_id}", "target": entity_ids[canonical],
                          "type": "mention", "value": 1})

    # 4. 내 기사끼리 의미 연결 (가장 가까운 1개)
    vectors = [(a.id, a.embedding) for a, _ in mine
               if a.embedding is not None and a.embedding_model == EMBEDDING_MODEL]
    for a_id, b_id, distance in nearest_semantic_pairs(vectors, DISTANCE_THRESHOLD, MAX_SEMANTIC_LINKS):
        links.append({"source": f"article_{a_id}", "target": f"article_{b_id}",
                      "type": "semantic", "value": round(1 - distance, 2)})

    # 5. 배경: 내 기사와 가까운 공용 RSS 기사
    background_ids = []
    if background and mine:
        mine_ids = [a.id for a, _ in mine]
        seen = set()
        for my_id, bg_id, distance in nearest_background(mine_ids, BACKGROUND_PER_ARTICLE, DISTANCE_THRESHOLD):
            if bg_id not in seen and len(seen) >= MAX_BACKGROUND_NODES:
                continue
            seen.add(bg_id)
            links.append({"source": f"article_{my_id}", "target": f"article_{bg_id}",
                          "type": "background", "value": round(1 - distance, 2)})
        background_ids = list(seen)
        for article in Article.objects.filter(id__in=background_ids).only(
                "id", "title", "url", "category", "article_type", "region", "created_at", "published_at"):
            nodes.append(_article_node(article, False, None, now))

    return {
        "nodes": nodes,
        "links": links,
        "meta": {"mine": len(mine), "background": len(background_ids), "entities": len(chosen),
                 "days": days, "generated_at": now.isoformat()},
    }
