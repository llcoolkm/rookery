const assert = require("node:assert/strict");
const test = require("node:test");
const ordering = import("../src/rookery/conversations_ui/ordering.mjs");

test("sessions and online rail sort by latest change, then name and ID", async () => {
  const {byRecentChange} = await ordering;
  const sessions = [
    {id: "a", name: "Beta", status_since: 10, online: true},
    {id: "c", name: "Alpha", status_since: 10, online: true},
    {id: "b", name: "Alpha", status_since: 10, online: true},
    {id: "d", name: "Old", status_since: 0, online: true},
    {id: "e", name: "Missing", status_since: null, online: true},
    {id: "f", name: "Offline", status_since: 30, online: false},
  ];
  const ids = rows => rows.slice().sort(byRecentChange).map(row => row.id);
  assert.deepEqual(ids(sessions), ["f", "b", "c", "a", "d", "e"]);
  assert.deepEqual(ids(sessions.filter(s => s.online)), ["b", "c", "a", "d", "e"]);
  sessions[0].status_since = 40;
  assert.equal(ids(sessions)[0], "a");
});

test("pair heading and chat alignment stay fixed across direction or name changes", async () => {
  const {orderedPair} = await ordering;
  const one = {id: "n/claude:a", name: "Zeta"};
  const two = {id: "n/codex:b", name: "Alpha"};
  assert.deepEqual(orderedPair({sender: one, recipient: two}), [one, two]);
  two.name = "Renamed";
  assert.deepEqual(orderedPair({sender: two, recipient: one}), [one, two]);
});

test("nest filters combine with offline visibility and survive a new roster snapshot", async () => {
  const {nestView} = await ordering;
  const selected = new Set(["a", "b"]);
  const roster = [
    {node:"a", id:"1", online:true, status_since:1},
    {node:"a", id:"2", online:false, status_since:2},
    {node:"b", id:"3", online:true, status_since:3},
    {node:"c", id:"4", online:true, status_since:4},
  ];
  const online = nestView(roster, selected, false);
  assert.deepEqual(online.visible.map(s => s.id), ["3", "1"]);
  assert.deepEqual(online.totals.get("a"), {online:1,total:2});
  assert.deepEqual(online.totals.get("c"), {online:1,total:1});
  const all = nestView(roster, selected, true);
  assert.deepEqual(all.visible.map(s => s.id), ["3", "2", "1"]);
  assert.deepEqual(all.totals, online.totals);

  const refreshed = [roster[1], roster[3]];
  assert.deepEqual(nestView(refreshed, selected, false).visible, []);
  assert.deepEqual(nestView(refreshed, selected, true).visible, [roster[1]]);
  assert.deepEqual(nestView(refreshed, selected, false).totals.get("b"), {online:0,total:0});
  assert.deepEqual([...selected], ["a","b"]);
  selected.clear();
  assert.deepEqual(nestView(refreshed, selected, false).visible, [roster[3]]);
});
