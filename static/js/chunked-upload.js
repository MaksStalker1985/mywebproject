/* Загрузка больших файлов по частям с индикатором прогресса, паузой и возобновлением.
 * Подключается к форме с атрибутом data-chunked-upload (адрес API, см. dashboard/uploads.py).
 * Части файла отправляются параллельно (несколько запросов сразу), в любом порядке.
 * Каждое файловое поле, для которого есть скрытое поле data-upload-for="<имя поля>" (основной файл
 * и файлы для Windows / Linux / macOS), отправляется частями; в скрытое поле записывается id готовой
 * загрузки — при сохранении формы сервер прикрепляет файл. Без JavaScript поля работают как обычно. */
(function () {
  "use strict";
  var form = document.querySelector("form[data-chunked-upload]");
  if (!form || !window.XMLHttpRequest || !window.Blob || !Blob.prototype.slice) return;

  var T = {};
  try { T = JSON.parse(document.getElementById("upload-i18n").textContent); } catch (e) {}
  function t(key, fallback) { return T[key] || fallback; }

  var base = form.getAttribute("data-chunked-upload");
  var csrf = (form.querySelector('input[name="csrfmiddlewaretoken"]') || {}).value || "";
  var uploaders = [];

  // Поля для отдельных ОС видны у кроссплатформенного продукта (или если файлы уже загружены)
  var platform = form.querySelector('select[name="platform"]');
  var osInputs = form.querySelectorAll("input[data-os-build]");
  function toggleOsFields() {
    var cross = !platform || platform.value === "cross";
    Array.prototype.forEach.call(osInputs, function (inp) {
      var field = inp.closest(".field");
      var hasFile = !!(field && field.querySelector("a"));
      if (field) field.hidden = !(cross || hasFile);
    });
  }
  if (platform && osInputs.length) { platform.addEventListener("change", toggleOsFields); toggleOsFields(); }

  Array.prototype.forEach.call(form.querySelectorAll("input[data-upload-for]"), function (hidden) {
    var input = form.querySelector('input[type="file"][name="' + hidden.getAttribute("data-upload-for") + '"]');
    if (input) uploaders.push(setup(input, hidden));
  });

  form.addEventListener("submit", function (e) {
    if (uploaders.some(function (u) { return u.busy(); })) {
      e.preventDefault();
      alert(t("wait", "Файл ещё загружается. Дождитесь окончания загрузки и нажмите «Сохранить»."));
    }
  });
  window.addEventListener("beforeunload", function (e) {
    if (uploaders.some(function (u) { return u.active(); })) { e.preventDefault(); e.returnValue = ""; }
  });

  function setup(input, hidden) {
    // --- Интерфейс ---
    var panel = document.createElement("div");
    panel.className = "upload-panel";
    panel.hidden = true;
    panel.innerHTML =
      '<div class="upload-head"><strong class="upload-name"></strong><span class="upload-state muted small"></span></div>' +
      '<div class="upload-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">' +
      '<div class="upload-fill"></div></div>' +
      '<div class="upload-meta small"><span class="upload-numbers"></span><span class="upload-actions">' +
      '<button type="button" class="link-btn neutral upload-pause"></button>' +
      '<button type="button" class="link-btn upload-cancel"></button></span></div>';
    input.insertAdjacentElement("afterend", panel);
    var el = {
      name: panel.querySelector(".upload-name"), state: panel.querySelector(".upload-state"),
      bar: panel.querySelector(".upload-bar"), fill: panel.querySelector(".upload-fill"),
      numbers: panel.querySelector(".upload-numbers"),
      pause: panel.querySelector(".upload-pause"), cancel: panel.querySelector(".upload-cancel")
    };
    el.cancel.textContent = t("cancel", "Отменить");

    // --- Состояние ---
    // Несколько частей уходят одновременно: в одном соединении скорость упирается в задержку сети,
    // а между частями канал простаивает. Сервер принимает части в любом порядке.
    var PARALLEL = 4;
    var file = null, upload = null, status = "idle"; // idle|uploading|paused|retry|done|error
    var done = {}, queue = [], inflight = {}, doneBytes = 0;
    var retryDelay = 1000, retryTimer = null, samples = [];

    function fmtBytes(n) {
      var u = [t("b", "Б"), t("kb", "КБ"), t("mb", "МБ"), t("gb", "ГБ")], i = 0;
      while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
      return (i ? n.toFixed(n < 10 ? 2 : 1) : n) + " " + u[i];
    }
    function fmtTime(s) {
      if (!isFinite(s) || s <= 0) return "";
      if (s < 60) return Math.ceil(s) + " " + t("sec", "с");
      if (s < 3600) return Math.ceil(s / 60) + " " + t("min", "мин");
      return Math.floor(s / 3600) + " " + t("hour", "ч") + " " + Math.ceil((s % 3600) / 60) + " " + t("min", "мин");
    }
    function speed() {
      if (samples.length < 2) return 0;
      var a = samples[0], b = samples[samples.length - 1];
      return b.t > a.t ? (b.bytes - a.bytes) / ((b.t - a.t) / 1000) : 0;
    }
    function sentBytes() {
      var s = doneBytes;
      Object.keys(inflight).forEach(function (k) { s += inflight[k].loaded; });
      return Math.min(s, file ? file.size : 0);
    }
    function render(sent) {
      var total = file ? file.size : 0, pct = total ? Math.min(100, sent / total * 100) : 0;
      el.fill.style.width = pct.toFixed(2) + "%";
      el.bar.setAttribute("aria-valuenow", Math.round(pct));
      panel.dataset.status = status;
      var parts = [fmtBytes(sent) + " / " + fmtBytes(total) + " · " + Math.floor(pct) + "%"];
      if (status === "uploading") {
        var v = speed();
        if (v > 0) {
          parts.push(fmtBytes(v) + "/" + t("sec", "с"));
          var left = fmtTime((total - doneBytes) / v);
          if (left) parts.push(t("left", "осталось") + " " + left);
        }
      }
      el.numbers.textContent = parts.join(" · ");
      el.state.textContent = {
        uploading: t("uploading", "Загрузка…"), paused: t("paused", "Пауза"),
        retry: t("retry", "Нет связи — повтор…"), done: t("done", "Загружено. Нажмите «Сохранить»."),
        error: ""
      }[status] || "";
      el.pause.hidden = status === "done" || status === "error";
      el.pause.textContent = status === "paused" ? t("resume", "Продолжить") : t("pause", "Пауза");
    }
    // Скорость и остаток времени — только по частям, которые сервер подтвердил: браузер считает часть
    // «отправленной», как только она попала в его сетевой буфер, и без этого показывал бы завышенную скорость
    function progress(confirmed) {
      if (confirmed) {
        var now = Date.now();
        samples.push({ t: now, bytes: doneBytes });
        while (samples.length > 2 && now - samples[0].t > 20000) samples.shift();
      }
      render(sentBytes());
    }
    function fail(message) {
      abortAll();
      status = "error";
      el.state.textContent = "";
      panel.dataset.status = status;
      el.numbers.textContent = message;
      el.pause.hidden = true;
    }

    // onProgress — для отправки части: сколько байт этой части уже ушло
    function request(method, url, body, headers, onProgress, onStart) {
      return new Promise(function (resolve, reject) {
        var r = new XMLHttpRequest();
        r.open(method, url);
        r.setRequestHeader("X-CSRFToken", csrf);
        r.setRequestHeader("X-Requested-With", "XMLHttpRequest");
        Object.keys(headers || {}).forEach(function (k) { r.setRequestHeader(k, headers[k]); });
        r.onload = function () {
          var data = {};
          try { data = JSON.parse(r.responseText); } catch (e) {}
          resolve({ status: r.status, data: data });
        };
        r.onerror = r.ontimeout = function () { reject(new Error("network")); };
        r.onabort = function () { reject(new Error("abort")); };
        if (onProgress) r.upload.onprogress = function (e) { onProgress(e.loaded); };
        if (onStart) onStart(r);
        r.send(body || null);
      });
    }

    function storageKey(f) { return "upload:" + base + ":" + f.name + ":" + f.size + ":" + f.lastModified; }
    function remember(f, id) { try { localStorage.setItem(storageKey(f), id); } catch (e) {} }
    function forget(f) { try { localStorage.removeItem(storageKey(f)); } catch (e) {} }
    function remembered(f) { try { return localStorage.getItem(storageKey(f)); } catch (e) { return null; } }

    function partCount() { return Math.ceil(file.size / upload.chunk_size); }
    function partLength(i) { return Math.min(upload.chunk_size, file.size - i * upload.chunk_size); }

    // Состояние с сервера: какие части уже приняты — остальные ставим в очередь
    function sync(data) {
      upload = data;
      done = {}; doneBytes = 0; queue = [];
      (data.parts || []).forEach(function (i) { done[i] = true; doneBytes += partLength(i); });
      for (var i = 0; i < partCount(); i++) if (!done[i]) queue.push(i);
    }

    function begin() {
      // Тот же файл уже начинали загружать (например, до перезагрузки страницы) — продолжаем
      var id = remembered(file);
      var resume = id ? request("GET", base + id + "/").then(function (r) {
        return r.status === 200 && r.data.size === file.size ? r.data : null;
      }) : Promise.resolve(null);
      return resume.then(function (existing) {
        if (existing) return existing;
        return request("POST", base, JSON.stringify({ filename: file.name, size: file.size }),
          { "Content-Type": "application/json" }).then(function (r) {
          if (r.status !== 201) throw { message: r.data.error || t("failed", "Не удалось начать загрузку.") };
          remember(file, r.data.id);
          return r.data;
        });
      });
    }

    function pump() {
      if (status !== "uploading") return;
      if (!queue.length && !Object.keys(inflight).length) {
        if (doneBytes >= file.size) finish();
        else retry(); // части потерялись — уточняем у сервера
        return;
      }
      while (queue.length && Object.keys(inflight).length < PARALLEL) send(queue.shift());
    }

    function send(i) {
      var offset = i * upload.chunk_size, slot = { loaded: 0, xhr: null };
      inflight[i] = slot;
      request("POST", base + upload.id + "/chunk/", file.slice(offset, offset + partLength(i)),
        { "Content-Type": "application/octet-stream", "X-Upload-Offset": String(offset) },
        function (loaded) { slot.loaded = loaded; if (status === "uploading") progress(); },
        function (r) { slot.xhr = r; })
        .then(function (r) {
          if (inflight[i] !== slot) return; // часть отменена (пауза, повтор)
          delete inflight[i];
          if (r.status === 200) {
            if (!done[i]) { done[i] = true; doneBytes += partLength(i); }
            retryDelay = 1000;
            progress(true);
            return pump();
          }
          queue.unshift(i);
          if (r.status >= 500 || r.status === 0 || r.status === 409 ||
              r.status === 400 && typeof r.data.received === "number") return retry();
          if (r.status === 404) return fail(t("lost", "Загрузка не найдена на сервере — выберите файл ещё раз."));
          fail(r.data.error || (t("http", "Ошибка сервера") + " " + r.status));
        }, function (err) {
          if (inflight[i] !== slot) return;
          delete inflight[i];
          queue.unshift(i);
          if (err && err.message === "abort") return;
          retry();
        });
    }

    function abortAll() {
      var slots = inflight;
      inflight = {};
      Object.keys(slots).forEach(function (k) { if (slots[k].xhr) slots[k].xhr.abort(); });
    }

    function retry() {
      if (status !== "uploading" && status !== "retry") return;
      abortAll();
      status = "retry"; render(sentBytes());
      clearTimeout(retryTimer);
      retryTimer = setTimeout(function () {
        // Узнаём у сервера, какие части он реально принял, и продолжаем с остальными
        request("GET", base + upload.id + "/").then(function (r) {
          if (status !== "retry") return;
          if (r.status === 200) { sync(r.data); status = "uploading"; samples = []; progress(true); pump(); }
          else if (r.status === 404) fail(t("lost", "Загрузка не найдена на сервере — выберите файл ещё раз."));
          else retry();
        }, function () { retry(); });
      }, retryDelay);
      retryDelay = Math.min(retryDelay * 2, 30000);
    }

    function finish() {
      status = "done";
      hidden.value = upload.id;
      forget(file);
      render(file.size);
    }

    function start(f) {
      stop();
      // Выбрали другой файл — прежнюю (незавершённую или ещё не сохранённую) загрузку удаляем с сервера
      if (upload && file && storageKey(file) !== storageKey(f)) {
        request("DELETE", base + upload.id + "/").catch(function () {});
        forget(file);
      }
      file = f; upload = null; status = "uploading"; samples = []; retryDelay = 1000;
      done = {}; queue = []; doneBytes = 0;
      hidden.value = "";
      // Сам файл не должен уйти в обычной отправке формы — он загружается частями
      input.value = "";
      panel.hidden = false;
      el.name.textContent = f.name;
      render(0);
      begin().then(function (u) {
        if (status !== "uploading") return;
        sync(u); progress(true); pump();
      }, function (err) {
        if (err && err.message === "network") { fail(t("offline", "Нет связи с сервером.")); return; }
        fail(err && err.message || t("failed", "Не удалось начать загрузку."));
      });
    }

    function stop() {
      clearTimeout(retryTimer);
      abortAll();
    }

    input.addEventListener("change", function () {
      if (input.files && input.files[0]) start(input.files[0]);
    });

    el.pause.addEventListener("click", function () {
      if (!upload) return;
      if (status === "uploading" || status === "retry") {
        status = "paused"; stop(); render(sentBytes());
      } else if (status === "paused") {
        status = "retry"; retryDelay = 0; retry();
      }
    });

    el.cancel.addEventListener("click", function () {
      stop();
      // Удаляем и уже загруженный, но ещё не сохранённый в продукте файл
      if (upload) request("DELETE", base + upload.id + "/").catch(function () {});
      if (file) forget(file);
      status = "idle"; upload = null; file = null; hidden.value = "";
      panel.hidden = true;
    });

    return {
      busy: function () { return status === "uploading" || status === "retry" || status === "paused"; },
      active: function () { return status === "uploading" || status === "retry"; }
    };
  }
})();
