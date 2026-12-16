// Exercises core/browser_backup/index.html without a browser: the component's
// script runs against a fake window, document and localStorage.
//
//   node tests/test_browser_backup.js
//
// It checks the protocol the app relies on (see the comment at the top of
// index.html): what the browser holds is reported at sign-in and before any
// write; nothing is written until Python has merged the report; a save is
// written when its stamp changes, and only trouble is reported back; a save from
// another tab is reported instead of replaced, however many tabs are open, and at
// once where the browser tells of it; a tab that only looks on writes nothing; a
// save that another tab has replaced is written again; a coder who signs out is
// told when the last answer is stored; saves for other data are left alone; and
// nothing throws when storage is blocked or full. What merging means is Python's
// business (core/storage.py); here the tabs' "Python side" is played by a few
// lines that add up answers.
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const htmlPath = process.argv[2] || path.join(__dirname, "..", "core", "browser_backup", "index.html");
const script = fs.readFileSync(htmlPath, "utf8").match(/<script>([\s\S]*?)<\/script>/)[1];

function makeStorage(options = {}) {
  const data = new Map();
  const windows = [];   // the listeners of every open page, for the browser's "storage" events
  let writes = 0;
  const guard = () => { if (options.blocked) { throw new Error("SecurityError"); } };
  return {
    data, options, windows,
    get writes() { return writes; },
    api: {
      get length() { guard(); return data.size; },
      key(i) { guard(); return [...data.keys()][i]; },
      getItem(key) { guard(); return data.has(key) ? data.get(key) : null; },
      setItem(key, value) {
        guard();
        if ((options.full || (options.fullFor && options.fullFor(key))) && !key.startsWith("__")) {
          throw Object.assign(new Error("full"), { name: "QuotaExceededError" });
        }
        if (!key.startsWith("__")) { writes += 1; }  // the availability probe is not a save
        data.set(key, String(value));
      },
      removeItem(key) { guard(); data.delete(key); },
    },
  };
}

// One component instance in one page session = one fresh run of the script.
function openPage(storage) {
  const sent = [], listeners = {}, saves = [];
  const status = { textContent: "", className: "" };
  const window = {
    localStorage: Object.create(storage.api, {
      length: { get: () => storage.api.length },
      // With the option "events", a write that changes something is told to every other page, as browsers do.
      setItem: { value(key, value) {
        const before = storage.api.getItem(key);
        storage.api.setItem(key, value);
        if (/::save::/.test(key) && !/::prev$/.test(key)) { saves.push(String(value)); }
        if (storage.options.events && before !== String(value)) {
          for (const other of storage.windows) { if (other !== listeners) { other.storage({ key, oldValue: before, newValue: String(value) }); } }
        }
      } },
    }),
    parent: { postMessage(message) { sent.push(message); } },
    addEventListener(type, fn) { listeners[type] = fn; },
  };
  vm.runInNewContext(script, { window, document: { getElementById() { return status; }, body: { scrollHeight: 20 } } });
  storage.windows.push(listeners);
  return {
    sent, status, saves, raw: (event) => listeners.message(event), tell: (event) => listeners.storage(event),
    render(args) { listeners.message({ data: { type: "streamlit:render", args } }); },
    values() { return sent.filter((m) => m.type === "streamlit:setComponentValue").map((m) => m.value); },
    last() { const all = this.values(); return all[all.length - 1]; },
  };
}

let failures = 0;
function check(condition, message) {
  console.log(`  [${condition ? "ok" : "FAIL"}] ${message}`);
  if (!condition) { failures += 1; }
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const NS = "fomc_member_stance_meetings_v1";
const KEY = NS + "::save::ann_lee::v1";
const PREV = KEY + "::prev";
const save = (extra) => Object.assign({
  ns: NS, slug: "ann_lee", nonce: "n1", version: "v1", coder_name: "Ann Lee", payload: null, stamp: null, taken: "", held: false,
  ok_text: "Backed up", idle_text: "idle", blocked_text: "blocked", fail_text: "failed", foreign_text: "other tab",
}, extra);
const body = (value) => { const { id, ...rest } = value; return rest; };

// --- the sign-in page ------------------------------------------------------------
let storage = makeStorage();
let page = openPage(storage);
check(page.sent[0].type === "streamlit:componentReady" && page.sent[0].isStreamlitMessage === true, "announces itself to Streamlit");
page.raw({ data: null });
page.raw({ data: { type: "something else" } });
check(page.sent.length === 1, "messages that are not Streamlit's are ignored");
page.render(save({ slug: "", coder_name: "", nonce: "n0" }));
check(page.values().length === 1 && same(body(page.last()), { kind: "report", available: true, foreign: false, last_coder: null,
  payload: null, previous: null, other_version: null, slug: "", nonce: "n0" }), "sign-in page: reports that this browser holds nothing");
check(storage.data.size === 0, "sign-in page: writes nothing");

// --- a first visit: report, merge, write --------------------------------------------
page = openPage(storage);  // after sign-in the component is drawn anew, in the sidebar
page.render(save());
let report = page.last();
check(report.kind === "report" && report.slug === "ann_lee" && report.nonce === "n1" && report.payload === null && report.id,
      "after sign-in: reports once for the coder (no backup yet)");
check(storage.data.get(NS + "::last_coder") === "Ann Lee", "remembers the coder's name");
const nameWrites = storage.writes;
page.render(save());
page.render(save({ payload: "SAVE-0", stamp: "s0" }));
check(page.values().length === 1 && storage.writes === nameWrites && !storage.data.has(KEY),
      "an answer given before Python has merged the report: nothing is written, nothing is sent again");
check(page.status.textContent === "idle" && page.status.className === "", "idle line before the first save");
page.render(save({ payload: "SAVE-0", stamp: "s0", taken: "something else" }));
check(!storage.data.has(KEY), "nor when another report was merged");
page.render(save({ payload: "SAVE-0", stamp: "s0", taken: report.id }));
check(storage.data.get(KEY) === "SAVE-0", "once the report is merged, the save is written");
check(page.values().length === 2 && same(page.last(), { kind: "status", available: true, error: null, foreign: false, slug: "ann_lee", nonce: "n1" }),
      "a small status takes the place of the (large) report");
check(page.status.className === "ok" && page.status.textContent.includes("Backed up"), "shows the backed-up line");
check(!storage.data.has(PREV), "no earlier generation on the very first write");

// --- every further click -----------------------------------------------------------------
let writes = storage.writes;
page.render(save({ payload: "SAVE-0", stamp: "s0", taken: report.id }));
check(storage.writes === writes, "same stamp: no rewrite");
page.render(save({ payload: "SAVE-1", stamp: "s1", taken: report.id }));
page.render(save({ payload: "SAVE-2", stamp: "s2", taken: report.id }));
check(storage.data.get(KEY) === "SAVE-2" && !storage.data.has(PREV), "new stamps: the newest save is stored");
check(page.values().length === 2, "a write that succeeds sends nothing: no second run for every click");

// --- coming back (a reload: new page, new server session) -----------------------------------
page = openPage(storage);
page.render(save({ nonce: "n2" }));
report = page.last();
check(report.kind === "report" && report.payload === "SAVE-2" && report.previous === null && report.last_coder === "Ann Lee",
      "a returning coder: the stored save is reported, before any write");
page.render(save({ nonce: "n2", payload: "SAVE-3", stamp: "s3", taken: report.id }));
check(storage.data.get(KEY) === "SAVE-3" && storage.data.get(PREV) === "SAVE-2", "the first write of a page keeps what was stored before");
page.render(save({ nonce: "n2", payload: "SAVE-4", stamp: "s4", taken: report.id }));
check(storage.data.get(KEY) === "SAVE-4" && storage.data.get(PREV) === "SAVE-2" && page.last().foreign === false,
      "that earlier generation is kept for the whole page session");

// --- the component is drawn anew, or the server session is replaced, while the page stays open ---
const ids = new Set([report.id]);
const redrawn = openPage(storage);
redrawn.render(save({ nonce: "n2", payload: "SAVE-5", stamp: "s5", taken: report.id }));
ids.add(redrawn.last().id);
check(redrawn.last().kind === "report" && redrawn.last().payload === "SAVE-4" && storage.data.get(KEY) === "SAVE-4",
      "drawn anew: reports again and waits again, also within one server session");
page.render(save({ nonce: "n3" }));
ids.add(page.last().id);
check(page.last().kind === "report" && page.last().nonce === "n3" && page.last().payload === "SAVE-4" && page.last().previous === "SAVE-2",
      "a new server session gets a fresh report (newest save and the earlier generation)");
check(ids.size === 3, "no two reports have the same id");

// --- nothing new to write ------------------------------------------------------------------------
page = openPage(storage);
page.render(save({ nonce: "n3b" }));
report = page.last();
page.render(save({ nonce: "n3b", payload: "SAVE-4 in other words", stamp: "s4b", taken: report.id, held: true }));
check(page.saves.length === 0 && storage.data.get(KEY) === "SAVE-4" && page.status.className === "ok",
      "the session holds just what the report said: nothing is written, and the line says that it is backed up");
page.render(save({ nonce: "n3b", payload: "SAVE-4 in other words", stamp: "s4b", taken: report.id, held: true, leaving: true }));
check(page.last().written === "s4b" && page.saves.length === 0, "... which is enough to sign out");
storage.data.delete(KEY);
page.render(save({ nonce: "n3b", payload: "SAVE-4", stamp: "s4b", taken: report.id, held: true }));
check(storage.data.get(KEY) === "SAVE-4", "... but not once the browser's data were cleared");

// --- another coder, and other data, in the same browser ----------------------------------------
page.render(save({ nonce: "n4", slug: "bob_ray", coder_name: "Bob Ray" }));
report = page.last();
check(report.slug === "bob_ray" && report.payload === null && report.other_version === null && report.last_coder === "Ann Lee",
      "another coder gets their own (empty) report");
page.render(save({ nonce: "n4", slug: "bob_ray", coder_name: "Bob Ray", payload: "BOB-1", stamp: "x1", taken: report.id }));
check(storage.data.get(NS + "::save::bob_ray::v1") === "BOB-1" && storage.data.get(KEY) === "SAVE-4", "coders never touch each other's backup");
check(storage.data.get(NS + "::last_coder") === "Bob Ray", "the name of the last coder is updated");
page = openPage(storage);
page.render(save({ nonce: "n5", version: "v2" }));
report = page.last();
check(report.payload === null && report.other_version === "SAVE-4", "new data: the save for the old data is reported as such, not as the coder's save");
page.render(save({ nonce: "n5", version: "v2", payload: "NEW-1", stamp: "y1", taken: report.id }));
check(storage.data.get(KEY) === "SAVE-4" && storage.data.get(NS + "::save::ann_lee::v2") === "NEW-1", "... and it is never overwritten");
storage.data.set("fomc_member_stance_v1::save::ann_lee", "C5");
page = openPage(storage);
page.render(save({ nonce: "n6", slug: "new_coder" }));
check(page.last().payload === null && page.last().other_version === null, "saves of the earlier tool are not picked up");

// --- several tabs of one coder --------------------------------------------------------------------
// A tab with its own "Python side": a save is a sorted list of answers, and merging adds them up.
function openTab(storage, name) {
  const component = openPage(storage);
  const tab = {
    component, answers: new Set(), taken: "", seen: 0, reported: "",
    list: () => [...tab.answers].sort().join(" "),
    busy: () => component.values().length > tab.seen,   // the component has sent something since the last run
    run() {   // one run of the app: take in what the component sent last, and draw it
      tab.seen = component.values().length;
      const value = component.last();
      if (value && value.kind === "report" && value.id !== tab.taken) {
        for (const answer of (value.payload || "").split(" ").filter(Boolean)) { tab.answers.add(answer); }
        tab.taken = value.id;
        tab.reported = value.payload;
      }
      const list = tab.list() || null;
      component.render(save({ nonce: name, payload: list, stamp: list, taken: tab.taken, held: list === tab.reported }));
    },
    sync(clicked) {   // a click, and the runs that the component's own messages set off
      if (clicked) { tab.answers.add(clicked); }
      tab.run();
      settle(tab);
    },
  };
  tab.sync();
  return tab;
}
// Runs of the app until no component has anything more to say. Returns how many it took.
function settle(...tabs) {
  for (let runs = 0; runs < 12;) {
    const waiting = tabs.filter((tab) => tab.busy());
    if (!waiting.length) { return runs; }
    for (const tab of waiting) { tab.run(); runs += 1; }
  }
  throw new Error("the component and the app keep each other busy");
}
storage = makeStorage();
const [a, b, c] = ["a", "b", "c"].map((name) => openTab(storage, name));
a.sync("a1");
check(storage.data.get(KEY) === "a1" && a.component.last().foreign === false, "the first tab saves normally");
b.sync("b1");
check(storage.data.get(KEY) === "a1 b1", "a second tab takes in the first tab's answer before it writes");
check(b.component.last().foreign === true && b.component.status.textContent === "other tab" && b.component.status.className === "warn",
      "... and the coder is told that another tab is open");
c.sync("c1");
a.sync("a2");
b.sync("b2");
check(storage.data.get(KEY) === "a1 a2 b1 b2 c1", "three tabs in turn: no answer is ever dropped");
check([...a.answers].sort().join(" ") === "a1 a2 b1 c1", "each tab learns what the others saved when it saves itself");
const closed = openTab(storage, "z");
check([...closed.answers].sort().join(" ") === "a1 a2 b1 b2 c1", "after closing all and reloading, everything is there");
a.sync();
check(a.list() === "a1 a2 b1 b2 c1", "a page that is only drawn again learns of it too, without an answer of its own");

// The same where the browser tells the other pages of every write: nobody goes on with outdated answers.
storage = makeStorage({ events: true });
const open = ["a", "b", "c"].map((name) => openTab(storage, name));
open[0].sync("a1");
check(open[1].busy() && open[1].component.last().payload === "a1" && open[1].component.last().foreign === true, "another tab is told at once, before anything is clicked there");
let runs = settle(...open);
check(open.every((tab) => tab.list() === "a1") && storage.data.get(KEY) === "a1" && runs <= 4, "... takes it in, and then all is quiet");
for (let i = 2; i < 8; i += 1) { open[0].sync("a" + i); settle(...open); }
check(open[1].component.saves.length + open[2].component.saves.length === 0 && !open[0].component.last().foreign && open[2].list() === "a1 a2 a3 a4 a5 a6 a7",
      "tabs that only look on learn of every answer and write nothing: the tab that is used never hears of them");
storage = makeStorage({ events: true });
open.splice(0, 3, ...["a", "b", "c"].map((name) => openTab(storage, name)));
open[0].sync("a1");
settle(...open);
open[1].sync("b1");
open[2].sync("c1");
open[0].sync("a2");
runs = settle(...open);
check(open.every((tab) => tab.list() === "a1 a2 b1 c1") && storage.data.get(KEY) === "a1 a2 b1 c1", "clicks in three tabs, one right after the other: all of them hold everything");
const values = open.map((tab) => tab.component.values().length);
open[0].component.tell({ key: "something else", oldValue: null, newValue: "x" });
open[0].component.tell({ key: NS + "::save::bob_ray::v1", oldValue: null, newValue: "x" });
open[0].component.tell({ key: KEY, oldValue: "", newValue: storage.data.get(KEY) });
check(same(open.map((tab) => tab.component.values().length), values), "other keys, and what is known already, set nothing off");
// the event comes while a report is still on its way to Python
open[0].component.tell({ key: KEY, oldValue: "", newValue: storage.data.get(KEY) });
storage.data.set(KEY, "a1 a2 b1 c1 x1");
open[0].component.tell({ key: KEY, oldValue: "", newValue: "a1 a2 b1 c1 x1" });
const waitingFor = open[0].component.last().id;
storage.data.set(KEY, "a1 a2 b1 c1 x1 x2");
open[0].component.tell({ key: KEY, oldValue: "", newValue: "a1 a2 b1 c1 x1 x2" });
check(open[0].component.last().id === waitingFor, "one report at a time");
settle(open[0]);
check(open[0].list() === "a1 a2 b1 c1 x1 x2", "... and the next one follows when Python has merged it");
const early = openPage(storage);
early.tell({ key: KEY, oldValue: null, newValue: "x" });
check(early.sent.length === 1, "an event before the component was first drawn is ignored");
early.render(save({ slug: "", coder_name: "", nonce: "n0" }));
early.tell({ key: KEY, oldValue: null, newValue: "x" });
check(early.values().length === 1, "nor does the sign-in page listen");

// What another tab wrote waits for Python, also when the next click comes first.
storage = makeStorage();
page = openPage(storage);
page.render(save());
const first = page.last().id;
page.render(save({ payload: "MINE-1", stamp: "m1", taken: first }));
storage.data.set(KEY, "THEIRS");
page.render(save({ payload: "MINE-2", stamp: "m2", taken: first }));
report = page.last();
check(report.kind === "report" && report.payload === "THEIRS" && report.foreign === true && storage.data.get(KEY) === "THEIRS",
      "a foreign save is found when writing: it is reported, not replaced");
page.render(save({ payload: "MINE-3", stamp: "m3", taken: first }));
check(storage.data.get(KEY) === "THEIRS" && page.last() === report, "a click that comes before Python has merged it: still not replaced");
page.render(save({ payload: "BOTH", stamp: "m4", taken: report.id }));
check(storage.data.get(KEY) === "BOTH" && page.last().kind === "status" && page.last().foreign === true, "once merged, the result is written");
storage.data.delete(KEY);
page.render(save({ payload: "BOTH-2", stamp: "m5", taken: report.id }));
check(storage.data.get(KEY) === "BOTH-2", "cleared browsing data: the save is simply written again");
storage.data.delete(KEY);
page.render(save({ payload: "BOTH-2", stamp: "m5", taken: report.id }));
check(storage.data.get(KEY) === "BOTH-2", "... also without a new answer");

// Two tabs wrote at the same moment, and the other one's save, without this one's last answer, is what remains.
storage = makeStorage();
const crossed = openTab(storage, "a");
crossed.sync("a1");
storage.data.set(KEY, "b1");
crossed.component.tell({ key: KEY, oldValue: "a1", newValue: "b1" });
settle(crossed);
check(storage.data.get(KEY) === "a1 b1", "a save that another tab has replaced is written again, together with the other's");
storage.data.set(KEY, "b1");
crossed.component.tell({ key: KEY, oldValue: "a1 b1", newValue: "b1" });
settle(crossed);
check(storage.data.get(KEY) === "a1 b1", "... also when the other's answers were known already and nothing is new");
// Two tabs that can never agree (no such case is known) must not keep each other busy.
page = openPage(storage);
page.render(save());
for (let i = 0; i < 20; i += 1) {
  page.render(save({ payload: "MINE", stamp: "m1", taken: page.values().filter((v) => v.kind === "report").pop().id }));
  storage.data.set(KEY, "THEIRS");
  page.tell({ key: KEY, oldValue: "MINE", newValue: "THEIRS" });
}
check(page.saves.length === 3, "the same save is written three times at most");
report = page.values().filter((v) => v.kind === "report").pop();
page.render(save({ payload: "MINE-2", stamp: "m2", taken: report.id }));
check(storage.data.get(KEY) === "MINE-2", "... and the next answer is written as always");
storage.data.set(KEY, "THEIRS");

// --- signing out --------------------------------------------------------------------------------------
storage = makeStorage();
page = openPage(storage);
page.render(save());
report = page.last();
page.render(save({ payload: "SAVE-1", stamp: "s1", taken: report.id }));
check(!("written" in page.last()), "during coding the page does not hear of every write");
let heard = page.values().length;
page.render(save({ payload: "SAVE-2", stamp: "s2", taken: report.id, leaving: true }));
check(page.values().length === heard + 1 && page.last().kind === "status" && page.last().written === "s2" && storage.data.get(KEY) === "SAVE-2",
      "a coder who signs out: the last answer is written, and then the page says so");
page = openPage(storage);   // the component is drawn anew while the coder signs out
page.render(save({ payload: "SAVE-3", stamp: "s3", taken: report.id, leaving: true }));
check(page.last().kind === "report" && page.last().payload === "SAVE-2", "drawn anew: first the report ...");
page.render(save({ payload: "SAVE-3", stamp: "s3", taken: page.last().id, leaving: true }));
check(page.last().written === "s3" && storage.data.get(KEY) === "SAVE-3", "... then the write");
storage.options.full = true;
page.render(save({ payload: "SAVE-4", stamp: "s4", taken: page.values()[0].id, leaving: true }));
check(page.last().written === "s3" && page.last().error === "QuotaExceededError", "a write that fails is not reported as written");

// --- storage almost full, full, or blocked -------------------------------------------------------------
storage = makeStorage({ fullFor: (key) => key.endsWith("::prev") });
storage.data.set(KEY, "OLD");
page = openPage(storage);
page.render(save());
page.render(save({ payload: "NEW", stamp: "s1", taken: page.last().id }));
check(storage.data.get(KEY) === "NEW" && !storage.data.has(PREV) && page.last().error === null, "no room for the extra copy: the save itself is written");

storage = makeStorage();
storage.data.set(KEY, "OLD");
page = openPage(storage);
page.render(save());
const merged = page.last().id;
storage.options.full = true;
page.render(save({ payload: "NEW", stamp: "s9", taken: merged }));
check(storage.data.get(KEY) === "OLD" && page.last().kind === "status" && page.last().error === "QuotaExceededError",
      "full storage: the stored save is left as it was, and Python is told");
check(page.status.className === "warn" && page.status.textContent.startsWith("failed"), "full storage: says so on screen");
storage.options.full = false;
page.render(save({ payload: "NEWER", stamp: "s10", taken: merged }));
check(storage.data.get(KEY) === "NEWER" && page.last().error === null && page.status.className === "ok", "... and recovers with the next answer");
storage.options.full = true;
page.render(save({ payload: "NEWEST", stamp: "s11", taken: merged }));
storage.data.set(KEY, "NEWEST, from another tab");
page.render(save({ payload: "NEWEST", stamp: "s11", taken: merged }));
page.render(save({ payload: "NEWEST", stamp: "s11", taken: page.last().id, held: true }));
check(page.last().error === null, "... or once another tab has stored just these answers");

storage = makeStorage({ blocked: true });
page = openPage(storage);
page.render(save({ payload: "SAVE", stamp: "s1" }));
check(page.last().kind === "report" && page.last().available === false && page.last().payload === null, "blocked storage: reported as not available");
page.render(save({ payload: "SAVE", stamp: "s1", taken: page.last().id }));
check(same(body(page.last()), { kind: "status", available: false, error: null, foreign: false, slug: "ann_lee", nonce: "n1" })
      && page.status.textContent === "blocked" && page.status.className === "warn", "blocked storage: says so on screen and does not throw");

console.log(failures ? `\n${failures} FAILED` : "\nAll browser-backup checks passed.");
process.exit(failures ? 1 : 0);
