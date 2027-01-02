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
          function () {
            return String(params[name]);
          }
        );
      });
    }
    return text;
  }

  // Safari on iOS ignores the viewport setting: stop the pinch zoom here (see touch-action).
  document.addEventListener("gesturestart", function (event) {
    event.preventDefault();
  });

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

  // ------------------------------------------------------------ passkeys (ADR 0030)
  // The server sends and expects all binary values as base64url. The conversion is done
  // here because older Safari versions lack PublicKeyCredential.parse…FromJSON().
  var passkeyLogin = document.getElementById("passkey-login");
  var passkeyForm = document.getElementById("passkey-form");
  var passkeyMessage = document.getElementById("passkey-message");

  var toBytes = function (value) {
    var raw = window.atob(value.replace(/-/g, "+").replace(/_/g, "/"));
    var bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes;
  };
  var toBase64url = function (buffer) {
    var raw = "";
    new Uint8Array(buffer).forEach(function (byte) {
      raw += String.fromCharCode(byte);
    });
    return window.btoa(raw).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  };
  // Why passkeys do not work on this page, or "".
  var passkeyProblem = function () {
    var host = window.location.hostname;
    if (/^[\d.]+$/.test(host) || host.indexOf(":") !== -1) {
      return tr("Passkeys work only with a domain name, not with an IP address.");
    }
    if (!window.isSecureContext) {
      return tr("Passkeys work only over HTTPS with a valid certificate.");
    }
    if (!window.PublicKeyCredential) return tr("This browser does not support passkeys.");
    return "";
  };
  var showPasskeyMessage = function (text) {
    passkeyMessage.textContent = text;
    passkeyMessage.hidden = !text;
  };
  // Browsers report "cancelled", "timed out" and "no passkey" with the same error on purpose.
  var passkeyErrorText = function (error) {
    if (error && error.fromServer) return error.message;
    var name = error && error.name;
    if (name === "InvalidStateError") {
      return tr("This device already has a passkey for Podcast Radio.");
    }
    if (name === "NotAllowedError" || name === "AbortError") {
      return tr("Cancelled, or there is no matching passkey.");
    }
    return tr("The passkey could not be used. Try again.");
  };
  var passkeyPost = function (form, path, payload) {
    payload._csrf = form.querySelector('input[name="_csrf"]').value;
    return fetch(path, {
      method: "POST",
      body: JSON.stringify(payload),
      credentials: "same-origin",
      headers: { Accept: "application/json", "Content-Type": "application/json" },
    }).then(function (response) {
      // The session has ended: the server sent the sign-in page.
      if (response.redirected) {
        window.location.reload();
        return new Promise(function () {});
      }
      return response.json().then(function (data) {
        if (response.ok) return data;
        var error = new Error(data.error || tr("The passkey could not be used. Try again."));
        error.fromServer = true;
        throw error;
      });
    });
  };
  var passkeyEnvelope = function (credential, response) {
    response.clientDataJSON = toBase64url(credential.response.clientDataJSON);
    return {
      id: credential.id,
      rawId: toBase64url(credential.rawId),
      type: credential.type,
      clientExtensionResults: credential.getClientExtensionResults(),
      response: response,
    };
  };
  var runPasskey = function (button, action) {
    showPasskeyMessage("");
    button.disabled = true;
    action()
      .catch(function (error) {
        showPasskeyMessage(passkeyErrorText(error));
      })
      .finally(function () {
        button.disabled = false;
      });
  };

  if (passkeyLogin && !passkeyProblem()) {
    var loginUrl = passkeyLogin.getAttribute("data-url");
    // Show the button only if a passkey exists for this address; the password always works.
    fetch(loginUrl + "?host=" + encodeURIComponent(window.location.hostname), {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    })
      .then(function (response) {
        return response.json();
      })
      .then(function (data) {
        passkeyLogin.hidden = !data.available;
      })
      .catch(function () {
        /* no button */
      });
    passkeyLogin.addEventListener("click", function () {
      var form = passkeyLogin.closest("form");
      runPasskey(passkeyLogin, function () {
        return passkeyPost(form, loginUrl + "/options", {})
          .then(function (options) {
            options.challenge = toBytes(options.challenge);
            options.allowCredentials = [];
            return navigator.credentials.get({ publicKey: options });
          })
          .then(function (credential) {
            var answer = credential.response;
            return passkeyPost(form, loginUrl, {
              next: form.querySelector('input[name="next"]').value,
              credential: passkeyEnvelope(credential, {
                authenticatorData: toBase64url(answer.authenticatorData),
                signature: toBase64url(answer.signature),
                userHandle: answer.userHandle ? toBase64url(answer.userHandle) : null,
              }),
            });
          })
          .then(function (data) {
            window.location.assign(data.next);
          });
      });
    });
  }

  if (passkeyForm) {
    var problem = passkeyProblem();
    passkeyForm.hidden = Boolean(problem);
    showPasskeyMessage(problem);
    passkeyMessage.classList.toggle("hint", Boolean(problem));
    passkeyMessage.classList.toggle("field-error", !problem);
    passkeyForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var url = passkeyForm.getAttribute("data-url");
      var password = document.getElementById("passkey_password");
      runPasskey(passkeyForm.querySelector('button[type="submit"]'), function () {
        return passkeyPost(passkeyForm, url + "/options", { password: password.value })
          .then(function (options) {
            options.challenge = toBytes(options.challenge);
            options.user.id = toBytes(options.user.id);
            options.excludeCredentials = (options.excludeCredentials || []).map(function (item) {
              item.id = toBytes(item.id);
              return item;
            });
            return navigator.credentials.create({ publicKey: options });
          })
          .then(function (credential) {
            return passkeyPost(passkeyForm, url, {
              name: document.getElementById("passkey_name").value,
              credential: passkeyEnvelope(credential, {
                attestationObject: toBase64url(credential.response.attestationObject),
              }),
            });
          })
          .then(function () {
            // The page shows the new passkey and the message of the server.
            window.location.reload();
          });
      });
    });
  }

  // ------------------------------------------------------------ save button
  // Each page has one save button (data-save). It works only with changes, and its row then
  // stays at the bottom of the window. "unsaved": the form came back with an error, so its
  // values are not saved yet. "new": a new item, which can always be saved.
  var unsaved = false;
  var sending = false;
  var formState = function (form) {
    var parts = [];
    new FormData(form).forEach(function (value, key) {
      parts.push(key + "=" + value);
    });
    return parts.join("&");
  };
  document.querySelectorAll("button[data-save]").forEach(function (button) {
    var form = button.form;
    var row = button.closest(".form-actions");
    if (!form || !row || !window.FormData) return;
    var mode = button.getAttribute("data-save");
    var saved = mode === "unsaved" ? null : formState(form);
    var check = function () {
      unsaved = formState(form) !== saved;
      button.disabled = !unsaved && mode !== "new";
      row.classList.toggle("save-dock", unsaved);
    };
    check();
    // On the document: the fields can be outside of the form element, and a search result
    // fills fields by a click.
    ["input", "change", "click"].forEach(function (name) {
      document.addEventListener(name, function () {
        window.setTimeout(function () {
          if (!button.hasAttribute("aria-busy")) check();
        }, 0);
      });
    });
    form.addEventListener("submit", function () {
      sending = true;
    });
    // Back in the browser history: the fields can hold other values than the page had.
    window.addEventListener("pageshow", function () {
      sending = false;
      check();
    });
    window.addEventListener("beforeunload", function (event) {
      if (!unsaved || sending) return;
      event.preventDefault();
      event.returnValue = "";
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

  // ------------------------------------------------------------ upload of own files
  // Files go to the server one after the other in parts of 1 MB (ADR 0032): this works
  // behind reverse proxies with a small body limit and continues after a short dropout.
  var uploadForm = document.getElementById("upload-form");
  if (uploadForm && window.fetch) {
    var PART_BYTES = 1024 * 1024;
    var UPLOAD_TRIES = 5;
    var uploadProgress = document.getElementById("upload-progress");
    var uploadErrors = document.getElementById("upload-errors");
    var uploading = false;
    window.addEventListener("beforeunload", function (event) {
      if (!uploading) return;
      event.preventDefault();
      event.returnValue = "";
    });
    var newUploadId = function () {
      // crypto.randomUUID() needs HTTPS; this works over plain HTTP too.
      var bytes = window.crypto.getRandomValues(new Uint8Array(16));
      return Array.prototype.map
        .call(bytes, function (byte) {
          return ("0" + byte.toString(16)).slice(-2);
        })
        .join("");
    };
    var uploadFile = function (file, onProgress) {
      var id = newUploadId();
      var csrf = uploadForm.querySelector('input[name="_csrf"]').value;
      var failures = 0;
      var fail = function (message) {
        var error = new Error(message);
        error.final = true;
        throw error;
      };
      var sendFrom = function (offset) {
        onProgress(offset);
        var query = new URLSearchParams();
        query.set("upload", id);
        query.set("name", file.name);
        query.set("offset", String(offset));
        query.set("total", String(file.size));
        return fetch(uploadForm.getAttribute("data-url") + "?" + query.toString(), {
          method: "POST",
          body: file.slice(offset, offset + PART_BYTES),
          credentials: "same-origin",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/octet-stream",
            "X-CSRF-Token": csrf,
          },
        })
          .then(function (response) {
            // The session has ended: the server sent the sign-in page.
            if (response.redirected) fail(tr("Your session has ended. Sign in again."));
            if (response.status >= 500 && response.status !== 507) throw new Error("server");
            return response.json().catch(function () {
              fail(tr("The upload failed."));
            });
          })
          .then(
            function (data) {
              if (data.ok && data.complete) {
                onProgress(file.size);
                return null;
              }
              if (data.ok) {
                failures = 0;
                return sendFrom(data.received);
              }
              if (typeof data.received === "number" && failures < UPLOAD_TRIES) {
                failures += 1;
                return sendFrom(data.received);
              }
              return fail(data.message || tr("The upload failed."));
            },
            function (error) {
              failures += 1;
              if (error.final) throw error;
              if (failures >= UPLOAD_TRIES) fail(tr("The upload failed."));
              return new Promise(function (resolve) {
                window.setTimeout(resolve, 1000 * failures);
              }).then(function () {
                return sendFrom(offset);
              });
            }
          );
      };
      if (!file.size) return Promise.reject(new Error(tr("The file is empty.")));
      return sendFrom(0);
    };
    uploadForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var input = document.getElementById("upload_files");
      var button = uploadForm.querySelector('button[type="submit"]');
      var files = Array.prototype.slice.call(input.files || []);
      if (!files.length || uploading) return;
      var failed = 0;
      uploading = true;
      button.disabled = true;
      input.disabled = true;
      uploadErrors.textContent = "";
      uploadErrors.hidden = true;
      var next = function (index) {
        if (index >= files.length) return Promise.resolve();
        var file = files[index];
        return uploadFile(file, function (sent) {
          var percent = file.size ? Math.floor((sent * 100) / file.size) : 0;
          applyProgress(uploadProgress, {
            percent: percent,
            description: tr("Uploading file {n} of {total}: {name} ({percent} %)", {
              n: index + 1,
              total: files.length,
              percent: percent,
              name: file.name,
            }),
          });
        })
          .catch(function (error) {
            failed += 1;
            var item = document.createElement("li");
            item.textContent = file.name + ": " + error.message;
            uploadErrors.appendChild(item);
            uploadErrors.hidden = false;
          })
          .then(function () {
            return next(index + 1);
          });
      };
      next(0).then(function () {
        uploading = false;
        // The page shows the new episodes and follows the conversion.
        if (!failed) {
          window.location.reload();
          return;
        }
        applyProgress(uploadProgress, null);
        button.disabled = false;
        input.disabled = false;
        input.value = "";
      });
    });
  }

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
    var KEYS = ["ready", "pending", "downloading", "failed", "total", "deleted", "refreshed"];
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
    var setupBox = document.getElementById("station-setup");
    var applySetup = function (setup) {
      if (!setupBox) return;
      setupBox.hidden = !setup;
      if (!setup) return;
      setup.steps.forEach(function (step) {
        var item = setupBox.querySelector('[data-step="' + step.key + '"]');
        if (!item) return;
        item.setAttribute("data-state", step.state);
        item.querySelector("[data-step-state]").textContent = step.state_label;
        item.querySelector("[data-step-detail]").textContent = step.detail;
      });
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
          applySetup(data.setup || null);
          // Poll faster while a download or the setup runs, so the progress moves.
          if (info || data.setup || data.downloading > 0) window.setTimeout(poll, 2000);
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
            asText(item.deleted),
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
          deleted: row.getAttribute("data-deleted"),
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
              deleted: station.deleted,
              refreshed: station.last_refresh_at || "",
              enabled: Boolean(station.enabled),
              progress: station.progress || null,
              setup: station.setup || "",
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
            var setupLine = row.querySelector("[data-station-setup]");
            if (setupLine) {
              setupLine.textContent = station.setup;
              setupLine.hidden = !station.setup;
            }
          });
          var anyProgress = items.some(function (station) {
            return Boolean(station.progress || station.setup);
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
  var reducedMotion =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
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
      if (!active) setTicker(item, "");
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

  // Ticker in the tile of the current station: the title runs from right to left without a gap.
  function setTicker(button, text) {
    var box = button && button.querySelector("[data-now]");
    if (!box || box.getAttribute("data-now") === text) return;
    box.setAttribute("data-now", text);
    box.hidden = !text;
    var track = box.firstElementChild;
    if (track.getAnimations) {
      track.getAnimations().forEach(function (animation) {
        animation.cancel();
      });
    }
    track.textContent = "";
    if (!text) return;
    var add = function (copy) {
      var item = document.createElement("span");
      item.className = "station-now-item";
      item.textContent = text;
      if (copy) item.setAttribute("aria-hidden", "true");
      track.appendChild(item);
      return item;
    };
    var first = add(false);
    if (reducedMotion || !track.animate) {
      box.classList.add("is-static");
      return;
    }
    // A short title takes the whole tile, so the next copy enters when the first one leaves.
    var tile = box.clientWidth;
    var width = Math.max(tile, first.getBoundingClientRect().width);
    if (!width) return;
    first.style.minWidth = width + "px";
    add(true);
    track.animate(
      [{ transform: "translateX(0)" }, { transform: "translateX(-" + width + "px)" }],
      { duration: (width / 35) * 1000, iterations: Infinity }
    );
  }

  function showNowPlaying(station, episode) {
    setTicker(currentStation, episode);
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
          } else if (error && error.name === "AbortError") {
            /* A newer start or a stop replaced this one: no connection problem. */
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
    // Also a planned reconnect: the stream recovered by itself.
    clearTimers();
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
