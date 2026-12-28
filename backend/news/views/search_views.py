from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..search_service import SearchQueryError, search_library
from ..throttles import SearchThrottle


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([SearchThrottle])
def search(request):
    """
    내 서재 검색 ([기-5]). 본문: {"q": "검색어", "public": true}
    읽기만 하지만 POST로 받는다. GET이면 검색어가 프록시(NPM) 접속 기록의 주소에 남는다.
    """
    include_public = request.data.get('public', True) is not False
    try:
        return Response(search_library(request.user, request.data.get('q'), include_public=include_public))
    except SearchQueryError as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
