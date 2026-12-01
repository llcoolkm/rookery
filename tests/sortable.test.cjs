const assert = require("node:assert/strict");
const test = require("node:test");
const {pathToFileURL} = require("node:url");
const path = require("node:path");

function element(textContent = "") {
  return {
    textContent, children:[], attrs:{},
    append(child) { this.children.push(child); },
    replaceChildren(...children) { this.children = children; },
    setAttribute(name, value) { this.attrs[name] = value; },
    addEventListener(name, fn) { this[name] = fn; },
  };
}

test("table sorts raw values, cycles to default, and restores a refreshed or reloaded selection", async t => {
  const url = pathToFileURL(path.resolve(__dirname, "../src/rookery/conversations_ui/sortable.mjs"));
  const {sortableTable, statusRank} = await import(url);
  const values = new Map();
  global.document = {createElement:() => element()};
  global.localStorage = {getItem:k => values.get(k), setItem:(k,v) => values.set(k,v), removeItem:k => values.delete(k)};
  t.after(() => { delete global.document; delete global.localStorage; });

  function setup(factory = sortableTable) {
    const header = element(), body = element();
    header.replaceChildren(...["Count", "Seen", "Status", "Name"].map(element));
    const set = factory("fixture", header, body);
    return {set, click:i => header.children[i].children[0].click(), order:() => body.children,
      state:i => header.children[i].attrs["aria-sort"]};
  }
  const input = [
    {row:"b", values:[12, 1767225600, statusRank("busy"), "Nest 12"]},
    {row:"a", values:[2, 1704067200, statusRank("idle"), "Nest 2"]},
    {row:"c", values:[2, null, statusRank("waiting"), "Nest 3"]},
  ];
  assert.deepEqual(["waiting","busy","idle","unknown","offline"].map(statusRank), [0,1,2,3,4]);
  const table = setup();
  table.set(input);
  assert.deepEqual(table.order(), ["b","a","c"]);
  table.click(0);
  assert.equal(table.state(0), "ascending");
  assert.deepEqual(table.order(), ["a","c","b"]);
  table.click(0);
  assert.deepEqual(table.order(), ["b","a","c"]); // The tie retains default order even when descending.
  assert.equal(table.state(0), "descending");
  table.click(0);
  assert.equal(table.state(0), "none");
  assert.deepEqual(table.order(), ["b","a","c"]);
  assert.equal(values.size, 0);
  table.click(1);
  assert.deepEqual(table.order(), ["a","b","c"]);
  table.click(1);
  assert.deepEqual(table.order(), ["b","a","c"]); // Missing timestamp stays last.
  table.click(3);
  assert.deepEqual(table.order(), ["a","c","b"]);
  table.click(2);
  assert.deepEqual(table.order(), ["c","b","a"]);
  assert.equal(table.state(3), "none");
  const refreshed = [...input, {row:"d", values:[10, 1609459200, statusRank("offline"), "Nest 1"]}];
  table.set(refreshed);
  assert.deepEqual(table.order(), ["c","b","a","d"]);
  const reload = setup((await import(url + "?reload")).sortableTable);
  reload.set(refreshed.filter(r => r.row !== "c"));
  assert.deepEqual(reload.order(), ["b","a","d"]);
  assert.equal(reload.state(2), "ascending");
  global.localStorage.setItem = () => { throw Error("denied"); };
  reload.click(2);
  assert.deepEqual(reload.order(), ["d","a","b"]);
});
