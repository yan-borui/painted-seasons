// The cursor and the dipping brush share a local coordinate system. The tip
// never trails the pointer: only the upper hairs and the bamboo shaft move.
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const handle = new Image();
handle.src = new URL("./art/ink-brush.svg", import.meta.url).href;
const angle = Math.PI / 5;
const clamp = x => Math.max(0, Math.min(1, x));
const tip = "translate(-12.5%, -93.75%)"; // (16,135) on the 128 × 144 artboard

function toolCanvas(parent, dipping) {
  const canvas = document.createElement("canvas");
  canvas.className = "ink-tool";
  canvas.setAttribute("aria-hidden", "true");
  canvas.width = 256;
  canvas.height = 288;
  canvas.style.cssText = `
    position:absolute;pointer-events:none;z-index:3;height:auto;
    top:${dipping ? "50%" : "0"};left:${dipping ? "50%" : "0"};
    width:${dipping ? "min(108%, 84px)" : "clamp(69px, 7.2vw, 101px)"};
    transform:${dipping ? "" : "var(--point)"} ${tip};
    filter:drop-shadow(1px 2px 1.5px #24170c60)`;
  const ctx = canvas.getContext("2d");
  ctx.scale(2, 2);
  parent.append(canvas);
  return ctx;
}

function paint(ctx, color, diameter, load, pressure, side, along) {
  ctx.clearRect(0, 0, 128, 144);
  ctx.save();
  ctx.translate(16, 135);
  ctx.rotate(angle + pressure * .075 + side * .09);
  ctx.scale(.7 + .5 * Math.sqrt(diameter / 240), 1);
  // The bundle shortens and splays under load. Its rounded contact edge
  // always passes through (0,0), including on a direction reversal.
  const height = 23 - pressure * (5.5 + along * 1.8);
  const bend = side * (1.5 + 5 * pressure);
  const radius = 4.6 * pressure;
  const shoulder = 10 + 4 * pressure;
  ctx.beginPath();
  ctx.moveTo(bend - 6, -height - 1);
  ctx.bezierCurveTo(bend - shoulder, -height * .6, -radius - 1, -height * .4, -radius, -pressure);
  ctx.quadraticCurveTo(0, pressure, radius, -pressure);
  ctx.bezierCurveTo(radius + 1, -height * .4, bend + shoulder, -height * .6, bend + 6, -height - 1);
  ctx.closePath();
  const wash = ctx.createLinearGradient(0, -height, 0, 0);
  wash.addColorStop(0, "#a98963");
  wash.addColorStop(.18, "#fff5db");
  wash.addColorStop(.62 - .33 * load, "#dbbf92");
  wash.addColorStop(.85 - .32 * load, color);
  wash.addColorStop(1, color);
  ctx.fillStyle = wash;
  ctx.fill();
  ctx.strokeStyle = "#33291f";
  ctx.lineWidth = .9;
  ctx.stroke();
  ctx.save();
  ctx.clip();
  ctx.fillStyle = `rgba(255,245,222,${.56 * (1 - load)})`;
  ctx.fillRect(-20, -height, 40, height);
  for (const strand of [-.82, -.51, -.2, .12, .42, .76]) {
    ctx.beginPath();
    ctx.moveTo(bend + strand * 6, -height);
    ctx.quadraticCurveTo(bend * .7 + strand * shoulder, -height * .62, strand * (radius + 1), -1);
    ctx.strokeStyle = strand < 0 ? "#fffce370" : "#392c204d";
    ctx.stroke();
  }
  ctx.restore();

  // Keep the hand-drawn knots, metal bands and hanging loop from the icon.
  // Clip at the ferrule and undo the icon's rotation to fit the new hairs.
  ctx.translate(bend, 23 - height);
  if (handle.naturalWidth) {
    ctx.beginPath();
    ctx.rect(-10, -132, 20, 110);
    ctx.clip();
    ctx.rotate(-angle);
    ctx.drawImage(handle, -5, -115);
  } else {
    ctx.fillStyle = "#bb843b";
    ctx.fillRect(-5, -114, 10, 80);
    ctx.fillStyle = "#25241f";
    ctx.fillRect(-6, -35, 12, 13);
  }
  ctx.restore();
}

export function createBrush(cursor) {
  const ctx = toolCanvas(cursor, false);
  ctx.canvas.hidden = true;
  let pigment = "#b34d26", size = 88, load = .88;
  let last, frame, previousTime, pressure = 0, target = 0;
  let side = 0, along = 0, acrossSpeed = 0, axialSpeed = 0;

  function draw() {
    paint(ctx, pigment, size, load, pressure, side, along);
  }
  function wake() {
    if (!frame && !ctx.canvas.hidden) frame = requestAnimationFrame(step);
  }
  function step(now) {
    frame = 0;
    const dt = Math.min(50, now - (previousTime ?? now - 16));
    previousTime = now;
    const ease = 1 - Math.exp(-dt / 36);
    pressure += (target - pressure) * ease;
    side += (acrossSpeed - side) * ease;
    along += (axialSpeed - along) * ease;
    // Relax the hairs when the hand stops, even if still in contact.
    acrossSpeed *= Math.exp(-dt / 70);
    axialSpeed *= Math.exp(-dt / 70);
    if (!reduced.matches && Math.abs(target - pressure) + Math.abs(side) + Math.abs(along) > .005) {
      wake();
    } else {
      pressure = target;
      side = along = acrossSpeed = axialSpeed = 0;
      previousTime = null;
    }
    draw();
  }
  function set(color, diameter, strength) {
    pigment = color;
    size = diameter;
    load = clamp(strength / 100);
    if (!ctx.canvas.hidden) draw();
  }
  function move(event, down) {
    if (cursor.classList.contains("eraser")) return hide();
    target = down ? (event.pointerType === "pen" ? .18 + .82 * event.pressure : .8) : 0;
    const { clientX: x, clientY: y, timeStamp: time } = event;
    if (last && !reduced.matches) {
      const dx = x - last.x, dy = y - last.y;
      const scale = Math.max(6, (time - last.time) * .65, Math.hypot(dx, dy));
      acrossSpeed = (dx * Math.cos(angle) + dy * Math.sin(angle)) / scale;
      axialSpeed = (dx * Math.sin(angle) - dy * Math.cos(angle)) / scale;
    }
    last = { x, y, time };
    ctx.canvas.hidden = false;
    wake();
  }
  function lift() {
    target = 0;
    wake();
  }
  function hide() {
    cancelAnimationFrame(frame);
    ctx.canvas.hidden = true;
    frame = pressure = target = side = along = acrossSpeed = axialSpeed = 0;
    last = previousTime = null;
  }
  handle.addEventListener("load", wake, { once: true });
  return { set, move, lift, hide };
}

let cancelDip;
export function dipBrush(holder, color) {
  cancelDip?.();
  if (reduced.matches) return;
  const ctx = toolCanvas(holder, true);
  const ripple = document.createElement("span");
  ripple.setAttribute("aria-hidden", "true");
  ripple.style.cssText = `
    position:absolute;left:50%;top:50%;width:56%;height:33%;opacity:0;
    border:1px solid #fff7df;border-radius:50%;pointer-events:none;z-index:2`;
  holder.append(ripple);
  const start = performance.now();
  let frame;
  function finish() {
    cancelAnimationFrame(frame);
    ripple.remove();
    ctx.canvas.remove();
    cancelDip = null;
  }
  function step(now) {
    const t = clamp((now - start) / 510);
    if (t === 1 || reduced.matches || !holder.isConnected) return finish();
    const fall = clamp(1 - t / .34) ** 2;
    const rise = clamp((t - .55) / .45) ** 1.5;
    const press = Math.sin(Math.PI * clamp((t - .28) / .36));
    const stain = clamp((t - .31) / .18);
    const wave = clamp((t - .32) / .51);
    ctx.canvas.style.opacity = Math.min(1, t * 8, (1 - t) * 4);
    ctx.canvas.style.transform = `${tip} translate(${12 * fall + 7 * rise}px, ${-24 * fall - 32 * rise}px)`;
    paint(ctx, stain ? color : "#382e27", 88, stain, press, -.4 * press, 0);
    ripple.style.opacity = Math.sin(Math.PI * wave) * .8;
    ripple.style.transform = `translate(-50%,-50%) scale(${.2 + wave})`;
    frame = requestAnimationFrame(step);
  }
  cancelDip = finish;
  step(start);
}
