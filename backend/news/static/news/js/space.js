// space.js - 활자 전광판 공간 (지식 그래프를 3D로 둘러보는 화면)
// 기사 사진은 3D 안에 넣지 않는다(다른 사이트 사진은 WebGL에 못 올리고, 서버에 사본을 두면 저작권 문제가 생긴다).
// 전광판에는 제목 활자만 그리고, 사진은 읽기 창에서 지금처럼 언론사 주소로 보여 준다.
// 서버는 그래프 데이터만 준다(/api/news/graph/data/). 그리는 일은 전부 브라우저가 한다. ?bench=1 이면 속도를 잰다.
const THREE = await import(document.body.dataset.three);
const EN = document.body.dataset.region === 'AU';

const $ = s => document.querySelector(s);
const q = new URLSearchParams(location.search);
const BENCH = q.get('bench') === '1';
const PAPER = '#F4F1EA', INK = '#1A1A1A', RED = '#A52A2A', DIM = '#ECE8DE';
const SERIF = '"Noto Serif KR","AppleMyungjo","Nanum Myeongjo",serif';
const SANS = '-apple-system,"Apple SD Gothic Neo","Pretendard","Noto Sans KR",sans-serif';
const t0 = performance.now();
const progress = p => { $('.bar i').style.width = Math.round(p * 100) + '%'; };

// ---------- 데이터와 자리 잡기 ----------
progress(.15);
const res = await fetch('/api/news/graph/data/', { credentials: 'same-origin' });
const data = res.ok ? await res.json() : { nodes: [], links: [] };
if (!data.nodes.some(n => n.kind === 'article')) {       // 로그인 전이거나 아직 기사가 없을 때
  $(res.ok ? '#note-empty' : '#note-login').hidden = false; $('.load').classList.add('off');
  throw new Error('space: nothing to draw');
}
progress(.3);
const nodes = data.nodes, byId = new Map(nodes.map(n => [n.id, n]));
const links = data.links.map(l => ({ a: byId.get(l.source), b: byId.get(l.target), type: l.type })).filter(l => l.a && l.b);

function layout() {           // 평면 위 힘 배치(한 번만 계산). 전광판끼리 겹치지 않게 최소 간격을 둔다
  let seed = 7; const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  nodes.forEach(n => { n.x = (rnd() - .5) * 90; n.z = (rnd() - .5) * 90; });
  const want = { mention: 17, background: 13, semantic: 22 }, MIN = 12;
  for (let it = 0; it < 320; it++) {
    const k = .9 * (1 - it / 320) + .1;
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j]; let dx = a.x - b.x, dz = a.z - b.z, d = Math.hypot(dx, dz) || .01;
      const min = a.kind === 'entity' && b.kind === 'entity' ? 30 : MIN; let f = 60 / (d * d); if (d < min) f += (min - d) * .6;
      f *= k / d; a.x += dx * f; a.z += dz * f; b.x -= dx * f; b.z -= dz * f;
    }
    for (const l of links) {
      let dx = l.b.x - l.a.x, dz = l.b.z - l.a.z, d = Math.hypot(dx, dz) || .01;
      const f = (d - want[l.type]) * .06 * k / d; l.a.x += dx * f; l.a.z += dz * f; l.b.x -= dx * f; l.b.z -= dz * f;
    }
    for (const n of nodes) { n.x *= 1 - .03 * k; n.z *= 1 - .03 * k; }
  }
  return Math.max(...nodes.map(n => Math.hypot(n.x, n.z)));
}
const RADIUS = layout();

// ---------- 활자 그리기 (캔버스 → 텍스처) ----------
progress(.55);

function wrap(ctx, text, maxW, maxLines) {
  const words = text.split(/\s+/), lines = []; let cur = '';
  const push = w => { if (!cur) cur = w; else if (ctx.measureText(cur + ' ' + w).width <= maxW) cur += ' ' + w; else { lines.push(cur); cur = w; } };
  for (let w of words) {
    while (ctx.measureText(w).width > maxW) {          // 한 낱말이 너무 길면 글자 단위로 끊는다
      let i = w.length; while (i > 1 && ctx.measureText(w.slice(0, i)).width > maxW) i--;
      push(w.slice(0, i)); w = w.slice(i);
    }
    push(w);
  }
  if (cur) lines.push(cur);
  if (lines.length > maxLines) { lines.length = maxLines; lines[maxLines - 1] = lines[maxLines - 1].replace(/.{2}$/, '') + '…'; }
  return lines;
}
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const dateText = s => { const m = /^(\d{4})-(\d\d)-(\d\d)/.exec(s || ''); return !m ? '' : EN ? `${MONTHS[m[2] - 1]} ${+m[3]}` : `${+m[2]}월 ${+m[3]}일`; };

function drawBoard(n, W) {    // 전광판 한 장: 굵은 윗줄, 날짜, 제목 활자. W는 가로 픽셀(가까우면 크게)
  const H = W * .625, c = document.createElement('canvas'); c.width = W; c.height = H;
  const x = c.getContext('2d'), u = W / 1024, ink = n.mine ? INK : '#8b8577';
  x.fillStyle = n.mine ? '#FBFAF6' : DIM; x.fillRect(0, 0, W, H);
  x.strokeStyle = ink; x.lineWidth = Math.max(2, 6 * u); x.strokeRect(x.lineWidth / 2, x.lineWidth / 2, W - x.lineWidth, H - x.lineWidth);
  x.fillStyle = ink; x.fillRect(56 * u, H - 58 * u, W - 112 * u, 3 * u);
  x.font = `600 ${34 * u}px ${SANS}`; x.textBaseline = 'top'; x.fillStyle = n.mine ? '#6f695d' : '#a39c8d';
  x.fillText(dateText(n.read_at || n.date), 58 * u, 56 * u);
  let size = 104, lines;
  do { x.font = `700 ${size * u}px ${SERIF}`; lines = wrap(x, n.name, W - 116 * u, 4); size -= 8; } while (lines.length * (size + 8) * 1.34 > 400 && size > 48);
  size += 8; x.fillStyle = ink; x.font = `700 ${size * u}px ${SERIF}`;
  const lh = size * 1.34 * u, top = 126 * u + (420 * u - lines.length * lh) / 2;
  lines.forEach((l, i) => x.fillText(l, 58 * u, top + i * lh));
  return c;
}
function drawWord(n) {        // 개체 이름: 공중에 뜬 큰 활자
  const c = document.createElement('canvas'), x = c.getContext('2d'); x.font = `900 150px ${SERIF}`;
  c.width = Math.ceil(x.measureText(n.name).width) + 40; c.height = 200;
  const y = c.getContext('2d'); y.font = `900 150px ${SERIF}`; y.textBaseline = 'middle'; y.fillStyle = INK; y.fillText(n.name, 20, 104);
  return c;
}
let texBytes = 0;
function texture(canvas) {
  const t = new THREE.CanvasTexture(canvas); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  t.userData.bytes = canvas.width * canvas.height * 4 * 4 / 3; texBytes += t.userData.bytes; return t;
}
const drop = t => { texBytes -= t.userData.bytes; t.dispose(); };

// ---------- 장면 ----------
const canvas = $('#gl');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
const scene = new THREE.Scene(); scene.background = new THREE.Color(PAPER); scene.fog = new THREE.Fog(PAPER, 70, 230);
const camera = new THREE.PerspectiveCamera(58, 1, .5, 400); camera.rotation.order = 'YXZ';

{ // 바닥: 종이 위의 점 무늬 (움직임이 느껴지게)
  const c = document.createElement('canvas'); c.width = c.height = 64; const x = c.getContext('2d');
  x.fillStyle = '#EBE6DB'; x.fillRect(0, 0, 64, 64); x.fillStyle = '#b9b2a2'; x.beginPath(); x.arc(32, 32, 2.2, 0, 7); x.fill();
  const t = texture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(140, 140);
  const g = new THREE.Mesh(new THREE.PlaneGeometry(700, 700), new THREE.MeshBasicMaterial({ map: t })); g.rotation.x = -Math.PI / 2; scene.add(g);
}
const BW = 7.2, BH = 4.5, BY = 4.6;            // 전광판 크기(사람 키 1.7 기준으로 훨씬 큼)와 중심 높이
const boardGeo = new THREE.PlaneGeometry(BW, BH), boards = [], words = [], seg = [], segRed = [];
for (const n of nodes) {
  if (n.kind === 'article') {
    const s = n.mine ? 1 : .72, m = new THREE.Mesh(boardGeo, new THREE.MeshBasicMaterial({ map: texture(drawBoard(n, 256)) }));
    m.scale.setScalar(s); m.rotation.order = 'YXZ'; m.position.set(n.x, BY * s + .4, n.z); m.userData = { n, hi: false, s }; n.mesh = m; boards.push(m); scene.add(m);
    seg.push(n.x, 0, n.z, n.x, m.position.y - BH * s / 2, n.z);                     // 기둥
  } else {
    const c = drawWord(n), h = 2.6 + Math.min(4, n.count) * .55, w = h * c.width / c.height;
    const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ map: texture(c), transparent: true, alphaTest: .35 }));
    m.position.set(n.x, 9.5 + (words.length % 3) * 3.4, n.z); m.userData = { n }; n.mesh = m; words.push(m); scene.add(m);
  }
}
for (const l of links) {                                                           // 연결선: 전광판 윗변 → 개체 이름 아래
  const p = l.a.mesh.position, r = l.b.mesh.position, top = v => v.userData.n.kind === 'article' ? BH * v.userData.s / 2 : -1.6;
  seg.push(p.x, p.y + top(l.a.mesh), p.z, r.x, r.y + top(l.b.mesh), r.z);
}
const lineOf = (arr, color, opacity) => { const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(arr, 3));
  const o = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color, transparent: opacity < 1, opacity })); scene.add(o); return o; };
lineOf(seg, INK, .32);
const frame = new THREE.Mesh(new THREE.PlaneGeometry(BW + .34, BH + .34), new THREE.MeshBasicMaterial({ color: RED }));
frame.visible = false; frame.rotation.order = 'YXZ'; scene.add(frame);                                           // 고른 전광판 뒤에 받치는 빨간 판(굵은 테)
progress(.9);

// ---------- 움직임 ----------
const cam = { x: 0, y: 46, z: RADIUS + 50, yaw: 0, pitch: -.6, v: 0, side: 0 };
let dirty = true, tween = null, selected = null, back = null;
const keys = new Set();
let shiftX = 0, shiftY = 0;
function apply() {                 // 읽기 창이 열리면 장면을 밀어, 고른 전광판이 창에 가려지지 않게 한다
  camera.position.set(cam.x, cam.y, cam.z); camera.rotation.y = cam.yaw; camera.rotation.x = cam.pitch;
  const reading = document.body.classList.contains('reading'), wide = innerWidth > 760;
  const wx = reading && wide ? 210 : 0, wy = reading && !wide ? innerHeight * .29 : 0;
  if (Math.abs(wx - shiftX) > .5) { shiftX += (wx - shiftX) * .18; dirty = true; } else shiftX = wx;
  if (Math.abs(wy - shiftY) > .5) { shiftY += (wy - shiftY) * .18; dirty = true; } else shiftY = wy;
  if (shiftX || shiftY) camera.setViewOffset(innerWidth, innerHeight, shiftX, shiftY, innerWidth, innerHeight); else camera.clearViewOffset();
}
function resize() { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.fov = innerWidth < innerHeight ? 72 : 58; camera.updateProjectionMatrix(); dirty = true; }
addEventListener('resize', resize); resize();

function flyTo(m) {            // 전광판 앞으로 다가가 마주 본다
  const p = m.position; let dx = cam.x - p.x, dz = cam.z - p.z, d = Math.hypot(dx, dz) || 1; dx /= d; dz /= d;
  const dist = (innerWidth < innerHeight ? 13 : 9.5) * m.userData.s, to = { x: p.x + dx * dist, z: p.z + dz * dist };
  let yaw = Math.atan2(to.x - p.x, to.z - p.z); while (yaw - cam.yaw > Math.PI) yaw -= 2 * Math.PI; while (yaw - cam.yaw < -Math.PI) yaw += 2 * Math.PI;
  if (!back) back = { x: cam.x, y: cam.y, z: cam.z, yaw: cam.yaw, pitch: cam.pitch };
  tween = { t: 0, from: { ...cam }, to: { ...to, y: p.y, yaw, pitch: 0 } };
}
function select(m) {
  selected = m; frame.visible = !!m; dirty = true; words.forEach(w => { w.visible = !m; });   // 읽는 동안에는 떠 있는 이름을 치운다
  if (!m) { document.body.classList.remove('reading'); $('.sheet').setAttribute('aria-hidden', 'true'); if (back) { tween = { t: 0, from: { ...cam }, to: back }; back = null; } return; }
  const n = m.userData.n; frame.scale.setScalar(m.userData.s); flyTo(m);
  $('#r-title').textContent = n.name; const when = dateText(n.read_at || n.date); $('#r-meta').textContent = !n.mine ? dateText(n.date) : EN ? `Read ${when}` : `${when}에 읽음`;
  const img = $('#r-img'); const src = Dom.webUrl(n.img); img.parentElement.hidden = !src; if (src) img.src = src;
  let sum = String(n.summary || '').split(/\n+/).map(t => Dom.plainText(t)).filter(Boolean);        // 줄마다 태그를 빼고 글자만
  if (sum.length === 1) sum = sum[0].split(/(?<=[.다음함됨])\s+(?=\S)/); sum = sum.slice(0, 3);
  $('#r-sum').replaceChildren(...sum.map(t => Object.assign(document.createElement('li'), { textContent: t }))); $('#r-sum').hidden = !sum.length;
  const a = $('#r-link'), href = Dom.webUrl(n.url); a.hidden = !href; if (href) a.href = href;
  document.body.classList.add('reading'); $('.sheet').setAttribute('aria-hidden', 'false');
}
$('#r-img').addEventListener('error', e => { e.target.parentElement.hidden = true; });
$('.sheet .x').addEventListener('click', () => select(null));
addEventListener('keydown', e => { if (e.key === 'Escape') select(null); keys.add(e.key.toLowerCase()); dirty = true; });
addEventListener('keyup', e => keys.delete(e.key.toLowerCase()));

// ---------- 조작 ----------
// 마우스: 끌면 둘러보고, 휠로 앞뒤로 간다.
// 터치(지도 앱과 같은 방식): 한 손가락으로 끌면 바닥을 잡고 끄는 것처럼 그 방향으로 움직이고(놓으면 미끄러지다 멈춤),
//                           두 손가락을 벌리거나 모으면 다가가거나 물러나고, 돌리면 방향이 돈다.
const LOOK = .0024, WHEEL = .006, MIN_Y = 5, MAX_Y = 80, GLIDE_MAX = 70, EDGE = RADIUS + 70;   // EDGE: 이보다 멀리는 못 나간다(길을 잃지 않게)
const ray = new THREE.Raycaster(), ptr = new THREE.Vector2(), touches = new Map(), glide = { x: 0, z: 0 };
let moved = 0, multi = false, pinch = null;
const forward = () => [-Math.sin(cam.yaw), -Math.cos(cam.yaw)], right = () => [Math.cos(cam.yaw), -Math.sin(cam.yaw)];
const tilt = () => Math.max(.25, Math.sin(Math.max(0, -cam.pitch)));           // 내려다보는 정도(수평에 가까우면 .25로 막는다)
const reach = () => Math.min(90, cam.y / tilt());                               // 눈에서 화면 가운데 바닥까지의 거리
const focus = () => { const f = forward(), d = Math.min(90, cam.y / Math.max(.25, Math.tan(Math.max(.05, -cam.pitch)))); return { x: cam.x + f[0] * d, z: cam.z + f[1] * d, d }; };
const pair = () => { const [p, q] = [...touches.values()]; return { dist: Math.hypot(p.x - q.x, p.y - q.y) || 1, angle: Math.atan2(q.y - p.y, q.x - p.x) }; };

function panBy(dx, dy, dt) {                     // 손가락이 움직인 만큼 바닥이 따라오게 눈을 반대로 옮긴다
  const k = 2 * reach() * Math.tan(camera.fov * Math.PI / 360) / innerHeight, f = forward(), r = right();
  const mx = -dx * k * r[0] + dy * k / tilt() * f[0], mz = -dx * k * r[1] + dy * k / tilt() * f[1];
  cam.x += mx; cam.z += mz;
  if (dt > 0) { glide.x = glide.x * .6 + mx / dt * .4; glide.z = glide.z * .6 + mz / dt * .4; const v = Math.hypot(glide.x, glide.z); if (v > GLIDE_MAX) { glide.x *= GLIDE_MAX / v; glide.z *= GLIDE_MAX / v; } }
}
function pinchBy(scale, turn) {                  // 화면 가운데 바닥 지점을 붙잡고 다가가거나(벌리기) 돈다(돌리기)
  const c = focus(), y = Math.max(MIN_Y, Math.min(MAX_Y, cam.y / scale)), d = c.d * y / cam.y;
  cam.y = y; cam.yaw += turn; const f = forward(); cam.x = c.x - f[0] * d; cam.z = c.z - f[1] * d;
}
canvas.addEventListener('pointerdown', e => {
  touches.set(e.pointerId, { x: e.clientX, y: e.clientY, t: e.timeStamp, touch: e.pointerType === 'touch' });
  if (touches.size === 1) { moved = 0; multi = false; } else { multi = true; pinch = touches.size === 2 ? pair() : null; }
  glide.x = glide.z = 0; cam.v = 0; canvas.classList.add('drag');
  try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* 이미 사라진 포인터 */ }
});
canvas.addEventListener('pointermove', e => {
  const p = touches.get(e.pointerId); if (!p) return;
  const dx = e.clientX - p.x, dy = e.clientY - p.y, dt = (e.timeStamp - p.t) / 1000; p.x = e.clientX; p.y = e.clientY; p.t = e.timeStamp;
  moved += Math.abs(dx) + Math.abs(dy); tween = null; dirty = true;
  if (touches.size === 2 && pinch) {
    const now = pair(); let turn = now.angle - pinch.angle; if (turn > Math.PI) turn -= 2 * Math.PI; if (turn < -Math.PI) turn += 2 * Math.PI;
    pinchBy(now.dist / pinch.dist, turn); pinch = now;
  } else if (touches.size === 1 && p.touch) panBy(dx, dy, dt);
  else if (touches.size === 1) { cam.yaw += dx * LOOK; cam.pitch = Math.max(-1.25, Math.min(.5, cam.pitch + dy * LOOK)); }
});
function release(e) {
  const p = touches.get(e.pointerId); if (!p) return;
  touches.delete(e.pointerId); pinch = null; if (!touches.size) canvas.classList.remove('drag');
  if (touches.size || e.type === 'pointercancel') { glide.x = glide.z = 0; return; }
  if (multi || moved >= (p.touch ? 10 : 6)) { if (multi || e.timeStamp - p.t > 80) glide.x = glide.z = 0; return; }   // 멈췄다 떼면 미끄러지지 않는다
  glide.x = glide.z = 0; ptr.set(e.clientX / innerWidth * 2 - 1, -(e.clientY / innerHeight) * 2 + 1); ray.setFromCamera(ptr, camera);
  const hit = ray.intersectObjects(boards)[0]; select(hit ? hit.object : null);
}
canvas.addEventListener('pointerup', release); canvas.addEventListener('pointercancel', release);
canvas.addEventListener('wheel', e => {
  e.preventDefault(); tween = null; dirty = true;
  if (e.ctrlKey) pinchBy(Math.exp(-e.deltaY * .01), 0);          // 트랙패드에서 두 손가락 벌리기
  else cam.v += -e.deltaY * WHEEL;
}, { passive: false });

// 가까운 전광판만 선명하게: 가까운 8장은 1024px, 나머지는 256px (메모리를 일정하게 유지)
let lodAt = 0;
function lod(now) {
  if (now - lodAt < 120) return; lodAt = now;
  const near = boards.map(m => [m, m.position.distanceTo(camera.position)]).sort((a, b) => a[1] - b[1]);
  let made = 0;
  near.forEach(([m, d], i) => {
    const want = i < 8 && d < 75;
    if (want === m.userData.hi || (want && made)) return;
    drop(m.material.map); m.material.map = texture(drawBoard(m.userData.n, want ? 1024 : 256)); m.userData.hi = want; if (want) made++; dirty = true;
  });
}

// ---------- 그리기 (움직일 때만 그린다) ----------
const stat = { frames: [], rendered: 0 }; let last = performance.now(), bench = null;
function frameLoop(now) {
  requestAnimationFrame(frameLoop);
  const dt = Math.min(.05, (now - last) / 1000); last = now;
  if (bench) { bench.step(now, dt); dirty = true; }
  const f = (keys.has('w') || keys.has('arrowup') ? 1 : 0) - (keys.has('s') || keys.has('arrowdown') ? 1 : 0);
  const turn = (keys.has('a') || keys.has('arrowleft') ? 1 : 0) - (keys.has('d') || keys.has('arrowright') ? 1 : 0);
  if (f) { cam.v += f * 30 * dt; tween = null; } if (turn) { cam.yaw += turn * 1.1 * dt; dirty = true; }
  if (!touches.size && Math.abs(glide.x) + Math.abs(glide.z) > .3) { cam.x += glide.x * dt; cam.z += glide.z * dt; const k = Math.exp(-5.5 * dt); glide.x *= k; glide.z *= k; dirty = true; }
  if (tween) { tween.t = Math.min(1, tween.t + dt / .9); const e = 1 - Math.pow(1 - tween.t, 3);
    for (const k in tween.to) cam[k] = tween.from[k] + (tween.to[k] - tween.from[k]) * e; if (tween.t === 1) tween = null; dirty = true; }
  if (Math.abs(cam.v) > .02) { cam.v = Math.max(-22, Math.min(22, cam.v)); cam.x -= Math.sin(cam.yaw) * cam.v * dt; cam.z -= Math.cos(cam.yaw) * cam.v * dt; cam.v *= Math.exp(-3.2 * dt); dirty = true; } else cam.v = 0;
  if (!dirty) return;
  const far = Math.hypot(cam.x, cam.z); if (far > EDGE) { cam.x *= EDGE / far; cam.z *= EDGE / far; glide.x = glide.z = 0; cam.v = 0; }
  dirty = false; apply();
  for (const m of boards) { m.rotation.y = Math.atan2(cam.x - m.position.x, cam.z - m.position.z); m.rotation.x = cam.pitch * .6; }
  for (const m of words) m.quaternion.copy(camera.quaternion);
  if (selected) { const r = selected.rotation.y; frame.position.set(selected.position.x - Math.sin(r) * .06, selected.position.y, selected.position.z - Math.cos(r) * .06); frame.rotation.y = r; frame.rotation.x = selected.rotation.x; }
  lod(now); renderer.render(scene, camera); stat.rendered++;
  if (bench) stat.frames.push(dt * 1000);
}
apply(); renderer.render(scene, camera);
progress(1);
const ready = performance.now() - t0;
$('.load').classList.add('off'); requestAnimationFrame(frameLoop);
tween = { t: 0, from: { ...cam }, to: { y: 30, z: RADIUS + 12, pitch: -.52 } };             // 들어서는 움직임
window.__space = { cam, camera, select, glide, boards, renderer, stat, ready: Math.round(ready), texMB: () => +(texBytes / 1048576).toFixed(1) };

// ---------- 속도 재기 (?bench=1) ----------
if (BENCH) setTimeout(() => {
  const start = performance.now(), DUR = 8000, R = RADIUS + 10; stat.frames.length = 0;
  bench = { step(now) { const p = (now - start) / DUR; if (p >= 1) return finish(); const a = p * Math.PI * 2;
    cam.x = Math.sin(a) * R; cam.z = Math.cos(a) * R; cam.yaw = a + Math.sin(p * 9) * .9; cam.y = 30; cam.pitch = -.5; tween = null; stat.calls = Math.max(stat.calls || 0, renderer.info.render.calls); } };   // 가운데를 보며 한 바퀴
  function finish() { bench = null; const f = stat.frames.slice(2).sort((a, b) => a - b), avg = f.reduce((a, b) => a + b, 0) / f.length, i = renderer.info;
    const res = performance.getEntriesByType('resource').map(r => [r.name.split('/').pop().slice(0, 28), Math.round((r.transferSize || r.encodedBodySize) / 1024)]);
    const out = { ready_ms: Math.round(ready), frames: f.length, fps_avg: +(1000 / avg).toFixed(1), ms_p95: +f[Math.floor(f.length * .95)].toFixed(1), ms_max: +f[f.length - 1].toFixed(1),
      over_33ms: f.filter(x => x > 33).length, draw_calls_max: stat.calls, triangles: i.render.triangles, textures: i.memory.textures, tex_mb: +(texBytes / 1048576).toFixed(1),
      js_heap_mb: performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null, dpr: renderer.getPixelRatio(), size: [innerWidth, innerHeight], visible: document.visibilityState, res };
    window.__bench = out; const h = $('.hud'); h.hidden = false; h.textContent = JSON.stringify(out, null, 1); }
}, 1500);
