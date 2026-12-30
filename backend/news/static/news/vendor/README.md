# 외부 라이브러리 (버전 고정, 직접 서빙)

2026-12-15까지 템플릿이 버전 없는 CDN 주소(`unpkg.com/d3`, `cdn.jsdelivr.net/npm/chart.js`, `cdn.tailwindcss.com`)를 불러왔다.
그러면 새 버전이 나올 때 화면이 예고 없이 바뀌거나, CDN에 문제가 생기면 그대로 영향을 받는다.
그날 CDN이 실제로 주던 버전을 받아 여기에 두고 whitenoise로 직접 서빙한다. 버전을 올릴 때는 파일을 바꾸고 템플릿의 파일명을 고친다.

| 파일 | 원본 | 라이선스 |
|---|---|---|
| `d3-7.9.2.min.js` | https://unpkg.com/d3@7.9.2/dist/d3.min.js | ISC |
| `force-graph-1.52.1.min.js` | https://unpkg.com/force-graph@1.52.1/dist/force-graph.min.js | MIT |
| `chart-4.6.3.umd.min.js` | https://cdn.jsdelivr.net/npm/chart.js@4.6.3/dist/chart.umd.min.js | MIT |
| `tailwind-play-3.4.17.js` | https://cdn.tailwindcss.com/3.4.17 | MIT |

`chart-4.6.3.umd.min.js`는 원본에서 마지막 줄 `//# sourceMappingURL=chart.umd.min.js.map` 하나만 지웠다.
운영 정적 파일 저장소(CompressedManifest)는 JS가 가리키는 파일이 없으면 collectstatic을 멈추고, 그러면 web이 뜨지 않는다(2026-12-15).
소스맵은 개발자 도구에서만 쓰므로 화면에는 영향이 없다. 파일을 새로 받을 때도 이 줄을 지운다(`ProductionCollectstaticTests`가 확인).
원본 sha256: `aa7281a46b2bee72d57d87f710ff7d4e085b6c44681b0eb79556dd2513c96ea8`

Tailwind Play CDN은 공식 문서상 개발용이다(브라우저에서 CSS를 만든다). 운영용으로는 standalone CLI로 CSS를 빌드하는 것이 맞다 (`docs` 리팩터링 계획 1-9절).

sha256:
    482a101829ffa052fc01e5e922febcd7813f9cff7d280ffabcb3746527eceeec  chart-4.6.3.umd.min.js
    912111098ea99503a6f4967361d2bbdc9dbf58cf9c678c8e27e5b02d1a07f0c1  d3-7.9.2.min.js
    dd7ed6871d5d715c1bf3d06281a652c9c77e613f445f31a48778e6ec07f46173  force-graph-1.52.1.min.js
    176e894661aa9cdc9a5cba6c720044cbbf7b8bd80d1c9a142a7c24b1b6c50d15  tailwind-play-3.4.17.js

## three.js 0.188.0 (`three-0.188.0/`, 공간 화면 전용)

| 파일 | 원본 | 라이선스 |
|---|---|---|
| `three.module.min.js` | https://cdn.jsdelivr.net/npm/three@0.188.0/build/three.module.min.js | MIT |
| `three.core.js` | https://cdn.jsdelivr.net/npm/three@0.188.0/build/three.core.min.js | MIT |

- 두 파일 모두 마지막 줄 `//# sourceMappingURL=…`만 지웠다(위와 같은 이유).
- `three.module.min.js`가 `./three.core.js`를 불러오므로 core 파일은 그 이름으로 두었다. 이름을 바꾸면 화면이 뜨지 않는다.
- 공간 화면(`/api/news/space/`)을 열 때만 받는다. 압축하면 둘이 합쳐 약 200KB.

원본 sha256(줄을 지우기 전):
    1d4bf918cd8d09f37662715827004fa131e6c32b8366904be726bfa5e60aa488  three.module.min.js
    4c673279324ad66fa90b465758a20ff7b5741dfd5a5dc0236cdd5e21481f179f  three.core.min.js
지금 파일 sha256:
    68d94bd18ff27b055d4c6cc9c8aead64785c19ef214910cb4f0a0274af5d9e9b  three.module.min.js
    dfd7f787b70959ade95cd5c40197e5a3506e01bfb0727ca60b7f206d1a286302  three.core.js
