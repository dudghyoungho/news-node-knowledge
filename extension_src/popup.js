// popup.js

// config.js에서 설정된 값을 가져옴
const SERVER_URL = typeof CONFIG !== 'undefined' ? CONFIG.API_BASE_URL : "https://news.young-dev.link";

console.log(`[Popup] Current Env: ${typeof CONFIG !== 'undefined' ? CONFIG.ENV : 'DEV'}`);
console.log(`[Popup] Server URL: ${SERVER_URL}`);

// 읽기 기록 수집 동의 문구. 보내는 항목(content_script.js의 logData)이나 쓰임이 바뀌면
// 여기와 개인정보처리방침(privacy.html)을 같이 고친다.
const CONSENT_TEXT = {
    KR: {
        title: "읽기 기록을 수집해도 될까요?",
        intro: "문맥 학습(Context Learning)을 켜면, 지원하는 뉴스·블로그 사이트에서 기사를 7초 이상 볼 때 아래 정보를 News Node 서버로 보내 내 계정에 저장합니다.",
        items: ["기사 주소, 제목, 설명, 대표 이미지 주소, 분류", "머문 시간, 스크롤 깊이, 클릭 수", "선택한 지역(KR/AU)"],
        use: "맞춤 추천과 내 서재, 지식 그래프에만 씁니다. 추천에 반영할 때 기사 제목과 설명을 OpenAI가 처리합니다. 동의하지 않아도 요약과 저장은 그대로 쓸 수 있고, 언제든지 끌 수 있습니다.",
        yes: "동의하고 켜기", no: "동의하지 않음", policy: "개인정보처리방침",
    },
    AU: {
        title: "Can we record your reading activity?",
        intro: "With Context Learning on, when you view an article on a supported news or blog site for 7 seconds or more, we send the following to the News Node server and store it in your account.",
        items: ["Article address, title, description, main image address and category", "Time spent, scroll depth and number of clicks", "Your selected region (KR/AU)"],
        use: "We use it only for your recommendations, library and knowledge graph. To personalize recommendations, OpenAI processes the article title and description. Summaries and saving work without this, and you can turn it off at any time.",
        yes: "Agree and turn on", no: "Don't agree", policy: "Privacy Policy",
    },
};

document.addEventListener('DOMContentLoaded', () => {
    // ----------------------------------------------------------------
    // 1. DOM Elements Selection
    // ----------------------------------------------------------------
    const loginSection = document.getElementById('login-section');
    const mainSection = document.getElementById('main-section');
    const consentSection = document.getElementById('consent-section');
    const trackingSettings = document.getElementById('tracking-settings');
    
    // Buttons
    const btnGoogle = document.getElementById('btn-google-login');
    const btnDemoLogin = document.getElementById('btn-demo-login'); // [추가됨]
    const btnLogout = document.getElementById('btn-logout');
    const btnSummarize = document.getElementById('btn-summarize');
    const btnSave = document.getElementById('btn-save');
    const btnGraph = document.getElementById('btn-graph');
    
    // Inputs & Display
    const regionSelector = document.getElementById('region-selector');
    const summaryBox = document.getElementById('summary-box');
    const statusMsg = document.getElementById('status');
    const toggleTracking = document.getElementById('toggle-tracking');

    // State Variables
    let userToken = null;
    let currentUrl = "";
    let summaryText = "";           // 서버가 보낸 요약 그대로. 저장할 때는 화면의 글이 아니라 이것을 보낸다
    let currentRegion = 'KR'; // Default
    let isDemo = false;             // 데모 계정은 여러 사람이 함께 쓰므로 읽기 기록을 남기지 않는다
    let trackingConsent;            // true: 동의, false: 거절·끔, undefined: 아직 묻지 않음

    // ----------------------------------------------------------------
    // 2. Initialization (Token, Region, Tracking Settings)
    // ----------------------------------------------------------------
    chrome.storage.local.get(['api_token', 'region', 'trackingConsent', 'enableTracking', 'isDemo'], (result) => {
        // 2-1. Load Region
        if (result.region) {
            currentRegion = result.region;
            if(regionSelector) regionSelector.value = currentRegion;
        }

        // 2-2. Load Tracking Consent
        // 예전 버전(enableTracking)은 묻지 않고 켜 두었으므로, 켜져 있던 값은 동의로 보지 않는다.
        // 직접 꺼 둔 값(false)은 거절로 존중해 다시 묻지 않는다.
        isDemo = result.isDemo === true;
        trackingConsent = result.trackingConsent;
        if (trackingConsent === undefined && result.enableTracking === false) trackingConsent = false;

        // 2-3. Check Login
        if (result.api_token) {
            userToken = result.api_token;
            enterAfterLogin();
        } else {
            showLoginSection();
        }
    });

    // ----------------------------------------------------------------
    // 3. UI Event Handlers
    // ----------------------------------------------------------------

    // [Region Change]
    if(regionSelector) {
        regionSelector.addEventListener('change', (e) => {
            currentRegion = e.target.value;
            fillConsentText();
            chrome.storage.local.set({ 'region': currentRegion }, () => {
                if (!mainSection.classList.contains('hidden')) {
                    summaryBox.textContent = `Region switched to ${currentRegion}.\nClick button to summarize.`;
                    btnSummarize.classList.remove('hidden');
                    btnSave.classList.add('hidden');
                }
            });
        });
    }

    // [Tracking Toggle Change]
    if(toggleTracking) {
        toggleTracking.addEventListener('change', (e) => {
            // 켤 때는 무엇을 보내는지 먼저 보여 주고 동의를 받는다. 끄는 것은 바로 한다.
            if (e.target.checked) showConsentSection();
            else saveConsent(false);
        });
    }

    // [Consent Buttons]
    document.getElementById('btn-consent-yes').addEventListener('click', () => { saveConsent(true); showMainSection(); });
    document.getElementById('btn-consent-no').addEventListener('click', () => { saveConsent(false); showMainSection(); });

    function saveConsent(agreed) {
        trackingConsent = agreed;
        if(toggleTracking) toggleTracking.checked = agreed;
        chrome.storage.local.set({ 'trackingConsent': agreed }, () => {
            statusMsg.textContent = agreed ? "Context learning enabled." : "Context learning disabled.";
            setTimeout(() => { statusMsg.textContent = ""; }, 1500);
        });
    }

    // ----------------------------------------------------------------
    // 4. Helper Functions (Screen Transition)
    // ----------------------------------------------------------------
    // 로그인한 뒤 처음 보여 줄 화면: 아직 고르지 않았으면 동의부터 묻는다
    function enterAfterLogin() {
        if (!isDemo && trackingConsent === undefined) showConsentSection();
        else showMainSection();
    }

    function fillConsentText() {
        const text = CONSENT_TEXT[currentRegion] || CONSENT_TEXT.KR;
        const put = (id, value) => { document.getElementById(id).textContent = value; };
        put('consent-title', text.title);
        put('consent-intro', text.intro);
        put('consent-use', text.use);
        put('btn-consent-yes', text.yes);
        put('btn-consent-no', text.no);
        put('consent-policy', text.policy);
        document.getElementById('consent-items').replaceChildren(...text.items.map(item => {
            const li = document.createElement('li');
            li.textContent = item;
            return li;
        }));
    }

    function showConsentSection() {
        fillConsentText();
        if(loginSection) loginSection.classList.add('hidden');
        if(mainSection) mainSection.classList.add('hidden');
        consentSection.classList.remove('hidden');
    }

    // 3줄 요약을 한 줄씩 나누어 보여 준다. 줄 앞의 "- "는 화면에서만 뺀다
    function showSummary(text) {
        summaryBox.replaceChildren(...text.split('\n').map(line => line.replace(/^\s*(?:[-•*]|\d+[.)])\s+/, '').trim()).filter(Boolean).map(line => {
            const row = document.createElement('div');
            row.className = 'line';
            row.textContent = line;
            return row;
        }));
        summaryBox.scrollTop = summaryBox.scrollHeight;
    }

    function showLoginSection() {
        consentSection.classList.add('hidden');
        if(loginSection) loginSection.classList.remove('hidden');
        if(mainSection) mainSection.classList.add('hidden');
        if(statusMsg) statusMsg.textContent = "";
        
        // 데모 버튼 상태 초기화
        if(btnDemoLogin) {
            btnDemoLogin.textContent = "Try Demo Mode (Guest)";
            btnDemoLogin.disabled = false;
        }
    }

    function showMainSection() {
        if(loginSection) loginSection.classList.add('hidden');
        consentSection.classList.add('hidden');
        if(mainSection) mainSection.classList.remove('hidden');
        if(toggleTracking) toggleTracking.checked = trackingConsent === true;
        if(trackingSettings) trackingSettings.classList.toggle('hidden', isDemo);
        
        if(btnSummarize) {
            btnSummarize.classList.remove('hidden');
            btnSummarize.disabled = false;
            btnSummarize.textContent = "Generate Summary";
        }
        
        if(btnSave) {
            btnSave.classList.add('hidden');
            btnSave.textContent = "Save to My Library";
            btnSave.disabled = false;
        }
        
        if(summaryBox) summaryBox.textContent = "Click the button to start AI summarization.";
    }

    // ----------------------------------------------------------------
    // 5. Auth Logic (Login / Logout)
    // ----------------------------------------------------------------
    
    // [Google Login]
    if(btnGoogle) {
        btnGoogle.addEventListener('click', () => {
            statusMsg.textContent = "Authenticating...";
            
            chrome.identity.getAuthToken({ interactive: true }, function(token) {
                if (chrome.runtime.lastError || !token) {
                    console.error(chrome.runtime.lastError);
                    statusMsg.textContent = "Login failed.";
                    return;
                }

                statusMsg.textContent = "Verifying token...";

                // Backend Login API
                fetch(`${SERVER_URL}/api/news/auth/google/`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ access_token: token })
                })
                .then(res => res.json())
                .then(data => {
                    if (data.token) {
                        userToken = data.token;
                        chrome.storage.local.set({ 'api_token': userToken }, () => {
                            statusMsg.textContent = "";
                            enterAfterLogin();
                        });
                    } else {
                        throw new Error(data.error || "Login failed");
                    }
                })
                .catch(err => {
                    statusMsg.textContent = "Error: " + err.message;
                });
            });
        });
    }

    // [NEW] Demo Login Logic (여기에 추가됨)
    if (btnDemoLogin) {
        btnDemoLogin.addEventListener('click', async () => {
            // UI Update
            const originalText = btnDemoLogin.textContent;
            btnDemoLogin.textContent = "Connecting...";
            btnDemoLogin.disabled = true;
            statusMsg.textContent = "Entering Demo Mode...";

            try {
                // 1. Call Backend Demo API
                const response = await fetch(`${SERVER_URL}/api/news/auth/demo/`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' }
                });

                const data = await response.json();

                if (response.ok && data.token) {
                    // 2. Save Token (Same key 'api_token' as Google Login)
                    userToken = data.token;
                    isDemo = true;
                    chrome.storage.local.set({ 
                        'api_token': userToken,
                        'isDemo': true,
                        'username': data.username // Optional: if you want to display name
                    }, () => {
                        console.log("✅ Demo Token Saved");
                        showMainSection();
                        statusMsg.textContent = `Welcome, ${data.username}!`;
                    });
                } else {
                    throw new Error(data.message || "Demo login failed");
                }
            } catch (error) {
                console.error("Demo Login Error:", error);
                statusMsg.textContent = "Error: " + error.message;
                btnDemoLogin.textContent = originalText;
                btnDemoLogin.disabled = false;
            }
        });
    }

    // [Logout]
    if(btnLogout) {
        btnLogout.addEventListener('click', (e) => {
            e.preventDefault(); 
            // 다음에 로그인하는 사람이 다를 수 있으므로 동의도 함께 지운다
            chrome.storage.local.remove(['api_token', 'trackingConsent', 'isDemo'], () => {
                userToken = null;
                isDemo = false;
                trackingConsent = undefined;
                showLoginSection();
            });
        });
    }

    // ----------------------------------------------------------------
    // 6. Summarize Logic (기존 로직 그대로 사용 - 토큰만 있으면 됨)
    // ----------------------------------------------------------------
    if(btnSummarize) {
        btnSummarize.addEventListener('click', async () => {
            btnSummarize.disabled = true;
            summaryBox.textContent = "Analyzing article..."; 
            statusMsg.textContent = "Processing...";

            try {
                const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
                if(!tab) throw new Error("No active tab found");
                currentUrl = tab.url;

                const response = await fetch(`${SERVER_URL}/api/news/summarize/`, {
                    method: 'POST',
                    headers: { 
                        'Content-Type': 'application/json',
                        'Authorization': `Token ${userToken}` 
                    },
                    body: JSON.stringify({ 
                        url: currentUrl,
                        region: currentRegion 
                    })
                });

                if (!response.ok) {
                    if (response.status === 401) {
                        alert("Session expired. Please log in again.");
                        btnLogout.click();
                        return;
                    }
                    const errData = await response.json();
                    if (errData.is_saved) { // 백엔드 응답 키 확인 필요 (is_saved or status)
                         summaryBox.textContent = "Already saved.\nCheck your library.";
                         btnSummarize.textContent = "Already in Library";
                         statusMsg.textContent = "";
                         return;
                    }
                    throw new Error(errData.error || "Summarization failed");
                }

                // Streaming Response Handling
                summaryText = "";
                const reader = response.body.getReader();
                const decoder = new TextDecoder();
                
                while (true) {
                    const { done, value } = await reader.read();
                    if (done) break;
                    summaryText += decoder.decode(value, { stream: true });   // 한글이 조각 사이에서 잘려도 이어 붙인다
                    showSummary(summaryText);
                }
                summaryText += decoder.decode();
                showSummary(summaryText);

                btnSummarize.classList.add('hidden'); 
                btnSave.classList.remove('hidden');   
                statusMsg.textContent = "Summary generated.";

            } catch (error) {
                summaryBox.textContent = "Error: " + error.message;
                btnSummarize.disabled = false;
                btnSummarize.textContent = "Retry";
                statusMsg.textContent = "";
            }
        });
    }

    // ----------------------------------------------------------------
    // 7. Save Logic (기존 로직 그대로 사용)
    // ----------------------------------------------------------------
    if(btnSave) {
        btnSave.addEventListener('click', async () => {
            statusMsg.textContent = "Saving...";

            try {
                const response = await fetch(`${SERVER_URL}/api/news/save/`, {
                    method: 'POST',
                    headers: { 
                        'Content-Type': 'application/json',
                        'Authorization': `Token ${userToken}` 
                    },
                    body: JSON.stringify({ 
                        url: currentUrl,
                        summary: summaryText,
                        region: currentRegion
                    })
                });

                if (response.ok) {
                    btnSave.textContent = "Saved";
                    btnSave.disabled = true;
                    statusMsg.textContent = "Saved to Library.";
                    setTimeout(() => window.close(), 1500);
                } else {
                    const errData = await response.json();
                    throw new Error(errData.error || "Save failed");
                }
            } catch (error) {
                statusMsg.textContent = "Error: " + error.message;
            }
        });
    }

    // ----------------------------------------------------------------
    // 8. Dashboard Link
    // ----------------------------------------------------------------
    if (btnGraph) {
        btnGraph.addEventListener('click', async () => {
            if (!userToken) {
                alert("Login required.");
                return;
            }
            // 대시보드 진입: 영구 토큰 대신 60초짜리 일회용 코드를 주소에 싣는다
            // (주소는 브라우저 기록·서버 접근 로그에 남기 때문)
            try {
                const res = await fetch(`${SERVER_URL}/api/news/auth/dashboard-code/`, {
                    method: 'POST',
                    headers: { 'Authorization': `Token ${userToken}` }
                });
                if (!res.ok) throw new Error(`HTTP ${res.status}`);
                const { code } = await res.json();
                const targetUrl = `${SERVER_URL}/api/news/dashboard/?code=${encodeURIComponent(code)}&region=${currentRegion}`;
                chrome.tabs.create({ url: targetUrl });
            } catch (e) {
                console.error('Dashboard open failed:', e);
                alert("Could not open the dashboard. Please try again.");
            }
        });
    }
});