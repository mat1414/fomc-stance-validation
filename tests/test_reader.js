// Exercises core/reader/index.html, the reading pane, without a browser.
//
//   node tests/test_reader.js
//
// Two parts. The first calls the functions of the component's "logic" script
// (search, paragraphs, positions), also on every statement in data/meetings. The
// second runs the "page" script against a small fake page. The fake page has a
// simple layout (lines of a fixed height, a pane of a given size, a scroll
// position that cannot leave the text), so that the checks can ask what matters
// most: do the same words stay at the top of the pane?
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const root = path.join(__dirname, "..");
const html = fs.readFileSync(process.argv[2] || path.join(root, "core", "reader", "index.html"), "utf8");
const part = (id) => html.match(new RegExp(`<script id="${id}">([\\s\\S]*?)</script>`))[1];
const Logic = vm.runInNewContext(part("logic") + "\nLogic;", {});

let failures = 0;
function check(condition, message, more) {
  console.log(`  [${condition ? "ok" : "FAIL"}] ${message}${!condition && more !== undefined ? "  (" + JSON.stringify(more) + ")" : ""}`);
  if (!condition) { failures += 1; }
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

const meetings = fs.readdirSync(path.join(root, "data", "meetings")).sort()
  .map((name) => JSON.parse(fs.readFileSync(path.join(root, "data", "meetings", name), "utf8")));
const statements = meetings.flatMap((meeting) => meeting.turns.map((turn) => turn.text));

// ===================================================================== logic
console.log("search and layout");
check(statements.every((text) => Logic.fold(text).length === text.length) && Logic.fold("İß").length === 2, "folding keeps every position");
const found = (text, query) => { const find = Logic.finder(query); return find && find(Logic.fold(text)).map(([from, to]) => text.slice(from, to)); };
check(same(found("The Funds rate, the FUNDS  rate", "funds rate"), ["Funds rate", "FUNDS  rate"]), "upper and lower case and spaces do not matter");
check(same(found("He said “I can’t—really” now", "\"I can't-really\""), ["“I can’t—really”"]), "nor do typographic quotation marks and dashes");
check(same(found("up $5.1 (a) [DEL: x] 5.1%", "$5.1 (a) [DEL:"), ["$5.1 (a) [DEL:"]) && same(found("a5x1 5.1", "5.1"), ["5.1"]), "signs stand for themselves");
check(found("abc", "a") === null && found("abc", "  ") === null && same(found("abc", "xyz"), []), "fewer than two characters: no search");
check(same(found("aaaa", "aa"), ["aa", "aa"]), "matches do not overlap");

const covers = (text) => {
  const parts = Logic.paragraphs(text);
  return parts[0][0] === 0 && parts[parts.length - 1][1] === text.length && parts.every(([from, to], i) => to > from && (i === 0 || parts[i - 1][1] === from));
};
check(statements.every(covers), `paragraphs cover each of the ${statements.length} statements without a gap`);
check(Logic.paragraphs("Short. Text.").length === 1 && same(Logic.paragraphs(""), [[0, 0]]), "a short statement is one paragraph");
const long = statements.filter((text) => text.length > 3000);
check(long.length > 20 && long.every((text) => Logic.paragraphs(text).every(([from, to]) => to - from < 2600)), "long statements are broken up");
const cuts = statements.flatMap((text) => Logic.paragraphs(text).slice(1).map(([from]) => text.slice(Math.max(0, from - 12), from)));
check(cuts.length > 300 && cuts.every((before) => /[.?!]["'”’)\]]*\s+$/.test(before)), "always after the end of a sentence");
check(!cuts.some((before) => /\b(Mr|Mrs|Ms|Dr|U\.S)\.\s+$/.test(before)), "never after Mr. or U.S.");

const ranges = [{ start: 5, end: 12 }, { start: 10, end: 20 }, { start: 30, end: 40 }];
const cut = (from, to) => Logic.pieces(from, to, ranges).map((piece) => [piece.from, piece.to, piece.ranges.length]);
check(same(cut(0, 35), [[0, 5, 0], [5, 10, 1], [10, 12, 2], [12, 20, 1], [20, 30, 0], [30, 35, 1]]), "overlapping marks are cut at their borders");
check(same(cut(20, 30), [[20, 30, 0]]) && same(cut(11, 11), []) && same(cut(6, 8), [[6, 8, 1]]), "... also within one mark, and where there is none");
const tops = [3, 10, 10, 25, 40];
check([-1, 2, 3, 9, 10, 24, 25, 99].every((y) => Logic.lastAbove([0, 1, 2, 3, 4], y, (i) => tops[i]) === tops.filter((top) => top <= y).length - 1),
      "the last statement at or above a position");

// ===================================================================== a fake page
const LINE = 20, HEAD = 24, MARGIN = 5;

class Node {
  constructor(tag, page) {
    Object.assign(this, { tag, page, children: [], parent: null, className: "", title: "", hidden: false, disabled: false, value: "",
                          checked: false, tabIndex: 0, listeners: {}, top: 0 });
  }
  set innerHTML(_) { throw new Error("text must never be set as HTML"); }
  get textContent() { return this.children.map((child) => (typeof child === "string" ? child : child.textContent)).join(""); }
  set textContent(text) { this.children = [String(text)]; }
  append(...nodes) { for (const node of nodes) { if (typeof node !== "string") { node.parent = this; } this.children.push(node); } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  addEventListener(type, listener) { (this.listeners[type] = this.listeners[type] || []).push(listener); }
  fire(type, event = {}) { for (const listener of this.listeners[type] || []) { listener(Object.assign({ target: this, preventDefault() {} }, event)); } }
  click() { if (!this.disabled) { this.fire("click"); } }
  focus() { this.page.focused = this; }
  get classList() {
    const names = () => this.className.split(" ").filter(Boolean);
    const set = (name, on) => { this.className = names().filter((one) => one !== name).concat(on ? [name] : []).join(" "); };
    return { add: (name) => set(name, true), remove: (name) => set(name, false), toggle: set, contains: (name) => names().includes(name) };
  }
  // --- layout: every child of the list is a block; a statement is a head and its paragraphs
  lines(text) { return Math.ceil(text.length / this.page.columns); }
  get offsetHeight() {
    if (this.hidden) { return 0; }
    if (this.className.startsWith("turn")) { return HEAD + this.children[1].children.reduce((sum, p) => sum + this.lines(p.textContent) * LINE, 0); }
    return this.className === "end" ? this.page.height : HEAD;
  }
  get offsetTop() {
    let top = 0;
    for (const block of this.parent.children) {
      if (block === this) { return this.hidden ? 0 : top + MARGIN; }
      if (!block.hidden) { top += MARGIN + block.offsetHeight; }
    }
    throw new Error("not in the page");
  }
  get contentHeight() { return this.children.reduce((sum, block) => sum + (block.hidden ? 0 : MARGIN + block.offsetHeight), 0); }
  get clientHeight() { return this.page.open ? this.page.height : 0; }
  get clientWidth() { return this.page.open ? this.page.columns * 8 : 0; }
  get scrollTop() { return this.page.open ? (this.top = Math.max(0, Math.min(this.top, this.contentHeight - this.page.height))) : 0; }
  set scrollTop(top) {
    if (!this.page.open) { return; }
    const before = this.scrollTop;
    this.top = Math.round(top);
    if (this.scrollTop !== before) { this.page.scrolled = true; }
  }
  getBoundingClientRect() {
    if (this === this.page.list) { return { top: 100, bottom: 100 + this.page.height }; }
    const paragraph = this.parent, body = paragraph.parent, turn = body.parent;   // a mark in a statement
    let y = turn.offsetTop + HEAD;
    for (const other of body.children) { if (other === paragraph) { break; } y += this.lines(other.textContent) * LINE; }
    const before = paragraph.children.slice(0, paragraph.children.indexOf(this)).map((one) => (typeof one === "string" ? one : one.textContent)).join("");
    y += Math.floor(before.length / this.page.columns) * LINE;
    return { top: 100 + y - this.page.list.scrollTop, bottom: 100 + y + LINE - this.page.list.scrollTop };
  }
}

// One instance of the component. ``storage`` is the browser's localStorage.
function openPane(storage = new Map(), { columns = 60, height = 500, open = true } = {}) {
  const page = { columns, height, open, focused: null, scrolled: false, sent: [], ids: {} };
  const timers = [];
  let onMessage = null, onKey = null, onHide = null, onResize = null;
  const element = (id) => (page.ids[id] = page.ids[id] || new Node(id, page));
  page.list = element("list");
  const context = {
    window: {
      parent: { postMessage(message) { page.sent.push(message); } },
      localStorage: storage && { getItem: (key) => (storage.has(key) ? storage.get(key) : null), setItem: (key, value) => storage.set(key, value) },
      addEventListener(type, listener) { if (type === "message") { onMessage = listener; } if (type === "pagehide") { onHide = listener; } },
    },
    document: { getElementById: element, createElement: (tag) => new Node(tag, page),
                addEventListener(type, listener) { if (type === "keydown") { onKey = listener; } } },
    ResizeObserver: class { constructor(callback) { onResize = callback; } observe() {} },
    setTimeout: (callback) => timers.push(callback), clearTimeout: (id) => { if (id) { timers[id - 1] = null; } },
  };
  vm.runInNewContext(part("logic") + "\n" + part("page"), context);
  const pane = {
    page, list: page.list, element, storage,
    render(args) { onMessage({ data: { type: "streamlit:render", args } }); pane.settle(); },
    message: (event) => onMessage(event),
    // What the browser does after something has moved: tell the page, then let its timers run out.
    settle() {
      if (page.scrolled) { page.scrolled = false; page.list.fire("scroll"); }
      while (timers.some(Boolean)) { const due = timers.splice(0).filter(Boolean); due.forEach((callback) => callback()); }
    },
    scroll(y) { page.list.scrollTop = y; pane.settle(); },
    resize(size) {   // the browser clamps the scroll position and may tell about it before the resize is known
      Object.assign(page, size);
      if (page.open) { page.list.fire("scroll"); onResize(); }
      pane.settle();
    },
    press(id) { element(id).click(); pane.settle(); },
    toggleOnly() { element("only").checked = !element("only").checked; element("only").fire("change"); pane.settle(); },
    type(text) { element("query").value = text; element("query").fire("input"); pane.settle(); },
    key(key, target = page.list, more = {}) { onKey({ key, target, preventDefault() {}, ...more }); pane.settle(); },
    enter(shiftKey = false) { element("query").fire("keydown", { key: "Enter", shiftKey }); pane.settle(); },
    leave: () => onHide(),
    turns: () => page.list.children.filter((node) => node.className.startsWith("turn")),
    values: () => page.sent.filter((message) => message.type === "streamlit:setComponentValue").map((message) => message.value),
    // The statement at the top of the pane and how far it is read.
    at() {
      const turn = pane.turns().filter((node) => !node.hidden && node.offsetTop <= page.list.scrollTop).pop() || pane.turns().find((node) => !node.hidden);
      return [Number(turn.children[0].children[3].textContent), (page.list.scrollTop - turn.offsetTop) / turn.offsetHeight];
    },
    marked: (name) => pane.turns().flatMap((turn) => turn.children[1].children.flatMap((p) => p.children.filter((one) => one.tag === "mark" && (!name || one.classList.contains(name))))),
  };
  return pane;
}
const stays = ([turn, share], [otherTurn, otherShare], tolerance = 0.03) => turn === otherTurn && Math.abs(share - otherShare) <= tolerance;

// A small meeting: SMITH speaks in 2, 5 and 9, JONES in 3 and 7, the rest is staff.
const speakers = { 2: "SMITH", 3: "JONES", 5: "SMITH", 7: "JONES", 9: "SMITH" };
const turns = Array.from({ length: 12 }, (_, i) => {
  const number = i + 1, speaker = speakers[number] || "KOHN";
  return [number, speaker, `Statement ${number}. ` + `The funds rate in words of ${speaker} goes on and on here. `.repeat(number === 5 ? 60 : 8).trim()];
});
const people = { SMITH: { role: "Governor", scored: true }, JONES: { role: "President, Federal Reserve Bank of X", scored: true }, KOHN: { role: "staff", scored: false } };
const args = (extra) => Object.assign({ meeting: "ann|v1|1", turns, people, member: "SMITH", marks: {}, show: null, height: 560 }, extra);

// ===================================================================== drawing
console.log("\ndrawing");
const script = part("page");
check([...script.matchAll(/element\("([^"]+)"\)/g)].every(([, id]) => html.includes(`id="${id}"`)), "every element the script asks for is in the page");
check(!/innerHTML|insertAdjacentHTML|document\.write|\beval\(|fetch\(|XMLHttpRequest|import\(/.test(script), "no HTML is made from text, nothing is loaded");
check(!/(src|href)=/.test(html.replace(/<!--[\s\S]*?-->/g, "")), "no external resources");

let pane = openPane();
check(same(pane.page.sent[0], { isStreamlitMessage: true, type: "streamlit:componentReady", apiVersion: 1 }), "announces itself to Streamlit");
pane.message({ data: null });
pane.message({ data: { type: "something else" } });
pane.render(args());
const shown = pane.turns().map((turn) => {
  const [name, , role, number] = turn.children[0].children;
  return [Number(number.textContent), name.textContent, role.textContent, turn.children[1].textContent];
});
check(same(shown, turns.map(([number, speaker, text]) => [number, speaker, people[speaker].role, text])), "every statement in order, with number, speaker, role and its exact words");
check(pane.turns()[4].children[1].children.length > 3, "a long statement has several paragraphs");
check(pane.list.scrollTop === 0 && pane.element("place").textContent === "– of 3" && pane.element("back").disabled, "opens at the beginning");
const nasty = "<img src=x onerror=alert(1)> & <b>bold</b>";
const other = openPane();
other.render(args({ turns: [[1, "SMITH", nasty]] }));
check(other.turns()[0].children[1].textContent === nasty, "markup in a statement is shown as text");
const mine = () => pane.turns().filter((turn) => turn.classList.contains("mine")).map((turn) => Number(turn.children[0].children[3].textContent));
check(same(mine(), [2, 5, 9]), "the chosen member's statements are tinted");

// ===================================================================== reruns
console.log("\nreruns of the app");
pane.scroll(1000);
const start = pane.at(), nodes = pane.turns(), messages = pane.page.sent.length;
pane.render(args());
pane.render(args({ marks: { SMITH: "partly" } }));
check(pane.list.scrollTop === 1000 && pane.turns().every((node, i) => node === nodes[i]) && pane.page.sent.length === messages,
      "drawn again: the same nodes, the same place, no message");
const sign = (number) => [pane.turns()[number - 1].children[0].children[1].textContent, pane.turns()[number - 1].children[0].children[1].title];
check(same(sign(2), ["◐", "partly done"]) && same(sign(9), ["◐", "partly done"]) && same(sign(3), ["", ""]), "a mark next to every name of a member already scored");
pane.render(args({ member: "JONES", marks: { SMITH: "done" } }));
check(same(mine(), [3, 7]) && same(sign(5), ["✓", "done"]) && pane.list.scrollTop === 1000, "another member: other statements are tinted, the text does not move");
check(pane.element("only-label").textContent === "Only JONES" && pane.element("place").textContent === "– of 2", "the tools follow the member");

console.log("\nchoosing a member by name");
const name = (number) => pane.turns()[number - 1].children[0].children[0];
check(name(2).tag === "button" && name(1).tag === "span" && !name(1).listeners.click, "only members to be scored can be clicked");
name(2).click();
name(2).click();
name(7).click();
const values = pane.values();
check(same(values.map((value) => value.member), ["SMITH", "SMITH", "JONES"]) && new Set(values.map((value) => value.nonce)).size === 3
      && values.every((value) => same(Object.keys(value), ["member", "nonce"]) && value.nonce.startsWith("ann|v1|1#")), "sends the name and something new for every click, nothing else");
check(pane.list.scrollTop === 1000 && same(mine(), [3, 7]), "and waits for the app");
pane.render(args());

// ===================================================================== the toolbar
console.log("\nprevious and next statement");
const GAP = Number(script.match(/const GAP = (\d+);/)[1]);   // what stays in view above a statement
const top = (number) => pane.turns()[number - 1].offsetTop;
const ledTo = () => turns.map(([number]) => number).find((number) => pane.list.scrollTop === top(number) - GAP);
const counter = () => pane.element("place").textContent;
pane.scroll(0);
const way = [];
for (let i = 0; i < 4; i += 1) { pane.press("next"); way.push([counter(), ledTo()]); }
check(GAP > 60 && same(way, [["1 of 3", 2], ["2 of 3", 5], ["3 of 3", 9], ["1 of 3", 2]]),
      "next: from statement to statement, with the end of what came before it in view; after the last one the first", way);
pane.press("previous");
check(counter() === "3 of 3" && ledTo() === 9, "previous: before the first one comes the last");
pane.press("previous");
check(counter() === "2 of 3" && ledTo() === 5, "... and then one back");
pane.scroll(top(5) + 300);
check(counter() === "2 of 3", "reading on in a long statement: the counter stays with it");
pane.press("previous");
check(counter() === "2 of 3" && ledTo() === 5, "from the middle of a statement: first to its beginning");
pane.scroll(top(7));
check(counter() === "– of 3", "where none of the member's statements is being read, the counter names none");
pane.key("n");
check(counter() === "3 of 3" && ledTo() === 9, "key N does the same as the button");
pane.key("p");
pane.key("n", pane.element("query"));
pane.key("n", pane.list, { ctrlKey: true });
check(counter() === "2 of 3", "key P too; not while typing, and not with Ctrl");
pane.scroll(99999);
check(counter() === "– of 3", "past the member's last statement");
pane.press("next");
check(counter() === "1 of 3" && ledTo() === 2, "... next leads to the first one, not nowhere");
// short statements at the very beginning: several are in view there, and the text cannot be scrolled up further
const opening = openPane();
opening.render(args({ turns: [1, 2, 3, 4, 5].map((number) => [number, "SMITH", "Yes."]).concat(turns.slice(5)) }));
const presses = (id, times) => Array.from({ length: times }, () => { opening.press(id); return opening.element("place").textContent; });
while (opening.element("place").textContent !== "6 of 6") { opening.press("next"); }
let visited = presses("next", 7);
check(same(visited, [1, 2, 3, 4, 5, 6, 1].map((number) => number + " of 6")), "short statements at the top are visited one by one too", visited);
visited = presses("previous", 7);
check(same(visited, [6, 5, 4, 3, 2, 1, 6].map((number) => number + " of 6")), "... and back", visited);

console.log("\nback to the place before a jump");
pane.scroll(700);
pane.press("next");
pane.press("next");
pane.press("back");
check(pane.list.scrollTop === 700, "two jumps in a row: one step back leads to where the coder was reading", pane.list.scrollTop);
pane.press("next");
pane.scroll(pane.list.scrollTop + 60);
const between = pane.list.scrollTop;
pane.press("next");
pane.key("b");
check(pane.list.scrollTop === between, "a jump, reading on, another jump: back to the place in between");
pane.press("back");
check(pane.list.scrollTop === 700, "... and back once more");

console.log("\nonly this member");
pane.scroll(top(3) + 100);
const reading = pane.at();
pane.toggleOnly();
check(same(pane.turns().filter((turn) => !turn.hidden).map((turn) => Number(turn.children[0].children[3].textContent)), [2, 5, 9]) && ledTo() === 5,
      "everybody else is hidden; the member's next statement comes into view");
pane.toggleOnly();
check(stays(pane.at(), reading), "switched off again: back at the old place", [reading, pane.at()]);
pane.toggleOnly();
pane.scroll(top(5) + 400);
const inside = pane.at();
pane.toggleOnly();
check(stays(pane.at(), inside), "after scrolling in between: what is on screen stays, now with its context", [inside, pane.at()]);
pane.toggleOnly();
pane.render(args({ member: "JONES" }));
check(pane.list.scrollTop === 0 && pane.turns().filter((turn) => !turn.hidden).length === 2, "another member while the switch is on: that member's statements from the beginning");
pane.toggleOnly();
check(stays(pane.at(), inside), "switched off: the place in the whole discussion was kept", [inside, pane.at()]);
pane.render(args());
pane.press("next");
pane.render(args({ member: "JONES" }));
pane.toggleOnly();
pane.press("back");
check(!pane.element("only").checked && stays(pane.at(), inside), "back to a statement that is hidden: everybody is shown again");
pane.render(args());

console.log("\nsearch");
pane.scroll(800);
pane.type("words of smith");
check(pane.element("count").textContent === "76 found" && pane.marked().length === 76 && pane.list.scrollTop === 800, "typing counts and marks the matches, and does not move the text", pane.element("count").textContent);
check(same(pane.turns().map((turn) => turn.children[1].textContent), turns.map(([, , text]) => text)), "the marked text is still the same text");
const here = pane.at()[0];
pane.enter();
const firstHit = pane.element("count").textContent;
const active = () => { const now = pane.marked("now"); return now.length === 1 && now[0].getBoundingClientRect().top >= 100 && now[0].getBoundingClientRect().bottom <= 600; };
const hitIn = () => Number(pane.marked("now")[0].parent.parent.parent.children[0].children[3].textContent);
check(active() && hitIn() >= here && hitIn() <= here + 3, "Enter: the first match from here on, in view", [firstHit, here, hitIn()]);
pane.enter();
pane.enter(true);
check(pane.element("count").textContent === firstHit && active(), "Enter and Shift + Enter go forth and back");
const seen = new Set();
for (let i = 0; i < 76; i += 1) { pane.press("hit-next"); if (!active()) { break; } seen.add(pane.element("count").textContent); }
check(seen.size === 76 && pane.element("count").textContent === firstHit, "all matches in turn, then from the beginning again");
// a new search, and Enter before the pause after which typing starts it
pane.scroll(800);
pane.element("query").value = "words of jones";
pane.element("query").fire("input");
pane.element("query").fire("keydown", { key: "Enter", shiftKey: false });
check(active() && pane.marked("now")[0].textContent === "words of JONES" && pane.element("count").textContent.endsWith(" of 16"),
      "Enter right after typing: the new search, not the one before", pane.element("count").textContent);
pane.settle();
check(active(), "... and the pause that ends later changes nothing");
pane.scroll(800);
pane.type("jones");
pane.press("hit-previous");
check(active() && hitIn() <= here, "the previous match from here", [pane.element("count").textContent, hitIn()]);
pane.type("nobody said this");
check(pane.element("count").textContent === "no match" && pane.element("hit-next").disabled && pane.marked().length === 0, "no match");
pane.toggleOnly();
pane.type("words of");
check(pane.element("count").textContent === "76 found", "with only this member shown, only there");
pane.toggleOnly();
check(pane.element("count").textContent !== "76 found" && pane.marked().length > 76, "with everybody shown, everywhere");
pane.element("query").fire("keydown", { key: "Escape" });
check(pane.element("query").value === "" && pane.element("count").textContent === "" && pane.marked().length === 0, "Escape clears the search");
pane.key("/");
check(pane.page.focused === pane.element("query"), "the key / leads to the search box");

// ===================================================================== a passage the app asks for
console.log("\nshow in discussion");
const text5 = turns[4][2], from = text5.indexOf("goes on", 2500), passage = { id: "s-1", parts: [[5, from, from + 40], [9, 0, 12]] };
pane.scroll(0);
pane.render(args({ show: passage }));
const inView = () => { const box = pane.marked("quote")[0].getBoundingClientRect(); return box.top >= 100 && box.bottom <= 600; };
check(inView() && pane.marked("quote").map((node) => node.textContent).join("") === text5.slice(from, from + 40) + "Statement 9.", "brings the passage into view and marks every part of it");
const at = pane.list.scrollTop;
pane.scroll(at + 900);
pane.render(args({ show: passage, marks: { SMITH: "done" } }));
check(pane.list.scrollTop === at + 900, "the same request is followed once, whatever else is drawn again");
pane.render(args({ show: { ...passage, id: "s-2" } }));
check(pane.list.scrollTop === at && inView(), "asked for again: shown again");
pane.press("back");
check(pane.list.scrollTop === at + 900, "and back");
pane.type("goes on and");
check(pane.marked("quote").map((node) => node.textContent).join("") === text5.slice(from, from + 40) + "Statement 9." && pane.marked().length > 90,
      "passage and matches are marked side by side", pane.marked().length);
pane.type("");
pane.toggleOnly();
pane.render(args({ member: "JONES", show: { id: "s-3", parts: [[4, 0, 10]] } }));
check(!pane.element("only").checked && inView(), "a passage that is hidden by the switch: everybody is shown again");
pane.render(args({ show: null }));
check(pane.marked().length === 0, "the mark goes when the app no longer asks for it");
pane = openPane(new Map(), { open: false });
pane.render(args({ show: passage }));
check(pane.list.scrollTop === 0, "while another tab of the page is open, the request waits");
pane.resize({ open: true });
check(inView() && pane.list.scrollTop > 0, "... until the pane is visible");

// ===================================================================== the place is kept
console.log("\nthe coder's place");
const tab = new Map();
pane = openPane(tab);
pane.render(args());
pane.scroll(1234);
const left = pane.at();
pane.resize({ columns: 90, height: 700 });
check(stays(pane.at(), left), "a wider window: the same words on top", [left, pane.at()]);
pane.resize({ columns: 40, height: 400 });
check(stays(pane.at(), left), "a narrower one", [left, pane.at()]);
for (let i = 0; i < 20; i += 1) { pane.resize({ columns: 40 + (i % 5) * 13 }); }
check(stays(pane.at(), left), "twenty changes of size: it does not drift", [left, pane.at()]);
pane.resize({ open: false });
pane.resize({ open: true, columns: 60, height: 500 });
check(pane.list.scrollTop === 1234, "behind another tab and back", pane.list.scrollTop);

let again = openPane(tab);
again.render(args());
check(stays(again.at(), left), "drawn anew (a reload, a new session): the old place");
again = openPane(tab, { columns: 100, open: false });
again.render(args());
again.resize({ open: true });
check(stays(again.at(), left), "... also when it was hidden at first and has another width", [left, again.at()]);
again = openPane(tab);
again.render(args({ meeting: "bob|v1|1" }));
check(again.list.scrollTop === 0, "another coder begins at the beginning");
pane.scroll(321);
pane.list.scrollTop = 1500;
pane.page.scrolled = false;
pane.list.fire("scroll");   // scrolled, and the page is left at once
pane.leave();
again = openPane(tab);
again.render(args());
check(again.list.scrollTop === 1500, "leaving at once after scrolling: kept too", again.list.scrollTop);

const second = turns.slice(0, 8);
pane.render(args({ meeting: "ann|v1|2", turns: second }));
check(pane.list.scrollTop === 0 && pane.turns().length === 8 && pane.element("back").disabled, "another meeting opens at its beginning");
pane.scroll(555);
pane.render(args());
check(pane.list.scrollTop === 1500 && pane.turns().length === 12, "back in the first meeting: where it was left");
pane.render(args({ meeting: "ann|v1|2", turns: second }));
check(pane.list.scrollTop === 555, "... and in the second");

pane = openPane(tab);
pane.render(args({ meeting: "ann|v1|3", show: { id: "s-9", parts: [[9, 0, 5]] } }));
const quoted = pane.list.scrollTop;
pane.scroll(200);
again = openPane(tab);
again.render(args({ meeting: "ann|v1|3", show: { id: "s-9", parts: [[9, 0, 5]] } }));
check(quoted > 200 && again.list.scrollTop === 200 && again.marked("quote").length === 1, "drawn anew with a request that was met before: no jump");
for (const broken of ["not json", "null", "{\"place\":{\"turn\":99,\"part\":0}}"]) {
  again = openPane(new Map([["fomc_stance_reader::ann|v1|1", broken]]));
  again.render(args());
  if (again.list.scrollTop !== 0) { check(false, "a damaged memory is ignored", broken); }
}
again = openPane(null);
again.render(args());
again.scroll(600);
again.press("next");
check(again.element("place").textContent === "2 of 3", "without localStorage the pane works all the same", again.at());

console.log("\nthe Tab key");
pane = openPane();
pane.render(args());
const stops = () => pane.turns().filter((turn) => turn.children[0].children[0].tabIndex === 0 && turn.children[0].children[0].tag === "button").map((turn) => Number(turn.children[0].children[3].textContent));
const visible = () => pane.turns().filter((turn) => turn.offsetTop <= pane.list.scrollTop + 500 && turn.offsetTop + turn.offsetHeight > pane.list.scrollTop && turn.children[0].children[0].tag === "button")
  .map((turn) => Number(turn.children[0].children[3].textContent));
const ok = [];
for (const y of [0, 400, 2500, 99999]) { pane.scroll(y); ok.push(visible().every((number) => stops().includes(number)) && stops().length <= visible().length + 1); }
check(ok.every(Boolean), "reaches the names in view only", ok);

// ===================================================================== the real meetings
console.log("\nthe real meetings");
let slowest = 0, exact = true, kept = true;
for (const meeting of meetings) {
  const scored = new Set(meeting.members.map((one) => one.speaker));
  const real = {
    meeting: "real|" + meeting.meeting_id, turns: meeting.turns.map((turn) => [turn.n, turn.speaker, turn.text]), marks: {}, show: null,
    people: Object.fromEntries(meeting.participants.map((one) => [one.speaker, { role: one.role, scored: scored.has(one.speaker) }])), member: meeting.members[0].speaker,
  };
  const pages = new Map();
  const first = openPane(pages);
  const began = performance.now();
  first.render(real);
  first.type("the");
  slowest = Math.max(slowest, performance.now() - began);
  exact = exact && same(first.turns().map((turn) => turn.children[1].textContent), real.turns.map((turn) => turn[2]));
  first.scroll(Math.round(first.list.contentHeight * 0.6));
  const before = first.at();
  const later = openPane(pages, { columns: 75 });
  later.render(real);
  kept = kept && stays(first.at(), before) && stays(later.at(), before);
}
check(exact, "every statement of every meeting is shown to the letter, also with matches marked");
check(kept, "every meeting reopens at the same words");
check(slowest < 4000, "the longest one is drawn and searched quickly", Math.round(slowest) + " ms");

console.log(failures ? `\n${failures} FAILED` : "\nAll reading-pane checks passed.");
process.exit(failures ? 1 : 0);
