"""
배포·서버 이전 직후 한 줄로 확인한다 ([테-2]).

    python backend/manage.py healthcheck            # 전체 (spaCy·임베딩 모델까지 불러옴, 수십 초)
    python backend/manage.py healthcheck --quick    # 모델은 건너뜀 (빠름)
    python backend/manage.py healthcheck --openai   # OpenAI에 아주 짧은 요청을 실제로 보냄 (키 확인용)

결과는 항목마다 OK / WARN / FAIL. FAIL이 하나라도 있으면 종료 코드가 1이다.
WARN은 "동작은 하지만 확인할 것"이다 (예: DEBUG가 켜져 있음, RSS가 오래 멈춤).

주의: `exec web`으로 실행하면 새 파이썬 프로세스라서 임베딩 모델을 한 번 더 불러온다(약 1GB).
메모리가 빠듯하면 --quick을 쓴다.
"""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from news.models import Article

INSECURE_DEFAULT_KEY = "django-insecure-default-key-for-dev"
RSS_STALE_DAYS = 3
EMBEDDING_DIM = 768
from news.ai_service import COMPLETION_FAILURE_TEXT as OPENAI_FAILURE_TEXT  # noqa: E402  get_completion 실패 문장


class Command(BaseCommand):
    help = "설정, DB·pgvector, 마이그레이션, 데이터, 모델을 점검한다. FAIL이 있으면 종료 코드 1."

    def add_arguments(self, parser):
        parser.add_argument("--quick", action="store_true", help="spaCy·임베딩 모델 불러오기를 건너뜀")
        parser.add_argument("--openai", action="store_true", help="OpenAI에 짧은 요청을 실제로 보냄")

    def handle(self, *args, **opts):
        self.failures = 0
        self.warnings = 0

        self.check_settings()
        db_ok = self.check_database()
        if db_ok:
            self.check_migrations()
            self.check_data()
        if opts["quick"]:
            self.report("SKIP", "모델", "--quick: spaCy·임베딩 모델 확인을 건너뜀")
        else:
            self.check_spacy()
            self.check_embedding_model()
        self.check_openai(call_api=opts["openai"])

        summary = f"실패 {self.failures}개, 경고 {self.warnings}개"
        if self.failures:
            raise CommandError(summary)
        self.stdout.write(self.style.SUCCESS(f"\n이상 없음 ({summary})"))

    # ---------------------------------------------------------------- 출력
    def report(self, level, name, detail):
        style = {"OK": self.style.SUCCESS, "WARN": self.style.WARNING, "FAIL": self.style.ERROR}.get(level, str)
        if level == "FAIL":
            self.failures += 1
        elif level == "WARN":
            self.warnings += 1
        self.stdout.write(style(f"[{level:4}] {name}: {detail}"))

    # ---------------------------------------------------------------- 점검 항목
    def check_settings(self):
        if settings.DEBUG:
            self.report("WARN", "설정", "DEBUG=True (운영에서는 False여야 함)")
        else:
            self.report("OK", "설정", "DEBUG=False")
        if settings.SECRET_KEY == INSECURE_DEFAULT_KEY:
            level = "WARN" if settings.DEBUG else "FAIL"
            self.report(level, "설정", "SECRET_KEY가 코드의 기본값 (.env에 설정 필요)")
        if not settings.OPENAI_API_KEY:
            self.report("FAIL", "설정", "OPENAI_API_KEY가 비어 있음")

    def check_database(self):
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                row = cur.fetchone()
                if not row:
                    self.report("FAIL", "DB", "연결은 되지만 pgvector 확장이 없음")
                    return False
                cur.execute("SELECT '[1,0]'::vector <=> '[0,1]'::vector")
                distance = cur.fetchone()[0]
        except Exception as e:  # 연결 실패, 권한 문제 등
            self.report("FAIL", "DB", f"연결 실패: {e}")
            return False
        if abs(distance - 1.0) > 1e-6:
            self.report("FAIL", "DB", f"pgvector 거리 계산 이상 (기대 1.0, 결과 {distance})")
            return False
        self.report("OK", "DB", f"연결됨, pgvector {row[0]}, 거리 계산 정상")
        return True

    def check_migrations(self):
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        if pending:
            names = ", ".join(f"{m.app_label}.{m.name}" for m, _ in pending[:5])
            self.report("FAIL", "마이그레이션", f"적용 안 된 것 {len(pending)}개: {names}")
        else:
            self.report("OK", "마이그레이션", "모두 적용됨")

    def check_data(self):
        users = get_user_model().objects.count()
        articles = Article.objects.count()
        no_vec = Article.objects.filter(embedding_pytorch__isnull=True).count()
        self.report("OK", "데이터", f"사용자 {users}, 기사 {articles}")

        if no_vec:
            self.report("WARN", "데이터", f"임베딩 없는 기사 {no_vec}개 (추천·그래프에서 빠짐. vectorize_articles로 채움)")

        latest = (Article.objects.filter(source=Article.Source.RSS_CRAWLED)
                  .order_by("-created_at").values_list("created_at", flat=True).first())
        if latest is None:
            self.report("WARN", "RSS", "RSS로 수집한 기사가 없음")
        elif timezone.now() - latest > timedelta(days=RSS_STALE_DAYS):
            self.report("WARN", "RSS", f"마지막 수집 {latest:%Y-%m-%d} ({RSS_STALE_DAYS}일 넘게 멈춤)")
        else:
            self.report("OK", "RSS", f"마지막 수집 {latest:%Y-%m-%d %H:%M}")

    def check_spacy(self):
        from news import nlp_utils
        missing = [name for name, nlp in (("ko", nlp_utils.nlp_ko), ("en", nlp_utils.nlp_en)) if nlp is None]
        if missing:
            self.report("FAIL", "spaCy", f"모델을 불러오지 못함: {', '.join(missing)}")
        else:
            self.report("OK", "spaCy", "ko_core_news_sm, en_core_web_sm")

    def check_embedding_model(self):
        from news.ai_service import get_local_model
        try:
            vector = get_local_model().encode("상태 확인")
        except Exception as e:
            self.report("FAIL", "임베딩", f"모델 불러오기·변환 실패: {e}")
            return
        if len(vector) != EMBEDDING_DIM:
            self.report("FAIL", "임베딩", f"차원이 {len(vector)} (기대 {EMBEDDING_DIM})")
        else:
            self.report("OK", "임베딩", f"{EMBEDDING_DIM}차원 변환 정상")

    def check_openai(self, call_api):
        if not settings.OPENAI_API_KEY:
            return  # 설정 항목에서 이미 FAIL
        if not call_api:
            self.report("SKIP", "OpenAI", "키는 있음. 실제 호출 확인은 --openai")
            return
        from news.ai_service import get_completion
        answer = get_completion("Reply with the single word OK.", temperature=0)
        if not answer or answer == OPENAI_FAILURE_TEXT:
            self.report("FAIL", "OpenAI", "호출 실패 (키·잔액·네트워크 확인)")
        else:
            self.report("OK", "OpenAI", f"응답 받음: {answer[:20]}")
