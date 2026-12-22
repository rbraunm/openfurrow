// SPDX-License-Identifier: Apache-2.0
// Keeps the collection page, its trial and its styles for when there is no connection. Everything else goes to the network untouched.
"use strict";

const kept = "openfurrow-collect";
const isKept = (address) => /^\/trials\/[^/]+\/collect(\/data)?$/.test(address.pathname) || address.pathname.startsWith("/static/");

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  const address = new URL(event.request.url);
  if (event.request.method !== "GET" || address.origin !== self.location.origin || !isKept(address)) return;
  event.respondWith((async () => {
    const cache = await caches.open(kept);
    try {
      const answer = await fetch(event.request);
      if (answer.status === 200 && !answer.redirected) await cache.put(event.request, answer.clone());
      return answer;
    } catch (failure) {
      const held = await cache.match(event.request);
      if (held) return held;
      throw failure;
    }
  })());
});
