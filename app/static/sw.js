/* SPDX-FileCopyrightText: 2026 Michael Resch */
/* SPDX-License-Identifier: EUPL-1.2 */
/* Service worker of the web app (ADR 0028), served as /sw.js with the version and root
   path filled in. It keeps only the files of this version and the offline page. Pages,
   streams and the API always come from the server: nothing private is stored, and a
   page never shows an old state. */
"use strict";

var VERSION = "__VERSION__";
var ROOT = "__ROOT__";
var CACHE = "podcast-radio-" + VERSION;
var FILES = [
  ROOT + "/offline",
  ROOT + "/static/style.css?v=" + VERSION,
  ROOT + "/static/theme.js?v=" + VERSION,
  ROOT + "/static/app.js?v=" + VERSION,
  ROOT + "/static/favicon.svg",
  ROOT + "/static/icons/icon-192.png?v=" + VERSION,
  ROOT + "/static/icons/icon-512.png?v=" + VERSION,
  ROOT + "/static/icons/apple-touch-icon.png?v=" + VERSION
];

self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(CACHE).then(function (cache) {
    return cache.addAll(FILES);
  }).then(function () { return self.skipWaiting(); }));
});

self.addEventListener("activate", function (event) {
  // Files of older versions go.
  event.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) {
      return k.indexOf("podcast-radio-") === 0 && k !== CACHE;
    }).map(function (k) { return caches.delete(k); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET") return;
  var url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (request.mode === "navigate") {
    // Always the server; the offline page only when it cannot be reached.
    event.respondWith(fetch(request).catch(function () {
      return caches.match(ROOT + "/offline");
    }));
    return;
  }
  if (url.pathname.indexOf(ROOT + "/static/") === 0) {
    // Versioned files: from the cache when there, else from the server.
    event.respondWith(caches.match(request).then(function (hit) {
      return hit || fetch(request);
    }));
  }
  // Everything else (pages, streams, status endpoints): the browser asks the server.
});
