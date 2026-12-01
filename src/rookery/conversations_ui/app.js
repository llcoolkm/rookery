import {dashboardRoute, lastViewedProfile, openRook} from "/routing.mjs";
import {hasPortraitRoster, nameOf, portrait, providerOf, providers, sessionPerson, setPortraitTheme, themeBase, updatePortraits} from "/portraits.mjs";
import {byRecentChange, orderedPair} from "/ordering.mjs";
import {refreshSessions, showSessions} from "/sessions.js";
import {hideProfile, showProfile} from "/profile.mjs";

const $ = selector => document.querySelector(selector);
const workspace = $(".workspace");
const search = $("#search");
const filters = $("#filters");
const list = $("#thread-list");
const loadOlder = $("#load-older");
const transcript = $("#messages");
const back = $("#back");
const gear = $("#gear");
const popover = $("#pop");
const fullDate = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});
const dayFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "full"});
const clock = new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit"});
const dark = matchMedia("(prefers-color-scheme: dark)");
const activeFilters = new URLSearchParams();
const threads = new Map();
let sessions = [];
let selectedId = null;
let nextBefore = null;
let listRequest;
let transcriptRequest;
let railRequest;
let railTimer;
let lastRailLoad = 0;
const railInterval = 15000;
let filterTimer;
let railSignature;
let haveThreads = false;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function readSetting(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function saveSetting(key, value) {
  try { localStorage.setItem(key, value); } catch { /* Storage is optional. */ }
}

const lastProfile = lastViewedProfile(() => window.localStorage);
let rookRequest;
const themes = window.ROOKERY_THEMES;
let theme = readSetting("rookery.avatarTheme");
if (!Object.hasOwn(themes, theme)) theme = "corvids-vibrant";
let mode = readSetting("rookery.mode");
if (!["light", "dark", "system"].includes(mode)) mode = "system";

function relative(seconds) {
  if (seconds < 60) return "now";
  if (seconds < 3600) return Math.floor(seconds / 60) + "m";
  if (seconds < 86400) return Math.floor(seconds / 3600) + "h";
  return Math.floor(seconds / 86400) + "d";
}

function timeLabel(seconds, format) {
  const date = new Date(seconds * 1000);
  const label = el("time", "", format ? format.format(date) : relative(Date.now() / 1000 - seconds));
  label.dateTime = date.toISOString();
  label.title = fullDate.format(date);
  if (!format) label.dataset.relative = seconds;
  return label;
}

function announce(selector, message = "", error = false) {
  const target = $(selector);
  target.textContent = message;
  target.dataset.error = error;
}

const deliveryIcons = {
  replied: "M1 8l3 3 6-7m-3 7 1 1 7-8", submitted: "M2 8l4 4 8-9",
  pending: "M8 2a6 6 0 1 0 .01 0M8 4v4l3 2", expired: "M8 2a6 6 0 1 0 .01 0M6 6l4 4m0-4-4 4"
};

function delivery(status, expires) {
  const label = el("span", "state");
  label.dataset.status = status;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", deliveryIcons[status] || "M8 2a6 6 0 1 0 .01 0M8 7v4m0-6v1");
  svg.append(path);
  label.append(svg, status.slice(0, 1).toUpperCase() + status.slice(1));
  if (status === "pending" && Number.isFinite(expires)) {
    const remaining = el("span");
    remaining.dataset.expires = expires;
    remaining.title = fullDate.format(new Date(expires * 1000));
    label.append(remaining);
  }
  return label;
}

function updateTimes() {
  const now = Date.now() / 1000;
  for (const t of workspace.querySelectorAll("[data-relative]")) t.textContent = relative(now - t.dataset.relative);
  for (const t of workspace.querySelectorAll("[data-expires]")) {
    const minutes = Math.ceil((t.dataset.expires - now) / 60);
    t.textContent = minutes > 0 ? " · expires in " + minutes + " min" : " · expiry reached";
  }
}

async function getJSON(path, request) {
  const signal = AbortSignal.any([request.signal, AbortSignal.timeout(15000)]);
  const response = await fetch(path, {signal, cache: "no-store"});
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function chip(key, value, text) {
  const b = el("button", "chip");
  b.type = "button";
  b.dataset.filter = key;
  b.dataset.value = value;
  if (key === "provider") {
    const image = el("img");
    image.src = themeBase + "/badges/" + value + ".svg";
    image.alt = "";
    b.append(image);
  }
  b.append(text);
  b.setAttribute("aria-pressed", activeFilters.get(key) === value);
  return b;
}

function renderFilters() {
  const nodes = new Set(sessions.map(s => s.node));
  for (const t of threads.values()) { nodes.add(t.sender.host); nodes.add(t.recipient.host); }
  if (activeFilters.has("node")) nodes.add(activeFilters.get("node"));
  const focus = filters.contains(document.activeElement) ? document.activeElement.dataset : null;
  filters.replaceChildren(...Object.entries(providers).map(([id, name]) => chip("provider", id, name)),
    ...[...nodes].filter(Boolean).sort().map(node => chip("node", node, node)), chip("open_asks", "1", "Open asks"));
  if (focus) [...filters.children].find(b => b.dataset.filter === focus.filter && b.dataset.value === focus.value)?.focus({preventScroll: true});
}

const rail = $("#rail");
function updateRailFade() {
  rail.classList.toggle("more-left", rail.scrollLeft > 1);
  rail.classList.toggle("more-right", rail.scrollWidth - rail.clientWidth - rail.scrollLeft > 1);
}
rail.addEventListener("scroll", updateRailFade, {passive: true});
new ResizeObserver(updateRailFade).observe(rail);

function renderRail() {
  const focused = rail.contains(document.activeElement) ? document.activeElement.dataset.id : null;
  const offset = rail.scrollLeft;
  const visible = sessions.filter(session => session.online).sort(byRecentChange);
  const tiles = visible.map(session => {
    const person = sessionPerson(session);
    const tile = portrait(person);
    tile.classList.add("online-peer");
    tile.dataset.status = session.status || "unknown";
    tile.append(el("span", "online-name", nameOf(person)));
    tile.title += " · " + tile.dataset.status + " · " + session.id.slice(0, 8);
    tile.setAttribute("aria-label", "View profile: " + tile.title);
    return tile;
  });
  rail.replaceChildren(...tiles);
  if (!tiles.length) rail.append(el("span", "feedback", "None online"));
  rail.scrollLeft = offset;
  if (focused) tiles.find(tile => tile.dataset.id === focused)?.focus({preventScroll: true});
  updatePortraits(sessions);
  updateRailFade();
}

async function loadRail(force = false) {
  if (railRequest) return;
  const request = new AbortController();
  railRequest = request;
  try {
    const data = await getJSON("/sessions", request);
    if (request.signal.aborted) return;
    lastRailLoad = Date.now();
    const signature = JSON.stringify(data.sessions);
    if (force || signature !== railSignature) {
      sessions = data.sessions;
      renderFilters();
      renderRail();
      railSignature = signature;
    }
  } catch {
    if (!request.signal.aborted) {
      rail.replaceChildren(el("span", "feedback", "Unavailable"));
      updateRailFade();
      railSignature = undefined;
    }
  } finally { if (railRequest === request) railRequest = null; }
}

function threadItem(thread) {
  const item = el("li", "thread");
  const button = el("button", "thread-choice");
  button.type = "button";
  button.dataset.thread = thread.id;
  button.setAttribute("aria-pressed", selectedId === thread.id);
  const pair = el("span", "pair");
  const [first, second] = orderedPair(thread);
  pair.append(portrait(first), portrait(second));
  const content = el("span", "thread-copy");
  content.append(el("span", "t-names", nameOf(first) + " ⇄ " + nameOf(second)),
    el("span", "t-snip", thread.preview == null ? "Body expired" : nameOf(thread.sender) + ": " + thread.preview));
  const side = el("span", "t-side");
  side.append(timeLabel(thread.created));
  if (thread.unread > 0) {
    const count = el("span", "count", thread.unread);
    count.setAttribute("aria-label", thread.unread + " unread");
    side.append(count);
    item.classList.add("unread");
  } else side.append(delivery(thread.status));
  button.append(content, side);
  button.addEventListener("click", () => {
    const hash = "#/conversation/" + encodeURIComponent(thread.id);
    if (location.hash === hash) selectThread(thread.id, true);
    else location.hash = hash;
  });
  item.append(pair, button);
  return item;
}

async function loadThreads(append = false) {
  listRequest?.abort();
  const request = new AbortController();
  listRequest = request;
  const query = new URLSearchParams(activeFilters);
  if (append) query.set("before", nextBefore);
  loadOlder.disabled = true;
  announce("#list-feedback", append ? "" : "Loading conversations…");
  try {
    const data = await getJSON("/api/conversations" + (query.size ? "?" + query : ""), request);
    if (request.signal.aborted) return;
    if (!append) { threads.clear(); list.replaceChildren(); }
    for (const thread of data.threads) {
      if (threads.has(thread.id)) continue;
      threads.set(thread.id, thread);
      list.append(threadItem(thread));
    }
    haveThreads = true;
    nextBefore = data.next_before;
    loadOlder.hidden = nextBefore == null;
    announce("#list-feedback", threads.size ? "" : activeFilters.size ? "No pairs match these filters." : "No caws recorded.");
    renderFilters();
    if (!append && !dashboardRoute(location.hash).pair) {
      const next = threads.has(selectedId) ? selectedId : data.threads[0]?.id;
      if (next !== selectedId) workspace.classList.remove("thread-open");
      selectThread(next);
    }
    updatePortraits();
  } catch {
    if (!request.signal.aborted) announce("#list-feedback", "Could not load conversations. Use Refresh to try again.", true);
  } finally {
    if (listRequest === request) { listRequest = null; loadOlder.disabled = false; }
  }
}

function renderMessages(messages, firstParticipantId) {
  const byId = new Map(messages.map(m => [m.id, m]));
  const items = new Map();
  const fragment = document.createDocumentFragment();
  let previousDay;
  for (const m of messages) {
    const day = dayFormat.format(new Date(m.created * 1000));
    if (day !== previousDay) { fragment.append(el("li", "day", day)); previousDay = day; }
    const row = el("li", "msg");
    row.classList.toggle("me", m.sender.id === firstParticipantId);
    row.tabIndex = -1;
    const bubble = el("div", "bubble");
    const who = el("div", "who");
    who.append(el("b", "", nameOf(m.sender)), el("span", "", [providerOf(m.sender), m.sender.host].filter(Boolean).join(" · ")),
      el("span", "kind", m.kind));
    bubble.append(who);
    const parent = byId.get(m.in_reply_to);
    if (parent) {
      const quote = el("button", "quote", nameOf(parent.sender) + ": " + (parent.body ?? "Body expired"));
      quote.type = "button";
      quote.addEventListener("click", () => {
        items.get(parent.id).scrollIntoView({block: "nearest"});
        items.get(parent.id).focus({preventScroll: true});
      });
      bubble.append(quote);
    }
    bubble.append(el("p", m.body == null ? "body expired" : "body", m.body ?? "Body expired"));
    const foot = el("div", "foot");
    foot.append(timeLabel(m.created, clock), delivery(m.status, m.expires));
    bubble.append(foot);
    row.append(portrait(m.sender), bubble);
    items.set(m.id, row);
    fragment.append(row);
  }
  transcript.replaceChildren(fragment);
  updatePortraits();
  updateTimes();
  return items;
}

async function selectThread(id, open = false, messageId) {
  transcriptRequest?.abort();
  const previous = selectedId;
  selectedId = id;
  for (const b of list.querySelectorAll("[data-thread]")) b.setAttribute("aria-pressed", b.dataset.thread === id);
  if (open) workspace.classList.add("thread-open");
  const title = $("#transcript-title");
  const meta = $("#participants");
  const pair = $("#chat-pair");
  function header(thread) {
    const [first, second] = orderedPair(thread);
    pair.replaceChildren(portrait(first), portrait(second));
    title.textContent = nameOf(first) + " ⇄ " + nameOf(second);
    meta.textContent = providerOf(first) + " · " + first.host + " ⇄ " + providerOf(second) + " · " + second.host +
      " · " + thread.count + (thread.count === 1 ? " caw" : " caws");
    meta.hidden = false;
    return first.id;
  }
  const summary = threads.get(id);
  if (summary) header(summary);
  else {
    title.textContent = "Transcript";
    pair.replaceChildren();
    meta.hidden = true;
  }
  if (!id) {
    transcript.replaceChildren();
    announce("#transcript-feedback", "Select a pair to hear their caws.");
    return;
  }
  if (open && getComputedStyle(back).display !== "none") title.focus({preventScroll: true});
  if (previous !== id) { transcript.replaceChildren(); $("#transcript-scroll").scrollTop = 0; }
  updatePortraits();
  announce("#transcript-feedback", transcript.childElementCount ? "" : "Loading messages…");
  const request = new AbortController();
  transcriptRequest = request;
  try {
    const data = await getJSON("/api/conversations/" + encodeURIComponent(id), request);
    if (request.signal.aborted) return;
    const firstId = data.messages.length ? header({...data.messages[0], count:data.messages.length}) : null;
    const items = renderMessages(data.messages, firstId);
    if (messageId && items.has(messageId)) {
      items.get(messageId).scrollIntoView({block:"center"});
      items.get(messageId).focus({preventScroll:true});
    }
    announce("#transcript-feedback", data.messages.length ? "" : "No caws recorded.");
  } catch {
    if (!request.signal.aborted) announce("#transcript-feedback", "Could not load this transcript. Use Refresh to try again.", true);
  }
}

function renderSettings() {
  document.documentElement.dataset.theme = mode === "system" ? (dark.matches ? "dark" : "light") : mode;
  for (const b of popover.querySelectorAll("[data-k], [data-m]")) {
    const selected = b.dataset.k ? b.dataset.k === theme : b.dataset.m === mode;
    b.setAttribute("aria-checked", selected);
    b.tabIndex = selected ? 0 : -1;
  }
  setPortraitTheme(theme);
}

for (const [key, spec] of Object.entries(themes)) {
  const choice = el("button", "opt");
  choice.type = "button";
  choice.dataset.k = key;
  choice.setAttribute("role", "radio");
  const icon = el("img", spec.shape === "square" ? "sq" : "");
  icon.src = themeBase + "/" + key + "/64/" + spec.variants[0] + "." + spec.ext;
  icon.alt = "";
  choice.append(icon, spec.label);
  $("#themes").append(choice);
}

function toggleSettings(open) {
  popover.hidden = !open;
  gear.setAttribute("aria-expanded", open);
  if (open) popover.querySelector('[aria-checked="true"]')?.focus();
}

gear.addEventListener("click", () => toggleSettings(popover.hidden));
popover.addEventListener("click", event => {
  const b = event.target.closest("button");
  if (b?.dataset.k) { theme = b.dataset.k; saveSetting("rookery.avatarTheme", theme); }
  else if (b?.dataset.m) { mode = b.dataset.m; saveSetting("rookery.mode", mode); }
  renderSettings();
});
popover.addEventListener("keydown", event => {
  const radio = event.target.closest('[role="radio"]');
  if (!radio || !["ArrowDown", "ArrowRight", "ArrowUp", "ArrowLeft", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const group = [...radio.parentElement.querySelectorAll('[role="radio"]')];
  let index = group.indexOf(radio) + (["ArrowDown", "ArrowRight"].includes(event.key) ? 1 : -1);
  if (event.key === "Home") index = 0;
  if (event.key === "End") index = group.length - 1;
  const next = group[(index + group.length) % group.length];
  next.click();
  next.focus();
});
document.addEventListener("click", event => {
  if (!popover.hidden && !popover.contains(event.target) && !gear.contains(event.target)) toggleSettings(false);
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !popover.hidden) { toggleSettings(false); gear.focus(); }
  if (event.key === "/" && !workspace.hidden && !event.ctrlKey && !event.altKey && !event.metaKey &&
      !event.target.closest('input,textarea,select,[contenteditable="true"]')) {
    event.preventDefault(); search.focus();
  }
});
dark.addEventListener("change", renderSettings);

// A manual filter starts browsing the matching list. Explicit pair links
// still work independently of the current list page and survive Refresh.
function leavePairRoute() {
  if (dashboardRoute(location.hash).pair) history.replaceState(null, "", "#conversations");
}

filters.addEventListener("click", event => {
  const b = event.target.closest("[data-filter]");
  if (!b) return;
  const {filter, value} = b.dataset;
  if (activeFilters.get(filter) === value) activeFilters.delete(filter);
  else activeFilters.set(filter, value);
  clearTimeout(filterTimer);
  leavePairRoute();
  renderFilters();
  loadThreads();
});
search.addEventListener("input", () => {
  leavePairRoute();
  const q = search.value.trim();
  if (q) activeFilters.set("q", q); else activeFilters.delete("q");
  clearTimeout(filterTimer);
  listRequest?.abort();
  loadOlder.disabled = true;
  filterTimer = setTimeout(() => loadThreads(), 150);
});
$("#refresh").addEventListener("click", () => {
  const route = dashboardRoute(location.hash);
  if (route.view === "missing") return;
  if (route.view === "profile" || route.view === "rook") {
    openProfileTab(route);
    if (route.view === "profile") loadRail(true);
  }
  else if (workspace.hidden) refreshSessions();
  else {
    loadThreads();
    loadRail();
    const pair = route.pair;
    if (pair) selectThread(pair[0], false, pair[1]);
  }
});
loadOlder.addEventListener("click", () => loadThreads(true));
back.addEventListener("click", () => {
  workspace.classList.remove("thread-open");
  leavePairRoute();
  list.querySelector('[aria-pressed="true"]')?.focus();
});

$("#rook-link").addEventListener("click", event => {
  const route = dashboardRoute(location.hash);
  if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey && route.view === "profile" &&
      route.key === lastProfile.get()) event.preventDefault();
});

async function openProfileTab(route, focus = false) {
  rookRequest?.abort();
  const request = new AbortController();
  rookRequest = request;
  const hash = location.hash;
  const current = () => !request.signal.aborted && location.hash === hash;
  $("#rook-empty").hidden = true;

  async function visit(key) {
    if (!current()) return;
    const status = await showProfile(key, focus);
    if (!current()) return;
    if (status === "loaded") {
      lastProfile.set(key);
    } else if (status === "missing" && lastProfile.get() === key) {
      lastProfile.set(null);
    }
    return status;
  }

  if (route.view === "profile") {
    if (!hasPortraitRoster()) loadRail();
    await visit(route.key);
    return;
  }
  hideProfile();
  $("#profile-view").hidden = false;
  $("#profile-content").replaceChildren();
  announce("#profile-feedback", "Loading profile…");
  try {
    const saved = lastProfile.get();
    const result = await openRook(saved, async () => {
      const data = await getJSON("/sessions", request);
      if (current()) updatePortraits(data.sessions);
      return data.sessions;
    }, visit);
    if (!current()) return;
    if (result.status === "loaded") {
      history.replaceState(history.state, "", "#/session/" + encodeURIComponent(result.key));
      if (!hasPortraitRoster()) loadRail();
    } else if (result.status === "empty") {
      announce("#profile-feedback");
      $("#rook-empty").hidden = false;
      if (focus) $("#rook-empty h2").focus();
    }
  } catch {
    if (current()) announce("#profile-feedback", "Could not load sessions. Use Refresh to try again.", true);
  }
}

function showPage(event) {
  rookRequest?.abort();
  const route = dashboardRoute(location.hash);
  const isSessions = route.view === "sessions";
  workspace.hidden = route.view !== "conversations";
  const missing = $("#route-missing");
  missing.hidden = route.view !== "missing";
  if (!missing.hidden) {
    missing.querySelector("h2").textContent = route.message;
    missing.querySelector("h2").focus();
  }
  search.closest(".search")?.toggleAttribute("hidden", workspace.hidden);
  const isProfile = route.view === "profile" || route.view === "rook";
  $("#dashboard-title").textContent = {conversations:"Caws", sessions:"Flock", profile:"Rook", rook:"Rook", missing:"Not found"}[route.view];
  document.title = $("#dashboard-title").textContent + " · Rookery";
  for (const [link, current] of [["#sessions-link", isSessions], ["#conversations-link", !workspace.hidden], ["#rook-link", isProfile]]) {
    if (current) $(link).setAttribute("aria-current", "page");
    else $(link).removeAttribute("aria-current");
  }
  showSessions(isSessions);
  if (workspace.hidden) {
    window.clearInterval(railTimer);
    railTimer = null;
    clearTimeout(filterTimer);
    listRequest?.abort();
    transcriptRequest?.abort();
  }
  if (isProfile) {
    const previous = history.state?.profileBack ?? (event?.oldURL ? new URL(event.oldURL).hash : "#sessions");
    history.replaceState({profileBack:previous}, "");
    const from = $("#profile-back");
    from.href = previous || "#conversations";
    const backView = dashboardRoute(previous).view;
    from.textContent = backView === "sessions" ? "← Back to the flock" : backView === "profile" ? "← Back to rook" : "← Back to Caws";
    openProfileTab(route, true);
    return;
  }
  hideProfile();
  if (workspace.hidden) { railRequest?.abort(); railRequest = null; }
  else {
    if (!railTimer) {
      if (railSignature === undefined || Date.now() - lastRailLoad >= railInterval) loadRail();
      railTimer = window.setInterval(() => { loadRail(); updateTimes(); }, railInterval);
    }
    if (!haveThreads) loadThreads();
    const pair = route.pair;
    if (pair) selectThread(pair[0], true, pair[1]);
    else {
      workspace.classList.remove("thread-open");
      if (haveThreads && (!threads.has(selectedId) || !transcript.childElementCount)) {
        selectThread(threads.has(selectedId) ? selectedId : threads.keys().next().value);
      }
    }
  }
}

window.addEventListener("hashchange", showPage);
renderFilters();
renderSettings();
showPage();
