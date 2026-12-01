const assert = require("node:assert/strict");
const test = require("node:test");

function storage() {
  const values = new Map();
  return {getItem: key => values.get(key), setItem: (key, value) => values.set(key, value), removeItem:key => values.delete(key)};
}

function environment(t) {
  // Exercise different flock configurations reproducibly.
  let seed = 41;
  t.mock.method(Math, "random", () => {
    seed = (1664525 * seed + 1013904223) >>> 0;
    return seed / 2 ** 32;
  });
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
  const logo = {addEventListener(_, cb) { this.click = cb; }};
  const globals = {
    innerWidth:1440, innerHeight:920,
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
    active, select, logo, advance(ms) { now += ms; },
    reload() { performance.timeOrigin += now; now = 0; },
    finish() { assert.ok(pending.delay >= 4000 && pending.delay <= 6000); pending.cb(); },
    reduce(value) { motion.matches = value; listeners.forEach(cb => cb()); },
  };
}
let generation = 0;
const page = () => import("../src/rookery/conversations_ui/flight.mjs?page=" + ++generation);

test("page load and logo fly a curved flock, reinitializing the same document does not", async t => {
  const env = environment(t);
  localStorage.setItem("rookery.flight", "first");
  const {initializeFlight, observeCaws} = await page();
  initializeFlight(env.select, env.logo);
  assert.equal(env.select.value, "load");
  assert.equal(localStorage.getItem("rookery.flight"), "load");
  env.logo.click();
  assert.equal(env.active.length, 1);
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
    const frames = bird.animations[0].frames.map(frame => frame.transform.match(/-?[\d.]+/g).map(Number));
    assert.ok(frames.length > 10);
    assert.ok(frames.every(([, , angle, , scale]) => Math.abs(angle) <= 25 && scale >= .799 && scale <= 1.151));
    assert.ok(Math.max(...frames.map(f => f[4])) - Math.min(...frames.map(f => f[4])) > .1);
    assert.ok(new Set(frames.map(f => f[2])).size > 2);
    assert.ok(frames[0][0] < 0 || frames[0][0] > innerWidth);
    const [endX, endY] = frames.at(-1);
    assert.ok(endX < 0 || endX > innerWidth || endY < 0);
    assert.ok(frames.some(([x,y]) => x > innerWidth*.2 && x < innerWidth*.8 && y > innerHeight*.2 && y < innerHeight*.8));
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
  initializeFlight(env.select, env.logo); // Tab navigation stays in the same document.
  assert.deepEqual(env.active, []);
  env.logo.click();
  assert.equal(env.active.length, 1);
  env.finish();
  (await page()).initializeFlight(env.select, env.logo);
  assert.equal(env.active.length, 1);
});

test("storage failure still allows page and logo flights; reduced motion and off suppress flight", async t => {
  const env = environment(t);
  env.reduce(true);
  (await page()).initializeFlight(env.select, env.logo);
  assert.deepEqual(env.active, []);
  env.reduce(false);
  localStorage.setItem("rookery.flight", "off");
  (await page()).initializeFlight(env.select, env.logo);
  assert.equal(env.select.value, "off");
  env.logo.click();
  assert.deepEqual(env.active, []);
  const denied = () => { throw Error("Storage denied"); };
  global.localStorage = global.sessionStorage = {getItem:denied, setItem:denied};
  const api = await page();
  api.initializeFlight(env.select, env.logo);
  assert.equal(env.active.length, 1);
  env.reduce(true);
  env.logo.click();
  assert.deepEqual(env.active, []);
  env.reduce(false);
  api.initializeFlight(env.select, env.logo);
  assert.deepEqual(env.active, []);
  env.select.value = "load-and-caws"; env.select.change();
  api.observeCaws(0); api.observeCaws(1);
  assert.equal(env.active.length, 1);
  env.select.value = "off"; env.select.change();
  assert.deepEqual(env.active, []);
});

test("only newer observed caws trigger singles, with one minute between live flights", async t => {
  const env = environment(t);
  sessionStorage.setItem("rookery.flight.played", "1");
  const api = await page();
  api.initializeFlight(env.select, env.logo);
  env.finish();
  assert.equal(sessionStorage.getItem("rookery.flight.played"), undefined);
  api.observeCaws(null); api.observeCaws(8);
  env.select.value = "load-and-caws"; env.select.change();
  assert.equal(localStorage.getItem("rookery.flight"), "load-and-caws");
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
  initial.initializeFlight(env.select, env.logo);
  assert.equal(localStorage.getItem("rookery.flight"), "load-and-caws");
  env.finish();
  initial.observeCaws(1); initial.observeCaws(2);
  assert.equal(env.active.length, 1);
  env.finish();
  env.advance(45000);
  env.reload();
  const next = await page();
  next.initializeFlight(env.select, env.logo);
  env.finish();
  next.observeCaws(2); next.observeCaws(3);
  assert.deepEqual(env.active, []);
  env.advance(15000);
  next.observeCaws(4);
  assert.equal(env.active[0].children.length, 1);
});
