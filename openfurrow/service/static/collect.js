// SPDX-License-Identifier: Apache-2.0
// Rating plots on a phone. A value is kept in this browser the moment it is given and leaves it only once the server has it.
// Kept to what Chrome 83 and Safari 13.1 understand: field phones are old.
"use strict";

const page = document.getElementById("collect");
const words = JSON.parse(page.dataset.words);
const addresses = { data: page.dataset.data, values: page.dataset.values, photo: page.dataset.photo, note: page.dataset.note };
const separator = page.dataset.separator;
const cacheName = "openfurrow-collect";
const part = (name) => page.querySelector(`[data-part="${name}"]`);
const said = (key, facts = {}) => Object.keys(facts).reduce((text, name) => text.split(`{${name}}`).join(facts[name]), words[key]);
const fill = (element, children) => { element.textContent = ""; element.append(...children); };
const made = (tag, className, text = "") => Object.assign(document.createElement(tag), { className, textContent: text });

let trial, newer, database, at = 0, sending = false, offline = false, touched = false;
let slots = [];
// Taps can come faster than a value is kept: each is dealt with when the one before it is done.
let turn = Promise.resolve();
const inTurn = (act) => { turn = turn.then(act, act); return turn; };
const waiting = new Map();
const conflicts = new Map();
const refusals = new Map();

const slotOf = (entry) => (entry.trialCode === trial.trialCode
  ? slots.find((slot) => slot.assessment.code === entry.assessment && slot.subsample === entry.subsample) : undefined);
const keyOf = (plot, slot) => `${trial.trialCode}|${slot.assessment.code}|${plot.plot}|${slot.subsample === null ? "" : slot.subsample}`;

function opened() {
  return new Promise((resolve, reject) => {
    const asked = indexedDB.open("openfurrowCollect", 2);
    asked.onupgradeneeded = () => {
      const held = asked.result.objectStoreNames;
      if (!held.contains("values")) asked.result.createObjectStore("values", { keyPath: "key" });
      if (!held.contains("photos")) asked.result.createObjectStore("photos", { keyPath: "key", autoIncrement: true });
      if (!held.contains("notes")) asked.result.createObjectStore("notes", { keyPath: "key", autoIncrement: true });
      if (!held.contains("trials")) asked.result.createObjectStore("trials");
    };
    asked.onsuccess = () => resolve(asked.result);
    asked.onerror = () => reject(asked.error);
  });
}

function stored(name, mode, act) {
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(name, mode, { durability: "relaxed" });
    const asked = act(transaction.objectStore(name));
    transaction.oncomplete = () => resolve(asked.result);
    transaction.onerror = transaction.onabort = () => reject(transaction.error);
  });
}

async function keepTrial() {
  await stored("trials", "readwrite", (store) => store.put(trial, addresses.data));
  // The trial as kept now holds these already.
  const sent = (await stored("values", "readonly", (store) => store.getAll())).filter((entry) => entry.saved && slotOf(entry));
  await stored("values", "readwrite", (store) => { sent.forEach((entry) => store.delete(entry.key)); return store.count(); });
}

function ask(address, options = {}) {
  const control = new AbortController();
  const timer = setTimeout(() => control.abort(), 20000);
  return fetch(address, { ...options, signal: control.signal }).finally(() => clearTimeout(timer));
}

async function fetchedTrial() {
  const answer = await ask(addresses.data, { headers: { Accept: "application/json" } });
  if (!answer.ok || answer.redirected) throw new Error(`${answer.status}`);
  return answer.json();
}

async function loadTrial() {
  const kept = await stored("trials", "readonly", (store) => store.get(addresses.data));
  const fetched = fetchedTrial();
  if (kept === undefined) return fetched;
  newer = fetched.then((found) => () => adopt(found), () => () => { offline = true; });
  return kept;
}

function adopt(found) {
  offline = false;
  if (JSON.stringify(found.assessments) !== JSON.stringify(trial.assessments)) return;
  const byNumber = new Map(found.plots.map((plot) => [plot.plot, plot]));
  for (const plot of trial.plots) if (byNumber.has(plot.plot)) plot.values = byNumber.get(plot.plot).values;
  countDone();
  keepTrial();
  if (touched) { showStatus(); showList(); } else show(firstToRate());
}

function firstToRate() {
  const wanted = Number(new URLSearchParams(location.search).get("plot"));
  return Math.max(trial.plots.findIndex((plot) => (wanted ? plot.plot === wanted : undone.has(plot.plot))), 0);
}

// --- what is shown

const valueAt = (plot, slot) => {
  const held = waiting.size ? waiting.get(keyOf(plot, slot)) : undefined;
  return held ? held.value : plot.values[slot.index];
};
const absentAt = (plot, slot) => {
  const held = waiting.size ? waiting.get(keyOf(plot, slot)) : undefined;
  return held ? Boolean(held.notAvailable) : Boolean(plot.absent && plot.absent[slot.index]);
};
const isDone = (plot) => slots.every((slot) => valueAt(plot, slot) !== null || absentAt(plot, slot));
const undone = new Set();
const noteDone = (plot) => (isDone(plot) ? undone.delete(plot.plot) : undone.add(plot.plot));
const countDone = () => trial.plots.forEach(noteDone);
const written = (value) => (value === null ? "" : String(value).replace(".", separator));
const today = () => {
  const day = new Date();
  return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
};
const isUndecided = (key) => conflicts.has(key) || refusals.has(key);

function showStatus() {
  const count = waiting.size, undecided = conflicts.size + refusals.size;
  part("toFile").hidden = count === 0;
  const state = count === 0 ? "saved" : undecided ? "undecided" : offline ? "offline" : "sending";
  const box = part("status");
  box.textContent = said({ saved: "allSaved", undecided: "undecided", offline: "waitingOffline", sending: "waiting" }[state], { count: undecided || count });
  box.dataset.state = state;
  part("progress").textContent = said("progress", { done: trial.plots.length - undone.size, all: trial.plots.length });
  const pages = new Map([...waiting.values()].filter((entry) => isUndecided(entry.key) && !slotOf(entry)).map((entry) => [entry.page, entry]));
  part("elsewhere").hidden = pages.size === 0;
  fill(part("elsewhereLinks"), [...pages].map(([address, entry]) => Object.assign(made("a", "code", `${entry.trialCode} ${entry.assessment}`), { href: address })));
  if (!part("finished").hidden) showFinished();
}

function plotState(plot) {
  if (slots.some((slot) => isUndecided(keyOf(plot, slot)))) return "conflict";
  return isDone(plot) ? "done" : "empty";
}

const searchable = (plot) => [plot.plot, plot.block, plot.row, plot.column, plot.treatment, plot.check ? said("check") : ""]
  .filter((one) => one !== null && one !== undefined && one !== "").map((one) => String(one).toLowerCase());

function matches(plot, text) {
  /* Any word of the search must be part of something the plot knows, so "3 t4" finds treatment T4 in block 3. */
  const held = searchable(plot);
  return text.toLowerCase().split(/\s+/).filter(Boolean).every((word) => held.some((one) => one.includes(word)));
}

function showList() {
  if (!part("plots").open) return;
  const list = part("list"), text = part("find").value.trim();
  const shown = text ? trial.plots.map((plot, index) => [plot, index]).filter(([plot]) => matches(plot, text)) : trial.plots.map((plot, index) => [plot, index]);
  part("findNone").hidden = Boolean(shown.length) || !text;
  if (!shown.length && text) part("findNone").textContent = said("findNone", { text });
  if (list.childElementCount !== shown.length || list.dataset.text !== text) {
    list.dataset.text = text;
    fill(list, shown.map(([plot, index]) => {
      const button = Object.assign(made("button", "collect-plot", plot.plot), { type: "button" });
      button.addEventListener("click", () => { part("plots").open = false; show(index); });
      return button;
    }));
  }
  shown.forEach(([plot, index], place) => {
    const button = list.children[place], state = plotState(plot);
    if (button.dataset.state !== state) button.dataset.state = state;
    if (index === at) button.setAttribute("aria-current", "true");
    else if (button.hasAttribute("aria-current")) button.removeAttribute("aria-current");
  });
}

function choiceButtons(slot, label) {
  const group = made("div", "collect-choices");
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", label);
  for (const choice of slot.assessment.allowedValues) {
    const button = Object.assign(made("button", "", choice), { type: "button" });
    button.dataset.value = choice;
    button.addEventListener("click", () => inTurn(() => choose(slot, choice)));
    group.append(button);
  }
  slot.group = group;
  return group;
}

// One plant after the other: each tap is the next one's score.
function tally(own, label) {
  const { scores, name } = own[0].assessment;
  const box = made("div", "collect-tally"), where = made("p", "collect-sample"), counts = made("p", "help code");
  const buttons = scoreButtons(scores, label, async (value) => {
    const plot = trial.plots[at], next = own.find((slot) => valueAt(plot, slot) === null);
    if (!next) return;
    taken.push(next);
    await keep(plot, next, value, false);
    showValues(plot);
  });
  const undo = Object.assign(made("button", "button button-quiet", said("undo")), { type: "button" });
  const taken = [];
  undo.addEventListener("click", () => inTurn(async () => {
    const plot = trial.plots[at], given = own.filter((slot) => valueAt(plot, slot) !== null);
    const last = taken.pop() || given[given.length - 1];
    if (last) await keep(plot, last, null, false);
    showValues(plot);
  }));
  box.append(where, buttons, counts, undo);
  own[0].refresh = (plot) => {
    if (box.dataset.plot !== String(plot.plot)) { taken.length = 0; box.dataset.plot = plot.plot; }
    const values = own.map((slot) => valueAt(plot, slot)), done = values.filter((value) => value !== null).length;
    where.textContent = done < own.length ? said("sample", { number: done + 1, all: own.length }) : said("samplesDone", { all: own.length });
    counts.textContent = scores.map(({ value }) => `${value}: ${values.filter((one) => one === value).length}`).join("   ");
    for (const button of buttons.children) button.disabled = done === own.length;
    undo.disabled = done === 0;
  };
  box.setAttribute("aria-label", name);
  return box;
}

function scoreButtons(scores, label, chosen) {
  const group = made("div", "collect-choices collect-scores");
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", label);
  for (const { value, meaning, picture } of scores) {
    const button = Object.assign(made("button"), { type: "button" });
    if (picture) {
      const shown = Object.assign(made("img", "score-picture"), { src: picture, alt: "", loading: "lazy" });
      button.append(shown);
    }
    button.append(made("strong", "code", value), made("span", "", meaning));
    button.dataset.value = value;
    button.addEventListener("click", () => inTurn(() => chosen(value)));
    group.append(button);
  }
  return group;
}

function singleScore(slot, label) {
  slot.group = scoreButtons(slot.assessment.scores, label, (value) => choose(slot, value));
  return slot.group;
}

async function choose(slot, value) {
  const plot = trial.plots[at], given = valueAt(plot, slot) === value ? null : value;
  if (slots.length > 1 && !(await keepShown(false))) return;
  await keep(plot, slot, given, false);
  if (slots.length === 1 && given !== null) onward(1); else showValues(plot);
}

function numberField(slot, label) {
  const row = made("div", "collect-number");
  const input = Object.assign(document.createElement("input"), { type: "text", inputMode: "decimal", autocomplete: "off", enterKeyHint: "next" });
  input.setAttribute("aria-label", label);
  input.addEventListener("focus", () => input.select());
  input.addEventListener("keydown", (event) => {
    const following = slots.slice(slot.index + 1).find((one) => one.input);
    if (event.key === "Enter" && following) { event.preventDefault(); following.input.focus(); }
  });
  slot.input = input;
  if (slot.assessment.counted) row.append(counterButton(slot, -1), input, counterButton(slot, 1));
  else row.append(input);
  if (slot.assessment.unit) row.append(made("span", "", slot.assessment.unit));
  return row;
}


function counterButton(slot, by) {
  const button = made("button", "button button-quiet collect-counter", by > 0 ? "+1" : "-1");
  button.type = "button";
  button.setAttribute("aria-label", said(by > 0 ? "countUp" : "countDown"));
  button.addEventListener("click", () => {
    const floor = slot.assessment.minimum === null ? 0 : slot.assessment.minimum;
    const held = read(slot, slot.input.value);
    const now = held.problem || held.value === null ? 0 : held.value;
    slot.input.value = written(Math.max(floor, now + by));
  });
  return button;
}

function dayField(slot, label) {
  const row = made("div", "collect-day");
  const input = Object.assign(document.createElement("input"), { type: "date", autocomplete: "off" });
  input.setAttribute("aria-label", label);
  const now = made("button", "button button-quiet collect-today", said("today"));
  now.type = "button";
  now.addEventListener("click", () => { input.value = today(); });
  slot.input = input;
  row.append(input, now);
  return row;
}


function writtenField(slot, label) {
  const row = made("div", "collect-day");
  const input = Object.assign(document.createElement("input"), { type: "text", autocomplete: "off", enterKeyHint: "next", dir: "auto" });
  input.setAttribute("aria-label", label);
  slot.input = input;
  row.append(input);
  if (typeof BarcodeDetector === "function") row.append(scanButton(input));
  return row;
}


function scanButton(input) {
  const button = made("button", "button button-quiet collect-today", said("scan"));
  button.type = "button";
  button.addEventListener("click", () => scanInto(input).catch(() => { part("problem").hidden = false; part("problem").textContent = said("scanFailed"); }));
  return button;
}


async function scanInto(input) {
  const detector = new BarcodeDetector();
  const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
  const video = Object.assign(document.createElement("video"), { srcObject: stream, playsInline: true, muted: true });
  part("problem").hidden = false;
  part("problem").textContent = said("scanning");
  try {
    await video.play();
    for (let tries = 0; tries < 200; tries += 1) {
      const [found] = await detector.detect(video);
      if (found) {
        input.value = found.rawValue;
        part("problem").hidden = true;
        return;
      }
      await new Promise((settle) => setTimeout(settle, 100));
    }
    part("problem").textContent = said("scanFailed");
  } finally {
    for (const track of stream.getTracks()) track.stop();
  }
}


function buildFields() {
  slots = [];
  const several = trial.assessments.length > 1;
  fill(part("fields"), trial.assessments.map((assessment) => {
    const box = made("div", "collect-field");
    if (several) box.append(made("p", "collect-field-name", assessment.name));
    const numbers = assessment.subsamples === null ? [null] : Array.from({ length: assessment.subsamples }, (_, index) => index + 1);
    const fields = made("div", numbers.length > 1 && !assessment.scores ? "collect-subsamples" : "");
    const own = numbers.map((subsample, index) => ({ index: slots.length + index, assessment, subsample }));
    slots.push(...own);
    if (assessment.scores && assessment.subsamples !== null) fields.append(tally(own, assessment.name));
    else for (const slot of own) {
      const { subsample } = slot;
      const label = subsample === null ? assessment.name : `${assessment.name}, ${said("subsample", { number: subsample })}`;
      const field = assessment.scores ? singleScore(slot, label) : assessment.allowedValues ? choiceButtons(slot, label)
        : assessment.day ? dayField(slot, label) : assessment.written ? writtenField(slot, label) : numberField(slot, label);
      if (subsample !== null) field.prepend(made("span", "collect-subsample", subsample));
      fields.append(field);
    }
    box.append(fields);
    for (const line of [assessment.scores ? "" : assessment.limits, assessment.how]) if (line) box.append(made("p", "help", line));
    return box;
  }));
  part("fields").classList.toggle("collect-many", slots.length > 1);
}

function showValues(plot) {
  applyLock(plot);
  const absent = slots.every((slot) => absentAt(plot, slot));
  part("absent").hidden = !absent;
  part("nothing").setAttribute("aria-pressed", String(absent));
  for (const slot of slots) {
    const value = valueAt(plot, slot);
    if (slot.refresh) slot.refresh(plot);
    if (slot.input) slot.input.value = written(value);
    else if (slot.group) for (const button of slot.group.children) button.setAttribute("aria-pressed", String(value !== null && button.dataset.value === String(value)));
  }
}

function lockState() {
  return localStorage.getItem("openfurrowLock") || "open";
}


function applyLock(plot) {
  const lock = lockState();
  const held = slots.some((slot) => valueAt(plot, slot) !== null || absentAt(plot, slot));
  const shut = lock === "closed" || (lock === "newOnly" && held);
  for (const slot of slots) {
    if (slot.input) slot.input.readOnly = shut;
    for (const button of slot.group ? slot.group.children : []) button.disabled = shut;
  }
  part("nothing").disabled = shut;
  part("locked").hidden = !shut;
  return shut;
}


function chosenFacts() {
  const kept = localStorage.getItem("openfurrowFacts");
  if (kept !== null) return new Set(kept.split(",").filter((one) => one));
  // Before a choice is made: what the page showed before there was a choice.
  return new Set(["block", "place", ...(localStorage.getItem("openfurrowTreatments") === "shown" ? ["treatment"] : [])]);
}


function buildFacts() {
  const chosen = chosenFacts();
  fill(part("facts"), (trial.facts || []).map((name) => {
    const box = Object.assign(document.createElement("input"), { type: "checkbox", checked: chosen.has(name) });
    box.dataset.fact = name;
    box.addEventListener("change", () => {
      const now = [...part("facts").querySelectorAll("input")].filter((one) => one.checked).map((one) => one.dataset.fact);
      localStorage.setItem("openfurrowFacts", now.join(","));
      show(at, false);
    });
    const label = made("label", "choice");
    label.append(box, document.createTextNode(` ${said(`fact.${name}`)}`));
    return label;
  }));
}


function factsOf(plot) {
  const chosen = chosenFacts();
  const treatment = trial.treatments ? trial.treatments[plot.treatment] : null;
  const told = {
    block: () => said("block", { block: plot.block }),
    place: () => (plot.row === null ? null : said("place", { row: plot.row, column: plot.column })),
    position: () => (plot.position === null ? null : said("position", { position: plot.position })),
    incompleteBlock: () => (plot.incompleteBlock === null ? null : said("incompleteBlock", { block: plot.incompleteBlock })),
    mainPlot: () => (plot.mainPlot === null ? null : said("mainPlot", { mainPlot: plot.mainPlot })),
    treatment: () => (plot.treatment !== null ? plot.treatment : plot.check ? said("check") : null),
    treatmentName: () => (treatment ? treatment.name : plot.check ? said("check") : null),
    factors: () => (treatment ? Object.entries(treatment.levels).map(([factor, level]) => `${factor} ${level}`).join(", ") || null : null),
  };
  return (trial.facts || []).filter((name) => chosen.has(name)).map((name) => told[name]()).filter((one) => one);
}


function show(index, focus = true) {
  at = Math.min(Math.max(index, 0), trial.plots.length - 1);
  const plot = trial.plots[at];
  part("form").hidden = false;
  part("finished").hidden = true;
  part("plot").textContent = plot.plot;
  const facts = factsOf(plot);
  part("where").textContent = facts.join(", ");
  part("excluded").hidden = !plot.excluded;
  part("note").open = false;
  part("noteText").value = "";
  part("noteStatus").textContent = "";
  showValues(plot);
  part("problem").hidden = true;
  part("confirm").hidden = true;
  part("previous").disabled = at === 0;
  part("next").textContent = at === trial.plots.length - 1 ? said("save") : said("next");
  showConflict(plot);
  showStatus();
  showList();
  const wanted = slots.find((slot) => slot.input && valueAt(plot, slot) === null) || slots.find((slot) => slot.input);
  if (focus && wanted && slots[0].input) {
    wanted.input.focus();
    wanted.input.select();
  }
}

function showConflict(plot) {
  const slot = slots.find((one) => isUndecided(keyOf(plot, one)));
  const box = part("conflict");
  box.hidden = slot === undefined;
  if (slot === undefined) return;
  const found = keyOf(plot, slot);
  const conflict = conflicts.get(found);
  const text = conflict
    ? said("conflict", { stored: written(conflict.stored) || said("nothing"), who: conflict.who || "?", own: written(waiting.get(found).value) || said("nothing") })
    : refusals.get(found);
  part("conflictText").textContent = slots.length > 1 ? `${slot.assessment.name}: ${text}` : text;
  part("keepOwn").hidden = !conflict;
  part("reasonRow").hidden = !(refusals.has(found) && waiting.get(found).needsReason);
  part("sendReason").hidden = part("reasonRow").hidden;
  box.dataset.key = found;
}

function showFinished() {
  const missing = trial.plots.filter((plot) => undone.has(plot.plot) && !plot.excluded);
  part("form").hidden = true;
  part("finished").hidden = false;
  part("finishedText").textContent = missing.length ? said("missing", { count: missing.length, plot: missing[0].plot }) : said("finished", { all: trial.plots.length });
  part("finishedHelp").textContent = waiting.size ? said("finishedWaiting", { count: waiting.size }) : said("finishedSaved");
  part("toMissing").hidden = missing.length === 0;
  if (missing.length) part("toMissing").textContent = said("goThere", { plot: missing[0].plot });
}

// --- giving a value

function read(slot, text) {
  const typed = text.trim();
  if (typed === "") return { value: null };
  if (slot.assessment.day) return /^\d{4}-\d{2}-\d{2}$/.test(typed) ? { value: typed } : { problem: said("notADay", { text: typed }) };
  if (slot.assessment.written) return { value: typed };
  // A phone's number keys follow the phone's language, not the page's: the other sign is taken too, unless it could part thousands.
  const isThousands = new RegExp(`\\d[${separator === "." ? "," : "."}]\\d{3}$`).test(typed);
  const plain = typed.replace(",", ".");
  if (isThousands || !/^[+-]?(\d+(\.\d*)?|\.\d+)$/.test(plain)) return { problem: said("notNumber", { text: typed }) };
  return { value: Number(plain) };
}

const outside = ({ minimum, maximum }, value) => typeof value === "number" && ((minimum !== null && value < minimum) || (maximum !== null && value > maximum));

async function keep(plot, slot, value, confirmed, notAvailable = false) {
  const key = keyOf(plot, slot);
  if (value === plot.values[slot.index] && notAvailable === absentAt(plot, slot) && !waiting.has(key)) return;
  const entry = {
    key, trialCode: trial.trialCode, assessment: slot.assessment.code, address: addresses.values, page: page.dataset.page, plot: plot.plot, subsample: slot.subsample,
    value, confirmed, notAvailable, opened: waiting.has(key) ? waiting.get(key).opened : plot.values[slot.index], observedAt: new Date().toISOString(),
    observedBy: part("who").value.trim() || null,
  };
  // Before anything is awaited: the answer to the value before this one may come meanwhile.
  waiting.set(key, entry);
  conflicts.delete(key);
  refusals.delete(key);
  await stored("values", "readwrite", (store) => store.put(entry));
  noteDone(plot);
  showStatus();
  if (navigator.vibrate) navigator.vibrate(15);
  send();
}

async function markNothing() {
  const plot = trial.plots[at];
  if (applyLock(plot)) return;
  const absent = slots.every((slot) => absentAt(plot, slot));
  for (const slot of slots) {
    if (absent) await keep(plot, slot, null, false, false);
    else await keep(plot, slot, null, false, true);
  }
  showValues(plot);
  showList();
  if (!absent) onward(1);
}

async function keepShown(confirmed) {
  const plot = trial.plots[at];
  if (applyLock(plot)) return true;
  const given = slots.filter((slot) => slot.input).map((slot) => ({ slot, ...read(slot, slot.input.value) }));
  const broken = given.find((one) => one.problem);
  part("problem").hidden = !broken;
  if (broken) {
    part("problem").textContent = broken.problem;
    broken.slot.input.focus();
    return false;
  }
  const beyond = given.find((one) => outside(one.slot.assessment, one.value) && one.value !== valueAt(plot, one.slot));
  if (beyond && !confirmed) {
    part("confirmText").textContent = said("outside", { value: written(beyond.value), limits: beyond.slot.assessment.limits });
    part("confirm").hidden = false;
    part("confirmYes").focus();
    return false;
  }
  for (const { slot, value } of given) {
    if (value !== valueAt(plot, slot)) await keep(plot, slot, value, outside(slot.assessment, value));
  }
  return true;
}

function onward(by) {
  if (at + by >= trial.plots.length) { showFinished(); showStatus(); showList(); } else show(at + by);
}

const step = (by, confirmed = false) => inTurn(async () => { if (await keepShown(confirmed)) onward(by); });

// --- sending

async function post(batch) {
  const answer = await ask(batch[0].address, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ values: batch.map(({ assessment, plot, subsample, value, confirmed, notAvailable, opened: before, observedAt, observedBy, reason }) => (
      { assessment, plot, subsample, value, confirmed, notAvailable: Boolean(notAvailable), opened: before, observedAt, observedBy, reason: reason || null })) }),
  });
  if (answer.redirected || answer.status === 401 || answer.status === 403) return null;
  if (answer.ok) return (await answer.json()).results;
  if (answer.status < 500) return batch.map(() => ({ status: "refused", message: said("refused", { status: answer.status }) }));
  throw new Error(`${answer.status}`);
}

function applySent(entry) {
  const slot = slotOf(entry);
  const plot = slot && trial.plots.find((one) => one.plot === entry.plot);
  if (!plot) return;
  plot.values[slot.index] = entry.value;
  if (!plot.absent) plot.absent = slots.map(() => false);
  plot.absent[slot.index] = Boolean(entry.notAvailable);
}

async function settleBatch(batch, results) {
  const sent = [];
  for (const [index, result] of results.entries()) {
    const entry = batch[index];
    const later = waiting.get(entry.key);
    if (later !== entry) {
      // Changed while it was on its way: the server now holds the value before the change.
      if (later && result.status === "saved") {
        applySent(entry);
        later.opened = entry.value;
        await stored("values", "readwrite", (store) => store.put(later));
      }
      continue;
    }
    if (result.status === "saved") {
      applySent(entry);
      waiting.delete(entry.key);
      sent.push(entry);
    } else if (result.status === "conflict") {
      conflicts.set(entry.key, result);
    } else {
      entry.needsReason = result.status === "reason";
      refusals.set(entry.key, result.message);
    }
  }
  if (sent.length) await stored("values", "readwrite", (store) => { sent.forEach((entry) => store.put({ ...entry, saved: true })); return store.count(); });
}

const toSend = () => [...waiting.values()].filter((entry) => !isUndecided(entry.key));

async function send() {
  if (sending) return;
  sending = true;
  let signedOut = false;
  try {
    for (;;) {
      const open = toSend();
      if (open.length === 0) break;
      const batch = open.filter((entry) => entry.address === open[0].address).slice(0, 50);
      const results = await post(batch);
      part("signIn").hidden = results !== null;
      signedOut = results === null;
      if (signedOut) return;
      offline = false;
      await settleBatch(batch, results);
      showStatus();
    }
    await sendPhotos();
    await sendNotes();
  } catch (failure) {
    offline = true;
  } finally {
    sending = false;
    showStatus();
    showList();
    showConflict(trial.plots[at]);
    // What was given while the photographs went out found this busy.
    if (!offline && !signedOut && toSend().length) send();
  }
}

function saveFile() {
  const quoted = (cell) => { const text = cell === null ? "" : String(cell); return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text; };
  const rows = [...waiting.values()].filter((entry) => entry.trialCode === trial.trialCode)
    .map((entry) => [entry.plot, entry.assessment, entry.subsample, entry.value, entry.observedAt, entry.observedBy]);
  const lines = [["plotNumber", "assessmentCode", "subsample", "value", "observedAt", "observedBy"], ...rows].map((cells) => `${cells.map(quoted).join(",")}\r\n`);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob(lines, { type: "text/csv" }));
  link.download = `${trial.trialCode}-${new Date().toISOString().slice(0, 16).replace(/[-:]/g, "")}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

async function sendPhotos() {
  for (const photo of await stored("photos", "readonly", (store) => store.getAll())) {
    if (photo.address !== addresses.photo) continue;
    const query = new URLSearchParams({ plot: photo.plot, name: photo.name, takenOn: photo.takenOn });
    const answer = await fetch(`${photo.address}?${query}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: photo.content });
    if (!answer.ok) throw new Error(`${answer.status}`);
    await stored("photos", "readwrite", (store) => store.delete(photo.key));
  }
  await showPhotos();
}

async function showPhotos() {
  const left = (await stored("photos", "readonly", (store) => store.getAll())).filter((photo) => photo.address === addresses.photo).length;
  part("photoStatus").textContent = left ? said("photosWaiting", { count: left }) : "";
}

async function takePhoto(event) {
  const { plot } = trial.plots[at];
  for (const file of event.target.files) {
    const day = new Date();
    const takenOn = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
    // Safari keeps no files in a private window, but the bytes of one.
    const content = await new Response(file).arrayBuffer();
    await stored("photos", "readwrite", (store) => store.add({ address: addresses.photo, plot, name: file.name, takenOn, content }));
  }
  event.target.value = "";
  part("photoStatus").textContent = said("photoKept");
  sendPhotos().catch(() => { offline = true; showPhotos(); });
}

let recorder = null;


async function recordOrStop() {
  if (recorder) {
    recorder.stop();
    return;
  }
  const { plot } = trial.plots[at];
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    part("photoStatus").textContent = said("recordFailed");
    return;
  }
  const pieces = [];
  recorder = new MediaRecorder(stream);
  recorder.addEventListener("dataavailable", (event) => pieces.push(event.data));
  recorder.addEventListener("stop", async () => {
    for (const track of stream.getTracks()) track.stop();
    recorder = null;
    part("record").textContent = said("record");
    const content = await new Blob(pieces).arrayBuffer();
    const name = `recording-${plot}-${Date.now()}.${(pieces[0] && pieces[0].type.includes("mp4")) ? "mp4" : "webm"}`;
    await stored("photos", "readwrite", (store) => store.add({ address: addresses.photo, plot, name, takenOn: today(), content }));
    part("photoStatus").textContent = said("recordKept");
    sendPhotos().catch(() => { offline = true; showPhotos(); });
  });
  recorder.start();
  part("record").textContent = said("recordStop");
}


async function sendNotes() {
  let sent = 0;
  for (const note of await stored("notes", "readonly", (store) => store.getAll())) {
    if (note.address !== addresses.note) continue;
    const answer = await fetch(note.address, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(note.written) });
    if (!answer.ok) throw new Error(`${answer.status}`);
    await stored("notes", "readwrite", (store) => store.delete(note.key));
    sent += 1;
  }
  await showNotes(sent);
}

async function showNotes(sent = 0) {
  const left = (await stored("notes", "readonly", (store) => store.getAll())).filter((note) => note.address === addresses.note).length;
  part("noteStatus").textContent = left ? said("notesWaiting", { count: left }) : sent ? said("noteSent") : "";
}

async function keepNote() {
  const wrote = part("noteText").value.trim(), who = part("who").value.trim();
  if (!wrote || !who) {
    part("noteStatus").textContent = said(wrote ? "noteNeedsName" : "noteNeedsWords");
    return;
  }
  const written = { plot: trial.plots[at].plot, assessment: slots.length === 1 ? slots[0].assessment.code : null, text: wrote, writtenOn: today(), writtenBy: who };
  await stored("notes", "readwrite", (store) => store.add({ address: addresses.note, written }));
  part("noteText").value = "";
  part("noteStatus").textContent = said("noteKept");
  sendNotes().catch(() => { offline = true; showNotes(); });
}

async function settle(own) {
  const key = part("conflict").dataset.key;
  const entry = waiting.get(key), conflict = conflicts.get(key);
  const plot = trial.plots.find((one) => one.plot === entry.plot);
  const slot = slots.find((one) => keyOf(plot, one) === key);
  if (conflict) plot.values[slot.index] = conflict.stored;
  if (own) {
    if (conflict) entry.opened = conflict.stored;
    entry.reason = part("reason").value.trim() || entry.reason;
    await stored("values", "readwrite", (store) => store.put(entry));
  } else {
    waiting.delete(key);
    await stored("values", "readwrite", (store) => store.delete(key));
  }
  conflicts.delete(key);
  refusals.delete(key);
  noteDone(plot);
  show(at);
  send();
}

// --- starting

async function keepPage() {
  await navigator.serviceWorker.register(page.dataset.worker, { scope: "/" });
  await navigator.serviceWorker.ready;
  const cache = await caches.open(cacheName);
  const assets = [...document.querySelectorAll("script[src], link[rel=stylesheet]")].map((one) => one.src || one.href);
  for (const address of [new URL(page.dataset.page, location.href).href, ...assets]) {
    if (await cache.match(address)) continue;
    const answer = await fetch(address);
    if (!answer.ok || answer.redirected) throw new Error(`${answer.status}`);
    await cache.put(address, answer);
  }
}

async function start() {
  database = await opened();
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist();
  trial = await loadTrial();
  buildFields();
  for (const entry of await stored("values", "readonly", (store) => store.getAll())) {
    if (!entry.saved) waiting.set(entry.key, entry);
    else if (newer) applySent(entry);
  }
  countDone();
  if (!newer) await keepTrial();
  const remembered = localStorage.getItem("openfurrowObserver");
  if (!part("who").value && remembered) part("who").value = remembered;
  part("who").addEventListener("change", () => localStorage.setItem("openfurrowObserver", part("who").value.trim()));
  buildFacts();
  for (const button of document.querySelectorAll("[data-lock]")) {
    button.checked = button.dataset.lock === lockState();
    button.addEventListener("change", () => {
      localStorage.setItem("openfurrowLock", button.dataset.lock);
      show(at, false);
    });
  }
  part("form").addEventListener("submit", (event) => { event.preventDefault(); step(1); });
  part("previous").addEventListener("click", () => step(-1));
  for (const name of ["previous", "next"]) part(name).addEventListener("mousedown", (event) => event.preventDefault());
  part("confirmYes").addEventListener("click", () => step(1, true));
  part("confirmNo").addEventListener("click", () => { part("confirm").hidden = true; slots.find((slot) => slot.input).input.focus(); });
  part("keepOwn").addEventListener("click", () => settle(true));
  part("sendReason").addEventListener("click", () => settle(true));
  part("keepTheirs").addEventListener("click", () => settle(false));
  part("saveFile").addEventListener("click", saveFile);
  part("photo").addEventListener("change", takePhoto);
  if (typeof MediaRecorder === "function" && navigator.mediaDevices) {
    part("record").hidden = false;
    part("record").addEventListener("click", () => recordOrStop());
  }
  part("nothing").addEventListener("click", () => inTurn(markNothing));
  part("noteSend").addEventListener("click", () => inTurn(keepNote));
  part("plots").addEventListener("toggle", showList);
  part("find").addEventListener("input", showList);
  part("toMissing").addEventListener("click", () => show(trial.plots.findIndex((plot) => undone.has(plot.plot) && !plot.excluded)));
  part("again").addEventListener("click", () => show(at));
  addEventListener("online", () => { offline = false; send(); });
  addEventListener("offline", () => { offline = true; showStatus(); });
  setInterval(() => { if (waiting.size) send(); }, 20000);
  part("opening").hidden = true;
  part("work").hidden = false;
  for (const name of ["input", "click"]) part("work").addEventListener(name, () => { touched = true; });
  show(firstToRate());
  if (newer) newer.then((act) => { act(); send(); });
  else send();
  if ("serviceWorker" in navigator) keepPage().then(() => { part("ready").hidden = false; }, () => { part("noWorker").hidden = false; });
  else {
    part("noWorker").hidden = false;
    // Pulling the page down would load it again, which fails out of reach.
    document.documentElement.style.overscrollBehaviorY = "contain";
  }
}

start().catch((failure) => {
  part("opening").hidden = true;
  part("cannot").hidden = false;
  part("cannotReason").textContent = failure.message;
});
