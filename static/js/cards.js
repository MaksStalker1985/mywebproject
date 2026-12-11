/* Живые карточки продуктов:
 *  - плавное появление при прокрутке (лесенкой, по очереди в ряду);
 *  - лёгкий 3D-наклон за курсором и блик света (только мышь, не сенсорные экраны);
 * Ничего не делает, если посетитель попросил систему уменьшить движение. */
(function () {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  var REVEAL = ".product-card, .showcase-card, .price-card, .free-item";
  var TILT = ".product-card, .price-card";
  var GLOW = ".product-card, .showcase-card, .price-card";
  var MAX_TILT = 6; // градусов

  // --- Появление при прокрутке. Карточки, уже видимые при загрузке, не трогаем — без мигания.
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) {
        if (!e.isIntersecting) return;
        e.target.classList.add("revealed");
        io.unobserve(e.target);
      });
    }, { rootMargin: "0px 0px -40px 0px", threshold: 0.08 });

    var fold = window.innerHeight;
    var cards = document.querySelectorAll(REVEAL);
    Array.prototype.forEach.call(cards, function (card) {
      if (card.getBoundingClientRect().top < fold) return;
      var siblings = Array.prototype.filter.call(card.parentNode.children, function (el) { return el.matches(REVEAL); });
      // Задержка по месту в ряду: соседние карточки появляются одна за другой
      card.style.setProperty("--reveal-delay", (siblings.indexOf(card) % 4) * 80 + "ms");
      card.classList.add("reveal");
      io.observe(card);
    });
  }

  // --- Наклон и блик за курсором
  if (!window.matchMedia("(hover: hover) and (pointer: fine)").matches) return;

  function attach(card) {
    var tilt = card.matches(TILT), frame = 0, x = 0, y = 0;

    function paint() {
      frame = 0;
      var r = card.getBoundingClientRect();
      var px = (x - r.left) / r.width, py = (y - r.top) / r.height;
      card.style.setProperty("--mx", (px * 100).toFixed(1) + "%");
      card.style.setProperty("--my", (py * 100).toFixed(1) + "%");
      if (tilt) {
        card.style.setProperty("--ry", ((px - 0.5) * 2 * MAX_TILT).toFixed(2) + "deg");
        card.style.setProperty("--rx", ((0.5 - py) * 2 * MAX_TILT).toFixed(2) + "deg");
      }
    }

    card.addEventListener("pointerenter", function () {
      card.classList.add("is-live");
      if (tilt) card.classList.add("tilting");
    });
    card.addEventListener("pointermove", function (e) {
      x = e.clientX; y = e.clientY;
      if (!frame) frame = requestAnimationFrame(paint);
    });
    card.addEventListener("pointerleave", function () {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      card.classList.remove("is-live", "tilting");
      card.style.removeProperty("--rx");
      card.style.removeProperty("--ry");
    });
  }

  Array.prototype.forEach.call(document.querySelectorAll(GLOW), attach);
})();
