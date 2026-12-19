// These canvases are temporary siblings. Neither the drawing nor the PNG is animated.
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const playing = new WeakMap();
const idle = () => {};

function play(target, layer, duration, draw) {
  const events = new AbortController();
  const options = { capture: true, passive: true, signal: events.signal };
  let frame;
  function finish() {
    if (events.signal.aborted) return;
    events.abort();
    cancelAnimationFrame(frame);
    playing.delete(target);
    layer.remove();
    layer.width = layer.height = 0;
    draw = null; // Release the old leaf even if the caller keeps finish().
  }
  for (const name of ["pointerdown", "keydown", "resize", "wheel", "pagehide"]) {
    window.addEventListener(name, finish, options);
  }
  document.addEventListener("visibilitychange", finish, options);
  reduced.addEventListener("change", finish, options);
  layer.setAttribute("aria-hidden", "true");
  layer.style.position = "absolute";
  layer.style.pointerEvents = "none";
  target.after(layer);
  playing.set(target, finish);
  const start = performance.now();
  function tick(now) {
    const t = Math.max(0, (now - start) / duration);
    if (t >= 1 || !target.isConnected || !target.width) return finish();
    draw(1 - (1 - t) ** 2);
    frame = requestAnimationFrame(tick);
  }
  tick(start);
  return finish;
}

function wash(ctx, start, end, colors) {
  const gradient = ctx.createLinearGradient(start, 0, end, 0);
  colors.forEach((color, i) => gradient.addColorStop(i / (colors.length - 1), color));
  return gradient;
}

export function turnLeaf(picture, painting, original, direction) {
  playing.get(painting)?.();
  if (reduced.matches || document.hidden || !painting.width || !picture.clientWidth) return idle;
  const leaf = document.createElement("canvas");
  const layer = document.createElement("canvas");
  const size = painting.width;
  leaf.width = leaf.height = layer.width = layer.height = size;
  layer.style.cssText = "inset:0;width:100%;height:100%";
  const page = leaf.getContext("2d");
  const ctx = layer.getContext("2d");
  if (!page || !ctx) return idle;
  // Mirror both coordinate systems so the artwork always stays registered.
  for (const surface of [page, ctx]) {
    surface.scale(size, size);
    if (direction < 0) surface.transform(-1, 0, 0, 1, 1, 0);
  }
  if (original.complete && original.naturalWidth) page.drawImage(original, 0, 0, 1, 1);
  if (!picture.classList.contains("comparing")) page.drawImage(painting, 0, 0, 1, 1);

  return play(painting, layer, 600, progress => {
    ctx.clearRect(0, 0, 1, 1);
    const lift = Math.sin(Math.PI * progress);
    const slope = .22 * lift;
    const top = 1 - progress + slope / 2;
    const curl = Math.min(.24 * lift, 1 - top);
    // Work in coordinates along the slanted fold, undoing the shear for the ink.
    ctx.save();
    ctx.transform(1, 0, -slope, 1, top, 0);
    ctx.fillStyle = wash(ctx, 0, .12 * lift, ["#281b1159", "#38240e19", "#38240e00"]);
    ctx.fillRect(0, 0, .12 * lift, 1);
    ctx.beginPath();
    ctx.rect(-2, 0, 2, 1);
    ctx.clip();
    ctx.save();
    ctx.transform(1, 0, slope, 1, -top, 0);
    ctx.drawImage(leaf, 0, 0, 1, 1);
    ctx.restore();
    if (curl > 0) {
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.quadraticCurveTo(-curl * .4, 0, -curl * .74, curl * .22);
      ctx.quadraticCurveTo(-curl * 1.08, .51, -curl, 1 - curl * .14);
      ctx.quadraticCurveTo(-curl * .4, 1, 0, 1);
      ctx.closePath();
      ctx.save();
      ctx.shadowBlur = size * .02 * lift;
      ctx.shadowOffsetX = -Math.sign(direction) * size * .008 * lift;
      ctx.shadowColor = "#33200e70";
      ctx.fillStyle = wash(ctx, -curl, 0, ["#eee5d0", "#e6dac0", "#f6efde", "#fffdf4", "#d7c6a6"]);
      ctx.fill();
      ctx.restore();
      // The same marks show faintly through the back of the folded paper.
      ctx.clip();
      ctx.globalAlpha = .12;
      ctx.scale(-1, 1);
      ctx.transform(1, 0, slope, 1, -top, 0);
      ctx.drawImage(leaf, 0, 0, 1, 1);
    }
    ctx.restore();
  });
}

export function mountScroll(canvas) {
  playing.get(canvas)?.();
  if (reduced.matches || document.hidden || !canvas.width || !canvas.offsetWidth) return idle;
  const width = canvas.offsetWidth, height = canvas.offsetHeight;
  const cloth = getComputedStyle(canvas.parentElement).backgroundColor;
  const pad = 10, ratio = Math.min(2, window.devicePixelRatio || 1);
  const layer = document.createElement("canvas");
  const w = width + 2 * pad, h = height + 2 * pad;
  layer.width = Math.ceil(w * ratio);
  layer.height = Math.ceil(h * ratio);
  layer.style.cssText = `left:${canvas.offsetLeft - pad}px;top:${canvas.offsetTop - pad}px;width:${w}px;height:${h}px`;
  const ctx = layer.getContext("2d");
  if (!ctx) return idle;
  ctx.scale(ratio, ratio);
  ctx.translate(pad, pad);
  return play(canvas, layer, 620, progress => {
    ctx.clearRect(-pad, -pad, w, h);
    const remaining = 1 - progress;
    const radius = Math.min(width * .03, 14) * Math.sqrt(remaining);
    const x = width * .44 * remaining;
    // Move the paper rolls apart over the full-size image. The shafts stay centred.
    for (const side of [1, -1]) {
      ctx.save();
      if (side < 0) ctx.transform(-1, 0, 0, 1, width, 0);
      ctx.globalAlpha = Math.min(1, remaining * 15);
      ctx.fillStyle = cloth;
      ctx.fillRect(-pad, -pad, x + pad, h);
      ctx.translate(x, 0);
      ctx.fillStyle = wash(ctx, -2 * radius, 2 * radius, ["#18120500", "#18120575", "#18120500"]);
      ctx.fillRect(-2 * radius, 0, 4 * radius, height);
      ctx.fillStyle = wash(ctx, -radius / 2, radius / 2, ["#392413", "#be9053", "#382414"]);
      ctx.fillRect(-radius / 2, -5, radius, height + 10);
      ctx.fillStyle = wash(ctx, -radius, radius, ["#a6906c", "#f4ebd6", "#fffcf2", "#e6d8ba", "#a49172"]);
      ctx.fillRect(-radius, 0, 2 * radius, height);
      ctx.restore();
    }
  });
}
