"""내 서재 검색 ([기-5]) 1단계: 키워드 검색. AI를 부르지 않는다.

- 내 기사(access.my_articles)는 제목·개체·요약·본문에서, 공용 RSS 기사는 제목·요약에서만 찾는다.
  공용 기사 본문까지 찾으면 운영에서 0.7초가 걸린다(제목·요약은 0.1초, 2026-12-28 측정).
- PostgreSQL 전문 검색은 쓰지 않는다. '금리가', '금리를'처럼 조사가 붙은 말을 놓친다
  (공용 기사 1,500개에서 본문에 '금리'가 있는 84개 중 46개만 찾음).
  한글은 부분 일치, 영어는 단어 경계로 찾는다('AI'가 'said'에 걸리지 않게).
- 한·영 이름은 그래프의 별칭 표(graph_service)를 같이 쓴다.
"""
import re
import unicodedata

from django.db.models import Q, TextField
from django.db.models.functions import Cast
from django.utils import timezone

from .access import my_articles, visible_articles
from .graph_service import MAX_ALIAS_WORDS, entity_aliases
from .models import Article

MIN_QUERY_CHARS = 2
MAX_QUERY_CHARS = 100
MAX_TERMS = 6
MAX_MINE = 50
MAX_PUBLIC = 10
SNIPPET_BEFORE, SNIPPET_AFTER = 40, 120

# 어디에서 맞았는지에 따른 점수. 검색어가 여럿이면 검색어마다 가장 좋은 곳의 점수를 더한다
FIELD_SCORES = {"title": 8, "entities": 4, "summary": 2, "content": 1}


class SearchQueryError(ValueError):
    """검색어가 너무 짧거나 길다. 메시지는 사용자에게 그대로 보여 준다."""


def clean_query(raw):
    """검색어 정리: 자모 합치기(맥에서 붙여 넣은 한글), 제어 문자 제거, 공백 하나로."""
    if not isinstance(raw, str):
        raise SearchQueryError("검색어를 입력해 주세요.")
    text = "".join(" " if unicodedata.category(c) == "Cc" else c for c in unicodedata.normalize("NFC", raw))
    text = " ".join(text.split())
    if len(text) < MIN_QUERY_CHARS:
        raise SearchQueryError(f"검색어를 {MIN_QUERY_CHARS}글자 이상 입력해 주세요.")
    if len(text) > MAX_QUERY_CHARS:
        raise SearchQueryError(f"검색어는 {MAX_QUERY_CHARS}글자까지 쓸 수 있습니다.")
    return text


def _word_pattern(word):
    """낱말 하나 → (정규식, 대소문자 구분 여부). 이 정규식은 파이썬과 PostgreSQL에서 뜻이 같다."""
    escaped = re.escape(word)
    if not word.isascii() or not any(c.isalnum() for c in word):
        return escaped, False                                   # 한글 등: 부분 일치 (조사가 붙어도 찾게)
    start = "(?<![A-Za-z0-9])" if word[0].isalnum() else ""
    if len(word) <= 3:
        end = "(?![A-Za-z0-9])" if word[-1].isalnum() else ""
        return start + escaped + end, word.isupper()            # US·IT·AI가 us·it·said에 걸리지 않게
    return start + escaped, False                               # chip → chips, chipmaker


class Term:
    """검색어 한 덩어리. 별칭이 있으면 그중 하나만 맞아도 된다."""

    def __init__(self, text):
        self.text = text
        words = [text]
        for alias in entity_aliases(text):
            # 입력한 말의 일부인 별칭은 뺀다: '삼성전자'를 찾는데 '삼성'으로 삼성생명까지 나오지 않게
            if alias.lower() not in text.lower():
                words.append(alias)
        self.patterns = [_word_pattern(w) for w in dict.fromkeys(words)]
        self._regexes = [re.compile(p, 0 if cased else re.IGNORECASE) for p, cased in self.patterns]

    def spans(self, text):
        return [m.span() for r in self._regexes for m in r.finditer(text or "")]

    def matches(self, text):
        return bool(text) and any(r.search(text) for r in self._regexes)

    def q(self, fields):
        condition = Q()
        for pattern, cased in self.patterns:
            for field in fields:
                condition |= Q(**{f"{field}__{'regex' if cased else 'iregex'}": pattern})
        return condition


def parse_terms(query):
    """공백으로 나누되, 'Elon Musk'나 '일론 머스크'처럼 별칭 표에 있는 이름은 한 덩어리로 묶는다."""
    words = query.split()
    terms, i = [], 0
    while i < len(words) and len(terms) < MAX_TERMS:
        size = next((n for n in range(min(MAX_ALIAS_WORDS, len(words) - i), 1, -1)
                     if entity_aliases(" ".join(words[i:i + n]))), 1)
        terms.append(Term(" ".join(words[i:i + size])))
        i += size
    return terms


def _entity_text(entities):
    if not isinstance(entities, dict):
        return ""
    return "\n".join(n for names in entities.values() if isinstance(names, list) for n in names if isinstance(n, str))


def _score(terms, texts):
    """(점수, 가장 좋은 곳). 못 찾은 검색어가 하나라도 있으면 (0, None)."""
    total, best = 0, None
    for term in terms:
        field = next((f for f in FIELD_SCORES if f in texts and term.matches(texts[f])), None)
        if field is None:
            return 0, None
        total += FIELD_SCORES[field]
        if best is None or FIELD_SCORES[field] > FIELD_SCORES[best]:
            best = field
    return total, best


def highlight(text, terms):
    """글을 [{"text", "hit"}] 조각으로 나눈다. 화면은 HTML을 만들지 않고 조각을 글자로만 넣는다."""
    marks = [False] * len(text)
    for term in terms:
        for start, end in term.spans(text):
            marks[start:end] = [True] * (end - start)
    parts, start = [], 0
    for i in range(1, len(text) + 1):
        if i == len(text) or marks[i] != marks[start]:
            parts.append({"text": text[start:i], "hit": marks[start]})
            start = i
    return parts


def _snippet(terms, texts):
    """본문(없으면 요약)에서 처음 맞은 곳의 앞뒤. 거기에 없으면 빈 목록."""
    for field in ("content", "summary"):
        text = " ".join((texts.get(field) or "").split())
        spans = [s for term in terms for s in term.spans(text)]
        if spans:
            first = min(spans)[0]
            start, end = max(0, first - SNIPPET_BEFORE), min(len(text), first + SNIPPET_AFTER)
            piece = ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")
            return highlight(piece, terms)
    return []


def _when(article):
    return article.published_at or article.created_at


def _item(article, terms, texts, matched):
    return {
        "id": article.id,
        "url": article.url,
        "title": highlight(article.title or "", terms),
        "snippet": _snippet(terms, texts),
        "summary": article.summary or "",
        "category": article.category or "",
        "region": article.region,
        "date": timezone.localtime(_when(article)).date().isoformat(),
        "matched": matched,
    }


def _find(queryset, terms, fields, limit):
    """모든 검색어가 맞은 기사 → {"total", "items"}. 점수가 높은 것, 같으면 최신 것부터."""
    db_fields = [f if f != "entities" else "entities_text" for f in fields]
    if "entities" in fields:
        queryset = queryset.annotate(entities_text=Cast("entities", TextField()))
    for term in terms:
        queryset = queryset.filter(term.q(db_fields))
    ranked = []
    for article in queryset.only("id", "url", "title", "category", "region", "created_at", "published_at",
                                 *{"summary", *fields}):
        texts = {f: getattr(article, f) for f in fields if f != "entities"}
        if "entities" in fields:
            texts["entities"] = _entity_text(article.entities)
        score, matched = _score(terms, texts)
        if score:                              # DB는 개체의 유형 이름(ORG 등)에도 걸리므로 여기서 다시 거른다
            ranked.append((score, _when(article), article.id, article, texts, matched))
    ranked.sort(key=lambda r: r[:3], reverse=True)
    return {"total": len(ranked), "items": [_item(a, terms, t, m) for _, _, _, a, t, m in ranked[:limit]]}


def search_library(user, raw_query, include_public=True):
    """user의 서재 검색. 검색어가 잘못되면 SearchQueryError."""
    query = clean_query(raw_query)
    terms = parse_terms(query)
    mine = my_articles(user)
    result = {"query": query, "mine": _find(mine, terms, ("title", "entities", "summary", "content"), MAX_MINE)}
    if include_public:
        public = (visible_articles(user).filter(source=Article.Source.RSS_CRAWLED)
                  .exclude(id__in=mine.order_by().values("id")))
        result["public"] = _find(public, terms, ("title", "summary"), MAX_PUBLIC)
    return result
