// Kotak coretan tanda tangan (mouse, jari, atau stylus)
(function () {
  const c = document.getElementById("pad");
  if (!c) return;
  const ctx = c.getContext("2d");
  const out = document.getElementById("signature_drawn");
  let drawing = false, dirty = false, last = null;
  ctx.lineWidth = 3.2; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#0b2a6b";

  function pos(e) {
    const r = c.getBoundingClientRect();
    return [(e.clientX - r.left) * c.width / r.width, (e.clientY - r.top) * c.height / r.height];
  }
  c.addEventListener("pointerdown", (e) => { drawing = true; last = pos(e); c.setPointerCapture(e.pointerId); e.preventDefault(); });
  c.addEventListener("pointermove", (e) => {
    if (!drawing) return;
    const p = pos(e);
    ctx.beginPath(); ctx.moveTo(last[0], last[1]); ctx.lineTo(p[0], p[1]); ctx.stroke();
    last = p; dirty = true; e.preventDefault();
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach((t) => c.addEventListener(t, () => drawing = false));
  document.getElementById("pad-clear").addEventListener("click", () => { ctx.clearRect(0, 0, c.width, c.height); dirty = false; });
  document.getElementById("settings-form").addEventListener("submit", () => { out.value = dirty ? c.toDataURL("image/png") : ""; });
})();
