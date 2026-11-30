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
