from django.http import JsonResponse
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated

from ..graph_service import build_knowledge_graph

ALLOWED_DAYS = {7, 30, 90, 365}


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_knowledge_graph(request):
    """
    지식 그래프 (graph_service.build_knowledge_graph).
    ?days=7|30|90|365  그 기간 안에 읽은 내 기사만 (그 밖의 값은 전체 기간)
    ?background=0      공용 RSS 배경 기사를 빼고
    """
    try:
        days = int(request.GET.get("days", ""))
    except ValueError:
        days = None
    if days not in ALLOWED_DAYS:
        days = None
    background = request.GET.get("background", "1") != "0"
    return JsonResponse(build_knowledge_graph(request.user, days=days, background=background))
