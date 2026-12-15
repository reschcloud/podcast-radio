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

  function tr(key, params) {
    var text = Object.prototype.hasOwnProperty.call(messages, key) ? messages[key] : key;
    if (params) {
      Object.keys(params).forEach(function (name) {
        text = text.replace(
          new RegExp("\\{" + name + "\\}", "g"),
          String(params[name])
        );
      });
    }
    return text;
  }

  // ------------------------------------------------------------ appearance
  var themeInputs = document.querySelectorAll("input[data-theme-choice]");
  var languageInputs = document.querySelectorAll("input[data-language-choice]");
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
  languageInputs.forEach(function (input) {
    input.addEventListener("change", function () {
      if (!input.checked) return;
      if (input.value === "auto") {
        document.cookie = LANGUAGE_COOKIE + "=; path=/; max-age=0; SameSite=Lax";
      } else {
        document.cookie =
          LANGUAGE_COOKIE + "=" + encodeURIComponent(input.value) +
          "; path=/; max-age=31536000; SameSite=Lax";
      }
      window.location.reload();
    });
  });

  // ------------------------------------------------------------ slug preview
  var slugInput = document.getElementById("slug");
  var slugPreview = document.getElementById("slug-preview");
  if (slugInput && slugPreview) {
    var updateSlugPreview = function () {
      var prefix = slugPreview.getAttribute("data-prefix") || "";
      var value = slugInput.value.trim() || "…";
      slugPreview.textContent = prefix + "/stream/" + value + ".mp3";
    };
    slugInput.addEventListener("input", updateSlugPreview);
    updateSlugPreview();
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

  // ------------------------------------------------------------ podcast search
  var searchButton = document.getElementById("search-podcasts");
  var searchInput = document.getElementById("podcast_search");
  var searchStatus = document.getElementById("podcast-search-status");
  var searchResults = document.getElementById("podcast-search-results");
  if (searchButton && searchInput && searchStatus && searchResults) {
    var setSearchStatus = function (message, tone) {
      if (!message) {
        searchStatus.hidden = true;
        searchStatus.textContent = "";
        return;
      }
      searchStatus.hidden = false;
      searchStatus.textContent = message;
      searchStatus.setAttribute("data-tone", tone);
    };
    var clearSearchResults = function () {
      searchResults.innerHTML = "";
      searchResults.hidden = true;
    };
    var selectPodcast = function (result) {
      if (feedUrlInput) feedUrlInput.value = result.feed_url || "";
      var titleInput = document.getElementById("title");
      if (titleInput) titleInput.value = result.title || "";
      if (feedTestResult) feedTestResult.hidden = true;
      clearSearchResults();
      setSearchStatus(tr("Selected."), "ok");
    };
    var renderSearchResults = function (results) {
      searchResults.innerHTML = "";
      results.forEach(function (result) {
        var item = document.createElement("li");
        var button = document.createElement("button");
        button.type = "button";
        button.className = "search-result";
        var title = document.createElement("span");
        title.className = "search-result-title";
        title.textContent = result.title || "";
        button.appendChild(title);
        var metaParts = [];
        if (result.author) metaParts.push(result.author);
        if (result.episode_count) {
          metaParts.push(tr("{n} episodes", { n: result.episode_count }));
        }
        if (result.genre) metaParts.push(result.genre);
        if (metaParts.length) {
          var meta = document.createElement("span");
          meta.className = "search-result-meta";
          meta.textContent = metaParts.join(" · ");
          button.appendChild(meta);
        }
        if (result.feed_url) {
          var feed = document.createElement("span");
          feed.className = "search-result-url";
          feed.textContent = result.feed_url;
          button.appendChild(feed);
        }
        button.addEventListener("click", function () {
          selectPodcast(result);
        });
        item.appendChild(button);
        searchResults.appendChild(item);
      });
      searchResults.hidden = false;
    };
    var runSearch = function () {
      var query = searchInput.value.trim();
      if (query.length < 2) {
        setSearchStatus(tr("Enter at least 2 characters to search."), "error");
        return;
      }
      var form = searchButton.closest("form");
      var csrfInput = form ? form.querySelector('input[name="_csrf"]') : null;
      var body = new URLSearchParams();
      body.set("query", query);
      if (csrfInput) body.set("_csrf", csrfInput.value);
      clearSearchResults();
      setSearchStatus(tr("Searching…"), "warn");
      searchButton.disabled = true;
      var endpoint = searchButton.getAttribute("data-search-url") || "/admin/stations/search";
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
          if (result.ok && result.data && Array.isArray(result.data.results)) {
            if (!result.data.results.length) {
              setSearchStatus(tr("No podcasts found."), "warn");
              return;
            }
            setSearchStatus("", "ok");
            renderSearchResults(result.data.results);
          } else {
            setSearchStatus(
              (result.data && result.data.message) || tr("Search failed. Try again."),
              "error"
            );
          }
        })
        .catch(function () {
          setSearchStatus(tr("Search failed. Try again."), "error");
        })
        .finally(function () {
          searchButton.disabled = false;
        });
    };
    searchButton.addEventListener("click", runSearch);
    searchInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter") {
        event.preventDefault();
        runSearch();
      }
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
