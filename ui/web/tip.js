// 공용 툴팁: 화면의 title 속성을 가로채 짧은 지연 뒤 바로 띄운다(브라우저 기본 툴팁은 늦고 흐림).
// 모양은 shell.css `.tip`(검은 바탕·회색 테두리·흰 글씨). 부품·패널은 그대로 title만 주면 된다.
// 처음 가리킬 때 title → data-tip으로 옮겨 기본 툴팁이 같이 뜨지 않게 한다. 코드가 title을 다시 주면 다음에 또 옮긴다.

const DELAY_MS = 120;
const box = document.createElement("div");
box.className = "tip";
box.hidden = true;
let cur = null, timer = 0;

function hide() {
  clearTimeout(timer);
  box.hidden = true;
  cur = null;
}

function show() {
  if (!cur || !cur.isConnected) return hide();
  box.textContent = cur.dataset.tip;
  box.hidden = false;
  const r = cur.getBoundingClientRect(), b = box.getBoundingClientRect(), gap = 6;
  let top = r.bottom + gap;
  if (top + b.height > innerHeight - 4) top = Math.max(4, r.top - gap - b.height);
  const left = Math.min(Math.max(4, r.left + r.width / 2 - b.width / 2), innerWidth - b.width - 4);
  box.style.top = `${top}px`;
  box.style.left = `${left}px`;
}

function over(e) {
  const t = e.target instanceof Element ? e.target.closest("[title],[data-tip]") : null;
  if (t && t.hasAttribute("title")) {
    if (t.title) t.dataset.tip = t.title;
    t.removeAttribute("title");
  }
  if (t === cur) return;
  hide();
  if (!t || !t.dataset.tip) return;
  cur = t;
  timer = setTimeout(show, DELAY_MS);
}

export function install() {
  document.body.append(box);
  document.addEventListener("mouseover", over);
  document.addEventListener("mouseleave", hide);
  for (const ev of ["mousedown", "keydown", "wheel"]) document.addEventListener(ev, hide, true);
  addEventListener("scroll", hide, true);
  addEventListener("blur", hide);
}
