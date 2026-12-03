// 공용 툴팁: 화면의 title 속성을 가로채 짧은 지연 뒤 마우스 오른쪽 아래에 띄운다(브라우저 기본 툴팁은 늦고 흐림).
// 모양은 shell.css `.tip`(검은 바탕·회색 테두리·흰 글씨). 부품·패널은 그대로 title만 주면 된다.
// 처음 가리킬 때 title → data-tip으로 옮겨 기본 툴팁이 같이 뜨지 않게 한다. 코드가 title을 다시 주면 다음에 또 옮긴다.
// 마우스를 움직이면 따라가고, 화면 끝에 닿으면 마우스 왼쪽·위로 넘긴다. 스크롤돼도 같은 글이면 닫지 않는다.

const DELAY_MS = 120;
const OFF_X = 12, OFF_Y = 18;   // 마우스 끝에서 띄우는 거리(px)
const box = document.createElement("div");
box.className = "tip";
box.hidden = true;
let cur = null, timer = 0, mx = 0, my = 0;

function hide() {
  clearTimeout(timer);
  box.hidden = true;
  cur = null;
}

function place() {
  const b = box.getBoundingClientRect();
  let left = mx + OFF_X, top = my + OFF_Y;
  if (left + b.width > innerWidth - 4) left = Math.max(4, mx - OFF_X - b.width);
  if (top + b.height > innerHeight - 4) top = Math.max(4, my - OFF_Y / 2 - b.height);
  box.style.left = `${left}px`;
  box.style.top = `${top}px`;
}

function show() {
  if (!cur || !cur.isConnected) return hide();
  box.textContent = cur.dataset.tip;
  box.hidden = false;
  place();
}

function over(e) {
  mx = e.clientX; my = e.clientY;
  const t = e.target instanceof Element ? e.target.closest("[title],[data-tip]") : null;
  if (t && t.hasAttribute("title")) {
    if (t.title) t.dataset.tip = t.title;
    t.removeAttribute("title");
  }
  if (t === cur) return;
  if (t && cur && t.dataset.tip === cur.dataset.tip) { cur = t; return; }  // 같은 글(로그 줄들)이면 그대로 둔다 → 깜빡임 없음
  hide();
  if (!t || !t.dataset.tip) return;
  cur = t;
  timer = setTimeout(show, DELAY_MS);
}

// 스크롤(로그가 저절로 내려감 포함)되면 마우스 밑 요소를 다시 본다: 같은 글이면 유지, 다르면 바꾸고, 없으면 닫는다.
function rescan() {
  if (!cur) return;
  const el = document.elementFromPoint(mx, my);
  if (el) over({ target: el, clientX: mx, clientY: my });
  else hide();
}

function move(e) {
  mx = e.clientX; my = e.clientY;
  if (!box.hidden) place();
}

export function install() {
  document.body.append(box);
  document.addEventListener("mouseover", over);
  document.addEventListener("mousemove", move, { passive: true });
  document.addEventListener("mouseleave", hide);
  for (const ev of ["mousedown", "keydown"]) document.addEventListener(ev, hide, true);
  addEventListener("scroll", rescan, true);
  addEventListener("blur", hide);
}
