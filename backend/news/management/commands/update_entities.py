"""
기사의 개체명(NER)을 다시 뽑는다. (예전 이름: update_entitles — 오타를 고쳤다)

    python backend/manage.py update_entities          # 비어 있거나 실패했던 기사만
    python backend/manage.py update_entities --all    # 모든 기사 (추출 규칙을 바꾼 뒤 다시 계산할 때)
"""
from django.core.management.base import BaseCommand
from django.db.models import Q

from news.models import Article
from news.nlp_utils import extract_entities


class Command(BaseCommand):
    help = "기사의 개체명(NER)을 다시 추출한다. 기본은 비어 있거나 실패했던 기사만, --all이면 전부."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="모든 기사를 다시 추출 (규칙 변경 후)")

    def handle(self, *args, **options):
        if options["all"]:
            articles = Article.objects.all()
        else:
            # 비어 있거나, 이전에 '개체명 없음'으로 판정된 기사
            articles = Article.objects.filter(
                Q(entities__isnull=True)
                | Q(entities={})
                | Q(entities=[])
                | Q(entities="")
                | Q(entities={"_status": "no_entities_found"})
            )
        total_count = articles.count()

        if total_count == 0:
            self.stdout.write(self.style.SUCCESS("✅ 업데이트할 기사가 없습니다."))
            return

        self.stdout.write(self.style.WARNING(f"🚀 총 {total_count}개의 기사 업데이트 시작..."))

        success_count = 0
        skipped_count = 0  # 본문이 없어서 건너뛴 개수

        # 메모리를 아끼려고 iterator() 사용
        for i, article in enumerate(articles.iterator(chunk_size=100)):
            # 본문이 없으면 상태를 기록해 무한 재시도를 막는다
            if not article.content:
                article.entities = {"_status": "no_content"}
                article.save(update_fields=["entities"])
                skipped_count += 1
                continue

            try:
                entities = extract_entities(article.content, region=article.region)
                if not entities:  # 진짜로 개체명이 없는 기사
                    entities = {"_status": "no_entities_found"}
                article.entities = entities
                article.save(update_fields=["entities"])
                success_count += 1
            except Exception as e:
                self.stdout.write(self.style.ERROR(f"Error ID {article.id}: {e}"))

            if (i + 1) % 100 == 0:
                self.stdout.write(f"   -> {i + 1}/{total_count} 완료...")

        self.stdout.write(self.style.SUCCESS(
            f"✅ 작업 완료! (추출 성공: {success_count}건 / 본문 없음 스킵: {skipped_count}건)"
        ))
