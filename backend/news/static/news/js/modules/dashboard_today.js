// dashboard_today.js - 오늘의 지면 (대시보드 첫 화면)
// 서버가 하루 한 장을 차려 놓고(/api/news/today/), 사용자가 세 칸(연결·한 줄·고르기)을 채운다.
// 기사 제목·요약·주소는 바깥에서 온 글이라 Dom 도우미로 글자로만 넣는다.
window.DashboardToday = {
    init: function(region) {
        const root = document.getElementById('tp');
        if (!root) return;
        const EN = region === 'AU';
        const $ = (sel, base) => (base || root).querySelector(sel);
        const note = $('#tp-note');
        let page = null;

        const say = (text) => { note.textContent = text || ''; note.hidden = !text; };
        const csrf = () => (document.querySelector('.sidebar input[name=csrfmiddlewaretoken]') || {}).value || '';

        const dayText = (iso) => {                       // 'YYYY-MM-DD' → '2월 10일' / 'Feb 10'
            const [y, m, d] = String(iso || '').split('-').map(Number);
            if (!y) return '';
            return EN ? new Date(y, m - 1, d).toLocaleDateString('en-AU', { month: 'short', day: 'numeric' }) : `${m}월 ${d}일`;
        };
        const readOn = (a) => (EN ? `Read ${dayText(a.date)}` : `${dayText(a.date)}에 읽음`);
        const host = (a) => { try { return new URL(a.url).hostname.replace(/^www\./, ''); } catch (e) { return ''; } };
        const meta = (a) => (a.mine ? readOn(a) : host(a));

        const photo = (box, a) => {
            const img = $('img', box), src = Dom.webUrl(a.thumbnail);
            box.classList.toggle('noimg', !src);
            img.onerror = () => box.classList.add('noimg');
            if (src) img.src = src; else img.removeAttribute('src');
        };
        const put = (scope, a) => {                      // 사진 + 제목 + 메타를 한 기사로 채운다
            scope.forEach((node) => {
                if (node.classList.contains('tp-ph')) photo(node, a);
                const ph = $('.tp-ph', node), h3 = node.matches('h3') ? node : $('h3', node), m = $('.tp-meta', node);
                if (ph) photo(ph, a);
                if (h3) h3.textContent = a.title;
                if (m) m.textContent = meta(a);
            });
        };

        const isDone = (p) => {
            const blocks = [p.link && p.link.choice, p.remind && p.remind.line, p.pick && p.pick.choice];
            const exists = [p.link, p.remind, p.pick];
            return exists.some(Boolean) && exists.every((b, i) => !b || Boolean(blocks[i]));
        };

        const week = (days) => {
            const names = EN ? ['M', 'T', 'W', 'T', 'F', 'S', 'S'] : ['월', '화', '수', '목', '금', '토', '일'];
            const bar = (cls, on) => Dom.el('i', cls + (on ? ' on' : ''));
            $('#tp-week').replaceChildren(...days.map((d, i) => {
                const made = d.link || d.line || d.pick;
                const mini = Dom.el('div', 'tp-mini', (made || d.today) ? [bar('b1', d.link), bar('b2', d.line), bar('b3', d.pick)] : []);
                return Dom.el('div', 'tp-day' + (d.today ? ' today' : (made ? ' made' : '')), [mini, names[i]]);
            }));
        };

        const render = () => {
            const p = page;
            const [y, m, d] = p.date.split('-').map(Number);
            $('#tp-date').textContent = new Date(y, m - 1, d).toLocaleDateString(EN ? 'en-AU' : 'ko-KR',
                { year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' });
            $('#tp-issue').textContent = EN ? `No. ${p.issue}` : `제 ${p.issue}호`;

            $('#tp-link').hidden = !p.link;
            if (p.link) {
                put(root.querySelectorAll('#tp-link .new'), p.link.new);
                put(root.querySelectorAll('#tp-link .mine'), p.link.mine);
            }
            $('#tp-remind').hidden = !p.remind;
            if (p.remind) {
                put([$('.tp-src')], p.remind.article);
                $('#tp-q').textContent = p.remind.question;
                $('#tp-q').hidden = !p.remind.question;
                $('#tp-q').classList.toggle('long', p.remind.question.length > 70);
                $('#tp-input').maxLength = p.remind.max;
                $('#tp-line').textContent = p.remind.line;
                $('#tp-line-by').textContent = EN ? `Me, ${dayText(p.date)}` : `${dayText(p.date)}의 나`;
            }
            $('#tp-pick').hidden = !p.pick;
            if (p.pick) {
                ['a', 'b'].forEach((k) => {
                    const card = $(`.tp-card[data-k="${k}"]`);
                    put([card], p.pick[k]);
                    card.classList.toggle('kept', p.pick.choice === k.toUpperCase());
                });
            }
            root.dataset.link = p.link ? p.link.choice.toLowerCase() : '';
            root.dataset.line = p.remind && p.remind.line ? 'y' : '';
            root.dataset.pick = p.pick ? p.pick.choice.toLowerCase() : '';
            root.classList.toggle('done', isDone(p));
            if (!p.link && !p.remind && !p.pick) {
                say(EN ? 'Save an article with the extension and your page will be made here.'
                       : '확장 프로그램으로 기사를 저장하면 오늘의 지면이 만들어집니다.');
            }
            week(p.week.map((d) => (d.today ? { ...d, link: Boolean(p.link && p.link.choice),
                line: Boolean(p.remind && p.remind.line), pick: Boolean(p.pick && p.pick.choice) } : d)));
        };

        // 칸 채우기. 데모 계정(persist=false)은 서버에 저장되지 않으므로 이 화면에만 반영한다.
        const fill = async (patch) => {
            say('');
            try {
                const res = await fetch('/api/news/today/', {
                    method: 'POST', credentials: 'same-origin',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
                    body: JSON.stringify({ region: region, ...patch }),
                });
                const data = await res.json().catch(() => ({}));
                if (!res.ok) throw new Error(data.error || data.detail || '');
                if (data.persist) {
                    page = data;
                } else {
                    if (patch.link !== undefined && page.link) page.link.choice = patch.link;
                    if (patch.line !== undefined && page.remind) page.remind.line = patch.line.trim();
                    if (patch.pick !== undefined && page.pick && !page.pick.choice) page.pick.choice = patch.pick;
                }
                render();
            } catch (e) {
                say(e.message || (EN ? 'Could not save. Please try again.' : '저장하지 못했습니다. 잠시 후 다시 시도해 주세요.'));
            }
        };

        // ---- 읽기 창 ----
        const sheet = $('#tp-sheet');
        const articleOf = (key) => ({
            new: page.link && page.link.new, mine: page.link && page.link.mine,
            remind: page.remind && page.remind.article, a: page.pick && page.pick.a, b: page.pick && page.pick.b,
        }[key]);
        const openReader = (a) => {
            if (!a) return;
            photo($('.tp-ph', sheet), a);
            $('#tp-r-title').textContent = a.title;
            $('#tp-r-src').textContent = meta(a);
            let lines = String(a.summary || '').split(/\n+/).map((s) => Dom.plainText(s).replace(/^[-•\d.\s]+/, '')).filter(Boolean);
            if (lines.length === 1) lines = lines[0].split(/(?<=[.!?。])\s+/).filter(Boolean);
            $('#tp-r-sum').replaceChildren(...lines.slice(0, 5).map((s) => Dom.el('li', '', s)));
            const url = Dom.webUrl(a.url);
            if (url) $('#tp-r-link').href = url; else $('#tp-r-link').removeAttribute('href');
            root.classList.add('reading');
            sheet.setAttribute('aria-hidden', 'false');
            $('#tp-x').focus();
        };
        const closeReader = () => { root.classList.remove('reading'); sheet.setAttribute('aria-hidden', 'true'); };

        // ---- 이벤트 ----
        root.addEventListener('click', (e) => {
            if (!page) return;
            const keep = e.target.closest('.tp-keep');
            if (keep) {
                if (!page.pick.choice) fill({ pick: keep.closest('.tp-card').dataset.k.toUpperCase() });
                return;
            }
            if (e.target.closest('.tp-btn-join')) return void fill({ link: 'YES' });
            if (e.target.closest('.tp-btn-skip')) return void fill({ link: 'NO' });
            if (e.target.closest('#tp-none')) { if (!page.pick.choice) fill({ pick: 'NONE' }); return; }
            if (e.target.closest('#tp-edit')) {
                $('#tp-input').value = page.remind.line;
                root.dataset.line = '';
                $('#tp-input').focus();
                return;
            }
            if (e.target.closest('#tp-x') || e.target.closest('#tp-scrim')) return void closeReader();
            const open = e.target.closest('.tp-open');
            if (open) openReader(articleOf(open.dataset.read));
        });
        root.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') closeReader();
            if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('.tp-open[tabindex]') && page) {
                e.preventDefault();
                openReader(articleOf(e.target.dataset.read));
            }
        });
        $('#tp-write').addEventListener('submit', (e) => {
            e.preventDefault();
            const text = $('#tp-input').value.trim();
            if (page && text) fill({ line: text });
        });

        fetch(`/api/news/today/?region=${encodeURIComponent(region)}`, { credentials: 'same-origin' })
            .then((res) => (res.ok ? res.json() : Promise.reject(new Error(String(res.status)))))
            .then((data) => { page = data; render(); })
            .catch(() => say(EN ? "Could not load today's page. Please reload in a moment."
                                : '오늘의 지면을 불러오지 못했습니다. 잠시 후 다시 열어 주세요.'));
    },
};
