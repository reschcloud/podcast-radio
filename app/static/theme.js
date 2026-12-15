// SPDX-FileCopyrightText: 2026 Michael Resch
// SPDX-License-Identifier: EUPL-1.2

/* Theme before the first paint: saved choice, otherwise the system setting. */
(function () {
  "use strict";

  var STORE_KEY = "podcast-radio.theme";
  var media = window.matchMedia
    ? window.matchMedia("(prefers-color-scheme: light)")
    : null;

  function preference() {
    try {
      var value = window.localStorage.getItem(STORE_KEY);
      if (value === "light" || value === "dark" || value === "auto") return value;
    } catch (e) {
      /* storage blocked */
    }
    return "auto";
  }

  function apply() {
    var pref = preference();
    var light = media ? media.matches : false;
    var resolved = pref === "auto" ? (light ? "light" : "dark") : pref;
    document.documentElement.dataset.theme = resolved;
    document.documentElement.style.colorScheme = resolved;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", resolved === "light" ? "#eceef1" : "#111214");
  }

  apply();
  if (media) {
    if (media.addEventListener) media.addEventListener("change", apply);
    else if (media.addListener) media.addListener(apply);
  }
  window.podcastRadioApplyTheme = apply;
})();
