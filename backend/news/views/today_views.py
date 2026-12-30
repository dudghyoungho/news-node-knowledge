from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .. import today_service
from ..throttles import AIThrottle


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([AIThrottle])   # 그날 처음 열 때 복습 질문을 GPT로 만든다(하루 한 번)
def today(request):
    """
    오늘의 지면.
    GET  ?region=KR|AU                     오늘 지면(없으면 만든다)
    POST {"region", "link": "YES|NO", "line": "한 줄", "pick": "A|B|NONE"}   보낸 칸만 채운다
    """
    if request.method == 'GET':
        return Response(today_service.serialize(today_service.get_page(request.user, request.GET.get('region'))))
    data = request.data
    try:
        page = today_service.fill(request.user, data.get('region'), link=data.get('link'),
                                  line=data.get('line'), pick=data.get('pick'))
    except today_service.TodayError as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(today_service.serialize(page))
