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

  // ------------------------------------------------------------ settings sheet
  var dialog = document.getElementById("settings-dialog");
  var openButton = document.getElementById("open-settings");
  var closeButton = document.getElementById("close-settings");
  var themeInputs = document.querySelectorAll(
    'input[name="theme"], input[data-theme-choice]'
  );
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

  if (openButton && dialog && typeof dialog.showModal === "function") {
    openButton.addEventListener("click", function () {
      markThemeInputs();
      dialog.showModal();
    });
  }
  if (closeButton && dialog) {
    closeButton.addEventListener("click", function () {
      dialog.close();
    });
  }
  if (dialog) {
    dialog.addEventListener("click", function (event) {
      if (event.target === dialog) dialog.close();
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
  var stateBadge = document.getElementById("player-state");
  var stateText = document.getElementById("player-state-text");
  var stationTitle = document.getElementById("stationTitle");
  var stationDescription = document.getElementById("stationDescription");
  var stationButtons = Array.prototype.slice.call(
    document.querySelectorAll(".station-btn")
  );
  if (!audio) return;

  var currentStation = null;
  var wantPlay = false;
  var switching = false;
  var reconnecting = false;
  var reconnectTimer = null;
  var stallTimer = null;
  var reconnectAttempt = 0;

  function setState(key, tone) {
    if (stateText) stateText.textContent = tr(key);
    if (stateBadge) stateBadge.setAttribute("data-tone", tone);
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
    var base = currentStation.getAttribute("data-stream-url");
    return base + "?t=" + Date.now();
  }

  function startPlayback() {
    if (!currentStation) return;
    switching = true;
    try {
      audio.src = streamUrl();
      audio.load();
      var promise = audio.play();
      if (promise && promise.catch) {
        promise.catch(function (error) {
          switching = false;
          if (error && error.name === "NotAllowedError") {
            wantPlay = false;
            reconnecting = false;
            setState("Paused", "idle");
          } else {
            scheduleReconnect();
          }
        });
      }
    } catch (e) {
      switching = false;
      scheduleReconnect();
    }
    window.setTimeout(function () {
      switching = false;
    }, 400);
  }

  function scheduleReconnect() {
    if (!currentStation || !wantPlay) return;
    if (reconnectTimer) return;
    clearTimers();
    reconnecting = true;
    setState("Connection lost – reconnecting…", "warn");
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
      if (audio.readyState < 3) {
        scheduleReconnect();
      }
    }, 9000);
  }

  function selectStation(button) {
    if (button.disabled) return;
    clearTimers();
    reconnectTimer = null;
    stallTimer = null;
    reconnectAttempt = 0;
    reconnecting = false;
    wantPlay = true;
    currentStation = button;
    stationButtons.forEach(function (item) {
      item.classList.toggle("active", item === button);
    });
    if (stationTitle) stationTitle.textContent = button.getAttribute("data-title") || "";
    if (stationDescription) {
      stationDescription.textContent = button.getAttribute("data-description") || "";
    }
    setState("Connecting…", "accent");
    startPlayback();
  }

  stationButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      selectStation(button);
    });
  });

  audio.addEventListener("play", function () {
    if (!currentStation) return;
    wantPlay = true;
    reconnecting = true;
    if (audio.readyState < 3) setState("Connecting…", "accent");
  });
  audio.addEventListener("playing", function () {
    reconnecting = false;
    reconnectAttempt = 0;
    if (reconnectTimer) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (stallTimer) {
      window.clearTimeout(stallTimer);
      stallTimer = null;
    }
    setState("Live", "ok");
  });
  audio.addEventListener("waiting", function () {
    if (!currentStation || !wantPlay) return;
    setState("Buffering…", "warn");
    armStallTimer();
  });
  audio.addEventListener("stalled", function () {
    if (!currentStation || !wantPlay) return;
    setState("Buffering…", "warn");
    armStallTimer();
  });
  audio.addEventListener("pause", function () {
    if (switching || reconnecting) return;
    if (audio.ended) return;
    wantPlay = false;
    clearTimers();
    setState("Paused", "idle");
  });
  audio.addEventListener("ended", function () {
    if (currentStation && wantPlay) scheduleReconnect();
  });
  audio.addEventListener("error", function () {
    if (currentStation && wantPlay) scheduleReconnect();
  });
  audio.addEventListener("timeupdate", function () {
    if (audio.readyState >= 3) {
      reconnecting = false;
      if (stallTimer) {
        window.clearTimeout(stallTimer);
        stallTimer = null;
      }
    }
  });
  window.addEventListener("online", function () {
    if (currentStation && wantPlay && audio.paused) scheduleReconnect();
  });
})();
