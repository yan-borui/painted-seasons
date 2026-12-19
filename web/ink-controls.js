// A short lacquer ferrule and a loaded tuft. The point touches the swatch.
const nib = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 18 24">
  <defs>
    <linearGradient id="hair" x2=".1" y2="1">
      <stop stop-color="#b69c71"/><stop offset=".28" stop-color="#fff3d2"/>
      <stop offset=".53" stop-color="#978669"/><stop offset=".8" stop-color="#203430"/>
    </linearGradient>
  </defs>
  <path d="M3 3Q3 1 5 1H13Q15 1 15 3V10Q15 16 9 23Q3 16 3 10Z"
    fill="#203430" stroke="#fffdf4" stroke-width="1.8"/>
  <path d="M4.6 9H13.4Q14 14 9 21Q4 14 4.6 9Z" fill="url(#hair)"/>
  <path d="M6 9Q6 13 8 16M11 9L10 14" fill="none" stroke="#746548" stroke-width=".7"/>
  <path d="M6 2V7" stroke="#62867b" stroke-width="1.6"/>
  <path d="M4 6H14" stroke="#d8b469" stroke-width="1.6"/>
</svg>`;

const clamp = x => Math.max(0, Math.min(1, x));
function smooth(x) {
  const t = clamp(x);
  return t * t * (3 - 2 * t);
}

// Draw once in paper coordinates. Each hair leaves a streak and breaks off
// at a slightly different point. Recolouring keeps the same grain and edges.
function makeStroke(input, index) {
  const canvas = document.createElement("canvas");
  canvas.width = 960;
  canvas.height = 90;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const pixels = ctx.createImageData(canvas.width, canvas.height);
  let seed = 67 + index;
  const random = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  const hairs = Array.from({ length: 52 }, () => ({
    start: random() ** 2 * 6, end: random() ** 3 * 12, gap: random() ** 5,
  }));
  for (let x = 0; x < canvas.width; x++) {
    const t = x / (canvas.width - 1);
    const sway = .86 * Math.sin(t * 5 + index) + .36 * Math.sin(t * 11 - index);
    const width = input.id === "diameter" ? .68 + 6.6 * t ** 1.2 : 4.6 + .45 * index;
    const radius = width * (1 + .07 * Math.sin(t * 13 + index) + .025 * Math.sin(t * 31));
    const feather = input.id === "softness" ? .28 + 9.2 * t ** 1.6 : .42;
    const load = input.id === "strength" ? .19 + .81 * t : .9;
    for (let y = 0; y < canvas.height; y++) {
      const dy = y / 3 - 15 - sway;
      const grain = random();
      const edge = radius - Math.abs(dy) + .85 * (grain - .5);
      if (edge < -feather) continue;
      const strand = clamp(.5 + .48 * dy / radius);
      const hair = hairs[Math.round(strand * (hairs.length - 1))];
      const start = x / 3 - hair.start - 2 * strand;
      const end = (canvas.width - x) / 3 - hair.end - 6 * (1 - strand);
      const shape = smooth(.5 + edge / (2 * feather)) * smooth(Math.min(start, end) / 3);
      const density = load * (.83 + .17 * grain - .42 * hair.gap);
      pixels.data[(y * canvas.width + x) * 4 + 3] = 255 * shape * density;
    }
  }
  ctx.putImageData(pixels, 0, 0);
  ctx.globalCompositeOperation = "source-in";
  canvas.className = "ink-stroke";
  canvas.setAttribute("aria-hidden", "true");
  input.style.setProperty("--ink-nib", `url("data:image/svg+xml,${encodeURIComponent(nib)}")`);
  input.before(canvas);
  return ctx;
}

let strokes, previous;
export function paintControls(pigment, tool) {
  // Snow needs a blue-grey shadow to read on ivory paper.
  const ink = tool === "eraser" ? "#6d746c" : pigment === "#e3eff5" ? "#587e92" : pigment;
  if (previous === ink) return;
  strokes ??= Array.from(document.querySelectorAll('.brush-section input[type="range"]'), makeStroke).filter(Boolean);
  for (const ctx of strokes) {
    ctx.fillStyle = ink;
    ctx.fillRect(0, 0, ctx.canvas.width, ctx.canvas.height);
  }
  previous = ink;
}
