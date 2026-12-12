// Exercises core/browser_backup/index.html without a browser: the component's
// script runs against a fake window, document and localStorage.
//
//   node tests/test_browser_backup.js
//
// It checks the protocol the app relies on (see the comment at the top of
// index.html): what the browser holds is reported once per sign-in and before
// any write; a save is written when its stamp changes and the outcome is
// reported back; an earlier generation is kept; work saved from another tab is
// never removed from the browser, however many tabs are open; unsaved entries
// are reported only after the saved answers were restored and are left alone
// until Python has restored them; and nothing throws when storage is blocked
// or full.
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const htmlPath = process.argv[2] || path.join(__dirname, "..", "core", "browser_backup", "index.html");
const html = fs.readFileSync(htmlPath, "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

function makeStorage(options) {
  const data = new Map();
  let writes = 0;
  return {
    data, options,
    get writes() { return writes; },
    api: {
      getItem(key) { if (options.blocked) { throw new Error("SecurityError"); } return data.has(key) ? data.get(key) : null; },
      setItem(key, value) {
        if (options.blocked) { throw new Error("SecurityError"); }
        if ((options.full || (options.fullFor && options.fullFor(key))) && !key.startsWith("__")) {
          const e = new Error("full"); e.name = "QuotaExceededError"; throw e;
        }
        if (!key.startsWith("__")) { writes += 1; }  // the availability probe is not a save
        data.set(key, String(value));
      },
      removeItem(key) { if (options.blocked) { throw new Error("SecurityError"); } data.delete(key); },
    },
  };
}

// One component instance in one page session = one fresh run of the script.
function openPage(storage) {
  const sent = [];
  let handler = null;
  const status = { textContent: "", className: "" };
  const window = {
    localStorage: storage.api,
    parent: { postMessage(message) { sent.push(message); } },
    addEventListener(type, fn) { if (type === "message") { handler = fn; } },
  };
  const document = { getElementById() { return status; }, body: { scrollHeight: 20 } };
  vm.runInNewContext(script, { window, document });
  return {
    sent, status,
    render(args) { handler({ data: { type: "streamlit:render", args } }); },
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
const NS = "fomc_member_stance_v1";
const KEY = NS + "::save::ann_lee";
const PREV = KEY + "::prev";
const DRAFT = NS + "::draft::ann_lee";
const save = (extra) => Object.assign({
  mode: "save", ns: NS, slug: "ann_lee", nonce: "n1", coder_name: "Ann Lee", payload: null, stamp: null,
  merged: false, ok_text: "Backed up", idle_text: "idle", blocked_text: "blocked", fail_text: "failed",
  foreign_text: "other tab",
}, extra);
const drafts = (extra) => Object.assign({
  mode: "drafts", ns: NS, slug: "ann_lee", nonce: "n1", payload: null, stamp: "d0", merged: true, ready: false,
}, extra);
// A real save file with the given answers: [decision id, save time, answer].
const saveOf = (...answers) => JSON.stringify({
  metadata: { tool: "member_stance", coder_id: "Ann Lee" },
  records: answers.map(([id, at, label]) => ({ ymd: "20200101", stablespeaker: "X", decision_id: id, completed_at: at, human_label: label || "same" })),
});
const held = (text) => { try { return JSON.parse(text).records.map((r) => r.decision_id + "@" + r.completed_at + "=" + r.human_label).sort().join(" "); } catch (e) { return "not a save: " + text; } };

// --- a first visit ---------------------------------------------------------
let storage = makeStorage({});
let page = openPage(storage);
check(page.sent[0].type === "streamlit:componentReady" && page.sent[0].isStreamlitMessage === true, "announces itself to Streamlit");
page.render({ mode: "save", ns: NS, slug: "", nonce: "n0" });
check(same(page.values(), [{ kind: "report", slug: "", nonce: "n0", available: true, last_coder: null, payload: null, previous: null }]),
      "sign-in page: reports that this browser holds nothing");
check(storage.data.size === 0, "sign-in page: writes nothing");
page = openPage(storage);  // after sign-in the component is drawn anew, in the sidebar
page.render(save({}));
check(page.values().length === 1 && same(page.last(), { kind: "report", slug: "ann_lee", nonce: "n1", available: true, last_coder: null, payload: null, previous: null }),
      "after sign-in: reports once for the coder (no backup yet)");
check(storage.data.get(NS + "::last_coder") === "Ann Lee", "remembers the coder's name");
const nameWrites = storage.writes;
page.render(save({}));
page.render(save({}));
check(page.values().length === 1, "does not report again on later reruns (no rerun loop)");
check(storage.writes === nameWrites, "does not rewrite an unchanged name");
check(page.status.textContent === "idle" && page.status.className === "", "idle line before the first save");

// --- Python has merged the report: a small status replaces it ----------------
page.render(save({ merged: true }));
check(page.values().length === 2 && same(page.last(), { kind: "status", slug: "ann_lee", nonce: "n1", available: true, written: null, error: null, foreign: false }),
      "after the merge: sends a status in place of the report");
page.render(save({ merged: true }));
check(page.values().length === 2, "an unchanged status is not sent twice");

// --- saving ------------------------------------------------------------------
page.render(save({ merged: true, payload: "SAVE-1", stamp: "s1" }));
check(storage.data.get(KEY) === "SAVE-1", "writes the save when a stamp arrives");
check(!storage.data.has(PREV), "no earlier generation on the very first write");
check(page.values().length === 3 && page.last().kind === "status" && page.last().written === "s1" && page.last().error === null,
      "confirms the write to Python");
check(page.status.className === "ok" && page.status.textContent.indexOf("Backed up") >= 0, "shows the backed-up line");
const writesAfterFirst = storage.writes;
page.render(save({ merged: true, payload: "SAVE-1", stamp: "s1" }));
check(storage.writes === writesAfterFirst && page.values().length === 3, "same stamp: no rewrite, no new message");
page.render(save({ merged: true, payload: null, stamp: "s1" }));
check(storage.writes === writesAfterFirst && page.status.className === "ok" && storage.data.get(KEY) === "SAVE-1",
      "once confirmed, Python stops sending the save: nothing changes, the line stays");
page.render(save({ merged: true, payload: "SAVE-2", stamp: "s2" }));
check(storage.data.get(KEY) === "SAVE-2" && page.last().written === "s2", "new stamp: overwrites and confirms");
check(!storage.data.has(PREV), "later writes of the same page keep no extra copy");

// --- coming back (a reload: new page, new server session) --------------------
page = openPage(storage);
page.render(save({ nonce: "n2" }));
check(same(page.last(), { kind: "report", slug: "ann_lee", nonce: "n2", available: true, last_coder: "Ann Lee", payload: "SAVE-2", previous: null }),
      "a returning coder: the stored save is reported, before any write");
page.render(save({ nonce: "n2", merged: true, payload: "SAVE-3", stamp: "s3" }));
check(storage.data.get(KEY) === "SAVE-3" && storage.data.get(PREV) === "SAVE-2", "first write of a page keeps what was stored before");
check(page.last().kind === "status" && page.last().written === "s3" && page.last().foreign === false, "... and is not mistaken for another tab");
page.render(save({ nonce: "n2", merged: true, payload: "SAVE-4", stamp: "s4" }));
check(storage.data.get(KEY) === "SAVE-4" && storage.data.get(PREV) === "SAVE-2", "the earlier generation is kept for the whole page session");

// --- the server session is replaced while the page stays open ---------------
page.render(save({ nonce: "n3" }));
check(page.last().kind === "report" && page.last().nonce === "n3" && page.last().payload === "SAVE-4" && page.last().previous === "SAVE-2",
      "a new server session gets a fresh report (newest save and the earlier generation)");
const before = page.values().length;
page.render(save({ nonce: "n3" }));
check(page.values().length === before, "... once");

// --- two tabs of the same coder ---------------------------------------------
storage = makeStorage({});
storage.api.setItem(KEY, "S0");
const tabA = openPage(storage);
const tabB = openPage(storage);
tabA.render(save({ nonce: "a", merged: false }));
tabB.render(save({ nonce: "b", merged: false }));
tabA.render(save({ nonce: "a", merged: true, payload: "S0+A1", stamp: "a1" }));
check(storage.data.get(KEY) === "S0+A1" && storage.data.get(PREV) === "S0" && tabA.last().foreign === false, "tab A saves normally");
tabB.render(save({ nonce: "b", merged: true, payload: "S0+B1", stamp: "b1" }));
check(storage.data.get(KEY) === "S0+B1" && storage.data.get(PREV) === "S0+A1", "tab B saves: A's work is kept as the earlier generation, not lost");
check(tabB.last().foreign === true && tabB.status.className === "warn" && tabB.status.textContent === "other tab", "tab B is told that another tab also saved");
tabA.render(save({ nonce: "a", merged: true, payload: "S0+A1+A2", stamp: "a2" }));
check(storage.data.get(KEY) === "S0+A1+A2" && storage.data.get(PREV) === "S0+B1" && tabA.last().foreign === true, "tab A saves again: B's work is kept, and A is warned too");
const reloaded = openPage(storage);
reloaded.render(save({ nonce: "c" }));
check(reloaded.last().payload === "S0+A1+A2" && reloaded.last().previous === "S0+B1", "after a reload both tabs' work is reported, so Python can merge it");

// --- another coder on the same browser --------------------------------------
reloaded.render(save({ nonce: "c", slug: "bob_ray", coder_name: "Bob Ray" }));
check(reloaded.last().kind === "report" && reloaded.last().slug === "bob_ray" && reloaded.last().payload === null, "another coder gets their own (empty) report");
reloaded.render(save({ nonce: "c", slug: "bob_ray", coder_name: "Bob Ray", merged: true, payload: "BOB-1", stamp: "x1" }));
check(storage.data.get(NS + "::save::bob_ray") === "BOB-1" && storage.data.get(KEY) === "S0+A1+A2", "coders never touch each other's backup");
check(storage.data.get(NS + "::last_coder") === "Bob Ray", "the name of the last coder is updated");

// --- three tabs, with real save files: nothing is ever dropped -------------------
storage = makeStorage({});
const tabs = [openPage(storage), openPage(storage), openPage(storage)];
tabs.forEach((tab, i) => tab.render(save({ nonce: "t" + i })));
const write = (i, stamp, text) => tabs[i].render(save({ nonce: "t" + i, merged: true, payload: text, stamp }));
write(0, "a1", saveOf(["d1", "T1"]));
write(1, "b1", saveOf(["d2", "T2"]));
write(2, "c1", saveOf(["d3", "T3"]));
check(held(storage.data.get(KEY)) === "d1@T1=same d2@T2=same d3@T3=same", "three tabs each save one answer: the browser holds all three");
check(tabs[0].last().foreign === false && tabs[1].last().foreign === true && tabs[2].last().foreign === true, "the second and third tab are told that another tab also saved");
write(0, "a2", saveOf(["d1", "T4", "tighter"], ["d4", "T5"]));
check(held(storage.data.get(KEY)) === "d1@T4=tighter d2@T2=same d3@T3=same d4@T5=same", "the first tab saves again (one answer changed, one new): merged, the later answer wins");
write(1, "b2", saveOf(["d1", "T1"], ["d2", "T2"], ["d5", "T6"]));
check(held(storage.data.get(KEY)) === "d1@T4=tighter d2@T2=same d3@T3=same d4@T5=same d5@T6=same", "a tab that still holds the older answer cannot bring it back");
write(2, "c2", saveOf(["d3", "T3"]));
write(0, "a3", saveOf(["d1", "T4", "tighter"], ["d4", "T5"]));
check(held(storage.data.get(KEY)) === "d1@T4=tighter d2@T2=same d3@T3=same d4@T5=same d5@T6=same", "further saves in any order keep everything");
check(tabs.every((tab) => tab.last().error === null && typeof tab.last().written === "string"), "every tab's write is confirmed");
const afterTabs = openPage(storage);
afterTabs.render(save({ nonce: "z" }));
check(held(afterTabs.last().payload) === "d1@T4=tighter d2@T2=same d3@T3=same d4@T5=same d5@T6=same", "after closing all and reloading, the report holds every answer");

// --- storage almost full: the save itself comes first -----------------------------
storage = makeStorage({ fullFor: (key) => key.endsWith("::prev") });
storage.data.set(KEY, saveOf(["d1", "T1"]));
let tight = openPage(storage);
tight.render(save({}));
tight.render(save({ merged: true, payload: saveOf(["d1", "T1"], ["d2", "T2"]), stamp: "s1" }));
check(held(storage.data.get(KEY)) === "d1@T1=same d2@T2=same" && !storage.data.has(PREV), "no room for the extra copy: the save is still written");
check(tight.last().written === "s1" && tight.last().error === null, "... and confirmed without an error");
storage = makeStorage({});
storage.data.set(KEY, saveOf(["d1", "T1"]));
storage.data.set(PREV, saveOf(["d9", "T0"]));
tight = openPage(storage);
tight.render(save({}));
storage.options.fullFor = (key) => key === KEY;
tight.render(save({ merged: true, payload: saveOf(["d1", "T1"], ["d2", "T2"]), stamp: "s1" }));
check(held(storage.data.get(PREV)) === "d9@T0=same" && held(storage.data.get(KEY)) === "d1@T1=same", "the save cannot be written: the earlier generation is left as it was");
check(tight.last().error === "QuotaExceededError", "... and the failure is reported");

// --- storage blocked or full -------------------------------------------------
let blocked = openPage(makeStorage({ blocked: true }));
blocked.render(save({ merged: true, payload: "SAVE-1", stamp: "s1" }));
check(blocked.values()[0].kind === "report" && blocked.values()[0].available === false && blocked.values()[0].payload === null, "blocked storage: reported as not available");
check(blocked.last().kind === "status" && blocked.last().available === false && blocked.last().written === null, "blocked storage: Python learns that nothing was written");
check(blocked.status.className === "warn" && blocked.status.textContent === "blocked", "blocked storage: says so on screen");

storage = makeStorage({});
storage.api.setItem(KEY, "SAVE-OLD");
let full = openPage(storage);
full.render(save({}));
storage.options.full = true;
full.render(save({ merged: true, payload: "SAVE-NEW", stamp: "s9" }));
check(storage.data.get(KEY) === "SAVE-OLD", "full storage: the stored save is left as it was");
check(full.last().kind === "status" && full.last().error === "QuotaExceededError" && full.last().written === null, "full storage: the failure is reported to Python");
check(full.status.className === "warn" && full.status.textContent.indexOf("failed") === 0, "full storage: says so on screen");
storage.options.full = false;
full.render(save({ merged: true, payload: "SAVE-NEW", stamp: "s9" }));
check(storage.data.get(KEY) === "SAVE-NEW" && full.last().written === "s9" && full.last().error === null, "... and the write is tried again when the component is next drawn");

// --- unsaved entries -----------------------------------------------------------
storage = makeStorage({});
storage.api.setItem(DRAFT, "DRAFT-OLD");
let entries = openPage(storage);
entries.render(drafts({ slug: "" }));
check(entries.values().length === 0 && storage.data.get(DRAFT) === "DRAFT-OLD", "unsaved entries: nothing happens while nobody is signed in");
entries.render(drafts({ payload: null, stamp: "d0", merged: false, ready: false }));
check(entries.values().length === 0, "unsaved entries: not reported before the saved answers have been restored");
entries.render(drafts({ payload: null, stamp: "d0", ready: false }));
entries.render(drafts({ payload: null, stamp: "d0", ready: false }));
check(same(entries.values(), [{ kind: "drafts", slug: "ann_lee", nonce: "n1", payload: "DRAFT-OLD" }]), "unsaved entries: then what the browser holds is reported, once");
check(storage.data.get(DRAFT) === "DRAFT-OLD", "... and is not removed before Python has restored it");
entries.render(drafts({ payload: "DRAFT-NEW", stamp: "d1", ready: false }));
check(storage.data.get(DRAFT) === "DRAFT-OLD", "... nor overwritten");
entries.render(drafts({ payload: "DRAFT-NEW", stamp: "d1", ready: true }));
check(storage.data.get(DRAFT) === "DRAFT-NEW", "once restored: the current entries are stored");
const draftWrites = storage.writes;
entries.render(drafts({ payload: "DRAFT-NEW", stamp: "d1", ready: true }));
check(storage.writes === draftWrites && entries.values().length === 1, "same entries: no rewrite, no message");
entries.render(drafts({ payload: null, stamp: "d2", ready: true }));
check(!storage.data.has(DRAFT), "no unsaved entries left: the stored copy is removed");
check(!storage.data.has(KEY), "the save file is never touched by the unsaved-entries copy");
let blockedEntries = openPage(makeStorage({ blocked: true }));
blockedEntries.render(drafts({ payload: "X", stamp: "d1", ready: true }));
check(same(blockedEntries.values(), [{ kind: "drafts", slug: "ann_lee", nonce: "n1", payload: null }]), "blocked storage: reports nothing stored and does not throw");

console.log(failures ? `\n${failures} FAILED` : "\nAll browser-backup checks passed.");
process.exit(failures ? 1 : 0);
