// Exercises core/reader/index.html, the reading pane, without a browser.
//
//   node tests/test_reader.js
//
// Two parts. The first calls the functions of the component's "logic" script
// (search, paragraphs, positions), also on every statement in data/meetings. The
// second runs the "page" script against a small fake page. The fake page has a
// simple layout (lines of a fixed height, a folded statement of one line, a pane
// of a given size, a scroll position that cannot leave the text), so that the
// checks can ask what matters most: does the statement that is being read stay
// where it is in the view?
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
const wholeWords = (text, query) => Logic.finder(query, true)(Logic.fold(text)).map(([from]) => from);
check(same(wholeWords("Don, I don't know; Don's view, and London's", "don"), [0, 19]) && same(wholeWords("Black, BLACK. blackout 2black", "black"), [0, 7]),
      "a name is found as a word of its own only", wholeWords("Don, I don't know; Don's view, and London's", "don"));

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
const script = part("page");
const GAP = Number(script.match(/const GAP = (\d+);/)[1]);   // what stays in view above a statement

class Node {
  constructor(tag, page) {
    Object.assign(this, { tag, page, children: [], parent: null, className: "", title: "", hidden: false, disabled: false, value: "",
                          checked: false, tabIndex: 0, listeners: {}, attributes: {}, top: 0, length: null });
  }
  set innerHTML(_) { throw new Error("text must never be set as HTML"); }
  get textContent() { return this.children.map((child) => (typeof child === "string" ? child : child.textContent)).join(""); }
  set textContent(text) { this.children = [String(text)]; this.length = null; }
  append(...nodes) { this.length = null; for (const node of nodes) { if (typeof node !== "string") { node.parent = this; } this.children.push(node); } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  get textLength() { return this.length === null ? (this.length = this.textContent.length) : this.length; }   // of a paragraph
  addEventListener(type, listener) { (this.listeners[type] = this.listeners[type] || []).push(listener); }
  fire(type, event = {}) { for (const listener of this.listeners[type] || []) { listener(Object.assign({ target: this, preventDefault() {} }, event)); } }
  // A click reaches the parents and the document. detail is 1 for the mouse, 0 for the keyboard.
  click(detail = 0) {
    if (this.disabled) { return; }
    for (let node = this; node; node = node.parent) { node.fire("click", { target: this, detail }); }
    this.page.clicked({ target: this, detail });
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  focus() { this.page.focused = this; }
  get classList() {
    const names = () => this.className.split(" ").filter(Boolean);
    const set = (name, on) => { this.className = names().filter((one) => one !== name).concat(on ? [name] : []).join(" "); };
    return { add: (name) => set(name, true), remove: (name) => set(name, false), toggle: set, contains: (name) => names().includes(name) };
  }
  // --- layout: every child of the list is a block; a statement is a head and its paragraphs, or one line if it is
  // folded (a short one is shown whole, beside the name)
  lines(paragraph) { return Math.ceil(paragraph.textLength / this.page.columns); }
  get isLine() { return this.classList.contains("folded") && this.classList.contains("foldable"); }
  get offsetHeight() {
    if (this.hidden || !this.page.open) { return 0; }
    if (this.isLine) { return LINE; }
    if (this.classList.contains("folded")) { return this.children[1].children.reduce((sum, p) => sum + this.lines(p), 0) * LINE; }
    if (this.className.startsWith("turn")) { return HEAD + this.children[1].children.reduce((sum, p) => sum + this.lines(p) * LINE, 0); }
    return this.className === "end" ? this.page.height : HEAD;
  }
  get offsetTop() {
    if (!this.page.open) { return 0; }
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
    if (this.parent.className === "head") {   // the name: it stays in view as long as its statement does
      const turn = this.parent.parent, line = Math.max(turn.offsetTop, Math.min(this.page.list.scrollTop, turn.offsetTop + turn.offsetHeight - HEAD));
      return { top: 100 + line - this.page.list.scrollTop, bottom: 100 + line + HEAD - this.page.list.scrollTop };
    }
    const paragraph = this.parent, body = paragraph.parent, turn = body.parent;   // a mark in a statement
    if (turn.isLine) {   // on the line, or not on the page
      const line = 100 + turn.offsetTop - this.page.list.scrollTop;
      return body.children[0] === paragraph ? { top: line, bottom: line + LINE } : { top: 0, bottom: 0 };
    }
    let y = turn.offsetTop + HEAD;
    for (const other of body.children) { if (other === paragraph) { break; } y += this.lines(other) * LINE; }
    const before = paragraph.children.slice(0, paragraph.children.indexOf(this)).map((one) => (typeof one === "string" ? one : one.textContent)).join("");
    y += Math.floor(before.length / this.page.columns) * LINE;
    return { top: 100 + y - this.page.list.scrollTop, bottom: 100 + y + LINE - this.page.list.scrollTop };
  }
}

// One instance of the component. ``storage`` is the browser's localStorage.
function openPane(storage = new Map(), { columns = 60, height = 500, open = true } = {}) {
  const page = { columns, height, open, focused: null, scrolled: false, sent: [], ids: {}, now: 1e12, clicked() {} };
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
                addEventListener(type, listener) { if (type === "keydown") { onKey = listener; } if (type === "click") { page.clicked = listener; } } },
    Date: { now: () => page.now },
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
    toggle(id) { if (element(id).disabled) { return; } element(id).checked = !element(id).checked; element(id).fire("change"); pane.settle(); },
    toggleOnly() { pane.toggle("only"); },
    type(text) { element("query").value = text; element("query").fire("input"); pane.settle(); },
    key(key, target = page.list, more = {}) { onKey({ key, target, preventDefault() {}, ...more }); pane.settle(); },
    enter(shiftKey = false) { element("query").fire("keydown", { key: "Enter", shiftKey }); pane.settle(); },
    leave: () => onHide(),
    read(seconds = 30) { page.now += seconds * 1000; },   // the text stands still
    turns: () => page.list.children.filter((node) => node.className.startsWith("turn")),
    values: () => page.sent.filter((message) => message.type === "streamlit:setComponentValue").map((message) => message.value),
    // The statement at the top of the pane and how far it is read.
    at() {
      const turn = pane.turns().filter((node) => !node.hidden && node.offsetTop <= page.list.scrollTop).pop() || pane.turns().find((node) => !node.hidden);
      return [numberOf(turn), (page.list.scrollTop - turn.offsetTop) / turn.offsetHeight];
    },
    // What the coder is taken to be reading: the statement at the reading line, GAP below the top of the pane, or, where
    // that is a folded line, the next one in view that is open. With how it stands in the view.
    reading() {
      const inPage = pane.turns().filter((node) => !node.hidden), y = page.list.scrollTop;
      if (y < 1) { return pane.standing(numberOf(inPage[0])); }   // the beginning of the text
      const from = Math.max(0, inPage.filter((node) => node.offsetTop <= y + GAP).length - 1);
      const below = inPage.slice(from).filter((node, i) => i === 0 || node.offsetTop <= y + page.height - GAP);
      return pane.standing(numberOf(below.find((node) => !node.classList.contains("folded")) || below[0]));
    },
    // How a statement stands: the pixels from the top of the view to its beginning or, where that is above, the share of it that is.
    standing(number) {
      const turn = pane.turns().find((node) => numberOf(node) === number), top = turn.offsetTop - page.list.scrollTop;
      return { number, top, share: top < 0 ? -top / turn.offsetHeight : 0, folded: turn.classList.contains("folded") };
    },
    // Whether it stands as it did then. If it was opened or folded since: from its beginning. At the very top of the text it may stand higher.
    stands(then, pixels = 1) {
      const now = pane.standing(then.number);
      if (then.top >= 0) { return Math.abs(now.top - then.top) <= pixels || (page.list.scrollTop === 0 && now.top < then.top); }
      return now.folded !== then.folded ? now.top === 0 : now.top <= pixels && Math.abs(now.share - then.share) <= 0.003 + pixels / 100;
    },
    marked: (name) => pane.turns().flatMap((turn) => turn.children[1].children.flatMap((p) => p.children.filter((one) => one.tag === "mark" && (!name || one.classList.contains(name))))),
  };
  return pane;
}
// A part of a statement's head: "name", "called", "mark", "role", "number" or "size".
function partOf(turn, name) { return turn.children[0].children.find((one) => one.className.split(" ")[0] === name); }
function numberOf(turn) { return Number(partOf(turn, "number").textContent); }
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
check([...script.matchAll(/element\("([^"]+)"\)/g)].every(([, id]) => html.includes(`id="${id}"`)), "every element the script asks for is in the page");
check(!/innerHTML|insertAdjacentHTML|document\.write|\beval\(|fetch\(|XMLHttpRequest|import\(/.test(script), "no HTML is made from text, nothing is loaded");
check(!/(src|href)=/.test(html.replace(/<!--[\s\S]*?-->/g, "")), "no external resources");

let pane = openPane();
check(same(pane.page.sent[0], { isStreamlitMessage: true, type: "streamlit:componentReady", apiVersion: 1 }), "announces itself to Streamlit");
pane.message({ data: null });
pane.message({ data: { type: "something else" } });
pane.render(args());
const shown = pane.turns().map((turn) => {
  return [numberOf(turn), partOf(turn, "name").textContent, partOf(turn, "role").textContent, turn.children[1].textContent];
});
check(same(shown, turns.map(([number, speaker, text]) => [number, speaker, people[speaker].role, text])), "every statement in order, with number, speaker, role and its exact words");
check(pane.turns()[4].children[1].children.length > 3, "a long statement has several paragraphs");
check(pane.list.scrollTop === 0 && pane.element("place").textContent === "– of 3" && pane.element("back").disabled, "opens at the beginning");
const nasty = "<img src=x onerror=alert(1)> & <b>bold</b>";
const other = openPane();
other.render(args({ turns: [[1, "SMITH", nasty]] }));
check(other.turns()[0].children[1].textContent === nasty, "markup in a statement is shown as text");
const mine = () => pane.turns().filter((turn) => turn.classList.contains("mine")).map((turn) => numberOf(turn));
check(same(mine(), [2, 5, 9]), "the chosen member's statements are tinted");

// ===================================================================== reruns
console.log("\nreruns of the app");
pane.scroll(1000);
const start = pane.at(), nodes = pane.turns(), messages = pane.page.sent.length;
pane.render(args());
pane.render(args({ marks: { SMITH: "partly" } }));
check(pane.list.scrollTop === 1000 && pane.turns().every((node, i) => node === nodes[i]) && pane.page.sent.length === messages,
      "drawn again: the same nodes, the same place, no message");
const sign = (number) => [partOf(pane.turns()[number - 1], "mark").textContent, partOf(pane.turns()[number - 1], "mark").title];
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
check(same(pane.turns().filter((turn) => !turn.hidden).map((turn) => numberOf(turn)), [2, 5, 9]) && ledTo() === 5,
      "everybody else is hidden; the member's next statement comes into view");
pane.toggleOnly();
check(stays(pane.at(), reading), "switched off again: back at the old place", [reading, pane.at()]);
pane.toggleOnly();
pane.scroll(top(5) + 400);
const inside = pane.at();
pane.toggleOnly();
check(stays(pane.at(), inside), "after scrolling in between: what is on screen stays, now with its context", [inside, pane.at()]);
pane.press("back");
check(stays(pane.at(), reading), "... and Back leads to where the coder was before the switch", [reading, pane.at()]);
pane.scroll(top(5) + 400);
pane.toggleOnly();
pane.render(args({ member: "JONES" }));
check(pane.list.scrollTop === 0 && pane.turns().filter((turn) => !turn.hidden).length === 2, "another member while the switch is on: that member's statements from the beginning");
pane.toggleOnly();
check(stays(pane.at(), inside), "switched off: the place in the whole discussion was kept", [inside, pane.at()]);
pane.render(args());
pane.press("next");
pane.render(args({ member: "JONES" }));
const atNext = pane.at();
pane.toggleOnly();
pane.press("back");
check(!pane.element("only").checked && stays(pane.at(), atNext), "back to a statement that is hidden: everybody is shown again", [atNext, pane.at()]);
pane.press("back");
check(stays(pane.at(), inside), "... and further back", [inside, pane.at()]);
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
const hitIn = () => numberOf(pane.marked("now")[0].parent.parent.parent);
check(active() && hitIn() >= here && hitIn() <= here + 3, "Enter: the first match from here on, in view", [firstHit, here, hitIn()]);
pane.enter();
pane.enter(true);
check(pane.element("count").textContent === firstHit && active(), "Enter and Shift + Enter go forth and back");
const seen = new Set(), count = () => pane.element("count").textContent;
while (count() !== "none below" && active()) { seen.add(count()); pane.press("hit-next"); }
const lastPlace = pane.list.scrollTop;
pane.press("hit-next");
check(count() === "none below" && pane.list.scrollTop === lastPlace && active(), "after the last match there is none below: nothing moves");
pane.press("hit-previous");
check(count() === "75 of 76", "... and the way up goes on from it", count());
while (count() !== "none above" && active()) { seen.add(count()); pane.press("hit-previous"); }
check(seen.size === 76 && count() === "none above", "all matches in turn, up to the first one", [seen.size, count()]);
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
pane.type("of jones");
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
check(pane.page.focused === pane.list, "the text gets the keyboard: the space bar reads on there, instead of pressing the button again");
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
const left = pane.reading();
pane.resize({ columns: 90, height: 700 });
check(pane.stands(left), "a wider window: what is being read stays where it is", [left, pane.standing(left.number)]);
pane.resize({ columns: 40, height: 400 });
check(pane.stands(left), "a narrower one", [left, pane.standing(left.number)]);
for (let i = 0; i < 20; i += 1) { pane.resize({ columns: 40 + (i % 5) * 13 }); }
check(pane.stands(left), "twenty changes of size: it does not drift", [left, pane.standing(left.number)]);
pane.resize({ open: false });
pane.resize({ open: true, columns: 60, height: 500 });
check(pane.list.scrollTop === 1234, "behind another tab and back", pane.list.scrollTop);

let again = openPane(tab);
again.render(args());
check(again.stands(left) && again.list.scrollTop === 1234, "drawn anew (a reload, a new session): the old place");
again = openPane(tab, { columns: 100, open: false });
again.render(args());
again.resize({ open: true });
check(again.stands(left), "... also when it was hidden at first and has another width", [left, again.standing(left.number)]);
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
for (const broken of ["not json", "null", "{\"place\":{\"turn\":99,\"above\":0}}", "{\"place\":{\"turn\":3,\"part\":0.5}}", "{\"place\":{\"turn\":3,\"above\":null}}"]) {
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
const stops = () => pane.turns().filter((turn) => turn.children[0].children[0].tabIndex === 0 && turn.children[0].children[0].tag === "button").map((turn) => numberOf(turn));
const visible = () => pane.turns().filter((turn) => turn.offsetTop <= pane.list.scrollTop + 500 && turn.offsetTop + turn.offsetHeight > pane.list.scrollTop && turn.children[0].children[0].tag === "button")
  .map((turn) => numberOf(turn));
const ok = [];
for (const y of [0, 400, 2500, 99999]) { pane.scroll(y); ok.push(visible().every((number) => stops().includes(number)) && stops().length <= visible().length + 1); }
check(ok.every(Boolean), "reaches the names in view only", ok);

// ===================================================================== what the others said is folded
console.log("\nfolded statements");
// CHAIR speaks in 2 and 8, SMITH (to be scored) in 4 and 9; KOHN is staff, BROWN a member who was not drawn
const cast = { 2: "CHAIR", 4: "SMITH", 5: "BROWN", 8: "CHAIR", 9: "SMITH", 10: "BROWN" };
const mixed = Array.from({ length: 14 }, (_, i) => {
  const number = i + 1, speaker = cast[number] || "KOHN", times = { 1: 70, 5: 45, 9: 30, 12: 50 }[number] || 9;
  return [number, speaker, number === 10 ? "Yes, Mr. Chairman." : `Statement ${number}. ` + `Here ${speaker} speaks about the funds rate, word by word. `.repeat(times).trim()];
});
const company = { CHAIR: { role: "Chair", called: "Ann", scored: false, aside: false }, SMITH: { role: "Governor", called: "", scored: true, aside: false },
                  BROWN: { role: "Governor", called: "Bill", scored: false, aside: true }, KOHN: { role: "staff", called: "Don", scored: false, aside: true } };
const shut = (extra) => args({ meeting: "ann|v1|5", turns: mixed, people: company, ...extra });
const folds = new Map();
pane = openPane(folds);
pane.render(shut());
const node = (number) => pane.turns()[number - 1], who = (number) => node(number).children[0].children[0];
const isFolded = (number) => node(number).classList.contains("folded");
const foldedNow = () => mixed.map(([number]) => number).filter(isFolded);
const others = [1, 3, 5, 6, 7, 10, 11, 12, 13, 14];
const nodeTop = (number) => node(number).offsetTop - pane.list.scrollTop;
const nine = () => nodeTop(9);
const nowIn = () => { const mark = pane.marked("now")[0], box = mark.getBoundingClientRect(); return { number: numberOf(mark.parent.parent.parent), seen: box.top >= 100 && box.bottom <= 600 }; };
check(same(foldedNow(), others), "everybody but the members to score and the Chair is folded", foldedNow());
check(same(pane.turns().map((turn) => turn.children[1].textContent), mixed.map(([, , text]) => text)), "their words are in the page all the same, to the letter");
check(partOf(node(1), "size").textContent === mixed[0][2].split(" ").length.toLocaleString("en-US") + " words", "a folded line says how many words it holds", partOf(node(1), "size").textContent);
check(who(1).tag === "button" && who(10).tag === "span" && who(2).tag === "span" && who(4).title === "Score SMITH", "its name opens it; a short statement is whole as it is, and the Chair is never folded");
check(partOf(node(5), "called").textContent === "(Bill)" && partOf(node(4), "called").textContent === "" && node(5).title === "Governor" && node(2).title === "", "the first name stands beside the name; a folded line tells the role when the mouse is on it");
check(pane.list.scrollTop === 0, "opens at the very beginning", pane.list.scrollTop);
pane.scroll(150);
const quiet = pane.list.scrollTop, sentBefore = pane.page.sent.length, topOf5 = node(5).offsetTop;
node(5).children[1].children[0].click();   // somewhere in the line
pane.settle();
check(!isFolded(5) && who(5).attributes["aria-expanded"] === "true" && node(5).offsetTop === topOf5 && pane.list.scrollTop === quiet, "a click anywhere in the line opens it, and nothing above it moves");
check(node(5).offsetHeight > 500 && same(foldedNow(), others.filter((number) => number !== 5)), "... this one only");
node(5).children[1].children[0].click();
check(!isFolded(5), "a click into the open text does not fold it: text can be selected");
node(10).children[1].children[0].click();
check(isFolded(10), "nor does a click on a short statement do anything");
pane.scroll(node(5).offsetTop + 300);
who(5).click();
pane.settle();
check(isFolded(5) && who(5).attributes["aria-expanded"] === "false" && pane.list.scrollTop === node(5).offsetTop, "folded from its middle by its name: its line is at the top of the pane");
check(pane.page.sent.length === sentBefore, "the app hears nothing of it");

pane.scroll(node(9).offsetTop + 100);
const held = pane.at();
pane.toggle("all");
check(foldedNow().length === 0 && same(pane.at(), held), "Unfold all: everything is open, and the same words are on top", [held, pane.at()]);
pane.toggle("all");
check(same(foldedNow(), others) && same(pane.at(), held), "switched off: folded again, the same words on top", [held, pane.at()]);
pane.scroll(node(5).offsetTop + 5);
const under = pane.standing(8);
pane.toggle("all");
check(under.top > 0 && under.top < 200 && nodeTop(8) === under.top && !isFolded(7), "with folded lines on top: the statement below them that is being read stays where it is", [under, nodeTop(8)]);
pane.toggle("all");
check(nodeTop(8) === under.top && pane.list.scrollTop === node(5).offsetTop + 5, "... and the lines come back above it", nodeTop(8));
pane.scroll(0);
pane.toggle("all");
const opening2 = pane.list.scrollTop;
pane.toggle("all");
check(opening2 === 0 && pane.list.scrollTop === 0, "at the very beginning: it stays there");

pane.scroll(node(8).offsetTop + 30);
const reading2 = pane.at();
pane.toggleOnly();
check(pane.element("all").disabled && pane.turns().filter((turn) => turn.offsetHeight).length === 2, "only this member: the folded lines are gone too, and there is nothing to unfold");
pane.toggleOnly();
check(!pane.element("all").disabled && same(foldedNow(), others) && stays(pane.at(), reading2), "... and come back as they were", [reading2, pane.at()]);
pane.scroll(0);
pane.press("next");
check(counter() === "1 of 2" && pane.list.scrollTop === Math.max(0, node(4).offsetTop - GAP), "previous and next lead past the folded lines");

// reading further down, the coder goes back to an earlier match in a folded statement: the text being read stays put
pane.scroll(node(12).offsetTop - 30);
const readingAt = pane.at();
pane.type("here brown");
pane.press("hit-previous");
check(same(nowIn(), { number: 5, seen: true }) && !isFolded(5), "back to an earlier match in a folded statement", nowIn());
pane.press("back");
check(stays(pane.at(), readingAt), "... and Back to the very place, though what stands above it is longer now", [readingAt, pane.at()]);
pane.type("");
pane.toggle("all");
pane.toggle("all");
// "Back" to a place among folded lines that have been opened since: the line at the reading line stands where it stood
pane.scroll(node(12).offsetTop + 10);
const amongLines = pane.reading();
pane.press("previous");
pane.toggle("all");
pane.press("back");
check(amongLines.folded && amongLines.top > 0 && nodeTop(amongLines.number) === amongLines.top, "back to a line that is open now: its statement begins where the line stood", [amongLines, pane.reading()]);
pane.toggle("all");
// ... and in the middle of a statement that has been folded since: its line
pane.toggle("all");
pane.scroll(node(12).offsetTop + 400);
pane.press("previous");
pane.toggle("all");
pane.press("back");
check(isFolded(12) && nodeTop(12) === 0, "back into a statement that is folded now: its line is on top", nodeTop(12));
// led to a statement, the coder opens the line above it to see what it replies to: the statement moves down
pane.scroll(0);
pane.press("next");
pane.press("next");
const ledTo4 = () => nodeTop(4) === GAP;
check(counter() === "2 of 2" && pane.list.scrollTop === node(9).offsetTop - GAP, "led to the member's second statement");
who(7).click();
pane.settle();
const pushed = node(9).offsetTop - pane.list.scrollTop;
pane.press("next");
check(pushed > GAP + 100 && counter() === "2 of 2" && pane.list.scrollTop === node(9).offsetTop - GAP, "... opens what stands before it, and \"next\" leads back to that statement, not past it", [pushed, counter()]);
who(7).click();
pane.settle();
pane.press("previous");
check(counter() === "1 of 2", "... and \"previous\" to the one before", counter());
pane.press("next");
pane.press("next");
check(counter() === "1 of 2" && ledTo4(), "led to the first statement, right below a folded line");
pane.type("statement 3");
pane.enter();
check(!isFolded(3) && counter() === "– of 2" && !ledTo4(), "the search opens that line: the counter no longer names the statement that has moved down", counter());
pane.press("next");
check(counter() === "1 of 2" && ledTo4(), "... and \"next\" leads to it again, not past it", counter());
pane.type("");
pane.toggle("all");
pane.toggle("all");
pane.scroll(0);
pane.type("statement 1.");
pane.enter();
pane.press("next");
check(!isFolded(1) && ledTo4(), "led to a statement below one that the search has opened");
pane.type("smith speaks");
pane.enter();
check(isFolded(1) && ledTo4(), "a match in view: the one that is closed stands above, the text in view stays");
pane.toggle("all");
check(ledTo4(), "... and Unfold all still keeps the statement in its place", nodeTop(4));
pane.toggle("all");
pane.type("");
// "Unfold all" and "only this member" keep the statement in view to which a button has just led
for (const id of ["all", "only"]) {
  pane.scroll(0);
  pane.press("next");
  if (id === "only") { pane.toggleOnly(); pane.press("next"); } else { pane.press("next"); }
  const wasAt = nine(), name9 = counter();
  pane.toggle(id);
  check(nine() === wasAt && counter() === name9 && name9 === "2 of 2", `${id === "all" ? "Unfold all" : "everybody again"}: the statement the coder was led to stays where it is in the view`, [wasAt, nine(), counter()]);
  pane.press("next");
  check(counter() === "1 of 2", "... and \"next\" goes on from there", counter());
  if (id === "all") { pane.toggle("all"); }
}
// at the top of "only this member": there is no place above it to fall back to
for (const way of ["switched off", "drawn anew", "another meeting"]) {
  const memory = new Map(), one = openPane(memory);
  one.render(shut());
  one.scroll(one.turns()[8].offsetTop);
  one.toggleOnly();
  one.scroll(0);
  const first = () => one.turns()[3].offsetTop - one.list.scrollTop;
  if (way === "switched off") { one.toggleOnly(); check(first() > 0 && first() < 200, "switched off at the top of the member's list: the first statement stays in view", first()); continue; }
  if (way === "another meeting") { one.render(shut({ meeting: "ann|v1|7" })); one.render(shut()); check(first() === GAP, "... also after another meeting", first()); continue; }
  one.leave();
  const anew1 = openPane(memory);
  anew1.render(shut());
  check(anew1.standing(4).top === GAP, "... also when the pane is drawn anew", anew1.standing(4));
}
// another member chosen while the pane is hidden behind another tab, with the switch on
const hidden = openPane(new Map());
const two = { ...company, BROWN: { role: "Governor", called: "Bill", scored: true, aside: false } };
hidden.render(shut({ people: two }));
hidden.toggleOnly();
hidden.resize({ open: false });
hidden.render(shut({ people: two, member: "BROWN" }));
hidden.render(shut({ meeting: "ann|v1|8" }));
hidden.render(shut({ people: two, member: "BROWN" }));
hidden.resize({ open: true });
check(hidden.standing(5).top === GAP, "a member chosen while the pane is hidden: later the pane opens at their first statement", hidden.standing(5));
pane.scroll(0);
pane.press("next");
pane.press("next");

pane.type("kohn speaks about");
const inFolded = Number(pane.element("count").textContent.split(" ")[0]);
check(inFolded === mixed.filter(([, speaker]) => speaker === "KOHN").reduce((sum, [, , text]) => sum + text.split("KOHN speaks about").length - 1, 0), "the search counts what is folded too", pane.element("count").textContent);
pane.scroll(0);
pane.enter();
check(same(nowIn(), { number: 1, seen: true }) && !isFolded(1) && isFolded(3), "Enter: the statement with the match opens, the others stay folded", nowIn());
const redrawn = openPane(folds);
redrawn.render(shut());
check(!redrawn.turns()[0].classList.contains("folded"), "... and is still open when the pane is drawn anew, also if nothing had to move");
pane.scroll(node(6).offsetTop + 8);
pane.type("nothing like it");
pane.type("kohn speaks about");
pane.enter();
check(same(nowIn(), { number: 6, seen: true }) && !isFolded(6) && isFolded(7), "a match in the folded line at the top of the pane is the first one from here", nowIn());
check(isFolded(1), "the statement that the search had opened before is folded again");
const hops = new Set(), openAtOnce = new Set();
pane.toggle("all");
pane.toggle("all");
pane.scroll(0);
pane.type("word by word");
for (let i = 0; i < 400 && count() !== "none below"; i += 1) { pane.enter(); if (!nowIn().seen) { break; } hops.add(nowIn().number); openAtOnce.add(others.length - foldedNow().length); }
check(hops.size === 13 && Math.max(...openAtOnce) === 1, "from match to match through the whole discussion: each one is opened and shown, one at a time", [[...hops], [...openAtOnce]]);
pane.type("");
pane.toggle("all");
pane.toggle("all");

const nameNow = () => pane.turns().filter((turn) => partOf(turn, "name").classList.contains("now")).map(numberOf);
pane.scroll(0);
pane.type("bill");
check(pane.element("count").textContent === "2 found" && partOf(node(5), "name").classList.contains("hit") && pane.marked().length === 0, "the search finds speakers by their first names", pane.element("count").textContent);
pane.enter();
check(same(nameNow(), [5]) && !isFolded(5) && node(5).offsetTop - pane.list.scrollTop >= 0 && node(5).offsetTop - pane.list.scrollTop < 300, "... and leads from statement to statement of that speaker", nameNow());
pane.enter();
check(same(nameNow(), [10]) && isFolded(5), "... to the next one, and the one before is folded again", nameNow());
pane.type("statement 5");
pane.enter(true);
pane.scroll(node(5).offsetTop + 400);
pane.type("bill");
pane.enter();
check(same(nameNow(), [10]), "from the middle of a statement of that speaker: on to the next one, not back to the name above", nameNow());
for (const [words, number] of [["bill brown", 2], ["BROWN BILL", 2], ["ann", 2]]) { pane.type(words); check(pane.element("count").textContent === number + " found", `"${words}" finds them too`, pane.element("count").textContent); }
// two matches in the statement that is open: it is not closed and opened again in between
pane.scroll(0);
pane.type("statement 12");
pane.enter();
pane.type("kohn speaks");
pane.scroll(node(12).offsetTop + 500);
pane.enter();
const here12 = pane.list.scrollTop;
pane.enter();
check(same(nowIn(), { number: 12, seen: true }) && pane.list.scrollTop === here12, "from match to match in one statement, both in view: nothing moves", [nowIn(), here12, pane.list.scrollTop]);
// reading in a statement that the search has opened, the coder looks up something else: the statement stays open, and Back
// leads to the very place in it
pane.scroll(node(12).offsetTop + 333);
const in12 = pane.at();
pane.read();
pane.type("statement 1.");
pane.enter(true);
check(!isFolded(12) && same(nowIn(), { number: 1, seen: true }), "another search from within it: the statement that is being read stays open");
pane.press("back");
check(stays(pane.at(), in12, 0.001), "... and Back leads to the very place in it", [in12, pane.at()]);
pane.toggle("all");
pane.toggle("all");
pane.scroll(0);
pane.type("statement 5");
pane.enter();
pane.scroll(node(14).offsetTop);
pane.type("statement 12");
pane.enter(true);
check(isFolded(5) && !isFolded(12), "a search that begins elsewhere folds what the one before had opened");
for (const how of ["folded and opened again by hand", "everything unfolded"]) {
  pane.scroll(0);
  pane.type("statement 5");
  pane.enter();
  if (how === "everything unfolded") { pane.toggle("all"); } else { who(5).click(); who(5).click(); pane.settle(); }
  pane.scroll(node(12).offsetTop);
  pane.type("statement 9");
  pane.enter(true);
  check(!isFolded(5) && same(nowIn(), { number: 9, seen: true }), `${how}: the search does not fold it any more`);
  if (how === "everything unfolded") { pane.toggle("all"); } else { who(5).click(); pane.settle(); }
}
pane.element("query").fire("keydown", { key: "Escape" });
check(nameNow().length === 0 && !pane.turns().some((turn) => partOf(turn, "name").classList.contains("hit")), "Escape takes the marks away from the names as well");

// what the manual recommends: led to a statement and reading it, the coder looks up whom it refers to, and goes back
pane.scroll(0);
pane.read();
pane.press("next");
pane.press("next");
const atNine = pane.list.scrollTop;
pane.read();
pane.type("bill");
pane.press("hit-previous");
pane.scroll(pane.list.scrollTop + 90);
check(same(nameNow(), [5]) && pane.list.scrollTop !== atNine && !isFolded(5), "looking up what a statement refers to: the search leads to it and opens it");
pane.press("back");
check(nine() === GAP && counter() === "2 of 2", "... Back leads to the statement that was being read, not further", [nine(), counter()]);
pane.press("back");
check(pane.list.scrollTop === 0, "... and once more to where the coder was before that", pane.list.scrollTop);
pane.type("");
pane.toggle("all");
pane.toggle("all");
// the same by scrolling: after a while of reading, up to a line far above, and a click on it
const noTrail = () => {   // from another meeting there is no way back
  pane.render(shut({ meeting: "ann|v1|0" }));
  pane.render(shut());
};
for (const [pause, expected] of [[30, true], [1, false]]) {
  noTrail();
  pane.scroll(node(13).offsetTop - 60);
  const wasReading = pane.at();
  pane.read(pause);
  for (const y of [900, 500, node(3).offsetTop - 40]) { pane.scroll(y); pane.read(1); }
  who(3).click();
  pane.settle();
  check(!pane.element("back").disabled === expected, expected ? "scrolled up to a folded line far above and opened it: there is a way back" : "... not if the coder was only passing through");
  if (expected) { pane.scroll(node(3).offsetTop + 100); pane.press("back"); check(stays(pane.at(), wasReading), "... to the place where the coder was reading", [wasReading, pane.at()]); }
  if (!isFolded(3)) { who(3).click(); pane.settle(); }
}
noTrail();
pane.scroll(node(13).offsetTop - 60);
pane.read();
pane.scroll(node(13).offsetTop - 160);
who(12).click();
pane.settle();
check(pane.element("back").disabled, "a line close by: no way back is needed");
who(12).click();
pane.settle();
const open = (...numbers) => { for (const number of numbers) { who(number).click(); pane.settle(); } };
noTrail();
pane.scroll(node(13).offsetTop - 60);
const near13 = pane.at();
pane.read();
pane.scroll(0);
open(3, 1);
pane.press("back");
check(stays(pane.at(), near13) && pane.element("back").disabled, "two lines looked up in a row: one way back", [near13, pane.at()]);
open(3, 1);
noTrail();
pane.scroll(0);
pane.read();
pane.press("previous");   // to the last statement of the member, far away
open(11);
pane.press("back");
check(pane.list.scrollTop === 0 && pane.element("back").disabled, "a line opened after a jump: the way back from the jump is enough", [pane.list.scrollTop, pane.element("back").disabled]);
open(11);
pane.press("previous");
pane.read();
pane.press("back");
open(1);
check(pane.element("back").disabled, "a line opened after going back: there is nothing more to go back to");
open(1);
pane.toggle("all");
pane.toggle("all");
const deep = mixed[11][2].indexOf("KOHN", 2000);
pane.render(shut({ show: { id: "f-1", parts: [[12, deep, deep + 20]] } }));
check(!isFolded(12) && pane.marked("quote")[0].getBoundingClientRect().top >= 100 && pane.marked("quote")[0].getBoundingClientRect().bottom <= 600, "a passage that is folded: opened and shown");

who(3).click();
pane.scroll(node(12).offsetTop + 700);
const leftAt = pane.at();
let anew = openPane(folds, { columns: 75 });
anew.render(shut({ show: { id: "f-1", parts: [[12, deep, deep + 20]] } }));
check(same(anew.turns().map((turn, i) => [i + 1, turn.classList.contains("folded")]).filter(([, on]) => !on).map(([number]) => number), [2, 3, 4, 8, 9, 12]) && stays(anew.at(), leftAt) && !anew.element("all").checked,
      "drawn anew: what was opened is open, at the old place", [leftAt, anew.at()]);
anew.toggle("all");
anew.settle();
anew = openPane(folds);
anew.render(shut());
check(anew.element("all").checked && anew.turns().every((turn) => !turn.classList.contains("folded")), "... also with everything unfolded");
anew.render(shut({ meeting: "ann|v1|6" }));
check(!anew.element("all").checked && anew.turns().filter((turn) => turn.classList.contains("folded")).length === others.length, "another meeting begins folded");
const lines = () => anew.turns().map((turn, i) => (turn.classList.contains("folded") ? 0 : i + 1)).filter(Boolean);
folds.set("fomc_stance_reader::ann|v1|9", JSON.stringify({ open: [4] }));
anew.type("statement 5");   // opened by the search in one meeting, and by hand, some day before, in the next one
anew.enter();
anew.scroll(3000);
anew.read();
anew.scroll(1500);
anew.render(shut({ meeting: "ann|v1|9" }));
partOf(anew.turns()[2], "name").click();
anew.settle();
check(anew.element("back").disabled, "in another meeting there is no way back to a place in the one before");
anew.type("statement 8");
anew.enter();
check(lines().includes(5), "... and what the search had opened there has nothing to do with it", lines());
for (const broken of ["{\"open\": 7, \"all\": \"yes\"}", "{\"open\": [\"x\", 99, null]}"]) {
  anew = openPane(new Map([["fomc_stance_reader::ann|v1|5", broken]]));
  anew.render(shut());
  if (anew.turns().filter((turn) => turn.classList.contains("folded")).length !== others.length || anew.element("all").checked) { check(false, "a damaged memory is ignored", broken); }
}

// a click of the mouse gives the keyboard to the text, a "click" made with the keyboard leaves it where it is
pane = openPane();
pane.render(shut());
for (const [what, target] of [["a name", () => who(5)], ["a button", () => pane.element("next")], ["a tick box", () => pane.element("all")]]) {
  for (const detail of [1, 0]) {
    pane.page.focused = target();
    target().click(detail);
    pane.settle();
    check(pane.page.focused === (detail ? pane.list : target()), `${what}, pressed with the ${detail ? "mouse: the space bar then reads on" : "keyboard: it keeps the keyboard"}`);
  }
}
pane.page.focused = pane.element("query");
pane.element("query").click(1);
pane.settle();
check(pane.page.focused === pane.element("query"), "the search box keeps the keyboard");

pane = openPane();
pane.render(shut());
const reach = () => mixed.map(([number]) => number).filter((number) => who(number).tag === "button" && who(number).tabIndex === 0);
const inSight = () => pane.turns().filter((turn) => turn.offsetTop + turn.offsetHeight > pane.list.scrollTop && turn.offsetTop < pane.list.scrollTop + pane.page.height);
const reached = [0, 300, 700].map((y) => { pane.scroll(y); return [reach(), inSight().map((turn) => pane.turns().indexOf(turn) + 1).filter((number) => who(number).tag === "button")]; });
check(reached.every(([one, other]) => same(one, other)) && reached.some(([one]) => one.includes(5) && one.includes(6)), "the Tab key reaches the folded lines in view, as it does the names", reached);

// Two tours at random. What is being read is the statement to which a button has just led, else what reading() says.
let state = 1;
const random = (n) => { state = (state * 48271) % 2147483647; return state % n; };
const scrollTo = (y) => { pane.scroll(y > 60 ? y - 50 : y + 50); pane.scroll(y); return pane.reading(); };
const isAtEnd = () => pane.list.scrollTop >= pane.list.contentHeight - pane.page.height - 1;   // the text cannot go up further
const memberRead = () => pane.standing([4, 9][Number(counter()[0]) - 1]);

// What is being read moves only when the coder scrolls or jumps, or opens or folds something above it by hand.
function tour(steps) {
  const moves = [];
  let read = scrollTo(300);
  for (let i = 0; i < steps; i += 1) {
    const kind = random(6);
    if (kind === 0) { read = scrollTo(random(pane.list.contentHeight)); continue; }
    if (kind === 1) { pane.press(["next", "previous"][random(2)]); read = memberRead(); continue; }
    if (kind === 2) { pane.resize({ columns: 40 + random(50), height: 350 + random(400) }); }
    if (kind === 3) { pane.toggle("all"); }
    if (kind === 4) { pane.toggleOnly(); pane.toggleOnly(); }
    if (kind === 5) {   // a statement in view
      const names = inSight().map((turn) => turn.children[0].children[0]).filter((one) => one.tag === "button" && one.title !== "Score SMITH");
      if (names.length) {
        const one = names[random(names.length)], number = numberOf(one.parent.parent);
        one.click();
        pane.settle();
        if (number <= read.number) { read = pane.reading(); }
      }
    }
    if (!pane.stands(read) && !isAtEnd()) { moves.push([i, kind, read, pane.standing(read.number)]); }
    if (isAtEnd()) { read = scrollTo(pane.list.scrollTop - 300); }
  }
  return moves;
}

// Anywhere in the text, with anything open: a look-up, some reading at every stop, and Back. One step back is enough,
// and the view is as it was to the pixel, with the same statements open.
function lookUps(times) {
  const lost = [];
  let count = 0;
  for (let i = 0; i < times; i += 1) {
    scrollTo(1 + random(Math.max(1, pane.list.contentHeight - pane.page.height)));
    if (random(3) === 0) { pane.press(["next", "previous"][random(2)]); }
    if (random(2)) { pane.read(); }
    const view = () => [pane.list.scrollTop, foldedNow().join(" ")];
    let then = view(), begun = false;
    pane.type(["bill", "brown speaks", "kohn", "statement", "word by word", "ann"][random(6)]);
    for (let k = random(4); k >= 0; k -= 1) {
      if (!begun) { then = view(); }
      pane.press(["hit-next", "hit-previous"][random(2)]);
      begun = begun || !/^none/.test(pane.element("count").textContent);
      if (random(2)) {   // reading at the stop, and a little further
        pane.read();
        pane.scroll(pane.list.scrollTop + 2 + random(26));
      }
    }
    if (begun) {
      count += 1;
      pane.press("back");
      if (!same(view(), then)) { lost.push([i, then, view()]); }
    }
    pane.type("");
    if (random(4) === 0) { pane.toggle("all"); }
  }
  return { count, lost };
}
for (const seed of (process.env.SEEDS || "7").split(" ").map(Number)) {
  state = seed;
  const moves = tour(3000), { count, lost } = lookUps(800);
  check(moves.length === 0, "3,000 steps at random: what is being read never moves by itself", [seed, moves.slice(0, 5)]);
  check(count > 300 && lost.length === 0, `${count} look-ups at random, read at every stop or not: after one step back the view is as it was`, [seed, lost.slice(0, 5)]);
}

// ===================================================================== looking up what somebody said
console.log("\nlooking up what somebody said");
const say = (sentence, times) => Array(times).fill(sentence).join(" ");
const talk = [[1, "KOHN", say("The staff has prepared three drafts.", 70)], [2, "CHAIR", say("Who would like to begin?", 20)],
              [3, "BROWN", say("My view is that we should wait.", 40)], [4, "JONES", say("Bill is right and I agree with Bill.", 20)],
              [5, "SMITH", say("We do not know much yet.", 8)], [6, "KOHN", say("One of the drafts says so.", 30)],
              [7, "BROWN", say("I would go further than that.", 30)], [8, "JONES", say("As Bill said before me.", 12)],
              [9, "CHAIR", say("Let us go on.", 4)], [10, "SMITH", "As Bill said, and I don't disagree with Don either, we can wait. " + say("It is early.", 20)],
              [11, "BROWN", say("Thank you for that remark.", 10)], [12, "SMITH", say("That is fine with me.", 60)], [13, "KOHN", say("The second draft then.", 20)]];
const crowd = { ...company, JONES: { role: "President, Federal Reserve Bank of X", called: "Jim", scored: false, aside: true } };
const aside = [1, 3, 4, 6, 7, 8, 11, 13];
const meet = (storage) => {   // a pane of its own, with everything these checks ask
  const one = openPane(storage || new Map());
  one.render(shut({ meeting: "ann|v1|talk", turns: talk, people: crowd }));
  one.topOf = (number) => one.standing(number).top;
  one.put = (number, y) => { one.scroll(one.list.scrollTop + one.topOf(number) - y); one.read(); };   // so that it begins y below the top
  one.find = (words, ...presses) => { one.type(words); for (const id of presses) { one.press(id); } };
  one.now = () => one.turns().filter((turn) => partOf(turn, "name").classList.contains("now")).map(numberOf);
  one.count = () => one.element("count").textContent;
  one.opened = () => aside.filter((number) => !one.turns()[number - 1].classList.contains("folded"));
  one.canGoBack = () => !one.element("back").disabled;
  return one;
};
let room = meet();
room.put(10, 300);
let y10 = room.list.scrollTop;
room.find("bill");
check(room.count() === "3 found" && room.list.scrollTop === y10, "a name finds that person's statements, not where others mention it", room.count());
room.press("hit-previous");
check(same(room.now(), [7]) && same(room.opened(), [7]) && room.list.scrollTop === y10, "▲ leads to what they said last before the statement that names them, also if it is in view", [room.now(), room.count()]);
room.read();
room.press("hit-previous");
check(same(room.now(), [3]) && same(room.opened(), [3]) && room.count() === "1 of 3", "... then to what they said before that", [room.now(), room.opened()]);
room.read();
const stillThere = room.list.scrollTop;
room.press("hit-previous");
check(room.count() === "none above" && same(room.now(), [3]) && room.list.scrollTop === stillThere, "... and never round to what they said later", room.count());
room.press("back");
check(room.topOf(10) === 300 && !room.canGoBack() && room.opened().length === 0, "one step back, though there was time to read at every stop, and all is as it was", [room.topOf(10), room.opened()]);
room.press("hit-previous");
check(same(room.now(), [7]), "then ▲ begins anew from the statement being read", room.now());
room.press("back");
room.press("next");
room.press("next");
check(room.element("place").textContent === "3 of 3" && room.count() === "2 of 3", "further on, with the name still in the box");
room.press("hit-previous");
check(same(room.now(), [11]), "... ▲ leads to the last thing said before this statement, not before the old match", room.now());
room = meet();
room.put(10, 300);
y10 = room.list.scrollTop;
room.find("ann", "hit-previous");
check(same(room.now(), [9]) && room.list.scrollTop === y10 && room.canGoBack(), "a statement that is open and in view: it is only marked", room.now());
room.press("back");
check(room.list.scrollTop === y10 && !room.canGoBack(), "... and Back, pressed all the same, leads nowhere else");
room = meet();
room.put(10, 300);
room.find("don", "hit-previous");
check(same(room.now(), [6]) && room.marked().length === 1, "\"don\" is Don, not \"don't\"", [room.now(), room.marked().length]);
room = meet();
room.resize({ height: 300 });
room.put(2, 60);
y10 = room.list.scrollTop;
room.find("bill", "hit-previous");
check(room.count() === "none above" && room.list.scrollTop === y10 && room.opened().length === 0, "somebody who has not spoken yet: nothing moves", room.count());
room.press("hit-previous");
room.press("back");
check(room.list.scrollTop === y10 && !room.canGoBack(), "... and Back, pressed all the same, leads nowhere else");
room.press("hit-next");
check(same(room.now(), [3]), "... and ▼ leads to the first thing they say", room.now());
// the statement that names the person, not one further down that does not
room = meet();
room.put(10, 20);
check(room.topOf(12) < 300, "below the statement that names him there is another one to be read");
room.find("bill", "hit-previous");
check(same(room.now(), [7]), "... ▲ starts from the one that names him", room.now());
// the statement being read comes first in the view, another one that names the same person further down
room = meet();
room.put(5, 20);
room.find("bill", "hit-previous");
check(same(room.now(), [7]), "scrolled by hand: from the last statement in view that names the person", room.now());
room = meet();
room.press("next");
room.read();
check(room.topOf(5) === GAP && room.topOf(10) < 500, "led to a statement, with one further down that names somebody");
room.find("jim", "hit-previous");
check(same(room.now(), [4]), "led by a button: from that statement", room.now());
// a folded line that the top of the view cuts
room = meet();
room.put(8, -8);
check(room.reading().number === 10, "reading below a line that the top of the view cuts");
room.find("jim", "hit-previous");
check(same(room.now(), [8]) && room.topOf(8) === GAP, "... ▲ leads to it all the same", [room.now(), room.topOf(8)]);
room = meet();
room.put(8, -8);
room.find("jim", "hit-next");
check(same(room.now(), [8]), "... and so does ▼", room.now());
// words that are nobody's name
room = meet();
room.put(10, 300);
room.find("would go further", "hit-previous");
check(numberOf(room.marked("now")[0].parent.parent.parent) === 7 && same(room.opened(), [7]), "words, in a folded line in view above the statement being read: ▲ finds them there");
// ... also in the statement being read, above the view
room = meet();
room.put(12, -300);
room.type("fine with me");
const above = room.marked().filter((mark) => mark.getBoundingClientRect().top < 100).length;
room.press("hit-previous");
check(above > 5 && room.count() === `${above} of 60`, "... and in a long statement the nearest one above the view", [above, room.count()]);
// going on while the last match is still in view, or after it has gone out of view
room = meet();
room.put(10, 300);
room.find("bill", "hit-previous");
room.press("next");
check(room.topOf(10) === GAP, "from the statement looked up on to the one that was being read");
room.press("hit-previous");
check(same(room.now(), [7]), "... a new look-up begins from there, though the match is still in view", room.now());
room = meet();
room.put(10, 300);
room.find("bill", "hit-previous");
room.put(12, 100);
room.press("hit-previous");
check(same(room.now(), [11]), "scrolled on by hand until the match is out of view: a new look-up from there", room.now());
// the text in view does not move when something further up is folded again
room = meet();
room.scroll(1);
room.find("three drafts", "hit-next");
room.put(10, 300);
room.find("disagree", "hit-next");
check(room.topOf(10) === 300 && room.opened().length === 0, "a match in view: what the search had opened before is folded, and the text in view stays", [room.topOf(10), room.opened()]);
// two look-ups one after the other, without Back in between
room = meet();
room.put(10, 300);
room.find("bill", "hit-previous", "hit-previous");
room.find("don", "hit-previous");
check(same(room.now(), [1]) && same(room.opened(), [1, 3]), "from the second stop to somebody else", [room.now(), room.opened()]);
room.press("back");
check(same(room.opened(), [3]), "... Back: the second stop is open, the first one is not", room.opened());
// a look-up within a look-up
room = meet();
room.put(10, 300);
room.find("bill", "hit-previous");
room.put(7, 40);
room.find("ann", "hit-previous");
check(same(room.now(), [2]) && same(room.opened(), [7]), "from there to somebody else: the statement being read stays open", [room.now(), room.opened()]);
room.press("back");
check(room.topOf(7) === 40 && same(room.opened(), [7]), "... back to it", [room.topOf(7), room.opened()]);
room.press("back");
check(room.topOf(10) === 300 && !room.canGoBack() && room.opened().length === 0, "... and back to the first one, with nothing open that was not open then", [room.topOf(10), room.opened()]);
partOf(room.turns()[6], "name").click();
room.settle();
room.find("jim", "hit-previous");
room.press("back");
check(same(room.opened(), [7]), "what the coder has opened stays open", room.opened());
room = meet();
room.put(10, 300);
room.find("bill", "hit-previous");
room.find("don", "hit-previous");
check(same(room.now(), [6]) && same(room.opened(), [6, 7]), "both in view: both are open", [room.now(), room.opened()]);
room.press("hit-previous");
check(same(room.now(), [1]) && same(room.opened(), [1, 7]), "... going on folds the one it leaves, not the one that is being read", [room.now(), room.opened()]);
room.put(12, 100);
room.find("bill", "hit-previous");
check(same(room.now(), [11]) && same(room.opened(), [11]), "... and a look-up elsewhere folds them all", [room.now(), room.opened()]);
// twice from the same place
room = meet();
room.put(10, 300);
room.find("ann", "hit-previous");
room.find("bill", "hit-previous");
room.press("back");
check(room.topOf(10) === 300 && !room.canGoBack(), "two look-ups from the same place: one way back", room.topOf(10));
// led to a statement at the very top of the text, where several are in view and it cannot stand where others do
room = meet();
room.render(shut({ turns: [[1, "SMITH", "Yes."], [2, "SMITH", "No."], [3, "KOHN", say("A long introduction.", 90)]] }));
room.press("next");
room.find("don", "hit-next");
const during = room.element("place").textContent;
room.press("back");
check(during === "2 of 2" && room.element("place").textContent === "1 of 2", "... and the counter names the same statement again", [during, room.element("place").textContent]);

console.log("\nthe way back, whatever the coder does in between");
// "only this member", reading there, and everybody again
room = meet();
room.put(12, 40);
room.press("previous");
room.put(6, 100);
room.toggleOnly();
for (let i = 0; i < 2; i += 1) { room.read(); room.press("next"); }
room.toggleOnly();
check(room.topOf(6) !== 100 && room.canGoBack(), "only this member, and on from statement to statement; everybody again");
room.press("back");
check(room.topOf(6) === 100, "... one step back to where the coder was before the switch", room.topOf(6));
room.press("back");
check(room.topOf(12) === 40 && !room.canGoBack(), "... and then further back as before it", room.topOf(12));
room = meet();
room.put(12, 40);
room.toggleOnly();
room.read();
room.press("previous");
room.read();
room.scroll(room.list.scrollTop + 60);
room.toggleOnly();
room.press("next");
room.press("back");
room.press("back");
check(room.topOf(12) === 40 && !room.canGoBack(), "... also if the coder goes on from there first", room.topOf(12));
// ... or "Back" instead of the switch
room = meet();
room.put(10, 90);
room.toggleOnly();
const alone = [room.topOf(10), room.element("only").checked];
room.press("back");
check(same(alone, [90, true]) && room.topOf(10) === 90 && !room.element("only").checked && !room.canGoBack(), "Back right after the switch: everybody again, at the same place", [alone, room.topOf(10)]);
room.toggleOnly();
room.press("next");
room.press("back");
check(room.element("only").checked && room.topOf(10) === 90, "Back from one statement of the member to another: the others stay hidden", room.topOf(10));
room.press("back");
check(!room.element("only").checked && room.topOf(10) === 90 && !room.canGoBack(), "... and once more: everybody");
room = meet();
room.put(5, 90);
room.toggleOnly();
room.read();
room.scroll(room.list.scrollTop + 300);
room.toggleOnly();
for (const id of ["next", "back", "back"]) { room.press(id); }
check(room.topOf(5) === 90 && !room.canGoBack(), "scrolled among the member's statements, everybody again, and on: the way back does not lead through them");
// another member is chosen while the switch is on
room = meet();
const both = { ...crowd, JONES: { ...crowd.JONES, scored: true, aside: false } }, withBoth = (extra) => shut({ meeting: "ann|v1|both", turns: talk, people: both, ...extra });
room.render(withBoth());
room.put(6, 100);
room.toggleOnly();
room.read();
room.press("next");
room.render(withBoth({ member: "JONES" }));
check(same(room.turns().filter((turn) => !turn.hidden).map(numberOf), [4, 8]), "only this member, then another one");
room.press("back");
check(room.topOf(6) === 100 && !room.element("only").checked, "... Back leads to where the coder was before the switch", room.topOf(6));
// a place that was noted while the others were hidden
for (const way of ["another meeting and back", "drawn anew"]) {
  const memory = new Map();
  room = meet(memory);
  room.toggleOnly();
  room.press("next");
  room.press("next");
  const named = room.element("place").textContent;
  if (way === "drawn anew") { room.leave(); room = meet(memory); } else { room.render(shut()); room.render(shut({ meeting: "ann|v1|talk", turns: talk, people: crowd })); }
  check(room.topOf(12) === GAP && named === "3 of 3" && room.element("place").textContent === named, `with only this member on screen, then ${way}: at the same statement`, [named, room.element("place").textContent, room.topOf(12)]);
}
// everything opened while the coder was elsewhere
room = meet();
room.press("next");
room.press("next");
room.read();
room.find("jim", "hit-previous");
room.toggle("all");
room.press("back");
check(room.topOf(10) === GAP && room.opened().length === aside.length, "everything unfolded in between: the statement stands where it stood", room.topOf(10));
room = meet();
room.put(10, 300);
room.find("bill", "hit-previous");
room.toggle("all");
room.press("back");
check(room.topOf(10) === 300, "... wherever in the view that was", room.topOf(10));
// among folded lines, with an open statement of which only the first lines can be seen: not that one is being read
room = openPane();
room.render(shut({ turns: [[1, "SMITH", say("First of all.", 60)], ...Array.from({ length: 14 }, (_, i) => [i + 2, "KOHN", say("One more remark.", 30)]), [16, "SMITH", say("And last of all.", 60)]] }));
room.scroll(room.list.scrollTop + room.standing(16).top - 430);
const among = room.reading();
room.toggle("all");
check(among.folded && room.standing(among.number).top === among.top, "among folded lines: the one at the reading line stays where it is", [among, room.standing(among.number)]);
// a switch does not count as moving on
for (const id of ["all", "only"]) {
  room = meet();
  room.press("next");
  room.read(8);
  room.toggle(id);
  room.toggle(id);
  room.read(1);
  room.press("next");
  room.press("back");
  check(room.topOf(5) === GAP, `${id === "all" ? "Unfold all" : "Only this member"}, on and off, and on at once: Back knows the statement that was being read`, room.topOf(5));
}
room = meet();
room.press("next");
room.read(8);
partOf(room.turns()[3], "name").click();
room.settle();
const pushedTo = room.topOf(5);
room.read(1);
room.press("next");
room.press("next");
room.press("back");
check(pushedTo > GAP && room.topOf(5) === pushedTo, "... nor does opening the line above it", [pushedTo, room.topOf(5)]);
room = meet();
room.press("next");
partOf(room.turns()[5], "name").click();   // at once, below it
room.settle();
room.press("next");
room.press("back");
check(room.topOf(5) === GAP, "... and who opens a line is reading there", room.topOf(5));
// back, and away again at once, by hand
room = meet();
room.resize({ height: 300 });
room.put(12, 150);
room.find("bill", "hit-previous");
room.press("back");
room.scroll(0);
partOf(room.turns()[0], "name").click();
room.settle();
room.press("back");
check(room.topOf(12) === 150, "where Back has led is a place to go back to", room.topOf(12));
// scrolled a little, then a jump, then a line opened there
room = meet();
room.put(2, 60);
room.scroll(room.list.scrollTop + 40);
const little = room.list.scrollTop;
room.press("previous");
partOf(room.turns()[12], "name").click();
room.settle();
room.press("back");
check(room.list.scrollTop === little && !room.canGoBack(), "after a jump, the place before a little scrolling is forgotten", [room.list.scrollTop, little]);
// scrolling that the browser has not told of yet
room = meet();
room.put(10, 300);
room.list.scrollTop += 77;
room.page.scrolled = false;
room.press("next");
room.press("back");
check(room.topOf(10) === 223, "a button pressed while the text is still being scrolled: back to where it was then", room.topOf(10));
room.list.scrollTop += 50;
room.page.scrolled = false;
room.render(shut());
room.render(shut({ meeting: "ann|v1|talk", turns: talk, people: crowd }));
check(room.topOf(10) === 173, "... and so with another meeting", room.topOf(10));
// up by hand, with a pause on the way, to look something up
for (const [pause, how, steps] of [[6, "a line", 1], [6, "the search", 2], [6, "a search that finds nothing above", 2], [60, "a line", 1]]) {
  room = meet();
  room.resize({ height: 300 });
  room.put(12, 150);
  room.scroll(room.list.scrollTop - 200);
  room.read(pause);
  room.scroll(room.list.scrollTop - 700);
  if (how === "a line") { partOf(room.turns()[0], "name").click(); room.settle(); } else { room.find(how === "the search" ? "bill" : "remark", "hit-previous"); }
  if (how.startsWith("a search") && room.count() !== "none above") { check(false, "nothing to be found above", room.count()); }
  for (let i = 0; i < steps; i += 1) { room.press("back"); }
  if (pause < 30) { check(room.topOf(12) === 150, `up by hand with a pause on the way, then ${how}: back to the statement that was being read`, room.topOf(12)); }
  else { check(room.topOf(12) === 350, "... a long stay further up: there the coder was reading", room.topOf(12)); }
}
// led to a statement at the very top, on, everything unfolded, and up again: it is far below now
room = openPane();
room.render(shut({ turns: [[1, "SMITH", "Yes."], [2, "KOHN", say("A long introduction.", 90)], [3, "SMITH", say("And now to the point.", 30)], [4, "KOHN", say("More of it.", 200)]] }));
room.press("next");
room.press("next");
const onTop = [room.list.scrollTop, room.element("place").textContent];
room.scroll(700);
room.toggle("all");
room.scroll(0);
check(same(onTop, [0, "2 of 2"]) && room.element("place").textContent === "1 of 2", "back at the top, the counter names the statement in view", [onTop, room.element("place").textContent]);
check(/#bar :disabled \{[^}]*pointer-events: none/.test(html), "a click on a button that is grey goes to the bar, and gives the keyboard to the text like any other");

// ===================================================================== the real meetings
console.log("\nthe real meetings");
const index = JSON.parse(fs.readFileSync(path.join(root, "data", "index.json"), "utf8"));
let slowest = 0, exact = true, kept = true, counted = true;
for (const meeting of meetings) {
  const scored = new Set(meeting.members.map((one) => one.speaker));
  const real = {
    meeting: "real|" + meeting.meeting_id, turns: meeting.turns.map((turn) => [turn.n, turn.speaker, turn.text]), marks: {}, show: null,
    people: Object.fromEntries(meeting.participants.map((one) => [one.speaker, { role: one.role, scored: scored.has(one.speaker), aside: !scored.has(one.speaker) && one.role !== "Chair" }])),
    member: meeting.members[0].speaker,
  };
  const pages = new Map();
  const first = openPane(pages);
  const began = performance.now();
  first.render(real);
  first.type("the");
  slowest = Math.max(slowest, performance.now() - began);
  exact = exact && same(first.turns().map((turn) => turn.children[1].textContent), real.turns.map((turn) => turn[2]));
  const open = first.turns().filter((turn) => !turn.classList.contains("folded")).map((turn) => turn.children[1].textContent.split(/\s+/).filter(Boolean).length);
  counted = counted && open.reduce((sum, words) => sum + words, 0) === index.find((one) => one.meeting_id === meeting.meeting_id).to_read;
  first.scroll(Math.round(first.list.contentHeight * 0.6));
  const before = first.reading();
  const later = openPane(pages, { columns: 75 });
  later.render(real);
  kept = kept && first.stands(before) && later.stands(before);
}
check(exact, "every statement of every meeting is shown to the letter, also with matches marked");
check(kept, "every meeting reopens at the same words");
check(counted, "what is not folded has as many words as the page says there are to read");
check(slowest < 4000, "the longest one is drawn and searched quickly", Math.round(slowest) + " ms");

console.log(failures ? `\n${failures} FAILED` : "\nAll reading-pane checks passed.");
process.exit(failures ? 1 : 0);
