// dashboard.js - Main Entry Point & Configuration
document.addEventListener("DOMContentLoaded", function() {
    
    // ============================================================
    // 1. [Settings] Region & Global Config
    // ============================================================
    const urlParams = new URLSearchParams(window.location.search);
    // URL에 파라미터가 없으면 기본값 KR
    const currentRegion = urlParams.get('region') || 'KR'; 
    
    console.log(`🚀 [NewsNode] Dashboard Initialized. Region: ${currentRegion}`);

    // [Chart.js Config] 
    if (typeof Chart !== 'undefined') {
        Chart.defaults.color = '#1A1A1A';
        Chart.defaults.borderColor = '#cfc8b8';
        // 한글/영문 폰트 가독성 최적화
        Chart.defaults.font.family = "'Work Sans', 'Apple SD Gothic Neo', sans-serif";
    }

    // 화면 문구
    const uiText = {
        'KR': { noExternal: "현재 분석된 새로운 토픽이 없습니다." },
        'AU': { noExternal: "No new topics discovered yet." }
    };
    const textPack = uiText[currentRegion] || uiText['KR'];

    // ============================================================
    // 2. [Init] Initialize Modules
    // ============================================================
    
    // 2-1. Data Module 초기화 (API 호출 시작)
    if (window.DashboardData) {
        // dashboard_data.js의 init 실행 -> 통계, 최근 뉴스, 사서 데이터 로드 시작
        DashboardData.init(currentRegion, textPack);
    } else {
        console.error("❌ DashboardData module is missing.");
    }

    // 2-2. UI Module 초기화 (이벤트 리스너 등록)
    if (window.DashboardUI) {
        // 새 주제 추천은 Library에 처음 들어올 때만 부른다
        DashboardUI.init(() => {
            if (window.DashboardData) DashboardData.loadDiscover();
        });
    } else {
        console.error("❌ DashboardUI module is missing.");
    }

    // 2-4. 오늘의 지면 (첫 화면)
    if (window.DashboardToday) {
        DashboardToday.init(currentRegion);
    }

    // 2-3. 서재 검색 탭
    if (window.DashboardSearch) {
        DashboardSearch.init(currentRegion);
    }
});