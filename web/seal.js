import { createInscription } from "./inscription.js?v=1";

const side = 192;
const letters = value => Array.from(value.replace(/\s/g, "")).slice(0, 4).join("");

// The matrix reads down the right column first. Fit the printed part of each
// glyph rather than its advance box so the strokes almost touch the frame.
function carve(face, text, white) {
  const ctx = face.getContext("2d");
  ctx.clearRect(0, 0, side, side);
  ctx.save();
  ctx.translate(96, 96);
  ctx.rotate(-0.034);
  ctx.translate(-96, -96);
  ctx.fillStyle = ctx.strokeStyle = "#b23320";
  ctx.lineJoin = "round";
  ctx.lineWidth = 8;
  ctx.beginPath();
  ctx.roundRect(10, 10, 172, 172, 7);
  if (white) ctx.fill();
  ctx.stroke();
  if (white) ctx.globalCompositeOperation = "destination-out";
  ctx.font = '96px "STLiti", "LiSu", "Kaiti SC", KaiTi, STKaiti, SimSun, serif';
  ctx.lineWidth = 1.6;
  const chars = Array.from(text);
  chars.forEach((letter, index) => {
    const tall = chars.length < 3 || (chars.length === 3 && index === 0);
    const right = index < Math.floor(chars.length / 2);
    const lower = !tall && (index === 1 && right || index === chars.length - 1);
    const metrics = ctx.measureText(letter);
    const width = metrics.actualBoundingBoxLeft + metrics.actualBoundingBoxRight || 96;
    const height = metrics.actualBoundingBoxAscent + metrics.actualBoundingBoxDescent || 96;
    ctx.save();
    ctx.translate(right ? 100 : 21, lower ? 100 : 21);
    ctx.scale((chars.length === 1 ? 150 : 71) / width, (tall ? 150 : 71) / height);
    ctx.fillText(letter, metrics.actualBoundingBoxLeft, metrics.actualBoundingBoxAscent);
    ctx.strokeText(letter, metrics.actualBoundingBoxLeft, metrics.actualBoundingBoxAscent);
    ctx.restore();
  });
  // Sparse dry spots stay fixed through moves, caption edits and downloads.
  ctx.globalCompositeOperation = "destination-out";
  let seed = 97;
  const random = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  for (let i = 0; i < 480; i++) {
    ctx.globalAlpha = .25 + .75 * random();
    ctx.fillRect(random() * side, random() * side, 1 + 3 * random(), 1 + 2 * random());
  }
  ctx.restore();
}

export function createSealStudio(canvas, holder, signature) {
  const dialog = canvas.closest("dialog");
  const ctx = canvas.getContext("2d");
  const stamps = new Map();
  holder.innerHTML = `
    <div class="seal-row">
      <button type="button" id="seal-open" aria-expanded="false" aria-controls="seal-editor" disabled>
        <canvas width="192" height="192" aria-hidden="true"></canvas><span>亲手钤印</span>
      </button>
      <button type="button" class="text-button" id="seal-clear" hidden>撤印</button>
    </div>
    <div id="seal-editor" hidden>
      <label for="seal-text" class="field-label">印文（1 至 4 字）</label>
      <input type="text" id="seal-text" class="text-field" placeholder="四时" autocomplete="off">
      <div class="tool-switch" role="group" aria-label="刻印方式">
        <button type="button" aria-pressed="false">朱文</button>
        <button type="button" aria-pressed="true">白文</button>
      </div>
      <p>轻点画笺盖印，也可用方向键选位，按回车盖印。</p>
      <div class="seal-actions">
        <button type="button" id="seal-cancel">取消</button>
        <button type="button" id="seal-apply" class="primary-button">盖在此处</button>
      </div>
    </div>`;
  const open = holder.querySelector("#seal-open");
  const clear = holder.querySelector("#seal-clear");
  const face = open.querySelector("canvas");
  const editor = holder.querySelector("#seal-editor");
  const input = holder.querySelector("#seal-text");
  const styles = editor.querySelectorAll(".tool-switch button");
  const cursor = document.createElement("div");
  cursor.className = "seal-cursor";
  cursor.setAttribute("aria-hidden", "true");
  cursor.hidden = true;
  const ghost = face.cloneNode();
  cursor.append(ghost);
  canvas.parentElement.append(cursor);
  const originalLabel = canvas.getAttribute("aria-label");
  const patches = [];
  const verse = createInscription(canvas, holder, () => {
    restore();
    paintMarks();
  });
  let key, size, draft, timer;

  function caption(showDefaultSeal) {
    canvas.dispatchEvent(new CustomEvent("sealcaption", { detail: { showDefaultSeal } }));
  }

  // Only keep the paper under the two marks. Restore in reverse order so an
  // impression can cross the last character without erasing it when moved.
  function overlay(image, x, y, width, height) {
    patches.push({ x, y, pixels: ctx.getImageData(x, y, width, height) });
    ctx.drawImage(image, x, y, width, height);
  }

  function restore() {
    while (patches.length) {
      const { pixels, x, y } = patches.pop();
      ctx.putImageData(pixels, x, y);
    }
  }

  function paintMarks() {
    verse.paint(overlay);
    const mark = stamps.get(key);
    if (!draft && mark) overlay(face, mark.x, mark.y, size, size);
  }

  function refreshFace() {
    const mark = draft ?? stamps.get(key);
    carve(face, mark?.text || letters(signature.value) || "四时", mark?.white ?? true);
    if (!draft) return;
    styles.forEach((button, i) => button.setAttribute("aria-pressed", String(i === Number(draft.white))));
    const overlay = ghost.getContext("2d");
    overlay.clearRect(0, 0, side, side);
    overlay.drawImage(face, 0, 0);
  }

  function afterCaption() {
    refreshFace();
    if (draft || stamps.has(key)) caption(false);
    paintMarks();
  }

  function showEditor(show) {
    dialog.classList.toggle("placing-seal", show);
    cursor.hidden = editor.hidden = !show;
    clear.hidden = show || !stamps.has(key);
    open.setAttribute("aria-expanded", String(show));
    open.querySelector("span").textContent = show ? "收起印章" : stamps.has(key) ? "重新钤印" : "亲手钤印";
    if (show) {
      canvas.tabIndex = 0;
      canvas.setAttribute("aria-label", "移动印章，方向键选位，回车确认，退出键取消");
    } else {
      canvas.removeAttribute("tabindex");
      canvas.setAttribute("aria-label", originalLabel);
    }
  }

  function position(x, y) {
    if (!draft) return;
    const sheet = canvas.getBoundingClientRect();
    const mat = cursor.parentElement.getBoundingClientRect();
    const limit = (value, extent) => Math.max(18, Math.min(Math.round(value), extent - size - 18));
    draft.x = limit(x, canvas.width);
    draft.y = limit(y, canvas.height);
    cursor.style.width = size * sheet.width / canvas.width + "px";
    cursor.style.left = sheet.left - mat.left + (draft.x + size / 2) * sheet.width / canvas.width + "px";
    cursor.style.top = sheet.top - mat.top + (draft.y + size / 2) * sheet.height / canvas.height + "px";
  }

  function finish() {
    clearTimeout(timer);
    timer = draft = null;
    cursor.classList.remove("pressing");
    showEditor(false);
    open.focus({ preventScroll: true });
  }

  function cancel() {
    if (!timer) {
      restore();
      draft = null;
      caption(true);
      afterCaption();
    }
    finish();
  }

  function apply() {
    if (!draft || timer) return;
    stamps.set(key, { ...draft });
    overlay(face, draft.x, draft.y, size, size);
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return finish();
    cursor.classList.add("pressing");
    timer = setTimeout(finish, 320);
  }

  open.addEventListener("click", () => {
    if (draft) return cancel();
    restore();
    caption(false);
    draft = { text: letters(signature.value) || "四时", white: true, ...stamps.get(key) };
    input.value = draft.text;
    refreshFace();
    paintMarks();
    showEditor(true);
    position(draft.x ?? canvas.width - size - 78, draft.y ?? canvas.height - size - 190);
    canvas.focus();
  });
  clear.addEventListener("click", () => {
    restore();
    stamps.delete(key);
    caption(true);
    afterCaption();
    showEditor(false);
    open.focus({ preventScroll: true });
  });
  styles.forEach((button, index) => button.addEventListener("click", () => {
    if (!draft || timer) return;
    draft.white = index === 1;
    refreshFace();
  }));
  function changeText() {
    if (!draft || timer) return;
    input.value = letters(input.value);
    draft.text = input.value || "四时";
    refreshFace();
  }
  input.addEventListener("input", event => { if (!event.isComposing) changeText(); });
  input.addEventListener("compositionend", changeText);
  editor.querySelector("#seal-cancel").addEventListener("click", cancel);
  editor.querySelector("#seal-apply").addEventListener("click", apply);
  dialog.addEventListener("cancel", event => {
    if (!draft) return;
    event.preventDefault();
    cancel();
  });
  dialog.addEventListener("keydown", event => {
    if (!draft || timer || event.isComposing || event.keyCode === 229) return;
    if (event.target === input && event.key === "Enter") {
      event.preventDefault();
      canvas.focus();
      return;
    }
    if (event.target.closest("input")) return;
    const step = event.shiftKey ? 16 : 3;
    const delta = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key];
    if (delta) {
      if (event.target !== canvas) canvas.focus();
      position(draft.x + delta[0], draft.y + delta[1]);
    } else if (event.target === canvas && (event.key === "Enter" || event.key === " ")) apply();
    else return;
    event.preventDefault();
  });
  function follow(event) {
    if (!draft || timer) return;
    const rect = canvas.getBoundingClientRect();
    position((event.clientX - rect.left) * canvas.width / rect.width - size / 2,
      (event.clientY - rect.top) * canvas.height / rect.height - size / 2);
  }
  canvas.addEventListener("pointermove", follow);
  canvas.addEventListener("pointerdown", follow);
  canvas.addEventListener("click", event => {
    if (!draft) return;
    event.stopImmediatePropagation();
    if (event.detail) follow(event);
    apply();
  }, true);
  const observe = new ResizeObserver(() => { if (draft) position(draft.x, draft.y); });
  observe.observe(canvas);
  observe.observe(cursor.parentElement);

  function close() {
    clearTimeout(timer);
    timer = draft = key = null;
    patches.length = 0;
    verse.close();
    cursor.classList.remove("pressing");
    open.disabled = true;
    showEditor(false);
  }
  close();
  return {
    beforeMount: close,
    afterMount(sceneId, format) {
      key = sceneId + "/" + format;
      size = format === "quad" ? 64 : 56;
      open.disabled = false;
      verse.mount(key, format);
      showEditor(false);
      afterCaption();
    },
    beforeCaption: restore, afterCaption, close,
    isPlacing: () => !!draft || verse.isPlacing(),
  };
}
