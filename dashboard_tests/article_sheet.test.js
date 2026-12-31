// 대시보드에서 기사 상세 창(요약 + Bridge)으로 가는 길이 끊기지 않았는지 확인한다.
// 2026-12-30 메뉴 정리 때 상세 창을 여는 곳이 모두 없어졌는데, 화면 틀만 보는 테스트는 잡지 못했다.
// 실행: node --test dashboard_tests/*.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const NEWS = path.join(__dirname, '..', 'backend', 'news');
const read = (...parts) => fs.readFileSync(path.join(NEWS, ...parts), 'utf8');
const tick = () => new Promise(r => setTimeout(r, 5));
const quiet = { log() {}, warn() {}, error() {} };

class Node {
    constructor(text = '') { this.kids = []; this.own = text; this.style = {}; this.handlers = {}; this.parts = {}; }
    append(...kids) { this.kids.push(...kids); }
    replaceChildren(...kids) { this.kids = kids; }
    addEventListener(type, f) { this.handlers[type] = f; }
    click() { (this.handlers.click || this.onclick)?.({ target: this }); }
    querySelector(selector) { return (this.parts[selector] ||= new Node()); }
    get textContent() { return this.own + this.kids.map(k => k.textContent).join(''); }
    set textContent(value) { this.own = value; this.kids = []; }
    get innerText() { return this.textContent; }
    set innerText(value) { this.textContent = value; }
}

// 템플릿에 실제로 있는 id만 찾을 수 있게 한다
function openDashboard(responses) {
    const html = read('templates', 'news', 'dashboard.html') + read('templates', 'news', 'views', 'library.html');
    const byId = {}, asked = [], opened = [];
    for (const [, id] of html.matchAll(/\bid="([^"]+)"/g)) byId[id] = new Node();
    const window = { open: url => opened.push(url) };
    const context = {
        window, Node, console: quiet, URL,
        document: {
            getElementById: id => byId[id] || null, createElement: () => new Node(), createTextNode: text => new Node(text),
            addEventListener() {}, querySelector: () => null, querySelectorAll: () => [],
        },
        fetch: async url => {
            asked.push(url);
            const key = Object.keys(responses).find(k => url.includes(k));
            return { ok: true, json: async () => responses[key] || {} };
        },
    };
    vm.createContext(context);
    for (const name of ['dom.js', 'dashboard_ui.js', 'dashboard_data.js']) {
        vm.runInContext(read('static', 'news', 'js', 'modules', name), context);
        Object.assign(context, { Dom: window.Dom, DashboardUI: window.DashboardUI, DashboardData: window.DashboardData });
    }
    return { byId, asked, opened, data: window.DashboardData };
}

const RECENT = { recent_articles: [
    { id: 7, title: '한국은행 기준금리 동결', url: 'https://news.test/7', date: '2026-12-30' },
    { id: 8, title: '반도체 수출 증가', url: 'https://news.test/8', date: '2026-12-29' },
] };
const BRIDGE = {
    anchor: { title: '한국은행 기준금리 동결', date: '2026-12-30', category: '경제/금융', summary: '세 줄 요약' },
    slot_a: { article: { title: '지난달 금리 인하', url: 'https://news.test/a' }, comment: '발단이 된 기사', matches: ['한국은행'] },
    slot_b: { article: { title: '시장은 동결을 예상', url: 'https://news.test/b' }, comment: '다른 시각', matches: [] },
};

test('Library의 Recent에서 기사를 누르면 상세 창이 열리고 요약과 Bridge가 나온다', async () => {
    const page = openDashboard({ '/stats/': RECENT, '/articles/7/bridge/': BRIDGE });
    page.data.region = 'KR';
    page.data.loadRecentNews();
    await tick();
    const items = page.byId['recent-news-list'].kids;
    assert.equal(items.length, 2);

    items[0].click();
    await tick();
    assert.equal(page.byId['article-modal'].style.display, 'flex');
    assert.equal(page.byId['modal-title'].textContent, '한국은행 기준금리 동결');
    assert.equal(page.byId['modal-summary'].textContent, '세 줄 요약');
    for (const [slot, title] of [['bridge-slot-a', '지난달 금리 인하'], ['bridge-slot-b', '시장은 동결을 예상']]) {
        assert.equal(page.byId[slot].style.display, 'block');
        assert.equal(page.byId[slot].querySelector('.bridge-title').textContent, title);
    }
    assert.deepEqual(page.opened, []);   // 원문으로 바로 나가지 않는다
});

test('상세 창의 원문 버튼과 Bridge 카드는 언론사 원문을 연다', async () => {
    const page = openDashboard({ '/stats/': RECENT, '/articles/7/bridge/': BRIDGE });
    page.data.loadRecentNews();
    await tick();
    page.byId['recent-news-list'].kids[0].click();
    await tick();
    page.byId['btn-open-original'].click();
    page.byId['bridge-slot-a'].click();
    page.byId['bridge-slot-b'].click();
    assert.deepEqual(page.opened, ['https://news.test/7', 'https://news.test/a', 'https://news.test/b']);
});

test('Bridge GPT는 기사를 누르기 전에는 부르지 않는다', async () => {
    const page = openDashboard({ '/stats/': RECENT });
    page.data.loadRecentNews();
    await tick();
    assert.deepEqual(page.asked.filter(url => url.includes('/bridge/')), []);
});

test('발행일을 모르는 기사는 날짜 옆에 수집일이라고 밝힌다', async () => {
    const open = async (anchor, region) => {
        const page = openDashboard({ '/stats/': RECENT, '/articles/7/bridge/': { anchor } });
        page.data.region = region;
        page.data.loadRecentNews();
        await tick();
        page.byId['recent-news-list'].kids[0].click();
        await tick();
        return page.byId['modal-date'].textContent;
    };
    const base = { title: '제목', category: '경제/금융', summary: '요약', date: '2026-12-30' };
    assert.equal(await open({ ...base, date_source: 'published' }, 'KR'), '2026-12-30');
    assert.equal(await open({ ...base, date_source: 'collected' }, 'KR'), '2026-12-30 · 수집일');
    assert.equal(await open({ ...base, date_source: 'collected' }, 'AU'), '2026-12-30 · collected');
    assert.equal(await open(base, 'KR'), '2026-12-30');
});
