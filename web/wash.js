// These temporary impressions never touch the drawing surface or its exported pixels.
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const unit = value => Math.min(1, Math.max(0, value));

function surface(size) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  canvas.setAttribute("aria-hidden", "true");
  canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;pointer-events:none";
  return canvas.getContext("2d");
}

// Use the same centred square as the colour plate. Darken only the shadow
// side of each contour, leaving open sky and pale mist close to bare paper.
function inkProof(image, size) {
  const ctx = surface(size);
  const w = image.naturalWidth, h = image.naturalHeight, side = Math.min(w, h);
  ctx.drawImage(image, (w - side) / 2, (h - side) / 2, side, side, 0, 0, size, size);
  const pixels = ctx.getImageData(0, 0, size, size);
  const data = pixels.data;
  const grey = new Uint8Array(size * size);
  for (let i = 0, k = 0; i < grey.length; i++, k += 4) {
    grey[i] = (54 * data[k] + 183 * data[k + 1] + 19 * data[k + 2]) >> 8;
  }
  const ink = new Uint8ClampedArray(grey.length);
  for (let i = 0; i < grey.length; i++) {
    const shade = grey[i];
    const across = i % size;
    const edge = across && across < size - 1 && i >= size && i < grey.length - size
      ? (grey[i - 1] + grey[i + 1] + grey[i - size] + grey[i + size]) / 4 - shade : 0;
    ink[i] = Math.min(204, (222 - shade) * 0.54 + Math.max(0, edge) * 2.1);
  }
  function paint(arrival, progress) {
    for (let i = 0, k = 0; i < ink.length; i++, k += 4) {
      const age = arrival ? progress - arrival[i] : 0.18;
      const depth = ink[i] * unit(age / 0.08);
      data[k] = 246 - depth;
      data[k + 1] = 240 - depth * 0.92;
      data[k + 2] = 226 - depth * 0.84;
      // The second pass lifts the veil, exposing the full-resolution wash underneath.
      data[k + 3] = 255 * unit((0.43 - age) / 0.15);
    }
    ctx.putImageData(pixels, 0, 0);
  }
  return { canvas: ctx.canvas, paint };
}

// Four overlapping sweeps, alternating direction from the hills to the water.
// The bristle pattern stays fixed rather than shimmering between frames.
function brushTimes(size) {
  const times = new Float32Array(size * size).fill(0.57);
  for (let y = 0; y < size; y++) {
    const tooth = 0.012 * Math.sin(y * 2.03) + 0.009 * Math.sin(y * 0.41);
    for (let x = 0; x < size; x++) {
      const i = y * size + x, u = x / size;
      const fibre = 0.012 * Math.sin(i * 0.63 + y * 0.12);
      const v = 4 * y / size + 0.27 * (u - 0.5) + 0.115 * Math.sin(5 * u) + fibre;
      for (let row = 0; row < 4; row++) {
        const across = Math.abs(v - row - 0.5);
        const tip = 0.09 * across * across + Math.max(0, across - 0.48) * 0.85;
        const along = row % 2 ? 1 - u : u;
        times[i] = Math.min(times[i], row * 0.115 + 0.17 * along + tip + tooth + fibre);
      }
    }
  }
  return times;
}

export function revealLandscape(picture, original) {
  if (reduced.matches || document.hidden) return () => {};
  const events = new AbortController();
  const options = { signal: events.signal, capture: true };
  let frame, layer;
  function finish() {
    events.abort();
    cancelAnimationFrame(frame);
    layer?.remove();
    layer = null;
  }
  window.addEventListener("pointerdown", finish, options);
  window.addEventListener("keydown", finish, options);
  document.addEventListener("visibilitychange", finish, options);
  reduced.addEventListener("change", finish, options);
  original.decode().then(() => {
    if (events.signal.aborted) return;
    const size = Math.min(576, original.naturalWidth);
    const proof = inkProof(original, size);
    const times = brushTimes(size);
    const start = performance.now();
    function tick(now) {
      const t = (now - start) / 1350;
      if (t >= 1) return finish();
      proof.paint(times, 0.04 + t * 0.96);
      frame = requestAnimationFrame(tick);
    }
    layer = proof.canvas;
    tick(start);
    picture.insertBefore(layer, picture.querySelector("#cursor"));
  }).catch(finish);
  return finish;
}

function brushDab(size) {
  const ctx = surface(size);
  const pixels = ctx.createImageData(size, size);
  for (let i = 0; i < size * size; i++) {
    const x = (i % size) * 2 / size - 1, y = Math.floor(i / size) * 2 / size - 1;
    const edge = 0.05 * Math.sin(x * 22 + y * 13) + 0.06 * Math.sin(i * 2.71);
    const amount = unit((0.9 - Math.hypot(x, y) + edge) / 0.42);
    pixels.data[i * 4 + 3] = 255 * amount * amount * (3 - 2 * amount);
  }
  ctx.putImageData(pixels, 0, 0);
  return ctx.canvas;
}

let dab;
export function bindInkPreview(button, image) {
  const holder = image.parentElement, size = 192;
  const ctx = surface(size);
  const layer = ctx.canvas;
  layer.hidden = true;
  holder.append(layer);
  let proof, point, touch, timer, frame, last;
  let x = 0.5, y = 0.5, radius = 0;

  function wake() {
    if (!frame) frame = requestAnimationFrame(draw);
  }
  function draw(now) {
    frame = 0;
    const full = button.matches(":focus-visible");
    if (!image.complete || !image.naturalWidth || (!full && !point && !radius)) {
      layer.hidden = true;
      return;
    }
    if (!proof) {
      try {
        const plate = inkProof(image, size);
        plate.paint();
        proof = plate.canvas;
        dab ??= brushDab(size);
      } catch {
        layer.hidden = true;
        return;
      }
    }
    const bounds = holder.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const tx = point ? unit((point.x - bounds.left) / bounds.width) : x;
    const ty = point ? unit((point.y - bounds.top) / bounds.height) : y;
    const target = point ? 0.5 : 0;
    const ease = reduced.matches ? 1 : 1 - Math.exp(-Math.min(48, now - (last ?? now - 16)) / 53);
    last = now;
    x += (tx - x) * (radius ? ease : 1);
    y += (ty - y) * (radius ? ease : 1);
    radius += (target - radius) * ease;
    if (Math.abs(radius - target) < 0.004) radius = target;
    layer.hidden = !full && !radius;
    if (layer.hidden) return;
    ctx.globalCompositeOperation = "copy";
    ctx.drawImage(proof, 0, 0);
    if (!full) {
      ctx.globalCompositeOperation = "destination-in";
      ctx.drawImage(dab, (x - radius) * size, (y - radius) * size, 2 * radius * size, 2 * radius * size);
      if (radius !== target || Math.abs(x - tx) + Math.abs(y - ty) > 0.002) wake();
    }
  }
  function leave() {
    clearTimeout(timer);
    point = touch = null;
    wake();
  }
  function follow(event) {
    if (event.pointerType === "touch") return;
    clearTimeout(timer);
    point = { x: event.clientX, y: event.clientY };
    wake();
  }
  holder.addEventListener("pointerenter", follow);
  holder.addEventListener("pointermove", follow);
  holder.addEventListener("pointerleave", event => { if (event.pointerType !== "touch") leave(); });
  holder.addEventListener("pointercancel", leave);
  holder.addEventListener("pointerdown", event => {
    if (event.pointerType === "touch") touch = { x: event.clientX, y: event.clientY };
  });
  holder.addEventListener("pointerup", event => {
    if (!touch || event.pointerType !== "touch") return;
    if (Math.hypot(event.clientX - touch.x, event.clientY - touch.y) < 9) {
      clearTimeout(timer);
      point = touch;
      timer = setTimeout(leave, 650);
      wake();
    }
    touch = null;
  });
  button.addEventListener("focus", wake);
  button.addEventListener("blur", wake);
  function reset() {
    proof = null;
    layer.hidden = true;
    if (point || button.matches(":focus-visible")) wake();
  }
  image.addEventListener("load", reset);
  image.addEventListener("error", reset);
  const reposition = () => { if (point) wake(); };
  window.addEventListener("scroll", reposition, { passive: true, capture: true });
  window.addEventListener("resize", reposition);
}
