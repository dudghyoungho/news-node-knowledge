// extension_src/config.js

// [핵심 수정 1] 이미 CONFIG가 로드되어 있다면 스크립트 종료 (중복 실행 방지)
if (typeof CONFIG !== 'undefined') {
    // 이미 로드됨, 아무것도 하지 않고 종료
} else {

    // [핵심 수정 2] const 대신 var 사용 (혹시 모를 재선언 충돌 방지)
    var _SETTINGS = {
        ENV: 'development', 
        
        URL_MAP: {
            development: 'http://localhost:8000',
            production: 'https://news.young-dev.link' 
        }
    };

    // 전역 객체(CONFIG) 생성
    var _CONFIG_OBJ = {
        ENV: _SETTINGS.ENV,
        API_BASE_URL: _SETTINGS.URL_MAP[_SETTINGS.ENV] || _SETTINGS.URL_MAP.development
    };

    // 환경별 모듈 내보내기 처리 (호환성 확보)
    if (typeof self !== 'undefined') {
        self.CONFIG = _CONFIG_OBJ;
    }
    if (typeof window !== 'undefined') {
        window.CONFIG = _CONFIG_OBJ;
    }
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = _CONFIG_OBJ;
    }
}