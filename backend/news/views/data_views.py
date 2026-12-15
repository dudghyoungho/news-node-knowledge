from django.http import JsonResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from ..models import Article
from itertools import combinations # [NEW] 기사 쌍(Pair) 조합을 위해 추가
from ..graph_service import nearest_semantic_pairs
from ..ai_service import GRAPH_LINK_MAX_DISTANCE

DISTANCE_THRESHOLD = GRAPH_LINK_MAX_DISTANCE   # 코사인 거리 (임베딩 모델에 맞춘 값, ai_service 참고)
MAX_SEMANTIC_LINKS = 1      # 기사마다 가장 가까운 기사 하나만

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_knowledge_graph(request):
    # 그래프에 필요한 열만 읽는다 (본문·벡터 두 벌은 크다)
    articles = Article.objects.filter(user=request.user, status=Article.Status.SAVED).only(
        "id", "title", "url", "summary", "thumbnail_url", "category", "entities"
    )

    nodes = []
    links = []
    existing_nodes = set()
    
    entity_map = {}

    # ==========================================
    # 1. 노드 생성 및 카테고리 연결
    # ==========================================
    for article in articles:
        article_id = f"article_{article.id}"
        category_name = article.category if article.category else "기타"
        category_id = f"category_{category_name}"

        if article_id not in existing_nodes:
            nodes.append({
                "id": article_id, "name": article.title, "group": 1,
                "url": article.url, "val": 10,
                "summary": article.summary if article.summary else "요약 내용이 없습니다.",
                "img": article.thumbnail_url
            })
            existing_nodes.add(article_id)

        if category_id not in existing_nodes:
            nodes.append({
                "id": category_id, "name": category_name, "group": 2,
                "url": "", "val": 20
            })
            existing_nodes.add(category_id)

        links.append({
            "source": article_id, "target": category_id, "value": 1, "type": "category" 
        })

        # ==========================================
        # 3. 개체명(NER) 공통 키워드 수집
        # ==========================================
        if article.entities:
            extracted_entities = []
            
            if isinstance(article.entities, dict):
                for key, val_list in article.entities.items():
                    if isinstance(val_list, list):
                        extracted_entities.extend(val_list)
            elif isinstance(article.entities, list):
                extracted_entities = article.entities

            # 교집합을 찾기 위해 추출 개수를 3개에서 5개로 살짝 늘립니다.
            for entity_name in extracted_entities[:5]: 
                entity_name = str(entity_name).strip()
                if not entity_name or entity_name.startswith("_status"):
                    continue

                if entity_name not in entity_map:
                    entity_map[entity_name] = []
                # 중복 추가 방지
                if article.id not in entity_map[entity_name]:
                    entity_map[entity_name].append(article.id)

    # ==========================================
    # [NEW] 3-1. 엄격한 조건(Threshold) 기반 교집합 연결
    # ==========================================
    # 두 기사 간에 겹치는 키워드를 모아둘 딕셔너리 {(기사A, 기사B): ['키워드1', '키워드2']}
    pair_shared_entities = {}

    for entity_name, art_ids in entity_map.items():
        if len(art_ids) > 1:
            # 해당 키워드를 공유하는 기사들로 가능한 모든 두 기사 쌍(Pair) 생성
            for pair in combinations(sorted(art_ids), 2): 
                if pair not in pair_shared_entities:
                    pair_shared_entities[pair] = []
                pair_shared_entities[pair].append(entity_name)

    # 🚨 거미줄 방지 기준점: 최소 2개 이상의 키워드가 겹쳐야만 선을 긋습니다!
    MIN_SHARED_ENTITIES = 2

    for (art_A, art_B), shared_ents in pair_shared_entities.items():
        if len(shared_ents) >= MIN_SHARED_ENTITIES:
            # 라벨 텍스트 만들기 (예: "#OpenAI, #SamAltman")
            label_str = ", ".join([f"#{e}" for e in shared_ents[:2]])
            if len(shared_ents) > 2:
                 label_str += f" +{len(shared_ents)-2}" # 3개 이상 겹치면 "+1" 등으로 축약

            links.append({
                "source": f"article_{art_A}",
                "target": f"article_{art_B}",
                "value": len(shared_ents), # 겹치는 개수에 따라 선의 가중치 부여
                "type": "shared_entity", 
                "label": label_str 
            })

    # ==========================================
    # 2. 벡터 기반 의미적 연결 (Semantic Links) 생성
    # ==========================================
    # 예전에는 기사마다 DB에 유사도 쿼리를 따로 보냈다(N+1, [성-3]). 이제 벡터를 한 번에 읽어 메모리에서 계산한다.
    vectors = list(articles.exclude(embedding__isnull=True).values_list("id", "embedding"))
    for a_id, b_id, distance in nearest_semantic_pairs(vectors, DISTANCE_THRESHOLD, MAX_SEMANTIC_LINKS):
        links.append({
            "source": f"article_{a_id}",
            "target": f"article_{b_id}",
            "value": round(1 - distance, 2),
            "type": "semantic"
        })

    return JsonResponse({"nodes": nodes, "links": links})
