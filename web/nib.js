// Record the width at each accepted point, so playback and drafts do not
// depend on the original pointer device, the viewport or the playback speed.
export function trackNib(stroke, down, size) {
  const { points, widths } = stroke;
  const pen = down.pointerType === "pen";
  const pressure = event => .2 + .8 * Math.sqrt(event.pressure);
  let width = pen && down.pressure > 0 ? pressure(down) : 1;
  if (widths) widths[0] = width;
  let time = down.timeStamp;

  return (point, event) => {
    const last = points.at(-1);
    const distance = Math.hypot(point[0] - last[0], point[1] - last[1]);
    if (distance * size < .45) return;
    if (widths) {
      // One canvas width per second is a brisk sweep. Smooth over distance
      // so that a stream of tiny coalesced samples doesn't pinch the line.
      const speed = 1000 * distance / Math.max(1, event.timeStamp - time);
      const lift = speed * speed / (1 + speed * speed);
      const target = pen ? (event.pressure > 0 ? pressure(event) * (1 - .14 * lift) : width)
        : 1 - .56 * lift;
      const ease = 1 - Math.exp(-distance / Math.max(4 / size, stroke.diameter * .18));
      width += (target - width) * ease;
      widths.push(Math.round(width * 1000) / 1000);
      time = event.timeStamp;
    }
    points.push(point);
  };
}
