"""
Django settings for config project.
Final Production Version for News Node
"""

import os
from pathlib import Path

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/

# [Security]
# 프로덕션에서는 .env 파일의 SECRET_KEY를 사용합니다.
SECRET_KEY = os.environ.get("SECRET_KEY", "django-insecure-default-key-for-dev")

# 프로덕션에서는 반드시 False여야 합니다. (.env에서 DEBUG=0 설정)
DEBUG = os.environ.get("DEBUG", "False") == "True"

# 환경변수에서 호스트 목록을 가져오고, 없으면 기본값(로컬+도메인)을 사용합니다.
# 서버 IP는 넣지 않는다: 접속은 도메인(NPM)으로만 하고, IP는 서버를 옮기면 바뀐다.
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost 127.0.0.1 news.young-dev.link .young-dev.link").split()


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',

    # admin social settings
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
    
    # [3rd Party Apps]
    'rest_framework',           
    'rest_framework.authtoken',
    'corsheaders',  # CORS (크롬 익스텐션 연동 필수)
    'pgvector',
    
    # [Local Apps]
    'news',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware', # [중요] 가능한 최상단에 위치
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware', # 정적 파일 서빙
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'news_db'),
        'USER': os.environ.get('DB_USER', 'postgres'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'postgres'),
        'HOST': os.environ.get('DB_HOST', 'db'),
        'PORT': '5432',
    }
}


# Password validation
AUTH_PASSWORD_VALIDATORS = [
    { 'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator', },
    { 'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', },
    { 'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator', },
    { 'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator', },
]


# Internationalization
LANGUAGE_CODE = 'ko-kr' 
TIME_ZONE = 'Asia/Seoul' 
USE_I18N = True
USE_TZ = True


# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'static')

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

STATICFILES_FINDERS = [
    'django.contrib.staticfiles.finders.FileSystemFinder',
    'django.contrib.staticfiles.finders.AppDirectoriesFinder',
]

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# [REST Framework]
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.TokenAuthentication',   # 익스텐션용
        'rest_framework.authentication.SessionAuthentication', # 대시보드용
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],

    # [API 호출 제한] 설명은 news/throttles.py. 숫자는 여기서만 바꾼다.
    'DEFAULT_THROTTLE_CLASSES': [
        'news.throttles.UserThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'user': '1000/hour',               # 로그인 사용자 전체 API
        'summarize_hour': '30/hour',       # 요약 (GPT)
        'summarize_day': '100/day',
        'ai': '60/hour',                   # Bridge 코멘트, rag/review, rag/external (GPT)
        'auth': '10/min',                  # 구글/데모 로그인 (IP별)
        'demo_summarize_ip': '5/day',      # 데모 계정 요약: 방문자 IP별
        'demo_summarize_total': '50/day',  # 데모 계정 요약: 전체 합계
    },
    # 앞단 프록시 수. 운영은 Nginx Proxy Manager 1단이라 1.
    # 0이면 X-Forwarded-For를 무시하고 접속 IP(REMOTE_ADDR)를 쓴다.
    # 운영 web 컨테이너는 8000을 외부에 열지 않으므로(expose만) 헤더 위조로 우회할 수 없다.
    'NUM_PROXIES': int(os.environ.get('DRF_NUM_PROXIES', '1')),

    # 429 응답에 확장·대시보드가 읽는 `error` 키를 넣는다
    'EXCEPTION_HANDLER': 'news.exceptions.api_exception_handler',
}

# 호출 제한 횟수 저장용 (프로세스 메모리). gunicorn 워커가 1개라 충분하다.
# 워커를 늘리면 프로세스마다 따로 세므로 Redis 캐시로 옮겨야 한다.
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'news-node-knowledge',
        'OPTIONS': {'MAX_ENTRIES': 10000},
    }
}

# [로깅] ([구-5])
# 설정이 없으면 파이썬 기본값(WARNING 이상만 출력)이라 코드의 logger.info()가 하나도 보이지 않았다.
# 표준 출력으로 내보내고, 수집·보관은 Docker 로그가 맡는다(서버의 로그 크기 제한은 scripts/setup_server.sh).
# 예전 print()는 그대로 나오며, 새 코드는 logging.getLogger(__name__)을 쓴다.
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "[{asctime}] {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # 외부 라이브러리의 자세한 로그는 경고 이상만
        "urllib3": {"level": "WARNING"},
        "httpx": {"level": "WARNING"},
        "httpx2": {"level": "WARNING"},          # OpenAI SDK v3가 요청마다 INFO를 남김
        "openai": {"level": "WARNING"},
        "huggingface_hub": {"level": "WARNING"},
        "sentence_transformers": {"level": "WARNING"},
    },
}

# [API Keys]
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")
NAVER_CLIENT_ID = os.environ.get("NAVER_CLIENT_ID")
NAVER_CLIENT_SECRET = os.environ.get("NAVER_CLIENT_SECRET")
NEWSAPI_KEY = os.environ.get("NEWSAPI_KEY")

# [Google Login] 토큰 발급 대상(aud/azp)으로 허용할 OAuth client ID (쉼표 구분)
# 크롬 확장 dev / prod(서버 테스트) / store(웹스토어) 3개. 공개 값이며 build_extension.py의 OAUTH_CLIENT_IDS와 같아야 함
_DEFAULT_GOOGLE_OAUTH_CLIENT_IDS = ",".join([
    "307150378715-6k7401oof17j9gvg9dd83cvduv7n79s4.apps.googleusercontent.com",  # dev
    "307150378715-msus9lvuupid4a7et5avbhlabbml3l4s.apps.googleusercontent.com",  # prod
    "307150378715-ll2i127glnolsup1ds1tspbdp20qbb8f.apps.googleusercontent.com",  # store
])
GOOGLE_OAUTH_CLIENT_IDS = [
    cid.strip()
    for cid in os.environ.get("GOOGLE_OAUTH_CLIENT_IDS", _DEFAULT_GOOGLE_OAUTH_CLIENT_IDS).split(",")
    if cid.strip()
]


# ------------------------------------------------------------------------------
# [보안 및 CORS/CSRF 설정]
# ------------------------------------------------------------------------------

# 1. CSRF 신뢰할 수 있는 출처
# HTTPS 도메인과 로컬 개발 주소를 모두 포함해야 합니다.
CSRF_TRUSTED_ORIGINS = [
    "https://news.young-dev.link",      # 운영 도메인
    "https://www.news.young-dev.link",
    "http://localhost:8000",            # 로컬 개발
    "http://127.0.0.1:8000",
]

# 2. CORS 허용 출처 (크롬 익스텐션 & 프론트엔드)
CORS_ALLOWED_ORIGINS = [
    "https://news.young-dev.link",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "chrome-extension://onfldbkpmmcaepamcdfbkehekmpbmonj",
    "chrome-extension://flcnfkeekiohhhikkfkpihdmokopjgmc",
    "chrome-extension://ngpaediapbkndhliglmnmgogljneopfl",
]
CORS_ALLOW_CREDENTIALS = True

# 3. HTTPS 프록시 설정
# Nginx Proxy Manager가 넘겨주는 'X-Forwarded-Proto: https' 헤더를 신뢰합니다.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# 4. 쿠키 보안 설정 (조건부 적용)
# 배포 환경(DEBUG=False)에서만 Secure 쿠키를 강제합니다.
# 로컬(DEBUG=True)에서는 False로 두어야 로그인 에러가 발생하지 않습니다.
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
else:
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_SECURE = False

SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

SITE_ID = 1