// dom.js - 화면 요소를 안전하게 만드는 도우미
// 기사 제목·요약·주소는 바깥에서 온 글이다. HTML 문자열로 만들면 악성 기사의 코드가 실행된다.
// 그래서 요소는 el()로 만들고, 글은 textContent로만 넣고, 주소는 webUrl()을 거친다.
window.Dom = {
    // el('p', 'class 이름', '글' 또는 요소 또는 그 배열)
    el: function(tag, className, children) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        [].concat(children === undefined || children === null ? [] : children)
            .forEach(c => node.append(c instanceof Node ? c : document.createTextNode(String(c))));
        return node;
    },

    // http(s) 주소만 돌려준다. javascript: 같은 주소나 깨진 주소는 null
    webUrl: function(url) {
        try {
            const parsed = new URL(url);
            return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : null;
        } catch (e) {
            return null;
        }
    },

    openArticle: function(url) {
        const safe = this.webUrl(url);
        if (safe) window.open(safe, '_blank', 'noopener');
    },

    // 본문 추출이 덜 된 RSS 요약에는 <iframe>, <script> 같은 태그 글자가 섞여 있다. 태그를 빼고 읽을 글만 남긴다.
    // DOMParser가 만든 문서에서는 스크립트가 실행되지 않고 이미지도 불러오지 않는다. 결과는 글자로만 넣어야 한다.
    plainText: function(text) {
        const doc = new DOMParser().parseFromString(String(text || ''), 'text/html');
        doc.querySelectorAll('script, style, iframe, noscript').forEach(n => n.remove());
        return doc.body.textContent.replace(/\s+/g, ' ').trim();
    }
};
