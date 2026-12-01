const assert = require("node:assert/strict");
const test = require("node:test");

test("Nests overview and detail routes reject invalid node names", async () => {
  const {dashboardRoute} = await import("../src/rookery/conversations_ui/routing.mjs");
  assert.deepEqual(dashboardRoute("#nests"), {view:"nests"});
  assert.deepEqual(dashboardRoute("#nest/north-2"), {view:"nest", node:"north-2"});
  for (const tail of ["", "North", "north/east", "%GG", "x".repeat(33)]) {
    assert.deepEqual(dashboardRoute("#nest/" + tail), {view:"missing", message:"Nest not found."});
  }
});

test("nest chips distinguish helper health from session count, including zero rooks", async t => {
  global.window = global;
  t.after(() => { delete global.window; });
  const {nestChipState, intervalLabel} = await import("../src/rookery/conversations_ui/nests.mjs");
  const count = {online:0, total:3};
  assert.deepEqual(nestChipState({connected:true}, count), {state:"up", summary:"0/3 online", text:"Connected · 0/3 online"});
  assert.deepEqual(nestChipState({connected:true}, {online:0,total:0}), {state:"up", summary:"0 rooks", text:"Connected · 0 rooks"});
  for (const [reason,label] of [["lost","Connection lost"],["asleep","Asleep"],["stopped","Clean stop"],["unknown","Reason unknown"]]) {
    const node = {connected:false, last_seen:480, reason};
    const state = ["asleep","stopped"].includes(reason) ? reason : "down";
    assert.deepEqual(nestChipState(node, count, 11280), {state, summary:state + " · 3h", text:"Helper down · " + label + " · last seen 3h ago · 0/3 online"});
    assert.equal(intervalLabel({state:"down", reason}), "Down · " + label);
  }
  assert.equal(intervalLabel({state:"unknown", reason:"hub_down"}), "Hub unavailable");
  assert.equal(intervalLabel({state:"unknown"}), "Unobserved");
  assert.equal(intervalLabel({state:"up"}), "Connected");
  assert.deepEqual(nestChipState(null, count), {state:"unknown", summary:"0/3 online", text:"Helper unknown · 0/3 online"});
});
