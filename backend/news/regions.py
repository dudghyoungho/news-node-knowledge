# 지역 값(Article.Region)과 언어의 관계는 여기 한 곳에서 정한다.
ENGLISH_REGIONS = frozenset({"US", "AU"})


def is_english(region):
    return region in ENGLISH_REGIONS
