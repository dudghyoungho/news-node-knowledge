"""
임베딩 모델 비교 평가 (2026-12).

실제 기사로 "이 기사와 가까운 기사 3개"를 모델마다 뽑고, 그 쌍들이 정말 관련 있는지 채점해 비교한다.
라벨은 GPT 채점(0/1/2)으로 만들고, 사람이 일부를 다시 검수해 일치율을 함께 적는다.

실행 (개발 compose, 프로젝트 폴더에서):
  docker compose -f docker-compose.dev.yml run --rm --no-deps web python scripts/eval/embedding_eval.py <단계>

단계
  sample                 말뭉치(지역별 600개)와 질의 기사(지역별 15개)를 고른다
  embed <모델>           말뭉치를 그 모델로 임베딩한다 (모델마다 따로 실행 → 최대 메모리를 따로 잰다)
  pool                   모델별 상위 3개를 모아 채점할 쌍을 만든다 (+ 무작위 쌍)
  judge                  GPT로 쌍을 채점한다 (이미 채점한 쌍은 건너뜀)
  report                 지표를 계산해 표로 출력한다

결과는 docs/eval/embeddings/ (docs 저장소, 메인 저장소에 커밋하지 않음)에 남는다. 기사 본문은 저장하지 않는다.

로컬 모델(mpnet, e5, bge-m3)을 다시 재려면 서비스 이미지에 없는 sentence-transformers가 필요하다
(2026-12에 서비스는 OpenAI 임베딩으로 바꿈): 컨테이너 안에서 `pip install sentence-transformers` 후 embed 단계를 실행한다.
"""
import functools
import json
import os
import random
import resource
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django  # noqa: E402

django.setup()

from django.db.models.functions import Length  # noqa: E402

from news.ai_service import client  # noqa: E402
from news.models import Article  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "docs" / "eval" / "embeddings"
OUT.mkdir(parents=True, exist_ok=True)
SEED = 20261215
CORPUS_PER_REGION = 600
QUERIES_PER_REGION = 15
TOP_K = 3
RANDOM_NEG_PER_QUERY = 2
JUDGE_MODEL = os.environ.get("EVAL_JUDGE_MODEL", "gpt-4o")

# 모델별 설정: 입력 방식(short: 제목+짧은 요약, long: 제목+본문 1000자, current: 지금 서비스의 입력 그대로)
MODELS = {
    "mpnet_current": {"kind": "st", "name": "paraphrase-multilingual-mpnet-base-v2", "text": "current"},
    "mpnet_short":   {"kind": "st", "name": "paraphrase-multilingual-mpnet-base-v2", "text": "short"},
    "e5_base":       {"kind": "st", "name": "intfloat/multilingual-e5-base", "text": "long", "prefix": "query: "},
    "bge_m3":        {"kind": "st", "name": "BAAI/bge-m3", "text": "long"},
    "oa_small":      {"kind": "openai", "name": "text-embedding-3-small", "text": "long"},
    "oa_large_768":  {"kind": "openai", "name": "text-embedding-3-large", "text": "long", "dimensions": 768},
}


def load_json(name, default=None):
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save_json(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def article_text(a, how):
    title = (a.title or "").strip()
    content = (a.content or "").replace("\n", " ").strip()
    summary = (a.summary or "").replace("\n", " ").strip()
    if how == "current":   # 지금 서비스가 실제로 쓰는 입력 (직접 저장: GPT 요약, RSS: 본문 200자)
        tail = summary if a.source == Article.Source.USER_SAVED else content[:200]
        return f"[{a.category}] {title}. {tail}"
    if how == "short":
        lead = summary if a.source == Article.Source.USER_SAVED and summary else content[:300]
        return f"{title}. {lead}"
    return f"{title}. {content[:1000]}"


# ------------------------------------------------------------------ sample
def stage_sample():
    rng = random.Random(SEED)
    corpus, queries = {}, {}
    for region in ("KR", "AU"):
        ids = list(Article.objects.filter(region=region).annotate(n=Length("content"))
                   .filter(n__gt=500).order_by("id").values_list("id", flat=True))
        rng.shuffle(ids)
        corpus[region] = sorted(ids[:CORPUS_PER_REGION])
        queries[region] = sorted(rng.sample(corpus[region], QUERIES_PER_REGION))
    save_json("sample.json", {"seed": SEED, "corpus": corpus, "queries": queries})
    print({r: (len(corpus[r]), len(queries[r])) for r in corpus})


# ------------------------------------------------------------------ embed
def embed_openai(cfg, texts):
    vecs = []
    for i in range(0, len(texts), 100):
        kwargs = {"input": texts[i:i + 100], "model": cfg["name"]}
        if cfg.get("dimensions"):
            kwargs["dimensions"] = cfg["dimensions"]
        r = client.embeddings.create(**kwargs)
        vecs += [d.embedding for d in r.data]
    return np.asarray(vecs, dtype=np.float32)


def stage_embed(key):
    cfg = MODELS[key]
    sample = load_json("sample.json")
    ids = sample["corpus"]["KR"] + sample["corpus"]["AU"]
    by_id = {a.id: a for a in Article.objects.filter(id__in=ids)}
    texts = [cfg.get("prefix", "") + article_text(by_id[i], cfg["text"]) for i in ids]
    t0 = time.time()
    if cfg["kind"] == "openai":
        vecs = embed_openai(cfg, texts)
        load_s = 0.0
    else:
        from sentence_transformers import SentenceTransformer
        model = SentenceTransformer(cfg["name"])
        if cfg["text"] == "long":
            model.max_seq_length = min(512, model.max_seq_length or 512)   # 본문 1000자면 512토큰이면 충분
        load_s = time.time() - t0
        t0 = time.time()
        vecs = model.encode(texts, batch_size=16, show_progress_bar=False, convert_to_numpy=True)
    enc_s = time.time() - t0
    vecs = vecs / np.clip(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-12, None)
    np.save(OUT / f"emb_{key}.npy", vecs)
    meta = load_json("embed_meta.json", {})
    meta[key] = {
        "ids": ids, "dim": int(vecs.shape[1]), "load_s": round(load_s, 1),
        "encode_s": round(enc_s, 1), "per_doc_ms": round(enc_s / len(ids) * 1000, 1),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
    }
    save_json("embed_meta.json", meta)
    print(key, meta[key] | {"ids": len(ids)})


@functools.lru_cache(maxsize=None)
def _vectors(key):
    meta = load_json("embed_meta.json")[key]
    return np.load(OUT / f"emb_{key}.npy"), {i: n for n, i in enumerate(meta["ids"])}


def neighbors(key, region_ids, query_id, k=TOP_K):
    vecs, index = _vectors(key)
    rows = [index[i] for i in region_ids]
    sims = vecs[rows] @ vecs[index[query_id]]
    order = [region_ids[j] for j in np.argsort(-sims) if region_ids[j] != query_id]
    return order[:k]


def similarity(key, a, b):
    vecs, index = _vectors(key)
    return float(vecs[index[a]] @ vecs[index[b]])


# ------------------------------------------------------------------ pool
def stage_pool():
    sample = load_json("sample.json")
    meta = load_json("embed_meta.json")
    rng = random.Random(SEED + 1)
    pairs, tops = set(), {}
    for region in ("KR", "AU"):
        corpus = sample["corpus"][region]
        for q in sample["queries"][region]:
            for key in meta:
                top = neighbors(key, corpus, q)
                tops[f"{key}|{q}"] = top
                pairs.update((q, t) for t in top)
            for t in rng.sample([c for c in corpus if c != q], RANDOM_NEG_PER_QUERY):
                pairs.add((q, t))
    pairs = sorted(pairs)
    save_json("pool.json", {"pairs": pairs, "tops": tops})
    print("pairs to judge:", len(pairs))


# ------------------------------------------------------------------ judge
JUDGE_SYSTEM = (
    "You label pairs of news articles for a news knowledge-graph service. "
    "Reply with JSON only: {\"label\": 0|1|2, \"reason\": \"<10 words>\"}.\n"
    "2 = same news event or a direct follow-up of the same specific story.\n"
    "1 = clearly related: same specific issue, company, policy or ongoing storyline, useful as background, "
    "but not the same event.\n"
    "0 = unrelated, or only the same broad field (e.g. both 'economy', both 'sport', both 'AI') without a shared specific subject."
)


def brief(a):
    return f"Title: {a.title}\nText: {(a.content or '').replace(chr(10), ' ')[:600]}"


def stage_judge():
    pool = load_json("pool.json")
    labels = load_json("labels.json", {})
    todo = [p for p in pool["pairs"] if f"{p[0]}-{p[1]}" not in labels]
    by_id = {a.id: a for a in Article.objects.filter(id__in={i for p in todo for i in p})}
    for n, (a, b) in enumerate(todo, 1):
        r = client.chat.completions.create(
            model=JUDGE_MODEL, temperature=0, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": JUDGE_SYSTEM},
                      {"role": "user", "content": f"[Article A]\n{brief(by_id[a])}\n\n[Article B]\n{brief(by_id[b])}"}],
        )
        out = json.loads(r.choices[0].message.content)
        labels[f"{a}-{b}"] = {"label": int(out["label"]), "reason": out.get("reason", "")}
        if n % 20 == 0:
            save_json("labels.json", labels)
            print(f"{n}/{len(todo)}")
    save_json("labels.json", labels)
    print("labeled:", len(labels), "judge:", JUDGE_MODEL)


# ------------------------------------------------------------------ report
def auc(pos, neg):
    if not pos or not neg:
        return float("nan")
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def stage_report():
    sample = load_json("sample.json")
    meta = load_json("embed_meta.json")
    pool = load_json("pool.json")
    labels = {k: v["label"] for k, v in load_json("labels.json").items()}
    human = load_json("human_labels.json", {})
    rows = []
    for key in meta:
        for region in ("KR", "AU", "ALL"):
            regions = ["KR", "AU"] if region == "ALL" else [region]
            qs = [q for r in regions for q in sample["queries"][r]]
            p_at_k, same_at_k, ndcg, noise = [], [], [], []
            for q in qs:
                top = pool["tops"][f"{key}|{q}"]
                gains = [labels[f"{q}-{t}"] for t in top]
                p_at_k.append(sum(g >= 1 for g in gains) / TOP_K)
                same_at_k.append(sum(g == 2 for g in gains) / TOP_K)
                noise.append(sum(g == 0 for g in gains) / TOP_K)
                dcg = sum(g / np.log2(i + 2) for i, g in enumerate(gains))
                ideal_pool = sorted([labels[k] for k in labels if k.startswith(f"{q}-")], reverse=True)[:TOP_K]
                idcg = sum(g / np.log2(i + 2) for i, g in enumerate(ideal_pool)) or 1
                ndcg.append(dcg / idcg)
            # 문턱값으로 가를 수 있는가: 채점된 모든 쌍에서 관련(>=1) vs 무관(0)의 유사도 분리 (AUC)
            pairs = [(int(k.split('-')[0]), int(k.split('-')[1]), v) for k, v in labels.items()
                     if int(k.split('-')[0]) in qs]
            sims = [(similarity(key, a, b), lab) for a, b, lab in pairs]
            rows.append({
                "model": key, "region": region,
                "P@3": np.mean(p_at_k), "Same@3": np.mean(same_at_k), "nDCG@3": np.mean(ndcg),
                "Noise@3": np.mean(noise),
                "AUC(rel vs none)": auc([s for s, l in sims if l >= 1], [s for s, l in sims if l == 0]),
                "AUC(same vs rel)": auc([s for s, l in sims if l == 2], [s for s, l in sims if l == 1]),
            })
    head = ["model", "region", "P@3", "Same@3", "nDCG@3", "Noise@3", "AUC(rel vs none)", "AUC(same vs rel)"]
    print(" | ".join(head))
    for r in rows:
        print(" | ".join(str(r[h]) if isinstance(r[h], str) else f"{r[h]:.2f}" for h in head))
    print("\n자원 (이 4GB·4CPU Docker VM에서 말뭉치", len(next(iter(meta.values()))["ids"]), "개):")
    for key, m in meta.items():
        print(f"  {key}: dim {m['dim']}, 로드 {m['load_s']}s, 변환 {m['encode_s']}s ({m['per_doc_ms']}ms/개), 최대 메모리 {m['peak_rss_mb']}MB")
    labs = list(labels.values())
    print("\n라벨 분포:", {v: labs.count(v) for v in (0, 1, 2)}, "채점 모델:", JUDGE_MODEL)
    if human:
        agree = [labels[k] == v for k, v in human.items() if k in labels]
        near = [abs(labels[k] - v) <= 1 for k, v in human.items() if k in labels]
        print(f"사람 검수 {len(agree)}쌍: 완전 일치 {np.mean(agree):.0%}, 한 단계 이내 {np.mean(near):.0%}")
    save_json("report.json", rows)


if __name__ == "__main__":
    stage = sys.argv[1] if len(sys.argv) > 1 else ""
    {"sample": stage_sample, "pool": stage_pool, "judge": stage_judge, "report": stage_report}.get(
        stage, lambda: stage_embed(sys.argv[2]) if stage == "embed" else print(__doc__))()
