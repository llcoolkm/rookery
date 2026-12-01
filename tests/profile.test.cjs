const assert = require("node:assert/strict");
const test = require("node:test");

test("dashboard routes recognize full keys, pair links and malformed hashes", async () => {
  const {dashboardRoute} = await import("../src/rookery/conversations_ui/routing.mjs");
  const id = "00000000-0000-4000-8000-000000000001";
  const key = "test-host/test_provider:" + id;
  for (const address of [key, encodeURIComponent(key)]) {
    for (const prefix of ["#/session/", "#profile/", "#/profile/"]) {
      assert.deepEqual(dashboardRoute(prefix + address), {view:"profile", key});
    }
  }
  assert.deepEqual(dashboardRoute("#/conversation/" + id + "/" + id), {view:"conversations", pair:[id,id]});
  assert.deepEqual(dashboardRoute("#sessions"), {view:"sessions"});
  assert.deepEqual(dashboardRoute(""), {view:"conversations"});
  for (const tail of ["", "%GG", key + "%2Fbad", "node%2Fcodex:abc", encodeURIComponent(key).replace("%2F","%252F")]) {
    assert.deepEqual(dashboardRoute("#/session/" + tail), {view:"missing", message:"Session not found."});
  }
  for (const hash of ["#/conversation/123", "#/conversation/" + id + "/bad", "#unexpected"]) {
    assert.equal(dashboardRoute(hash).view, "missing");
  }
});

test("profile renders offline facts and directional outcomes; unknown keys show not found", async t => {
  global.window = global;
  const {showProfile, hideProfile} = await import("../src/rookery/conversations_ui/profile.mjs");

  function element(tag = "") {
    return {
      tag, children:[], dataset:{}, events:{}, classList:{toggle() {}},
      querySelector(selector) { return this.children.find(n => n.className === selector.slice(1)); },
      append(...nodes) { this.children.push(...nodes); },
      replaceChildren(...nodes) { this.children = nodes; },
      createTHead() { const n = element("thead"); this.append(n); return n; },
      createTBody() { const n = element("tbody"); this.append(n); return n; },
      insertRow() { const n = element("tr"); this.append(n); return n; },
      setAttribute(key, value) { this[key] = value; }, getAttribute(key) { return this[key]; },
      addEventListener(name, fn) { this.events[name] = fn; },
    };
  }
  const dom = Object.fromEntries(["#profile-view", "#profile-feedback", "#profile-content", "#logo"].map(id => [id, element()]));
  global.document = {querySelector:id => dom[id], querySelectorAll:() => [], createElement:element, createElementNS:(_,tag) => element(tag)};
  const fetchBefore = global.fetch;
  t.after(() => { delete global.document; delete global.window; global.fetch = fetchBefore; });
  const key = "test/codex:00000000-0000-4000-8000-000000000001";
  const kinds = {total:0, ask:0, reply:0, inform:0};
  const outcomes = {replied:0, submitted:0, expired:0, failed:0, uncertain:2, acknowledged:1, cancelled:3};
  const data = {
    session:{id:key, name:"Reviewer", host:"test", provider:"codex", online:false, status:"unknown", last_seen:100, status_since:90},
    first_seen:50, first_seen_source:"first_message", age_seconds:100,
    sent:kinds, received:kinds, open_asks:{sent:0, received:0},
    outcomes:{sent:outcomes,received:{...outcomes, uncertain:4, cancelled:1}},
    response_time:{samples:0, median_seconds:null}, activity:[], partners:[], recent:[],
  };
  global.fetch = async path => {
    assert.equal(path, "/api/sessions/" + encodeURIComponent(key));
    return {ok:true, json:async () => data};
  };
  function all(node) { return [node, ...node.children.flatMap(all)]; }
  await showProfile(key);
  assert.deepEqual(dom["#profile-content"].children.map(n => n.id || n.className),
    ["profile-card profile-identity", "profile-activity", "profile-stats", "profile-recent", "profile-partners"]);
  const elements = all(dom["#profile-content"]);
  assert.deepEqual(elements.filter(n => n.tag === "h3").map(n => n.textContent),
    ["Activity", "Caws", "Recent caws", "Frequent partners"]);
  assert.ok(elements.some(n => n.className === "profile-recent-list" && n.children[0].textContent === "No caws recorded."));
  const facts = elements.filter(n => n.tag === "dt").map(n => n.textContent);
  assert.ok(facts.includes("Last seen") && facts.includes("First message"));
  assert.ok(!facts.includes("Status since"));
  const rows = elements.filter(n => n.tag === "tr").map(n => n.children.map(cell => String(cell.textContent)));
  assert.deepEqual(rows.find(row => row[0] === "Uncertain"), ["Uncertain", "2", "4"]);
  assert.deepEqual(rows.find(row => row[0] === "Cancelled"), ["Cancelled", "3", "1"]);
  const partner = {id:"other/claude:00000000-0000-4000-8000-000000000002", name:"Partner", provider:"claude", host:"other"};
  const pairId = "00000000-0000-4000-8000-000000000003";
  data.partners = [{session:partner, conversation:pairId, count:5}];
  const {activity} = await import("../src/rookery/conversations_ui/profile.mjs");
  // The viewer API chooses the period from the exact observed history span.
  // Through day 30 it returns daily bars; from day 31 it fills 26 ISO weeks.
  for (const [age, granularity] of [[30,"day"],[31,"calendar"]]) {
    const length = age === 30 ? 31 : 182;
    const start = Date.UTC(2026, 5, 1); // Monday
    const buckets = Array.from({length}, (_,i) => ({
      day:new Date(start + i * 86400000).toISOString().slice(0,10), sent:i % 3, received:i % 5,
    }));
    const chart = all(activity(buckets, granularity, "test-activity"));
    const expected = day => day.day + " UTC: " + day.sent + " sent, " + day.received + " received";
    if (age === 30) {
      assert.ok(chart.some(n => n.textContent === "per day"));
      assert.deepEqual(chart.filter(n => n.tag === "g").map(g => g.children[0].textContent), buckets.map(expected));
    } else {
      const table = chart.find(n => n.className === "calendar-grid");
      const [head,body] = table.children;
      assert.deepEqual(head.children[0].children.slice(1).map(n => n.textContent), Array.from({length:6}, (_, i) => new Intl.DateTimeFormat(undefined,{month:"short",timeZone:"UTC"}).format(Date.UTC(2026,5+i,1))));
      assert.equal(body.children.length, 7);
      assert.ok(body.children.every(row => row.children.length === 27));
      assert.deepEqual(body.children.map(r => r.children[0].children[0].textContent), ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]);
      assert.equal(body.children[1].children[2].title, expected(buckets[8]));
      assert.equal(body.children[1].children[2].children[0].textContent, expected(buckets[8]));
      assert.deepEqual(new Set(chart.filter(n => n.tag === "td").map(n => n.dataset.level)), new Set([0,1,2,3,4]));
      assert.ok(chart.some(n => n.className === "calendar-legend"));
      data.activity = buckets;
      data.activity_granularity = granularity;
    }
  }
  data.session.online = true;
  await showProfile(key);
  assert.ok(all(dom["#profile-content"]).some(n => n.tag === "dt" && n.textContent === "Status since"));
  assert.ok(all(dom["#profile-content"]).some(n => n.className === "calendar-grid"));
  const partnerRow = all(dom["#profile-content"]).find(n => n.className === "profile-partner");
  const [partnerProfile, conversation] = partnerRow.children;
  assert.equal(partnerProfile.href, "#/session/" + encodeURIComponent(partner.id));
  assert.ok(all(partnerProfile).some(n => n.textContent === "Partner"));
  assert.ok(all(partnerProfile).some(n => n.className === "av"));
  assert.equal(conversation.href, "#/conversation/" + pairId);
  assert.deepEqual(all(partnerRow).filter(n => n.tag === "a"), [partnerProfile, conversation]);
  const {setPortraitTheme, updatePortraits} = await import("../src/rookery/conversations_ui/portraits.mjs");
  const {callCredits} = await import("../src/rookery/conversations_ui/calls.mjs");
  const rendered = () => all(dom["#profile-content"]);
  global.document.querySelectorAll = selector => selector === ".av" ? rendered().filter(n => n.className === "av") : [];
  const audio = [];
  global.Audio = class {
    constructor(url) { this.url = url; this.events = {}; audio.push(this); }
    play() { this.played = true; return Promise.resolve(); }
    pause() { this.paused = true; }
    addEventListener(name, fn) { this.events[name] = fn; }
  };
  t.after(() => { delete global.Audio; });
  const image = rendered().find(n => n.className === "av").querySelector(".a");
  const call = () => rendered().find(n => n.className === "species-call");
  const button = () => rendered().find(n => n.className === "call-button");
  const click = () => button().events.click();
  updatePortraits(); // Direct profile before the initial online roster.
  assert.ok(call().hidden);
  assert.match(image.src, /unknown.webp$/);
  // A prior online identity that hashes to the same slot gets it first.
  const hash = global.rookeryVariant(key, 8);
  let i = 0;
  while (global.rookeryVariant("first/codex:" + i, 8) !== hash) i++;
  updatePortraits([{node:"first",provider:"codex",id:String(i),online:true}]);
  const species = image.src.split("/").pop().split(".")[0];
  assert.notEqual(species, global.ROOKERY_THEMES["corvids-vibrant"].variants[hash]);
  assert.equal(button()["aria-label"], "Play " + species + " call");
  assert.equal(call().children[0].href, callCredits[species].url);
  assert.equal(call().children[0].textContent, "Call: " + callCredits[species].recordist + " · " + callCredits[species].license);
  assert.equal(button().children[0].className, "av");
  assert.equal(audio.length, 0);
  click();
  assert.equal(audio[0].url, "/calls/" + species + ".ogg");
  assert.ok(audio[0].played);
  assert.equal(button().dataset.playing, "true");
  assert.equal(button()["aria-label"], "Stop " + species + " call");
  click();
  assert.ok(audio[0].paused);
  click();
  setPortraitTheme("corvids-photo");
  assert.ok(audio[1].paused);
  assert.equal(button()["aria-label"], "Play " + species + " call");
  for (const theme of ["robots","fruit","emblems","humans-tile"]) {
    setPortraitTheme(theme);
    assert.ok(call().hidden);
    assert.equal(button(), undefined);
  }
  setPortraitTheme("corvids-vibrant");
  click();
  audio[2].events.ended();
  assert.equal(button()["aria-label"], "Play " + species + " call");
  click();
  hideProfile();
  assert.ok(audio[3].paused);
  data.session.id = "hub";
  await showProfile(key);
  assert.ok(call().hidden);
  assert.equal(audio.length, 4);
  global.fetch = async () => ({status:404});
  await showProfile(key);
  assert.equal(dom["#profile-feedback"].textContent, "Session not found.");
  assert.deepEqual(dom["#profile-content"].children, []);
});
