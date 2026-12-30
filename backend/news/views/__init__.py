from .auth_views import dashboard_code, google_login
from .article_views import summarize, save_article
from .data_views import get_knowledge_graph
from .page_views import dashboard_page, graph_page, privacy_policy, space_page
from .stats_views import get_dashboard_stats
from .rag_views import review_recommendation, external_recommendation, article_bridge_view
from .log_views import LogCreateView
from .account_views import delete_my_account, export_my_data
from .search_views import search
from .today_views import today
from .health_views import health

# urls.py는 모듈(auth_views 등)을 직접 쓰지만, 여기서도 이름으로 꺼내 쓸 수 있게 공개 목록을 둔다
__all__ = [
    "dashboard_code",
    "today",
    "google_login",
    "summarize",
    "save_article",
    "get_knowledge_graph",
    "dashboard_page",
    "graph_page",
    "space_page",
    "privacy_policy",
    "get_dashboard_stats",
    "review_recommendation",
    "external_recommendation",
    "article_bridge_view",
    "LogCreateView",
    "delete_my_account",
    "export_my_data",
    "search",
    "health",
]
