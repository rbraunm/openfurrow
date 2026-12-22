// SPDX-License-Identifier: Apache-2.0
"use strict";

for (const field of document.querySelectorAll("[data-submits]")) {
  field.addEventListener("change", () => field.form.requestSubmit());
}
for (const form of document.querySelectorAll("form.sign-out")) {
  form.addEventListener("submit", () => { if ("caches" in window) caches.delete("openfurrow-collect"); });
}
for (const wide of document.querySelectorAll(".table-scroll")) {
  if (wide.scrollWidth > wide.clientWidth) wide.tabIndex = 0;
}
for (const button of document.querySelectorAll("[data-prints]")) {
  button.hidden = false;
  button.addEventListener("click", () => window.print());
}
