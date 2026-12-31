"""
실행: docker compose -f docker-compose.dev.yml exec web python backend/manage.py test news

아래 테스트는 DB와 네트워크를 쓰지 않는다(SimpleTestCase + DNS/HTTP mock).
DB가 필요한 테스트는 pgvector 확장 마이그레이션([버-4]) 추가 후에 작성한다.
"""
import socket
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from news import crawler, url_safety
from news.url_safety import UnsafeURLError, safe_get, validate_public_url
from news.views.article_views import summarize


def fake_dns(mapping):
    """호스트명 → IP 목록으로 socket.getaddrinfo를 흉내 낸다."""
    def _getaddrinfo(host, port, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror("not found")
        return [
            (socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
            for ip in mapping[host]
        ]
    return mock.patch.object(url_safety.socket, "getaddrinfo", side_effect=_getaddrinfo)


def fake_response(status=200, location=None, content_type="text/html"):
    headers = {"Content-Type": content_type}
    if location:
        headers["Location"] = location
    return SimpleNamespace(
        status_code=status,
        headers=headers,
        is_redirect=status in (301, 302, 303, 307, 308) and location is not None,
        is_permanent_redirect=status in (301, 308) and location is not None,
        close=lambda: None,
    )


PUBLIC = {"news.example.com": ["93.184.216.34"]}


class ValidatePublicUrlTests(SimpleTestCase):
    def test_public_https_url_is_allowed(self):
        with fake_dns(PUBLIC):
            self.assertEqual(
                validate_public_url(" https://news.example.com/a/1 "),
                "https://news.example.com/a/1",
            )

    def test_blocks_internal_and_reserved_addresses(self):
        cases = {
            "http://127.0.0.1/": ["127.0.0.1"],
            "http://localhost/": ["127.0.0.1"],
            "http://db/": ["172.18.0.3"],                      # docker 내부망
            "http://10.0.0.5/": ["10.0.0.5"],
            "http://192.168.1.1/": ["192.168.1.1"],
            "http://169.254.169.254/latest/meta-data/": ["169.254.169.254"],  # 클라우드 메타데이터
            "http://0.0.0.0/": ["0.0.0.0"],
            "http://[::1]/": ["::1"],
            "http://mapped.test/": ["::ffff:127.0.0.1"],     # IPv4-mapped IPv6
            "http://2130706433/": ["127.0.0.1"],             # 정수형 IP 표기
        }
        for url, ips in cases.items():
            from urllib.parse import urlsplit
            host = urlsplit(url).hostname
            with self.subTest(url=url), fake_dns({host: ips}):
                with self.assertRaises(UnsafeURLError):
                    validate_public_url(url)

    def test_blocks_if_any_resolved_address_is_internal(self):
        with fake_dns({"mixed.example.com": ["93.184.216.34", "10.0.0.1"]}):
            with self.assertRaises(UnsafeURLError):
                validate_public_url("https://mixed.example.com/")

    def test_blocks_bad_scheme_port_credentials_and_unknown_host(self):
        with fake_dns(PUBLIC):
            for url in [
                "file:///etc/passwd",
                "ftp://news.example.com/",
                "gopher://news.example.com/",
                "http://news.example.com:5432/",
                "http://news.example.com:6379/",
                "http://user:pw@news.example.com/",
                "http:///nohost",
                "https://unknown.example.com/",
                "",
            ]:
                with self.subTest(url=url):
                    with self.assertRaises(UnsafeURLError):
                        validate_public_url(url)


class SafeGetTests(SimpleTestCase):
    def test_follows_redirect_between_public_hosts(self):
        dns = {"a.example.com": ["93.184.216.34"], "b.example.com": ["93.184.216.35"]}
        responses = [fake_response(302, "https://b.example.com/final"), fake_response(200)]
        with fake_dns(dns), mock.patch.object(url_safety.requests, "get", side_effect=responses) as get:
            resp = safe_get("https://a.example.com/start", timeout=1, allow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(get.call_args_list[1].args[0], "https://b.example.com/final")
        for call in get.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])

    def test_blocks_redirect_to_internal_address(self):
        dns = {"a.example.com": ["93.184.216.34"], "169.254.169.254": ["169.254.169.254"]}
        with fake_dns(dns), mock.patch.object(
            url_safety.requests, "get", return_value=fake_response(302, "http://169.254.169.254/latest/")
        ) as get:
            with self.assertRaises(UnsafeURLError):
                safe_get("https://a.example.com/start")
        self.assertEqual(get.call_count, 1)  # 내부 주소로는 요청하지 않음

    def test_relative_redirect_is_resolved_and_checked(self):
        responses = [fake_response(301, "/moved"), fake_response(200)]
        with fake_dns(PUBLIC), mock.patch.object(url_safety.requests, "get", side_effect=responses) as get:
            safe_get("https://news.example.com/old")
        self.assertEqual(get.call_args_list[1].args[0], "https://news.example.com/moved")

    def test_too_many_redirects(self):
        with fake_dns(PUBLIC), mock.patch.object(
            url_safety.requests, "get", return_value=fake_response(302, "https://news.example.com/loop")
        ):
            with self.assertRaises(UnsafeURLError):
                safe_get("https://news.example.com/loop")


class SafeGetCookieTests(SimpleTestCase):
    """리다이렉트 사이에 받은 쿠키를 다음 요청에 보낸다 (2026-12-15, 브런치).
    브런치는 쿠키 없는 방문자를 자동 로그인 주소로 보냈다가 쿠키(b_s_a_l=1)를 심고 원래 글로 돌려보낸다.
    쿠키를 버리면 같은 길을 계속 돌다 리다이렉트 상한에 걸려 본문을 못 가져왔다."""

    @staticmethod
    def sent_cookie(url, kwargs):
        prepared = url_safety.requests.Request("GET", url, cookies=kwargs.get("cookies")).prepare()
        return prepared.headers.get("Cookie") or ""

    @staticmethod
    def response(status, location=None, set_cookie=None, domain="news.example.com"):
        resp = fake_response(status, location)
        jar = url_safety.requests.cookies.RequestsCookieJar()
        if set_cookie:
            name, value = set_cookie.split("=")
            jar.set(name, value, domain=domain, path="/")
        resp.cookies = jar
        return resp

    def test_cookie_from_redirect_is_sent_back(self):
        def fake_get(url, **kwargs):
            if url.endswith("/post"):
                if "b_s_a_l=1" in self.sent_cookie(url, kwargs):
                    return self.response(200)
                return self.response(302, "https://news.example.com/auth", set_cookie="b_s_a_l=1")
            return self.response(302, "https://news.example.com/post")
        with fake_dns(PUBLIC), mock.patch.object(url_safety.requests, "get", side_effect=fake_get) as get:
            resp = safe_get("https://news.example.com/post", timeout=1)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(get.call_count, 3)

    def test_cookie_is_not_sent_to_another_site(self):
        dns = {"a.example.com": ["93.184.216.34"], "b.example.com": ["93.184.216.35"]}
        seen = {}

        def fake_get(url, **kwargs):
            seen[url] = self.sent_cookie(url, kwargs)
            if "a.example.com" in url:
                return self.response(302, "https://b.example.com/x", set_cookie="secret=1", domain="a.example.com")
            return self.response(200)
        with fake_dns(dns), mock.patch.object(url_safety.requests, "get", side_effect=fake_get):
            safe_get("https://a.example.com/start")
        self.assertEqual(seen["https://b.example.com/x"], "")


class CrawlerGuardTests(SimpleTestCase):
    def test_extract_article_returns_none_for_internal_url_without_request(self):
        with fake_dns({"db": ["172.18.0.3"]}), mock.patch.object(url_safety.requests, "get") as get:
            self.assertIsNone(crawler.extract_article("http://db/"))
            self.assertIsNone(crawler.extract_article("http://db/?q=naver.com"))  # 네이버 분기도 보호
        get.assert_not_called()


class SummarizeViewGuardTests(SimpleTestCase):
    def setUp(self):
        cache.clear()  # 호출 제한 횟수 초기화

    def _post(self, url):
        request = APIRequestFactory().post("/api/news/summarize/", {"url": url}, format="json")
        force_authenticate(request, user=SimpleNamespace(id=1, pk=1, username="tester", is_authenticated=True))
        return summarize(request)

    def test_internal_url_returns_400_before_crawling(self):
        with fake_dns({"169.254.169.254": ["169.254.169.254"]}), \
                mock.patch("news.views.article_views.extract_article") as extract:
            response = self._post("http://169.254.169.254/latest/meta-data/")
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.data)
        extract.assert_not_called()

    def test_non_http_scheme_returns_400(self):
        with mock.patch("news.views.article_views.extract_article") as extract:
            response = self._post("file:///etc/passwd")
        self.assertEqual(response.status_code, 400)
        extract.assert_not_called()


# ---------------------------------------------------------------------------
# [보-2] 구글 로그인: 토큰 발급 대상(aud/azp) 확인
# ---------------------------------------------------------------------------
from django.test import override_settings  # noqa: E402

from news.views import auth_views  # noqa: E402

OUR_CLIENT = "our-client.apps.googleusercontent.com"
OTHER_CLIENT = "evil-app.apps.googleusercontent.com"


def google_res(status=200, data=None):
    return SimpleNamespace(status_code=status, json=lambda: data or {})


@override_settings(GOOGLE_OAUTH_CLIENT_IDS=[OUR_CLIENT])
class GoogleLoginAudienceTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def _post(self, body):
        request = APIRequestFactory().post("/api/news/auth/google/", body, format="json")
        return auth_views.google_login(request)

    def _patch_db(self):
        user = SimpleNamespace(username="a@b.com")
        return (
            mock.patch.object(auth_views.User.objects, "get_or_create", return_value=(user, False)),
            mock.patch.object(auth_views.Token.objects, "get_or_create",
                              return_value=(SimpleNamespace(key="tok123"), False)),
        )

    def test_token_for_our_client_logs_in(self):
        info = {"aud": OUR_CLIENT, "azp": OUR_CLIENT, "email": "a@b.com", "email_verified": "true"}
        p_user, p_token = self._patch_db()
        with mock.patch.object(auth_views.requests, "get",
                               side_effect=[google_res(200, info), google_res(200, {"name": "A"})]) as get, \
                p_user as get_user, p_token:
            response = self._post({"access_token": "t"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["token"], "tok123")
        get_user.assert_called_once()
        self.assertEqual(get.call_args_list[0].args[0], auth_views.GOOGLE_TOKENINFO_URL)

    def test_token_issued_to_other_app_is_rejected(self):
        info = {"aud": OTHER_CLIENT, "azp": OTHER_CLIENT, "email": "victim@b.com", "email_verified": "true"}
        p_user, p_token = self._patch_db()
        with mock.patch.object(auth_views.requests, "get", return_value=google_res(200, info)), \
                p_user as get_user, p_token as get_token:
            response = self._post({"access_token": "t"})
        self.assertEqual(response.status_code, 400)
        get_user.assert_not_called()
        get_token.assert_not_called()

    def test_azp_match_is_accepted(self):
        info = {"aud": "something-else", "azp": OUR_CLIENT, "email": "a@b.com", "email_verified": True}
        p_user, p_token = self._patch_db()
        with mock.patch.object(auth_views.requests, "get",
                               side_effect=[google_res(200, info), google_res(500)]), p_user, p_token:
            response = self._post({"access_token": "t"})
        self.assertEqual(response.status_code, 200)  # 이름 조회 실패해도 로그인

    def test_unverified_email_is_rejected(self):
        info = {"aud": OUR_CLIENT, "email": "a@b.com", "email_verified": "false"}
        p_user, p_token = self._patch_db()
        with mock.patch.object(auth_views.requests, "get", return_value=google_res(200, info)), \
                p_user as get_user, p_token:
            response = self._post({"access_token": "t"})
        self.assertEqual(response.status_code, 400)
        get_user.assert_not_called()

    def test_invalid_or_missing_token(self):
        with mock.patch.object(auth_views.requests, "get", return_value=google_res(400, {"error": "invalid_token"})):
            self.assertEqual(self._post({"access_token": "bad"}).status_code, 400)
        with mock.patch.object(auth_views.requests, "get") as get:
            self.assertEqual(self._post({}).status_code, 400)
            get.assert_not_called()

    def test_google_unreachable_returns_502(self):
        with mock.patch.object(auth_views.requests, "get",
                               side_effect=auth_views.requests.ConnectionError("down")):
            self.assertEqual(self._post({"access_token": "t"}).status_code, 502)


# ---------------------------------------------------------------------------
# [보-3] 다른 사용자의 기사 노출 차단 (실제 테스트 DB 사용)
# ---------------------------------------------------------------------------
from django.contrib.auth import get_user_model  # noqa: E402
from django.test import TestCase  # noqa: E402
from django.utils import timezone as dj_tz  # noqa: E402
from rest_framework.test import APIClient  # noqa: E402

from news.access import visible_articles  # noqa: E402
from news.models import Article, UserActionLog  # noqa: E402
from news.rag_service import recommend_mixed_portfolio, recommend_random_recent  # noqa: E402


def vec(seed):
    """768차원 테스트 벡터. seed가 같으면 같은 벡터(=코사인 거리 0)."""
    import numpy as np
    rng = np.random.default_rng(seed)
    v = rng.normal(size=768)
    return (v / np.linalg.norm(v)).tolist()


@mock.patch("news.knowledge_bridge.get_completion_cached", return_value="(test comment)")
class CrossUserIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser("admin", "admin@test.local", "x")
        cls.alice = User.objects.create_user("alice")
        cls.bob = User.objects.create_user("bob")
        now = dj_tz.now()
        ent = {"PERSON": ["홍길동"], "ORG": ["뉴스노드"]}

        def mk(user, title, source, seed, days_ago=0, url=None):
            return Article.objects.create(
                user=user, title=title, url=url or f"https://news.example.com/{title}",
                source=source, region="KR", status=Article.Status.SAVED, summary=f"{title} 요약",
                category="IT/테크", entities=ent, embedding=vec(seed),
                created_at=now - dj_tz.timedelta(days=days_ago),
            )

        cls.alice_art = mk(cls.alice, "alice-own", Article.Source.USER_SAVED, seed=1)
        # bob의 기사: alice 기사와 벡터가 똑같고 과거 기사 → 막지 않으면 Bridge 1순위 후보가 됨
        cls.bob_art = mk(cls.bob, "bob-private", Article.Source.USER_SAVED, seed=1, days_ago=3,
                         url="https://news.example.com/shared")
        cls.rss_old = mk(cls.admin, "rss-old", Article.Source.RSS_CRAWLED, seed=2, days_ago=5,
                         url="https://news.example.com/shared")
        cls.rss_new = mk(cls.admin, "rss-new", Article.Source.RSS_CRAWLED, seed=3, days_ago=1)

    def setUp(self):
        cache.clear()

    def client_for(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def test_visible_articles_scope(self, _llm):
        ids = set(visible_articles(self.alice).values_list("id", flat=True))
        self.assertIn(self.alice_art.id, ids)
        self.assertIn(self.rss_old.id, ids)
        self.assertNotIn(self.bob_art.id, ids)

    def test_bridge_on_other_users_article_is_404(self, _llm):
        r = self.client_for(self.alice).get(f"/api/news/articles/{self.bob_art.id}/bridge/")
        self.assertEqual(r.status_code, 404)

    def test_bridge_candidates_exclude_other_users_articles(self, _llm):
        r = self.client_for(self.alice).get(f"/api/news/articles/{self.alice_art.id}/bridge/?region=KR")
        self.assertEqual(r.status_code, 200)
        body = str(r.data)
        self.assertNotIn("bob-private", body)

    def test_bridge_on_rss_article_is_allowed(self, _llm):
        r = self.client_for(self.alice).get(f"/api/news/articles/{self.rss_new.id}/bridge/")
        self.assertEqual(r.status_code, 200)

    def test_portfolio_and_fallback_never_return_other_users_articles(self, _llm):
        from news.models import UserProfile
        UserProfile.objects.create(user=self.alice, embedding_user=vec(1))
        for results in (recommend_mixed_portfolio(self.alice, region="KR"),
                        recommend_random_recent(self.alice, "KR", limit=10)):
            ids = {getattr(a, "id", None) or a.get("id") for a in results}
            self.assertNotIn(self.bob_art.id, ids)

    def test_stats_recent_fallback_excludes_other_users_articles(self, _llm):
        r = self.client_for(self.alice).get("/api/news/stats/?region=KR")
        self.assertEqual(r.status_code, 200)
        ids = {a["id"] for a in r.data.get("recent_articles", [])}
        self.assertNotIn(self.bob_art.id, ids)

    def test_log_links_to_rss_not_other_users_article(self, _llm):
        r = self.client_for(self.alice).post(
            "/api/news/logs/",
            {"article_url": "https://news.example.com/shared", "dwell_time": 10, "region": "KR"},
            format="json",
        )
        self.assertIn(r.status_code, (200, 201))
        log = UserActionLog.objects.filter(user=self.alice).latest("timestamp")
        self.assertEqual(log.article_id, self.rss_old.id)

    def test_log_prefers_own_article(self, _llm):
        self.client_for(self.bob).post(
            "/api/news/logs/",
            {"article_url": "https://news.example.com/shared", "dwell_time": 10, "region": "KR"},
            format="json",
        )
        log = UserActionLog.objects.filter(user=self.bob).latest("timestamp")
        self.assertEqual(log.article_id, self.bob_art.id)


# ---------------------------------------------------------------------------
# [보-4] API 호출 제한 + 데모 계정 제한
# ---------------------------------------------------------------------------
from rest_framework.throttling import SimpleRateThrottle  # noqa: E402

from news.access import DEMO_USERNAME  # noqa: E402

# 검증 단계에서 바로 400으로 끝나는 주소. 크롤링·GPT 없이 호출 횟수만 센다.
BLOCKED_URL = "http://127.0.0.1/"


def set_rates(**rates):
    """settings의 제한 숫자를 테스트 동안만 바꾼다."""
    return mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, rates)


class ThrottleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.alice = User.objects.create_user("alice")
        cls.bob = User.objects.create_user("bob")
        cls.demo = User.objects.create_user(DEMO_USERNAME)

    def setUp(self):
        cache.clear()

    def client_for(self, user, ip="203.0.113.1"):
        # 운영처럼 프록시(NPM)가 붙인 X-Forwarded-For의 마지막 주소를 방문자 IP로 쓴다 (NUM_PROXIES=1)
        c = APIClient(HTTP_X_FORWARDED_FOR=ip)
        if user:
            c.force_authenticate(user)
        return c

    def summarize(self, client):
        return client.post("/api/news/summarize/", {"url": BLOCKED_URL}, format="json")

    # --- 응답 형식 ---------------------------------------------------------
    def test_throttled_response_has_error_key_and_retry_after(self):
        c = self.client_for(None)
        for _ in range(10):
            self.assertEqual(c.post("/api/news/auth/demo/").status_code, 200)
        r = c.post("/api/news/auth/demo/")
        self.assertEqual(r.status_code, 429)
        self.assertIn("요청이 너무 많습니다", r.data["error"])
        self.assertEqual(r.data["message"], r.data["error"])  # 확장 데모 로그인은 message를 읽음
        self.assertTrue(r.has_header("Retry-After"))

    # --- 로그인: IP별 ------------------------------------------------------
    def test_auth_limit_is_per_ip(self):
        for _ in range(10):
            self.client_for(None, ip="203.0.113.1").post("/api/news/auth/demo/")
        self.assertEqual(self.client_for(None, ip="203.0.113.1").post("/api/news/auth/demo/").status_code, 429)
        self.assertEqual(self.client_for(None, ip="203.0.113.2").post("/api/news/auth/demo/").status_code, 200)

    def test_spoofed_forwarded_for_prefix_does_not_bypass(self):
        # 클라이언트가 앞쪽에 가짜 주소를 넣어도, 프록시가 붙인 마지막 주소로 센다
        for i in range(10):
            self.client_for(None, ip=f"10.9.9.{i}, 203.0.113.7").post("/api/news/auth/demo/")
        r = self.client_for(None, ip="10.9.9.99, 203.0.113.7").post("/api/news/auth/demo/")
        self.assertEqual(r.status_code, 429)

    # --- 요약: 사용자별 ----------------------------------------------------
    def test_summarize_hourly_limit_per_user(self):
        alice = self.client_for(self.alice)
        for _ in range(30):
            self.assertEqual(self.summarize(alice).status_code, 400)
        self.assertEqual(self.summarize(alice).status_code, 429)
        # 다른 사용자는 영향 없음
        self.assertEqual(self.summarize(self.client_for(self.bob)).status_code, 400)

    def test_hourly_block_does_not_eat_daily_quota(self):
        with set_rates(summarize_hour="2/hour", summarize_day="3/day"):
            alice = self.client_for(self.alice)
            self.summarize(alice), self.summarize(alice)
            for _ in range(5):  # 시간당 한도에 막힌 요청들
                self.assertEqual(self.summarize(alice).status_code, 429)
            day_key = f"throttle_summarize_day_{self.alice.pk}"
            self.assertEqual(len(cache.get(day_key)), 2)

    # --- 데모 계정 ---------------------------------------------------------
    def test_demo_summarize_limit_per_ip(self):
        visitor_a = self.client_for(self.demo, ip="198.51.100.1")
        for _ in range(5):
            self.assertEqual(self.summarize(visitor_a).status_code, 400)
        r = self.summarize(visitor_a)
        self.assertEqual(r.status_code, 429)
        self.assertIn("데모 체험 한도", r.data["error"])
        # 다른 방문자는 아직 쓸 수 있음
        self.assertEqual(self.summarize(self.client_for(self.demo, ip="198.51.100.2")).status_code, 400)

    def test_demo_summarize_total_limit(self):
        with set_rates(demo_summarize_total="3/day"):
            for i in range(3):
                self.assertEqual(self.summarize(self.client_for(self.demo, ip=f"198.51.100.{i}")).status_code, 400)
            r = self.summarize(self.client_for(self.demo, ip="198.51.100.200"))
            self.assertEqual(r.status_code, 429)
            self.assertIn("데모 체험 한도", r.data["error"])
            # 일반 사용자는 데모 한도와 무관
            self.assertEqual(self.summarize(self.client_for(self.alice)).status_code, 400)

    def test_demo_visitors_have_separate_general_limits(self):
        with set_rates(user="2/hour"):
            a = self.client_for(self.demo, ip="198.51.100.1")
            a.get("/api/news/graph/data/"), a.get("/api/news/graph/data/")
            self.assertEqual(a.get("/api/news/graph/data/").status_code, 429)
            b = self.client_for(self.demo, ip="198.51.100.2")
            self.assertEqual(b.get("/api/news/graph/data/").status_code, 200)

    # --- GPT 호출 API ------------------------------------------------------
    def test_ai_endpoint_hourly_limit(self):
        with set_rates(ai="2/hour"):
            alice = self.client_for(self.alice)
            alice.get("/api/news/articles/999999/bridge/")
            alice.get("/api/news/articles/999999/bridge/")
            self.assertEqual(alice.get("/api/news/articles/999999/bridge/").status_code, 429)

    # --- 데모 비밀번호 -----------------------------------------------------
    def test_demo_login_makes_password_unusable(self):
        self.demo.set_password("old-known-password")
        self.demo.save()
        r = self.client_for(None).post("/api/news/auth/demo/")
        self.assertEqual(r.status_code, 200)
        self.demo.refresh_from_db()
        self.assertFalse(self.demo.has_usable_password())


# ---------------------------------------------------------------------------
# [버-1] "이미 본 기사 제외" — 저장값(READ/SAVE 대문자)과 조회값 일치, 추천에서 제외
# ---------------------------------------------------------------------------
from news.models import UserProfile  # noqa: E402


class SeenArticleExclusionTests(TestCase):
    """
    alice의 취향 벡터와 가장 가까운 RSS 기사(rss_read)를 alice가 이미 읽었다.
    추천 묶음(3칸)에는 읽은 기사와 alice 자신의 기사가 나오면 안 된다.
    무작위가 섞여 있어서 여러 번 돌려 확인한다.
    """

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser("admin", "admin@test.local", "x")
        cls.alice = User.objects.create_user("alice")
        UserProfile.objects.create(user=cls.alice, embedding_user=vec(1))
        now = dj_tz.now()

        def mk(user, title, source, seed, category="IT/테크", days_ago=1):
            return Article.objects.create(
                user=user, title=title, url=f"https://news.example.com/{title}",
                source=source, region="KR", status=Article.Status.SAVED, summary=f"{title} 요약",
                category=category, article_type="INSIGHT", entities={}, embedding=vec(seed),
                created_at=now - dj_tz.timedelta(days=days_ago),
            )

        rss = Article.Source.RSS_CRAWLED
        cls.alice_own = mk(cls.alice, "alice-own", Article.Source.USER_SAVED, seed=1)
        cls.rss_read = mk(cls.admin, "rss-read", rss, seed=1)   # 취향과 똑같은 벡터 = 1순위 후보
        cls.rss_fresh = [
            mk(cls.admin, f"rss-{i}", rss, seed=10 + i, category=cat, days_ago=i)
            for i, cat in enumerate(["IT/테크", "IT/테크", "경제", "경제", "사회", "스포츠"], start=2)
        ]
        UserActionLog.objects.create(
            user=cls.alice, article=cls.rss_read, article_url=cls.rss_read.url,
            action=UserActionLog.ActionType.READ, region="KR", dwell_time=40,
        )
        # 외부 사이트 로그 (DB에 없는 기사 → article 없음)도 섞어 둔다
        UserActionLog.objects.create(
            user=cls.alice, article=None, article_url="https://elsewhere.example.com/x",
            action=UserActionLog.ActionType.READ, region="KR", dwell_time=40,
        )

    def test_seen_ids_match_stored_action_values(self):
        seen = set(UserActionLog.seen_article_ids(self.alice))
        self.assertEqual(seen, {self.rss_read.id})

    def test_click_is_not_counted_as_seen(self):
        UserActionLog.objects.create(
            user=self.alice, article=self.rss_fresh[0], article_url=self.rss_fresh[0].url,
            action=UserActionLog.ActionType.CLICK, region="KR", dwell_time=8,
        )
        self.assertNotIn(self.rss_fresh[0].id, UserActionLog.seen_article_ids(self.alice))

    def test_portfolio_excludes_read_and_own_articles(self):
        for _ in range(30):
            ids = {a["id"] for a in recommend_mixed_portfolio(self.alice, region="KR")}
            self.assertTrue(ids)
            self.assertNotIn(self.rss_read.id, ids, "이미 읽은 기사가 추천됨")
            self.assertNotIn(self.alice_own.id, ids, "내가 저장한 기사가 추천됨")

    def test_portfolio_falls_back_to_seen_when_nothing_else(self):
        # 남은 후보가 하나도 없으면 본 기사라도 보여 준다 (빈 화면 방지, 원래 의도)
        for art in self.rss_fresh:
            UserActionLog.objects.create(
                user=self.alice, article=art, article_url=art.url,
                action=UserActionLog.ActionType.SAVE, region="KR", dwell_time=999,
            )
        self.assertTrue(recommend_mixed_portfolio(self.alice, region="KR"))


# ---------------------------------------------------------------------------
# [테-1] 남은 빈틈: 비로그인 접근, 핵심 흐름(요약→저장), 읽기 로그, 개체명 매핑
#        + [버-3] 이미 저장된 기사 응답
# ---------------------------------------------------------------------------
import numpy as np  # noqa: E402

from news import nlp_utils  # noqa: E402


class SyncThread:
    """threading.Thread 대신: start()에서 바로 실행해 테스트에서 결과를 확인할 수 있게 한다."""
    def __init__(self, target=None, args=(), kwargs=None, **_):
        self.target, self.args, self.kwargs = target, args, kwargs or {}

    def start(self):
        self.target(*self.args, **self.kwargs)


class UnauthenticatedAccessTests(TestCase):
    """로그인하지 않으면 모든 API가 401이어야 한다 (로그인 API 제외)."""

    def test_all_apis_require_login(self):
        c = APIClient()
        cases = [
            ("post", "/api/news/summarize/"), ("post", "/api/news/save/"), ("post", "/api/news/logs/"),
            ("get", "/api/news/stats/"), ("get", "/api/news/graph/data/"),
            ("get", "/api/news/articles/1/bridge/"), ("get", "/api/news/rag/review/"),
            ("get", "/api/news/rag/external/"), ("post", "/api/news/auth/dashboard-code/"),
            ("get", "/api/news/me/export/"), ("post", "/api/news/me/delete/"),
        ]
        for method, path in cases:
            with self.subTest(path=path):
                r = getattr(c, method)(path, {}, format="json") if method == "post" else c.get(path)
                self.assertEqual(r.status_code, 401)


class CoreFlowTests(TestCase):
    """확장의 핵심 흐름: 요약(스트리밍) → 저장 → 백그라운드(임베딩, SAVE 로그, 취향 벡터)."""
    URL = "https://news.example.com/article-1"

    @classmethod
    def setUpTestData(cls):
        cls.alice = get_user_model().objects.create_user("alice")

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.alice)

    def summarize(self, url=None):
        with fake_dns(PUBLIC):
            return self.client.post("/api/news/summarize/", {"url": url or self.URL, "region": "KR"}, format="json")

    def make_article(self, status, summary="진짜 요약"):
        return Article.objects.create(
            user=self.alice, title="기사", url=self.URL, region="KR", status=status,
            summary=summary, category="IT/테크", embedding=vec(5),
        )

    @mock.patch("news.views.article_views.summarize_stream", return_value=iter(["첫째 줄\n", "둘째 줄"]))
    @mock.patch("news.views.article_views.extract_entities", return_value={"ORG": ["뉴스노드"]})
    @mock.patch("news.views.article_views.classify_news", return_value={"category": "IT/테크", "type": "INSIGHT"})
    @mock.patch("news.views.article_views.extract_article",
                return_value={"title": "제목", "content": "본문 " * 50, "thumbnail_url": None})
    def test_summarize_streams_and_saves_pending_article(self, *_):
        r = self.summarize()
        self.assertEqual(r.status_code, 200)
        body = b"".join(r.streaming_content).decode()
        self.assertEqual(body, "첫째 줄\n둘째 줄")
        art = Article.objects.get(user=self.alice, url=self.URL)
        self.assertEqual(art.status, Article.Status.PENDING)
        self.assertEqual((art.category, art.article_type, art.region), ("IT/테크", "INSIGHT", "KR"))
        self.assertEqual(art.entities, {"ORG": ["뉴스노드"]})
        self.assertEqual(art.summary, "첫째 줄\n둘째 줄")   # 스트리밍이 끝나면 요약도 저장

    @mock.patch("news.views.article_views.get_embedding", return_value=vec(1))
    @mock.patch("news.views.article_views.threading.Thread", SyncThread)
    def test_save_marks_saved_and_runs_background_task(self, emb):
        self.make_article(Article.Status.PENDING, summary="스트리밍 요약")
        r = self.client.post("/api/news/save/", {"url": self.URL, "summary": "확정 요약", "region": "KR"}, format="json")
        self.assertEqual(r.status_code, 200)
        art = Article.objects.get(user=self.alice, url=self.URL)
        self.assertEqual((art.status, art.summary), (Article.Status.SAVED, "확정 요약"))
        self.assertTrue(np.allclose(art.embedding, vec(1)))
        self.assertEqual(art.embedding_model, ai_service.EMBEDDING_MODEL)
        self.assertEqual(emb.call_args.args[0], "기사. 확정 요약")   # 본문이 없으면 요약, [카테고리] 접두어 없음
        self.assertTrue(UserActionLog.objects.filter(user=self.alice, article=art, action="SAVE").exists())
        self.assertTrue(np.allclose(UserProfile.objects.get(user=self.alice).embedding_user, vec(1)))

    @mock.patch("news.views.article_views.extract_article")
    def test_summarize_already_saved_returns_409_for_both_popup_versions(self, extract):
        self.make_article(Article.Status.SAVED)
        r = self.summarize()
        self.assertEqual(r.status_code, 409)
        self.assertTrue(r.data["is_saved"])                 # 현재 팝업이 보는 키
        self.assertEqual(r.data["status"], "ALREADY_SAVED")  # 웹스토어 v1.4.5 팝업이 보는 키
        self.assertIn("error", r.data)
        extract.assert_not_called()

    @mock.patch("news.views.article_views.threading.Thread")
    def test_save_on_already_saved_article_changes_nothing(self, thread):
        art = self.make_article(Article.Status.SAVED)
        r = self.client.post("/api/news/save/",
                             {"url": self.URL, "summary": '["이미 저장된 기사입니다!"]', "region": "KR"}, format="json")
        self.assertEqual(r.status_code, 200)
        art.refresh_from_db()
        self.assertEqual(art.summary, "진짜 요약")           # 요약을 덮어쓰지 않음
        thread.assert_not_called()                          # 임베딩·로그·취향 벡터를 다시 돌리지 않음
        self.assertFalse(UserActionLog.objects.filter(user=self.alice).exists())


class LogViewTests(TestCase):
    """읽기 로그: 체류 시간으로 CLICK/READ를 정하고, READ면 취향 벡터에 반영한다."""
    URL = "https://news.example.com/rss-1"

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser("admin", "admin@test.local", "x")
        cls.alice = User.objects.create_user("alice")
        cls.rss = Article.objects.create(
            user=cls.admin, title="rss", url=cls.URL, source=Article.Source.RSS_CRAWLED, region="KR",
            status=Article.Status.SAVED, embedding=vec(2),
        )

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.alice)

    def log(self, dwell, url=None, **extra):
        return self.client.post("/api/news/logs/",
                                {"article_url": url or self.URL, "dwell_time": dwell, "region": "KR", **extra},
                                format="json")

    def test_short_visit_is_click_without_vector_update(self):
        self.assertEqual(self.log(10).status_code, 201)
        self.assertEqual(UserActionLog.objects.get(user=self.alice).action, "CLICK")
        self.assertFalse(UserProfile.objects.filter(user=self.alice).exists())

    def test_long_read_on_internal_article_updates_vector(self):
        r = self.log(20)
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual(UserActionLog.objects.get(user=self.alice).action, "READ")
        self.assertTrue(np.allclose(UserProfile.objects.get(user=self.alice).embedding_user, vec(2)))

    def test_summary_signal_moves_vector_halfway(self):
        UserProfile.objects.create(user=self.alice, embedding_user=vec(1))
        self.assertEqual(self.log(999).status_code, 201)
        expected = np.array(vec(1)) * 0.5 + np.array(vec(2)) * 0.5
        self.assertTrue(np.allclose(UserProfile.objects.get(user=self.alice).embedding_user, expected))

    def test_read_right_after_save_is_skipped(self):
        UserActionLog.objects.create(user=self.alice, article=self.rss, article_url=self.URL, action="SAVE")
        r = self.log(20)
        self.assertEqual(r.data["status"], "skipped")
        self.assertEqual(UserActionLog.objects.filter(user=self.alice).count(), 1)

    @mock.patch("news.views.log_views.threading.Thread")
    def test_external_article_is_vectorized_in_background(self, thread):
        r = self.log(20, url="https://elsewhere.example.com/x", title="외부 기사 제목", description="설명")
        self.assertEqual(r.status_code, 201)
        thread.assert_called_once()
        self.assertIsNone(UserActionLog.objects.get(user=self.alice).article)


class EntityMappingTests(SimpleTestCase):
    """spaCy 결과를 표준 라벨(PERSON/ORG/GPE)로 바꾸고 잡음을 거른다. spaCy 대신 가짜 결과를 쓴다."""

    @staticmethod
    def fake_nlp(*ents):
        doc = SimpleNamespace(ents=[SimpleNamespace(text=t, label_=l) for t, l in ents])
        return lambda text: doc

    def test_korean_labels_are_mapped_and_noise_filtered(self):
        nlp = self.fake_nlp(("홍길동", "PS"), ("삼성전자", "OG"), ("서울", "LC"),
                            ("삼성전자", "OG"),   # 중복
                            ("김", "PS"),         # 한 글자
                            ("2026", "OG"),       # 숫자만
                            ("삼성,", "OG"),      # 문장부호
                            ("어제", "DT"))       # 대상 아닌 라벨
        with mock.patch.object(nlp_utils, "nlp_ko", nlp):
            self.assertEqual(nlp_utils.extract_entities("본문", region="KR"),
                             {"PERSON": ["홍길동"], "ORG": ["삼성전자"], "GPE": ["서울"]})

    def test_english_labels_for_au(self):
        nlp = self.fake_nlp(("Anthony Albanese", "PERSON"), ("Nvidia", "ORG"), ("Sydney", "GPE"), ("Monday", "DATE"))
        with mock.patch.object(nlp_utils, "nlp_en", nlp):
            self.assertEqual(nlp_utils.extract_entities("text", region="AU"),
                             {"PERSON": ["Anthony Albanese"], "ORG": ["Nvidia"], "GPE": ["Sydney"]})

    def test_empty_text_or_missing_model(self):
        self.assertEqual(nlp_utils.extract_entities("", region="KR"), {})
        with mock.patch.object(nlp_utils, "nlp_ko", None):
            self.assertEqual(nlp_utils.extract_entities("본문", region="KR"), {})


# ---------------------------------------------------------------------------
# [테-2] 배포·서버 이전 직후 점검 명령 (manage.py healthcheck)
# ---------------------------------------------------------------------------
from io import StringIO  # noqa: E402

from django.core.management import call_command  # noqa: E402
from django.core.management.base import CommandError  # noqa: E402

from news.management.commands import healthcheck as healthcheck_cmd  # noqa: E402


@override_settings(OPENAI_API_KEY="sk-test", SECRET_KEY="test-secret", DEBUG=False)
class HealthcheckCommandTests(TestCase):
    def run_cmd(self, *args):
        out = StringIO()
        call_command("healthcheck", *args, stdout=out)
        return out.getvalue()

    def test_quick_passes_on_migrated_db(self):
        out = self.run_cmd("--quick")
        self.assertIn("[OK  ] DB", out)
        self.assertIn("[OK  ] 마이그레이션: 모두 적용됨", out)
        self.assertIn("[WARN] RSS", out)          # 빈 테스트 DB: 경고일 뿐 실패가 아님
        self.assertIn("이상 없음", out)

    def test_pending_migration_fails_with_exit_code(self):
        fake_plan = [(SimpleNamespace(app_label="news", name="9999_fake"), False)]
        out = StringIO()
        with mock.patch.object(healthcheck_cmd.MigrationExecutor, "migration_plan", return_value=fake_plan):
            with self.assertRaises(CommandError):
                call_command("healthcheck", "--quick", stdout=out)
        self.assertIn("[FAIL] 마이그레이션: 적용 안 된 것 1개: news.9999_fake", out.getvalue())

    def test_full_run_checks_spacy(self):
        out = self.run_cmd()
        self.assertIn("[OK  ] spaCy", out)

    @mock.patch("news.ai_service.get_completion", return_value="OK")
    def test_openai_run_checks_embedding_model_and_dimension(self, _):
        with mock.patch("news.ai_service.get_embedding", return_value=[0.0] * 768):
            out = self.run_cmd("--quick", "--openai")
        self.assertIn("[OK  ] 임베딩: text-embedding-3-large 768차원", out)
        for bad in ([0.0] * 384, None):
            with self.subTest(bad=None if bad is None else len(bad)):
                with mock.patch("news.ai_service.get_embedding", return_value=bad):
                    with self.assertRaises(CommandError):
                        self.run_cmd("--quick", "--openai")

    def test_vectors_from_old_model_are_warned(self):
        owner = get_user_model().objects.create_user(username="vec_owner")
        Article.objects.create(user=owner, url="https://news.example.com/old-vec", title="old", embedding=vec(1),
                               embedding_model="paraphrase-multilingual-mpnet-base-v2")
        out = self.run_cmd("--quick")
        self.assertIn("[WARN] 데이터: 예전 모델로 만든 벡터 1개", out)

    def test_openai_failure_is_detected(self):
        with mock.patch("news.ai_service.get_completion", return_value=healthcheck_cmd.OPENAI_FAILURE_TEXT):
            with self.assertRaises(CommandError):
                self.run_cmd("--quick", "--openai")

    @override_settings(DEBUG=True)
    def test_debug_and_stale_rss_are_warnings_not_failures(self):
        owner = get_user_model().objects.create_user(username="rss_owner")
        Article.objects.create(
            user=owner, url="https://news.example.com/old", title="old", source=Article.Source.RSS_CRAWLED,
            created_at=dj_tz.now() - dj_tz.timedelta(days=10),
        )
        out = self.run_cmd("--quick")
        self.assertIn("[WARN] 설정: DEBUG=True", out)
        self.assertIn("3일 넘게 멈춤", out)
        self.assertIn("[WARN] 데이터: 임베딩 없는 기사 1개", out)


# ---------------------------------------------------------------------------
# [버-9] 한국어 개체명 끝의 조사 떼기
# ---------------------------------------------------------------------------
class KoreanParticleTests(SimpleTestCase):
    def test_strip_rules(self):
        cases = [
            ("서울에서", "nq+jca", "서울"),
            ("삼성전자는", "nq", "삼성전자"),              # 태그가 놓쳐도 '는'은 뗀다
            ("서울의", "nq", "서울"),
            ("한국은행이", "nq+jxc", "한국은행"),
            ("엔비디아가", "ncn+jca", "엔비디아"),
            ("김정은이", "nq+jco", "김정은"),              # 조사는 하나만
            ("경기도와", "nq+jcj", "경기도"),              # '도'는 떼지 않음
            ("서울 세종대로에서", "ncn+ncn+jcm", "서울 세종대로"),
            ("쿠팡을", "nq+jco", "쿠팡"),
            # 그대로 두어야 하는 것
            ("김정은", "nq", "김정은"),                    # 이름 끝 '은': 태그가 조사가 아니면 유지
            ("에스케이", "nq+jxt", "에스케이"),            # '케'는 받침이 없어 '이'가 조사일 수 없음
            ("카카오페이", "nq+jca", "카카오페이"),
            ("제주도", "nq", "제주도"),
            ("세종대로", "nq", "세종대로"),
            ("미에", "nq", "미에"),                        # 떼면 한 글자만 남음
            ("Nvidia", "", "Nvidia"),
        ]
        for text, tag, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(nlp_utils.strip_korean_particle(text, tag), expected)

    def test_extract_entities_merges_forms_with_particles(self):
        class Ent:
            def __init__(self, text, label, tag):
                self.text, self.label_, self._tag = text, label, tag

            def __getitem__(self, i):
                return SimpleNamespace(tag_=self._tag)

        doc = SimpleNamespace(ents=[Ent("서울에서", "LC", "nq+jca"), Ent("서울", "LC", "nq"),
                                    Ent("삼성전자는", "OG", "nq"), Ent("김정은이", "PS", "nq+jco")])
        with mock.patch.object(nlp_utils, "nlp_ko", lambda text: doc):
            self.assertEqual(nlp_utils.extract_entities("본문", region="KR"),
                             {"GPE": ["서울"], "ORG": ["삼성전자"], "PERSON": ["김정은"]})

    def test_english_entities_are_not_stripped(self):
        doc = SimpleNamespace(ents=[SimpleNamespace(text="Sydney", label_="GPE")])
        with mock.patch.object(nlp_utils, "nlp_en", lambda text: doc):
            self.assertEqual(nlp_utils.extract_entities("text", region="AU"), {"GPE": ["Sydney"]})


# ---------------------------------------------------------------------------
# [기-3] 발행일, RSS 시간대, [기-1] RSS GPT 상한
# ---------------------------------------------------------------------------
import time as _time  # noqa: E402
from datetime import datetime as _dt, timezone as _tz  # noqa: E402

import feedparser  # noqa: E402

from news import rss_tasks  # noqa: E402
from news.crawler import parse_published_date  # noqa: E402


def feed_entry(n, published=None):
    entry = feedparser.FeedParserDict(link=f"https://news.example.com/rss/{n}", title=f"RSS 기사 {n}")
    if published:
        entry["published_parsed"] = _time.strptime(published, "%Y-%m-%d %H:%M:%S")
    return entry


class PublishedDateParsingTests(SimpleTestCase):
    def test_feed_time_is_read_as_utc(self):
        # 피드의 01:21:58 UTC는 한국 시각 10:21:58이다. 예전 코드는 이걸 한국 01:21:58로 저장했다(9시간 이름).
        parsed = rss_tasks.parse_feed_time(feed_entry(1, "2026-02-11 01:21:58"))
        self.assertEqual(parsed, _dt(2026, 2, 11, 1, 21, 58, tzinfo=_tz.utc))
        self.assertEqual(dj_tz.localtime(parsed).strftime("%H:%M"), "10:21")

    def test_feed_time_falls_back_to_updated_or_none(self):
        entry = feed_entry(2)
        self.assertIsNone(rss_tasks.parse_feed_time(entry))
        entry["updated_parsed"] = _time.strptime("2026-03-01 00:00:00", "%Y-%m-%d %H:%M:%S")
        self.assertEqual(rss_tasks.parse_feed_time(entry), _dt(2026, 3, 1, tzinfo=_tz.utc))

    def test_page_date_becomes_local_midnight(self):
        parsed = parse_published_date("2026-02-11")
        local = dj_tz.localtime(parsed)
        self.assertEqual((local.date().isoformat(), local.hour), ("2026-02-11", 0))
        for bad in (None, "", "어제", "2026-13-40"):
            self.assertIsNone(parse_published_date(bad))


@mock.patch.object(rss_tasks.time, "sleep", lambda s: None)
@mock.patch.object(rss_tasks, "extract_entities", return_value={})
@mock.patch.object(rss_tasks, "get_final_url", side_effect=lambda url: url)
@mock.patch.object(rss_tasks, "extract_article",
                   side_effect=lambda url: {"title": f"제목 {url[-1]}", "content": "본문 " * 200, "thumbnail_url": None})
@mock.patch.object(rss_tasks.requests, "get", return_value=SimpleNamespace(status_code=200, content=b""))
@mock.patch.object(rss_tasks, "RSS_FEEDS", [{"name": "시험 피드", "url": "https://feed.example.com/rss",
                                             "region": "KR", "category_base": "경제", "terms": "ok"}])
class RssCollectorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        get_user_model().objects.create_superuser("admin", password=None)

    def collect(self, entries, **kwargs):
        with mock.patch.object(rss_tasks.feedparser, "parse", return_value=SimpleNamespace(entries=entries)), \
             mock.patch.object(rss_tasks, "classify_news", return_value={"category": "경제", "type": "FACT"}) as gpt:
            added = rss_tasks.run_rss_collector(**kwargs)
        return added, gpt

    def test_published_at_comes_from_feed(self, *_):
        self.collect([feed_entry(1, "2026-02-11 01:21:58"), feed_entry(2)])
        dated = Article.objects.get(url="https://news.example.com/rss/1")
        self.assertEqual(dated.published_at, _dt(2026, 2, 11, 1, 21, 58, tzinfo=_tz.utc))
        self.assertEqual(dated.created_at, dated.published_at)
        undated = Article.objects.get(url="https://news.example.com/rss/2")
        self.assertIsNone(undated.published_at)                     # 모르면 비워 둔다
        self.assertLess(dj_tz.now() - undated.created_at, dj_tz.timedelta(minutes=1))

    def test_max_new_caps_gpt_calls(self, *_):
        added, gpt = self.collect([feed_entry(n) for n in range(1, 6)], max_new=2)
        self.assertEqual((added, gpt.call_count), (2, 2))
        self.assertEqual(Article.objects.count(), 2)
        # 다음 실행에서는 남은 기사부터 이어서 수집
        added, gpt = self.collect([feed_entry(n) for n in range(1, 6)], max_new=2)
        self.assertEqual((added, Article.objects.count()), (2, 4))

    def test_one_feed_cannot_use_the_whole_cap(self, *_):
        # 피드 하나가 상한을 다 쓰면 뒤 피드는 매번 0개가 된다. 피드마다 PER_FEED_MAX까지만 (2026-12-15)
        feeds = [{"name": f"피드 {i}", "url": f"https://feed.example.com/{i}", "region": "KR", "category_base": "경제",
                  "terms": "ok"}
                 for i in (1, 2)]
        entries = {"https://feed.example.com/1": [feed_entry(n) for n in range(10, 16)],
                   "https://feed.example.com/2": [feed_entry(n) for n in range(20, 26)]}
        with mock.patch.object(rss_tasks, "RSS_FEEDS", feeds), mock.patch.object(rss_tasks, "PER_FEED_MAX", 2), \
             mock.patch.object(rss_tasks.requests, "get", side_effect=lambda url, **kw: SimpleNamespace(status_code=200, content=url)), \
             mock.patch.object(rss_tasks.feedparser, "parse", side_effect=lambda c: SimpleNamespace(entries=entries[c])), \
             mock.patch.object(rss_tasks, "classify_news", return_value={"category": "경제", "type": "FACT"}):
            added = rss_tasks.run_rss_collector(max_new=10)
        self.assertEqual(added, 4)
        urls = set(Article.objects.values_list("url", flat=True))
        self.assertEqual(urls, {f"https://news.example.com/rss/{n}" for n in (10, 11, 20, 21)})

    def test_short_article_is_skipped_before_gpt(self, _get, extract, *_):
        # 사진·속보처럼 본문이 짧은 기사는 GPT 분류 전에 건너뛴다 (2026-12-15, 비용·품질)
        extract.side_effect = lambda url: {"title": "제목", "thumbnail_url": None,
                                           "content": "짧은 본문 " * 10 if url.endswith("1") else "본문 " * 200}
        added, gpt = self.collect([feed_entry(1), feed_entry(2)], max_new=5)
        self.assertEqual((added, gpt.call_count), (1, 1))
        self.assertFalse(Article.objects.filter(url="https://news.example.com/rss/1").exists())


class RssCommandTests(TestCase):
    def test_fatal_error_exits_nonzero(self):
        with mock.patch("news.management.commands.collect_rss.run_rss_collector", side_effect=RuntimeError("down")):
            with self.assertRaises(CommandError):
                call_command("collect_rss", "--max-new", "5", stdout=StringIO())

    def test_max_new_is_passed(self):
        with mock.patch("news.management.commands.collect_rss.run_rss_collector", return_value=3) as run:
            out = StringIO()
            call_command("collect_rss", "--max-new", "7", stdout=out)
        run.assert_called_once_with(max_new=7)
        self.assertIn("새 기사 3건", out.getvalue())


class SummarizePublishedAtTests(TestCase):
    URL = "https://news.example.com/a/published"

    @mock.patch("news.views.article_views.summarize_stream", return_value=iter(["요약"]))
    @mock.patch("news.views.article_views.extract_entities", return_value={})
    @mock.patch("news.views.article_views.classify_news", return_value={"category": "IT/테크", "type": "FACT"})
    @mock.patch("news.views.article_views.extract_article",
                return_value={"title": "제목", "content": "본문 " * 50, "thumbnail_url": None,
                              "published_date": "2026-02-10"})
    def test_page_date_is_saved(self, *_):
        cache.clear()
        user = get_user_model().objects.create_user("pub_user")
        c = APIClient()
        c.force_authenticate(user)
        with fake_dns(PUBLIC):
            r = c.post("/api/news/summarize/", {"url": self.URL, "region": "KR"}, format="json")
        b"".join(r.streaming_content)
        art = Article.objects.get(user=user, url=self.URL)
        self.assertEqual(dj_tz.localtime(art.published_at).date().isoformat(), "2026-02-10")


class UpdateEntitiesCommandTests(TestCase):
    def test_default_only_empty_and_all_recomputes(self):
        owner = get_user_model().objects.create_user("ner_owner")
        filled = Article.objects.create(user=owner, url="https://news.example.com/n1", title="a",
                                        content="본문", entities={"ORG": ["삼성전자는"]})
        empty = Article.objects.create(user=owner, url="https://news.example.com/n2", title="b",
                                       content="본문", entities={})
        with mock.patch("news.management.commands.update_entities.extract_entities",
                        return_value={"ORG": ["삼성전자"]}):
            call_command("update_entities", stdout=StringIO())
            filled.refresh_from_db(); empty.refresh_from_db()
            self.assertEqual((filled.entities, empty.entities), ({"ORG": ["삼성전자는"]}, {"ORG": ["삼성전자"]}))
            call_command("update_entities", "--all", stdout=StringIO())
            filled.refresh_from_db()
            self.assertEqual(filled.entities, {"ORG": ["삼성전자"]})


# ---------------------------------------------------------------------------
# [성-3] 지식 그래프: 기사마다 보내던 유사도 쿼리(N+1)를 메모리 계산으로
# ---------------------------------------------------------------------------
from django.db import connection as _connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402
from pgvector.django import CosineDistance  # noqa: E402

from news import graph_service  # noqa: E402
from news.graph_service import nearest_semantic_pairs  # noqa: E402


class KnowledgeGraphTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("graph_user")
        rng = np.random.default_rng(7)
        centers = rng.normal(size=(3, 768))
        for i in range(12):
            v = centers[i % 3] + rng.normal(scale=0.6, size=768)   # 세 묶음 → 묶음 안에서는 가깝다
            Article.objects.create(
                user=cls.user, url=f"https://news.example.com/g{i}", title=f"g{i}", status=Article.Status.SAVED,
                category="경제" if i % 2 else "IT", embedding=v.tolist(), embedding_model=ai_service.EMBEDDING_MODEL,
                entities={"ORG": ["삼성전자", "한국은행"]} if i < 3 else {},
            )
        Article.objects.create(user=cls.user, url="https://news.example.com/novec", title="no vector",
                               status=Article.Status.SAVED)
        Article.objects.create(user=cls.user, url="https://news.example.com/rss-bg0", title="rss",
                               source=Article.Source.RSS_CRAWLED, embedding=centers[0].tolist(),
                               embedding_model=ai_service.EMBEDDING_MODEL)   # 배경 기사

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def old_semantic_pairs(self):
        """예전 구현(기사마다 pgvector 쿼리)을 그대로 재현한 기준값."""
        qs = Article.objects.filter(user=self.user, status=Article.Status.SAVED).exclude(embedding__isnull=True)
        pairs = set()
        for a in qs:
            sims = qs.annotate(distance=CosineDistance("embedding", a.embedding)).exclude(id=a.id) \
                     .filter(distance__lt=graph_service.DISTANCE_THRESHOLD).order_by("distance")[:graph_service.MAX_SEMANTIC_LINKS]
            for s in sims:
                if a.id < s.id:
                    pairs.add((a.id, s.id, round(1 - s.distance, 2)))
        return pairs

    def test_semantic_links_match_old_per_article_queries(self):
        r = self.client.get("/api/news/graph/data/")
        self.assertEqual(r.status_code, 200)
        links = r.json()["links"]
        new = {(int(l["source"].split("_")[1]), int(l["target"].split("_")[1]), l["value"])
               for l in links if l["type"] == "semantic"}
        self.assertTrue(new)                       # 시험 데이터에 실제로 연결이 생긴다
        self.assertEqual(new, self.old_semantic_pairs())
        self.assertTrue(any(l["type"] == "mention" for l in links))   # 개체 연결도 있다 (2026-12-15 개체 노드로 바뀜)

    def test_query_count_does_not_grow_with_articles(self):
        def count():
            with CaptureQueriesContext(_connection) as ctx:
                self.assertEqual(self.client.get("/api/news/graph/data/").status_code, 200)
            return len(ctx)
        before = count()
        for i in range(10):
            Article.objects.create(user=self.user, url=f"https://news.example.com/more{i}", title="more",
                                   status=Article.Status.SAVED, embedding=vec(i + 3),
                                   embedding_model=ai_service.EMBEDDING_MODEL)
        Article.objects.create(user=self.user, url="https://news.example.com/rss-bg", title="rss",
                               source=Article.Source.RSS_CRAWLED, embedding=vec(5),
                               embedding_model=ai_service.EMBEDDING_MODEL)   # 배경 기사가 늘어도 같다
        self.assertEqual(count(), before)

    def test_vectors_from_another_model_are_not_compared(self):
        Article.objects.filter(user=self.user).update(embedding_model="old-model")
        links = self.client.get("/api/news/graph/data/").json()["links"]
        self.assertFalse([l for l in links if l["type"] in ("semantic", "background")])

    def test_helper_edge_cases(self):
        self.assertEqual(nearest_semantic_pairs([], 0.45), [])
        self.assertEqual(nearest_semantic_pairs([(1, [1.0, 0.0])], 0.45), [])
        # 0벡터는 어떤 기사와도 연결되지 않는다
        self.assertEqual(nearest_semantic_pairs([(1, [0.0, 0.0]), (2, [0.0, 0.0])], 0.45), [])
        # 같은 방향이면 거리 0으로 연결, 작은 id가 앞
        [(a, b, d)] = nearest_semantic_pairs([(5, [1.0, 1.0]), (2, [2.0, 2.0])], 0.45)
        self.assertEqual((a, b), (2, 5))
        self.assertAlmostEqual(d, 0.0)


class GraphEntityRuleTests(SimpleTestCase):
    """그래프 개체 정리 규칙 (2026-12-15). 개체는 그래프의 주인공 노드가 되므로 잡음이 바로 보인다."""

    def test_korean_and_english_names_merge(self):
        for a, b in [("미국", "US"), ("미국", "United States"), ("트럼프", "Donald Trump"),
                     ("삼성전자", "Samsung Electronics"), ("엔비디아", "NVIDIA")]:
            self.assertEqual(graph_service.canonical_entity(a), graph_service.canonical_entity(b), (a, b))
        self.assertNotEqual(graph_service.canonical_entity("삼성전자"), graph_service.canonical_entity("삼성물산"))

    def test_anonymized_people_are_dropped(self):
        """기사 속 익명 표기('A씨', '김모 씨')는 기사마다 다른 사람이라 노드로 묶으면 안 된다 (운영 2026-12-15)."""
        names = ["A씨", "B 씨", "김모씨", "이모 씨", "AB씨", "김길리"]
        ranked = graph_service.rank_entities("A씨 사건", " ".join(names) * 2, {"PERSON": names})
        self.assertEqual([label for _, label, _ in ranked], ["김길리"])
        # 두 글자 영문 개체(MS, UK, EU)는 '씨'가 없으므로 남는다
        ranked = graph_service.rank_entities("MS UK EU", "MS UK EU", {"ORG": ["MS", "EU"], "GPE": ["UK"]})
        self.assertEqual(sorted(label for _, label, _ in ranked), ["EU", "MS", "UK"])

    def test_media_names_are_dropped(self):
        ranked = graph_service.rank_entities(
            "반도체 수출 회복", "연합뉴스 KBS뉴스 YTN 기자가 전했다. 삼성전자가 반도체 수출을 늘렸다.",
            {"ORG": ["연합뉴스", "KBS뉴스", "YTN", "삼성전자"]})
        self.assertEqual([label for _, label, _ in ranked], ["삼성전자"])

    def test_generic_place_kept_only_when_in_title(self):
        body = "미국 정부와 한국 정부가 만났다. 엔비디아가 발표했다."
        entities = {"GPE": ["미국", "한국"], "ORG": ["엔비디아"]}
        self.assertEqual([l for _, l, _ in graph_service.rank_entities("엔비디아 신제품", body, entities)], ["엔비디아"])
        self.assertIn("미국", [l for _, l, _ in graph_service.rank_entities("미국 대선 결과", body, entities)])

    def test_title_and_frequency_beat_extraction_order(self):
        # 예전 규칙: 개체를 인물→기관→장소로 이어 붙여 '앞 5개'만 씀 → 제목의 핵심 기관이 빠졌다
        people = [f"사람{i}" for i in range(6)]
        ranked = graph_service.rank_entities(
            "SK하이닉스 HBM 증설", "SK하이닉스가 증설한다. SK하이닉스 관계자는 말했다. " + " ".join(people),
            {"PERSON": people, "ORG": ["SK하이닉스"]})
        self.assertEqual(ranked[0][1], "SK하이닉스")
        self.assertLessEqual(len(ranked), graph_service.MAX_ENTITIES_PER_ARTICLE)

    def test_bad_entity_json_is_ignored(self):
        self.assertEqual(graph_service.rank_entities("t", "c", None), [])
        self.assertEqual(graph_service.rank_entities("t", "c", {"_status": "done", "ORG": ["", 3]}), [])


class GraphBackgroundTests(TestCase):
    """내 기사(저장 + 읽은 공용 기사)와 공용 RSS 배경 기사의 분리 (2026-12-15)."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.me = User.objects.create_user("graph_me")
        cls.other = User.objects.create_user("graph_other")
        cls.owner = User.objects.create_superuser("graph_rss_owner", password=None)

        def art(user, n, v, **kw):
            kw.setdefault("status", Article.Status.SAVED)
            kw.setdefault("entities", {"ORG": ["삼성전자"]})
            return Article.objects.create(user=user, url=f"https://news.example.com/bg{n}", title=f"삼성전자 기사 {n}",
                                          content="삼성전자 " * 5, embedding=v,
                                          embedding_model=ai_service.EMBEDDING_MODEL, **kw)
        rss = dict(source=Article.Source.RSS_CRAWLED, status=Article.Status.PENDING)
        cls.saved1 = art(cls.me, 1, vec(1))
        cls.saved2 = art(cls.me, 2, vec(2))
        cls.read_rss = art(cls.owner, 3, vec(3), **rss)          # 내가 읽은 공용 기사 → 내 기사
        UserActionLog.objects.create(user=cls.me, article=cls.read_rss, article_url=cls.read_rss.url,
                                     action=UserActionLog.ActionType.READ, dwell_time=60)
        cls.near_rss = art(cls.owner, 4, vec(1), **rss)          # saved1과 같은 벡터 → 배경
        cls.far_rss = art(cls.owner, 5, vec(99), **rss)          # 어느 내 기사와도 멀다 → 안 나옴
        cls.others = art(cls.other, 6, vec(1))                   # 남의 저장 기사 → 절대 안 나옴

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.me)

    def graph(self, query=""):
        r = self.client.get("/api/news/graph/data/" + query)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        return data, {n["id"]: n for n in data["nodes"]}

    def test_mine_and_background_are_separated(self):
        data, nodes = self.graph()
        a = lambda obj: f"article_{obj.id}"
        self.assertTrue(nodes[a(self.saved1)]["mine"])
        self.assertTrue(nodes[a(self.read_rss)]["mine"])           # 읽은 공용 기사는 내 기사
        self.assertFalse(nodes[a(self.near_rss)]["mine"])          # 가까운 공용 기사는 배경
        self.assertNotIn(a(self.far_rss), nodes)
        self.assertNotIn(a(self.others), nodes)
        bg_links = [l for l in data["links"] if l["type"] == "background"]
        self.assertIn((a(self.saved1), a(self.near_rss)), {(l["source"], l["target"]) for l in bg_links})
        self.assertEqual(data["meta"]["mine"], 3)
        self.assertEqual(data["meta"]["background"], 1)

    def test_background_can_be_turned_off(self):
        data, nodes = self.graph("?background=0")
        self.assertFalse(any(not n.get("mine", True) for n in nodes.values() if n["kind"] == "article"))
        self.assertEqual(data["meta"]["background"], 0)

    def test_entity_node_links_my_articles_only(self):
        data, nodes = self.graph()
        [entity] = [n for n in nodes.values() if n["kind"] == "entity"]
        self.assertEqual((entity["name"], entity["count"]), ("삼성전자", 3))
        targets = {l["source"] for l in data["links"] if l["type"] == "mention"}
        self.assertNotIn(f"article_{self.near_rss.id}", targets)  # 배경 기사는 개체에 연결하지 않는다

    def test_days_filter_uses_when_i_read_it(self):
        old = dj_tz.now() - dj_tz.timedelta(days=60)
        Article.objects.filter(id=self.saved2.id).update(created_at=old)
        _, nodes = self.graph("?days=30")
        self.assertNotIn(f"article_{self.saved2.id}", nodes)
        self.assertIn(f"article_{self.saved1.id}", nodes)
        _, nodes = self.graph("?days=bad")                      # 잘못된 값은 전체 기간
        self.assertIn(f"article_{self.saved2.id}", nodes)


# ---------------------------------------------------------------------------
# [성-4] 대시보드를 열 때마다 GPT를 다시 부르지 않기
# ---------------------------------------------------------------------------
from news import ai_service, knowledge_bridge, rag_service  # noqa: E402


class CompletionCacheTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_same_prompt_calls_gpt_once(self):
        with mock.patch.object(ai_service, "get_completion", return_value="답") as gpt:
            self.assertEqual(ai_service.get_completion_cached("p1", system_role="r"), "답")
            self.assertEqual(ai_service.get_completion_cached("p1", system_role="r"), "답")
            self.assertEqual(gpt.call_count, 1)
            ai_service.get_completion_cached("p2", system_role="r")       # 다른 프롬프트
            ai_service.get_completion_cached("p1", system_role="other")   # 다른 역할
            self.assertEqual(gpt.call_count, 3)

    def test_failure_is_not_cached(self):
        with mock.patch.object(ai_service, "get_completion", return_value=ai_service.COMPLETION_FAILURE_TEXT) as gpt:
            ai_service.get_completion_cached("p")
            ai_service.get_completion_cached("p")
        self.assertEqual(gpt.call_count, 2)

    def test_bridge_and_keywords_use_the_cache(self):
        self.assertIs(knowledge_bridge.get_completion_cached, ai_service.get_completion_cached)
        self.assertIs(rag_service.get_completion_cached, ai_service.get_completion_cached)


class DailyReviewCacheTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("review_user")
        for i in range(3):
            Article.objects.create(user=cls.user, url=f"https://news.example.com/r{i}", title=f"r{i}",
                                   summary="요약", status=Article.Status.SAVED, region="KR",
                                   created_at=dj_tz.now() - dj_tz.timedelta(days=3))

    def setUp(self):
        cache.clear()

    def test_same_review_all_day_and_new_one_next_day(self):
        with mock.patch.object(rag_service, "get_completion", return_value="질문입니다") as gpt:
            first = rag_service.review_past_knowledge(self.user, "KR")
            for _ in range(3):
                again = rag_service.review_past_knowledge(self.user, "KR")
                self.assertEqual((again["article"].id, again["comment"]), (first["article"].id, first["comment"]))
            self.assertEqual(gpt.call_count, 1)
            tomorrow = dj_tz.localdate() + dj_tz.timedelta(days=1)
            with mock.patch.object(rag_service.timezone, "localdate", return_value=tomorrow):
                rag_service.review_past_knowledge(self.user, "KR")
            self.assertEqual(gpt.call_count, 2)

    def test_failed_gpt_answer_is_not_fixed_for_the_day(self):
        with mock.patch.object(rag_service, "get_completion", return_value=ai_service.COMPLETION_FAILURE_TEXT) as gpt:
            rag_service.review_past_knowledge(self.user, "KR")
            rag_service.review_past_knowledge(self.user, "KR")
        self.assertEqual(gpt.call_count, 2)

    def test_deleted_article_gets_a_new_review(self):
        with mock.patch.object(rag_service, "get_completion", return_value="질문") as gpt:
            first = rag_service.review_past_knowledge(self.user, "KR")
            Article.objects.filter(id=first["article"].id).delete()
            second = rag_service.review_past_knowledge(self.user, "KR")
        self.assertNotEqual(second["article"].id, first["article"].id)
        self.assertEqual(gpt.call_count, 2)



# ---------------------------------------------------------------------------
# [보-5] 대시보드 진입: 영구 토큰 대신 일회용 코드
# ---------------------------------------------------------------------------
from django.test import Client  # noqa: E402
from rest_framework.authtoken.models import Token as _Token  # noqa: E402


# 화면을 그리는 테스트: 운영의 Manifest 저장소는 collectstatic 결과가 있어야 하므로, 테스트에서는 일반 저장소를 쓴다
PLAIN_STATIC = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=PLAIN_STATIC)
class DashboardCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("dash_user")
        cls.token = _Token.objects.create(user=cls.user)

    def setUp(self):
        cache.clear()

    def issue(self):
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Token {self.token.key}")
        r = api.post("/api/news/auth/dashboard-code/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["expires_in"], 60)
        self.assertNotEqual(r.data["code"], self.token.key)
        return r.data["code"]

    def test_code_logs_in_once_and_url_has_no_secret(self):
        code = self.issue()
        browser = Client()
        r = browser.get(f"/api/news/dashboard/?code={code}&region=AU")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/api/news/dashboard/?region=AU")    # 주소에 코드·토큰 없음
        self.assertEqual(browser.get(r["Location"]).status_code, 200)        # 세션으로 로그인됨
        # 같은 코드는 두 번 쓸 수 없다
        stranger = Client()
        r2 = stranger.get(f"/api/news/dashboard/?code={code}")
        self.assertEqual((r2.status_code, r2["Location"]), (302, "/"))

    def test_expired_or_unknown_code_goes_to_landing(self):
        code = self.issue()
        cache.clear()                                                          # 60초가 지난 것과 같음
        r = Client().get(f"/api/news/dashboard/?code={code}")
        self.assertEqual((r.status_code, r["Location"]), (302, "/"))
        r = Client().get("/api/news/dashboard/?code=" + "x" * 500)
        self.assertEqual((r.status_code, r["Location"]), (302, "/"))

    def test_legacy_token_url_still_works_for_old_extension(self):
        browser = Client()
        r = browser.get(f"/api/news/dashboard/?token={self.token.key}&region=KR")
        self.assertEqual((r.status_code, r["Location"]), (302, "/api/news/dashboard/?region=KR"))
        self.assertEqual(browser.get(r["Location"]).status_code, 200)



# ---------------------------------------------------------------------------
# [기-6] 내 데이터 내려받기·계정 삭제
# ---------------------------------------------------------------------------
import json as _json  # noqa: E402

from news.models import UserProfile as _UserProfile  # noqa: E402


class AccountDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.me = User.objects.create_user("me_user", email="me@example.com")
        cls.other = User.objects.create_user("other_user")
        cls.admin = User.objects.create_superuser("rss_admin", password=None)
        cls.demo = User.objects.create_user(DEMO_USERNAME)
        Article.objects.create(user=cls.me, url="https://news.example.com/mine", title="내 기사", summary="요약",
                               status=Article.Status.SAVED, embedding=vec(1), content="본문")
        Article.objects.create(user=cls.other, url="https://news.example.com/theirs", title="남의 기사")
        cls.rss = Article.objects.create(user=cls.admin, url="https://news.example.com/rss", title="공용 RSS",
                                         source=Article.Source.RSS_CRAWLED)
        UserActionLog.objects.create(user=cls.me, article_url="https://news.example.com/mine", action="READ", dwell_time=30)
        _UserProfile.objects.create(user=cls.me, embedding_user=vec(1))
        _Token.objects.create(user=cls.me)

    def setUp(self):
        cache.clear()

    def client_for(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def test_export_contains_only_my_data_without_content_vectors_or_token(self):
        r = self.client_for(self.me).get("/api/news/me/export/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment;", r["Content-Disposition"])
        data = _json.loads(r.content)
        self.assertEqual(data["account"]["email"], "me@example.com")
        self.assertEqual([a["title"] for a in data["articles"]], ["내 기사"])
        self.assertEqual([l["action"] for l in data["reading_logs"]], ["READ"])
        self.assertTrue(data["taste_profile"]["has_vector"])
        raw = r.content.decode()
        for secret in ("본문", "embedding", _Token.objects.get(user=self.me).key, "남의 기사"):
            self.assertNotIn(secret, raw)

    def test_delete_requires_confirm_word(self):
        r = self.client_for(self.me).post("/api/news/me/delete/", {"confirm": "yes"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertTrue(get_user_model().objects.filter(pk=self.me.pk).exists())

    def test_delete_removes_account_and_all_my_data_only(self):
        r = self.client_for(self.me).post("/api/news/me/delete/", {"confirm": "DELETE"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["deleted"], {"articles": 1, "reading_logs": 1, "daily_pages": 0})
        self.assertFalse(get_user_model().objects.filter(pk=self.me.pk).exists())
        self.assertFalse(Article.objects.filter(url="https://news.example.com/mine").exists())
        self.assertFalse(UserActionLog.objects.filter(article_url="https://news.example.com/mine").exists())
        self.assertFalse(_UserProfile.objects.filter(user_id=self.me.pk).exists())
        self.assertFalse(_Token.objects.filter(user_id=self.me.pk).exists())
        # 남의 기사와 공용 RSS 기사는 그대로
        self.assertTrue(Article.objects.filter(url="https://news.example.com/theirs").exists())
        self.assertTrue(Article.objects.filter(pk=self.rss.pk).exists())

    def test_demo_and_admin_accounts_cannot_be_deleted(self):
        for user in (self.demo, self.admin):
            with self.subTest(user=user.username):
                r = self.client_for(user).post("/api/news/me/delete/", {"confirm": "DELETE"}, format="json")
                self.assertEqual(r.status_code, 403)
                self.assertTrue(get_user_model().objects.filter(pk=user.pk).exists())
        self.assertTrue(Article.objects.filter(pk=self.rss.pk).exists())

    def test_session_delete_needs_csrf_token(self):
        from django.test import Client as _Client
        browser = _Client(enforce_csrf_checks=True)
        browser.force_login(self.me)
        r = browser.post("/api/news/me/delete/", _json.dumps({"confirm": "DELETE"}), content_type="application/json")
        self.assertEqual(r.status_code, 403)                        # CSRF 토큰 없이 다른 사이트가 지우게 할 수 없다
        self.assertTrue(get_user_model().objects.filter(pk=self.me.pk).exists())


# ---------------------------------------------------------------------------
# 임베딩을 OpenAI text-embedding-3-large(768차원)로 바꿈 (평가: docs/eval/embeddings/REPORT.md)
# ---------------------------------------------------------------------------
from news.models import UserProfile as _Profile  # noqa: E402
from news.recommendation import rebuild_user_vectors  # noqa: E402

MPNET = "paraphrase-multilingual-mpnet-base-v2"


def fake_embeddings_response(texts):
    """client.embeddings.create 응답 흉내. 순서를 뒤섞어 돌려준다 (index로 다시 맞추는지 확인)."""
    data = [SimpleNamespace(index=i, embedding=[float(i)] * 768) for i in range(len(texts))]
    return SimpleNamespace(data=list(reversed(data)))


class EmbeddingFunctionTests(SimpleTestCase):
    def test_input_is_title_and_first_1000_chars_without_category(self):
        art = SimpleNamespace(title=" 제목\n", content="가" * 1500, summary="요약", category="IT/테크")
        text = ai_service.article_embedding_input(art)
        self.assertEqual(text, "제목. " + "가" * 1000)

    def test_short_or_missing_content_falls_back_to_summary(self):
        for content in (None, "", "짧은 본문"):
            with self.subTest(content=content):
                art = SimpleNamespace(title="제목", content=content, summary="요약\n둘째 줄", category="x")
                self.assertEqual(ai_service.article_embedding_input(art), "제목. 요약 둘째 줄")
        self.assertEqual(ai_service.embedding_input("제목만", ""), "제목만")

    def test_embed_texts_batches_and_requests_768_dimensions(self):
        texts = [f"글 {i}" for i in range(250)]
        with mock.patch.object(ai_service.client.embeddings, "create",
                               side_effect=lambda **kw: fake_embeddings_response(kw["input"])) as create:
            vectors = ai_service.embed_texts(texts)
        self.assertEqual([len(c.kwargs["input"]) for c in create.call_args_list], [100, 100, 50])
        for c in create.call_args_list:
            self.assertEqual((c.kwargs["model"], c.kwargs["dimensions"]), ("text-embedding-3-large", 768))
        self.assertEqual(len(vectors), 250)
        self.assertEqual(vectors[1][0], 1.0)          # 응답 순서가 섞여도 입력 순서대로
        self.assertEqual(vectors[101][0], 1.0)

    def test_get_embedding_returns_none_on_empty_or_failure(self):
        with mock.patch.object(ai_service.client.embeddings, "create", side_effect=RuntimeError("down")) as create:
            self.assertIsNone(ai_service.get_embedding("기사"))
            self.assertIsNone(ai_service.get_embedding("  "))
        self.assertEqual(create.call_count, 1)        # 빈 글은 API를 부르지 않음


class VectorizeArticlesCommandTests(TestCase):
    """vectorize_articles: 없는 벡터·예전 모델 벡터를 바꾸고, 다 바꾸면 취향 벡터를 다시 만든다."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user("vec_owner")
        cls.reader = User.objects.create_user("vec_reader")
        mk = lambda n, **kw: Article.objects.create(user=cls.owner, url=f"https://news.example.com/v{n}",
                                                   title=f"기사{n}", content="본문 " * 100, **kw)
        cls.missing = mk(1)
        cls.old_a = mk(2, embedding=vec(2), embedding_model=MPNET)
        cls.old_b = mk(3, embedding=vec(3), embedding_model=MPNET)
        cls.current = mk(4, embedding=vec(4), embedding_model=ai_service.EMBEDDING_MODEL)
        _Profile.objects.create(user=cls.reader, embedding_user=vec(99))   # 예전 모델 공간의 취향 벡터

    def fake_embed(self, texts):
        self.embedded += list(texts)
        return [vec(1000 + int(t.split(".")[0].removeprefix("기사"))) if t.startswith("기사") else vec(5000)
                for t in texts]

    def setUp(self):
        self.embedded = []
        patcher = mock.patch.object(ai_service, "embed_texts", side_effect=self.fake_embed)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cmd(self, *args):
        out = StringIO()
        call_command("vectorize_articles", *args, stdout=out)
        return out.getvalue()

    def test_converts_missing_and_old_model_vectors_only(self):
        out = self.run_cmd()
        self.assertIn("대상 3개 (예전 모델 벡터 2개 포함)", out)
        for art, n in ((self.missing, 1), (self.old_a, 2), (self.old_b, 3)):
            art.refresh_from_db()
            self.assertEqual(art.embedding_model, ai_service.EMBEDDING_MODEL)
            self.assertTrue(np.allclose(art.embedding, vec(1000 + n)))
        self.current.refresh_from_db()
        self.assertTrue(np.allclose(self.current.embedding, vec(4)))   # 이미 지금 모델이면 건드리지 않음
        self.assertEqual(len(self.embedded), 3)
        self.assertIn("대상 0개", self.run_cmd())

    def test_failure_keeps_finished_batches_and_resumes(self):
        calls = {"n": 0}

        def flaky(texts):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("network")
            return self.fake_embed(texts)

        with mock.patch.object(ai_service, "EMBEDDING_BATCH_SIZE", 1), \
             mock.patch.object(ai_service, "embed_texts", side_effect=flaky):
            with self.assertRaises(CommandError):
                self.run_cmd()
        self.missing.refresh_from_db()
        self.assertEqual(self.missing.embedding_model, ai_service.EMBEDDING_MODEL)   # 첫 묶음은 저장됨
        self.old_a.refresh_from_db()
        self.assertEqual(self.old_a.embedding_model, MPNET)
        out = self.run_cmd()                                                          # 다시 실행하면 남은 것만
        self.assertIn("대상 2개", out)
        self.assertEqual(Article.objects.exclude(embedding_model=ai_service.EMBEDDING_MODEL).count(), 0)

    def test_profiles_rebuilt_only_when_no_old_vectors_remain(self):
        out = self.run_cmd("--limit", "2")
        self.assertIn("취향 벡터는 아직 그대로", out)
        self.assertTrue(np.allclose(_Profile.objects.get(user=self.reader).embedding_user, vec(99)))
        out = self.run_cmd()
        self.assertIn("취향 벡터 다시 만듦", out)
        self.assertIsNone(_Profile.objects.get(user=self.reader).embedding_user)    # 읽기 기록이 없으면 비움


class RebuildUserVectorsTests(TestCase):
    """읽기 기록을 시간순으로 다시 따라가 취향 벡터를 만든다 (로그 API와 같은 반영 비율)."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("replay_user")
        cls.a = Article.objects.create(user=cls.user, url="https://news.example.com/r1", title="r1",
                                       embedding=vec(1), embedding_model=ai_service.EMBEDDING_MODEL)
        cls.b = Article.objects.create(user=cls.user, url="https://news.example.com/r2", title="r2",
                                       embedding=vec(2), embedding_model=ai_service.EMBEDDING_MODEL)
        t0 = dj_tz.now() - dj_tz.timedelta(days=1)
        rows = [  # (분, 기사, 행동, 체류 시간)
            (0, cls.a, "SAVE", 999),        # 첫 기록 → 그대로 시작
            (1, cls.a, "CLICK", 10),        # 클릭은 반영 안 함
            (2, cls.b, "READ", 999),        # 요약 → 0.5
            (3, None, "READ", 20),          # 외부 기사 정독 → 0.05 (제목·설명을 임베딩)
            (4, cls.b, "READ", 5),          # 15초 이하 READ는 0
        ]
        for minute, art, action, dwell in rows:
            log = UserActionLog.objects.create(
                user=cls.user, article=art, article_url=art.url if art else "https://elsewhere.example.com/x",
                action=action, dwell_time=dwell, title="외부 기사 제목" if art is None else "", description="설명")
            UserActionLog.objects.filter(pk=log.pk).update(timestamp=t0 + dj_tz.timedelta(minutes=minute))

    def test_replays_logs_with_same_weights_as_log_api(self):
        embed = mock.Mock(return_value=[vec(3)])
        result = rebuild_user_vectors(embed=embed)
        embed.assert_called_once_with(["외부 기사 제목. 설명"])
        expected = np.array(vec(1))
        expected = expected * 0.5 + np.array(vec(2)) * 0.5
        expected = expected * 0.95 + np.array(vec(3)) * 0.05
        self.assertTrue(np.allclose(_Profile.objects.get(user=self.user).embedding_user, expected))
        self.assertEqual(result, {"users": 1, "logs": 3, "external": 1})


@mock.patch("news.knowledge_bridge.get_completion_cached", return_value="(설명)")
class BridgeThresholdTests(TestCase):
    """Bridge는 평가로 정한 거리 문턱보다 먼 기사를 연결하지 않는다 (예전 0.65는 무관한 기사가 대부분 통과)."""

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("bridge_user")
        cls.anchor = Article.objects.create(user=cls.user, url="https://news.example.com/anchor", title="앵커",
                                            region="KR", summary="s", embedding=np.eye(768)[0].tolist(),
                                            embedding_model=ai_service.EMBEDDING_MODEL)

    def make(self, distance):
        """앵커와 코사인 거리가 정확히 distance인 기사."""
        e1, e2 = np.eye(768)[0], np.eye(768)[1]
        cos = 1 - distance
        return Article.objects.create(
            user=self.user, url=f"https://news.example.com/t{distance}", title=f"거리 {distance}", region="KR",
            summary="s", embedding=(cos * e1 + np.sqrt(1 - cos ** 2) * e2).tolist(),
            embedding_model=ai_service.EMBEDDING_MODEL)

    def verdict(self):
        return knowledge_bridge.get_slot_b_verdict(self.user, self.anchor, "KR", [self.user.id], [self.anchor.id])

    def test_far_article_is_not_connected(self, gpt):
        self.make(0.55)                       # 예전 문턱(0.65)이면 통과했을 거리
        self.assertIsNone(self.verdict())
        gpt.assert_not_called()

    def test_close_article_is_connected(self, gpt):
        self.make(0.30)
        self.assertIsNotNone(self.verdict())
        gpt.assert_called_once()


# ---------------------------------------------------------------------------
# 운영 정적 파일: collectstatic (2026-12-15 새 서버 리허설에서 발견)
# 운영 저장소(CompressedManifest)는 JS·CSS가 가리키는 파일(소스맵 등)이 없으면 collectstatic을 멈추고,
# 그러면 web이 뜨지 않는다. 로컬(DEBUG)·다른 테스트는 일반 저장소라 드러나지 않는다.
# ---------------------------------------------------------------------------
import tempfile  # noqa: E402

from django.conf import settings as _settings  # noqa: E402


class ProductionCollectstaticTests(SimpleTestCase):
    def test_collectstatic_succeeds_with_production_storage(self):
        self.assertEqual(_settings.STORAGES["staticfiles"]["BACKEND"],
                         "whitenoise.storage.CompressedManifestStaticFilesStorage")
        with tempfile.TemporaryDirectory() as root, override_settings(STATIC_ROOT=root):
            call_command("collectstatic", interactive=False, verbosity=0)


# ---------------------------------------------------------------------------
# 구글 뉴스 주소 풀기 (2026-12-15 피드 점검에서 발견)
# googlenewsdecoder 0.2.2는 성공을 {"success": True, "decoded_url": ...}로 알려 준다.
# 예전 코드는 "status" 키만 봐서, 풀기에 성공해도 구글 주소 그대로 본문을 가져오려다 실패했다(구글 피드 3개 전부).
# ---------------------------------------------------------------------------
class GoogleNewsDecodeTests(SimpleTestCase):
    GOOGLE = "https://news.google.com/rss/articles/CBMiAAA?oc=5"

    def test_success_key_from_current_library(self):
        with mock.patch.object(rss_tasks, "gnewsdecoder",
                               return_value={"success": True, "decoded_url": "https://news.example.com/a/1"}):
            self.assertEqual(rss_tasks.get_final_url(self.GOOGLE), "https://news.example.com/a/1")

    def test_old_status_key_still_works(self):
        with mock.patch.object(rss_tasks, "gnewsdecoder",
                               return_value={"status": True, "decoded_url": "https://news.example.com/a/2"}):
            self.assertEqual(rss_tasks.get_final_url(self.GOOGLE), "https://news.example.com/a/2")

    def test_failure_keeps_original_url(self):
        with mock.patch.object(rss_tasks, "gnewsdecoder", return_value={"success": False, "message": "x"}):
            self.assertEqual(rss_tasks.get_final_url(self.GOOGLE), self.GOOGLE)

    def test_non_google_url_is_not_decoded(self):
        with mock.patch.object(rss_tasks, "gnewsdecoder") as dec:
            self.assertEqual(rss_tasks.get_final_url("https://news.example.com/b"), "https://news.example.com/b")
            dec.assert_not_called()


class NumericMonthFeedDateTests(SimpleTestCase):
    """노컷뉴스 피드는 'Tue, 15 12 2026 18:15:18 +0900'처럼 월을 숫자로 쓴다.
    feedparser는 이를 1월 1일로 잘못 읽어, 발행일이 틀린 채 저장될 뻔했다 (2026-12-15)."""

    def test_numeric_month_is_parsed_correctly(self):
        entry = feedparser.parse(
            b'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
            b'<item><title>a</title><link>https://news.example.com/n/1</link>'
            b'<pubDate>Tue, 15 12 2026 18:15:18 +0900</pubDate></item></channel></rss>'
        ).entries[0]
        self.assertEqual(rss_tasks.parse_feed_time(entry), _dt(2026, 12, 15, 9, 15, 18, tzinfo=_tz.utc))

    def test_standard_rfc822_still_works(self):
        entry = feedparser.parse(
            b'<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
            b'<item><title>a</title><link>https://news.example.com/n/2</link>'
            b'<pubDate>Tue, 15 Dec 2026 05:34:14 +0000</pubDate></item></channel></rss>'
        ).entries[0]
        self.assertEqual(rss_tasks.parse_feed_time(entry), _dt(2026, 12, 15, 5, 34, 14, tzinfo=_tz.utc))


# ---------------------------------------------------------------------------
# 대화형 GPT 모델 교체 (gpt-4o-mini 2027-01-14 종료 → gpt-6-luna)
# ---------------------------------------------------------------------------
def strict_chat_api(content="답"):
    """
    2026-12-28에 실제 API로 확인한 규칙을 흉내 낸다.
    - gpt-6-luna: 추론을 끄지(reasoning_effort="none") 않으면 temperature를 받지 않는다 (400)
    - gpt-4o-mini: reasoning_effort를 모른다 (400)
    """
    calls = []

    def create(**kw):
        calls.append(kw)
        if kw["model"].startswith("gpt-4o"):
            if "reasoning_effort" in kw:
                raise RuntimeError("400 Unrecognized request argument supplied: reasoning_effort")
        elif kw.get("reasoning_effort") != "none" and "temperature" in kw:
            raise RuntimeError("400 Unsupported value: 'temperature'")
        if kw.get("stream"):
            return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=content))])])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

    return mock.patch.object(ai_service.client.chat.completions, "create", side_effect=create), calls


class ChatModelTests(SimpleTestCase):
    def test_default_model_is_not_the_retired_one(self):
        self.assertEqual(ai_service.CHAT_MODEL, "gpt-6-luna")

    def test_classification_works_and_is_not_the_silent_fallback(self):
        # 오류가 나면 classify_news는 조용히 '일반/FACT'를 돌려준다. 그 값이 아닌 진짜 답이 와야 한다
        patch, calls = strict_chat_api('{"category": "IT/테크", "type": "INSIGHT"}')
        with patch:
            self.assertEqual(ai_service.classify_news("본문"), {"category": "IT/테크", "type": "INSIGHT"})
        self.assertEqual(calls[0]["temperature"], 0.1)

    def test_every_chat_call_turns_reasoning_off(self):
        # 추론을 켜 두면 추론 토큰이 출력 요금으로 붙고 느려진다
        patch, calls = strict_chat_api("답")
        with patch:
            self.assertEqual(ai_service.get_completion("질문"), "답")
            self.assertEqual("".join(ai_service.summarize_stream("본문")), "답")
            ai_service.classify_news("본문")
        self.assertEqual([c.get("reasoning_effort") for c in calls], ["none"] * 3)

    def test_models_without_reasoning_can_still_be_configured(self):
        # OPENAI_CHAT_MODEL=gpt-4o..., OPENAI_REASONING_EFFORT= (빈 값) 으로 되돌릴 수 있다
        patch, calls = strict_chat_api("답")
        with patch, mock.patch.object(ai_service, "CHAT_MODEL", "gpt-4o"), \
                mock.patch.object(ai_service, "CHAT_REASONING_EFFORT", "", create=True):
            self.assertEqual(ai_service.get_completion("질문"), "답")
        self.assertNotIn("reasoning_effort", calls[0])


# ---------------------------------------------------------------------------
# [기-5] 내 서재 검색 1단계 (키워드)
# ---------------------------------------------------------------------------
import unicodedata  # noqa: E402

from news import search_service  # noqa: E402


class SearchTermTests(SimpleTestCase):
    def hit(self, query, text):
        return all(t.matches(text) for t in search_service.parse_terms(search_service.clean_query(query)))

    def test_korean_matches_with_particles(self):
        for text in ("금리가 올랐다", "기준금리를 동결", "금리"):
            self.assertTrue(self.hit("금리", text), text)

    def test_short_english_needs_whole_word(self):
        self.assertTrue(self.hit("AI", "새 AI가 나왔다"))
        self.assertTrue(self.hit("ai", "An AI model"))
        self.assertFalse(self.hit("AI", "He said the rain"))
        self.assertFalse(self.hit("US", "Tell us more"))        # 짧은 대문자 약어는 대소문자를 구분
        self.assertFalse(self.hit("IT", "it is raining"))

    def test_longer_english_matches_word_start(self):
        self.assertTrue(self.hit("chip", "Chipmakers rally"))
        self.assertFalse(self.hit("rate", "corporate profit"))

    def test_korean_and_english_names_find_each_other(self):
        self.assertTrue(self.hit("트럼프", "Trump signs order"))
        self.assertTrue(self.hit("Trump", "트럼프 대통령이 서명"))
        self.assertTrue(self.hit("일론 머스크", "Elon Musk said"))
        self.assertTrue(self.hit("elon musk", "머스크가 말했다"))
        self.assertFalse(self.hit("미국", "Join us today"))      # 별칭 US가 us에 걸리지 않는다

    def test_alias_does_not_widen_to_a_part_of_the_query(self):
        self.assertFalse(self.hit("삼성전자", "삼성생명 실적"))
        self.assertTrue(self.hit("삼성", "삼성생명 실적"))

    def test_query_cleaning(self):
        self.assertEqual(search_service.clean_query("  금리 \x00\n 인상 "), "금리 인상")
        self.assertEqual(search_service.clean_query(unicodedata.normalize("NFD", "금리")), "금리")
        for bad in (None, 3, ["금리"], "", " 금 ", "\x00\x00\x00", "가" * 101):
            with self.assertRaises(search_service.SearchQueryError, msg=repr(bad)):
                search_service.clean_query(bad)

    def test_highlight_parts_rebuild_the_text(self):
        parts = search_service.highlight("미국 금리, 금리 인상", search_service.parse_terms("금리"))
        self.assertEqual("".join(p["text"] for p in parts), "미국 금리, 금리 인상")
        self.assertEqual([p["text"] for p in parts if p["hit"]], ["금리", "금리"])


class SearchApiTests(TestCase):
    URL = "/api/news/search/"

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.me = User.objects.create_user("search_me")
        cls.other = User.objects.create_user("search_other")
        cls.owner = User.objects.create_superuser("search_rss_owner", password=None)
        cls.n = 0

        def art(user, title, **kw):
            cls.n += 1
            kw.setdefault("status", Article.Status.SAVED)
            return Article.objects.create(user=user, url=f"https://news.example.com/s{cls.n}", title=title, **kw)
        rss = dict(source=Article.Source.RSS_CRAWLED, status=Article.Status.PENDING)
        cls.in_body = art(cls.me, "본문에만", content="앞부분 " * 40 + "반도체를 만든다")
        cls.in_summary = art(cls.me, "요약에만", summary="반도체 수출 증가")
        cls.in_entity = art(cls.me, "개체에만", entities={"ORG": ["반도체협회"]})
        cls.in_title = art(cls.me, "반도체 호황", content="삼성전자 실적")
        cls.not_saved = art(cls.me, "반도체 요약만 함", status=Article.Status.PENDING)
        cls.others = art(cls.other, "반도체 남의 기사")
        cls.read_rss = art(cls.owner, "반도체 읽은 공용", **rss)
        cls.public = art(cls.owner, "반도체 공용", **rss)
        cls.public_body = art(cls.owner, "공용 본문에만", content="반도체", **rss)
        UserActionLog.objects.create(user=cls.me, article=cls.read_rss, article_url=cls.read_rss.url,
                                     action=UserActionLog.ActionType.READ, dwell_time=60)
        UserActionLog.objects.create(user=cls.me, article=cls.others, article_url=cls.others.url,
                                     action=UserActionLog.ActionType.READ, dwell_time=60)

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.me)

    def search(self, q, **extra):
        r = self.client.post(self.URL, {"q": q, **extra}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def ids(self, part):
        return [i["id"] for i in part["items"]]

    def test_my_articles_ranked_by_where_it_matched(self):
        data = self.search("반도체")
        self.assertEqual(self.ids(data["mine"]), [self.read_rss.id, self.in_title.id, self.in_entity.id,
                                                  self.in_summary.id, self.in_body.id])
        self.assertEqual([i["matched"] for i in data["mine"]["items"]],
                         ["title", "title", "entities", "summary", "content"])

    def test_never_shows_unsaved_or_other_peoples_articles(self):
        data = self.search("반도체")
        shown = self.ids(data["mine"]) + self.ids(data["public"])
        self.assertNotIn(self.not_saved.id, shown)
        self.assertNotIn(self.others.id, shown)

    def test_public_section_is_separate_and_optional(self):
        data = self.search("반도체")
        self.assertEqual(self.ids(data["public"]), [self.public.id])   # 읽은 것은 위에, 본문에만 있는 것은 제외
        self.assertNotIn("public", self.search("반도체", public=False))

    def test_every_word_must_match_but_may_be_in_different_fields(self):
        self.assertEqual(self.ids(self.search("반도체 삼성전자")["mine"]), [self.in_title.id])
        self.assertEqual(self.search("반도체 없는말")["mine"]["total"], 0)

    def test_snippet_shows_the_matching_part_of_the_body(self):
        item = self.search("반도체")["mine"]["items"][-1]
        self.assertIn({"text": "반도체", "hit": True}, item["snippet"])
        self.assertTrue(item["snippet"][0]["text"].startswith("…"))

    def test_entity_type_names_and_regex_characters_are_not_matched(self):
        self.assertEqual(self.search("ORG")["mine"]["total"], 0)
        for q in (".*", "(반도체", "[a-", "\\d+", "%%"):
            self.assertEqual(self.search(q)["mine"]["total"], 0, q)

    def test_bad_query_is_400_with_a_message(self):
        for q in ("", "금", None, ["반도체"], "가" * 101):
            r = self.client.post(self.URL, {"q": q}, format="json")
            self.assertEqual(r.status_code, 400)
            self.assertTrue(r.json()["error"])

    def test_login_and_csrf_are_required_and_get_is_refused(self):
        self.assertEqual(APIClient().post(self.URL, {"q": "반도체"}, format="json").status_code, 401)
        self.assertEqual(self.client.get(self.URL + "?q=반도체").status_code, 405)
        browser = APIClient(enforce_csrf_checks=True)
        browser.force_login(self.me)
        self.assertEqual(browser.post(self.URL, {"q": "반도체"}, format="json").status_code, 403)

    def test_query_count_does_not_grow_with_articles(self):
        def count():
            with CaptureQueriesContext(_connection) as ctx:
                self.search("반도체")
            return len(ctx)
        before = count()
        for i in range(10):
            Article.objects.create(user=self.me, url=f"https://news.example.com/more{i}", title=f"반도체 {i}",
                                   status=Article.Status.SAVED)
        self.assertEqual(count(), before)

    def test_no_ai_call(self):
        with mock.patch.object(ai_service, "client") as client:
            self.search("반도체")
        self.assertEqual(client.mock_calls, [])


@override_settings(STORAGES=PLAIN_STATIC)
class SearchPageTests(TestCase):
    def test_dashboard_has_the_search_tab_in_both_languages(self):
        user = get_user_model().objects.create_user("search_page")
        browser = APIClient()
        browser.force_login(user)
        for region, label in (("KR", "저장하거나 읽은 기사에서 찾기"), ("AU", "Search articles you saved or read")):
            html = browser.get(f"/api/news/dashboard/?region={region}").content.decode()
            self.assertIn('id="view-library"', html)
            self.assertIn('id="search-form"', html)
            self.assertIn(label, html)
            # 메뉴는 Today · Library · Graph 세 개
            self.assertEqual(re.findall(r'class="menu-item[^"]*" data-target="([^"]+)"', html),
                             ["view-today", "view-library", "view-knowledge"])


@override_settings(STORAGES=PLAIN_STATIC)
class PrivacyPolicyTests(TestCase):
    """개인정보처리방침이 실제로 수집하는 것과 맞는지. 한국어·영어 모두 확인한다."""

    def setUp(self):
        html = APIClient().get("/api/news/privacy/").content.decode()
        self.en, self.kr = html.split('<div id="kr">')

    def test_policy_does_not_deny_the_reading_log(self):
        self.assertNotIn("do not track", self.en)
        self.assertNotIn("브라우징 기록(History)은 수집하지 않습니다", self.kr)

    def test_policy_lists_what_the_reading_log_sends(self):
        for word in ("Context Learning", "time you spend", "scroll depth", "clicks", "only after you agree"):
            self.assertIn(word, self.en)
        for word in ("문맥 학습", "머문 시간", "스크롤 깊이", "클릭 수", "동의한 뒤에만"):
            self.assertIn(word, self.kr)

    def test_policy_names_every_outside_service(self):
        for text in (self.en, self.kr):
            for name in ("AWS", "OpenAI", "NewsAPI", "Limited Use"):
                self.assertIn(name, text)
        self.assertIn("Naver", self.en)
        self.assertIn("네이버", self.kr)


# ---------------------------------------------------------------------------
# 기사 글이 화면에서 코드로 실행되지 않게 (저장형 XSS)
# ---------------------------------------------------------------------------
import re  # noqa: E402
from pathlib import Path  # noqa: E402


class NoHtmlFromStringsTests(SimpleTestCase):
    """
    기사 제목·요약·주소는 바깥에서 온 글이다. 문자열로 HTML을 만들면 악성 기사 하나로 코드가 실행된다.
    우리 JS는 modules/dom.js로 요소를 만들고 글은 textContent로만 넣는다.
    """
    FORBIDDEN = re.compile(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|onclick=[\"']")

    def test_our_scripts_never_build_html_from_strings(self):
        news = Path(__file__).resolve().parent
        files = [p for root in (news / "static/news/js", news.parents[1] / "extension_src") for p in root.rglob("*.js")]
        self.assertGreater(len(files), 5)
        found = [f"{p.name}:{n}" for p in files for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                 if self.FORBIDDEN.search(line) and not line.strip().startswith("//")]
        self.assertEqual(found, [])

    def test_window_open_goes_through_the_url_check(self):
        js = Path(__file__).resolve().parent / "static/news/js"
        users = {p.name for p in js.rglob("*.js") if "window.open(" in p.read_text(encoding="utf-8")}
        self.assertEqual(users, {"dom.js"})


# ---------------------------------------------------------------------------
# [기-2] 같은 사건을 다시 추천하지 않기
# ---------------------------------------------------------------------------
def vec_at(base, distance, seed):
    """base에서 코사인 거리가 정확히 distance인 단위 벡터."""
    base, other = np.array(base), np.array(vec(seed))
    other = other - (other @ base) * base
    cos = 1 - distance
    return (cos * base + np.sqrt(1 - cos ** 2) * other / np.linalg.norm(other)).tolist()


class SameStoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_superuser("story_rss_owner", password=None)
        cls.me = User.objects.create_user("story_me")
        cls.newcomer = User.objects.create_user("story_new")            # 취향 벡터 없음
        UserProfile.objects.create(user=cls.me, embedding_user=vec(1))
        cls.now = dj_tz.now()
        cls.mine = cls.article(cls.me, "mine", vec(1), source=Article.Source.USER_SAVED)
        cls.fresh = [cls.article(cls.owner, f"fresh{i}", vec(100 + i), category=c)
                     for i, c in enumerate(["경제", "경제", "사회", "사회", "스포츠"])]

    @classmethod
    def article(cls, user, name, embedding, days_ago=0, **kw):
        kw.setdefault("url", f"https://news.example.com/story-{name}")
        kw.setdefault("source", Article.Source.RSS_CRAWLED)
        kw.setdefault("category", "IT/테크")
        return Article.objects.create(user=user, title=name, embedding=embedding, status=Article.Status.SAVED, region="KR",
                                      embedding_model=ai_service.EMBEDDING_MODEL, article_type="INSIGHT",
                                      created_at=cls.now - dj_tz.timedelta(days=days_ago), **kw)

    def recommended(self, user=None, times=25):
        """여러 번 추천받아 나온 묶음들 (무작위가 섞여 있다)."""
        return [[a["id"] for a in recommend_mixed_portfolio(user or self.me, region="KR")] for _ in range(times)]

    def shown(self, **kw):
        return {i for ids in self.recommended(**kw) for i in ids}

    def test_copy_with_the_same_url_is_not_recommended(self):
        copy = self.article(self.owner, "copy", vec(1), days_ago=40, url=self.mine.url)
        self.assertNotIn(copy.id, self.shown())

    def test_same_url_is_enough_even_without_a_close_vector(self):
        UserActionLog.objects.create(user=self.me, article=None, article_url=self.fresh[0].url,   # 수집되기 전에 읽은 기사
                                     action=UserActionLog.ActionType.READ, region="KR", dwell_time=40)
        self.assertNotIn(self.fresh[0].id, self.shown())

    def test_another_papers_story_i_already_read_is_not_recommended(self):
        same = self.article(self.owner, "same", vec_at(vec(1), 0.15, 50), days_ago=2)
        self.assertNotIn(same.id, self.shown())

    def test_similar_but_much_later_news_is_still_recommended(self):
        later = self.article(self.owner, "later", vec_at(vec(1), 0.15, 50), days_ago=30)
        self.assertIn(later.id, self.shown())

    def test_nearly_identical_text_is_dropped_whatever_the_date(self):
        reprint = self.article(self.owner, "reprint", vec_at(vec(1), 0.05, 50), days_ago=30)
        self.assertNotIn(reprint.id, self.shown())

    def test_same_topic_is_not_treated_as_the_same_story(self):
        topic = self.article(self.owner, "topic", vec_at(vec(1), 0.28, 50))
        self.assertIn(topic.id, self.shown())

    def test_three_cards_never_repeat_one_story(self):
        base = vec_at(vec(1), 0.4, 60)
        group = {self.article(self.owner, f"paper{i}", vec_at(base, 0.05, 70 + i)).id for i in range(6)}
        sets = self.recommended()
        self.assertTrue(all(len(group & set(ids)) <= 1 for ids in sets), sets)
        self.assertTrue(any(group & set(ids) for ids in sets))          # 하나는 남는다

    def test_vectors_from_different_models_are_not_compared(self):
        other = self.article(self.owner, "other-model", vec(1))
        Article.objects.filter(id=other.id).update(embedding_model="old-model")
        self.assertIn(other.id, self.shown())

    def test_new_user_gets_recent_articles_without_repeats(self):
        group = {self.article(self.owner, f"new{i}", vec_at(vec(200), 0.05, 80 + i)).id for i in range(6)}
        for ids in self.recommended(user=self.newcomer):
            self.assertLessEqual(len(group & set(ids)), 1)

    def test_shows_something_when_everything_is_a_repeat(self):
        Article.objects.filter(id__in=[a.id for a in self.fresh]).delete()
        copy = self.article(self.owner, "only", vec(1))
        self.assertEqual(self.shown(times=3), {copy.id})


# ---------------------------------------------------------------------------
# [기-8] 장애 알림: 점검용 주소, 실패가 오류로 기록되는지, 점검 스크립트
# ---------------------------------------------------------------------------
import os  # noqa: E402
import subprocess  # noqa: E402

from django.db import OperationalError  # noqa: E402

from news.views import health_views  # noqa: E402


class HealthEndpointTests(TestCase):
    URL = "/api/news/health/"

    def test_ok_without_login(self):
        r = self.client.get(self.URL)
        self.assertEqual((r.status_code, r.json()), (200, {"status": "ok"}))
        self.assertIn("no-store", r["Cache-Control"])

    def test_database_down_is_503_and_hides_the_reason(self):
        with mock.patch.object(health_views, "connection") as conn, self.assertLogs("news", "ERROR"):
            conn.cursor.side_effect = OperationalError("could not connect to server db:5432 user=secret")
            r = self.client.get(self.URL)
        self.assertEqual((r.status_code, r.json()), (503, {"status": "error"}))

    def test_only_reading_is_allowed(self):
        self.assertEqual(self.client.post(self.URL).status_code, 405)


class OpenAIFailureIsLoggedTests(TestCase):
    """GPT 호출 실패는 화면 동작은 그대로 두고 ERROR로 남아야 알림이 셀 수 있다."""

    def setUp(self):
        patcher = mock.patch.object(ai_service, "_chat", side_effect=RuntimeError("down"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_classify(self):
        with self.assertLogs("news.ai_service", "ERROR"):
            self.assertEqual(ai_service.classify_news("본문", region="KR"), {"category": "일반", "type": "FACT"})

    def test_summary(self):
        with self.assertLogs("news.ai_service", "ERROR"):
            with self.assertRaises(ai_service.SummaryFailed):   # 오류 문구를 요약문처럼 내보내지 않는다
                list(ai_service.summarize_stream("본문", region="KR"))

    def test_completion(self):
        with self.assertLogs("news.ai_service", "ERROR"):
            self.assertEqual(ai_service.get_completion("질문"), ai_service.COMPLETION_FAILURE_TEXT)


class MonitorScriptTests(SimpleTestCase):
    """scripts/monitor.sh를 가짜 curl·docker·openssl·df로 돌린다 (밖으로 아무것도 보내지 않음)."""
    SCRIPT = _settings.BASE_DIR.parent / "scripts" / "monitor.sh"
    STUBS = {
        "curl": '''for url; do :; done
body=""; prev=""; for a; do [ "$prev" = --data-raw ] && body="$a"; prev="$a"; done
case "$url" in
  https://hc-ping.com/*) printf '%s\\n%s\\n' "$url" "$body" >> "$OUT/pings"; printf '%s' "${PING_REPLY:-OK}" ;;
  */api/news/health/) printf '%s' "${SITE_CODE:-200}"; exit "${SITE_RC:-0}" ;;
  *rdap*) printf '{"events":[{"eventAction":"expiration","eventDate":"%s"}]}' "$DOMAIN_EXPIRES" ;;
  *) exit 99 ;;
esac''',
        "docker": '''case "$*" in
  *healthcheck*) printf '%s\\n' "$HEALTH_OUT"; exit "${HEALTH_RC:-0}" ;;
  *logs*) printf '%s\\n' "$LOGS"; exit "${LOGS_RC:-0}" ;;
  *) exit "${BACKUP_RC:-0}" ;;
esac''',
        "openssl": 'cat > /dev/null; [ "$1" = x509 ] && exit "${CERT_RC:-0}"; exit 0',
        "df": 'printf "Filesystem Blocks Used Available Capacity Mounted\\n/dev/root 1 1 1 %s%% /\\n" "${DISK:-20}"',
    }

    def run_check(self, name, key="test-key", days=200, **env):
        with tempfile.TemporaryDirectory() as tmp:
            for cmd, body in self.STUBS.items():
                path = os.path.join(tmp, cmd)
                with open(path, "w") as f:
                    f.write("#!/bin/bash\n" + body + "\n")
                os.chmod(path, 0o755)
            expires = (dj_tz.now() + dj_tz.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            done = subprocess.run(
                ["bash", str(self.SCRIPT), name], capture_output=True, text=True, timeout=30,
                env={"PATH": f"{tmp}:{os.environ['PATH']}", "HOME": tmp, "OUT": tmp, "PING_KEY": key,
                     "BACKUP_DIR": f"{tmp}/backups", "RETRY_DELAY": "0", "LOGS": "", "HEALTH_OUT": "", "DOMAIN_EXPIRES": expires, **env})
            pings = os.path.join(tmp, "pings")
            ping = open(pings, encoding="utf-8").read() if os.path.exists(pings) else ""
        return done, ping

    def assertPing(self, ping, slug):
        self.assertEqual(ping.splitlines()[0], f"https://hc-ping.com/test-key/{slug}")

    def test_site_ok_and_down(self):
        done, ping = self.run_check("site")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertPing(ping, "news-site")
        for env, words in [({"SITE_RC": "22", "SITE_CODE": "503"}, "503"), ({"SITE_RC": "6"}, "도메인"), ({"SITE_RC": "60"}, "인증서"),
                           ({"SITE_CODE": "000"}, "000")]:       # curl이 0으로 끝나도 200이 아니면 실패
            done, ping = self.run_check("site", **env)
            self.assertPing(ping, "news-site/fail")
            self.assertIn(words, ping)
            self.assertEqual(done.returncode, 1)

    def test_errors_are_counted_but_their_text_is_not_sent(self):
        done, ping = self.run_check("errors", LOGS="[2026-12-28 10:00:00,1] INFO news: 오류 없음 ERROR 아님")
        self.assertPing(ping, "news-errors")
        logs = ("[2026-12-28 10:00:00,1] ERROR news.ai_service: private-title\nTraceback\n"
                "[2026-12-28 10:00:01 +0000] [7] [CRITICAL] WORKER TIMEOUT")
        done, ping = self.run_check("errors", LOGS=logs)
        self.assertPing(ping, "news-errors/fail")
        self.assertIn("2", ping.split("\n", 1)[1])
        self.assertNotIn("private-title", ping)

    def test_unreadable_logs_are_a_failure(self):
        self.assertPing(self.run_check("errors", LOGS_RC="1")[1], "news-errors/fail")

    def test_daily(self):
        done, ping = self.run_check("daily", HEALTH_OUT="[OK  ] DB: fine")
        self.assertPing(ping, "news-daily")
        self.assertEqual(done.returncode, 0, done.stdout)
        cases = [({"HEALTH_RC": "1", "HEALTH_OUT": "[OK  ] DB: a\n[FAIL] OpenAI: secret detail"}, "OpenAI"),
                 ({"DISK": "91"}, "91"), ({"CERT_RC": "1"}, "인증서"), ({"days": 20}, "도메인"),
                 ({"DOMAIN_EXPIRES": "garbage"}, "도메인")]
        for env, words in cases:
            _, ping = self.run_check("daily", **env)
            self.assertPing(ping, "news-daily/fail")
            self.assertIn(words, "\n".join(line for line in ping.splitlines() if "[FAIL]" in line))
            self.assertNotIn("secret detail", ping)

    def test_backup_failure_is_reported(self):
        self.assertPing(self.run_check("backup", BACKUP_RC="1")[1], "news-backup/fail")

    def test_without_a_key_nothing_is_sent(self):
        done, ping = self.run_check("site", key="")
        self.assertEqual((ping, done.returncode), ("", 0))
        self.assertIn("PING_KEY", done.stdout)

    def test_unknown_slug_reply_is_noticed(self):
        done, _ = self.run_check("site", PING_REPLY="OK (not found)")
        self.assertEqual(done.returncode, 2)
        self.assertIn("not found", done.stderr)

    def test_unknown_check_name(self):
        done, ping = self.run_check("typo")
        self.assertEqual((done.returncode, ping), (64, ""))


# ---------------------------------------------------------------------------
# 요약 실패 문구를 기사 요약으로 저장하지 않기
# ---------------------------------------------------------------------------
def gpt_chunks(*texts, fail=False):
    """OpenAI 스트리밍 응답 흉내. fail=True면 마지막에 끊긴다."""
    for text in texts:
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
    if fail:
        raise RuntimeError("secret-internal-detail")


class SummaryFailureTests(TestCase):
    URL = "https://news.example.com/article-1"

    def setUp(self):
        cache.clear()
        self.alice = get_user_model().objects.create_user("alice")
        self.client = APIClient()
        self.client.force_authenticate(self.alice)
        for name, value in (
            ("extract_article", {"title": "제목", "content": "본문 " * 50, "thumbnail_url": None}),
            ("classify_news", {"category": "IT/테크", "type": "FACT"}),
            ("extract_entities", {}),
        ):
            patcher = mock.patch(f"news.views.article_views.{name}", return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def summarize(self, region="KR", **chat):
        with fake_dns(PUBLIC), mock.patch.object(ai_service, "_chat", **chat):
            r = self.client.post("/api/news/summarize/", {"url": self.URL, "region": region}, format="json")
            body = b"".join(r.streaming_content).decode() if r.streaming else r.content.decode()
        return r, body

    def stored(self):
        return Article.objects.get(user=self.alice, url=self.URL)

    def test_call_failure_is_an_error_response_not_a_summary(self):
        for region, word in (("KR", "요약하지 못했습니다"), ("AU", "Could not summarize")):
            with self.subTest(region=region), self.assertLogs("news.ai_service", "ERROR"):
                r, body = self.summarize(region, side_effect=RuntimeError("secret-internal-detail"))
                self.assertEqual(r.status_code, 503)          # 팝업은 오류 응답이면 저장 버튼을 보여 주지 않는다
                self.assertIn(word, r.json()["error"])
                self.assertNotIn("secret-internal-detail", body)
                self.assertFalse(self.stored().summary)

    def test_empty_answer_is_a_failure(self):
        with self.assertLogs("news.ai_service", "ERROR"):
            r, _ = self.summarize(return_value=gpt_chunks("", None))
        self.assertEqual(r.status_code, 503)
        self.assertFalse(self.stored().summary)

    def test_failure_keeps_an_earlier_summary(self):
        Article.objects.create(user=self.alice, title="기사", url=self.URL, region="KR", summary="예전 요약",
                               status=Article.Status.PENDING)
        with self.assertLogs("news.ai_service", "ERROR"):
            self.summarize(side_effect=RuntimeError("down"))
        self.assertEqual(self.stored().summary, "예전 요약")

    def test_cut_off_summary_is_not_stored_and_cannot_be_saved(self):
        for region in ("KR", "AU"):
            with self.subTest(region=region):
                with self.assertLogs("news.ai_service", "ERROR"):
                    r, body = self.summarize(region, return_value=gpt_chunks("첫째 줄", fail=True))
                self.assertEqual(r.status_code, 200)          # 이미 보내기 시작해서 상태 코드는 못 바꾼다
                self.assertTrue(body.startswith("첫째 줄"))
                self.assertNotIn("secret-internal-detail", body)
                self.assertFalse(self.stored().summary)

                # 팝업은 화면의 글을 그대로 저장 요청으로 보낸다
                with mock.patch("news.views.article_views.threading.Thread") as thread:
                    r = self.client.post("/api/news/save/", {"url": self.URL, "summary": body, "region": region},
                                         format="json")
                self.assertEqual(r.status_code, 409)
                self.assertIn("error", r.json())
                self.assertEqual(self.stored().status, Article.Status.PENDING)
                thread.assert_not_called()

    def test_database_failure_after_the_summary_is_not_added_to_the_text(self):
        broken = SimpleNamespace(content="본문", save=mock.Mock(side_effect=RuntimeError("secret-internal-detail")))
        with mock.patch("news.views.article_views.Article.objects.update_or_create", return_value=(broken, True)), \
             self.assertLogs("news.views.article_views", "ERROR"):
            _, body = self.summarize(return_value=gpt_chunks("첫째 줄"))
        self.assertEqual(body, "첫째 줄")

    def test_normal_summary_still_works(self):
        r, body = self.summarize(return_value=gpt_chunks("", "첫째 줄\n", "둘째 줄", None))
        self.assertEqual((r.status_code, body), (200, "첫째 줄\n둘째 줄"))
        self.assertEqual(self.stored().summary, body)


# ---------------------------------------------------------------------------
# 공간 화면(활자 전광판 3D). 서버는 화면 틀만 주고, 데이터는 그래프 API를 그대로 쓴다.
# ---------------------------------------------------------------------------
@override_settings(STORAGES=PLAIN_STATIC)
class SpacePageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("space_user")

    def test_anonymous_goes_to_landing(self):
        res = Client().get("/api/news/space/")
        self.assertEqual((res.status_code, res["Location"]), (302, "/"))

    def test_page_loads_only_our_own_files(self):
        client = Client()
        client.force_login(self.user)
        html = client.get("/api/news/space/").content.decode()
        self.assertIn("news/vendor/three-0.188.0/three.module.min.js", html)
        self.assertIn("news/js/space.js", html)
        self.assertNotIn("https://", html)          # CDN·외부 글꼴을 부르지 않는다
        self.assertIn('lang="ko"', html)

    def test_region_changes_the_language_and_bad_values_fall_back(self):
        client = Client()
        client.force_login(self.user)
        self.assertIn("Billboard space", client.get("/api/news/space/?region=AU").content.decode())
        html = client.get('/api/news/space/?region="><script>').content.decode()
        self.assertIn('data-region="KR"', html)
        self.assertNotIn("<script>", html.split("</aside>")[0])

    def test_dashboard_links_to_the_space(self):
        client = Client()
        client.force_login(self.user)
        self.assertIn('href="/api/news/space/?region=AU"', client.get("/api/news/dashboard/?region=AU").content.decode())


class SpaceScriptTests(SimpleTestCase):
    STATIC = Path(__file__).resolve().parent / "static/news"

    def test_three_core_keeps_the_name_the_module_imports(self):
        module = (self.STATIC / "vendor/three-0.188.0/three.module.min.js").read_text(encoding="utf-8")
        self.assertIn('from"./three.core.js"', module)
        self.assertTrue((self.STATIC / "vendor/three-0.188.0/three.core.js").exists())

    def test_script_uses_the_graph_api_and_no_outside_address(self):
        js = (self.STATIC / "js/space.js").read_text(encoding="utf-8")
        self.assertIn("/api/news/graph/data/", js)
        self.assertNotIn("https://", js)
        self.assertNotIn("TextureLoader", js)        # 기사 사진을 3D 안에 넣지 않는다


# ---------------------------------------------------------------------------
# 오늘의 지면: 하루 한 장을 차려 놓고 사용자가 세 칸(연결·한 줄·고르기)을 채운다
# ---------------------------------------------------------------------------
from news.access import my_articles  # noqa: E402
from news.models import DailyPage  # noqa: E402


@override_settings(STORAGES=PLAIN_STATIC)
class TodayPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_superuser("today_rss_owner", password=None)
        cls.me = User.objects.create_user("today_me")
        cls.other = User.objects.create_user("today_other")
        cls.demo = User.objects.create_user(DEMO_USERNAME)
        UserProfile.objects.create(user=cls.me, embedding_user=vec(1))
        now = dj_tz.now()

        def article(user, name, seed, source, days_ago=0, **kw):
            return Article.objects.create(
                user=user, title=name, summary=f"{name} 요약", url=f"https://news.example.com/today-{name}",
                embedding=vec(seed), embedding_model=ai_service.EMBEDDING_MODEL, status=Article.Status.SAVED,
                region="KR", source=source, article_type="INSIGHT", category=kw.pop("category", "경제"),
                created_at=now - dj_tz.timedelta(days=days_ago), **kw)

        cls.mine = [article(cls.me, f"mine{i}", 10 + i, Article.Source.USER_SAVED, days_ago=3) for i in range(3)]
        cls.secret = article(cls.other, "secret", 10, Article.Source.USER_SAVED, days_ago=3)   # 남의 개인 기사
        cls.fresh = [article(cls.owner, f"fresh{i}", 200 + i, Article.Source.RSS_CRAWLED, category=c)
                     for i, c in enumerate(["경제", "사회", "스포츠", "세계", "IT/과학", "문화"])]

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.client.force_authenticate(self.me)
        patcher = mock.patch("news.rag_service.get_completion", return_value="책임은 누가 져야 할까요?")
        self.gpt = patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, **params):
        return self.client.get("/api/news/today/", {"region": "KR", **params})

    def post(self, **body):
        return self.client.post("/api/news/today/", {"region": "KR", **body}, format="json")

    def test_page_has_three_blocks_made_from_my_library_and_public_news(self):
        data = self.get().data
        my_ids, fresh_ids = {a.id for a in self.mine}, {a.id for a in self.fresh}
        self.assertIn(data["link"]["new"]["id"], fresh_ids)
        self.assertIn(data["link"]["mine"]["id"], my_ids)
        self.assertIn(data["remind"]["article"]["id"], my_ids)
        self.assertEqual(data["remind"]["question"], "책임은 누가 져야 할까요?")      # "🧩 [퀴즈]" 머리표는 뺀다
        picks = {data["pick"]["a"]["id"], data["pick"]["b"]["id"]}
        self.assertTrue(picks <= fresh_ids and len(picks) == 2)
        self.assertNotIn(data["link"]["new"]["id"], picks)
        self.assertEqual((data["issue"], data["done"], data["persist"]), (1, False, True))
        self.assertEqual(len(data["week"]), 7)
        self.assertEqual(sum(d["today"] for d in data["week"]), 1)

    def test_page_stays_the_same_all_day_and_gpt_runs_once(self):
        first, second = self.get().data, self.get().data
        self.assertEqual(first, second)
        self.assertEqual(DailyPage.objects.filter(user=self.me).count(), 1)
        self.assertEqual(self.gpt.call_count, 1)

    def test_other_peoples_private_articles_never_appear(self):
        shown = _json.dumps(self.get().data, ensure_ascii=False)
        self.assertNotIn(self.secret.url, shown)

    def test_filling_the_three_blocks_completes_the_page(self):
        self.get()
        self.assertEqual(self.post(link="YES").data["link"]["choice"], "YES")
        self.assertEqual(self.post(line="  신탁은   공공이 먼저 ").data["remind"]["line"], "신탁은 공공이 먼저")
        self.assertFalse(self.post(link="NO").data["done"])                 # 연결은 고칠 수 있다
        data = self.post(pick="NONE").data
        self.assertEqual((data["link"]["choice"], data["pick"]["choice"], data["done"]), ("NO", "NONE", True))
        today = next(d for d in data["week"] if d["today"])
        self.assertEqual((today["link"], today["line"], today["pick"]), (True, True, True))

    def test_picked_article_goes_into_my_library_once(self):
        page = self.get().data
        before = list(UserProfile.objects.get(user=self.me).embedding_user)
        self.assertEqual(self.post(pick="A").data["pick"]["choice"], "A")
        picked = page["pick"]["a"]["id"]
        self.assertTrue(my_articles(self.me).filter(id=picked).exists())
        self.assertNotEqual(list(UserProfile.objects.get(user=self.me).embedding_user), before)
        self.assertEqual(self.post(pick="B").status_code, 400)             # 한 번 고르면 바꾸지 못한다
        self.assertEqual(self.post(pick="A").status_code, 200)             # 같은 값을 다시 보내는 것은 괜찮다
        self.assertEqual(UserActionLog.objects.filter(user=self.me, action="SAVE").count(), 1)

    def test_bad_input_is_refused(self):
        self.get()
        self.assertEqual(self.post(link="MAYBE").status_code, 400)
        self.assertEqual(self.post(pick="C").status_code, 400)
        self.assertEqual(self.post(line="가" * 121).status_code, 400)
        self.assertEqual(DailyPage.objects.get(user=self.me).line, "")

    def test_demo_account_page_is_not_saved(self):
        self.client.force_authenticate(self.demo)
        data = self.get().data
        self.assertEqual((data["persist"], data["issue"]), (False, 1))
        self.assertEqual(self.post(line="데모 방문자의 글", pick="A").status_code, 200)
        self.assertFalse(DailyPage.objects.filter(user=self.demo).exists())
        self.assertFalse(UserActionLog.objects.filter(user=self.demo).exists())

    def test_login_is_required_and_bad_region_falls_back(self):
        self.assertIn(APIClient().get("/api/news/today/").status_code, (401, 403))
        self.assertEqual(self.get(region="XX").data["region"], "KR")

    def test_my_pages_are_in_my_export_and_deleted_with_my_account(self):
        self.get()
        self.post(line="내가 쓴 한 줄")
        exported = _json.loads(self.client.get("/api/news/me/export/").content)
        self.assertEqual([p["line"] for p in exported["daily_pages"]], ["내가 쓴 한 줄"])
        self.assertEqual(self.client.post("/api/news/me/delete/", {"confirm": "DELETE"}, format="json").status_code, 200)
        self.assertFalse(DailyPage.objects.exists())

    def test_dashboard_opens_on_the_page_and_landing_keeps_its_words(self):
        client = Client()
        client.force_login(self.me)
        html = client.get("/api/news/dashboard/?region=KR").content.decode()
        self.assertIn('id="view-today" class="view-section active"', html)
        self.assertIn("NODE-NEWS", html)
        self.assertIn("news/js/modules/dashboard_today.js", html)
        landing = Client().get("/").content.decode()
        for words in ("News Node Knowledge", "휘발되는 뉴스를 영구적인 지식 자산으로 만드세요.", "AI 3-Line Summary",
                      "Knowledge Graph", "AI Librarian", "View Live Demo (Guest)",
                      "No sign-up required. Access pre-loaded data instantly."):
            self.assertIn(words, landing)
        self.assertEqual(re.findall(r'(?:src|href)="(https?://[^"]+)"', landing),          # 밖으로 나가는 주소는 웹스토어 하나
                         ["https://chromewebstore.google.com/detail/news-node-knowledge-ai-ne/onfldbkpmmcaepamcdfbkehekmpbmonj"])
        self.assertIn('href="/api/news/privacy/"', landing)


# ---------------------------------------------------------------------------
# [버-13] 풀 수 없는 압축을 요청하면 본문이 0개가 된다
# ---------------------------------------------------------------------------
class CrawlerEncodingTests(SimpleTestCase):
    def test_only_asks_for_compression_it_can_decode(self):
        """br을 요청하면서 brotli 패키지가 없어 TechCrunch·Vox 등의 본문이 비어 있었다"""
        from urllib3.util.request import ACCEPT_ENCODING
        from .crawler import get_headers

        asked = {e.strip() for e in get_headers()["Accept-Encoding"].split(",")}
        self.assertLessEqual(asked, {e.strip() for e in ACCEPT_ENCODING.split(",")})


# ---------------------------------------------------------------------------
# 미국 기사: 구글 뉴스 검색 대신 언론사가 직접 주는 RSS로 받는다
# ---------------------------------------------------------------------------
class UnitedStatesFeedTests(SimpleTestCase):
    def us_feeds(self):
        from .rss_config import RSS_FEEDS
        return [f for f in RSS_FEEDS if f["region"] == "US"]

    def test_us_articles_come_straight_from_publishers(self):
        feeds = self.us_feeds()
        self.assertGreaterEqual(len(feeds), 10)
        self.assertFalse([f["name"] for f in feeds if "news.google.com" in f["url"]])

    def test_publishers_that_forbid_collecting_are_left_out(self):
        # 약관에서 자동 수집이나 AI 활용을 금지한 곳 (2026-12-30 확인)
        banned = ("slate.com", "technologyreview.com", "techcrunch.com")
        self.assertFalse([f["name"] for f in self.us_feeds() if any(b in f["url"] for b in banned)])

    def test_every_feed_has_a_known_region_and_its_own_address(self):
        from .rss_config import RSS_FEEDS
        self.assertLessEqual({f["region"] for f in RSS_FEEDS}, set(Article.Region.values))
        self.assertEqual(len({f["url"] for f in RSS_FEEDS}), len(RSS_FEEDS))

    def test_us_articles_are_classified_in_english(self):
        from . import ai_service
        answer = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"type": "INSIGHT"}'))])
        with mock.patch.object(ai_service, "_chat", return_value=answer) as chat:
            result = ai_service.classify_news("The Fed raised rates again.", region="US")
        self.assertIn("news classification expert", chat.call_args.kwargs["messages"][0]["content"])
        self.assertEqual(result["category"], "General")

    def test_us_articles_use_the_english_entity_model(self):
        from .nlp_utils import extract_entities
        found = extract_entities("Barack Obama visited Chicago with Microsoft executives.", region="US")
        self.assertIn("Barack Obama", found.get("PERSON", []))


# ---------------------------------------------------------------------------
# Bridge: 인과를 단정하지 않는다, 날짜는 발행일 우선 (DIRECTION.md 0단계, 2026-12-31)
# - 예전 프롬프트는 "과거 기사가 현재 사건의 원인이 됨을 설명해줘"였다. 벡터가 가깝다는 것만으로 고른 두 기사에
#   GPT가 인과를 지어 붙였다. 서비스는 두 기사가 함께 다루는 것만 말한다.
# - 날짜는 저장·수집 시각(created_at)으로 비교했다. 오래된 기사를 나중에 저장하면 선후가 뒤집혔다.
# ---------------------------------------------------------------------------
from datetime import datetime, timezone as _utc  # noqa: E402


def _near(distance):
    """np.eye(768)[0] 과 코사인 거리가 정확히 distance인 벡터."""
    cos = 1 - distance
    return (cos * np.eye(768)[0] + np.sqrt(1 - cos ** 2) * np.eye(768)[1]).tolist()


def _day(month, day):
    return datetime(2026, month, day, 12, tzinfo=_utc.utc)


class BridgePromptTests(TestCase):
    CAUSAL = ("원인이 됨", "인과관계를 분석", "배경이 되었습니다", "현실화되었습니다",
              "caused or influenced", "set the stage", "focusing on causality", "based on the past precedent")
    ORDER_WORDS = ("이전에", "이전의", "[과거", "previous", "Past Event", "Past Context")

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("bridge_prompt_user")
        cls.anchors = {}
        for region, category in (("KR", "정치"), ("AU", "Politics")):
            def mk(name, distance, created, region=region, category=category):
                return Article.objects.create(
                    user=cls.user, url=f"https://news.example.com/{region}/{name}", title=f"{region} {name}",
                    region=region, category=category, summary="요약", entities={"ORG": ["국회"]},
                    embedding=_near(distance), embedding_model=ai_service.EMBEDDING_MODEL, created_at=created)
            cls.anchors[region] = mk("anchor", 0.0, _day(6, 10))
            mk("older", 0.2, _day(6, 1))
            mk("other", 0.3, _day(6, 5))

    def calls(self, region):
        with mock.patch("news.knowledge_bridge.get_completion_cached", return_value="(설명)") as gpt:
            result = knowledge_bridge.get_knowledge_bridge(self.user, self.anchors[region].id, region)
        self.assertTrue(result["slot_a"] and result["slot_b"])
        return [c.args[0] + "\n" + c.kwargs["system_role"] for c in gpt.call_args_list]

    def test_hard_news_prompts_do_not_ask_for_cause_and_effect(self):
        for region, forbid in (("KR", "단정하지 마"), ("AU", "Do not claim")):
            origin, verdict = self.calls(region)
            for text in (origin, verdict):
                for phrase in self.CAUSAL:
                    self.assertNotIn(phrase, text, f"{region}: 인과를 시키는 문구가 남아 있음")
                self.assertIn(forbid, text, f"{region}: 인과 단정을 막는 지시가 없음")

    def test_verdict_prompt_does_not_call_the_other_article_earlier(self):
        """검증 칸은 날짜를 보지 않고 고른다. '이전·과거'라고 부를 근거가 없다."""
        for region in ("KR", "AU"):
            verdict = self.calls(region)[1]
            for word in self.ORDER_WORDS:
                self.assertNotIn(word, verdict, region)

    def test_origin_is_not_called_past_when_a_publish_date_is_unknown(self):
        """발행일을 모르는 기사로 선후를 확정하지 않는다 (예전 기사는 발행일 칸이 비어 있다)."""
        for region in ("KR", "AU"):
            origin = self.calls(region)[0]
            for word in ("[과거 기사]", "[앞선 기사]", "[Past Context]", "[Earlier Article]"):
                self.assertNotIn(word, origin, region)


@mock.patch("news.knowledge_bridge.get_completion_cached", return_value="(설명)")
class BridgeDateTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("bridge_date_user")

    def mk(self, name, distance, published, created):
        return Article.objects.create(
            user=self.user, url=f"https://news.example.com/d/{name}", title=name, region="KR", category="정치",
            summary="요약", entities={"ORG": ["국회"]}, embedding=_near(distance),
            embedding_model=ai_service.EMBEDDING_MODEL, published_at=published, created_at=created)

    def bridge(self, anchor):
        return knowledge_bridge.get_knowledge_bridge(self.user, anchor.id, "KR")

    def test_origin_is_chosen_by_publish_date_not_by_when_it_was_saved(self, gpt):
        anchor = self.mk("6월에 나온 기사를 12월에 저장", 0.0, _day(6, 10), _day(12, 1))
        self.mk("11월 기사 (더 가깝지만 나중에 나옴)", 0.2, _day(11, 1), _day(11, 1))
        earlier = self.mk("5월 기사를 12월에 수집", 0.3, _day(5, 20), _day(12, 5))
        result = self.bridge(anchor)
        self.assertEqual(result["slot_a"]["article"]["id"], earlier.id)
        self.assertIn("[앞선 기사]", gpt.call_args_list[0].args[0])     # 둘 다 발행일을 알 때만 '앞선'이라 부른다

    def test_origin_is_never_an_article_from_after_the_anchor(self, gpt):
        """90일 안에 앞선 기사가 없을 때 전체에서 다시 찾던 것이 나중 기사를 '과거 기사'로 내보냈다."""
        anchor = self.mk("6월 기사", 0.0, None, _day(6, 10))
        self.mk("7월 기사", 0.2, None, _day(7, 1))
        self.assertIsNone(self.bridge(anchor)["slot_a"])

    def test_origin_can_be_older_than_ninety_days_when_nothing_is_closer_in_time(self, gpt):
        anchor = self.mk("6월 기사", 0.0, None, _day(6, 10))
        old = self.mk("1월 기사", 0.2, None, _day(1, 5))
        self.assertEqual(self.bridge(anchor)["slot_a"]["article"]["id"], old.id)

    def test_dates_say_whether_they_are_publish_dates(self, gpt):
        anchor = self.mk("발행일을 아는 기사", 0.0, _day(6, 10), _day(12, 1))
        self.mk("발행일을 모르는 기사", 0.2, None, _day(6, 1))
        result = self.bridge(anchor)
        self.assertEqual((result["anchor"]["date"], result["anchor"]["date_source"]), ("2026-06-10", "published"))
        origin = result["slot_a"]["article"]
        self.assertEqual((origin["date"], origin["date_source"]), ("2026-06-01", "collected"))


# ---------------------------------------------------------------------------
# 이슈 실사 명령 issue_inventory (DIRECTION.md 0단계): 읽기만 하고, 사용자 기사는 개수만 센다
# ---------------------------------------------------------------------------
import io  # noqa: E402


class IssueInventoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser("inv_admin", "inv@test.local", "x")
        cls.reader = User.objects.create_user("inv_reader")

        def mk(title, content, source=Article.Source.RSS_CRAWLED, user=None, region="KR", when=_day(2, 10),
               article_type="FACT", host="a.example.com"):
            return Article.objects.create(
                user=user or cls.admin, title=title, content=content, source=source, region=region,
                url=f"https://{host}/{Article.objects.count()}", article_type=article_type, created_at=when)

        body = "본문 " * 200
        mk("AI가 바꾸는 일자리", "고용 시장 " + body, article_type="INSIGHT")
        mk("인공지능 도입 현황", "기업이 채용을 줄였다 " + body, host="b.example.com", when=_day(3, 2))
        mk("AI 반도체 수출", "수출이 늘었다 " + body)                              # 둘째 묶음이 없음
        mk("The main event said", "jobs " + body, region="AU")                   # main·said는 AI가 아니다
        mk("AI and jobs", "short", region="AU", when=_day(11, 5))                # 본문이 짧음
        mk("내가 저장한 AI 일자리 기사", "고용 " + body, source=Article.Source.USER_SAVED, user=cls.reader)

    def run_command(self, *args):
        out = io.StringIO()
        call_command("issue_inventory", *args, stdout=out)
        return out.getvalue()

    def test_counts_public_articles_by_month_region_and_source(self):
        out = self.run_command("AI,인공지능", "일자리,고용,채용,jobs")
        self.assertRegex(out, r"2026-02\s+KR\s+RSS\s+1\s+1\s+1\s+1")      # 기사 1, 본문 1, 분석 1, 언론사 1
        self.assertRegex(out, r"2026-03\s+KR\s+RSS\s+1\s+1\s+0\s+1")
        self.assertRegex(out, r"2026-11\s+AU\s+RSS\s+1\s+0\s+0\s+1")      # 본문이 짧은 기사
        self.assertRegex(out, r"합계\s+3\s+2\s+1")
        self.assertNotIn("2026-02  AU", out)

    def test_user_articles_are_left_out_unless_asked_and_never_listed_by_title(self):
        self.assertNotIn("USER", self.run_command("AI,인공지능", "일자리,고용,채용,jobs"))
        out = self.run_command("AI,인공지능", "일자리,고용,채용,jobs", "--include-user", "--titles", "10")
        self.assertRegex(out, r"2026-02\s+KR\s+USER\s+1")
        self.assertIn("AI가 바꾸는 일자리", out)                 # 공용 기사 제목은 보여 준다
        self.assertNotIn("내가 저장한", out)                     # 사용자가 저장한 기사 제목은 내보내지 않는다

    def test_title_option_requires_the_first_groups_in_the_title(self):
        out = self.run_command("일자리,고용,채용", "AI,인공지능", "--title", "1", "--region", "KR")
        self.assertRegex(out, r"합계\s+1\s")                     # 제목에 일자리가 있는 공용 기사는 하나

    def test_it_changes_nothing(self):
        before = list(Article.objects.order_by("id").values_list("id", "title", "content"))
        self.run_command("AI,인공지능", "일자리,고용,채용,jobs", "--include-user", "--titles", "5")
        self.assertEqual(before, list(Article.objects.order_by("id").values_list("id", "title", "content")))


# ---------------------------------------------------------------------------
# 피드 이용 조건 (DIRECTION.md 0단계, 2026-12-31): 약관이 허용한다고 확인한 피드만 자동 수집한다
# - 우리 서버는 기사 본문을 저장하고 OpenAI로 보내 분류한다. 39개 피드의 약관을 읽어 보니 이를 허용하는 곳은
#   The Conversation(CC BY-ND)과 KFF(CC BY-NC-ND)뿐이었다 (docs/note.md 44절).
# - 조건을 적지 않은 피드는 수집하지 않는다(새 피드를 넣을 때 확인을 건너뛰지 못하게).
# ---------------------------------------------------------------------------
class FeedTermsTests(TestCase):
    def test_every_feed_says_what_its_terms_allow(self):
        from . import rss_config
        known = {rss_config.TERMS_OK, rss_config.TERMS_SILENT, rss_config.TERMS_CONFLICT, rss_config.TERMS_UNVERIFIED}
        self.assertFalse([f["name"] for f in rss_config.RSS_FEEDS if f.get("terms") not in known])

    def test_only_feeds_with_confirmed_terms_are_collected(self):
        from urllib.parse import urlsplit
        from . import rss_config
        feeds = rss_config.collectable_feeds()
        self.assertEqual({urlsplit(f["url"]).hostname for f in feeds}, {"theconversation.com", "kffhealthnews.org"})
        self.assertEqual(len(feeds), 8)

    def test_collector_leaves_other_feeds_alone(self):
        get_user_model().objects.create_superuser("terms_admin", password=None)
        feeds = [{"name": name, "url": f"https://feed.example.com/{name}", "region": "KR", "category_base": "경제", **terms}
                 for name, terms in (("ok", {"terms": "ok"}), ("conflict", {"terms": "conflict"}),
                                     ("silent", {"terms": "silent"}), ("unverified", {"terms": "unverified"}),
                                     ("missing", {}))]
        asked = []

        def fetch(url, **kwargs):
            asked.append(url)
            return SimpleNamespace(status_code=200, content=b"")

        with mock.patch.object(rss_tasks, "RSS_FEEDS", feeds), mock.patch.object(rss_tasks.requests, "get", side_effect=fetch), \
             mock.patch.object(rss_tasks.feedparser, "parse", return_value=SimpleNamespace(entries=[])), \
             mock.patch.object(rss_tasks.time, "sleep", lambda s: None):
            rss_tasks.run_rss_collector(max_new=5)
        self.assertEqual(asked, ["https://feed.example.com/ok"])
