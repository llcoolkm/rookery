const svg = "http://www.w3.org/2000/svg";
const silhouette = "M2 32 19 24Q24 21 29 20L19 10 10 5 20 8 9 2 22 7 15 0 29 7Q36 11 40 19L46 20Q49 15 55 17L60 20 70 23 58 24Q54 30 45 30L36 31 25 40 19 42 23 36 14 42 20 34 10 40 19 31 3 35Z";
const random = (low, high) => low + Math.random() * (high - low);
let mode = "first", motion, checked = false, layer, timer, latest;
const liveKey = "rookery.flight.last";
let lastFlight = -Infinity;

function clearFlight() {
  clearTimeout(timer);
  if (layer) {
    for (const animation of layer.getAnimations({subtree:true})) animation.cancel();
    layer.remove();
    layer = null;
  }
}

function fly(count) {
  if (layer || motion.matches || mode === "off") return false;
  layer = document.createElement("div");
  layer.className = "rook-flight";
  layer.setAttribute("aria-hidden", "true");
  for (let i = 0; i < count; i++) {
    const bird = document.createElementNS(svg, "svg");
    bird.setAttribute("viewBox", "0 0 72 44");
    bird.setAttribute("width", random(28, 47));
    const drift = document.createElementNS(svg, "g");
    const wing = document.createElementNS(svg, "path");
    wing.setAttribute("d", silhouette);
    drift.append(wing);
    bird.append(drift);
    layer.append(bird);
    const y = random(7, 63);
    bird.animate([
      {transform:"translate(-54px," + y + "px)"},
      {transform:"translate(100vw," + y + "px)"},
    ], {duration:random(2450, 2910), delay:i * 65, fill:"both"});
    drift.animate([{transform:"translateY(-3px)"}, {transform:"translateY(3px)"}],
      {duration:random(350, 680), delay:-random(0, 650), easing:"ease-in-out", direction:"alternate", iterations:Infinity});
    wing.animate([{transform:"scaleY(.5)"}, {transform:"scaleY(1)"}],
      {duration:random(160, 260), delay:-random(0, 440), easing:"ease-in-out", direction:"alternate", iterations:Infinity});
  }
  document.body.append(layer);
  timer = setTimeout(clearFlight, 3450);
  return true;
}

export function initializeFlight(select) {
  if (checked) return;
  checked = true;
  try {
    const saved = localStorage.getItem("rookery.flight");
    if (["on","first","off"].includes(saved)) mode = saved;
  } catch { /* Storage can be disabled. */ }
  select.value = mode;
  select.addEventListener("change", () => {
    mode = select.value;
    clearFlight();
    try { localStorage.setItem("rookery.flight", mode); } catch { /* Keep this page's setting. */ }
  });
  motion = matchMedia("(prefers-reduced-motion: reduce)");
  motion.addEventListener("change", () => { if (motion.matches) clearFlight(); });
  try {
    const saved = Number(sessionStorage.getItem(liveKey));
    if (Number.isFinite(saved) && saved > 0) lastFlight = saved;
    if (sessionStorage.getItem("rookery.flight.played")) return;
  } catch { /* Use the page gate. */ }
  if (fly(Math.floor(random(5, 10)))) {
    try { sessionStorage.setItem("rookery.flight.played", "1"); } catch { /* Use the page gate. */ }
  }
}

export function observeCaws(sequence) {
  if (!Number.isSafeInteger(sequence) || sequence < 0 || (latest !== undefined && sequence <= latest)) return;
  const baseline = latest === undefined;
  latest = sequence;
  if (baseline || !motion || mode !== "on") return;
  const now = performance.timeOrigin + performance.now();
  if (now - lastFlight >= 60000 && fly(1)) {
    lastFlight = now;
    try { sessionStorage.setItem(liveKey, String(now)); } catch { /* Keep the page cooldown. */ }
  }
}
