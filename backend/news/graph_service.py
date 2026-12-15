"""지식 그래프 계산 ([성-3]).

벡터 유사도 연결을 DB 쿼리 대신 메모리에서 한 번에 계산한다.
예전 방식(기사마다 pgvector에 '나와 가장 가까운 기사' 쿼리)과 결과가 같도록 규칙을 그대로 옮겼다.
"""
import numpy as np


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
