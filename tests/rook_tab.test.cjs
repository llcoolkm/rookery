const assert = require("node:assert/strict");
const test = require("node:test");
const routing = import("../src/rookery/conversations_ui/routing.mjs");
const session = (n, since, online = true) => ({
  node:"farm", provider:"codex", id:"00000000-0000-4000-8000-" + String(n).padStart(12, "0"),
  name:"Test " + n, status_since:since, online,
});
const keyOf = row => row.node + "/" + row.provider + ":" + row.id;

test("Caws, Flock, Rook and existing profile links resolve", async () => {
  const {dashboardRoute} = await routing;
  const key = keyOf(session(1, 0));
  assert.deepEqual(dashboardRoute("#conversations"), {view:"conversations"});
  assert.deepEqual(dashboardRoute("#sessions"), {view:"sessions"});
  assert.deepEqual(dashboardRoute("#rook"), {view:"rook"});
  for (const prefix of ["#/session/", "#profile/", "#/profile/"]) {
    for (const address of [key, encodeURIComponent(key)]) {
      assert.deepEqual(dashboardRoute(prefix + address), {view:"profile", key});
    }
  }
});

test("Rook reopens a saved historical profile without a directory lookup", async () => {
  const {openRook} = await routing;
  const key = keyOf(session(1, 0, false));
  const result = await openRook(key, () => assert.fail("unexpected roster fetch"), async target => {
    assert.equal(target, key);
    return "loaded";
  });
  assert.deepEqual(result, {status:"loaded", key});
});

test("a missing or invalid saved profile falls back to the latest online peer", async () => {
  const {openRook} = await routing;
  const stale = keyOf(session(1, 0));
  const recent = session(2, 20);
  const roster = [session(1, 80), session(3, 10), session(4, 90, false), recent];
  const visits = [];
  const result = await openRook(stale, async () => roster, async key => {
    visits.push(key);
    return key === stale ? "missing" : "loaded";
  });
  assert.deepEqual(visits, [stale, keyOf(recent)]);
  assert.deepEqual(result, {status:"loaded", key:keyOf(recent)});
  for (const saved of [null, "broken key"]) {
    const fallback = await openRook(saved, async () => [recent], async key => {
      assert.equal(key, keyOf(recent));
      return "loaded";
    });
    assert.equal(fallback.key, keyOf(recent));
  }
});

test("the empty state requires no available profile; transient errors keep the saved choice", async () => {
  const {openRook} = await routing;
  const key = keyOf(session(1, 0));
  assert.deepEqual(await openRook(null, async () => [session(8, 200, false)], () => assert.fail()), {status:"empty"});
  assert.deepEqual(await openRook(key, async () => [], async () => "missing"), {status:"empty"});
  assert.deepEqual(await openRook(key, () => assert.fail(), async () => undefined), {status:undefined, key});
  await assert.rejects(openRook(null, async () => { throw Error("offline"); }, () => assert.fail()), /offline/);
});

test("the browser remembers the current profile when storage is disabled or read-only", async () => {
  const {lastViewedProfile} = await routing;
  const disabled = lastViewedProfile(() => { throw Error("blocked"); });
  assert.equal(disabled.get(), null);
  disabled.set("current");
  assert.equal(disabled.get(), "current");

  const storage = {
    getItem:() => "stale",
    setItem() { throw Error("quota"); },
    removeItem() { throw Error("denied"); },
  };
  const saved = lastViewedProfile(() => storage);
  assert.equal(saved.get(), "stale");
  saved.set(null);
  assert.equal(saved.get(), null);
  saved.set("new");
  assert.equal(saved.get(), "new");
});
