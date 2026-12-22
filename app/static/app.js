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

  // ------------------------------------------------------------ installable web app
  // The service worker keeps the static files of this version and the offline page
  // (ADR 0028). Browsers allow it only in a secure context: HTTPS with a trusted
  // certificate, or localhost. Else remove an older worker and its cache.
  var appRoot = document.body ? document.body.getAttribute("data-root") || "" : "";
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", function () {
      if (window.isSecureContext) {
        navigator.serviceWorker
          .register(appRoot + "/sw.js")
          .catch(function () {
            /* not allowed */
          });
      } else {
        navigator.serviceWorker
          .getRegistrations()
          .then(function (list) {
            list.forEach(function (registration) {
              registration.unregister();
            });
          })
          .catch(function () {
            /* nothing to remove */
          });
        if (window.caches) {
          window.caches
            .keys()
            .then(function (keys) {
              keys.forEach(function (key) {
                if (key.indexOf("podcast-radio-") === 0) window.caches.delete(key);
              });
            })
            .catch(function () {
              /* nothing to remove */
            });
        }
      }
    });
  }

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
  var runFeedTest = null;
  if (testButton && feedUrlInput && feedTestResult) {
    runFeedTest = function () {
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
            var titleField = document.getElementById("title");
            if (result.ok && result.data.title && titleField && !titleField.value.trim()) {
              titleField.value = result.data.title;
              titleField.dispatchEvent(new Event("input"));
            }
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
    };
    testButton.addEventListener("click", runFeedTest);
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
      // Check the feed at once; the operator does not have to start the test.
      if (runFeedTest && result.feed_url) runFeedTest();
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

  // ------------------------------------------------------------ auto-submit switches
  // Switches with data-auto-submit save their form immediately (station on/off).
  document.querySelectorAll("input[data-auto-submit]").forEach(function (input) {
    input.addEventListener("change", function () {
      var form = input.closest("form");
      if (!form) return;
      if (typeof form.requestSubmit === "function") form.requestSubmit();
      else form.submit();
    });
  });

  // ------------------------------------------------------------ busy buttons
  // A submit button with data-busy-text shows that the server works (e.g. feed refresh).
  document.addEventListener("submit", function (event) {
    var button = event.submitter;
    if (!button || !button.hasAttribute("data-busy-text")) return;
    var text = button.getAttribute("data-busy-text");
    window.setTimeout(function () {
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      button.textContent = text;
    }, 0);
  });

  // ------------------------------------------------------------ progress bars
  // Live progress for a running download; shared by the station list and detail page.
  var applyProgress = function (box, info) {
    if (!box) return;
    box.hidden = !info;
    var text = box.querySelector("[data-progress-text]");
    var bar = box.querySelector("[data-progress-bar]");
    if (!info) {
      if (text) text.textContent = "";
      return;
    }
    var description = info.description || "";
    if (text) text.textContent = description;
    if (bar) {
      bar.setAttribute("aria-label", description);
      if (info.percent === null || info.percent === undefined) {
        bar.removeAttribute("value");
      } else {
        bar.setAttribute("value", String(info.percent));
      }
    }
  };
  var ensureEpisodeProgress = function (row) {
    var box = row.querySelector("[data-episode-progress]");
    if (box) return box;
    var cell = row.querySelector("td");
    if (!cell) return null;
    box = document.createElement("div");
    box.className = "episode-progress";
    box.setAttribute("data-episode-progress", "");
    var bar = document.createElement("progress");
    bar.setAttribute("max", "100");
    bar.setAttribute("data-progress-bar", "");
    var text = document.createElement("span");
    text.className = "download-progress-text muted";
    text.setAttribute("data-progress-text", "");
    box.appendChild(bar);
    box.appendChild(text);
    cell.appendChild(box);
    return box;
  };

  // ------------------------------------------------------------ station status
  // Refresh the station page automatically; reload when the episode counts or the last
  // refresh change, unless the operator is editing the form.
  var counts = document.getElementById("episode-counts");
  if (counts && window.fetch) {
    var formDirty = false;
    document.querySelectorAll("form").forEach(function (form) {
      form.addEventListener("input", function () {
        formDirty = true;
      });
    });
    var KEYS = ["ready", "pending", "downloading", "failed", "total", "refreshed"];
    var known = KEYS.map(function (key) {
      return counts.getAttribute("data-" + key) || "";
    }).join("/");
    var progress = document.getElementById("download-progress");
    var episodeProgress = function (info) {
      document.querySelectorAll("[data-episode-progress]").forEach(function (box) {
        applyProgress(box, null);
      });
      if (!info || info.episode_id === null || info.episode_id === undefined) return;
      var rows = document.querySelectorAll("[data-episode-id]");
      for (var i = 0; i < rows.length; i++) {
        if (rows[i].getAttribute("data-episode-id") === String(info.episode_id)) {
          applyProgress(ensureEpisodeProgress(rows[i]), info);
          return;
        }
      }
    };
    var poll = function () {
      if (formDirty) return;
      if (document.hidden) {
        window.setTimeout(poll, 10000);
        return;
      }
      fetch(counts.getAttribute("data-status-url"), {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      })
        .then(function (response) {
          return response.ok ? response.json() : null;
        })
        .then(function (data) {
          if (!data || !data.ok) {
            window.setTimeout(poll, 15000);
            return;
          }
          data.refreshed = data.last_refresh_at || "";
          var now = KEYS.map(function (key) {
            return String(data[key] === undefined || data[key] === null ? "" : data[key]);
          }).join("/");
          if (now !== known && !formDirty) {
            window.location.reload();
            return;
          }
          var info = data.progress_info || null;
          applyProgress(progress, info);
          episodeProgress(info);
          // Poll faster while a download runs, so the progress moves.
          if (info || data.downloading > 0) window.setTimeout(poll, 2000);
          else if (data.pending > 0) window.setTimeout(poll, 5000);
          else window.setTimeout(poll, 10000);
        })
        .catch(function () {
          window.setTimeout(poll, 15000);
        });
    };
    window.setTimeout(poll, 2000);
  }

  // ------------------------------------------------------------ station list status
  // The station list refreshes automatically and reloads when a count or switch state
  // changes.
  var stationList = document.getElementById("station-list");
  if (stationList && window.fetch) {
    var listRows = Array.prototype.slice.call(
      stationList.querySelectorAll("[data-station-id]")
    );
    var asText = function (value) {
      return value === undefined || value === null ? "" : String(value);
    };
    var listSnapshot = function (items) {
      return items
        .map(function (item) {
          return [
            asText(item.id),
            asText(item.ready),
            asText(item.pending),
            asText(item.downloading),
            asText(item.failed),
            asText(item.total),
            asText(item.refreshed),
            item.enabled ? "1" : "0",
          ].join(":");
        })
        .sort()
        .join("|");
    };
    var listKnown = listSnapshot(
      listRows.map(function (row) {
        return {
          id: row.getAttribute("data-station-id"),
          ready: row.getAttribute("data-ready"),
          pending: row.getAttribute("data-pending"),
          downloading: row.getAttribute("data-downloading"),
          failed: row.getAttribute("data-failed"),
          total: row.getAttribute("data-total"),
          refreshed: row.getAttribute("data-refreshed"),
          enabled: row.getAttribute("data-enabled") === "1",
        };
      })
    );
    var pollList = function () {
      if (document.hidden) {
        window.setTimeout(pollList, 10000);
        return;
      }
      fetch(stationList.getAttribute("data-status-url"), {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      })
        .then(function (response) {
          return response.ok ? response.json() : null;
        })
        .then(function (data) {
          if (!data || !data.ok || !Array.isArray(data.stations)) {
            window.setTimeout(pollList, 15000);
            return;
          }
          var items = data.stations.map(function (station) {
            return {
              id: station.id,
              ready: station.ready,
              pending: station.pending,
              downloading: station.downloading,
              failed: station.failed,
              total: station.total,
              refreshed: station.last_refresh_at || "",
              enabled: Boolean(station.enabled),
              progress: station.progress || null,
            };
          });
          if (listSnapshot(items) !== listKnown) {
            window.location.reload();
            return;
          }
          items.forEach(function (station) {
            var row = stationList.querySelector(
              '[data-station-id="' + asText(station.id) + '"]'
            );
            if (!row) return;
            applyProgress(
              row.querySelector("[data-station-progress]"),
              station.progress || null
            );
          });
          var anyProgress = items.some(function (station) {
            return Boolean(station.progress);
          });
          window.setTimeout(pollList, anyProgress ? 2000 : 5000);
        })
        .catch(function () {
          window.setTimeout(pollList, 15000);
        });
    };
    window.setTimeout(pollList, 5000);
  }

  // ------------------------------------------------------------ top bar activity
  // Download, stream and load icons and the status dots follow the server every 10 s
  // while the page is visible.
  var activityBox = document.getElementById("activity");
  if (activityBox && window.fetch) {
    var setIndicator = function (element, active, tooltip) {
      if (!element) return;
      element.hidden = !active;
      element.setAttribute("data-tooltip", tooltip || "");
      element.setAttribute("aria-label", tooltip || "");
    };
    var applyActivity = function (data) {
      ["download", "streams", "load"].forEach(function (key) {
        var item = data.activity && data.activity[key];
        var element = activityBox.querySelector('[data-activity="' + key + '"]');
        setIndicator(
          element,
          key === "load" ? true : Boolean(item && item.active),
          item ? item.tooltip : ""
        );
        if (key === "load" && element) {
          element.setAttribute("data-busy", item && item.busy ? "true" : "false");
        }
      });
      var dots = activityBox.querySelector(".status-dots");
      setIndicator(dots, Boolean(data.tooltip), data.tooltip);
      if (dots) {
        var orange = dots.querySelector(".status-dot.orange");
        var red = dots.querySelector(".status-dot.red");
        if (orange) orange.hidden = !data.orange;
        if (red) red.hidden = !data.red;
      }
    };
    var activityTimer = null;
    var pollActivity = function () {
      activityTimer = null;
      if (document.hidden) return;
      fetch(activityBox.getAttribute("data-url"), {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      })
        .then(function (response) {
          var type = response.headers.get("Content-Type") || "";
          return response.ok && type.indexOf("json") !== -1 ? response.json() : null;
        })
        .then(function (data) {
          if (!data) return; // signed out: stop
          applyActivity(data);
          var activity = data.activity || {};
          var downloadActive = Boolean(activity.download && activity.download.active);
          var transcoding = Boolean(activity.load && activity.load.transcoding);
          var streamsActive = Boolean(activity.streams && activity.streams.active);
          activityTimer = window.setTimeout(
            pollActivity,
            downloadActive || transcoding ? 2000 : streamsActive ? 5000 : 10000
          );
        })
        .catch(function () {
          activityTimer = window.setTimeout(pollActivity, 30000);
        });
    };
    activityTimer = window.setTimeout(pollActivity, 10000);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && !activityTimer) pollActivity();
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
  var nowElement = document.getElementById("now-playing");
  var media = "mediaSession" in navigator ? navigator.mediaSession : null;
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
  var lastStation = null;
  var nowTimer = null;
  var switchedAt = 0;

  // The player shows text only for problems; the glow shows buffering and playing.
  function setStatus(key) {
    if (!statusElement) return;
    statusElement.textContent = key ? tr(key) : "";
    statusElement.hidden = !key;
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

  function setPlaybackState(state) {
    if (!media) return;
    try {
      media.playbackState = state;
    } catch (e) {
      /* not supported */
    }
  }

  function artworkList() {
    var items = [
      ["data-artwork-1024", "1024x1024"],
      ["data-artwork-512", "512x512"],
      ["data-artwork-192", "192x192"],
    ];
    var body = document.body;
    var list = [];
    if (!body) return list;
    items.forEach(function (item) {
      var raw = body.getAttribute(item[0]);
      if (!raw) return;
      list.push({
        src: new URL(raw, window.location.href).href,
        sizes: item[1],
        type: "image/png",
      });
    });
    return list;
  }

  function showNowPlaying(station, episode) {
    if (nowElement) {
      nowElement.hidden = !episode;
      nowElement.textContent = episode ? tr("Now: {title}", { title: episode }) : "";
    }
    if (media && window.MediaMetadata) {
      media.metadata = new window.MediaMetadata({
        title: episode || station,
        artist: station,
        album: "Podcast Radio",
        artwork: artworkList(),
      });
    }
  }

  function refreshNowPlaying() {
    if (nowTimer) {
      window.clearTimeout(nowTimer);
      nowTimer = null;
    }
    if (!currentStation || !wantPlay || !window.fetch) return;
    var station = currentStation;
    var title = station.getAttribute("data-title") || "";
    fetch(station.getAttribute("data-now-url"), { headers: { Accept: "application/json" } })
      .then(function (response) {
        return response.ok ? response.json() : null;
      })
      .then(function (data) {
        if (station !== currentStation) return;
        showNowPlaying(title, data && data.episode ? data.episode : "");
      })
      .catch(function () {
        /* keep the last title */
      })
      .finally(function () {
        if (station === currentStation && wantPlay) {
          nowTimer = window.setTimeout(refreshNowPlaying, 60000);
        }
      });
  }

  function stopPlayback() {
    wantPlay = false;
    clearTimers();
    if (nowTimer) {
      window.clearTimeout(nowTimer);
      nowTimer = null;
    }
    switchedAt = Date.now();
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    glowState = null;
    markActive(null);
    currentStation = null;
    if (nowElement) nowElement.hidden = true;
    setStatus("");
    setPlaybackState("paused");
  }

  function startPlayback() {
    if (!currentStation) return;
    try {
      switchedAt = Date.now();
      audio.src = streamUrl();
      audio.load();
      var promise = audio.play();
      if (promise && promise.catch) {
        promise.catch(function (error) {
          if (error && error.name === "NotAllowedError") {
            wantPlay = false;
            glowState = null;
            markActive(null);
            currentStation = null;
            setStatus("The browser blocked the start. Select the station again.");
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
    setStatus("Connection lost. Connecting again…");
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
    lastStation = button;
    markActive(button);
    setStatus("");
    setGlowState("buffering");
    showNowPlaying(button.getAttribute("data-title") || "", "");
    startPlayback();
  }

  stationButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      // Tapping the station that plays stops it.
      if (button === currentStation && wantPlay) {
        stopPlayback();
      } else {
        selectStation(button);
      }
    });
  });

  function firstPlayable() {
    for (var i = 0; i < stationButtons.length; i += 1) {
      if (!stationButtons[i].disabled) return stationButtons[i];
    }
    return null;
  }

  if (media) {
    var resume = function () {
      var target = lastStation || firstPlayable();
      if (target) selectStation(target);
    };
    try {
      media.setActionHandler("play", resume);
      media.setActionHandler("pause", stopPlayback);
      media.setActionHandler("stop", stopPlayback);
    } catch (e) {
      /* action not supported */
    }
  }

  audio.addEventListener("playing", function () {
    reconnectAttempt = 0;
    if (stallTimer) {
      window.clearTimeout(stallTimer);
      stallTimer = null;
    }
    setGlowState("playing");
    setStatus("");
    setPlaybackState("playing");
    refreshNowPlaying();
  });
  // A pause from the lock screen, headphones or the browser ends the live stream; play
  // again joins at the live position.
  audio.addEventListener("pause", function () {
    if (!wantPlay || Date.now() - switchedAt < 1000) return;
    // The stream ended or broke: the "ended"/"error" handlers reconnect.
    if (audio.ended || audio.error) return;
    stopPlayback();
  });
  audio.addEventListener("waiting", function () {
    if (!currentStation || !wantPlay) return;
    setGlowState("buffering");
    armStallTimer();
  });
  audio.addEventListener("stalled", function () {
    if (!currentStation || !wantPlay) return;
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
