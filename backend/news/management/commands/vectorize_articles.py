"""
기사 벡터 채우기 (매일 scripts/daily_jobs.sh가 부른다).

대상: 벡터가 없는 기사 + 지금 모델(ai_service.EMBEDDING_MODEL)이 아닌 모델로 만든 벡터.
100개씩 API로 변환하고 바로 저장한다. 중간에 멈춰도 다시 실행하면 남은 것부터 이어서 한다.

예전 모델의 벡터를 모두 바꾼 실행에서는 마지막에 사용자 취향 벡터도 읽기 기록으로 다시 만든다
(예전 모델 공간의 취향 벡터는 새 기사 벡터와 비교할 수 없다). --rebuild-profiles로 따로 시킬 수도 있다.

    python backend/manage.py vectorize_articles [--limit N] [--rebuild-profiles]
"""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from news import ai_service
from news.models import Article
from news.recommendation import rebuild_user_vectors


def needs_vector():
    """벡터가 없거나 다른 모델로 만든 기사."""
    return Q(embedding__isnull=True) | ~Q(embedding_model=ai_service.EMBEDDING_MODEL)


def stale_count():
    """다른 모델로 만든 벡터 수."""
    return Article.objects.filter(embedding__isnull=False).exclude(
        embedding_model=ai_service.EMBEDDING_MODEL).count()


class Command(BaseCommand):
    help = "벡터가 없거나 예전 모델로 만든 기사를 지금 임베딩 모델로 변환한다 (이어서 하기 가능)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=None, help="이번에 변환할 최대 기사 수")
        parser.add_argument("--rebuild-profiles", action="store_true",
                            help="끝난 뒤 모든 사용자의 취향 벡터를 읽기 기록으로 다시 만든다")

    def handle(self, *args, limit=None, rebuild_profiles=False, **opts):
        todo = Article.objects.filter(needs_vector()).order_by("id")
        stale_before = stale_count()
        total = todo.count() if limit is None else min(limit, todo.count())
        self.stdout.write(f"대상 {total}개 (예전 모델 벡터 {stale_before}개 포함), 모델 {ai_service.EMBEDDING_MODEL}")

        done = 0
        last_id = 0
        while done < total:
            size = min(ai_service.EMBEDDING_BATCH_SIZE, total - done)
            batch = list(todo.filter(id__gt=last_id).only("id", "title", "content", "summary")[:size])
            if not batch:
                break
            last_id = batch[-1].id
            try:
                vectors = ai_service.embed_texts([ai_service.article_embedding_input(a) for a in batch])
            except Exception as e:
                raise CommandError(f"{done}/{total}개에서 멈춤 (다시 실행하면 이어서 함): {e}")
            for article, vector in zip(batch, vectors):
                article.embedding = vector
                article.embedding_model = ai_service.EMBEDDING_MODEL
            Article.objects.bulk_update(batch, ["embedding", "embedding_model"])
            done += len(batch)
            self.stdout.write(f"  {done}/{total}")

        stale_after = stale_count()
        self.stdout.write(self.style.SUCCESS(f"변환 {done}개"))

        if rebuild_profiles or (stale_before and not stale_after):
            result = rebuild_user_vectors()
            self.stdout.write(self.style.SUCCESS(
                f"취향 벡터 다시 만듦: 사용자 {result['users']}명, 로그 {result['logs']}개, 외부 기사 {result['external']}개"))
        elif stale_after:
            self.stdout.write(f"예전 모델 벡터가 {stale_after}개 남아 취향 벡터는 아직 그대로 둠 (모두 끝나면 다시 만듦)")
