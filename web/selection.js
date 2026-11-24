// Store contours in image coordinates so the same shape follows the artwork
// between the studio, its thumbnails and the mounted print.
export function contourPath(points, width, height) {
  const path = new Path2D();
  if (!points.length) return path;
  path.moveTo(points[0][0] * width, points[0][1] * height);
  for (let i = 1; i < points.length; i++) path.lineTo(points[i][0] * width, points[i][1] * height);
  path.closePath();
  return path;
}

export function selectedContours(actions) {
  const start = actions.findLastIndex(action => action.tool === "clear-protection") + 1;
  return actions.slice(start).filter(action => action.tool === "protect");
}

export function contourMask(points, width, height) {
  const ctx = new OffscreenCanvas(width, height).getContext("2d", { willReadFrequently: true });
  const path = contourPath(points, width, height);
  ctx.fill(path, "evenodd");
  ctx.lineWidth = 1;
  ctx.lineJoin = "round";
  ctx.stroke(path);
  const rgba = ctx.getImageData(0, 0, width, height).data;
  const mask = new Uint8Array(width * height);
  for (let i = 0; i < mask.length; i++) mask[i] = rgba[4 * i + 3];
  return mask;
}

export function keepOriginal(candidate, original, mask) {
  const output = candidate.slice();
  if (!mask || candidate === original) return output;
  for (let i = 0; i < mask.length; i++) {
    if (!mask[i]) continue;
    const weight = mask[i] / 255;
    for (let c = i * 4; c < i * 4 + 3; c++) output[c] += (original[c] - output[c]) * weight;
  }
  return output;
}
