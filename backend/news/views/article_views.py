import logging
import threading
from itertools import chain

from django.shortcuts import get_object_or_404
from django.http import StreamingHttpResponse 
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status

# 모델 및 로직 임포트
from ..models import Article, UserActionLog
from ..recommendation import WEIGHT_SAVE, update_user_vector
from ..crawler import extract_article, parse_published_date
from ..url_safety import validate_public_url, UnsafeURLError
from ..throttles import SUMMARIZE_THROTTLES
from ..ai_service import (
    EMBEDDING_MODEL, SUMMARY_CUT_TEXT, SUMMARY_FAILED_TEXT, SummaryFailed,
    article_embedding_input, classify_news, get_embedding, is_cut_summary, summarize_stream,
)
from ..nlp_utils import extract_entities # [New] NER 함수 임포트

logger = logging.getLogger(__name__)


def failure_text(texts, region):
    return texts.get(region, texts['KR'])


# =========================================================
# 1. 요약 스트리밍 View
# =========================================================
@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes(SUMMARIZE_THROTTLES)  # GPT 호출 + 데모 한도
def summarize(request):
    """
    URL을 받아 기사를 크롤링하고, 국적(Region)에 맞춰 요약을 스트리밍합니다.
    [수정] 크롤링 시점에 NER(개체명) 추출하여 저장.
    """
    url = request.data.get('url')
    region = request.data.get('region', 'KR') 

    if not url:
        return Response({'error': 'URL이 필요합니다.'}, status=status.HTTP_400_BAD_REQUEST)

    # 서버가 대신 가져와도 되는 공개 주소인지 먼저 검사 (SSRF 방지)
    try:
        url = validate_public_url(url)
    except UnsafeURLError as e:
        logger.warning(f"⛔ [Summarize] 차단된 주소 요청: user={request.user.id} url={url!r} ({e})")
        return Response({'error': f'요약할 수 없는 주소입니다: {e}'}, status=status.HTTP_400_BAD_REQUEST)

    # 이미 저장된 기사면 409로 알린다.
    # 예전에는 200 + 배열(['이미 저장된 기사입니다!'])을 돌려줘서, 팝업이 이 문장을 요약문으로 보여 주고
    # 저장을 누르면 진짜 요약이 이 문장으로 덮어써졌다. 팝업은 오류 응답에서 아래 키를 읽는다.
    #   is_saved: 현재 팝업 / status=ALREADY_SAVED: 웹스토어 v1.4.5 팝업
    if Article.objects.filter(user=request.user, url=url, status=Article.Status.SAVED).exists():
        return Response({
            'error': '이미 저장된 기사입니다.',
            'is_saved': True,
            'status': 'ALREADY_SAVED',
        }, status=status.HTTP_409_CONFLICT)

    try:
        # 1. 크롤링
        crawled_data = extract_article(url)
        
        if not crawled_data or not crawled_data.get('content'):
            return Response({'error': '기사 본문을 가져올 수 없습니다.'}, status=status.HTTP_400_BAD_REQUEST)

        # ---------------------------------------------------------
        # 2. 카테고리 및 기사 성격(Type) 분류
        # ---------------------------------------------------------
        ai_result = classify_news(crawled_data['content'], region=region)
        
        category = ai_result.get('category', 'General')
        article_type = ai_result.get('type', 'FACT') 

        print(f"[{region}] AI 분류 결과 : Category={category}, Type={article_type}")

        # ---------------------------------------------------------
        # [New] 2-1. NER 개체명 추출 (추가된 부분)
        # ---------------------------------------------------------
        try:
            # 본문 내용을 바탕으로 인물/조직/장소 추출
            extracted_entities = extract_entities(crawled_data['content'], region=region)
            # 결과 예: {'PERSON': ['민희진'], 'ORG': ['하이브']}
        except Exception as e:
            print(f"⚠️ [NER Warning] 추출 실패: {e}")
            extracted_entities = {}

        # 3. DB 임시 저장 (Pending 상태)
        defaults = {
            'title': crawled_data.get('title', '제목 없음'),
            'content': crawled_data.get('content', ''),
            'thumbnail_url': crawled_data.get('thumbnail_url'),
            'category': category,
            'article_type': article_type,
            'entities': extracted_entities,   # 개체명
            'region': region,
            'status': Article.Status.PENDING,
        }
        published_at = parse_published_date(crawled_data.get('published_date'))
        if published_at:   # 날짜를 못 읽었을 때 예전 값을 지우지 않는다
            defaults['published_at'] = published_at
        article, created = Article.objects.update_or_create(user=request.user, url=url, defaults=defaults)

        # 4. 첫 조각을 받아 본 뒤에 응답을 시작한다.
        # 시작도 못 하고 실패하면 오류 응답(503)을 보내야 팝업이 저장 버튼을 보여 주지 않는다.
        stream = summarize_stream(article.content, region=region)
        try:
            first_piece = next(stream)
        except SummaryFailed:
            return Response({'error': failure_text(SUMMARY_FAILED_TEXT, region)},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)

        def stream_and_save():
            pieces = []
            try:
                for piece in chain([first_piece], stream):
                    pieces.append(piece)
                    yield piece
            except SummaryFailed:
                # 이미 보내기 시작해서 상태 코드를 바꿀 수 없다. 끊겼다고 알리고 저장하지 않는다.
                yield f"\n\n{failure_text(SUMMARY_CUT_TEXT, region)}"
                return

            # 스트리밍 완료 후 1차 저장 (요약문만). 실패해도 화면의 요약은 온전하므로 글에 아무것도 덧붙이지 않는다.
            try:
                article.summary = "".join(pieces)
                article.save()
                print(f"✅ [{region}] DB 요약 저장 완료 (길이: {len(article.summary)})")
            except Exception:
                logger.exception("요약 1차 저장 실패")

        return StreamingHttpResponse(stream_and_save(), content_type='text/event-stream')

    except Exception:
        logger.exception("요약 중 서버 에러")
        return Response({'error': failure_text(SUMMARY_FAILED_TEXT, region)},
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# =========================================================
# 2. 백그라운드 작업 (임베딩 + 로그 + 추천반영)
# =========================================================
def run_embedding_task(article_id):
    """
    [백그라운드 스레드]
    1. 임베딩 생성 (PyTorch/OpenAI)
    2. UserActionLog 기록 (SAVE)
    3. UserProfile 벡터 업데이트 (추천 시스템 반영)
    """
    try:
        # DB 연결 (스레드 내부라 새로 가져옴)
        try:
            article = Article.objects.get(id=article_id)
        except Article.DoesNotExist:
            print(f"❌ 기사를 찾을 수 없음 (ID: {article_id})")
            return

        print(f"🔄 [Background] 작업 시작: {article.title}")
        
        # --- Step A: 임베딩 생성 (OpenAI API, 실패하면 벡터 없이 계속. 매일 작업이 나중에 채움) ---
        vector = get_embedding(article_embedding_input(article))
        if vector is not None:
            article.embedding = vector
            article.embedding_model = EMBEDDING_MODEL
            article.save(update_fields=["embedding", "embedding_model", "updated_at"])
            print("✅ [Embedding] 저장 완료")
        else:
            print("⚠️ [Embedding] 생성 실패")

        # --- Step B: 로그 및 추천 업데이트 ---
        try:
            user = article.user
            
            # 로그 기록 (행동: SAVE)
            UserActionLog.objects.create(
                user=user,
                article=article,
                article_url=article.url,
                action=UserActionLog.ActionType.SAVE,
                region=article.region,
                title=article.title,
                description=article.summary[:200] if article.summary else "",
                image_url=article.thumbnail_url,
                category=article.category,
                dwell_time=999, 
                is_valid_view=True
            )
            print(f"📝 [Log] UserActionLog 저장 완료 (SAVE)")

            # 추천 벡터 업데이트 (User Tower)
            if article.embedding is not None:
                # 가중치 0.2 (저장은 꽤 강력한 시그널)
                update_user_vector(user, article.embedding, weight=WEIGHT_SAVE)
                print(f"📈 [Recommendation] 유저 취향 업데이트 완료 (Weight: 0.2)")

        except Exception:
            logger.exception("[Log/Rec] 저장 로그·취향 반영 실패")

    except Exception:
        logger.exception("저장 후 백그라운드 작업 실패")


# =========================================================
# 3. 저장 확정 View
# =========================================================
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def save_article(request):
    """
    요약 확정 및 저장 (임베딩은 백그라운드 처리)
    """
    url = request.data.get('url')
    summary_text = request.data.get('summary')
    region = request.data.get('region', 'KR')
    
    if not url:
        return Response({'error': 'URL이 필요합니다.'}, status=status.HTTP_400_BAD_REQUEST)

    # 팝업은 화면의 글을 그대로 보낸다. 중간에 끊긴 요약이면 저장하지 않는다.
    if is_cut_summary(summary_text):
        return Response({'error': failure_text(SUMMARY_CUT_TEXT, region)}, status=status.HTTP_409_CONFLICT)

    article = get_object_or_404(Article, user=request.user, url=url)

    # 이미 저장된 기사는 건드리지 않는다 (요약 덮어쓰기, 임베딩·SAVE 로그·취향 벡터 중복 반영 방지)
    if article.status == Article.Status.SAVED:
        return Response({'message': '이미 저장된 기사입니다.', 'status': 'SAVED', 'is_saved': True},
                        status=status.HTTP_200_OK)

    try:
        # 1. 텍스트 정보 우선 저장 (빠른 응답)
        article.status = Article.Status.SAVED
        article.region = region
        if summary_text:
            article.summary = summary_text
        article.save()

        # 2. 백그라운드 작업 시작 (임베딩, 로그, 추천반영)
        # 별도 스레드에서 실행하여 사용자 응답 속도 향상
        thread = threading.Thread(target=run_embedding_task, args=(article.id,))
        thread.start()

        return Response({'message': '성공적으로 저장되었습니다.', 'status': 'SAVED'}, status=status.HTTP_200_OK)

    except Exception as e:
        logger.exception("저장 에러")
        return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)