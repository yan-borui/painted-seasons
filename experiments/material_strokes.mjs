// Render the four-panel artwork before the sheet scales and frames its panels.
import fs from "node:fs";
import nodePath from "node:path";
import { StrokeMasks } from "../web/blend.js";
import { SceneRenderer } from "../web/preview.js";
import { SEASONS } from "../web/seasons.js";

const folder = process.argv[2];
const { size, stroke } = JSON.parse(fs.readFileSync(nodePath.join(folder, "stroke.json"), "utf8"));
const images = Object.fromEntries(SEASONS.map(({ id }) => [
  id, new Uint8ClampedArray(fs.readFileSync(nodePath.join(folder, id + ".rgba"))),
]));
const panels = new SceneRenderer(images, size).quad([stroke]);
SEASONS.forEach(({ id }, index) => {
  fs.writeFileSync(nodePath.join(folder, "paint-" + id + ".rgba"), panels[index]);
});
const coverage = new StrokeMasks(size).read([stroke]).coverage;
fs.writeFileSync(nodePath.join(folder, "coverage.f32"), Buffer.from(coverage.buffer, coverage.byteOffset, coverage.byteLength));
