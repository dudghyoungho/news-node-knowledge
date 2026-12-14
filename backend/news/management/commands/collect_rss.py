"""
RSS 피드에서 새 기사를 수집한다. 새 기사마다 GPT 분류를 한 번 부른다.

    python backend/manage.py collect_rss                  # 제한 없음 (손으로 돌릴 때)
    python backend/manage.py collect_rss --max-new 300    # GPT 분류 300건에서 멈춤 (매일 cron, scripts/daily_jobs.sh)

수집 중 치명적인 오류가 나면 종료 코드 1로 끝난다 (cron 로그에서 실패를 알 수 있게).
"""
from django.core.management.base import BaseCommand, CommandError

from news.rss_tasks import run_rss_collector


class Command(BaseCommand):
    help = "RSS 피드에서 뉴스를 수집해 Article로 저장한다. --max-new로 GPT 분류 횟수 상한."

    def add_arguments(self, parser):
        parser.add_argument("--max-new", type=int, default=None,
                            help="이번 실행에서 GPT 분류를 부를 최대 기사 수 (비용 상한)")

    def handle(self, *args, **options):
        max_new = options["max_new"]
        if max_new is not None and max_new < 0:
            raise CommandError("--max-new는 0 이상이어야 합니다")
        self.stdout.write(self.style.SUCCESS("RSS 수집기를 시작합니다..."))
        try:
            added = run_rss_collector(max_new=max_new)
        except Exception as e:
            raise CommandError(f"RSS 수집 중 치명적인 오류: {e}") from e
        self.stdout.write(self.style.SUCCESS(f"RSS 수집 완료: 새 기사 {added}건"))
