// dashboard_search.js - 서재 검색 탭 ([기-5])
// 기사 제목·요약은 바깥에서 온 글이다. HTML 문자열로 만들지 않고 textContent로만 넣는다.
window.DashboardSearch = {
    TEXT: {
        KR: {
            mine: '내 기사', public: '공용 기사', loading: '찾는 중…', failed: '검색하지 못했습니다. 잠시 뒤 다시 시도해 주세요.',
            loggedOut: '로그인이 풀렸습니다. 확장 프로그램에서 대시보드를 다시 열어 주세요.',
            noMine: '저장하거나 읽은 기사에는 없습니다.', noPublic: '공용 기사에도 없습니다.',
            summary: '요약 보기', count: n => `${n}개`, firstOf: (shown, n) => `${n}개 중 ${shown}개`,
            matched: { title: '제목에서 찾음', entities: '인물·기관·장소에서 찾음', summary: '요약에서 찾음', content: '본문에서 찾음' },
            region: { KR: '한국', AU: '호주' }
        },
        AU: {
            mine: 'My articles', public: 'Public articles', loading: 'Searching…', failed: 'Search failed. Please try again shortly.',
            loggedOut: 'You are signed out. Open the dashboard again from the extension.',
            noMine: 'Nothing in the articles you saved or read.', noPublic: 'Nothing in public articles either.',
            summary: 'Show summary', count: n => `${n}`, firstOf: (shown, n) => `${shown} of ${n}`,
            matched: { title: 'Found in title', entities: 'Found in names', summary: 'Found in summary', content: 'Found in article' },
            region: { KR: 'Korea', AU: 'Australia' }
        }
    },

    init: function(region) {
        this.text = this.TEXT[region] || this.TEXT.KR;
        this.requestNo = 0;
        this.input = document.getElementById('search-input');
        this.status = document.getElementById('search-status');
        this.results = document.getElementById('search-results');
        const form = document.getElementById('search-form');
        if (!form) return;
        form.addEventListener('submit', (e) => {
            e.preventDefault();
            this.run(this.input.value);
        });
        const tab = document.querySelector('.menu-item[data-target="view-search"]');
        if (tab) tab.addEventListener('click', () => this.input.focus());
    },

    run: async function(query) {
        const requestNo = ++this.requestNo;
        this.setStatus(this.text.loading);
        this.results.replaceChildren();
        let message = this.text.failed;
        try {
            const csrf = document.querySelector('.sidebar input[name=csrfmiddlewaretoken]').value;
            const res = await fetch('/api/news/search/', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                body: JSON.stringify({ q: query })
            });
            const data = await res.json().catch(() => ({}));
            if (requestNo !== this.requestNo) return;       // 그사이 새로 검색했으면 늦게 온 답은 버린다
            if (res.ok) {
                this.setStatus('');
                this.render(data);
                return;
            }
            message = data.error || (res.status === 401 || res.status === 403 ? this.text.loggedOut : message);
        } catch (err) {
            console.error('search failed', err);
        }
        if (requestNo === this.requestNo) this.setStatus(message, true);
    },

    setStatus: function(message, isError = false) {
        this.status.textContent = message;
        this.status.classList.toggle('error', isError);
    },

    render: function(data) {
        const groups = [this.group(this.text.mine, data.mine, this.text.noMine, 'mine')];
        if (data.public) groups.push(this.group(this.text.public, data.public, this.text.noPublic, 'public'));
        this.results.replaceChildren(...groups);
    },

    el: function(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    },

    group: function(title, part, emptyText, className) {
        const section = this.el('section', `search-group ${className}`);
        const heading = this.el('h3', '', title);
        const shown = part.items.length;
        heading.append(this.el('span', '', part.total > shown ? this.text.firstOf(shown, part.total) : this.text.count(part.total)));
        section.append(heading);
        if (!shown) section.append(this.el('p', 'search-empty', emptyText));
        part.items.forEach(item => section.append(this.item(item)));
        return section;
    },

    // [{text, hit}] 조각 → 맞은 부분만 <mark>
    addParts: function(node, parts) {
        parts.forEach(p => node.append(p.hit ? this.el('mark', '', p.text) : document.createTextNode(p.text)));
        return node;
    },

    item: function(item) {
        const card = this.el('article', 'search-item');
        const isWeb = /^https?:\/\//i.test(item.url);        // javascript: 같은 주소는 링크로 만들지 않는다
        const title = this.addParts(this.el(isWeb ? 'a' : 'span', 'search-title'), item.title);
        if (isWeb) {
            title.href = item.url;
            title.target = '_blank';
            title.rel = 'noopener noreferrer';
        }
        const meta = [item.date, this.text.region[item.region], item.category, this.text.matched[item.matched]];
        card.append(title, this.el('div', 'search-meta', meta.filter(Boolean).join(' · ')));
        if (item.snippet.length) card.append(this.addParts(this.el('p', 'search-snippet'), item.snippet));
        if (item.summary) {
            const details = this.el('details');
            details.append(this.el('summary', '', this.text.summary), this.el('p', '', item.summary));
            card.append(details);
        }
        return card;
    }
};
