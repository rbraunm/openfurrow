// SPDX-License-Identifier: Apache-2.0
// Rating plots on a phone. A value is kept in this browser the moment it is given and leaves it only once the server has it.
"use strict";

const page = document.getElementById("collect");
const words = JSON.parse(page.dataset.words);
const addresses = { data: page.dataset.data, values: page.dataset.values, photo: page.dataset.photo };
const separator = page.dataset.separator;
const part = (name) => page.querySelector(`[data-part="${name}"]`);
const said = (key, facts = {}) => Object.entries(facts).reduce((text, [name, value]) => text.replaceAll(`{${name}}`, value), words[key]);

let trial, database, at = 0, sending = false, offline = false;
const waiting = new Map();
const conflicts = new Map();
const refusals = new Map();

const keyOf = (plot, subsample) => `${trial.trialCode}|${trial.assessment.code}|${plot}|${subsample ?? ""}`;

function opened() {
  return new Promise((resolve, reject) => {
    const asked = indexedDB.open("openfurrowCollect", 1);
    asked.onupgradeneeded = () => {
      asked.result.createObjectStore("values", { keyPath: "key" });
      asked.result.createObjectStore("photos", { keyPath: "key", autoIncrement: true });
      asked.result.createObjectStore("trials");
    };
    asked.onsuccess = () => resolve(asked.result);
    asked.onerror = () => reject(asked.error);
  });
}

function stored(name, mode, act) {
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(name, mode);
    const asked = act(transaction.objectStore(name));
    transaction.oncomplete = () => resolve(asked.result);
    transaction.onerror = transaction.onabort = () => reject(transaction.error);
  });
}

async function loadTrial() {
  try {
    const answer = await fetch(addresses.data, { headers: { Accept: "application/json" } });
    if (!answer.ok || answer.redirected) throw new Error(`${answer.status}`);
    const found = await answer.json();
    await stored("trials", "readwrite", (store) => store.put(found, addresses.data));
    return found;
  } catch (failure) {
    const kept = await stored("trials", "readonly", (store) => store.get(addresses.data));
    if (kept === undefined) throw failure;
    offline = true;
    return kept;
  }
}

// --- what is shown

const valueAt = (plot, index) => {
  const held = waiting.get(keyOf(plot.plot, trial.assessment.subsamples ? index + 1 : null));
  return held ? held.value : plot.values[index];
};
const isDone = (plot) => plot.values.every((_, index) => valueAt(plot, index) !== null);
const written = (value) => (value === null ? "" : String(value).replace(".", separator));

function showStatus() {
  const count = waiting.size, undecided = conflicts.size + refusals.size;
  const box = part("status");
  const state = count === 0 ? "saved" : undecided ? "undecided" : offline ? "offline" : "sending";
  box.textContent = said({ saved: "allSaved", undecided: "undecided", offline: "waitingOffline", sending: "waiting" }[state],
    { count: undecided || count });
  box.dataset.state = state;
  part("progress").textContent = said("progress", { done: trial.plots.filter(isDone).length, all: trial.plots.length });
}

function showList() {
  part("list").replaceChildren(...trial.plots.map((plot, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "collect-plot";
    button.dataset.state = plot.values.some((_, own) => conflicts.has(keyOf(plot.plot, trial.assessment.subsamples ? own + 1 : null))) ? "conflict"
      : isDone(plot) ? "done" : "empty";
    if (index === at) button.setAttribute("aria-current", "true");
    button.textContent = plot.plot;
    button.addEventListener("click", () => { show(index); part("plots").open = false; });
    return button;
  }));
}

function choiceButtons(plot, index) {
  const group = document.createElement("div");
  group.className = "collect-choices";
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", trial.assessment.name);
  for (const choice of trial.assessment.allowedValues) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = choice;
    button.setAttribute("aria-pressed", String(valueAt(plot, index) === choice));
    button.addEventListener("click", async () => {
      await keep(plot, index, valueAt(plot, index) === choice ? null : choice, false);
      if (index === plot.values.length - 1 && valueAt(plot, index) !== null) step(1); else show(at);
    });
    group.append(button);
  }
  return group;
}

function numberField(plot, index) {
  const row = document.createElement("div");
  row.className = "collect-number";
  const input = document.createElement("input");
  input.type = "text";
  input.inputMode = "decimal";
  input.autocomplete = "off";
  input.enterKeyHint = "next";
  input.value = written(valueAt(plot, index));
  input.setAttribute("aria-label", trial.assessment.subsamples ? said("subsample", { number: index + 1 }) : trial.assessment.name);
  input.dataset.index = index;
  row.append(input);
  if (trial.assessment.unit) row.append(Object.assign(document.createElement("span"), { textContent: trial.assessment.unit }));
  return row;
}

function show(index, focus = true) {
  at = Math.min(Math.max(index, 0), trial.plots.length - 1);
  const plot = trial.plots[at];
  part("plot").textContent = plot.plot;
  const where = [said("block", { block: plot.block })];
  if (plot.row !== null) where.push(said("place", { row: plot.row, column: plot.column }));
  part("where").textContent = where.join(", ");
  const treatment = plot.treatment ?? (plot.check ? said("check") : null);
  part("treatment").textContent = part("showTreatments").checked && treatment !== null ? treatment : "";
  part("excluded").hidden = !plot.excluded;
  const fields = plot.values.map((_, own) => (trial.assessment.allowedValues ? choiceButtons(plot, own) : numberField(plot, own)));
  part("fields").replaceChildren(...fields);
  part("problem").hidden = true;
  part("confirm").hidden = true;
  part("previous").disabled = at === 0;
  part("next").textContent = at === trial.plots.length - 1 ? said("save") : said("next");
  showConflict(plot);
  showStatus();
  showList();
  if (focus && !trial.assessment.allowedValues) {
    const input = part("fields").querySelector("input");
    input.focus();
    input.select();
  }
}

function showConflict(plot) {
  const found = plot.values.map((_, own) => keyOf(plot.plot, trial.assessment.subsamples ? own + 1 : null)).find((key) => conflicts.has(key) || refusals.has(key));
  const box = part("conflict");
  box.hidden = found === undefined;
  if (found === undefined) return;
  const conflict = conflicts.get(found);
  part("conflictText").textContent = conflict
    ? said("conflict", { stored: written(conflict.stored) || said("nothing"), who: conflict.who ?? "?", own: written(waiting.get(found).value) || said("nothing") })
    : refusals.get(found);
  part("keepOwn").hidden = !conflict;
  part("reasonRow").hidden = !(refusals.has(found) && waiting.get(found)?.needsReason);
  part("sendReason").hidden = part("reasonRow").hidden;
  box.dataset.key = found;
}

// --- giving a value

function read(text) {
  const typed = text.trim();
  if (typed === "") return { value: null };
  const plain = separator === "." ? typed : typed.replace(separator, ".");
  if (!/^[+-]?(\d+(\.\d*)?|\.\d+)$/.test(plain)) return { problem: said("notNumber", { text: typed }) };
  return { value: Number(plain) };
}

const outside = (value) => typeof value === "number"
  && ((trial.assessment.minimum !== null && value < trial.assessment.minimum) || (trial.assessment.maximum !== null && value > trial.assessment.maximum));

async function keep(plot, index, value, confirmed) {
  const subsample = trial.assessment.subsamples ? index + 1 : null;
  const key = keyOf(plot.plot, subsample);
  if (value === plot.values[index] && !waiting.has(key)) return;
  const entry = {
    key, trialCode: trial.trialCode, assessment: trial.assessment.code, address: addresses.values, plot: plot.plot, subsample, value, confirmed,
    opened: waiting.has(key) ? waiting.get(key).opened : plot.values[index], observedAt: new Date().toISOString(), observedBy: part("who").value.trim() || null,
  };
  await stored("values", "readwrite", (store) => store.put(entry));
  waiting.set(key, entry);
  conflicts.delete(key);
  refusals.delete(key);
  send();
}

async function keepShown(confirmed) {
  const plot = trial.plots[at];
  if (trial.assessment.allowedValues) return true;
  const inputs = [...part("fields").querySelectorAll("input")];
  const readings = inputs.map((input) => read(input.value));
  const broken = readings.findIndex((reading) => reading.problem);
  const box = part("problem");
  box.hidden = broken < 0;
  if (broken >= 0) {
    box.textContent = readings[broken].problem;
    inputs[broken].focus();
    return false;
  }
  const beyond = readings.findIndex((reading, index) => outside(reading.value) && reading.value !== valueAt(plot, index));
  if (beyond >= 0 && !confirmed) {
    part("confirmText").textContent = said("outside", { value: written(readings[beyond].value), limits: page.dataset.limits });
    part("confirm").hidden = false;
    part("confirmYes").focus();
    return false;
  }
  for (const [index, reading] of readings.entries()) {
    if (reading.value !== valueAt(plot, index)) await keep(plot, index, reading.value, outside(reading.value));
  }
  return true;
}

async function step(by, confirmed = false) {
  if (await keepShown(confirmed)) show(at + by);
}

// --- sending

async function send() {
  if (sending || waiting.size === 0) { if (trial) showStatus(); return; }
  sending = true;
  const batch = [...waiting.values()].filter((entry) => !conflicts.has(entry.key) && !refusals.has(entry.key)).slice(0, 50);
  try {
    if (batch.length === 0) return;
    const answer = await fetch(addresses.values, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ values: batch.map(({ plot, subsample, value, confirmed, opened, observedAt, observedBy, reason }) => (
        { plot, subsample, value, confirmed, opened, observedAt, observedBy, reason: reason ?? null })) }),
    });
    if (answer.redirected || answer.status === 401 || answer.status === 403) { part("signIn").hidden = false; return; }
    if (!answer.ok) throw new Error(`${answer.status}`);
    offline = false;
    for (const [index, result] of (await answer.json()).results.entries()) {
      const entry = batch[index];
      if (waiting.get(entry.key) !== entry) continue;
      const plot = trial.plots.find((one) => one.plot === entry.plot);
      if (result.status === "saved") {
        plot.values[(entry.subsample ?? 1) - 1] = entry.value;
        waiting.delete(entry.key);
        await stored("values", "readwrite", (store) => store.delete(entry.key));
      } else if (result.status === "conflict") {
        conflicts.set(entry.key, result);
      } else {
        entry.needsReason = result.status === "reason";
        refusals.set(entry.key, result.message);
      }
    }
    await sendPhotos();
  } catch (failure) {
    offline = true;
  } finally {
    sending = false;
    showStatus();
    showList();
    showConflict(trial.plots[at]);
  }
  if (!offline && [...waiting.keys()].some((key) => !conflicts.has(key) && !refusals.has(key))) send();
}

async function sendPhotos() {
  for (const photo of await stored("photos", "readonly", (store) => store.getAll())) {
    if (photo.address !== addresses.photo) continue;
    const query = new URLSearchParams({ plot: photo.plot, name: photo.name, takenOn: photo.takenOn });
    const answer = await fetch(`${photo.address}?${query}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: photo.content });
    if (!answer.ok) throw new Error(`${answer.status}`);
    await stored("photos", "readwrite", (store) => store.delete(photo.key));
  }
  const left = (await stored("photos", "readonly", (store) => store.getAll())).filter((photo) => photo.address === addresses.photo).length;
  part("photoStatus").textContent = left ? said("photosWaiting", { count: left }) : "";
}

async function takePhoto(event) {
  for (const file of event.target.files) {
    const day = new Date();
    const takenOn = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
    await stored("photos", "readwrite", (store) => store.add({ address: addresses.photo, plot: trial.plots[at].plot, name: file.name, takenOn, content: file }));
  }
  event.target.value = "";
  part("photoStatus").textContent = said("photoKept");
  sendPhotos().catch(() => { offline = true; part("photoStatus").textContent = said("photosWaiting", { count: "…" }); });
}

async function settle(own) {
  const key = part("conflict").dataset.key;
  const entry = waiting.get(key), conflict = conflicts.get(key);
  const plot = trial.plots.find((one) => one.plot === entry.plot);
  if (own) {
    entry.opened = conflict ? conflict.stored : entry.opened;
    entry.reason = part("reason").value.trim() || entry.reason;
    if (conflict) plot.values[(entry.subsample ?? 1) - 1] = conflict.stored;
    await stored("values", "readwrite", (store) => store.put(entry));
  } else {
    if (conflict) plot.values[(entry.subsample ?? 1) - 1] = conflict.stored;
    waiting.delete(key);
    await stored("values", "readwrite", (store) => store.delete(key));
  }
  conflicts.delete(key);
  refusals.delete(key);
  show(at);
  send();
}

// --- starting

async function start() {
  database = await opened();
  if (navigator.storage?.persist) navigator.storage.persist();
  trial = await loadTrial();
  for (const entry of await stored("values", "readonly", (store) => store.getAll())) {
    if (entry.trialCode === trial.trialCode && entry.assessment === trial.assessment.code) waiting.set(entry.key, entry);
  }
  const remembered = { who: localStorage.getItem("openfurrowObserver"), treatments: localStorage.getItem("openfurrowTreatments") };
  if (!part("who").value && remembered.who) part("who").value = remembered.who;
  part("who").addEventListener("change", () => localStorage.setItem("openfurrowObserver", part("who").value.trim()));
  part("showTreatments").checked = remembered.treatments === "shown";
  part("showTreatments").addEventListener("change", (event) => {
    localStorage.setItem("openfurrowTreatments", event.target.checked ? "shown" : "hidden");
    show(at, false);
  });
  part("form").addEventListener("submit", (event) => { event.preventDefault(); step(1); });
  part("previous").addEventListener("click", () => step(-1));
  part("confirmYes").addEventListener("click", () => step(1, true));
  part("confirmNo").addEventListener("click", () => { part("confirm").hidden = true; part("fields").querySelector("input").focus(); });
  part("keepOwn").addEventListener("click", () => settle(true));
  part("sendReason").addEventListener("click", () => settle(true));
  part("keepTheirs").addEventListener("click", () => settle(false));
  part("photo").addEventListener("change", takePhoto);
  addEventListener("online", () => { offline = false; send(); sendPhotos().catch(() => { offline = true; }); });
  addEventListener("offline", () => { offline = true; showStatus(); });
  setInterval(() => { if (waiting.size) send(); }, 20000);
  const wanted = Number(page.dataset.plot);
  const first = trial.plots.findIndex((plot) => (wanted ? plot.plot === wanted : !isDone(plot)));
  part("work").hidden = false;
  show(Math.max(first, 0));
  send();
  sendPhotos().catch(() => { offline = true; });
  if ("serviceWorker" in navigator) navigator.serviceWorker.register(page.dataset.worker, { scope: "/" }).catch(() => { part("noWorker").hidden = false; });
  else part("noWorker").hidden = false;
}

start().catch((failure) => {
  part("cannot").hidden = false;
  part("cannotReason").textContent = failure.message;
});
