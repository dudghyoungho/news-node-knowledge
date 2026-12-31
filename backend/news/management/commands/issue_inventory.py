"""
이슈 실사: 검색어에 맞는 기사가 월·지역·출처별로 얼마나 있는지 센다. 읽기만 한다 (docs/DIRECTION.md 0단계).

    python backend/manage.py issue_inventory "AI,인공지능,챗GPT" "일자리,고용,해고"
    python backend/manage.py issue_inventory "AI,인공지능" "일자리,고용" --title 1 --region KR --titles 20

- 인자 하나가 낱말 묶음이다. 묶음 안은 쉼표로 나누고 그중 하나만 맞으면 된다. 묶음은 모두 맞아야 한다.
- 한글은 부분 일치, 짧은 영어는 단어 경계·대소문자 구분이다(서재 검색과 같은 규칙, 별칭 포함).
- 기본은 공용(RSS) 기사만 센다. --include-user 를 주면 사용자가 저장한 기사도 '개수만' 센다.
  사용자가 저장한 기사의 제목과 주소는 출력하지 않는다.
"""
from collections import defaultdict
from urllib.parse import urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.db.models.functions import Length

from news.models import Article
from news.rss_tasks import MIN_CONTENT_CHARS
from news.search_service import Term


def _group_q(words, fields):
    condition = Q()
    for word in words:
        condition |= Term(word).q(fields)
    return condition


class Command(BaseCommand):
    help = "검색어에 맞는 기사 수를 월·지역·출처별로 센다 (읽기만). 묶음 안은 쉼표로 OR, 묶음끼리는 AND."

    def add_arguments(self, parser):
        parser.add_argument("groups", nargs="+", help='낱말 묶음. 예: "AI,인공지능" "일자리,고용"')
        parser.add_argument("--title", type=int, default=0, metavar="N",
                            help="앞의 N개 묶음은 제목에서만 찾는다 (기본 0: 제목이나 본문)")
        parser.add_argument("--region", choices=Article.Region.values, help="한 지역만")
        parser.add_argument("--include-user", action="store_true", help="사용자가 저장한 기사도 개수만 센다")
        parser.add_argument("--titles", type=int, default=0, metavar="N", help="공용 기사 제목을 최신순으로 N개 보여 준다")

    def handle(self, *args, **options):
        groups = [[w.strip() for w in g.split(",") if w.strip()] for g in options["groups"]]
        if not all(groups):
            raise CommandError("빈 묶음이 있습니다.")

        articles = Article.objects.all()
        if not options["include_user"]:
            articles = articles.filter(source=Article.Source.RSS_CRAWLED)
        if options["region"]:
            articles = articles.filter(region=options["region"])
        for index, words in enumerate(groups):
            articles = articles.filter(_group_q(words, ["title"] if index < options["title"] else ["title", "content"]))

        rows = defaultdict(lambda: {"n": 0, "body": 0, "analysis": 0, "hosts": set()})
        hosts, public = set(), []
        found = articles.annotate(body_chars=Length("content")).values_list(
            "title", "url", "region", "source", "article_type", "published_at", "created_at", "body_chars")
        for title, url, region, source, article_type, published_at, created_at, body_chars in found.iterator():
            when, host = published_at or created_at, urlsplit(url).hostname or "?"
            row = rows[(when.strftime("%Y-%m"), region, source)]
            row["n"] += 1
            row["body"] += (body_chars or 0) >= MIN_CONTENT_CHARS
            row["analysis"] += article_type != Article.ArticleType.FACT
            row["hosts"].add(host)
            hosts.add(host)
            if source == Article.Source.RSS_CRAWLED:
                public.append((when, region, article_type, host, title))

        write = self.stdout.write
        where = [("제목" if i < options["title"] else "제목·본문") + ": " + " | ".join(g) for i, g in enumerate(groups)]
        write("조건  " + "  그리고  ".join(where))
        write(f"본문 = {MIN_CONTENT_CHARS}자 이상, 분석 = 단순 보도(FACT)가 아닌 기사, 날짜 = 발행일(모르면 수집일)")
        write(f"{'월':<8}{'지역':<4}{'출처':<5}{'기사':>5}{'본문':>5}{'분석':>5}{'언론사':>6}")
        for (month, region, source), row in sorted(rows.items()):
            write(f"{month}  {region:<5}{source:<6}{row['n']:>6}{row['body']:>7}{row['analysis']:>7}{len(row['hosts']):>8}")
        total = [sum(r[k] for r in rows.values()) for k in ("n", "body", "analysis")]
        write(f"{'합계':<17}{total[0]:>6}{total[1]:>7}{total[2]:>7}{len(hosts):>8}")

        if options["titles"]:
            write("")
            write(f"공용 기사 제목 (최신순 {options['titles']}개, 사용자가 저장한 기사는 싣지 않음)")
            for when, region, article_type, host, title in sorted(public, reverse=True)[:options["titles"]]:
                write(f"  {when:%Y-%m-%d} {region} {article_type:<8} {host[:24]:<24} {title[:70]}")
