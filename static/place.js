// Pratinjau PDF + penempatan blok tanda tangan dengan klik/geser
(function () {
  const BLOCK_W = 230, SIG_H = 62, TEXT_H = 30; // sama dengan pdfsign.py
  const $ = (id) => document.getElementById(id);
  const fileIn = $("pdf"), pageIn = $("page"), xIn = $("x_pct"), yIn = $("y_pct"),
        scaleIn = $("scale"), nameIn = $("show_name"), canvas = $("pdfcanvas"),
        box = $("box"), stage = $("stage");
  let pdf = null, pageW = 595, pageH = 842, dragging = false, grab = [0, 0];

  if (window.pdfjsLib) {
    pdfjsLib.GlobalWorkerOptions.workerSrc =
      "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
  }

  async function load() {
    const f = fileIn.files[0];
    if (!f || !window.pdfjsLib) return;
    const buf = await f.arrayBuffer();
    pdf = await pdfjsLib.getDocument({ data: buf }).promise;
    pageIn.max = pdf.numPages;
    render();
  }

  async function render() {
    if (!pdf) return;
    let n = parseInt(pageIn.value || "0", 10);
    if (!n || n > pdf.numPages) n = pdf.numPages;
    const page = await pdf.getPage(n);
    const vp1 = page.getViewport({ scale: 1 });
    pageW = vp1.width; pageH = vp1.height;
    const width = stage.clientWidth - 2;
    const vp = page.getViewport({ scale: width / pageW * (window.devicePixelRatio || 1) });
    canvas.width = vp.width; canvas.height = vp.height;
    canvas.style.width = width + "px";
    canvas.style.height = (width * pageH / pageW) + "px";
    await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise;
    $("stage-empty").hidden = true;
    box.hidden = false;
    place();
  }

  function blockPct() {
    const s = parseFloat(scaleIn.value || "1");
    const h = (SIG_H + (nameIn.checked ? TEXT_H : 0)) * s;
    return [BLOCK_W * s / pageW * 100, h / pageH * 100];
  }

  function place() {
    const [bw, bh] = blockPct();
    box.style.left = xIn.value + "%";
    box.style.top = yIn.value + "%";
    box.style.width = bw + "%";
    box.style.height = bh + "%";
  }

  function setFromEvent(ev, offset) {
    const r = canvas.getBoundingClientRect();
    const p = ev.touches ? ev.touches[0] : ev;
    const [bw, bh] = blockPct();
    let x = (p.clientX - r.left) / r.width * 100 - offset[0];
    let y = (p.clientY - r.top) / r.height * 100 - offset[1];
    x = Math.max(0, Math.min(100 - bw, x));
    y = Math.max(0, Math.min(100 - bh, y));
    xIn.value = x.toFixed(1); yIn.value = y.toFixed(1);
    place();
  }

  canvas.addEventListener("click", (e) => {
    const [bw, bh] = blockPct();
    setFromEvent(e, [bw / 2, bh / 2]);
  });
  function startDrag(e) {
    const r = canvas.getBoundingClientRect();
    const p = e.touches ? e.touches[0] : e;
    grab = [(p.clientX - r.left) / r.width * 100 - parseFloat(xIn.value),
            (p.clientY - r.top) / r.height * 100 - parseFloat(yIn.value)];
    dragging = true; e.preventDefault();
  }
  function moveDrag(e) { if (dragging) { setFromEvent(e, grab); e.preventDefault(); } }
  box.addEventListener("mousedown", startDrag);
  box.addEventListener("touchstart", startDrag, { passive: false });
  window.addEventListener("mousemove", moveDrag);
  window.addEventListener("touchmove", moveDrag, { passive: false });
  window.addEventListener("mouseup", () => dragging = false);
  window.addEventListener("touchend", () => dragging = false);

  fileIn.addEventListener("change", load);
  pageIn.addEventListener("change", render);
  [xIn, yIn, scaleIn, nameIn].forEach((el) => el.addEventListener("input", place));
  window.addEventListener("resize", () => pdf && render());
})();
