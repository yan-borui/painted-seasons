import { sheetPanels } from "./sheet.js?v=7";

const fonts = {
  kai: '"Kaiti SC", KaiTi, STKaiti, "DFKai-SB", FangSong, serif',
  xing: 'STXingkai, "华文行楷", "Xingkai SC", "Kaiti SC", KaiTi, cursive',
  li: 'LiSu, STLiti, "隶书", "Baoli SC", FangSong, "Kaiti SC", KaiTi, serif',
  song: '"Songti SC", STSong, SimSun, "Noto Serif CJK SC", serif',
};
const clamp = (x, a, b) => Math.max(a, Math.min(b, Math.round(x)));

// Lay the characters out once at print resolution. A new verse starts in the
// rightmost column. Long lines continue in the next column to the left.
function typeset(layer, mark, tile) {
  const size = mark.size;
  const pitch = Math.round(1.15 * size);
  const step = Math.round(1.4 * size);
  const rows = Math.max(1, Math.floor((tile - 16) / pitch));
  const columns = [];
  for (const line of mark.text.trim().split(/\n+/)) {
    const glyphs = Array.from(line.trim());
    for (let i = 0; i < glyphs.length; i += rows) columns.push(glyphs.slice(i, i + rows));
  }
  const width = (columns.length - 1) * step + pitch;
  const height = Math.max(...columns.map(col => col.length)) * pitch;
  if (!columns.length || width > tile - 16 || height > tile - 16) {
    layer.width = layer.height = 0;
    return;
  }
  layer.width = width;
  layer.height = height;
  const ctx = layer.getContext("2d");
  ctx.font = size + "px " + fonts[mark.font];
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = mark.light ? "#fff8e6" : "#1a2824";
  columns.forEach((col, i) => col.forEach((letter, j) => {
    ctx.save();
    ctx.translate(width - pitch / 2 - i * step, pitch * (j + .5));
    if (/[《》〈〉（）【】「」『』—…]/.test(letter)) ctx.rotate(Math.PI / 2);
    if (/[，。、]/.test(letter)) ctx.translate(.45 * size, -.45 * size);
    ctx.fillText(letter, 0, 0);
    ctx.restore();
  }));
}

export function createInscription(canvas, holder, repaint) {
  const dialog = canvas.closest("dialog");
  const originalLabel = canvas.getAttribute("aria-label");
  const layer = document.createElement("canvas");
  const saved = new Map();
  holder.querySelector(".seal-row").insertAdjacentHTML("afterbegin", `
    <button type="button" id="verse-open" aria-expanded="false" aria-controls="verse-editor" disabled>
      <img src="./art/ink-brush.svg" alt="" width="25" height="32" draggable="false">
      <span>竖排题款</span>
    </button>`);
  holder.insertAdjacentHTML("beforeend", `
    <div id="verse-editor" hidden>
      <div class="verse-heading">
        <label for="verse-text">竖排题款</label>
        <button type="button" class="text-button" id="verse-clear" hidden>撤下题款</button>
      </div>
      <textarea id="verse-text" aria-describedby="verse-note" class="text-field" rows="2" maxlength="40"
        placeholder="输入题款，回车换列"></textarea>
      <div class="tool-switch" role="group" aria-label="字体">
        <button type="button" data-font="kai">楷书</button>
        <button type="button" data-font="xing">行楷</button>
        <button type="button" data-font="li">隶书</button>
        <button type="button" data-font="song">宋体</button>
      </div>
      <div class="verse-options">
        <div class="tool-switch" role="group" aria-label="字号">
          <button type="button" data-size="24">小</button>
          <button type="button" data-size="36">中</button>
          <button type="button" data-size="48">大</button>
        </div>
        <div class="tool-switch" role="group" aria-label="墨色">
          <button type="button" data-ink="dark">墨</button>
          <button type="button" data-ink="light">白</button>
        </div>
      </div>
      <p id="verse-note" role="status"></p>
      <div class="seal-actions">
        <button type="button" id="verse-cancel">取消</button>
        <button type="button" class="primary-button" id="verse-apply">题在此处</button>
      </div>
    </div>`);
  const open = holder.querySelector("#verse-open");
  const editor = holder.querySelector("#verse-editor");
  const input = editor.querySelector("#verse-text");
  const note = editor.querySelector("#verse-note");
  const apply = editor.querySelector("#verse-apply");
  const clear = editor.querySelector("#verse-clear");
  const options = editor.querySelectorAll(".tool-switch button");
  for (const button of options) {
    if (button.dataset.font) button.style.fontFamily = fonts[button.dataset.font];
  }
  let key, panel, draft, drag, frame;

  function position(mark, x, y, index) {
    const { count, stride, margin, tile } = panel;
    mark.panel = clamp(index, 0, count - 1);
    const left = margin + mark.panel * stride;
    mark.x = clamp(x, left + 8, left + tile - layer.width - 8);
    mark.y = clamp(y, margin + 8, margin + tile - layer.height - 8);
  }

  function layout() {
    const mark = draft ?? saved.get(key);
    if (!mark) return;
    typeset(layer, mark, panel.tile);
    if (layer.width) position(mark, mark.x, mark.y, mark.panel);
  }

  function update() {
    if (!draft) return;
    draft.text = input.value;
    layout();
    options.forEach(button => {
      const { font, size, ink } = button.dataset;
      const on = font ? font === draft.font : size ? Number(size) === draft.size : (ink === "light") === draft.light;
      button.setAttribute("aria-pressed", String(on));
    });
    apply.disabled = !layer.width;
    note.textContent = layer.width ? "回车换列。轻点或拖动选位，方向键微调。"
      : draft.text.trim() ? "题款超过画心，请减少分列或选小一号。" : "请写下题款，回车可另起一列。";
    repaint();
  }

  function showEditor(show) {
    dialog.classList.toggle("placing-verse", show);
    editor.hidden = !show;
    open.setAttribute("aria-expanded", String(show));
    open.querySelector("span").textContent = saved.has(key) ? "修改题款" : "竖排题款";
    if (show) {
      canvas.tabIndex = 0;
      canvas.setAttribute("aria-label", "移动竖排题款，方向键微调，回车确认");
    } else {
      canvas.removeAttribute("tabindex");
      canvas.setAttribute("aria-label", originalLabel);
    }
  }

  function finish() {
    cancelAnimationFrame(frame);
    frame = null;
    drag = draft = null;
    layout();
    repaint();
    showEditor(false);
    open.focus({ preventScroll: true });
  }

  open.addEventListener("click", () => {
    const inset = panel.margin + Math.round(panel.tile * .06);
    draft = { text: dialog.querySelector("#inscription").value.trim(), font: "xing", size: 36,
      light: false, panel: 0, x: inset, y: inset, ...saved.get(key) };
    input.value = draft.text;
    clear.hidden = !saved.has(key);
    showEditor(true);
    update();
    input.focus();
    input.select();
  });
  options.forEach(button => button.addEventListener("click", () => {
    const { font, size, ink } = button.dataset;
    if (font) draft.font = font;
    if (size) draft.size = Number(size);
    if (ink) draft.light = ink === "light";
    update();
  }));
  input.addEventListener("input", event => { if (!event.isComposing) update(); });
  input.addEventListener("compositionend", update);
  editor.querySelector("#verse-cancel").addEventListener("click", finish);
  clear.addEventListener("click", () => {
    saved.delete(key);
    finish();
  });
  apply.addEventListener("click", () => {
    saved.set(key, { ...draft });
    finish();
  });
  dialog.addEventListener("cancel", event => {
    if (!draft) return;
    event.preventDefault();
    finish();
  });

  function pointer(event) {
    const rect = canvas.getBoundingClientRect();
    return { x: (event.clientX - rect.left) * canvas.width / rect.width,
      y: (event.clientY - rect.top) * canvas.height / rect.height };
  }
  function move(event) {
    if (drag?.id !== event.pointerId) return;
    const { x, y } = pointer(event);
    const index = Math.floor((x - panel.margin + (panel.stride - panel.tile) / 2) / panel.stride);
    position(draft, x - drag.dx, y - drag.dy, index);
    frame ??= requestAnimationFrame(() => {
      frame = null;
      repaint();
    });
  }
  canvas.addEventListener("pointerdown", event => {
    if (!draft || drag || !layer.width || event.button !== 0) return;
    const { x, y } = pointer(event);
    const dx = x - draft.x, dy = y - draft.y;
    const inside = dx >= 0 && dx < layer.width && dy >= 0 && dy < layer.height;
    drag = { id: event.pointerId, dx: inside ? dx : layer.width / 2, dy: inside ? dy : draft.size / 2 };
    canvas.setPointerCapture(event.pointerId);
    canvas.focus({ preventScroll: true });
    move(event);
  });
  canvas.addEventListener("pointermove", move);
  canvas.addEventListener("lostpointercapture", event => {
    if (drag?.id === event.pointerId) drag = null;
  });
  dialog.addEventListener("keydown", event => {
    if (!draft || event.isComposing || event.keyCode === 229 || event.target === input || !layer.width) return;
    const step = event.shiftKey ? 16 : 3;
    const delta = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key];
    if (delta) {
      const [dx, dy] = delta, { x, y } = draft;
      canvas.focus();
      position(draft, x + dx, y + dy, draft.panel);
      if (dx && draft.x === x) position(draft, x, y, draft.panel + Math.sign(dx));
      repaint();
    } else if (event.target === canvas && (event.key === "Enter" || event.key === " ")) apply.click();
    else return;
    event.preventDefault();
  });

  return {
    mount(id, format) {
      key = id;
      panel = sheetPanels(canvas, format);
      open.disabled = false;
      showEditor(false);
      layout();
    },
    paint(overlay) {
      const mark = draft ?? saved.get(key);
      if (mark && layer.width) overlay(layer, mark.x, mark.y, layer.width, layer.height);
    },
    close() {
      cancelAnimationFrame(frame);
      frame = null;
      drag = draft = key = null;
      layer.width = layer.height = 0;
      showEditor(false);
      open.disabled = true;
    },
    isPlacing: () => !!draft,
  };
}
