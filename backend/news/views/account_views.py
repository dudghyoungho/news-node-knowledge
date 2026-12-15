import json

from django.contrib.auth import logout
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from ..account_service import delete_user_account, deletion_refusal, export_user_data

CONFIRM_WORD = "DELETE"


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def export_my_data(request):
    """내 데이터를 JSON 파일로 내려받는다 ([기-6])."""
    data = export_user_data(request.user)
    filename = f"news-node-knowledge-{timezone.localdate():%Y%m%d}.json"
    response = HttpResponse(json.dumps(data, ensure_ascii=False, indent=2), content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def delete_my_account(request):
    """계정과 데이터를 지운다. 실수를 막으려고 본문에 {"confirm": "DELETE"}가 있어야 한다 ([기-6])."""
    refusal = deletion_refusal(request.user)
    if refusal:
        return Response({"error": refusal}, status=status.HTTP_403_FORBIDDEN)
    if request.data.get("confirm") != CONFIRM_WORD:
        return Response({"error": f'확인을 위해 "{CONFIRM_WORD}"를 보내야 합니다.'}, status=status.HTTP_400_BAD_REQUEST)
    counts = delete_user_account(request.user)
    logout(request)   # 세션으로 들어온 경우 쿠키도 정리
    return Response({"message": "계정과 데이터를 삭제했습니다.", "deleted": counts})
