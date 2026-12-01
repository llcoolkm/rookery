const svg = "http://www.w3.org/2000/svg";
const body = "M29 36Q42 29 54 32Q59 25 66 27Q72 27 75 32L82 35 74 37Q71 41 65 42Q59 50 47 48Q38 48 30 43L9 48Q3 48 2 43Q0 38 3 35L27 38Z";
const nearWing = "M51 37Q48 27 46 17L45 4Q44 0 42 3L40 13 37 2Q35 0 34 3L34 13 29 3Q27 1 27 4L29 16 21 7Q18 5 19 9L25 20 16 14Q13 13 15 16Q21 27 31 32L38 40Z";
const farWing = "M50 38Q54 44 53 53L52 64Q50 68 49 64L48 57 45 68Q43 70 43 66L43 58 38 67Q35 70 36 65L38 57 30 64Q27 66 29 62L34 54 26 58Q23 59 25 56Q30 49 38 45L40 38Z";
const random = (low, high) => low + Math.random() * (high - low);
let mode = "load", motion, checked = false, layer, timer, latest;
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

function path(outline) {
  const shape = document.createElementNS(svg, "path");
  shape.setAttribute("d", outline);
  return shape;
}

// A smooth arc through the middle with a second bend shared by the flock.
function flightPath() {
  const width = innerWidth, height = innerHeight;
  const direction = Math.random() < .5 ? 1 : -1;
  const startX = direction === 1 ? -200 : width + 200;
  const startY = random(0, height);
  const exitsTop = Math.random() < .3;
  const endX = exitsTop ? width * (direction === 1 ? random(.72, .95) : random(.05, .28))
    : direction === 1 ? width + 200 : -200;
  const endY = exitsTop ? -200 : random(0, height);
  const middleY = height * random(.4, .6);
  const lift = middleY - (startY + endY) / 2;
  const bend = height * random(.12, .23) * (Math.random() < .5 ? 1 : -1);
  return t => {
    const a = Math.PI * t;
    const x = startX + (endX - startX) * t;
    const y = startY + (endY - startY) * t + lift * Math.sin(a) + bend * Math.sin(2 * a);
    const dy = endY - startY + Math.PI * (lift * Math.cos(a) + 2 * bend * Math.cos(2 * a));
    const bank = Math.atan(dy / (endX - startX)) * 180 / Math.PI;
    return {x, y, direction, bank:Math.max(-25, Math.min(25, bank))};
  };
}

function birdFrames(route) {
  const offset = () => random(40, 120) * (Math.random() < .5 ? -1 : 1);
  const dx = offset(), dy = offset(), phase = random(0, 2 * Math.PI);
  return Array.from({length:33}, (_, index) => {
    const t = index / 32;
    const {x, y, direction, bank} = route(t);
    const scale = .975 + .175 * Math.sin(phase + Math.PI * t);
    return {transform:`translate(${x + dx}px,${y + dy}px) rotate(${bank}deg) scale(${direction * scale},${scale})`};
  });
}

function fly(count) {
  if (layer || motion.matches || mode === "off") return false;
  layer = document.createElement("div");
  layer.className = "rook-flight";
  layer.setAttribute("aria-hidden", "true");
  const route = flightPath();
  const duration = random(4200, 4950);
  for (let i = 0; i < count; i++) {
    const bird = document.createElementNS(svg, "svg");
    bird.setAttribute("viewBox", "0 0 84 70");
    const width = random(34, 56);
    bird.setAttribute("width", width);
    bird.setAttribute("opacity", .75 + .25 * (width - 34) / 22);
    const drift = document.createElementNS(svg, "g");
    const wings = document.createElementNS(svg, "g");
    wings.append(path(farWing), path(nearWing));
    drift.append(path(body), wings);
    bird.append(drift);
    layer.append(bird);
    bird.animate(birdFrames(route), {duration, delay:i * 95, fill:"both"});
    drift.animate([{transform:"translateY(-3px)"}, {transform:"translateY(3px)"}],
      {duration:random(350, 680), delay:-random(0, 650), easing:"ease-in-out", direction:"alternate", iterations:Infinity});
    wings.animate([{transform:"scaleY(.32) rotate(-5deg)"}, {transform:"scaleY(1) rotate(3deg)"}],
      {duration:random(220, 340), delay:-random(0, 440), easing:"ease-in-out", direction:"alternate", iterations:Infinity});
  }
  document.body.append(layer);
  timer = setTimeout(clearFlight, duration + (count - 1) * 95 + 40);
  return true;
}

export function initializeFlight(select, logo) {
  if (checked) return;
  checked = true;
  try {
    const saved = localStorage.getItem("rookery.flight");
    mode = saved === "first" ? "load" : saved === "on" ? "load-and-caws" : saved;
    if (!["load", "load-and-caws", "off"].includes(mode)) mode = "load";
    if (saved === "first" || saved === "on") localStorage.setItem("rookery.flight", mode);
  } catch { /* Storage can be disabled. */ }
  select.value = mode;
  select.addEventListener("change", () => {
    mode = select.value;
    clearFlight();
    try { localStorage.setItem("rookery.flight", mode); } catch { /* Keep this page's setting. */ }
  });
  motion = matchMedia("(prefers-reduced-motion: reduce)");
  const flock = () => fly(Math.floor(random(5, 10)));
  logo.addEventListener("click", flock);
  motion.addEventListener("change", () => { if (motion.matches) clearFlight(); });
  try {
    const saved = Number(sessionStorage.getItem(liveKey));
    if (Number.isFinite(saved) && saved > 0) lastFlight = saved;
    sessionStorage.removeItem("rookery.flight.played");
  } catch { /* Use the page gate. */ }
  flock();
}

export function observeCaws(sequence) {
  if (!Number.isSafeInteger(sequence) || sequence < 0 || (latest !== undefined && sequence <= latest)) return;
  const baseline = latest === undefined;
  latest = sequence;
  if (baseline || !motion || mode !== "load-and-caws") return;
  const now = performance.timeOrigin + performance.now();
  if (now - lastFlight >= 60000 && fly(1)) {
    lastFlight = now;
    try { sessionStorage.setItem(liveKey, String(now)); } catch { /* Keep the page cooldown. */ }
  }
}
