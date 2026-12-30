// graph.js — 지식 그래프 (2026-12-15 개편)
// 노드: 내가 읽은 기사(주황) · 개체(인물/기관/장소, 모양으로 구분) · 공용 RSS 배경 기사(회색 작은 점)
// 가독성: 마우스를 올리거나 누른 노드의 이웃만 진하게, 나머지는 흐리게. 라벨은 큰 개체와 확대했을 때만.
document.addEventListener('DOMContentLoaded', () => {
    const elem = document.getElementById('graph-container');
    const emptyMsg = document.getElementById('empty-message');
    const counts = document.getElementById('graph-counts');
    const toggleBg = document.getElementById('toggle-background');
    const periodButtons = document.querySelectorAll('#period-filter button');

    const COLORS = {
        // 종이 테마: 내 기사는 빨강, 공용 기사는 흐린 회갈색, 개체는 먹색(종류는 모양으로 구분)
        mine: [165, 42, 42], bg: [150, 143, 128],
        PERSON: [26, 26, 26], ORG: [26, 26, 26], GPE: [26, 26, 26],
    };
    const INK = [26, 26, 26], PAPER = [244, 241, 234];
    const DIM = 0.12;               // 초점 밖 노드·선의 투명도 배율
    const ALWAYS_LABEL = 12;        // 항상 이름을 보여 줄 큰 개체 수

    const state = { days: '', background: true, data: null, focus: null, hover: null, neighbors: new Set(), labelled: new Set() };

    const rgba = (rgb, a) => `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${a})`;
    const truncate = (text, n) => (text && text.length > n ? text.slice(0, n - 1) + '…' : text || '');
    const endId = end => (typeof end === 'object' ? end.id : end);

    // ---------------------------------------------------------------
    // 그리기
    // ---------------------------------------------------------------
    function radius(node) {
        if (node.kind === 'entity') return 5 + 3 * Math.sqrt(node.count);
        return node.mine ? 5 : 2.4;
    }

    function inFocus(node) {
        const center = state.hover || state.focus;
        return !center || node === center || state.neighbors.has(node.id);
    }

    function nodeAlpha(node) {
        const base = node.kind === 'article' && !node.mine ? 0.55 : 0.65 + 0.35 * (node.recency ?? 1);   // 밝은 바탕에서는 오래된 것도 덜 흐리게
        return inFocus(node) ? Math.max(base, 0.35) : base * DIM;
    }

    function drawShape(node, ctx, r) {
        ctx.beginPath();
        if (node.kind === 'entity' && node.etype === 'ORG') {
            const s = r * 1.7, c = r * 0.35;
            ctx.roundRect ? ctx.roundRect(node.x - s / 2, node.y - s / 2, s, s, c) : ctx.rect(node.x - s / 2, node.y - s / 2, s, s);
        } else if (node.kind === 'entity' && node.etype === 'GPE') {
            ctx.moveTo(node.x, node.y - r * 1.2); ctx.lineTo(node.x + r * 1.2, node.y);
            ctx.lineTo(node.x, node.y + r * 1.2); ctx.lineTo(node.x - r * 1.2, node.y); ctx.closePath();
        } else {
            ctx.arc(node.x, node.y, r, 0, 2 * Math.PI);
        }
    }

    function drawLabel(node, ctx, scale, text, color, bold) {
        const size = Math.max(13, Math.min(16, (node.kind === 'entity' ? 12 + node.count : 13))) / scale;
        ctx.font = `${bold ? '700 ' : ''}${size}px 'Noto Serif KR', 'AppleMyungjo', Georgia, serif`;
        const w = ctx.measureText(text).width;
        const y = node.y + radius(node) * (node.kind === 'entity' ? 1.25 : 1) + size * 0.95;
        ctx.fillStyle = rgba(PAPER, 0.82);
        ctx.fillRect(node.x - w / 2 - 3 / scale, y - size * 0.62, w + 6 / scale, size * 1.24);
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillStyle = color;
        ctx.fillText(text, node.x, y);
    }

    function paintNode(node, ctx, scale) {
        const r = radius(node);
        const a = nodeAlpha(node);
        const rgb = node.kind === 'entity' ? COLORS[node.etype] || COLORS.ORG : (node.mine ? COLORS.mine : COLORS.bg);
        const center = state.hover || state.focus;

        drawShape(node, ctx, r);
        ctx.fillStyle = rgba(rgb, a);
        ctx.fill();
        if (node === center) {
            ctx.lineWidth = 2.5 / scale; ctx.strokeStyle = rgba(node.kind === 'entity' ? COLORS.mine : INK, 1); ctx.stroke();
        } else if (node.kind === 'entity') {
            ctx.lineWidth = 1 / scale; ctx.strokeStyle = rgba(PAPER, 0.9); ctx.stroke();
        }

        // 라벨: 큰 개체는 항상, 나머지는 확대하거나 초점 안에 있을 때만
        if (node.kind === 'entity') {
            if (state.labelled.has(node.id) || scale > 1.4 || (center && inFocus(node))) {
                drawLabel(node, ctx, scale, node.name, rgba(rgb, inFocus(node) ? 1 : 0.35), true);
            }
        } else if (node.mine) {
            if (node === center || (center && inFocus(node) && scale > 0.9) || scale > 2.4) {
                drawLabel(node, ctx, scale, truncate(node.name, 26), rgba(INK, inFocus(node) ? 0.95 : 0.3), false);
            }
        } else if (node === center) {
            drawLabel(node, ctx, scale, truncate(node.name, 26), 'rgb(111, 105, 93)', false);
        }
    }

    function paintLink(link, ctx, scale) {
        const center = state.hover || state.focus;
        const touches = center && (link.source === center || link.target === center);
        const faded = center && !touches;
        let rgb, alpha, width, dash = null;
        if (link.type === 'mention') { rgb = INK; alpha = 0.2; width = 1; }
        else if (link.type === 'semantic') { rgb = COLORS.mine; alpha = 0.55; width = 1.4; dash = [4, 3]; }
        else { rgb = COLORS.bg; alpha = 0.3; width = 0.8; }
        if (touches) alpha = Math.min(0.9, alpha * 3.5);
        if (faded) alpha *= DIM;

        ctx.beginPath();
        ctx.moveTo(link.source.x, link.source.y);
        ctx.lineTo(link.target.x, link.target.y);
        ctx.strokeStyle = rgba(rgb, alpha);
        ctx.lineWidth = width / scale;
        if (dash) ctx.setLineDash(dash.map(v => v / scale));
        ctx.stroke();
        if (dash) ctx.setLineDash([]);
    }

    // ---------------------------------------------------------------
    // 그래프 초기화
    // ---------------------------------------------------------------
    const Graph = ForceGraph()(elem)
        .backgroundColor('rgba(0,0,0,0)')
        .width(window.innerWidth)
        .height(window.innerHeight)
        .nodeId('id')
        .nodeLabel('')
        .nodeRelSize(1)
        .nodeVal(node => radius(node) ** 2)
        .nodeCanvasObject(paintNode)
        .nodePointerAreaPaint((node, color, ctx) => {
            ctx.fillStyle = color;
            ctx.beginPath(); ctx.arc(node.x, node.y, Math.max(radius(node), 4) + 2, 0, 2 * Math.PI); ctx.fill();
        })
        .linkCanvasObject(paintLink)
        .linkCanvasObjectMode(() => 'replace')
        .autoPauseRedraw(false)
        // 배치를 먼저 계산해 두고(화면에 그리기 전) 조금만 더 움직인다. 처음부터 자리 잡은 지도가 보인다
        .warmupTicks(300)
        .cooldownTicks(80)
        // 배치가 끝난 뒤 한 번만 화면에 맞춘다 (일찍 맞추면 노드가 퍼지기 전이라 너무 확대된다)
        .onEngineStop(() => {
            if (state.needFit) { state.needFit = false; fit(); }
        })
        .onNodeHover(node => {
            elem.style.cursor = node ? 'pointer' : null;
            state.hover = node || null;
            updateNeighbors();
        })
        .onNodeClick(node => select(node))
        .onBackgroundClick(() => select(null))
        .d3Force('link', d3.forceLink().id(d => d.id)
            .distance(l => (l.type === 'background' ? 26 : l.type === 'semantic' ? 90 : 70))
            .strength(l => (l.type === 'background' ? 0.6 : l.type === 'semantic' ? 0.3 : 0.5)))
        .d3Force('charge', d3.forceManyBody().strength(n => (n.kind === 'entity' ? -260 : n.mine ? -70 : -10)))
        .d3Force('collide', d3.forceCollide(n => radius(n) + (n.kind === 'entity' ? 10 : 2)))
        // force-graph 좌표의 (0, 0)이 화면 가운데다 (예전 코드는 창 크기의 절반으로 옮겨 그래프가 오른쪽 아래로 치우쳤다)
        .d3Force('center', d3.forceCenter(0, 0))
        // 연결이 없는 기사가 화면 끝으로 밀려나지 않게 가운데로 약하게 당긴다
        .d3Force('x', d3.forceX(0).strength(0.08))
        .d3Force('y', d3.forceY(0).strength(0.08));

    // 대시보드가 이 iframe 위에 얹는 것: 위쪽 제목, 오른쪽 패널(넓은 화면), 아래쪽 조작 막대.
    // 그래프를 가려지지 않는 영역에 맞추고, 1.5배보다 크게 확대하지 않는다 (기사가 적으면 노드·라벨이 지나치게 커진다)
    const MAX_FIT_ZOOM = 1.5;
    const PAD = 40;
    function overlays(W) {
        if (W <= 640) return { top: 70, bottom: 170, left: 0, right: 0 };   // graph.css 좁은 화면: 제목 위, 조작 막대 아래
        return { top: 80, bottom: 110, left: 0, right: 0 };
    }
    function fit(ms = 600) {
        const box = Graph.getGraphBbox();
        if (!box) return;
        const W = window.innerWidth, H = window.innerHeight;
        const inset = overlays(W);
        const availW = Math.max(200, W - inset.left - inset.right - 2 * PAD);
        const availH = Math.max(200, H - inset.top - inset.bottom - 2 * PAD);
        const spanX = Math.max(1, box.x[1] - box.x[0]), spanY = Math.max(1, box.y[1] - box.y[0]);
        const k = Math.min(MAX_FIT_ZOOM, availW / spanX, availH / spanY);
        const screenX = (inset.left + W - inset.right) / 2, screenY = (inset.top + H - inset.bottom) / 2;
        Graph.zoom(k, ms);
        Graph.centerAt((box.x[0] + box.x[1]) / 2 - (screenX - W / 2) / k,
                       (box.y[0] + box.y[1]) / 2 - (screenY - H / 2) / k, ms);
    }

    function updateNeighbors() {
        state.neighbors = new Set();
        const center = state.hover || state.focus;
        if (!center || !state.data) return;
        state.data.links.forEach(l => {
            const s = endId(l.source), t = endId(l.target);
            if (s === center.id) state.neighbors.add(t);
            if (t === center.id) state.neighbors.add(s);
        });
    }

    // ---------------------------------------------------------------
    // 데이터
    // ---------------------------------------------------------------
    function load() {
        const params = new URLSearchParams();
        if (state.days) params.set('days', state.days);
        if (!state.background) params.set('background', '0');
        state.hover = null;          // 예전 데이터의 노드를 계속 가리키지 않게
        select(null);
        fetch(`/api/news/graph/data/?${params}`, { credentials: 'same-origin' })
            .then(res => res.json())
            .then(data => {
                const mineCount = data.meta ? data.meta.mine : data.nodes.length;
                emptyMsg.style.display = mineCount === 0 ? 'block' : 'none';
                emptyMsg.querySelector('h2').textContent = state.days ? '이 기간에 읽은 기사가 없어요' : '아직 비어 있어요 🪐';
                emptyMsg.querySelector('p').textContent = state.days
                    ? '기간을 늘리거나 "전체"를 눌러 보세요.' : '기사를 요약해 저장하면 여기에 지도가 그려집니다.';
                // 그리는 순서: 배경 → 내 기사 → 개체 (개체가 맨 위)
                const rank = n => (n.kind === 'entity' ? 2 : n.mine ? 1 : 0);
                data.nodes.sort((a, b) => rank(a) - rank(b));
                state.labelled = new Set(data.nodes.filter(n => n.kind === 'entity')
                    .sort((a, b) => b.count - a.count).slice(0, ALWAYS_LABEL).map(n => n.id));
                state.data = data;
                if (data.meta) {
                    counts.textContent = `내 기사 ${data.meta.mine} · 개체 ${data.meta.entities} · 공용 ${data.meta.background}`;
                }
                state.needFit = true;
                Graph.graphData(data);
                setTimeout(() => fit(0), 50);   // 미리 계산한 배치에 바로 맞춤 (움직임이 끝나면 한 번 더)
            })
            .catch(err => console.error(err));
    }

    periodButtons.forEach(btn => btn.addEventListener('click', () => {
        periodButtons.forEach(b => b.classList.toggle('active', b === btn));
        state.days = btn.dataset.days;
        load();
    }));
    toggleBg.addEventListener('change', () => { state.background = toggleBg.checked; load(); });

    // ---------------------------------------------------------------
    // 상세 카드
    // ---------------------------------------------------------------
    const card = {
        root: document.getElementById('detail-card'),
        kicker: document.getElementById('detail-kicker'),
        title: document.getElementById('detail-title'),
        meta: document.getElementById('detail-meta'),
        chips: document.getElementById('detail-chips'),
        summary: document.getElementById('detail-summary'),
        list: document.getElementById('detail-list'),
        link: document.getElementById('detail-link'),
    };
    card.root.querySelector('.detail-close').addEventListener('click', () => select(null));
    document.addEventListener('keydown', e => { if (e.key === 'Escape') select(null); });

    const ETYPE_NAMES = { PERSON: '인물', ORG: '기관·기업', GPE: '장소' };

    function nodeById(id) { return state.data && state.data.nodes.find(n => n.id === id); }

    function neighborsOf(node, filter) {
        return state.data.links
            .filter(l => endId(l.source) === node.id || endId(l.target) === node.id)
            .map(l => nodeById(endId(l.source) === node.id ? endId(l.target) : endId(l.source)))
            .filter(n => n && filter(n));
    }

    function listItem(node) {
        const li = document.createElement('li');
        if (!node.mine) li.className = 'item-bg';
        const date = document.createElement('span');
        date.className = 'item-date';
        date.textContent = (node.mine ? node.read_at : node.date) || '';
        const title = document.createElement('span');
        title.className = 'item-title';
        title.textContent = (node.mine ? '' : '[공용] ') + node.name;
        li.append(date, title);
        li.addEventListener('click', () => select(node));
        return li;
    }

    function select(node) {
        state.focus = node || null;
        updateNeighbors();
        if (!node) { card.root.hidden = true; return; }

        card.chips.replaceChildren();
        card.list.replaceChildren();
        card.summary.textContent = '';
        card.link.hidden = true;

        if (node.kind === 'entity') {
            card.kicker.textContent = ETYPE_NAMES[node.etype] || '개체';
            card.title.textContent = node.name;
            card.meta.textContent = `내가 읽은 기사 ${node.count}개에 나옴`;
            neighborsOf(node, n => n.kind === 'article')
                .sort((a, b) => (b.read_at || '').localeCompare(a.read_at || ''))
                .forEach(n => card.list.append(listItem(n)));
        } else {
            card.kicker.textContent = node.mine ? '내가 읽은 기사' : '공용 기사 (RSS)';
            card.title.textContent = node.name;
            const meta = [node.date, node.category, node.atype].filter(Boolean);
            if (node.mine && node.read_at) meta.push(`읽은 날 ${node.read_at}`);
            card.meta.textContent = meta.join(' · ');
            (node.entities || []).forEach(name => {
                const chip = document.createElement('span');
                chip.textContent = name;
                const entity = state.data.nodes.find(n => n.kind === 'entity' && n.name === name);
                if (entity) chip.addEventListener('click', () => select(entity));
                card.chips.append(chip);
            });
            card.summary.textContent = node.summary || '';
            // 이웃: 내 기사면 가까운 공용 기사, 공용 기사면 그것과 가까운 내 기사
            neighborsOf(node, n => n.kind === 'article').forEach(n => card.list.append(listItem(n)));
            if (node.url) { card.link.href = node.url; card.link.hidden = false; }
        }
        card.root.hidden = false;
        // 왼쪽 상세 카드와 오른쪽 패널 사이의 빈 곳 가운데에 선택한 노드를 둔다
        if (node.x !== undefined) {
            const W = window.innerWidth, inset = overlays(W);
            const cardRight = card.root.getBoundingClientRect().right;
            const target = W > 640 ? (cardRight + W - inset.right) / 2 : W / 2;
            Graph.centerAt(node.x - (target - W / 2) / Graph.zoom(), node.y, 600);
        }
    }

    // ---------------------------------------------------------------
    // 창 크기
    // ---------------------------------------------------------------
    window.addEventListener('resize', () => {
        Graph.width(window.innerWidth).height(window.innerHeight);
        setTimeout(() => fit(500), 100);
    });

    load();
});
