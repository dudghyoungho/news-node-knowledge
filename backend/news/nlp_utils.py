import spacy
import logging

from .regions import is_english

logger = logging.getLogger(__name__)

# =========================================================
# [메모리 최적화] 전역 로드 & 파이프라인 다이어트
# =========================================================
try:
    # [수정 1] 한국어는 형태소 분석(tagger)이 생명이므로 disable에서 제거!
    nlp_ko = spacy.load(
        "ko_core_news_sm", 
        disable=["parser", "attribute_ruler", "lemmatizer"]
    )
    
    # 영어는 tagger를 꺼도 잘 작동하므로 유지
    nlp_en = spacy.load(
        "en_core_web_sm", 
        disable=["parser", "tagger", "attribute_ruler", "lemmatizer"]
    )
    logger.info("✅ spaCy models loaded (Lightweight mode).")

except Exception as e:
    logger.error(f"❌ Failed to load spaCy models: {e}")
    nlp_ko = None
    nlp_en = None


# =========================================================
# 한국어 개체명 끝의 조사 떼기 ([버-9])
# =========================================================
# 한국어 small 모델은 어절 단위라 "서울에서", "삼성전자는"처럼 조사가 붙은 채로 개체명을 낸다.
# 그대로 두면 같은 대상이 "삼성전자"/"삼성전자는"/"삼성전자의"로 갈려 공통 개체명 연결이 끊긴다.
#
# 규칙
#  1. 긴 조사부터 하나만 뗀다 ("세종대로에서" → "세종대로", "로"까지 떼지 않음).
#  2. 받침 규칙이 맞아야 뗀다: 이/은/을/과/으로는 받침 있는 말 뒤, 가/는/를/와/로는 받침 없는 말 뒤.
#     예) "에스케이"는 "에스케"가 받침이 없어 "이"를 떼지 않는다.
#  3. 이름 끝 글자와 겹치기 쉬운 조사(은, 이, 가, 과, 로)는 품사 태그가 조사(+j)라고 할 때만 뗀다.
#     예) "김정은"(태그 nq)은 그대로, "김정은이"(태그 nq+jco)는 "김정은".
#  4. "도"는 떼지 않는다 ("경기도", "제주도").
#  5. 떼고 남은 말이 두 글자 미만이면 떼지 않는다.
_CONSONANT, _VOWEL, _VOWEL_OR_RIEUL, _ANY = "C", "V", "VR", "A"
_PARTICLES = sorted([
    ("으로부터", _CONSONANT, False), ("로부터", _VOWEL_OR_RIEUL, False),
    ("에서는", _ANY, False), ("에서도", _ANY, False), ("에게서", _ANY, False), ("이라는", _CONSONANT, False),
    ("에서", _ANY, False), ("에게", _ANY, False), ("에는", _ANY, False), ("까지", _ANY, False),
    ("부터", _ANY, False), ("처럼", _ANY, False), ("보다", _ANY, False), ("으로", _CONSONANT, False),
    ("라는", _VOWEL, False), ("과의", _CONSONANT, False), ("와의", _VOWEL, False),
    ("는", _VOWEL, False), ("를", _VOWEL, False), ("와", _VOWEL, False), ("을", _CONSONANT, False),
    ("의", _ANY, False), ("에", _ANY, False),
    ("은", _CONSONANT, True), ("이", _CONSONANT, True), ("가", _VOWEL, True),
    ("과", _CONSONANT, True), ("로", _VOWEL_OR_RIEUL, True),
], key=lambda p: -len(p[0]))


def _final_consonant(char):
    """한글 음절의 받침 번호 (0 = 받침 없음, 8 = ㄹ). 한글이 아니면 None."""
    code = ord(char) - 0xAC00
    if not 0 <= code <= 11171:
        return None
    return code % 28


def strip_korean_particle(text, tag=""):
    """한국어 개체명 끝에 붙은 조사 하나를 뗀다. tag는 마지막 토큰의 품사 태그(예: 'nq+jca')."""
    tagged_as_particle = "+j" in (tag or "")
    for particle, needs, ambiguous in _PARTICLES:
        if not text.endswith(particle):
            continue
        stem = text[: -len(particle)]
        if len(stem.replace(" ", "")) < 2:
            return text
        if ambiguous and not tagged_as_particle:
            continue
        final = _final_consonant(stem[-1])
        if needs != _ANY:
            if final is None:
                continue
            ok = {_CONSONANT: final != 0, _VOWEL: final == 0, _VOWEL_OR_RIEUL: final in (0, 8)}[needs]
            if not ok:
                continue
        return stem.rstrip()
    return text


def _last_tag(ent):
    try:
        return ent[-1].tag_
    except (TypeError, IndexError, AttributeError):
        return ""


def extract_entities(text, region='KR'):
    """
    텍스트에서 주요 키워드(인물, 조직, 장소)를 추출하여 딕셔너리로 반환.
    """
    if not text: 
        return {}
    
    nlp = nlp_en if is_english(region) else nlp_ko
    if not nlp:
        return {}

    # 앞 3000자만 잘라서 OOM 방지
    doc = nlp(text[:3000])

    entities = {}
    
    # [수정 2] 언어별 NER 라벨 매핑 딕셔너리
    # 한국어 모델은 PS, OG, LC를 뱉어내므로, 이를 영어와 동일하게 맞춰줍니다.
    if not is_english(region):
        target_labels = ['PS', 'OG', 'LC'] 
        label_map = {'PS': 'PERSON', 'OG': 'ORG', 'LC': 'GPE'}
    else:
        target_labels = ['PERSON', 'ORG', 'GPE']
        label_map = {'PERSON': 'PERSON', 'ORG': 'ORG', 'GPE': 'GPE'}

    for ent in doc.ents:
        if ent.label_ in target_labels:
            # 형태소 분석기 특성상 붙어 나오는 불필요한 공백 제거
            clean_text = ent.text.strip()
            if not is_english(region):
                clean_text = strip_korean_particle(clean_text, _last_tag(ent))
            
            # [노이즈 제거 필터]
            if (len(clean_text) > 1 and 
                clean_text.replace(' ', '').isalnum() and 
                not clean_text.isdigit()):
                
                # DB 및 프론트엔드 호환을 위해 표준 라벨명(PERSON, ORG 등)으로 변환
                std_label = label_map[ent.label_]
                
                if std_label not in entities:
                    entities[std_label] = []
                
                if clean_text not in entities[std_label]:
                    entities[std_label].append(clean_text)
    
    return entities