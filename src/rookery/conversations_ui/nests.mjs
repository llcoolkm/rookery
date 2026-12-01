import {sortableTable} from "./sortable.mjs";
import {activity} from "./profile.mjs";
import {nestLink} from "./routing.mjs";
import {namedPortrait, sessionPerson, updatePortraits} from "./portraits.mjs";
import {byRecentChange} from "./ordering.mjs";

const date = new Intl.DateTimeFormat(undefined, {dateStyle:"medium", timeStyle:"short"});
const svgNS = "http://www.w3.org/2000/svg";
let activeNode;
let request;
let timer;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function time(at) { return Number.isFinite(at) ? date.format(new Date(at * 1000)) : "Unknown"; }
function percent(p) { return Number.isFinite(p) ? p.toFixed(1) + "%" : "Unknown"; }
function duration(seconds) {
  if (!Number.isFinite(seconds)) return "Unknown";
  const n = Math.max(0, Math.round(seconds));
  if (n < 60) return n + "s";
  const minutes = Math.floor(n / 60);
  if (minutes < 60) return minutes + "m";
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return hours + "h" + (minutes % 60 ? " " + minutes % 60 + "m" : "");
  return Math.floor(hours / 24) + "d" + (hours % 24 ? " " + hours % 24 + "h" : "");
}

function reason(node) {
  return ({lost:"Connection lost", stopped:"Clean stop", asleep:"Asleep", hub_down:"Hub unavailable"})[node.reason] || "Reason unknown";
}

export function nestChipState(node, counts, now = Date.now() / 1000) {
  const rooks = counts.total ? counts.online + "/" + counts.total + " online" : "0 rooks";
  if (!node) return {state:"unknown", summary:rooks, text:"Helper unknown · " + rooks};
  if (node.connected) return {state:"up", summary:rooks, text:"Connected · " + rooks};
  const seen = Number.isFinite(node.last_seen) ? duration(now - node.last_seen) : null;
  const state = ["asleep","stopped"].includes(node.reason) ? node.reason : "down";
  return {state, summary:state + (seen ? " · " + seen : ""),
    text:"Helper down · " + reason(node) + " · last seen " + (seen ? seen + " ago" : "unknown") + " · " + rooks};
}

export function updateNestItem(item, name, node, count) {
  const {state, summary, text} = nestChipState(node, count);
  item.dataset.helper = state;
  item.setAttribute("aria-label", name + " · " + text);
  const secondary = item.querySelector("small");
  if (secondary.textContent !== summary) secondary.textContent = summary;
}

export function nestItem(name, node, count, filter = false) {
  const item = filter ? el("button") : nestLink(name);
  if (filter) item.type = "button";
  item.className = filter ? "nest-item nest-filter" : "nest-item";
  const icon = el("span", undefined, "nest-icon");
  icon.setAttribute("aria-hidden", "true");
  const nest = document.createElementNS(svgNS, "svg");
  nest.setAttribute("viewBox", "0 0 32 32");
  const twigs = document.createElementNS(svgNS, "path");
  twigs.setAttribute("d", "M3 13q13 10 26-1M3 16q13 11 26-1M5 19q11 9 22-1M8 22q8 6 16-1M5 10l5 6m15-7-5 7M7 13l17 6M22 13 9 20");
  nest.append(twigs);
  icon.append(nest);
  const caption = el("span");
  caption.append(el("strong", name), el("small"));
  item.replaceChildren(icon, caption);
  updateNestItem(item, name, node, count);
  return item;
}

function health(node) {
  const badge = el("span", undefined, "helper-state");
  badge.dataset.helper = node.connected ? "up" : "down";
  badge.append(el("i", "", "helper-dot"), el("span", node.connected ? "Connected" : "Down · " + reason(node)));
  return badge;
}

function card(title, id) {
  const section = el("section", undefined, "profile-card nest-card");
  section.id = id;
  section.append(el("h3", title));
  return section;
}

function fact(facts, name, value) {
  const group = el("div");
  group.append(el("dt", name), el("dd", value));
  facts.append(group);
}

// A formatted cell supplies [display, raw sort value]; plain cells serve as both.
function dataTable(id, headers, rows) {
  const t = el("table", undefined, "session-table nest-table");
  const header = t.createTHead().insertRow();
  for (const title of headers) {
    const th = el("th", title);
    th.scope = "col";
    header.append(th);
  }
  const body = t.createTBody();
  sortableTable(id, header, body)(rows.map(cells => {
    const row = body.insertRow();
    const values = cells.map((item, i) => {
      const [display, value] = Array.isArray(item) ? item : [item, item];
      const cell = el(i ? "td" : "th");
      if (!i) cell.scope = "row";
      cell.append(display instanceof Node ? display : String(display));
      row.append(cell);
      return value;
    });
    return {row, values};
  }));
  const wrap = el("div", undefined, "session-table-scroll");
  wrap.append(t);
  return wrap;
}

function overview(nodes) {
  if (!nodes.length) return el("p", "No nests recorded.");
  return dataTable("nests", ["Nest", "Helper", "Last seen", "Helper version", "Platform", "Rooks online", "Caws · 7 days", "Uptime · 7 days"],
    nodes.map(n => [
      [nestItem(n.node, n, {online:n.online_rooks, total:n.total_rooks}), n.node],
      [health(n), n.connected ? "Connected" : "Down · " + reason(n)], [time(n.last_seen), n.last_seen],
      [n.helper_version || "Unknown", n.helper_version], [n.platform || "Unknown", n.platform],
      [n.online_rooks + " / " + n.total_rooks, n.online_rooks], n.caws_7d, [percent(n.uptime_7d), n.uptime_7d],
    ]));
}

function identity(data) {
  const n = data.nest;
  const section = card("Helper", "nest-identity");
  section.append(health(n));
  const facts = el("dl", undefined, "profile-facts");
  fact(facts, n.connected ? "Connected since" : "Down since", time(n.state_since));
  fact(facts, "Last seen", time(n.last_seen));
  fact(facts, "Helper version", n.helper_version || "Unknown");
  fact(facts, "Platform", n.platform || "Unknown");
  if (Number.isFinite(n.first_heartbeat)) fact(facts, "First heartbeat", time(n.first_heartbeat));
  section.append(facts);
  return section;
}

export function intervalLabel(i) {
  if (i.state === "up") return "Connected";
  if (i.state === "unknown") return i.reason === "hub_down" ? "Hub unavailable" : "Unobserved";
  return "Down · " + reason(i);
}

function timeline(intervals) {
  const region = el("div", undefined, "nest-history");
  const title = el("h4", "Last 30 days · UTC");
  region.append(title);
  if (!intervals.length) { region.append(el("p", "No uptime observations.")); return region; }
  const start = intervals[0].start, end = intervals.at(-1).end;
  if (end > start) {
    const chart = document.createElementNS(svgNS, "svg");
    chart.setAttribute("viewBox", "0 0 1000 18");
    chart.setAttribute("preserveAspectRatio", "none");
    chart.setAttribute("role", "img");
    chart.setAttribute("aria-label", "30-day helper timeline. Interval times and reasons follow.");
    for (const i of intervals) {
      const rect = document.createElementNS(svgNS, "rect");
      rect.setAttribute("x", (i.start-start) / (end-start) * 1000);
      rect.setAttribute("width", (i.end-i.start) / (end-start) * 1000);
      rect.setAttribute("height", 18);
      rect.setAttribute("data-state", i.state === "up" ? "up" : i.reason || "unknown");
      const tip = document.createElementNS(svgNS, "title");
      tip.textContent = intervalLabel(i) + ": " + time(i.start) + " – " + time(i.end) + " (" + duration(i.end-i.start) + ")";
      rect.append(tip);
      chart.append(rect);
    }
    const ticks = el("div", undefined, "timeline-ticks");
    const tickFormat = new Intl.DateTimeFormat(undefined, {month:"short", day:"numeric", timeZone:"UTC"});
    for (const at of [start, (start + end) / 2, end]) {
      const tick = el("time", tickFormat.format(at * 1000));
      tick.dateTime = new Date(at * 1000).toISOString();
      tick.title = tick.dateTime;
      ticks.append(tick);
    }
    const legend = el("ul", undefined, "timeline-legend");
    legend.setAttribute("aria-label", "Timeline states");
    for (const [state, label] of [["up","Connected"],["lost","Lost"],["asleep","Asleep"],["stopped","Stopped"],["unknown","Unobserved"]]) {
      const item = el("li", label);
      item.dataset.state = state;
      legend.append(item);
    }
    region.append(chart, ticks, legend);
  }
  const details = el("details");
  details.append(el("summary", "Interval times and reasons"));
  details.append(dataTable("nest-intervals", ["State", "Start", "End", "Duration"], [...intervals].reverse().map(i => [
    intervalLabel(i), [time(i.start), i.start], [time(i.end), i.end], [duration(i.end-i.start), i.end-i.start],
  ])));
  region.append(details);
  return region;
}

function uptime(data) {
  const section = card("Helper uptime", "nest-uptime");
  const windows = [7, 30].map(days => {
    const w = data.windows[days + "d"];
    const totals = [w.lost_seconds, w.asleep_seconds, w.stopped_seconds, w.unknown_seconds];
    return [[days + " days", days], [percent(w.uptime_pct), w.uptime_pct], ...totals.map(s => [duration(s), s])];
  });
  const t = dataTable("nest-uptime", ["Period", "Uptime", "Lost", "Asleep", "Stopped", "Unobserved"], windows);
  section.append(t, el("p", "Uptime measures connected time against connected time plus lost time.", "profile-note"),
    timeline(data.timeline));
  return section;
}

function detail(data) {
  const grid = el("div", undefined, "nest-grid");
  const rooks = card("Rooks", "nest-roster");
  const roster = el("div", undefined, "nest-rooks");
  for (const s of [...data.rooks].sort(byRecentChange)) {
    const link = namedPortrait(sessionPerson(s), s.provider + " · " + (s.online ? s.status : "offline"));
    link.dataset.online = s.online;
    roster.append(link);
  }
  rooks.append(data.rooks.length ? roster : el("p", "No rooks recorded."));
  const caws = activity(data.activity, data.activity_granularity, "nest-activity");
  caws.querySelector(".activity-period").after(el("p", data.sent + " caws sent · " + data.received + " received (all retained)", "nest-caw-counts"));
  const partners = card("Frequent nests", "nest-partners");
  if (!data.partners.length) partners.append(el("p", "No partner nests recorded."));
  else {
    partners.append(dataTable("nest-partners", ["Nest", "Sent", "Received", "Total"], data.partners.map(p => [
      [p.available === false ? p.node : nestLink(p.node), p.node], p.sent, p.received, p.count,
    ])));
  }
  grid.append(identity(data), caws, uptime(data), rooks, partners);
  return grid;
}

export async function refreshNests() {
  const view = document.querySelector("#nests-view");
  if (view.hidden || request) return;
  const current = new AbortController();
  request = current;
  const feedback = document.querySelector("#nest-feedback");
  const content = document.querySelector("#nest-content");
  try {
    const path = "/api/nests" + (activeNode ? "/" + encodeURIComponent(activeNode) : "");
    const signal = AbortSignal.any([current.signal, AbortSignal.timeout(15000)]);
    const response = await fetch(path, {signal, cache:"no-store"});
    if (current.signal.aborted) return;
    if (response.status === 404) { content.replaceChildren(); feedback.textContent = "Nest not found."; return; }
    if (!response.ok) throw Error();
    const data = await response.json();
    if (current.signal.aborted) return;
    const opened = content.querySelector("details")?.open;
    const focused = content.contains(document.activeElement) ? document.activeElement : null;
    content.replaceChildren(activeNode ? detail(data) : overview(data.nodes));
    const details = content.querySelector("details");
    if (opened && details) details.open = true;
    if (focused?.href) [...content.querySelectorAll("a")].find(a => a.href === focused.href)?.focus({preventScroll:true});
    else if (focused?.classList.contains("table-sort")) document.getElementById(focused.id)?.focus({preventScroll:true});
    else if (focused?.tagName === "SUMMARY") details?.querySelector("summary")?.focus({preventScroll:true});
    feedback.textContent = "";
    updatePortraits();
  } catch {
    if (!current.signal.aborted) feedback.textContent = "Could not load nest information. Use Refresh to try again.";
  } finally { if (request === current) request = null; }
}

export function showNests(visible, node) {
  const view = document.querySelector("#nests-view");
  if (view.hidden === !visible && (!visible || activeNode === node)) return;
  request?.abort();
  request = null;
  window.clearInterval(timer);
  activeNode = node;
  view.hidden = !visible;
  if (!visible) return;
  document.querySelector("#nest-title").textContent = node || "Nests";
  document.querySelector("#back-nests").hidden = !node;
  document.querySelector("#nest-content").classList.toggle("profile-card", !node);
  document.querySelector("#nest-content").replaceChildren();
  document.querySelector("#nest-feedback").textContent = "Loading nests…";
  refreshNests();
  timer = window.setInterval(refreshNests, 15000);
}
