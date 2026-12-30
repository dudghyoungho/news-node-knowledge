// 3줄 요약: 화면 모양을 바꿔도 저장되는 글은 서버가 보낸 그대로여야 한다. 실행: node --test extension_tests/*.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const read = name => fs.readFileSync(path.join(__dirname, '..', 'extension_src', name), 'utf8');
const quiet = { log() {}, warn() {}, error() {} };
const SUMMARY = '- 한국은행이 기준금리를 동결함\n- 환율 불안이 배경임\n\n- 시장은 내년 인하를 예상함';

async function openPopup(summarize) {
    const elements = {}, sent = [];
    const element = classes => ({
        own: '', kids: [], handlers: {}, disabled: false, value: 'KR', className: '',
        get textContent() { return this.own + this.kids.map(k => k.textContent).join(''); },
        set textContent(v) { this.own = v; this.kids = []; },
        replaceChildren(...kids) { this.own = ''; this.kids = kids; },
        classList: { add: c => classes.add(c), remove: c => classes.delete(c), contains: c => classes.has(c), toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) },
        addEventListener(type, f) { this.handlers[type] = f; },
        click() { return this.handlers.click({ preventDefault() {} }); },
        shown: () => !classes.has('hidden'),
    });
    for (const [tag, id] of read('popup.html').matchAll(/<[^>]*\bid="([^"]+)"[^>]*>/g)) {
        elements[id] = element(new Set((tag.match(/class="([^"]*)"/)?.[1] || '').split(/\s+/)));
    }
    let ready;
    vm.runInNewContext(read('popup.js'), {
        console: quiet, setTimeout() {}, alert() {}, window: { close() {} }, TextDecoder,
        document: { addEventListener: (_, f) => { ready = f; }, getElementById: id => elements[id] || null, createElement: () => element(new Set()) },
        chrome: {
            runtime: {}, identity: {},
            storage: { local: { get: (_, cb) => cb({ api_token: 't', trackingConsent: false }), set: (_, cb) => cb && cb(), remove: (_, cb) => cb && cb() } },
            tabs: { create() {}, query: async () => [{ url: 'https://www.mk.co.kr/news/1' }] },
        },
        fetch: async (url, options) => {
            if (url.includes('/summarize/')) return summarize();
            sent.push(JSON.parse(options.body));
            return { ok: true, json: async () => ({}) };
        },
    });
    ready();
    await elements['btn-summarize'].click();
    return { el: elements, sent };
}

const stream = chunks => () => ({
    ok: true, body: { getReader: () => ({ read: async () => (chunks.length ? { done: false, value: chunks.shift() } : { done: true }) }) },
});

test('요약은 한 줄씩 나누어 보여 주고, 저장은 받은 글 그대로 한다', async () => {
    const p = await openPopup(stream([new TextEncoder().encode(SUMMARY)]));
    assert.deepEqual(p.el['summary-box'].kids.map(k => k.textContent), ['한국은행이 기준금리를 동결함', '환율 불안이 배경임', '시장은 내년 인하를 예상함']);
    await p.el['btn-save'].click();
    assert.equal(p.sent[0].summary, SUMMARY);
});

test('한글이 전송 조각 사이에서 잘려도 깨지지 않는다', async () => {
    const bytes = new TextEncoder().encode(SUMMARY), chunks = [];
    for (let i = 0; i < bytes.length; i += 4) chunks.push(bytes.slice(i, i + 4));
    const p = await openPopup(stream(chunks));
    await p.el['btn-save'].click();
    assert.equal(p.sent[0].summary, SUMMARY);
});

test('요약에 실패하면 저장 버튼이 나오지 않는다', async () => {
    const p = await openPopup(() => ({ ok: false, status: 502, json: async () => ({ error: '요약하지 못했습니다.' }) }));
    assert.ok(p.el['summary-box'].textContent.includes('요약하지 못했습니다.'));
    assert.deepEqual([p.el['btn-save'].shown(), p.el['btn-summarize'].disabled], [false, false]);
});
