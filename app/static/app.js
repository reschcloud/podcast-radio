// SPDX-FileCopyrightText: 2026 Michael Resch
// SPDX-License-Identifier: EUPL-1.2

(function () {
  "use strict";

  var messages = {};
  try {
    var data = document.getElementById("i18n-data");
    if (data) messages = JSON.parse(data.textContent || "{}");
  } catch (e) {
    messages = {};
  }

  function tr(key) {
    return Object.prototype.hasOwnProperty.call(messages, key) ? messages[key] : key;
  }

  // ------------------------------------------------------------ appearance
  var themeInputs = document.querySelectorAll("input[data-theme-choice]");
  var languageSelect = document.getElementById("language-select");
  var THEME_KEY = "podcast-radio.theme";
  var LANGUAGE_COOKIE = "podcast-radio.lang";

  function currentTheme() {
    try {
      return window.localStorage.getItem(THEME_KEY) || "auto";
    } catch (e) {
      return "auto";
    }
  }

  function markThemeInputs() {
    var theme = currentTheme();
    themeInputs.forEach(function (input) {
      input.checked = input.value === theme;
    });
  }

  themeInputs.forEach(function (input) {
    input.addEventListener("change", function () {
      if (!input.checked) return;
      try {
        window.localStorage.setItem(THEME_KEY, input.value);
      } catch (e) {
        /* storage blocked */
      }
      markThemeInputs();
      if (window.podcastRadioApplyTheme) window.podcastRadioApplyTheme();
    });
  });
  markThemeInputs();
  if (languageSelect) {
    languageSelect.addEventListener("change", function () {
      document.cookie =
        LANGUAGE_COOKIE + "=" + encodeURIComponent(languageSelect.value) +
        "; path=/; max-age=31536000; SameSite=Lax";
      window.location.reload();
    });
  }

  // ------------------------------------------------------------ feed URL test
  var testButton = document.getElementById("test-feed-url");
  var feedUrlInput = document.getElementById("feed_url");
  var feedTestResult = document.getElementById("feed-url-result");
  if (testButton && feedUrlInput && feedTestResult) {
    testButton.addEventListener("click", function () {
      var url = feedUrlInput.value.trim();
      var form = testButton.closest("form");
      var csrfInput = form ? form.querySelector('input[name="_csrf"]') : null;
      var body = new URLSearchParams();
      body.set("feed_url", url);
      if (csrfInput) body.set("_csrf", csrfInput.value);

      function show(ok, message) {
        feedTestResult.hidden = false;
        feedTestResult.textContent = message;
        feedTestResult.setAttribute("data-tone", ok ? "ok" : "error");
      }

      if (!url) {
        show(false, tr("Enter a feed URL."));
        feedUrlInput.focus();
        return;
      }
      testButton.disabled = true;
      feedTestResult.hidden = false;
      feedTestResult.textContent = tr("Testing URL…");
      feedTestResult.setAttribute("data-tone", "warn");
      var endpoint = testButton.getAttribute("data-test-url") || "/admin/stations/test-url";
      fetch(endpoint, {
        method: "POST",
        body: body,
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      })
        .then(function (response) {
          return response.json().then(function (data) {
            return { ok: response.ok && data.ok, data: data };
          });
        })
        .then(function (result) {
          if (result.data && result.data.message) {
            show(Boolean(result.ok || result.data.ok), result.data.message);
          } else {
            show(false, tr("The URL test failed."));
          }
        })
        .catch(function () {
          show(false, tr("The URL test failed."));
        })
        .finally(function () {
          testButton.disabled = false;
        });
    });
  }

  // ------------------------------------------------------------ update hint
  var hint = document.querySelector(".update-hint");
  var dismissButton = document.getElementById("dismiss-update");
  var UPDATE_KEY = "podcast-radio.update-dismissed";
  if (hint) {
    var version = hint.getAttribute("data-update-version") || "";
    var dismissed = "";
    try {
      dismissed = window.localStorage.getItem(UPDATE_KEY) || "";
    } catch (e) {
      dismissed = "";
    }
    if (dismissed === version) {
      hint.hidden = true;
    } else if (dismissButton) {
      dismissButton.addEventListener("click", function () {
        try {
          window.localStorage.setItem(UPDATE_KEY, version);
        } catch (e) {
          /* storage blocked */
        }
        hint.hidden = true;
      });
    }
  }

  // ------------------------------------------------------------ player
  var audio = document.getElementById("player");
  var statusElement = document.getElementById("player-status");
  var stationButtons = Array.prototype.slice.call(
    document.querySelectorAll(".station-btn")
  );
  if (!audio) return;

  var currentStation = null;
  var wantPlay = false;
  var reconnectTimer = null;
  var stallTimer = null;
  var reconnectAttempt = 0;
  var glowState = null;

  function setStatus(key) {
    if (statusElement) statusElement.textContent = tr(key);
  }

  function setGlowState(state) {
    if (!currentStation) return;
    var wrap = currentStation.closest(".station-wrap");
    if (!wrap) return;
    if (glowState === state) return;
    glowState = state;
    wrap.classList.remove("is-buffering", "is-playing");
    if (state === "buffering") {
      // Restart the build-up animation whenever buffering starts again.
      void wrap.offsetWidth;
      wrap.classList.add("is-buffering");
    } else if (state === "playing") {
      wrap.classList.add("is-playing");
    }
  }

  function clearTimers() {
    if (reconnectTimer) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (stallTimer) {
      window.clearTimeout(stallTimer);
      stallTimer = null;
    }
  }

  function streamUrl() {
    if (!currentStation) return "";
    return currentStation.getAttribute("data-stream-url") + "?t=" + Date.now();
  }

  function markActive(button) {
    stationButtons.forEach(function (item) {
      var active = item === button;
      item.classList.toggle("active", active);
      var wrap = item.closest(".station-wrap");
      if (wrap) {
        wrap.classList.toggle("active", active);
        if (!active) wrap.classList.remove("is-buffering", "is-playing");
      }
      item.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function startPlayback() {
    if (!currentStation) return;
    try {
      audio.src = streamUrl();
      audio.load();
      var promise = audio.play();
      if (promise && promise.catch) {
        promise.catch(function (error) {
          if (error && error.name === "NotAllowedError") {
            wantPlay = false;
            glowState = null;
            markActive(null);
            setStatus("Paused");
          } else {
            scheduleReconnect();
          }
        });
      }
    } catch (e) {
      scheduleReconnect();
    }
  }

  function scheduleReconnect() {
    if (!currentStation || !wantPlay || reconnectTimer) return;
    clearTimers();
    setStatus("Connection lost – reconnecting…");
    setGlowState("buffering");
    var delay = Math.min(1000 * Math.pow(2, reconnectAttempt), 10000);
    reconnectAttempt += 1;
    reconnectTimer = window.setTimeout(function () {
      reconnectTimer = null;
      if (!currentStation || !wantPlay) return;
      startPlayback();
    }, delay);
  }

  function armStallTimer() {
    if (stallTimer) return;
    stallTimer = window.setTimeout(function () {
      stallTimer = null;
      if (!currentStation || !wantPlay) return;
      if (audio.readyState < 3) scheduleReconnect();
    }, 9000);
  }

  function selectStation(button) {
    if (button.disabled) return;
    clearTimers();
    reconnectAttempt = 0;
    wantPlay = true;
    glowState = null;
    currentStation = button;
    markActive(button);
    setStatus("Connecting…");
    setGlowState("buffering");
    startPlayback();
  }

  stationButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      selectStation(button);
    });
  });

  audio.addEventListener("playing", function () {
    reconnectAttempt = 0;
    if (stallTimer) {
      window.clearTimeout(stallTimer);
      stallTimer = null;
    }
    setGlowState("playing");
    setStatus("Live");
  });
  audio.addEventListener("waiting", function () {
    if (!currentStation || !wantPlay) return;
    setStatus("Buffering…");
    setGlowState("buffering");
    armStallTimer();
  });
  audio.addEventListener("stalled", function () {
    if (!currentStation || !wantPlay) return;
    setStatus("Buffering…");
    setGlowState("buffering");
    armStallTimer();
  });
  audio.addEventListener("ended", function () {
    if (currentStation && wantPlay) scheduleReconnect();
  });
  audio.addEventListener("error", function () {
    if (currentStation && wantPlay) scheduleReconnect();
  });
  audio.addEventListener("timeupdate", function () {
    if (audio.readyState >= 3 && stallTimer) {
      window.clearTimeout(stallTimer);
      stallTimer = null;
    }
  });
  window.addEventListener("online", function () {
    if (currentStation && wantPlay && audio.paused) scheduleReconnect();
  });
})();
