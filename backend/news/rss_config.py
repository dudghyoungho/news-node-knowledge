# backend/news/rss_config.py
#
# RSS 수집 방침 (2026-02 처음 정함, 2026-12-15 운영 데이터로 다시 확인. docs/HISTORY.md 1-7·1-8절)
#  1. 속보보다 분석·칼럼·심층 기사. 추천(Deep Dive)과 Knowledge Bridge의 재료가 되어야 한다.
#  2. 정치 편향이 강한 일간지 사설·전체 기사는 넣지 않는다. 원하는 인사이트는 업계 동향·기술·비즈니스 분석.
#  3. 종합지(기본 관심사) + 전문지(깊이) + 커뮤니티(다양성) 3층을 섞는다.
#  4. 전문지·섹션 피드는 category_base를 정하고, 종합지는 General로 두어 GPT가 분류한다.
#
# 순서가 곧 우선순위다. 수집은 위에서부터 돌고 GPT 분류 상한(--max-new)에 닿으면 멈추므로,
# 분석 기사 비율이 높은 피드를 앞에 둔다. 피드 하나가 상한을 다 쓰지 않도록 rss_tasks.PER_FEED_MAX가 있다.
# 운영 DB 측정(2026-12-15, INSIGHT·OPINION·TUTORIAL 비율): 구글 뉴스 경유 60~90%, The Conversation 71%,
# GeekNews 42%, 매경 22%, 전자신문 15%, ABC·SBS AU 8~9%, 스포츠동아·SBS 생활 4%.
#
# 미국은 구글 뉴스 검색을 쓰지 않는다 (2026-12-30 비교, docs/note.md 43절).
#  - 구글 피드에는 "개인용 피드 리더에서 비상업적으로만" 쓰라는 조건이 있고, 결과가 같은 언론사로 모인다.
#  - 약관에서 자동 수집이나 AI 활용을 금지한 Slate·MIT Tech Review·TechCrunch는 넣지 않는다.
#  - The Conversation·KFF 말고는 이용 조건을 확인하지 못했다. 매일 수집을 켜기 전에 확인한다.

from .models import Article

RSS_FEEDS = [
    # ==============================================================================
    # 1층 우선: 분석·칼럼 (분석 기사 비율이 높은 곳)
    # ==============================================================================
    {
        'name': 'Google News - Analysis (는가?)',
        # "는가" 검색: 의문형 제목을 가진 기사(분석, 전망, 의혹)를 타겟팅
        'url': 'https://news.google.com/rss/search?q=%EB%8A%94%EA%B0%80&hl=ko&gl=KR&ceid=KR%3Ako',
        'region': Article.Region.KR,
        'category_base': 'General' # 주제가 다양하므로 General -> AI가 재분류
    },
    {
        'name': 'Google News - Analysis (심층)',
        'url': 'https://news.google.com/rss/search?q=%EC%8B%AC%EC%B8%B5&hl=ko&gl=KR&ceid=KR%3Ako',
        'region': Article.Region.KR,
        'category_base': 'General'
    },
    {
        'name': 'Google News - Analysis (칼럼)',
        'url': 'https://news.google.com/rss/search?q=%EC%B9%BC%EB%9F%BC&hl=ko&gl=KR&ceid=KR%3Ako',
        'region': Article.Region.KR,
        'category_base': 'General'
    },
    {
        'name': 'The Conversation AU (Biz)',
        'url': 'https://theconversation.com/au/business/articles.atom',
        'region': Article.Region.AU,
        'category_base': 'Economy' # 전문가 기고/분석 -> Insight 확률 높음
    },
    {
        # (2026-12-15) The Guardian AU(403 차단)의 분석 기사 역할을 대신
        'name': 'The Conversation AU (Tech)',
        'url': 'https://theconversation.com/au/technology/articles.atom',
        'region': Article.Region.AU,
        'category_base': 'Technology'
    },

    # ==============================================================================
    # 미국 분석·해설 (2026-12-30, 언론사가 직접 주는 RSS)
    # ==============================================================================
    {
        # CC BY-ND: 출처와 링크를 달아 앞부분을 소개할 수 있다. 분석 비율 74%(표본 35개)
        'name': 'The Conversation US (Biz)',
        'url': 'https://theconversation.com/us/business/articles.atom',
        'region': Article.Region.US,
        'category_base': 'Economy'
    },
    {
        'name': 'The Conversation US (Tech)',
        'url': 'https://theconversation.com/us/technology/articles.atom',
        'region': Article.Region.US,
        'category_base': 'Technology'
    },
    {
        'name': 'The Conversation US (Politics)',
        'url': 'https://theconversation.com/us/politics/articles.atom',
        'region': Article.Region.US,
        'category_base': 'Politics'
    },
    {
        'name': 'The Conversation US (Health)',
        'url': 'https://theconversation.com/us/health/articles.atom',
        'region': Article.Region.US,
        'category_base': 'Health'
    },
    {
        'name': 'The Conversation US (Environment)',
        'url': 'https://theconversation.com/us/environment/articles.atom',
        'region': Article.Region.US,
        'category_base': 'Science'
    },
    {
        'name': 'Fortune',
        'url': 'https://fortune.com/feed/',
        'region': Article.Region.US,
        'category_base': 'Economy'
    },
    {
        'name': 'Vox',
        'url': 'https://www.vox.com/rss/index.xml',
        'region': Article.Region.US,
        'category_base': 'General'
    },
    {
        # 전체 피드(/feed/rss)는 제품 구매 안내가 많아 Business만 받는다
        'name': 'Wired Business',
        'url': 'https://www.wired.com/feed/category/business/latest/rss',
        'region': Article.Region.US,
        'category_base': 'Technology'
    },
    {
        'name': 'Quanta Magazine',
        'url': 'https://www.quantamagazine.org/feed/',
        'region': Article.Region.US,
        'category_base': 'Science'
    },
    {
        'name': 'CS Monitor',
        'url': 'https://rss.csmonitor.com/feeds/all',
        'region': Article.Region.US,
        'category_base': 'General'
    },

    # ==============================================================================
    # 커뮤니티·기술 블로그 (개발자 인사이트)
    # ==============================================================================
    {
        'name': 'GeekNews (Aggregator)',
        'url': 'http://feeds.feedburner.com/geeknews-feed',
        'region': Article.Region.KR,
        'category_base': 'Technology'
    },
    {
        # (2026-12-15) 우아한형제들 기술블로그(403 차단) 대체
        'name': 'Toss Tech Blog',
        'url': 'https://toss.tech/rss.xml',
        'region': Article.Region.KR,
        'category_base': 'Technology' # 기업 기술 블로그 -> Insight/Tutorial
    },
    {
        'name': 'George Hotz Blog',
        'url': 'https://geohot.github.io/blog/feed.xml',
        'region': Article.Region.AU, # 영어권 Insight
        'category_base': 'Technology'
    },
    {
        # 링크가 외부 사이트라 본문을 못 가져오는 글이 많다(2026-12-15 시험 0/2). 가져온 것만 저장됨
        'name': 'Hacker News',
        'url': 'http://news.ycombinator.com/rss',
        'region': Article.Region.AU, # 영어권 Tech (Global)
        'category_base': 'Technology'
    },

    # ==============================================================================
    # 전문지 (IT·경제)
    # ==============================================================================
    {
        'name': 'MK Enterprise (매경 기업)',
        'url': 'https://www.mk.co.kr/rss/50100032/',
        'region': Article.Region.KR,
        'category_base': 'Economy'
    },
    {
        'name': 'MK Stock (매경 증권)',
        'url': 'https://www.mk.co.kr/rss/50200011/',
        'region': Article.Region.KR,
        'category_base': 'Economy'
    },
    {
        'name': 'ETNews SW',
        'url': 'http://rss.etnews.com/04.xml',
        'region': Article.Region.KR,
        'category_base': 'Technology'
    },
    {
        'name': 'ZDNet Korea',
        'url': 'https://feeds.feedburner.com/zdkorea',
        'region': Article.Region.KR,
        'category_base': 'Technology'
    },
    {
        'name': 'Bloter',
        'url': 'https://www.bloter.net/rss/allArticle.xml',
        'region': Article.Region.KR,
        'category_base': 'Technology'
    },
    {
        # (2026-12-15) News.com.au Tech(RSS 주소가 웹페이지로 바뀌어 기사 0개) 대체
        'name': 'SMH Technology',
        'url': 'https://www.smh.com.au/rss/technology.xml',
        'region': Article.Region.AU,
        'category_base': 'Technology'
    },
    {
        'name': 'iTnews AU',
        'url': 'https://www.itnews.com.au/RSS/rss.ashx',
        'region': Article.Region.AU,
        'category_base': 'Technology'
    },
    {
        # (2026-12-15) News.com.au Finance(기사 0개) 대체
        'name': 'SMH Business',
        'url': 'https://www.smh.com.au/rss/business.xml',
        'region': Article.Region.AU,
        'category_base': 'Economy'
    },

    # ==============================================================================
    # 미국 전문지·종합지 (사실 보도 위주)
    # ==============================================================================
    {
        'name': 'Ars Technica',
        'url': 'https://feeds.arstechnica.com/arstechnica/index',
        'region': Article.Region.US,
        'category_base': 'Technology'
    },
    {
        'name': 'The Verge',
        'url': 'https://www.theverge.com/rss/index.xml',
        'region': Article.Region.US,
        'category_base': 'Technology'
    },
    {
        'name': 'CNBC Top News',
        'url': 'https://www.cnbc.com/id/100003114/device/rss/rss.html',
        'region': Article.Region.US,
        'category_base': 'Economy'
    },
    {
        'name': 'NPR Business',
        'url': 'https://feeds.npr.org/1006/rss.xml',
        'region': Article.Region.US,
        'category_base': 'Economy'
    },
    {
        # CC BY-NC-ND, RSS로 가져다 싣는 것을 허용
        'name': 'KFF Health News',
        'url': 'https://kffhealthnews.org/feed/',
        'region': Article.Region.US,
        'category_base': 'Health'
    },
    {
        'name': 'NPR News',
        'url': 'https://feeds.npr.org/1001/rss.xml',
        'region': Article.Region.US,
        'category_base': 'General'
    },

    # ==============================================================================
    # 종합지 (기본 관심사, 사실 보도 위주)
    # ==============================================================================
    {
        'name': 'ABC News AU (Just In)',
        'url': 'https://www.abc.net.au/news/feed/51120/rss.xml',
        'region': Article.Region.AU,
        'category_base': 'General'
    },
    {
        'name': 'SBS News AU',
        'url': 'https://www.sbs.com.au/news/topic/australia/feed',
        'region': Article.Region.AU,
        'category_base': 'General'
    },
    {
        'name': 'BBC News 코리아',
        'url': 'https://feeds.bbci.co.uk/korean/rss.xml',
        'region': Article.Region.KR,
        'category_base': 'General'   # 국제 위주
    },
    {
        'name': 'Nocut News (Society)',
        'url': 'https://rss.nocutnews.co.kr/category/society.xml',   # 2026-12 주소 변경 (예전 /news/society.xml은 404)
        'region': Article.Region.KR,
        'category_base': 'Society'
    },
    {
        'name': 'ABC Sports',
        'url': 'https://www.abc.net.au/news/feed/45924/rss.xml',
        'region': Article.Region.AU,
        'category_base': 'Sports'
    },
    {
        # 짧은 속보가 많다(2026-12-15 측정 45%가 500자 미만). rss_tasks.MIN_CONTENT_CHARS가 걸러 준다
        'name': 'Sports Donga',
        'url': 'https://rss.donga.com/sports.xml',
        'region': Article.Region.KR,
        'category_base': 'Sports'
    },
]

# 뺀 피드 (2026-12-15)
#  - 정책브리핑(korea.kr) 3개: 2026-07-01 RSS 서비스 종료
#  - The Guardian AU, 우아한형제들: 서버(AWS) 접속을 403으로 막음
#  - News.com.au Tech·Finance: RSS 주소가 웹페이지로 바뀜
#  - SBS 생활·문화: 제목의 44%가 [포토]·[영상], 절반이 500자 미만 (방침 1)
#  - 시험 후 넣지 않음: 경향신문 전체(방침 2, 속보 다수), SMH·The Age 최신·ABC Business(속보 위주),
#    한국경제·InnovationAus·RBA(403), 조선일보·카카오·네이버 D2·당근·ACS(본문 추출 실패), Crikey(기사 0개)
#
# 시험 후 넣지 않은 미국 피드 (2026-12-30)
#  - Slate·MIT Tech Review·TechCrunch: 약관에서 자동 수집이나 AI 활용을 금지
#  - ProPublica: 자동으로 옮겨 싣는 것을 금지(CC BY-NC-ND), NYT: 본문 추출 실패, AP·Politico·Axios·The Hill: 403
#  - Business Insider·CBS·ABC News·Time·Quartz·IEEE Spectrum: 속보나 홍보성 글이 많고 분석이 적음 (방침 1)
