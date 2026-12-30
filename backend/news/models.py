from django.db import models
from django.conf import settings
from django.utils import timezone
from pgvector.django import HnswIndex, VectorField

# ==========================================
# 1. UserProfile (User Tower) [신규 추가]
# ==========================================
class UserProfile(models.Model):
    """
    [User Tower] 유저의 실시간 취향 상태를 저장하는 모델
    """
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE, 
        related_name='profile'
    )
    
    # [핵심] 유저의 취향 벡터 (Article.embedding과 같은 768차원, 같은 모델)
    # 유저가 기사를 읽거나 저장할 때마다 이 벡터가 기사 벡터 방향으로 이동합니다.
    # 임베딩 모델을 바꾸면 recommendation.rebuild_user_vectors()로 읽기 기록에서 다시 만든다.
    embedding_user = VectorField(dimensions=768, blank=True, null=True)
    
    # 예전 비교용 벡터 (1536차원). 쓰지 않는다.
    embedding_user_openai = VectorField(dimensions=1536, blank=True, null=True)
    
    # 마지막 업데이트 시간 (Time Decay 적용 시 필요)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"[Profile] {self.user.username}"


# ==========================================
# 2. Article (Item Tower) [기존 유지]
# ==========================================
class Article(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', '요약 생성 중'
        SAVED = 'SAVED', '저장 완료'
        ARCHIVED = 'ARCHIVED', '나중에 읽기'

    class Region(models.TextChoices):
        KR = 'KR', 'South Korea'
        AU = 'AU', 'Australia'
        US = 'US', 'United States'   # 수집만 한다. 화면과 확장은 아직 KR·AU만 고를 수 있다 (2026-12-30)
    
    class Source(models.TextChoices):
        USER_SAVED = 'USER', '사용자 직접 저장'
        RSS_CRAWLED = 'RSS', 'RSS 자동 수집'

    source = models.CharField(max_length=10, choices=Source.choices, default=Source.USER_SAVED)
    
    class ArticleType(models.TextChoices):
        FACT = 'FACT', '단순 보도 (Fact)'          # 속보, 단순 사실 전달
        INSIGHT = 'INSIGHT', '심층 분석 (Insight)' # 원인 분석, 전망, 해설
        OPINION = 'OPINION', '사설/칼럼 (Opinion)' # 주관적 견해, 주장
        TUTORIAL = 'TUTORIAL', '가이드/팁 (How-to)' # 기술 튜토리얼, 방법론

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='articles')
    region = models.CharField(max_length=10, choices=Region.choices, default=Region.KR)

    url = models.URLField(max_length=1000, db_index=True)
    title = models.CharField(max_length=500)
    content = models.TextField(blank=True, null=True)
    summary = models.TextField(blank=True, null=True)
    category = models.CharField(max_length=100, blank=True, null=True)
    # [New] 개체명 저장 (예: {"PERSON": ["민희진"], "ORG": ["하이브"]})
    entities = models.JSONField(default=dict, blank=True)
    
    article_type = models.CharField(
        max_length=20, 
        choices=ArticleType.choices, 
        default=ArticleType.FACT, # 기본값은 단순 보도
        help_text="기사의 성격 (Fact vs Insight)"
    )
    
    # 벡터 데이터
    # embedding: 추천·검색·그래프·Bridge가 쓰는 벡터. 어떤 모델로 만들었는지 embedding_model에 적는다.
    #   지금 모델은 ai_service.EMBEDDING_MODEL. 모델이 다른 벡터끼리는 거리를 비교할 수 없으므로
    #   vectorize_articles가 다른 모델의 벡터를 다시 만든다. (2026-12까지는 로컬 mpnet, 칸 이름 embedding_pytorch)
    embedding = VectorField(dimensions=768, blank=True, null=True)
    embedding_model = models.CharField(max_length=64, blank=True, default="")
    # 예전 비교용 OpenAI 1536차원 벡터. 2026-12부터 쓰지 않는다(일부 기사에만 남아 있음).
    embedding_openai = VectorField(dimensions=1536, blank=True, null=True)
    
    thumbnail_url = models.URLField(max_length=1000, blank=True, null=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    # 기사가 실제로 발행된 시각 ([기-3]). RSS는 피드의 발행 시각, 직접 저장한 기사는 본문 메타데이터의 날짜(자정 기준).
    # 알 수 없으면 비워 둔다(created_at으로 추정해 채우지 않음). 2026-12 이전에 저장된 기사는 비어 있다.
    published_at = models.DateTimeField(null=True, blank=True, db_index=True, help_text="기사 발행 시각 (모르면 비움)")

    def __str__(self):
        return f"[{self.region}] {self.title}"

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['url']),
            models.Index(fields=['created_at']),
            models.Index(fields=['region']),
            # 그래프 배경(공용 RSS 기사 중 가까운 것 찾기) 전용. 운영에서 전수 비교가 3초 걸렸다(2026-12-15).
            # 공용 기사에만 거는 부분 인덱스라 source='RSS' 조건이 있는 질의만 쓴다.
            # 추천·Bridge는 지역·기간·본 기사 조건을 붙여 정확히 비교해야 하므로 이 인덱스를 타지 않는다
            # (pgvector 0.5.1의 HNSW는 조건을 인덱스 검색 뒤에 걸러서 결과가 모자랄 수 있음).
            HnswIndex(
                name='article_rss_embedding_hnsw',
                fields=['embedding'],
                opclasses=['vector_cosine_ops'],
                m=16, ef_construction=64,
                condition=models.Q(source='RSS'),
            ),
        ]
        constraints = [
            models.UniqueConstraint(fields=['user', 'url'], name='unique_user_article_url')
        ]


# ==========================================
# 3. UserActionLog (Log Data) [보강]
# ==========================================
class UserActionLog(models.Model):
    """
    [User Log] 유저의 모든 행동(클릭, 읽기, 저장)을 기록하여
    실시간 벡터 업데이트 및 향후 AI 학습 데이터로 사용
    """
    # [추가] 행동의 종류를 명확히 구분 (가중치 부여용)
    class ActionType(models.TextChoices):
        CLICK = 'CLICK', '단순 클릭'       # 가중치: 낮음
        READ = 'READ', '정독 (체류시간 김)' # 가중치: 중간
        SAVE = 'SAVE', '요약 및 저장'      # 가중치: 높음 (가장 강력한 시그널)

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='action_logs',
        db_index=True
    )

    # [보강] Article 모델과의 연결 (벡터를 바로 찾기 위해 FK 추가, 없으면 Null)
    # 크롤링된 기사라면 Article 객체와 연결하고, 외부 기사라면 Null일 수 있음
    article = models.ForeignKey(
        Article, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True, 
        related_name='logs',
        help_text="내부 DB에 존재하는 기사일 경우 연결"
    )

    article_url = models.URLField(max_length=1000, help_text="방문한 기사 URL")
    
    # [추가] 어떤 행동이었는지 기록
    action = models.CharField(
        max_length=20, 
        choices=ActionType.choices, 
        default=ActionType.CLICK
    )

    region = models.CharField(max_length=10, choices=Article.Region.choices, default=Article.Region.KR)

    # 수집 데이터 (Chrome Extension 등에서 옴)
    dwell_time = models.IntegerField(default=0, help_text="초 단위 체류시간")
    scroll_depth = models.IntegerField(default=0, help_text="스크롤 내린 깊이(%)")
    click_count = models.IntegerField(default=0)
    is_valid_view = models.BooleanField(default=False, help_text="유효한 조회 여부(예: 10초 이상)")

    # 메타 데이터
    title = models.CharField(max_length=500, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    image_url = models.URLField(max_length=1000, null=True, blank=True)
    category = models.CharField(max_length=100, default='General', null=True, blank=True)
    
    timestamp = models.DateTimeField(auto_now_add=True)

    # "이미 본 기사"로 치는 행동. CLICK(7~15초)은 잡음이 많아 넣지 않는다.
    SEEN_ACTIONS = (ActionType.READ, ActionType.SAVE)

    @classmethod
    def seen_article_ids(cls, user):
        """사용자가 정독(READ)하거나 저장(SAVE)한, DB에 있는 기사 id 목록."""
        return list(
            cls.objects.filter(user=user, action__in=cls.SEEN_ACTIONS, article__isnull=False)
            .values_list('article_id', flat=True)
            .distinct()
        )

    def __str__(self):
        return f"Log: {self.user.username} - {self.action} ({self.dwell_time}s)"

    class Meta:
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['user', 'timestamp']),
            models.Index(fields=['article_url']),
            models.Index(fields=['action']), # 행동별 통계 뽑기 용이
        ]

# ==========================================
# 4. DailyPage (오늘의 지면)
# ==========================================
class DailyPage(models.Model):
    """
    [오늘의 지면] 하루 한 장. 서비스가 기사를 골라 놓고, 사용자가 세 칸을 채운다.
    - 연결: 새 기사(link_new)와 내가 읽은 기사(link_mine)를 잇거나(YES) 관계없다고(NO) 판단
    - Remind: 내가 읽은 기사(remind_article)의 질문에 한 줄(line)을 쓴다
    - Recommend: 두 기사(pick_a, pick_b) 중 서재에 넣을 것을 고른다
    구성은 그날 처음 열 때 정해지고 하루 동안 바뀌지 않는다(today_service).
    """
    class LinkChoice(models.TextChoices):
        YES = 'YES', '연결함'
        NO = 'NO', '관계없음'

    class PickChoice(models.TextChoices):
        A = 'A', '첫째 기사'
        B = 'B', '둘째 기사'
        NONE = 'NONE', '둘 다 넘김'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='daily_pages')
    region = models.CharField(max_length=10, choices=Article.Region.choices, default=Article.Region.KR)
    date = models.DateField()

    link_new = models.ForeignKey(Article, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    link_mine = models.ForeignKey(Article, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    link_choice = models.CharField(max_length=4, choices=LinkChoice.choices, blank=True, default='')

    remind_article = models.ForeignKey(Article, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    question = models.TextField(blank=True, default='')
    line = models.CharField(max_length=120, blank=True, default='', help_text="사용자가 쓴 한 줄")

    pick_a = models.ForeignKey(Article, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    pick_b = models.ForeignKey(Article, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    pick_choice = models.CharField(max_length=4, choices=PickChoice.choices, blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date']
        constraints = [models.UniqueConstraint(fields=['user', 'region', 'date'], name='daily_page_once_a_day')]

    def __str__(self):
        return f"DailyPage: {self.user.username} {self.region} {self.date}"
