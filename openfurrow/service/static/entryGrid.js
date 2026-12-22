// SPDX-License-Identifier: Apache-2.0
"use strict";

(() => {
  const table = document.querySelector("[data-entry-grid]");
  if (!table) return;
  const grid = [...table.tBodies[0].rows].map((row) => [...row.querySelectorAll('input[type="text"][name^="value-"]')]);
  const placeOf = (input) => {
    const row = grid.findIndex((cells) => cells.includes(input));
    return [row, row < 0 ? -1 : grid[row].indexOf(input)];
  };
  const go = (row, column) => {
    const target = grid[row]?.[column];
    if (!target) return false;
    target.focus();
    target.select();
    return true;
  };

  table.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const [row, column] = placeOf(event.target);
    if (row < 0) return;
    const moves = { ArrowUp: [-1, 0], ArrowDown: [1, 0], Enter: [event.shiftKey ? -1 : 1, 0] };
    const move = moves[event.key];
    if (move && go(row + move[0], column + move[1])) event.preventDefault();
    else if (event.key === "Enter" && row === grid.length - 1 && go(0, column + 1)) event.preventDefault();
  });

  table.addEventListener("paste", (event) => {
    const [row, column] = placeOf(event.target);
    const text = event.clipboardData?.getData("text/plain") ?? "";
    if (row < 0 || !/[\t\r\n]/.test(text.replace(/[\r\n]+$/, ""))) return;
    event.preventDefault();
    const lines = text.replace(/\r\n?/g, "\n").replace(/\n+$/, "").split("\n");
    let last = event.target;
    lines.forEach((line, down) => line.split("\t").forEach((value, right) => {
      const target = grid[row + down]?.[column + right];
      if (!target) return;
      target.value = value.trim();
      target.dispatchEvent(new Event("input", { bubbles: true }));
      last = target;
    }));
    last.focus();
  });

  const form = table.closest("form");
  let changed = false;
  table.addEventListener("input", () => { changed = true; });
  form.addEventListener("submit", () => { changed = false; });
  window.addEventListener("beforeunload", (event) => { if (changed) event.preventDefault(); });
  document.querySelector("[data-entry-keys]").hidden = false;
})();
