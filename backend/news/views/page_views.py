import logging

from django.shortcuts import render, redirect, resolve_url
from django.contrib.auth import login, logout, get_user_model
from django.views.decorators.clickjacking import xframe_options_exempt
from rest_framework.authtoken.models import Token

from ..access import redeem_dashboard_code

logger = logging.getLogger(__name__)

User = get_user_model()

@xframe_options_exempt
def graph_page(request):
    return render(request, 'news/graph.html')

def space_page(request):
    """활자 전광판 공간. 서버는 화면 틀만 주고, 데이터는 그래프 API(/graph/data/)를 그대로 쓴다."""
    if not request.user.is_authenticated:
        return redirect('/')
    region = 'AU' if request.GET.get('region') == 'AU' else 'KR'
    return render(request, 'news/space.html', {'region': region})


def _start_session(request, user, region):
    """user로 세션 로그인하고, 주소에 비밀 값이 없는 대시보드 주소로 다시 보낸다."""
    if request.user.is_authenticated and request.user != user:
        logout(request)
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    # 처음 방문하는 사람도 리다이렉트 때 세션 쿠키가 빠지지 않게 즉시 저장
    if not request.session.session_key:
        request.session.create()
    request.session.save()
    return redirect(f"{resolve_url('dashboard')}?region={region}")


def dashboard_page(request):
    region = request.GET.get('region', 'KR')

    # 1. 일회용 코드로 들어온 경우 (지금 방식, [보-5])
    code = request.GET.get('code')
    if code:
        user = redeem_dashboard_code(code)
        if user:
            return _start_session(request, user, region)
        logger.warning("대시보드 코드가 없거나 만료·이미 사용됨")

    # 2. 영구 토큰이 주소에 실려 온 경우 (예전 방식)
    #    웹스토어에 올라간 확장 v1.4.5가 아직 이 방식이라 남겨 둔다. 새 확장이 배포되면 지운다.
    token_key = request.GET.get('token')
    if token_key:
        token = Token.objects.select_related('user').filter(key=token_key).first()
        if token:
            return _start_session(request, token.user, region)
        logger.warning("대시보드: 유효하지 않은 토큰")   # 토큰 값은 로그에 남기지 않는다

    # 3. 로그인하지 않았으면 랜딩 페이지로
    if not request.user.is_authenticated:
        return redirect('/')

    return render(request, 'news/dashboard.html', {'region': region})


def privacy_policy(request):
    return render(request, 'news/privacy.html')