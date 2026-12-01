// Called by blend_figures.py with decoded RGBA samples.
import fs from "node:fs";
import path from "node:path";
import { blend, blendDirect, expand, preparePainting, StrokeMasks, gaussianPyramid, laplacianPyramid } from "../web/blend.js";
import { SceneRenderer } from "../web/preview.js";
const [dir, scene, sizeArg, option] = process.argv.slice(2), size = Number(sizeArg);
const cropsOnly = option === "--crops";
const decompositionOnly = option === "--decomposition";
const cases = {
  bridge: ["autumn", [[.13,.33],[.33,.40],[.60,.46]]],
  temple: ["winter", [[.45,.49],[.59,.45],[.78,.38]]],
  pavilion: ["spring", [[.45,.71],[.60,.73],[.84,.75]]],
};
const [season, points] = cases[scene];
const read = id => new Uint8ClampedArray(fs.readFileSync(path.join(dir, id+".rgba")));
const images = Object.fromEntries(["summer","spring","autumn","winter"].map(id=>[id,read(id)]));
const save = (name, bytes) => fs.writeFileSync(path.join(dir,name), Buffer.from(bytes.buffer,bytes.byteOffset,bytes.byteLength));

function changedPixels(first, second) {
  let count = 0;
  for (let i = 0; i < first.length; i += 4) {
    if (first[i] !== second[i] || first[i+1] !== second[i+1] ||
        first[i+2] !== second[i+2] || first[i+3] !== second[i+3]) count++;
  }
  return count;
}

function checkWriteback(delta, coverage, stage, final, stroke) {
  const summer = images.summer, ungated = new Uint8ClampedArray(3);
  let outside = 0, ungatedChanged = 0, ungatedMax = 0, paintedOutside = 0;
  for (let p = 0; p < coverage.length; p++) {
    if (coverage[p] !== 0) continue;
    outside++;
    let error = 0, actualError = 0;
    for (let c = 0; c < 3; c++) {
      const i = 4 * p + c;
      ungated[c] = summer[i] + delta[3 * p + c];
      error = Math.max(error, Math.abs(ungated[c] - summer[i]));
      actualError = Math.max(actualError, Math.abs(final[i] - summer[i]));
    }
    if (error) ungatedChanged++;
    if (actualError) paintedOutside++;
    ungatedMax = Math.max(ungatedMax, error);
  }
  const workerFrame = new SceneRenderer(images, size).render([stroke], null, "pyramid");
  return { pixels: size * size, outside_pixels: outside, raw_add_outside_changed: ungatedChanged,
    raw_add_outside_max_rgb_error: ungatedMax, final_outside_changed: paintedOutside,
    final_stage_vs_full_blend_changed_rgba_pixels: changedPixels(stage, final),
    final_stage_vs_scene_renderer_changed_rgba_pixels: changedPixels(stage, workerFrame) };
}

function saveDecomposition(painting, masks, stroke, final) {
  const summer = images.summer, autumn = images.autumn, coverage = masks.autumn;
  const inputs = { summer: laplacianPyramid(summer, size), autumn: laplacianPyramid(autumn, size),
    mask: gaussianPyramid(coverage, size, size, 1) };
  for (const [name, stack] of Object.entries(inputs)) {
    stack.forEach(({ data }, k) => {
      const band = name !== "mask" && k < stack.length - 1;
      const gain = name === "mask" ? 255 : band ? 3 : 1;
      const bias = band ? 128 : 0;
      save(name + k + ".raw", Uint8ClampedArray.from(data, v => gain * v + bias));
    });
  }

  const recon = [];
  blend(painting, masks, (k, layer) => { recon[k] = layer; });
  for (let k = recon.length - 1; k >= 0; k--) {
    // Show exactly the residuals accumulated so far on the original pixel grid.
    let field = recon[k];
    for (let finer = k - 1; finer >= 0; finer--) {
      const { width, height } = recon[finer];
      field = { width, height, data: expand(field, width, height, 3) };
    }
    const stage = summer.slice();
    for (let p = 0; p < coverage.length; p++) {
      if (coverage[p] === 0) continue;
      const edge = Math.min(1, 10 * masks.footprint[p]);
      const rgba = 4 * p, rgb = 3 * p;
      for (let c = 0; c < 3; c++) stage[rgba + c] += edge * field.data[rgb + c];
    }
    save("stage" + k + ".rgba", stage);
    save("delta" + k + ".rgb", Uint8ClampedArray.from(field.data, v => v + 128));
    if (k === 0) {
      fs.writeFileSync(path.join(dir, "reconstruction.json"),
        JSON.stringify(checkWriteback(field.data, coverage, stage, final, stroke)));
    }
  }
}

const results = [];
for (const levels of (decompositionOnly ? [5] : cropsOnly ? [0,5] : [0,3,5])) {
  const painting = levels ? preparePainting(images,size,levels) : {images,size};
  for (const softness of (cropsOnly || decompositionOnly ? [.25] : [0,.25,.55])) {
    const stroke = {points, softness, strength:1, diameter:.18, tool:"brush",season,id:1};
    const masks = new StrokeMasks(size).read([stroke]);
    const render = levels ? blend : blendDirect;
    let out = render(painting,masks);
    const ms = [];
    const repetitions = cropsOnly || decompositionOnly ? 0 : 10;
    for(let i=0;i<repetitions;i++) {
      const start = performance.now();
      out = render(painting,masks);
      ms.push(performance.now()-start);
    }
    ms.sort((a,b)=>a-b);
    const mask = masks[season], src = images.summer, dst = images[season];
    let sum=0, samples=0, outsideMax=0;
    for(let p=0;p<mask.length;p++) {
      for(let c=0;c<3;c++) {
        const j=p*4+c;
        if(mask[p]===0) outsideMax=Math.max(outsideMax,Math.abs(out[j]-src[j]));
        if(mask[p]<=.05 || mask[p]>=.95 || p%size===size-1 || p>=mask.length-size) continue;
        for(const q of [p+1,p+size]) {
          const k=q*4+c, w=(mask[p]+mask[q])/2;
          const expected=(1-w)*(src[k]-src[j])+w*(dst[k]-dst[j]);
          sum+=(out[k]-out[j]-expected)**2;
          samples++;
        }
      }
    }
    if(outsideMax || !samples) throw Error("Invalid mask support or empty boundary band");
    const timing = repetitions ? {median:(ms[4]+ms[5])/2,p95:ms[9],ms} : {};
    results.push({scene,size,levels,softness,stroke,...timing,boundaryRMSE:Math.sqrt(sum/samples),samples,outsideMax});
    if(size===768 && softness===.25) {
      save("render"+levels+".rgba",out);
      save("mask.gray",Uint8Array.from(mask,x=>Math.round(255*x)));
      if (levels === 5) save("mask.f32",mask);
    }
  }
  if (!cropsOnly && scene === "bridge" && size === 768 && levels === 5) {
    const { stroke } = results.find(row => row.levels === 5 && row.softness === .25);
    saveDecomposition(painting, new StrokeMasks(size).read([stroke]), stroke, read("render5"));
  }
}
console.log(JSON.stringify(results));
