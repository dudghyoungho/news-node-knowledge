// dashboard_data.js - API Fetching & Rendering
window.DashboardData = {
    region: 'KR',
    textPack: {},

    // 1. 초기화
    init: function(region, textPack) {
        console.log("1. [DashboardData] init() 실행됨");
        this.region = region;
        this.textPack = textPack;
        
        this.loadStatsData();      // 통계 차트
        this.loadRecentNews();     // 최근 기사 (사이드바 + Bridge)
    },

    // 기사가 없을 때의 안내
    emptyNotice: function(message) {
        const icon = Dom.el('div', '', '📭');
        icon.style.cssText = 'font-size: 20px; margin-bottom: 8px;';
        const title = Dom.el('div', 'text-gray-600', 'No Context Found');
        title.style.cssText = 'font-weight: bold; font-size: 13px; margin-bottom: 4px;';
        const desc = Dom.el('div', 'text-gray-500', message);
        desc.style.fontSize = '11px';
        const box = Dom.el('div', '', [icon, title, desc]);
        box.style.padding = '10px 0';
        return box;
    },

    // 한 줄 안내
    notice: function(message, css) {
        const box = Dom.el('div', '', message);
        box.style.cssText = css;
        return box;
    },

    // 2. 통계 데이터 로드
    loadStatsData: function() {
        if (!document.getElementById('weeklyChart')) return; 
        fetch(`/api/news/stats/?region=${this.region}`)
            .then(res => res.json())
            .then(data => {
                if(document.getElementById('user-persona') && data.persona) {
                    document.getElementById('user-persona').innerText = data.persona;
                }
                this.renderWeeklyChart(data.daily_activity);
                this.renderCategoryChart(data.category_distribution);
            })
            .catch(err => console.error(err));
    },

    // 3. 최근 뉴스 로드 (사이드바 + Knowledge Map 트리거)
    loadRecentNews: function() {
        // console.log("2. [DashboardData] loadRecentNews() 시작");
        const container = document.getElementById('recent-news-list');
        const bridgeLoading = document.getElementById('bridge-loading-state');
        const bridgeContent = document.getElementById('bridge-content-box');

        if (!container) return;

        fetch(`/api/news/stats/?region=${this.region}`) 
            .then(res => res.json())
            .then(data => {
                const articles = data.recent_articles || []; 
                
                // [CASE A] 최근 기사가 없는 경우
                if (articles.length === 0) {
                    container.replaceChildren(this.notice('No recent reading history.', 'padding: 20px 0; color: #6f695d; font-size: 14px;'));
                    
                    // Bridge 섹션 (신문 디자인 내부)
                    if (bridgeLoading) {
                        bridgeLoading.style.display = 'block';
                        bridgeLoading.replaceChildren(this.emptyNotice('Read news to generate your knowledge map.'));
                    }
                    if (bridgeContent) bridgeContent.style.display = 'none';
                    return; 
                }
                
                // [CASE B] 사이드바 리스트 (다크 테마 유지)
                container.replaceChildren(...articles.slice(0, 5).map(art => {
                    const item = Dom.el('div', 'item', [
                        Dom.el('div', 'title', art.title),
                        Dom.el('div', 'date', art.date ? art.date.substring(5, 10) : 'Recent')
                    ]);
                    item.style.cursor = 'pointer';
                    item.addEventListener('click', () => Dom.openArticle(art.url));
                    return item;
                }));

                // [핵심] 가장 최신 기사 ID로 Bridge 로딩 시작
                if (articles.length > 0) {
                    this.loadEmbeddedBridge(articles[0].id);
                }
            })
            .catch(err => {
                // console.warn("Recent News Error:", err);
                if (bridgeLoading) bridgeLoading.textContent = "Failed to load data.";
            });
    },

    // 4. Librarian 데이터 로드 (Time Capsule + Recommendations)
    // 4. Librarian 데이터 로드 (Time Capsule) - [제목 undefined 수정 & 디자인 개선]
    loadLibrarianData: function() {
        // (1) Time Capsule: 칸이 있는 화면에서만 부른다 (복습은 Today의 Remind가 맡는다)
        if (document.getElementById('review-card')) fetch(`/api/news/rag/review/?region=${this.region}`)
            .then(res => res.json())
            .then(data => {
                const container = document.getElementById('review-card');
                if(!container) return;
                
                if (data.message) {
                    const message = Dom.el('p', 'text-gray-500 italic', data.message);
                    message.style.cssText = 'text-align:center; padding: 20px;';
                    container.replaceChildren(message);
                    return;
                }
                
                // [Undefined 해결] 데이터 구조가 { article: {...} } 인지 { title: ... } 인지 모두 대응
                const article = data.article || data; 
                const title = article.title || "Untitled Article"; 
                const targetId = article.id || null;
                const openArticle = () => targetId ? DashboardUI.openModal(targetId, article.url) : Dom.openArticle(article.url);

                const heading = Dom.el('h3', 'text-lg md:text-xl font-black text-gray-900 leading-snug font-serif-title mb-2 hover:text-red-800 cursor-pointer transition', `"${title}"`);
                heading.addEventListener('click', openArticle);

                const comment = Dom.el('p', 'text-xs md:text-sm text-gray-700 italic font-medium leading-relaxed', `"${data.comment || 'No comment'}"`);
                comment.style.whiteSpace = 'pre-line';   // 줄바꿈 유지

                const button = Dom.el('button', 'w-full text-center py-2 text-xs font-bold uppercase tracking-widest text-blue-800 hover:text-red-800 hover:underline transition', `${this.textPack.readButton} →`);
                button.addEventListener('click', openArticle);

                container.replaceChildren(
                    Dom.el('div', 'flex justify-between items-end mb-3 border-b border-gray-200 pb-2', [
                        Dom.el('span', 'text-xs font-bold text-red-800 tracking-widest uppercase flex items-center gap-1', [
                            Dom.el('span', '', '📜'), ` ${this.textPack.reviewTitle}`
                        ]),
                        Dom.el('span', 'text-[10px] text-gray-400 font-serif-title italic', data.date || 'Memory')
                    ]),
                    Dom.el('div', 'mb-4', heading),
                    Dom.el('div', 'bg-gray-50 p-3 border-l-4 border-red-800 rounded-r-md mb-3', comment),
                    button
                );
            })
            .catch(err => {
                console.error("Librarian Error:", err);
            });

        // (2) Recommendations (이하는 동일)
        fetch(`/api/news/rag/external/?region=${this.region}`)
            .then(res => res.json())
            .then(data => {
                this.renderVectorRecs(data.vector_recommendations || []);
                this.renderSearchRecs(data.search_recommendations || {});
            })
            .catch(err => {
                const container = document.getElementById('external-list');
                if (container) container.replaceChildren(this.notice('Failed to connect.', 'color:#e74c3c; text-align:center;'));
            });
    },


        // 5. [Embedded] 대시보드 삽입용 Bridge 로더
    // 5. [Embedded] 대시보드 삽입용 Bridge 로더
    loadEmbeddedBridge: function(articleId) {
        if (!articleId) return;

        const section = document.getElementById('section-bridge-dashboard');
        const loadingState = document.getElementById('bridge-loading-state');
        const contentBox = document.getElementById('bridge-content-box');
        
        const slotA = document.getElementById('dash-slot-a');
        const slotB = document.getElementById('dash-slot-b');
        const anchorLabel = document.getElementById('dash-anchor-title');
        
        if (!section) return;

        if (loadingState) {
            loadingState.style.display = 'block';
            const loading = Dom.el('div', 'loading-text', 'Analyzing context connections...');
            loading.style.fontSize = '13px';
            loadingState.replaceChildren(loading);
        }
        if (contentBox) contentBox.style.display = 'none';

        fetch(`/api/news/articles/${articleId}/bridge/?region=${this.region}`)
            .then(res => res.json())
            .then(data => {
                // 데이터 없음
                if (!data.slot_a && !data.slot_b) {
                    if (loadingState) {
                        loadingState.style.display = 'block'; 
                        loadingState.replaceChildren(this.emptyNotice('Try reading more articles.'));
                    }
                    return;
                }

                if (loadingState) loadingState.style.display = 'none';
                
                // [수정 1] 레이아웃 변경 (Grid 1단 강제 적용 -> 위/아래 배치)
                if (contentBox) {
                    contentBox.style.display = 'grid';
                    contentBox.classList.remove('md:grid-cols-2'); // 기존 2단 제거
                    contentBox.classList.add('grid-cols-1');      // 1단 적용
                    contentBox.style.gap = '24px';                  // 간격 넓힘
                }

                if (data.anchor && anchorLabel) {
                    anchorLabel.innerText = `Source: "${data.anchor.title.substring(0, 30)}..."`;
                }

                if (data.slot_a) {
                    this.fillBridgeCard(slotA, data.slot_a);
                    // [수정 2] 색깔 바 제거 (회색 테두리로 덮어쓰기)
                    slotA.style.borderLeft = '1px solid #e5e7eb';
                    slotA.style.borderRight = '1px solid #e5e7eb'; // 균형을 위해 양쪽 동일하게
                } else {
                    if(slotA) slotA.style.display = 'none';
                }

                if (data.slot_b) {
                    this.fillBridgeCard(slotB, data.slot_b);
                    // [수정 2] 색깔 바 제거 (회색 테두리로 덮어쓰기)
                    slotB.style.borderLeft = '1px solid #e5e7eb';
                    slotB.style.borderRight = '1px solid #e5e7eb';
                } else {
                    if(slotB) slotB.style.display = 'none';
                }
            })
            .catch(err => {
                if (loadingState) {
                    loadingState.style.display = 'block';
                    loadingState.replaceChildren(this.notice('⚠️ Connection Error', 'color: #e74c3c; font-size: 12px; padding: 10px;'));
                }
            });
    },

    // [Helper] 대시보드 카드 채우기 -> 클릭 시 모달 Open
    fillBridgeCard: function(element, data) {
        if (!element || !data) return;
        const article = data.article;
        const matches = data.matches || [];
        
        
        element.querySelector('.bridge-keywords').replaceChildren(...matches.map(k => Dom.el('span', '', `#${k}`)));
        element.querySelector('.bridge-title').innerText = article.title;
        element.querySelector('.bridge-comment').innerText = `"${data.comment}"`;
        
        element.onclick = () => DashboardUI.openModal(article.id, article.url);
        element.style.display = 'block';
    },

    // 6. [Modal] 모달 내부용 Bridge 로더
    loadBridgeData: function(articleId) {
        const slotA = document.getElementById('bridge-slot-a');
        const slotB = document.getElementById('bridge-slot-b');
        const container = document.getElementById('bridge-section');

        if(container) container.style.display = 'block';
        if(slotA) slotA.style.display = 'none';
        if(slotB) slotB.style.display = 'none';

        fetch(`/api/news/articles/${articleId}/bridge/?region=${this.region}`)
            .then(res => res.json())
            .then(data => {
                if (data.anchor) {
                    const anchor = data.anchor;
                    document.getElementById('modal-title').innerText = anchor.title;
                    document.getElementById('modal-date').innerText = anchor.date;
                    
                    // 썸네일 처리
                    const thumbImg = document.getElementById('modal-thumb');
                    if(thumbImg) {
                         if(anchor.thumbnail) {
                             thumbImg.src = anchor.thumbnail;
                             thumbImg.style.display = 'block';
                         } else {
                             thumbImg.style.display = 'none';
                         }
                    }

                    const badge = document.getElementById('modal-category');
                    if (badge) {
                        badge.innerText = anchor.category;
                        badge.style.display = 'inline-block';
                    }
                    document.getElementById('modal-summary').innerText = anchor.summary;
                } else {
                    document.getElementById('modal-title').innerText = "Article Not Found";
                }

                if (!data.slot_a && !data.slot_b) {
                    if(container) container.style.display = 'none';
                    return;
                }

                if (data.slot_a) this.renderBridgeCard(slotA, data.slot_a);
                if (data.slot_b) this.renderBridgeCard(slotB, data.slot_b);
            })
            .catch(err => {
                if(container) container.style.display = 'none';
            });
    },

    // [Helper] 모달 내부 카드 채우기 -> 클릭 시 원문 이동
    renderBridgeCard: function(element, data) {
        if (!element || !data) return;
        const article = data.article;
        const matches = data.matches || [];
        
        element.querySelector('.bridge-keywords').replaceChildren(...matches.map(k => Dom.el('span', '', `#${k}`)));
        element.querySelector('.bridge-title').innerText = article.title;
        element.querySelector('.bridge-comment').innerText = `"${data.comment}"`;
        
        element.onclick = () => Dom.openArticle(article.url);
        element.style.display = 'block';
    },

    // 7. [Common] 추천 카드 (My Taste / Discovery)
    createCard: function(item, type) {
        // item 안에 article 객체가 있을 수도 있고, item 자체가 기사일 수도 있음
        const article = item.article || {};
        const isVector = type === 'vector';
        const similarity = item.similarity ? Math.round(item.similarity) : null;

        // 우측 상단: 유사도(보라색 박스) 또는 날짜
        const meta = isVector && similarity
            ? Dom.el('span', 'flex items-center justify-center px-2 py-1 rounded bg-indigo-50 text-indigo-700 border border-indigo-100 text-xs font-bold shadow-sm', `${similarity}% Match`)
            : Dom.el('span', 'text-[10px] text-gray-400', item.date || '');

        const body = Dom.el('div', 'flex-1 min-w-0 flex flex-col',
            Dom.el('div', 'flex justify-between items-start', [
                Dom.el('span', 'inline-block px-1.5 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider bg-gray-100 text-gray-600 border border-gray-200 self-start', item.source || 'WEB'),
                meta
            ]));
        if (isVector) {
            body.append(Dom.el('div', 'flex items-center gap-2 mb-2 mt-1', [
                Dom.el('span', 'flex-shrink-0 px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-wide bg-red-50 text-red-700 border border-red-100', `🎯 ${item.reason_tag || 'RECOMMEND'}`),
                Dom.el('span', 'text-[10px] text-gray-400 truncate leading-none pt-0.5', item.reason_desc || 'Relevant to your interests')
            ]));
        }
        body.append(
            Dom.el('h4', 'text-sm md:text-[15px] font-bold text-gray-900 leading-snug group-hover:text-red-800 transition line-clamp-2 mt-1 mb-1', item.title || article.title || 'No Title'),
            Dom.el('p', 'text-xs text-gray-500 line-clamp-1 hidden md:block', Dom.plainText(item.summary || article.summary) || 'No description available.')
        );

        const card = Dom.el('div', 'group relative flex gap-4 p-3 bg-white border border-gray-200 shadow-[0_2px_8px_rgba(0,0,0,0.04)] hover:shadow-[0_4px_12px_rgba(0,0,0,0.08)] hover:border-gray-300 transition-all cursor-pointer rounded-lg mb-3', [
            Dom.el('div', 'w-20 h-20 md:w-24 md:h-24 flex-shrink-0 bg-gray-100 rounded-md overflow-hidden border border-gray-100 relative', this.createThumbnail(item.thumbnail || article.thumbnail)),
            body
        ]);
        card.addEventListener('click', () => Dom.openArticle(item.url || article.url));
        return card;
    },

    // 썸네일. 주소가 없거나 이미지를 불러오지 못하면 신문 아이콘
    createThumbnail: function(url) {
        const placeholder = () => Dom.el('div', 'w-full h-full flex items-center justify-center bg-gray-100 text-gray-300 text-xl', '📰');
        const src = Dom.webUrl(url);
        if (!src) return placeholder();
        const img = Dom.el('img', 'w-full h-full object-cover transition duration-500 group-hover:scale-105');
        img.alt = '';
        img.addEventListener('error', () => img.replaceWith(placeholder()), { once: true });
        img.src = src;
        return img;
    },
        
    renderVectorRecs: function(items) {
        const container = document.getElementById('vector-list');
        if (!container) return;
        if (items.length === 0) {
            container.replaceChildren(this.notice('Read more articles to get personalized recommendations.', 'padding:15px; color:#636e72; font-size:13px; text-align:center;'));
            return;
        }
        container.replaceChildren(...items.map(item => this.createCard(item, 'vector')));
    },

    renderSearchRecs: function(data) {
        const container = document.getElementById('external-list');
        const keywordContainer = document.getElementById('discovery-keywords');
        if (!container) return;
        const items = data.articles || [];
        
        if (keywordContainer) {
            const keywords = (data.keywords || data.keyword || "General").split(',');
            keywordContainer.replaceChildren(...keywords.map(k => Dom.el('span', 'keyword-tag', `#${k.trim()}`)));
        }
        if (items.length === 0) {
            container.replaceChildren(this.notice(this.textPack.noExternal, 'padding:20px; color:#636e72; text-align:center;'));
            return;
        }
        container.replaceChildren(...items.map(item => this.createCard(item, 'search')));
    },

    // 8. 차트 렌더링
    renderWeeklyChart: function(data) {
        if (!data) return;
        const weeklyCtx = document.getElementById('weeklyChart').getContext('2d');
        new Chart(weeklyCtx, {
            type: 'bar', 
            data: {
                labels: data.map(d => d.date),
                datasets: [{
                    label: 'Articles',
                    data: data.map(d => d.count),
                    backgroundColor: '#1A1A1A',
                    hoverBackgroundColor: '#A52A2A',
                    borderRadius: 0,
                    barThickness: 15
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: { y: { display: false }, x: { grid: { display: false }, ticks: { font: { size: 13 } } } }
            }
        });
    },

    renderCategoryChart: function(data) {
        if (!data) return;
        const categoryCtx = document.getElementById('categoryChart').getContext('2d');
        new Chart(categoryCtx, {
            type: 'doughnut',
            data: {
                labels: data.map(c => c.category || 'General'),
                datasets: [{
                    data: data.map(c => c.count),
                    backgroundColor: ['#1A1A1A', '#A52A2A', '#6f695d', '#b9b1a0', '#3d3a35', '#c98a8a', '#8a8478', '#57524a', '#d9d3c5', '#7a2020'],
                    borderColor: '#F4F1EA', borderWidth: 2,
                    hoverOffset: 10
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: 'right', labels: { boxWidth: 10, padding: 8, font: { size: 13 }, color: '#1A1A1A' } } },
                cutout: '65%'
            }
        });
    }
};