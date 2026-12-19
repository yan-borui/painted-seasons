import { SEASONS } from "./seasons.js?v=2";

const SERIF = '"Songti SC", "STSong", "SimSun", "Noto Serif CJK SC", serif';
const SANS = '"Microsoft YaHei", "PingFang SC", sans-serif';
const PAPER = "#f6f0df";
const panelGap = 22;

export function imageSurface(buffer, size, surface = document.createElement("canvas")) {
  if (surface.width !== size) surface.width = size;
  if (surface.height !== size) surface.height = size;
  surface.getContext("2d").putImageData(new ImageData(new Uint8ClampedArray(buffer), size, size), 0, 0);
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

function sheetMargin(format) {
  return format === "quad" ? 60 : 56;
}

// Derive placement bounds from the mounted sheet, including uploaded pictures.
export function sheetPanels(canvas, format) {
  const margin = sheetMargin(format);
  const count = format === "quad" ? SEASONS.length : 1;
  const tile = (canvas.width - margin * 2 - panelGap * (count - 1)) / count;
  return { margin, count, tile, stride: tile + panelGap };
}

// The visible preview is the export canvas. A worker buffer is needed only
// until its panel has been drawn, so all four panels can share one surface.
export function mountSheet(canvas, panels, details, bufferSize, region) {
  const quad = details.format === "quad";
  const tile = quad ? 456 : (bufferSize ?? panels[0].width);
  const margin = sheetMargin(details.format);
  canvas.width = margin * 2 + panels.length * tile + (panels.length - 1) * panelGap;
  canvas.height = margin + tile + (quad ? 169 : 140);
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = PAPER;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.strokeStyle = "#cec5aa";
  ctx.lineWidth = 1;
  ctx.strokeRect(16.5, 16.5, canvas.width - 33, canvas.height - 33);
  ctx.imageSmoothingQuality = "high";
  const scratch = bufferSize ? document.createElement("canvas") : null;
  function place(surface, index) {
    const x = margin + index * (tile + panelGap);
    ctx.drawImage(surface, x, margin, tile, tile);
    ctx.strokeStyle = "#bdb79f";
    ctx.strokeRect(x - 0.5, margin - 0.5, tile + 1, tile + 1);
    if (quad) inkText(ctx, SEASONS[index].name, x + tile / 2, margin + tile + 35, tile, 23, "center");
  }
  if (region) {
    const summer = SEASONS.findIndex(season => season.id === "summer");
    place(imageSurface(panels[summer], bufferSize, scratch), summer);
    const paint = scratch.getContext("2d");
    const width = region.right - region.left, height = region.bottom - region.top;
    // Each patch replaces this entire rectangle, including the summer pixels
    // between brush marks. All other source pixels stay on the shared canvas.
    panels.forEach((panel, index) => {
      if (index === summer) return;
      const pixels = new ImageData(new Uint8ClampedArray(panel), width, height);
      paint.putImageData(pixels, region.left, region.top);
      place(scratch, index);
    });
  } else {
    panels.forEach((panel, index) => {
      place(scratch ? imageSurface(panel, bufferSize, scratch) : panel, index);
    });
  }
  if (scratch) {
    scratch.width = 0;
    scratch.height = 0;
  }
  writeSheetCaption(canvas, details);
}

export function writeSheetCaption(canvas, { scene, title, signature, format }, showDefaultSeal = true) {
  const ctx = canvas.getContext("2d");
  const margin = sheetMargin(format);
  // Leave the painting, season labels and outer frame intact on every edit.
  const top = canvas.height - 120;
  const inset = 17;
  const width = canvas.width - 2 * inset;
  const height = canvas.height - inset - top;
  ctx.save();
  ctx.beginPath();
  ctx.rect(inset, top, width, height);
  ctx.clip();
  ctx.fillStyle = PAPER;
  ctx.fillRect(inset, top, width, height);
  const baseline = canvas.height - 70;
  const creditY = canvas.height - 40;
  const credit = `画中四时  ·  ${scene}`;
  const available = canvas.width - margin * 2;
  const signatureX = canvas.width - margin - 49;
  const lineWidth = signatureX - margin;
  const gap = 24;
  ctx.font = `40px ${SERIF}`;
  const titleWidth = ctx.measureText(title ?? "").width;
  ctx.font = `27px ${SERIF}`;
  const signatureWidth = ctx.measureText(signature ?? "").width;
  let titleY = baseline, signatureY = baseline;
  let titleSpace = lineWidth, signatureSpace = lineWidth;
  if (titleWidth > 0 && signatureWidth > 0 && titleWidth + gap + signatureWidth > lineWidth) {
    // Give the title the full first line. The signature shares the second with the scene credit.
    titleY -= 9;
    titleSpace = available;
    signatureY = creditY;
    ctx.font = `16px ${SANS}`;
    signatureSpace -= ctx.measureText(credit).width + gap;
  }
  inkText(ctx, title, margin, titleY, titleSpace, 40);
  inkText(ctx, signature, signatureX, signatureY, signatureSpace, 27, "right");
  if (showDefaultSeal) imprint(ctx, canvas.width - margin - 32, signatureY - 26);
  ctx.font = `16px ${SANS}`;
  ctx.textAlign = "left";
  ctx.fillStyle = "#687364";
  ctx.fillText(credit, margin, creditY);
  ctx.restore();
}
