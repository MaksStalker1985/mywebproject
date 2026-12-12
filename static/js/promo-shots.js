/* Панель → Продукт → Рекламные кадры.
 * Рисует в canvas рекламную картинку: фон в фирменных цветах, заголовок, преимущества и настоящий
 * скриншот в рамке окна. Сразу в нескольких размерах; каждую можно скачать PNG или добавить в галерею. */
(function () {
  var P = window.PROMO, form = document.getElementById("promo-controls"), box = document.getElementById("promo-previews");
  if (!P || !form || !box) return;

  var FONT = '"Inter", "Segoe UI Variable Display", "Segoe UI", system-ui, -apple-system, Roboto, sans-serif';
  var THEMES = {
    ocean:    {bg: ["#061532", "#0b4f8a"], accent: "#38d9f0", text: "#ffffff", muted: "rgba(255,255,255,.74)", dark: true},
    violet:   {bg: ["#150a33", "#5b2a9e"], accent: "#c49bff", text: "#ffffff", muted: "rgba(255,255,255,.74)", dark: true},
    emerald:  {bg: ["#04231e", "#0f6e58"], accent: "#4be3a1", text: "#ffffff", muted: "rgba(255,255,255,.74)", dark: true},
    sunset:   {bg: ["#26091c", "#a8423a"], accent: "#ffb347", text: "#ffffff", muted: "rgba(255,255,255,.78)", dark: true},
    graphite: {bg: ["#0b0d12", "#272c38"], accent: "#6c8cff", text: "#ffffff", muted: "rgba(255,255,255,.7)", dark: true},
    light:    {bg: ["#f4f7fb", "#d3e2f5"], accent: "#1d6fe0", text: "#0b1424", muted: "#46546d", dark: false}
  };

  // --- Значения по умолчанию из продукта
  var defaults = JSON.parse(document.getElementById("promo-defaults").textContent);
  form.elements.title.value = defaults.title || "";
  form.elements.headline.value = defaults.headline || "";
  form.elements.subheadline.value = defaults.subheadline || "";
  form.elements.features.value = (defaults.features || []).join("\n");
  form.elements.badge.value = defaults.badge || "";

  // --- Картинки: скриншот и логотипы
  var cache = {};
  function load(src) {
    if (!cache[src]) {
      cache[src] = new Promise(function (resolve) {
        var img = new Image();
        img.onload = function () { resolve(img); };
        img.onerror = function () { resolve(null); };
        img.src = src;
      });
    }
    return cache[src];
  }
  var uploadUrl = "";
  document.getElementById("promo-file").addEventListener("change", function () {
    var f = this.files && this.files[0];
    if (!f) return;
    if (uploadUrl) URL.revokeObjectURL(uploadUrl);
    uploadUrl = URL.createObjectURL(f);
    form.querySelector('input[name="source"][value="upload"]').checked = true;
    schedule();
  });
  function sourceUrl() {
    var r = form.querySelector('input[name="source"]:checked');
    if (!r) return "";
    return r.value === "upload" ? uploadUrl : r.value;
  }

  // --- Превью: по одному canvas на размер
  var cards = P.sizes.map(function (size) {
    var fig = document.createElement("figure");
    fig.className = "card promo-preview";
    var canvas = document.createElement("canvas");
    canvas.width = size.w; canvas.height = size.h;
    var cap = document.createElement("figcaption");
    var info = document.createElement("span");
    info.innerHTML = "<strong>" + size.w + "×" + size.h + "</strong> <span class=\"muted small\"></span>";
    info.querySelector("span").textContent = size.label;
    var actions = document.createElement("span");
    actions.className = "promo-actions";
    var dl = button(P.t.download, "btn btn-sm"), gal = button(P.t.gallery, "btn btn-sm btn-ghost");
    var status = document.createElement("small");
    status.className = "muted promo-status";
    actions.append(dl, gal);
    cap.append(info, actions, status);
    fig.append(canvas, cap);
    box.append(fig);
    dl.addEventListener("click", function () { download(canvas, size); });
    gal.addEventListener("click", function () { toGallery(canvas, gal, status); });
    return {canvas: canvas, size: size};
  });
  function button(text, cls) {
    var b = document.createElement("button");
    b.type = "button"; b.className = cls; b.textContent = text;
    return b;
  }

  function download(canvas, size) {
    canvas.toBlob(function (blob) {
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = (defaults.slug || "promo") + "-" + size.w + "x" + size.h + ".png";
      document.body.append(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
    }, "image/png");
  }

  function toGallery(canvas, btn, status) {
    btn.disabled = true; status.textContent = P.t.saving;
    canvas.toBlob(function (blob) {
      var data = new FormData();
      data.append("image", blob, "promo.png");
      data.append("caption", form.elements.headline.value.trim());
      fetch(P.saveUrl, {method: "POST", body: data, headers: {"X-CSRFToken": P.csrf}, credentials: "same-origin"})
        .then(function (r) { return r.json(); })
        .then(function (d) { status.textContent = d.ok ? d.message : (d.error || P.t.failed); })
        ["catch"](function () { status.textContent = P.t.failed; })
        .then(function () { btn.disabled = false; });
    }, "image/png");
  }

  // --- Рисование
  function font(weight, px) { return weight + " " + Math.round(px) + "px " + FONT; }

  function wrap(ctx, text, maxW) {
    var lines = [];
    String(text || "").split("\n").forEach(function (para) {
      var words = para.split(/\s+/).filter(Boolean), line = "";
      words.forEach(function (w) {
        var test = line ? line + " " + w : w;
        if (line && ctx.measureText(test).width > maxW) { lines.push(line); line = w; } else { line = test; }
      });
      if (line) lines.push(line);
    });
    return lines;
  }

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function background(ctx, W, H, th) {
    var g = ctx.createLinearGradient(0, 0, W, H);
    g.addColorStop(0, th.bg[0]); g.addColorStop(1, th.bg[1]);
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    [[W * 0.85, H * 0.1, Math.max(W, H) * 0.55, 0.28], [W * 0.05, H * 0.95, Math.max(W, H) * 0.5, 0.18]].forEach(function (c) {
      var r = ctx.createRadialGradient(c[0], c[1], 0, c[0], c[1], c[2]);
      r.addColorStop(0, hexA(th.accent, c[3])); r.addColorStop(1, hexA(th.accent, 0));
      ctx.fillStyle = r; ctx.fillRect(0, 0, W, H);
    });
    // Точечная сетка
    var step = Math.round(Math.min(W, H) / 27);
    ctx.fillStyle = th.dark ? "rgba(255,255,255,.05)" : "rgba(11,20,36,.05)";
    for (var y = step / 2; y < H; y += step) for (var x = step / 2; x < W; x += step) ctx.fillRect(x, y, 2, 2);
  }

  function hexA(hex, a) {
    var n = parseInt(hex.slice(1), 16);
    return "rgba(" + (n >> 16) + "," + (n >> 8 & 255) + "," + (n & 255) + "," + a + ")";
  }

  // Текстовый блок: возвращает высоту; draw=false — только измерить
  function textBlock(ctx, o, x, y, maxW, u, align, th, draw, parts) {
    var cy = y, ax = align === "center" ? x + maxW / 2 : x;
    ctx.textAlign = align; ctx.textBaseline = "top";
    if (parts.title && o.title) {
      ctx.font = font(700, 30 * u);
      if (draw) { ctx.fillStyle = th.accent; ctx.fillText(o.title.toUpperCase(), ax, cy); }
      cy += 30 * u * 1.7;
    }
    if (o.headline) {
      var size = 78 * u, lines;
      do { ctx.font = font(800, size); lines = wrap(ctx, o.headline, maxW); size *= 0.93; } while (lines.length > 3 && size > 30 * u);
      size /= 0.93;
      lines.forEach(function (l) { if (draw) { ctx.fillStyle = th.text; ctx.fillText(l, ax, cy); } cy += size * 1.1; });
      cy += 18 * u;
    }
    if (parts.sub && o.subheadline) {
      ctx.font = font(400, 34 * u);
      wrap(ctx, o.subheadline, maxW).slice(0, 3).forEach(function (l) {
        if (draw) { ctx.fillStyle = th.muted; ctx.fillText(l, ax, cy); }
        cy += 34 * u * 1.35;
      });
      cy += 18 * u;
    }
    if (parts.features && o.features.length) {
      ctx.font = font(600, 31 * u);
      var d = 30 * u;
      // По центру — одним блоком: галочки в один столбик, текст выровнен по левому краю
      var blockW = Math.min(maxW, Math.max.apply(null, o.features.map(function (f) {
        return ctx.measureText(f).width;
      })) + d + 14 * u);
      var fx = align === "center" ? x + (maxW - blockW) / 2 : x;
      o.features.forEach(function (f) {
        var text = f;
        if (draw) {
          ctx.fillStyle = hexA(th.accent, 0.18); ctx.beginPath(); ctx.arc(fx + d / 2, cy + 31 * u * 0.55, d / 2, 0, Math.PI * 2); ctx.fill();
          ctx.strokeStyle = th.accent; ctx.lineWidth = 3 * u; ctx.lineCap = "round"; ctx.lineJoin = "round";
          ctx.beginPath(); ctx.moveTo(fx + d * 0.3, cy + 31 * u * 0.56); ctx.lineTo(fx + d * 0.45, cy + 31 * u * 0.72);
          ctx.lineTo(fx + d * 0.72, cy + 31 * u * 0.38); ctx.stroke();
          ctx.textAlign = "left"; ctx.fillStyle = th.text; ctx.fillText(text, fx + d + 14 * u, cy);
          ctx.textAlign = align;
        }
        cy += 31 * u * 1.6;
      });
    }
    return cy - y;
  }

  function frame(ctx, img, x, y, w, h, bar, u, o, th) {
    var r = 16 * u;
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,.45)"; ctx.shadowBlur = 70 * u; ctx.shadowOffsetY = 28 * u;
    roundRect(ctx, x, y, w, h, r);
    ctx.fillStyle = th.dark ? "#141824" : "#ffffff"; ctx.fill();
    ctx.restore();
    ctx.save();
    roundRect(ctx, x, y, w, h, r); ctx.clip();
    if (bar) {
      ctx.fillStyle = th.dark ? "#1b2030" : "#e9eef5"; ctx.fillRect(x, y, w, bar);
      ["#ff5f57", "#febc2e", "#28c840"].forEach(function (c, i) {
        ctx.fillStyle = c; ctx.beginPath(); ctx.arc(x + bar * 0.6 + i * bar * 0.5, y + bar / 2, bar * 0.14, 0, Math.PI * 2); ctx.fill();
      });
      ctx.fillStyle = th.dark ? "rgba(255,255,255,.55)" : "rgba(11,20,36,.55)";
      ctx.font = font(600, bar * 0.4); ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.fillText(o.title || "", x + w / 2, y + bar / 2 + 1);
    }
    ctx.drawImage(img, x, y + bar, w, h - bar);
    ctx.restore();
    roundRect(ctx, x + 0.5, y + 0.5, w - 1, h - 1, r);
    ctx.strokeStyle = th.dark ? "rgba(255,255,255,.14)" : "rgba(11,20,36,.12)"; ctx.lineWidth = Math.max(1, 1.5 * u); ctx.stroke();
  }

  function badge(ctx, text, cx, cy, u) {
    if (!text) return;
    ctx.save();
    ctx.translate(cx, cy); ctx.rotate(-0.08);
    ctx.font = font(800, 40 * u);
    var w = ctx.measureText(text).width + 44 * u, h = 64 * u;
    var g = ctx.createLinearGradient(-w / 2, 0, w / 2, 0);
    g.addColorStop(0, "#ff4d5e"); g.addColorStop(1, "#ff9f43");
    ctx.shadowColor = "rgba(255,77,94,.45)"; ctx.shadowBlur = 30 * u; ctx.shadowOffsetY = 10 * u;
    roundRect(ctx, -w / 2, -h / 2, w, h, h / 2); ctx.fillStyle = g; ctx.fill();
    ctx.shadowColor = "transparent";
    ctx.fillStyle = "#fff"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(text, 0, 2 * u);
    ctx.restore();
  }

  function render(card, img, logo, o) {
    var W = card.size.w, H = card.size.h, ctx = card.canvas.getContext("2d"), th = THEMES[o.theme] || THEMES.ocean;
    ctx.clearRect(0, 0, W, H);
    background(ctx, W, H, th);
    var wide = W / H > 1.3, u = wide ? H / 1080 : W / 1080;
    var parts = {title: true, sub: true, features: true};

    if (wide) {
      var px = W * 0.055, tw = W * 0.37;
      var th0 = textBlock(ctx, o, px, 0, tw, u, "left", th, false, parts);
      if (th0 > H * 0.74) { parts.features = false; th0 = textBlock(ctx, o, px, 0, tw, u, "left", th, false, parts); }
      var logoH = o.logo && logo ? 64 * u : 0;
      textBlock(ctx, o, px, (H - th0 - (logoH ? logoH + 40 * u : 0)) / 2, tw, u, "left", th, true, parts);
      if (logoH) ctx.drawImage(logo, px, H - px * 0.9 - logoH, logo.width * logoH / logo.height, logoH);
      if (img) {
        var bar = o.frame === "plain" ? 0 : 42 * u, ar = img.width / img.height;
        var areaX = W * 0.465, areaW = W - areaX + W * 0.07; // окно уходит за правый край
        var fw = Math.min(areaW, (H * 0.78 - bar) * ar), fh = fw / ar + bar;
        var fx = areaX + Math.max(0, (W - areaX - fw) / 2), fy = (H - fh) / 2;
        drawShot(ctx, img, fx, fy, fw, fh, bar, u, o, th);
        badge(ctx, o.badge, Math.min(fx + fw - 30 * u, W - 110 * u), fy + 10 * u, u);
      }
    } else {
      var pad = W * 0.07, cw = W - pad * 2, top = pad;
      var logoH2 = o.logo && logo ? 60 * u : 0;
      if (logoH2) {
        var lw = logo.width * logoH2 / logo.height;
        ctx.drawImage(logo, (W - lw) / 2, top, lw, logoH2);
        top += logoH2 + 44 * u;
      }
      var limit = H * (W === H ? 0.42 : 0.47);
      var h0 = textBlock(ctx, o, pad, top, cw, u, "center", th, false, parts);
      if (h0 > limit) { parts.features = false; h0 = textBlock(ctx, o, pad, top, cw, u, "center", th, false, parts); }
      if (h0 > limit) { parts.sub = false; h0 = textBlock(ctx, o, pad, top, cw, u, "center", th, false, parts); }
      textBlock(ctx, o, pad, top, cw, u, "center", th, true, parts);
      if (img) {
        var bar2 = o.frame === "plain" ? 0 : 40 * u, ar2 = img.width / img.height;
        var y0 = top + h0 + 36 * u, avail = H - y0 + H * 0.06; // окно уходит за нижний край
        var fw2 = Math.min(W * 0.88, (avail - bar2) * ar2), fh2 = fw2 / ar2 + bar2;
        var fx2 = (W - fw2) / 2;
        drawShot(ctx, img, fx2, y0, fw2, fh2, bar2, u, o, th);
        badge(ctx, o.badge, fx2 + fw2 - 40 * u, y0 + 8 * u, u);
      }
    }
  }

  function drawShot(ctx, img, x, y, w, h, bar, u, o, th) {
    if (o.frame === "tilt") {
      ctx.save();
      ctx.translate(x + w / 2, y + h / 2); ctx.rotate(-0.045);
      frame(ctx, img, -w / 2, -h / 2, w, h, bar, u, o, th);
      ctx.restore();
    } else {
      frame(ctx, img, x, y, w, h, bar, u, o, th);
    }
  }

  function options() {
    var e = form.elements;
    return {
      title: e.title.value.trim(), headline: e.headline.value.trim(), subheadline: e.subheadline.value.trim(),
      features: e.features.value.split("\n").map(function (s) { return s.trim(); }).filter(Boolean).slice(0, 3),
      badge: e.badge.value.trim(), theme: e.theme.value, frame: e.frame.value, logo: e.logo.checked
    };
  }

  var pending = 0;
  function schedule() {
    if (pending) return;
    pending = requestAnimationFrame(function () {
      pending = 0;
      var o = options(), src = sourceUrl();
      var th = THEMES[o.theme] || THEMES.ocean;
      Promise.all([src ? load(src) : Promise.resolve(null), load(th.dark ? P.logo : P.logoLight)]).then(function (r) {
        cards.forEach(function (c) { render(c, r[0], r[1], o); });
      });
    });
  }

  form.addEventListener("input", schedule);
  form.addEventListener("change", schedule);
  (document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve()).then(schedule);
})();
