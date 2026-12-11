/* Праздничная анимация поверх страницы (выбирается в Панели → Праздничное оформление).
 * Рисуется на одном <canvas>, не перехватывает клики, останавливается во фоновой вкладке.
 * Не запускается, если в системе включено «уменьшить движение»; посетитель может выключить её кнопкой ✨. */
(function () {
  "use strict";
  var body = document.body;
  var effect = body.getAttribute("data-festive");
  var toggle = document.getElementById("festive-toggle");
  if (!effect) return;
  var STORE = "festive-off";
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function stored() { try { return localStorage.getItem(STORE) === "1"; } catch (e) { return false; } }
  function store(off) { try { off ? localStorage.setItem(STORE, "1") : localStorage.removeItem(STORE); } catch (e) {} }

  var density = {low: 0.5, normal: 1, high: 1.8}[body.getAttribute("data-festive-intensity")] || 1;

  // Набор частиц для каждого эффекта
  var CONFIG = {
    christmas: {count: 70, kind: "snow"},
    easter: {count: 18, kind: "emoji", items: ["🥚", "🐣", "🌷", "🌼", "🐰"], size: [18, 30], speed: [0.4, 0.9]},
    valentine: {count: 20, kind: "emoji", items: ["❤️", "💕", "💖", "💗"], size: [14, 28], speed: [0.4, 0.9], rise: true},
    halloween: {count: 16, kind: "emoji", items: ["🎃", "🦇", "🍂", "👻"], size: [18, 30], speed: [0.5, 1.1]},
    autumn: {count: 22, kind: "emoji", items: ["🍁", "🍂", "🍃"], size: [16, 28], speed: [0.5, 1.1]},
    confetti: {count: 80, kind: "confetti"}
  };
  var cfg = CONFIG[effect];
  if (!cfg) return;

  var canvas, ctx, parts = [], running = false, raf = 0, w = 0, h = 0, dpr = 1, sprites = {};
  var COLORS = ["#f43f5e", "#fbbf24", "#22c55e", "#3b93ff", "#a855f7", "#f97316"];

  function rand(a, b) { return a + Math.random() * (b - a); }

  function sprite(ch, size) {
    // Эмодзи рисуются один раз в отдельный холст — дальше копируется картинка (быстро)
    var key = ch + size;
    if (sprites[key]) return sprites[key];
    var c = document.createElement("canvas"), s = Math.ceil(size * 1.4 * dpr);
    c.width = c.height = s;
    var x = c.getContext("2d");
    x.font = Math.round(size * dpr) + "px 'Segoe UI Emoji','Apple Color Emoji','Noto Color Emoji',sans-serif";
    x.textAlign = "center";
    x.textBaseline = "middle";
    x.fillText(ch, s / 2, s / 2);
    return (sprites[key] = c);
  }

  function make(initial) {
    var p = {x: rand(0, w), y: initial ? rand(0, h) : -30, phase: rand(0, Math.PI * 2), spin: rand(-0.02, 0.02), rot: rand(0, Math.PI * 2)};
    if (cfg.kind === "snow") {
      p.r = rand(1, 3.6); p.vy = rand(0.3, 1.1) * (p.r / 2.2); p.drift = rand(0.2, 0.7); p.alpha = rand(0.45, 0.95);
    } else if (cfg.kind === "confetti") {
      p.wd = rand(6, 11); p.ht = rand(3, 6); p.vy = rand(1, 2.4); p.drift = rand(0.4, 1.2);
      p.color = COLORS[Math.floor(Math.random() * COLORS.length)]; p.spin = rand(-0.12, 0.12);
    } else {
      p.size = rand(cfg.size[0], cfg.size[1]); p.vy = rand(cfg.speed[0], cfg.speed[1]); p.drift = rand(0.3, 1);
      p.img = sprite(cfg.items[Math.floor(Math.random() * cfg.items.length)], p.size); p.alpha = rand(0.7, 1);
      if (cfg.rise) { p.vy = -p.vy; if (!initial) p.y = h + 30; }
    }
    return p;
  }

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = window.innerWidth; h = window.innerHeight;
    canvas.width = w * dpr; canvas.height = h * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function frame() {
    ctx.clearRect(0, 0, w, h);
    for (var i = 0; i < parts.length; i++) {
      var p = parts[i];
      p.phase += 0.012;
      p.y += p.vy;
      p.x += Math.sin(p.phase) * p.drift;
      p.rot += p.spin;
      var out = cfg.rise ? p.y < -40 : p.y > h + 40;
      if (out || p.x < -60 || p.x > w + 60) { parts[i] = make(false); continue; }
      if (cfg.kind === "snow") {
        ctx.globalAlpha = p.alpha;
        ctx.fillStyle = "#fff";
        ctx.beginPath(); ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2); ctx.fill();
      } else if (cfg.kind === "confetti") {
        ctx.globalAlpha = 0.9;
        ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.rot);
        ctx.fillStyle = p.color; ctx.fillRect(-p.wd / 2, -p.ht / 2, p.wd, p.ht * Math.abs(Math.cos(p.phase * 3)) + 1);
        ctx.restore();
      } else {
        ctx.globalAlpha = p.alpha;
        var s = p.img.width / dpr;
        ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(Math.sin(p.rot) * 0.5);
        ctx.drawImage(p.img, -s / 2, -s / 2, s, s);
        ctx.restore();
      }
    }
    ctx.globalAlpha = 1;
    raf = window.requestAnimationFrame(frame);
  }

  function start() {
    if (running) return;
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.className = "festive-canvas";
      canvas.setAttribute("aria-hidden", "true");
      body.appendChild(canvas);
      ctx = canvas.getContext("2d");
      resize();
      window.addEventListener("resize", resize);
      // На телефонах частиц меньше
      var n = Math.round(cfg.count * density * (w < 700 ? 0.55 : 1));
      for (var i = 0; i < n; i++) parts.push(make(true));
    }
    canvas.hidden = false;
    running = true;
    raf = window.requestAnimationFrame(frame);
  }

  function stop() {
    running = false;
    window.cancelAnimationFrame(raf);
    if (canvas) { ctx.clearRect(0, 0, w, h); canvas.hidden = true; }
  }

  function setOff(off) {
    body.classList.toggle("festive-paused", off);
    if (toggle) {
      toggle.setAttribute("aria-pressed", off ? "false" : "true");
      var label = toggle.getAttribute(off ? "data-label-on" : "data-label-off");
      toggle.title = label; toggle.setAttribute("aria-label", label);
    }
    off ? stop() : start();
  }

  if (toggle) {
    toggle.addEventListener("click", function () {
      var off = !body.classList.contains("festive-paused");
      store(off);
      setOff(off);
    });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.hidden) { if (running) { window.cancelAnimationFrame(raf); running = false; } }
    else if (!body.classList.contains("festive-paused")) start();
  });
  setOff(reduced || stored());
})();
