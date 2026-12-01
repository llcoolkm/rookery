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
  const {showProfile} = await import("../src/rookery/conversations_ui/profile.mjs");

  function element(tag = "") {
    return {
      tag, children:[], dataset:{},
      append(...nodes) { this.children.push(...nodes); },
      replaceChildren(...nodes) { this.children = nodes; },
      createTHead() { const n = element("thead"); this.append(n); return n; },
      createTBody() { const n = element("tbody"); this.append(n); return n; },
      insertRow() { const n = element("tr"); this.append(n); return n; },
      setAttribute(key, value) { this[key] = value; }, getAttribute(key) { return this[key]; },
      addEventListener() {},
    };
  }
  const dom = Object.fromEntries(["#profile-view", "#profile-feedback", "#profile-content", "#logo"].map(id => [id, element()]));
  global.document = {querySelector:id => dom[id], querySelectorAll:() => [], createElement:element};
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
    ["profile-card profile-identity", "profile-stats", "profile-activity", "profile-recent", "profile-partners"]);
  const elements = all(dom["#profile-content"]);
  assert.deepEqual(elements.filter(n => n.tag === "h3").map(n => n.textContent),
    ["Caws", "Daily activity", "Recent caws", "Frequent partners"]);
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
  data.session.online = true;
  await showProfile(key);
  assert.ok(all(dom["#profile-content"]).some(n => n.tag === "dt" && n.textContent === "Status since"));
  const partnerRow = all(dom["#profile-content"]).find(n => n.className === "profile-partner");
  const [partnerProfile, conversation] = partnerRow.children;
  assert.equal(partnerProfile.href, "#/session/" + encodeURIComponent(partner.id));
  assert.ok(all(partnerProfile).some(n => n.textContent === "Partner"));
  assert.ok(all(partnerProfile).some(n => n.className === "av"));
  assert.equal(conversation.href, "#/conversation/" + pairId);
  assert.deepEqual(all(partnerRow).filter(n => n.tag === "a"), [partnerProfile, conversation]);
  global.fetch = async () => ({status:404});
  await showProfile(key);
  assert.equal(dom["#profile-feedback"].textContent, "Session not found.");
  assert.deepEqual(dom["#profile-content"].children, []);
});
