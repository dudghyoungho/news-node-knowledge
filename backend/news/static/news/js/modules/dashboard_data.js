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
        this.loadRecentNews();     // 최근 기사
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

    // 3. 최근 기사 (Library의 Recent). 누르면 상세 창(요약 + Bridge)이 열린다.
    // 상세 창으로 가는 길은 여기뿐이다 (dashboard_tests/article_sheet.test.js)
    loadRecentNews: function() {
        const container = document.getElementById('recent-news-list');
        if (!container) return;

        fetch(`/api/news/stats/?region=${this.region}`)
            .then(res => res.json())
            .then(data => {
                const articles = data.recent_articles || [];
                if (articles.length === 0) {
                    container.replaceChildren(this.notice('No recent reading history.', 'padding: 20px 0; color: #6f695d; font-size: 14px;'));
                    return;
                }
                container.replaceChildren(...articles.slice(0, 5).map(art => {
                    const item = Dom.el('div', 'item', [
                        Dom.el('div', 'title', art.title),
                        Dom.el('div', 'date', art.date ? art.date.substring(5, 10) : 'Recent')
                    ]);
                    item.style.cursor = 'pointer';
                    item.addEventListener('click', () => DashboardUI.openModal(art.id, art.url));
                    return item;
                }));
            })
            .catch(err => console.error(err));
    },

    // 4. 새 주제 추천 (Library의 Discover)
    loadDiscover: function() {
        fetch(`/api/news/rag/external/?region=${this.region}`)
            .then(res => res.json())
            .then(data => this.renderSearchRecs(data.search_recommendations || {}))
            .catch(err => {
                const container = document.getElementById('external-list');
                if (container) container.replaceChildren(this.notice('Failed to connect.', 'color: #A52A2A; font-size: 14px;'));
            });
    },

    // 5. 상세 창의 요약과 Bridge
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
                    // 발행일을 모르면 수집·저장한 날이다. 그 날짜를 발행일처럼 보이게 두지 않는다
                    const collected = anchor.date_source === 'collected' ? (this.region === 'KR' ? ' · 수집일' : ' · collected') : '';
                    document.getElementById('modal-date').innerText = (anchor.date || '') + collected;
                    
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

    // 6. 추천 카드 (Discover). 모양은 search.css의 .ext-*
    createCard: function(item) {
        const article = item.article || {};
        const body = Dom.el('div', 'ext-body', [
            Dom.el('div', 'ext-meta', [
                Dom.el('span', 'ext-source', item.source || 'WEB'),
                Dom.el('span', '', item.date || '')
            ]),
            Dom.el('h4', 'ext-title', item.title || article.title || 'No Title')
        ]);
        const summary = Dom.plainText(item.summary || article.summary);
        if (summary) body.append(Dom.el('p', 'ext-desc', summary));

        const card = Dom.el('div', 'ext-card', [this.createThumbnail(item.thumbnail || article.thumbnail), body]);
        card.addEventListener('click', () => Dom.openArticle(item.url || article.url));
        return card;
    },

    // 썸네일. 주소가 없거나 이미지를 불러오지 못하면 빈 칸(망점)
    createThumbnail: function(url) {
        const box = Dom.el('div', 'ext-thumb');
        const src = Dom.webUrl(url);
        if (!src) return box;
        const img = Dom.el('img', '');
        img.alt = '';
        img.addEventListener('error', () => img.remove(), { once: true });
        img.src = src;
        box.append(img);
        return box;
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
            container.replaceChildren(this.notice(this.textPack.noExternal, 'padding: 12px 0; color: #6f695d; font-size: 14px;'));
            return;
        }
        container.replaceChildren(...items.map(item => this.createCard(item)));
    },

    // 7. 차트 렌더링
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