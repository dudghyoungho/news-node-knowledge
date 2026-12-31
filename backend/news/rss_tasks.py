import calendar
import feedparser
import time
import random
import re
import requests
import logging
from datetime import datetime, timezone as dt_timezone
from django.utils import timezone
from django.contrib.auth import get_user_model

from .models import Article
from .rss_config import RSS_FEEDS, collectable_feeds
from .nlp_utils import extract_entities

# [기존] 크롤러 및 AI 분류
from .crawler import extract_article, get_headers
from .ai_service import classify_news

# [신규] 구글 뉴스 디코더 (pip install googlenewsdecoder 필요)
from googlenewsdecoder import gnewsdecoder

User = get_user_model()
logger = logging.getLogger(__name__)

# =========================================================
# 1. 구글 뉴스 디코딩 헬퍼 함수
# =========================================================
def get_final_url(url):
    """
    URL이 news.google.com 도메인이면 디코딩을 시도하여 원본 URL을 반환.
    아니면 원래 URL 반환.
    """
    if "news.google.com" in url:
        try:
            # interval: 1초 대기 (구글 차단 방지용 필수)
            decoded = gnewsdecoder(url, interval=1)
            # googlenewsdecoder 0.2.x는 성공을 "success"로, 예전 버전은 "status"로 알려 준다 (2026-12-15)
            if (decoded.get("success") or decoded.get("status")) and decoded.get("decoded_url"):
                real_url = decoded["decoded_url"]
                # print(f"     🔍 Decoded Google Link: {real_url[:60]}...")
                return real_url
            else:
                print(f"     ⚠️ Decoding failed: {decoded.get('message')}")
        except Exception as e:
            print(f"     ⚠️ Google Decoder Error: {e}")
    
    # 구글 뉴스가 아니거나 실패하면 원래 URL 반환
    return url

# 이보다 본문이 짧은 RSS 기사는 저장하지 않는다 (2026-12-15).
# 처음 RSS 방침은 "속보보다 분석·칼럼"이었다. 운영 DB에서 500자 미만은 대부분 [포토]·[영상]·한두 문장 속보였다.
MIN_CONTENT_CHARS = 500

# 한 번 실행에서 피드 하나가 저장할 수 있는 최대 기사 수 (2026-12-15).
# rss_config는 분석 기사 비율이 높은 피드를 앞에 두는데, 앞 피드가 GPT 상한을 다 쓰면 뒤 피드가 매번 0개가 된다.
PER_FEED_MAX = 40

# 'Tue, 15 12 2026 18:15:18 +0900'처럼 월을 숫자로 쓰는 피드(노컷뉴스). feedparser가 읽지 못한다 (2026-12-15)
_NUMERIC_MONTH_DATE = re.compile(r"^(?:\w{3},\s*)?\d{1,2} \d{1,2} \d{4} \d{2}:\d{2}:\d{2} [+-]\d{4}$")


def _parse_numeric_month(raw):
    raw = (raw or "").strip()
    if not _NUMERIC_MONTH_DATE.match(raw):
        return None
    try:
        return datetime.strptime(raw.split(",")[-1].strip(), "%d %m %Y %H:%M:%S %z").astimezone(dt_timezone.utc)
    except ValueError:
        return None


def parse_feed_time(entry):
    """피드 항목의 발행(없으면 수정) 시각을 aware datetime(UTC)으로. 없거나 못 읽으면 None.

    feedparser의 *_parsed 값은 UTC 기준 struct_time이다. 예전 코드는 time.mktime(지역 시간으로 해석)과
    make_aware(Asia/Seoul)를 거쳐, 서버 시간대가 UTC일 때 실제보다 9시간 이른 시각으로 저장됐다.
    """
    for key in ("published", "updated"):
        raw = entry.get(key) if hasattr(entry, "get") else getattr(entry, key, None)
        numeric = _parse_numeric_month(raw)
        if numeric:
            return numeric
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key) if hasattr(entry, "get") else getattr(entry, key, None)
        if parsed:
            try:
                return datetime.fromtimestamp(calendar.timegm(parsed), tz=dt_timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
    return None


# =========================================================
# 2. 메인 수집기
# =========================================================
def run_rss_collector(max_new=None):
    """RSS 피드를 돌며 새 기사를 저장한다. 저장한 새 기사 수를 돌려준다.

    max_new: 이번 실행에서 GPT 분류를 부를 최대 기사 수 (비용 상한, [기-1]). None이면 제한 없음.
             새 기사 하나마다 classify_news(GPT)를 한 번 부르므로, 이 값이 곧 하루 GPT 호출 상한이 된다.
    """
    print(f"[{datetime.now()}] RSS Collecting Started... (max_new={max_new})")
    
    system_user = User.objects.filter(is_superuser=True).first()
    if not system_user:
        print("❌ System admin user not found. Create superuser first.")
        return 0

    total_count = 0
    classified = 0   # GPT 분류를 부른 횟수

    # 약관이 허용한다고 확인한 피드만 돈다 (rss_config의 terms, 2026-12-31)
    feeds = collectable_feeds(RSS_FEEDS)
    print(f"수집 대상 피드 {len(feeds)}개 (이용 조건 때문에 건너뜀 {len(RSS_FEEDS) - len(feeds)}개)")

    for feed_config in feeds:
        print(f"\n📡 Parsing Feed: {feed_config['name']} ...")
        
        try:
            response = requests.get(
                feed_config['url'], 
                headers=get_headers(), 
                timeout=20 
            )
            
            if response.status_code != 200:
                print(f"   -> Error: Status Code {response.status_code}")
                continue
                
            feed = feedparser.parse(response.content)
            
        except Exception as e:
            print(f"   -> Network Error: {e}")
            continue

        if not feed.entries:
            print(f"   -> Empty Feed")
            continue

        saved_in_feed = 0
        for entry in feed.entries:
            if saved_in_feed >= PER_FEED_MAX:
                print(f"   -> 피드당 상한({PER_FEED_MAX}건) 도달, 다음 피드로")
                break
            if not hasattr(entry, 'link'): continue
            
            raw_link = entry.link
            title = getattr(entry, 'title', 'No Title')
            
            # 1. URL 디코딩
            target_url = get_final_url(raw_link)

            # 2. 중복 방어
            if Article.objects.filter(url=target_url).exists():
                continue

            yesterday = timezone.now() - timezone.timedelta(days=7)
            if Article.objects.filter(title=title, created_at__gte=yesterday).exists():
                # print(f"   - Skipped (Title Exists): {title[:20]}...")
                continue
            
            print(f"   + New Found: {title[:30]}...")

            # 3. 본문 크롤링
            data = extract_article(target_url)

            if not data or not data['content']:
                print("     -> Failed (No Content)")
                continue
            if len(data['content']) < MIN_CONTENT_CHARS:
                # 사진·영상·짧은 속보는 분석 기사가 아니므로 GPT 분류 전에 건너뛴다
                print(f"     -> Skipped (Short: {len(data['content'])}자)")
                continue

            # 4. AI 카테고리 분류 (GPT 호출 — 상한 확인)
            if max_new is not None and classified >= max_new:
                print(f"⏹️ GPT 분류 상한({max_new}건)에 도달해 이번 수집을 멈춥니다. 남은 기사는 다음 실행에서 수집합니다.")
                print(f"[{datetime.now()}] RSS Collecting Finished: {total_count} new")
                return total_count
            classified += 1
            final_category = feed_config.get('category_base', 'General')
            final_type = 'FACT'

            try:
                ai_result = classify_news(data['content'], region=feed_config['region'])
                if isinstance(ai_result, dict):
                    final_category = ai_result.get('category', final_category)
                    final_type = ai_result.get('type', 'FACT')
                else:
                    final_category = str(ai_result)
            except Exception as e:
                print(f"     -> [AI Error] Using default: {e}")

            # 4-2. 날짜 파싱 (피드에 없으면 None → created_at은 수집 시각)
            published_at = parse_feed_time(entry)

            # =========================================================
            # [핵심 수정] 4-3. NER 개체 추출 (nlp_utils 활용)
            # =========================================================
            try:
                # 본문 내용을 바탕으로 인물/조직 추출
                extracted_entities = extract_entities(data['content'], region=feed_config['region'])
                # 디버깅용 출력 (필요 시 주석 해제)
                # print(f"     -> NER: {extracted_entities}")
            except Exception as e:
                print(f"     -> [NER Error] {e}")
                extracted_entities = {}

            # =========================================================
            # [핵심 수정] 5. DB 저장 (entities 필드 추가)
            # =========================================================
            try:
                Article.objects.create(
                    user=system_user,
                    region=feed_config['region'],
                    url=target_url, 
                    source=Article.Source.RSS_CRAWLED,
                    title=data['title'],
                    content=data['content'], 
                    summary=data['content'][:500],
                    thumbnail_url=data.get('thumbnail_url', ''),
                    
                    category=final_category, 
                    article_type=final_type,
                    created_at=published_at or timezone.now(),
                    published_at=published_at,
                    status=Article.Status.PENDING,
                    
                    # [New] 여기가 핵심입니다: 추출한 개체명을 DB에 저장
                    entities=extracted_entities 
                )
                total_count += 1
                saved_in_feed += 1
                
                time.sleep(random.uniform(1.0, 2.0))
                
            except Exception as e:
                if "unique" in str(e).lower():
                    print("     -> Skipped (Duplicate during save)")
                else:
                    print(f"     -> DB Save Error: {e}")

    print(f"\n[{datetime.now()}] RSS Collecting Finished: {total_count} new")
    return total_count
