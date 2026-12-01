const assert = require("node:assert/strict");
const test = require("node:test");

function storage() {
  const values = new Map();
  return {getItem: key => values.get(key), setItem: (key, value) => values.set(key, value)};
}

function environment(t) {
  let now = 0, pending, listeners = [];
  const active = [];
  function element(tag) {
    return {
      tag, children:[], animations:[], attrs:{},
      append(...children) { this.children.push(...children); },
      setAttribute(key, value) { this.attrs[key] = value; },
      animate(frames, options) {
        this.animations.push({frames, options, cancel() { this.cancelled = true; }});
      },
      getAnimations() { return this.animations.concat(this.children.flatMap(child => child.getAnimations())); },
      remove() { active.splice(active.indexOf(this), 1); },
    };
  }
  const motion = {matches:false, addEventListener(type, cb) { listeners.push(cb); }};
  const select = {value:"", addEventListener(_, cb) { this.change = cb; }};
  const globals = {
    sessionStorage:storage(), localStorage:storage(), performance:{timeOrigin:1700000000000, now:() => now},
    matchMedia:() => motion,
    document:{createElement:element, createElementNS:(_,tag) => element(tag), body:{append:node => active.push(node)}},
    setTimeout(cb, delay) { pending = {cb, delay}; return 1; }, clearTimeout() { pending = null; },
  };
  for (const [key, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(global, key);
    Object.defineProperty(global, key, {value, configurable:true, writable:true});
    t.after(() => { if (original) Object.defineProperty(global, key, original); else delete global[key]; });
  }
  return {
    active, select, advance(ms) { now += ms; },
    reload() { performance.timeOrigin += now; now = 0; },
    finish() { assert.ok(pending.delay >= 2500 && pending.delay <= 3500); pending.cb(); },
    reduce(value) { motion.matches = value; listeners.forEach(cb => cb()); },
  };
}
let generation = 0;
const page = () => import("../src/rookery/conversations_ui/flight.mjs?page=" + ++generation);

test("first flock is decorative, removed with its animations, and remembered across reloads", async t => {
  const env = environment(t);
  const {initializeFlight, observeCaws} = await page();
  initializeFlight(env.select);
  assert.equal(env.select.value, "first");
  const [layer] = env.active;
  assert.equal(layer.attrs["aria-hidden"], "true");
  assert.ok(layer.children.length >= 5 && layer.children.length <= 9);
  for (const bird of layer.children) {
    assert.ok(bird.attrs.width >= 34 && bird.attrs.width <= 56);
    const [drift] = bird.children;
    const [body, wings] = drift.children;
    assert.equal(body.tag, "path");
    assert.equal(body.getAnimations().length, 0);
    assert.deepEqual(wings.children.map(path => path.tag), ["path", "path"]);
    assert.notEqual(wings.children[0].attrs.d, wings.children[1].attrs.d);
    for (const move of [...bird.animations, ...drift.animations]) {
      assert.ok(move.frames.every(frame => frame.transform.startsWith("translate")));
    }
    const [flap] = wings.animations;
    assert.ok(flap.frames.every(frame => frame.transform.includes("scaleY(")));
    assert.ok(flap.options.duration >= 220 && flap.options.duration <= 340);
  }
  const animations = layer.getAnimations();
  assert.equal(animations.length, layer.children.length * 3);
  assert.ok(animations.flatMap(a => a.frames).every(frame => Object.keys(frame).join() === "transform"));
  env.finish();
  assert.deepEqual(env.active, []);
  assert.ok(animations.every(animation => animation.cancelled));
  observeCaws(1); observeCaws(2);
  assert.deepEqual(env.active, []);
  (await page()).initializeFlight(env.select);
  assert.deepEqual(env.active, []);
});

test("storage failure plays at most once per page; reduced motion and off suppress or cancel flight", async t => {
  const env = environment(t);
  env.reduce(true);
  (await page()).initializeFlight(env.select);
  assert.deepEqual(env.active, []);
  env.reduce(false);
  localStorage.setItem("rookery.flight", "off");
  (await page()).initializeFlight(env.select);
  assert.equal(env.select.value, "off");
  assert.deepEqual(env.active, []);
  const denied = () => { throw Error("Storage denied"); };
  global.localStorage = global.sessionStorage = {getItem:denied, setItem:denied};
  const api = await page();
  api.initializeFlight(env.select);
  assert.equal(env.active.length, 1);
  env.reduce(true);
  assert.deepEqual(env.active, []);
  env.reduce(false);
  api.initializeFlight(env.select);
  assert.deepEqual(env.active, []);
  env.select.value = "on"; env.select.change();
  api.observeCaws(0); api.observeCaws(1);
  assert.equal(env.active.length, 1);
  env.select.value = "off"; env.select.change();
  assert.deepEqual(env.active, []);
});

test("only newer observed caws trigger singles, with one minute between live flights", async t => {
  const env = environment(t);
  sessionStorage.setItem("rookery.flight.played", "1");
  const api = await page();
  api.initializeFlight(env.select);
  api.observeCaws(null); api.observeCaws(8);
  env.select.value = "on"; env.select.change();
  assert.equal(localStorage.getItem("rookery.flight"), "on");
  api.observeCaws(8); api.observeCaws(7); api.observeCaws("9");
  assert.deepEqual(env.active, []);
  api.observeCaws(9);
  assert.equal(env.active[0].children.length, 1);
  env.finish();
  env.advance(59999);
  api.observeCaws(10);
  assert.deepEqual(env.active, []);
  env.advance(1);
  api.observeCaws(10); api.observeCaws(8);
  assert.deepEqual(env.active, []);
  api.observeCaws(12);
  assert.equal(env.active[0].children.length, 1);
  env.reduce(true);
  env.advance(60000);
  api.observeCaws(13);
  assert.deepEqual(env.active, []);
});

test("refreshing the tab preserves the remaining live cooldown", async t => {
  const env = environment(t);
  localStorage.setItem("rookery.flight", "on");
  sessionStorage.setItem("rookery.flight.played", "1");
  const initial = await page();
  initial.initializeFlight(env.select);
  initial.observeCaws(1); initial.observeCaws(2);
  assert.equal(env.active.length, 1);
  env.finish();
  env.advance(45000);
  env.reload();
  const next = await page();
  next.initializeFlight(env.select);
  next.observeCaws(2); next.observeCaws(3);
  assert.deepEqual(env.active, []);
  env.advance(15000);
  next.observeCaws(4);
  assert.equal(env.active[0].children.length, 1);
});
