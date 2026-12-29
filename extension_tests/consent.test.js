// 읽기 기록 수집은 동의한 뒤에만 한다. 실행: node --test extension_tests/*.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = path.join(__dirname, '..', 'extension_src');
const read = name => fs.readFileSync(path.join(SRC, name), 'utf8');
const tick = () => new Promise(r => setTimeout(r, 5));
const quiet = { log() {}, warn() {}, error() {} };

function fakeStorage(data) {
    const listeners = [];
    return {
        data,
        onChanged: { addListener: f => listeners.push(f) },
        local: {
            get(keys, cb) {
                const out = {};
                for (const k of [].concat(keys)) if (k in data) out[k] = data[k];
                return cb ? cb(out) : Promise.resolve(out);
            },
            set(values, cb) {
                const changes = {};
                for (const k of Object.keys(values)) changes[k] = { oldValue: data[k], newValue: values[k] };
                Object.assign(data, values);
                listeners.forEach(f => f(changes, 'local'));
                if (cb) cb();
            },
            remove(keys, cb) {
                const changes = {};
                for (const k of [].concat(keys)) { if (k in data) changes[k] = { oldValue: data[k] }; delete data[k]; }
                listeners.forEach(f => f(changes, 'local'));
                if (cb) cb();
            },
        },
    };
}

// --- 뉴스 페이지에 들어가는 스크립트 ---------------------------------------
function openArticle(data) {
    const storage = fakeStorage(data), sent = [], handlers = {};
    let now = 1000;
    const on = (type, f) => (handlers[type] ||= []).push(f);
    const window = { location: { href: 'https://www.mk.co.kr/news/economy/1?utm=x' }, addEventListener: on, scrollY: 0, innerHeight: 1 };
    const document = {
        hidden: false, visibilityState: 'visible', title: '한국은행 기준금리 동결', body: { scrollHeight: 100 },
        addEventListener: on, querySelector: () => null,
    };
    vm.runInNewContext(read('content_script.js'), {
        window, document, console: quiet, Math, Date: { now: () => now },
        chrome: { storage, runtime: { onMessage: { addListener() {} } } },
        fetch: (url, options) => { sent.push(JSON.parse(options.body)); return Promise.resolve({ ok: true }); },
    });
    return { storage, sent, leaveAfter(seconds) { now += seconds * 1000; handlers.pagehide.forEach(f => f()); } };
}

test('동의한 적이 없으면 읽기 기록을 보내지 않는다', () => {
    const page = openArticle({ api_token: 't' });
    page.leaveAfter(30);
    assert.deepEqual(page.sent, []);
});

test('예전 버전에서 켜져 있던 값은 동의로 보지 않는다', () => {
    const page = openArticle({ api_token: 't', enableTracking: true });
    page.leaveAfter(30);
    assert.deepEqual(page.sent, []);
});

test('동의하면 읽기 기록을 보낸다', () => {
    const page = openArticle({ api_token: 't', trackingConsent: true });
    page.leaveAfter(30);
    assert.equal(page.sent.length, 1);
    assert.equal(page.sent[0].article_url, 'https://www.mk.co.kr/news/economy/1');
    assert.equal(page.sent[0].dwell_time, 30);
});

test('데모 모드에서는 동의 값이 있어도 보내지 않는다', () => {
    const page = openArticle({ api_token: 't', trackingConsent: true, isDemo: true });
    page.leaveAfter(30);
    assert.deepEqual(page.sent, []);
});

test('기사를 읽는 중에 끄거나 로그아웃하면 보내지 않는다', () => {
    const off = openArticle({ api_token: 't', trackingConsent: true });
    off.storage.local.set({ trackingConsent: false });
    off.leaveAfter(30);
    const out = openArticle({ api_token: 't', trackingConsent: true });
    out.storage.local.remove(['api_token', 'trackingConsent']);
    out.leaveAfter(30);
    assert.deepEqual([...off.sent, ...out.sent], []);
});

// --- 뉴스 사이트를 열 때 스크립트를 넣는 배경 작업 --------------------------
async function visitNewsSite(data) {
    const injected = [];
    let updated;
    vm.runInNewContext(read('background.js'), {
        console: quiet, importScripts() {}, fetch() {},
        chrome: {
            storage: fakeStorage(data),
            runtime: { onMessage: { addListener() {} } },
            tabs: { onUpdated: { addListener: f => { updated = f; } }, sendMessage: () => Promise.reject(new Error('no script')) },
            scripting: { executeScript: o => { injected.push(...o.files); return Promise.resolve(); } },
        },
    });
    updated(1, { status: 'complete' }, { url: 'https://www.mk.co.kr/news/economy/1' });
    await tick();
    return injected;
}

test('동의하기 전에는 뉴스 페이지에 측정 스크립트를 넣지 않는다', async () => {
    assert.deepEqual(await visitNewsSite({ api_token: 't' }), []);
    assert.deepEqual(await visitNewsSite({ api_token: 't', enableTracking: true }), []);
    assert.deepEqual(await visitNewsSite({ trackingConsent: true }), []);
    assert.deepEqual(await visitNewsSite({ api_token: 't', trackingConsent: true, isDemo: true }), []);
    assert.deepEqual(await visitNewsSite({ api_token: 't', trackingConsent: true }), ['config.js', 'content_script.js']);
});

// --- 팝업 --------------------------------------------------------------------
async function openPopup(data, responses = {}) {
    const html = read('popup.html'), elements = {}, storage = fakeStorage(data);
    for (const [tag, id] of [...html.matchAll(/<[^>]*\bid="([^"]+)"[^>]*>/g)].map(m => [m[0], m[1]])) {
        const classes = new Set((tag.match(/class="([^"]*)"/)?.[1] || '').split(/\s+/)), handlers = {};
        elements[id] = {
            textContent: '', value: 'KR', checked: false, disabled: false, handlers,
            classList: { add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c), toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) },
            addEventListener: (type, f) => { handlers[type] = f; },
            replaceChildren(...kids) { this.textContent = kids.map(k => k.textContent).join('\n'); },
            click() { return handlers.click?.({ preventDefault() {}, target: this }); },
        };
    }
    let ready;
    vm.runInNewContext(read('popup.js'), {
        console: quiet, setTimeout() {}, alert() {}, window: { close() {} }, TextDecoder,
        document: { addEventListener: (_, f) => { ready = f; }, getElementById: id => elements[id] || null, createElement: () => ({ textContent: '' }) },
        chrome: { storage, runtime: {}, identity: { getAuthToken: (_, cb) => cb('google-token') }, tabs: { create() {} } },
        fetch: async url => ({ ok: true, json: async () => (url.includes('/auth/demo/') ? { token: 'demo', username: 'demo_guest' } : { token: 'mine' }) }),
    });
    ready();
    await tick();
    const shown = id => Boolean(elements[id]) && !elements[id].classList.contains('hidden');
    return { el: elements, data, shown, toggle(on) { elements['toggle-tracking'].checked = on; elements['toggle-tracking'].handlers.change({ target: elements['toggle-tracking'] }); } };
}

test('로그인한 사용자가 아직 고르지 않았으면 동의 화면이 먼저 나온다', async () => {
    const p = await openPopup({ api_token: 't', enableTracking: true });
    assert.equal(p.shown('consent-section'), true);
    assert.equal(p.shown('main-section'), false);
    assert.equal('trackingConsent' in p.data, false);
});

test('동의하면 켜지고, 거절하면 꺼진 채로 서비스를 쓸 수 있다', async () => {
    const yes = await openPopup({ api_token: 't' });
    yes.el['btn-consent-yes'].click();
    assert.equal(yes.data.trackingConsent, true);
    assert.equal(yes.el['toggle-tracking'].checked, true);
    const no = await openPopup({ api_token: 't' });
    no.el['btn-consent-no'].click();
    assert.equal(no.data.trackingConsent, false);
    assert.equal(no.el['toggle-tracking'].checked, false);
    for (const p of [yes, no]) assert.deepEqual([p.shown('main-section'), p.shown('consent-section')], [true, false]);
});

test('예전 버전에서 직접 꺼 둔 사용자에게는 다시 묻지 않고 꺼 둔다', async () => {
    const p = await openPopup({ api_token: 't', enableTracking: false });
    assert.equal(p.shown('main-section'), true);
    assert.equal(p.shown('consent-section'), false);
    assert.equal(p.el['toggle-tracking'].checked, false);
});

test('스위치를 켜면 바로 켜지지 않고 동의 화면이 나온다. 끄는 것은 바로 된다', async () => {
    const p = await openPopup({ api_token: 't', trackingConsent: false });
    p.toggle(true);
    assert.equal(p.data.trackingConsent, false);
    assert.equal(p.shown('consent-section'), true);
    p.el['btn-consent-yes'].click();
    assert.equal(p.data.trackingConsent, true);
    p.toggle(false);
    assert.equal(p.data.trackingConsent, false);
    assert.equal(p.shown('consent-section'), false);
});

test('로그아웃하면 동의도 지워져 다음 사용자에게 다시 묻는다', async () => {
    const p = await openPopup({ api_token: 't', trackingConsent: true });
    p.el['btn-logout'].click();
    assert.equal('trackingConsent' in p.data, false);
    p.el['btn-google-login'].click();
    await tick();
    assert.equal(p.data.api_token, 'mine');
    assert.equal(p.shown('consent-section'), true);
});

test('데모 모드에서는 동의를 묻지 않고 스위치도 숨긴다', async () => {
    const p = await openPopup({});
    await p.el['btn-demo-login'].click();
    await tick();
    assert.equal(p.data.isDemo, true);
    assert.deepEqual([p.shown('main-section'), p.shown('consent-section'), p.shown('tracking-settings')], [true, false, false]);
    p.el['btn-logout'].click();
    assert.equal('isDemo' in p.data, false);
});

test('동의 화면은 보내는 정보와 쓰임을 한국어와 영어로 알린다', async () => {
    const kr = await openPopup({ api_token: 't' });
    const au = await openPopup({ api_token: 't', region: 'AU' });
    const text = p => ['consent-title', 'consent-intro', 'consent-items', 'consent-use'].map(id => p.el[id].textContent).join('\n');
    for (const word of ['주소', '제목', '머문 시간', '스크롤', '클릭', '추천', 'OpenAI']) assert.ok(text(kr).includes(word), word);
    for (const word of ['address', 'title', 'time', 'scroll', 'click', 'recommend', 'OpenAI']) assert.ok(text(au).toLowerCase().includes(word.toLowerCase()), word);
});
