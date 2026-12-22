// SPDX-License-Identifier: Apache-2.0
// Keeps the collection page and what it is made of for when there is no connection, or a poor one. Everything else goes to the network untouched.
"use strict";

const kept = "openfurrow-collect";
const patience = 1000;
const isPage = (address) => /^\/trials\/[^/]+\/collect$/.test(address.pathname);
const isAsset = (address) => address.pathname.startsWith("/static/") && address.searchParams.has("v");

function keyOf(address) {
  const own = new URL(address.href);
  own.searchParams.delete("plot");
  return own.href;
}

async function heldFor(cache, address) {
  const exact = await cache.match(keyOf(address));
  if (exact || isAsset(address) || address.searchParams.has("assessment")) return exact;
  // A label's code names the trial and the plot, not what is rated: the page kept last of the trial opens.
  const others = (await cache.keys()).filter((one) => new URL(one.url).pathname === address.pathname);
  return others.length ? cache.match(others[others.length - 1]) : undefined;
}

async function answerFor(event, address) {
  const cache = await caches.open(kept);
  const held = await heldFor(cache, address);
  if (held && isAsset(address)) return held;
  const fetched = fetch(event.request).then(async (found) => {
    if (found.status === 200 && !found.redirected) await cache.put(keyOf(address), found.clone());
    return found;
  });
  if (!held) return fetched;
  const usable = fetched.then((found) => (found.status >= 500 ? held : found), () => held);
  event.waitUntil(usable);
  return Promise.race([usable, new Promise((resolve) => { setTimeout(() => resolve(held), patience); })]);
}

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  const address = new URL(event.request.url);
  if (event.request.method !== "GET" || address.origin !== self.location.origin || !(isPage(address) || isAsset(address))) return;
  event.respondWith(answerFor(event, address));
});
