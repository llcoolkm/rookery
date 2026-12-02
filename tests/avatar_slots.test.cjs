const assert = require("node:assert/strict");
const test = require("node:test");
global.window = global;
require("../src/rookery/conversations_ui/themes/themes.js");

test("online peers get first choice and retain their portraits as history changes", () => {
  const size = 8;
  const online = [];
  for (let i = 0; online.length < size; i++) {
    const id = "z/codex:" + i;
    if (rookeryVariant(id, size) === 0) online.push(id);
  }
  const history = Array.from({length: 40}, (_, i) => "a/claude:" + i);
  const visible = [...history, ...online];
  const state = {slots: new Map(), online: new Set()};
  const {slots} = state;

  // A fast transcript response cannot reserve slots before the rail arrives.
  rookeryAssign(undefined, visible, size, state);
  assert.equal(slots.size, 0);
  rookeryAssign(online, visible, size, state);
  assert.equal(new Set(online.map(id => slots.get(id))).size, size);
  const original = new Map(slots);

  const reloaded = {slots: new Map(), online: new Set()};
  rookeryAssign([...online].reverse(), [...visible].reverse(), size, reloaded);
  assert.deepEqual(reloaded.slots, original);
  for (const page of [history.slice(10), [], ["older", history[0]], visible]) {
    rookeryAssign(online, page, size, state);
    for (const [id, slot] of original) assert.equal(slots.get(id), slot);
  }
  for (const [theme, spec] of Object.entries(ROOKERY_THEMES)) {
    const images = online.map(id => rookeryAvatar("/themes", theme, {id}, slots, 64));
    assert.equal(new Set(images).size, size);
    for (const [id, index] of original) {
      assert.equal(rookeryAvatar("/themes", theme, {id}, slots, 64),
        `/themes/${theme}/64/${spec.variants[index]}.${spec.ext}`);
    }
  }

  // A newly discovered online peer can use the departed peer's slot despite
  // a full page of historical assignments. Existing identities keep theirs.
  const remaining = online.slice(1);
  rookeryAssign([...remaining, "new"], [], size, state);
  assert.equal(slots.get("new"), slots.get(online[0]));
  for (const [id, slot] of original) assert.equal(slots.get(id), slot);
});


test("promoting historical peers preserves incumbents and other uncontested cached slots", () => {
  const size = 8;
  const online = Array.from({length: size}, (_, i) => "z/codex:" + i);
  const history = Array.from({length: 50}, (_, i) => "a/codex:" + i);
  const state = {slots: new Map(), online: new Set()};
  rookeryAssign(online, history, size, state);
  const {slots} = state;
  const incumbent = online[0];
  const incumbentSlot = slots.get(incumbent);
  const conflicts = history.filter(id => slots.get(id) === incumbentSlot).slice(0, 2);
  assert.equal(conflicts.length, 2);
  const other = history.find(id => slots.get(id) !== incumbentSlot);
  const original = new Map(slots);
  const next = [other, ...conflicts, incumbent];

  rookeryAssign(next, history, size, state);
  assert.equal(new Set(next.map(id => slots.get(id))).size, next.length);
  for (const [id, slot] of original) {
    if (conflicts.includes(id)) assert.notEqual(slots.get(id), slot);
    else assert.equal(slots.get(id), slot);
  }
  const after = new Map(slots);
  rookeryAssign(next.reverse(), [], size, state);
  assert.deepEqual(slots, after);
});

test("a direct Sessions visit uses the same slot and badge as rail and chat through theme changes", async t => {
  const {portrait, sessionPerson, setPortraitTheme, updatePortraits} =
    await import("../src/rookery/conversations_ui/portraits.mjs");
  const tiles = [];
  function element() {
    return {
      children: [], dataset: {}, classList: {toggle() {}},
      append(child) { this.children.push(child); },
      querySelector(selector) { return this.children.find(child => child.className === selector.slice(1)); },
      setAttribute(key, value) { this[key] = value; },
      getAttribute(key) { return this[key] ?? null; },
    };
  }
  const logo = element();
  global.document = {createElement: element, querySelectorAll: s => s === ".av" ? tiles : [], querySelector: () => logo};
  t.after(() => { delete global.document; });
  const roster = [];
  for (let i = 0; roster.length < 2; i++) {
    const session = {node: "host", provider: "codex", id: String(i), name: "Twin", online: true};
    if (rookeryVariant(sessionPerson(session).id, 8) === 0) roster.push(session);
  }
  const rows = roster.map(s => portrait(sessionPerson(s)));
  tiles.push(...rows);
  updatePortraits(roster);
  assert.notEqual(rows[0].querySelector(".a").src, rows[1].querySelector(".a").src);
  const target = roster[1];
  const rail = portrait(sessionPerson(target));
  assert.equal(rail.href, "#/session/" + encodeURIComponent(sessionPerson(target).id));
  assert.match(rail.getAttribute("aria-label"), /View profile for Twin/);
  const chat = portrait({id: `host/codex:${target.id}`, host: "host", provider: "codex", name: "Twin"});
  tiles.push(rail, chat);
  for (const theme of ["corvids-vibrant", "emblems"]) {
    setPortraitTheme(theme);
    const src = rows[1].querySelector(".a").src;
    assert.ok(src.startsWith("/themes/" + theme + "/64/"));
    assert.notEqual(src, rows[0].querySelector(".a").src);
    for (const view of [rows[1], rail, chat]) {
      assert.equal(view.querySelector(".a").src, src);
      assert.equal(view.querySelector(".b").src, "/themes/badges/codex.svg");
    }
  }
});

test("avatar and visible name share a single full-key profile link", async t => {
  const {namedPortrait} = await import("../src/rookery/conversations_ui/portraits.mjs");
  const element = tag => ({
    tag, children: [], dataset: {}, append(...nodes) { this.children.push(...nodes); },
    setAttribute(key, value) { this[key] = value; },
  });
  global.document = {createElement: element};
  t.after(() => { delete global.document; });
  const a = {name: "Twins", provider: "codex", host: "host", id: "host/codex:00000000-0000-4000-8000-000000000001"};
  const b = {...a, id: "host/codex:00000000-0000-4000-8000-000000000002"};
  const descendants = node => [node, ...node.children.flatMap(descendants)];
  for (const person of [a, b]) {
    const link = namedPortrait(person, "Codex · host");
    assert.equal(link.href, "#/session/" + encodeURIComponent(person.id));
    const nodes = descendants(link);
    assert.deepEqual(nodes.filter(n => n.tag === "a" || n.tag === "button"), [link]);
    assert.ok(nodes.some(n => n.className === "av" && n.dataset.id === person.id));
    assert.ok(nodes.some(n => n.className === "profile-name" && n.textContent === person.name));
  }
  assert.equal(namedPortrait({id:"hub", system:true}).tag, "span");
});

test("nest variants follow first heartbeat and node name, across display orders and reloads", async () => {
  const {assignNestSlots} = await import("../src/rookery/conversations_ui/portraits.mjs");
  const nodes = [
    {node:"z", first_heartbeat:null}, {node:"b", first_heartbeat:5}, {node:"a", first_heartbeat:5},
    {node:"delta", first_heartbeat:6}, {node:"epsilon", first_heartbeat:7}, {node:"old", first_heartbeat:0},
    {node:"y"}, {node:"m", first_heartbeat:11}, {node:"f", first_heartbeat:10},
  ];
  const expected = new Map(["old","a","b","delta","epsilon","f","m","y","z"].map((n, i) => [n, i % 8]));
  assert.deepEqual(assignNestSlots(nodes), expected);
  assert.deepEqual(assignNestSlots([...nodes].reverse()), expected);
  assert.equal(new Set(assignNestSlots(nodes.slice(1)).values()).size, 8);
});

test("direct nest identity and list images share a slot and switch art with the theme", async t => {
  const {nestPortrait, setNestRoster, setPortraitTheme} = await import("../src/rookery/conversations_ui/portraits.mjs");
  const images = [];
  function element() {
    return {dataset:{}, children:[], append(n) { this.children.push(n); },
      setAttribute(k,v) { this[k] = v; }, getAttribute(k) { return this[k] == null ? null : String(this[k]); }};
  }
  const logo = element();
  global.document = {createElement:element, querySelectorAll:s => s === "img[data-nest]" ? images : [], querySelector:() => logo};
  t.after(() => { delete global.document; });
  setPortraitTheme("corvids-vibrant");
  setNestRoster([]);
  const large = nestPortrait("beta", 128).children[0];
  images.push(large);
  assert.equal(large.hidden, true);
  setNestRoster([{node:"beta", first_heartbeat:20},{node:"alpha", first_heartbeat:10}]);
  const small = nestPortrait("beta").children[0];
  images.push(small);
  for (const [theme, art] of [["corvids-vibrant","corvids-vibrant"],["corvids-photo","corvids-photo"],["robots","corvids-photo"]]) {
    setPortraitTheme(theme);
    assert.equal(large.hidden, false);
    assert.equal(large.src, "/themes/" + art + "/128/nest-pine.webp");
    assert.equal(small.src, "/themes/" + art + "/64/nest-pine.webp");
    assert.equal(small.srcset, small.src + " 1x, " + large.src + " 2x");
  }
  setNestRoster([{node:"beta", first_heartbeat:20}]);
  assert.match(large.src, /nest-oak\.webp$/);
});
