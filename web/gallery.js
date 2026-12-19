import { createBrush } from "./brush.js?v=1";

const byId = id => document.getElementById(id);
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

// Old drafts store geometry, not timestamps. Travel at an even pace along each
// path, allowing a moment to touch down and lift between strokes.
function score(strokes) {
  let end = 0;
  return strokes.map(stroke => {
    const distance = [0];
    for (let i = 1; i < stroke.points.length; i++) {
      const [x, y] = stroke.points[i - 1], [u, v] = stroke.points[i];
      distance.push(distance[i - 1] + Math.hypot(u - x, v - y));
    }
    const length = distance.at(-1);
    const start = end + 190;
    const duration = 330 + Math.min(6500, 2150 * length);
    end = start + duration + 240;
    return { stroke, start, duration, end, distance, length };
  });
}

function pose(timeline, time) {
  const index = timeline.findIndex(item => time < item.end);
  if (index < 0) return { index: timeline.length };
  const { stroke, start, duration, distance, length } = timeline[index];
  if (time < start) return { index };
  if (time >= start + duration) return { index: index + 1 };
  const travel = Math.min(1, (time - start) / duration * 1.12) * length;
  if (travel >= length) return { index, active: stroke };
  const next = distance.findIndex(value => value > travel);
  const active = { ...stroke, points: stroke.points.slice(0, next), widths: stroke.widths?.slice(0, next) };
  // Sparse mouse events still need a continuous path. Insert a temporary end
  // point only on long segments so dense tablet strokes can reuse the prior mask.
  const span = distance[next] - distance[next - 1];
  if (span > .005 && travel > distance[next - 1]) {
    const fraction = (travel - distance[next - 1]) / span;
    const mix = (a, b) => a + (b - a) * fraction;
    const [x, y] = stroke.points[next - 1], [u, v] = stroke.points[next];
    active.points.push([mix(x, u), mix(y, v)]);
    if (active.widths) active.widths.push(mix(stroke.widths[next - 1], stroke.widths[next]));
  }
  return { index, active };
}

export function createGallery(pigments) {
  const dialog = byId("gallery");
  const paper = byId("view-painting");
  const ctx = paper.getContext("2d");
  const cursor = byId("view-brush");
  const brush = createBrush(cursor);
  const controls = byId("playback"), toggle = byId("play-toggle");
  const seek = byId("playhead"), count = byId("play-count"), rateButton = byId("play-rate");
  const notice = byId("view-status");
  let source, timeline, send, frame, previousTime, pending, idle;
  let playing = false, rate = 1, duration = 0, time = 0, requestId = 0, initialized = false;
  let rendered = -1;

  function wake() {
    clearTimeout(idle);
    dialog.classList.remove("quiet");
    // Leave paused controls visible while someone is examining a stroke.
    if ((!playing && time < duration) || notice.textContent) return;
    idle = setTimeout(() => {
      dialog.classList.add("quiet");
    }, 2600);
  }

  function hideBrush() {
    brush.hide();
    cursor.hidden = true;
  }

  function showBrush(active) {
    if (!active || reduced.matches || !playing) return hideBrush();
    const [u, v] = active.points.at(-1);
    if (u < 0 || v < 0 || u > 1 || v > 1) return hideBrush();
    const x = u * paper.clientWidth, y = v * paper.clientHeight;
    cursor.hidden = false;
    cursor.classList.toggle("eraser", active.tool === "eraser");
    cursor.style.setProperty("--point", "translate(" + x + "px, " + y + "px)");
    brush.set(pigments[active.season], active.diameter * paper.width, active.strength * 100);
    brush.move({ clientX: x, clientY: y, timeStamp: performance.now(),
      pointerType: "pen", pressure: active.widths?.at(-1) ?? .8 }, true);
  }

  function labels(n) {
    seek.value = Math.round(time);
    seek.style.setProperty("--progress", (duration ? time * 100 / duration : 100) + "%");
    count.textContent = n + " / " + timeline.length + " 笔";
    seek.setAttribute("aria-valuetext", count.textContent);
    toggle.dataset.playing = playing;
    toggle.querySelector("span").textContent = playing ? "暂停"
      : time === duration ? (rendered < 0 ? "回放" : "重播") : time === 0 ? "播放" : "继续";
    byId("show-finished").disabled = time === duration;
  }

  function release() {
    if (initialized) send({ type: "replayEnd" });
    initialized = false;
    pending = null;
    hideBrush();
  }

  function pause() {
    playing = false;
    previousTime = null;
    cancelAnimationFrame(frame);
    hideBrush();
    wake();
  }

  function finish() {
    pause();
    release();
    time = duration;
    ctx.drawImage(source, 0, 0);
    labels(timeline.length);
    wake();
  }

  function render() {
    if (time >= duration) return finish();
    const state = pose(timeline, time);
    labels(state.index + Number(!!state.active));
    if (pending || time === rendered) return;
    pending = { id: ++requestId, time, active: state.active };
    send({ type: "replay", requestId, ...state,
      strokes: initialized ? undefined : timeline.map(item => item.stroke) });
    initialized = true;
  }

  function step(now) {
    if (!playing) return;
    if (previousTime == null) previousTime = now;
    const elapsed = now - previousTime;
    // One transfer in flight. Slow renderers get more time per frame instead
    // of building a queue of obsolete frames or skipping whole strokes.
    if (!pending && elapsed >= 30) {
      time = Math.min(duration, time + Math.min(100, elapsed) * rate);
      previousTime = now;
      render();
    }
    if (playing) frame = requestAnimationFrame(step);
  }

  function play() {
    if (!duration) return;
    if (time >= duration) {
      rendered = -1;
      time = 0;
    }
    notice.textContent = "";
    playing = true;
    wake();
    render();
    frame = requestAnimationFrame(step);
  }

  function receive(data) {
    if (!dialog.open || pending?.id !== data.requestId) return;
    const requested = pending;
    pending = null;
    if (data.type === "error") {
      notice.textContent = "回放中断，已回到成画。可重新播放。";
      finish();
      return;
    }
    if (data.buffers.length) {
      const { left, top, right, bottom } = data.region ?? { left: 0, top: 0, right: data.size, bottom: data.size };
      ctx.putImageData(new ImageData(new Uint8ClampedArray(data.buffers[0]), right - left, bottom - top), left, top);
    }
    rendered = requested.time;
    if (time !== rendered) return render();
    showBrush(requested.active);
  }

  function togglePlay() {
    if (!playing) return play();
    pause();
    render();
  }
  toggle.addEventListener("click", togglePlay);
  seek.addEventListener("input", () => {
    pause();
    time = Number(seek.value);
    render();
    wake();
  });
  rateButton.addEventListener("click", () => {
    rate = rate === 1 ? 2 : rate === 2 ? .5 : 1;
    rateButton.textContent = rate + "×";
    rateButton.setAttribute("aria-label", "当前速度 " + rate + " 倍，切换回放速度");
  });
  byId("show-finished").addEventListener("click", finish);
  dialog.addEventListener("keydown", event => {
    wake();
    if (event.code === "Space" && duration && !event.target.closest("#play-rate, #show-finished")) {
      event.preventDefault();
      if (!event.repeat) togglePlay();
    }
  });
  for (const name of ["pointermove", "pointerdown", "focusin"]) dialog.addEventListener(name, wake);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && playing) togglePlay();
  });
  let lastTap;
  paper.addEventListener("click", event => {
    if (lastTap && event.timeStamp - lastTap.timeStamp < 400
        && Math.hypot(event.clientX - lastTap.clientX, event.clientY - lastTap.clientY) < 16) {
      dialog.close();
    } else lastTap = event;
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    pause();
    release();
    clearTimeout(idle);
    paper.width = paper.height = 0;
    lastTap = timeline = send = source = null;
  });

  function open(canvas, name, strokes, post, autoplay) {
    if (dialog.open) return;
    source = canvas;
    send = post;
    timeline = score(strokes);
    duration = Math.round(timeline.at(-1)?.end ?? 0);
    rendered = -1;
    time = duration;
    seek.max = duration;
    controls.hidden = !duration;
    notice.textContent = "";
    byId("gallery-title").textContent = name;
    paper.width = canvas.width;
    paper.height = canvas.height;
    ctx.drawImage(canvas, 0, 0);
    dialog.showModal();
    if (autoplay && duration) play();
    else {
      labels(strokes.length);
      wake();
    }
  }
  return { open, receive, close: () => { if (dialog.open) dialog.close(); } };
}
