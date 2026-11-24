import { SEASONS } from "./seasons.js?protocol=2";

const SERIF = '"Songti SC", "STSong", "SimSun", "Noto Serif CJK SC", serif';
const SANS = '"Microsoft YaHei", "PingFang SC", sans-serif';

export function imageSurface(buffer, width, height) {
  const surface = document.createElement("canvas");
  surface.width = width;
  surface.height = height;
  surface.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(buffer), width, height), 0, 0);
  return surface;
}

function inkText(ctx, text, x, y, width, fontSize, align = "left") {
  if (!text) return;
  ctx.textAlign = align;
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = "#2e3a30";
  ctx.font = `${fontSize}px ${SERIF}`;
  const measured = ctx.measureText(text).width;
  if (measured > width) ctx.font = `${fontSize * width / measured}px ${SERIF}`;
  ctx.fillText(text, x, y);
}

function imprint(ctx, x, y) {
  ctx.fillStyle = "#914931";
  ctx.fillRect(x, y, 32, 34);
  ctx.strokeStyle = "#f5e9d0";
  ctx.lineWidth = 1;
  ctx.strokeRect(x + 3, y + 3, 26, 28);
  ctx.fillStyle = "#fcf1d8";
  ctx.textAlign = "center";
  ctx.font = `20px ${SERIF}`;
  ctx.fillText("時", x + 16, y + 24);
}

// The visible preview is the actual export canvas. Text, framing and season
// labels are added here after the same worker that renders the painting.
export function mountSheet(canvas, surfaces, { scene, title, signature, format, imported }) {
  const quad = format === "quad";
  const { width, height } = surfaces[0];
  const scale = quad ? 456 / Math.max(width, height) : 1;
  const tileWidth = Math.max(1, Math.round(width * scale));
  const tileHeight = Math.max(1, Math.round(height * scale));
  const cellWidth = Math.max(quad ? 80 : 360, tileWidth);
  const margin = quad ? 60 : 56;
  const gap = 22;
  canvas.width = margin * 2 + surfaces.length * cellWidth + (surfaces.length - 1) * gap;
  canvas.height = margin + tileHeight + (quad ? 169 : 140);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#f6f0df";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.strokeStyle = "#cec5aa";
  ctx.lineWidth = 1;
  ctx.strokeRect(16.5, 16.5, canvas.width - 33, canvas.height - 33);
  ctx.imageSmoothingQuality = "high";
  surfaces.forEach((surface, index) => {
    const x = margin + index * (cellWidth + gap) + Math.floor((cellWidth - tileWidth) / 2);
    ctx.clearRect(x, margin, tileWidth, tileHeight);
    ctx.drawImage(surface, x, margin, tileWidth, tileHeight);
    ctx.strokeStyle = "#bdb79f";
    ctx.strokeRect(x - 0.5, margin - 0.5, tileWidth + 1, tileHeight + 1);
    if (quad) {
      const label = imported ? SEASONS[index].tint : SEASONS[index].name;
      inkText(ctx, label, x + tileWidth / 2, margin + tileHeight + 35, cellWidth, 23, "center");
    }
  });
  const baseline = canvas.height - 70;
  const available = canvas.width - margin * 2;
  inkText(ctx, title, margin, baseline, available * 0.58, 40);
  inkText(ctx, signature, canvas.width - margin - 49, baseline, available * 0.30, 27, "right");
  imprint(ctx, canvas.width - margin - 32, baseline - 26);
  ctx.font = `16px ${SANS}`;
  ctx.textAlign = "left";
  ctx.fillStyle = "#687364";
  ctx.fillText(`画中四时  ·  ${scene}`, margin, canvas.height - 40, available);
}
