/* Прогресс отправки формы с картинками в Панели (скриншоты, обложка, логотип…).
 * Если в форме выбраны файлы, форма уходит фоновым запросом: видно, сколько уже передано, скорость
 * и остаток времени, а после передачи — что сервер обрабатывает картинки. Ответ сервера (страница
 * после сохранения или форма с ошибками) показывается так же, как при обычной отправке.
 * Большие файлы продуктов грузятся по частям отдельно (chunked-upload.js) и здесь не считаются.
 * Без JavaScript или XHR форма отправляется как обычно. */
(function () {
  "use strict";
  var i18n = document.getElementById("form-progress-i18n");
  if (!i18n || !window.FormData || !window.XMLHttpRequest) return;
  function t(key) { return i18n.getAttribute("data-" + key) || ""; }

  Array.prototype.forEach.call(document.querySelectorAll('form[enctype="multipart/form-data"]'), function (form) {
    var sending = false;

    form.addEventListener("submit", function (e) {
      if (e.defaultPrevented) return; // например, большой файл ещё загружается частями
      if (sending) { e.preventDefault(); return; }
      var files = [];
      Array.prototype.forEach.call(form.querySelectorAll('input[type="file"]'), function (inp) {
        Array.prototype.forEach.call(inp.files || [], function (f) { files.push(f); });
      });
      if (!files.length) return; // без файлов — обычная отправка
      e.preventDefault();
      send(form, files, e.submitter);
    });

    function send(form, files, submitter) {
      sending = true;
      var data = new FormData(form);
      if (submitter && submitter.name) data.append(submitter.name, submitter.value);
      var total = files.reduce(function (s, f) { return s + f.size; }, 0);

      var panel = document.createElement("div");
      panel.className = "upload-panel form-progress";
      panel.dataset.status = "uploading";
      panel.setAttribute("role", "status");
      panel.innerHTML =
        '<div class="upload-head"><strong class="upload-name"></strong><span class="upload-state muted small"></span></div>' +
        '<div class="upload-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">' +
        '<div class="upload-fill"></div></div>' +
        '<div class="upload-meta small"><span class="upload-numbers"></span>' +
        '<span class="upload-actions"><button type="button" class="link-btn upload-cancel"></button></span></div>';
      var actions = form.querySelector(".form-actions") || form.lastElementChild;
      actions.insertAdjacentElement("beforebegin", panel);
      var el = {
        name: panel.querySelector(".upload-name"), state: panel.querySelector(".upload-state"),
        bar: panel.querySelector(".upload-bar"), fill: panel.querySelector(".upload-fill"),
        numbers: panel.querySelector(".upload-numbers"), cancel: panel.querySelector(".upload-cancel")
      };
      el.name.textContent = files.length === 1 ? files[0].name : t("files").replace("%(n)s", files.length);
      el.state.textContent = t("uploading");
      el.cancel.textContent = t("cancel");
      var buttons = form.querySelectorAll("button, input[type=submit]");
      Array.prototype.forEach.call(buttons, function (b) { b.disabled = true; });
      el.cancel.disabled = false;
      panel.scrollIntoView({ block: "nearest", behavior: "smooth" });

      var started = Date.now();
      var xhr = new XMLHttpRequest();
      xhr.open(form.method || "POST", form.action || location.href);
      xhr.setRequestHeader("X-Form-Progress", "1");

      xhr.upload.onprogress = function (e) {
        var sent = e.lengthComputable ? e.loaded : 0, all = e.lengthComputable ? e.total : total;
        var pct = all ? Math.min(100, sent / all * 100) : 0;
        el.fill.style.width = pct.toFixed(1) + "%";
        el.bar.setAttribute("aria-valuenow", Math.round(pct));
        var parts = [fmtBytes(sent) + " / " + fmtBytes(all) + " · " + Math.floor(pct) + "%"];
        var secs = (Date.now() - started) / 1000, speed = secs > 0.5 ? sent / secs : 0;
        if (speed > 0 && sent < all) {
          parts.push(fmtBytes(speed) + "/" + t("sec"));
          var left = fmtTime((all - sent) / speed);
          if (left) parts.push(t("left") + " " + left);
        }
        el.numbers.textContent = parts.join(" · ");
      };
      xhr.upload.onload = function () {
        // Всё передано — сервер уменьшает картинки и делает WebP, это занимает ещё несколько секунд
        el.fill.style.width = "100%";
        el.bar.setAttribute("aria-valuenow", 100);
        panel.dataset.status = "done";
        el.state.textContent = t("processing");
        el.cancel.hidden = true;
      };
      xhr.onload = function () {
        if (xhr.status >= 500 || !/text\/html/.test(xhr.getResponseHeader("Content-Type") || "")) {
          return fail(t("error") + " " + xhr.status);
        }
        // Показываем ответ как обычную страницу: после сохранения — список с сообщением, при ошибке — форму
        if (xhr.responseURL && xhr.responseURL !== location.href) history.replaceState(null, "", xhr.responseURL);
        document.open();
        document.write(xhr.responseText);
        document.close();
      };
      xhr.onerror = function () { fail(t("offline")); };
      xhr.onabort = function () { reset(); panel.remove(); };
      el.cancel.addEventListener("click", function () { xhr.abort(); });
      xhr.send(data);

      function reset() {
        sending = false;
        Array.prototype.forEach.call(buttons, function (b) { b.disabled = false; });
      }
      function fail(message) {
        reset();
        panel.dataset.status = "error";
        el.state.textContent = "";
        el.numbers.textContent = message;
        el.cancel.hidden = true;
      }
    }
  });

  function fmtBytes(n) {
    var u = [t("b"), t("kb"), t("mb"), t("gb")], i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(n < 10 ? 2 : 1) : Math.round(n)) + " " + u[i];
  }
  function fmtTime(s) {
    if (!isFinite(s) || s <= 0) return "";
    if (s < 60) return Math.ceil(s) + " " + t("sec");
    return Math.ceil(s / 60) + " " + t("min");
  }
})();
