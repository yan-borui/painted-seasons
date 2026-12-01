"""Exercise the static studio in installed Windows Edge via its debugging protocol."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import date
import functools
import io
import json
import math
import os
import platform
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import websocket
from PIL import Image, ImageChops, ImageStat

HERE = Path(__file__).resolve().parent
EVIDENCE = Path(os.environ.get("STUDIO_VERIFY_DIR", HERE))
FIG = EVIDENCE / "figures"


def until(f, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = f()
        if result:
            return result
        time.sleep(0.12)
    raise TimeoutError(str(f))


class Page:
    def __init__(self, url):
        self.ws = websocket.create_connection(url, suppress_origin=True, timeout=30)
        self.errors = []
        self.seq = 0

    def call(self, method, **params):
        self.seq += 1
        self.ws.send(json.dumps(dict(id=self.seq, method=method, params=params)))
        while True:
            reply = json.loads(self.ws.recv())
            event = reply.get("method")
            if event == "Runtime.exceptionThrown" or (
                event == "Runtime.consoleAPICalled"
                and reply["params"]["type"] == "error"
            ):
                self.errors.append(reply["params"])
            if reply.get("id") == self.seq:
                if "error" in reply:
                    raise RuntimeError(reply)
                return reply["result"]

    def js(self, expr):
        result = self.call(
            "Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True
        )
        if "exceptionDetails" in result:
            raise RuntimeError(result)
        return result["result"].get("value")

    def click(self, selector):
        self.js(f"document.querySelector({json.dumps(selector)}).click()")

    def replace_text(self, selector, text):
        element = f"document.querySelector({json.dumps(selector)})"
        self.js(f"{element}.focus(); {element}.select()")
        self.call("Input.insertText", text=text)

    def ready(self):
        try:
            until(
                lambda: self.js(
                    "document.querySelector('#painting')?.getAttribute('aria-busy')==='false' && !document.querySelector('#mode').disabled"
                )
            )
        except TimeoutError as error:
            status = self.js("document.querySelector('#status')?.textContent")
            raise TimeoutError(
                f"Canvas did not become ready. Visible status: {status}"
            ) from error

    def snap(self, name):
        png = self.call("Page.captureScreenshot", format="png")
        (FIG / f"verify_{name}.png").write_bytes(base64.b64decode(png["data"]))

    def painting(self):
        data = self.js("document.querySelector('#painting').toDataURL()").split(",", 1)[
            1
        ]
        with Image.open(io.BytesIO(base64.b64decode(data))) as im:
            return im.convert("RGB")


def pixel_error(held, settled):
    diff = ImageChops.difference(held, settled)
    r, g, b = diff.split()
    largest = ImageChops.lighter(ImageChops.lighter(r, g), b)
    pixels = diff.width * diff.height
    return dict(
        pixels=pixels,
        changed=pixels - largest.histogram()[0],
        max_channel_error=largest.getextrema()[1],
        rgb_rmse=math.sqrt(sum(ImageStat.Stat(diff).sum2) / (3 * pixels)),
    )


UNIT = """(async()=>{
 const {blend,blendDirect,preparePainting,StrokeMasks}=await import('./blend.js');
 const images={};
 for(const id of ['spring','summer','autumn','winter']){
   const bmp=await createImageBitmap(await (await fetch('./art/bridge/'+id+'.webp')).blob());
   const c=new OffscreenCanvas(768,768),ctx=c.getContext('2d'); ctx.drawImage(bmp,0,0); bmp.close();
   images[id]=ctx.getImageData(0,0,768,768).data;
 }
 const p=preparePainting(images,768), cache=new StrokeMasks(768);
 const same=(x,y)=>x.every((v,i)=>v===y[i]);
 const stroke={id:1,tool:'brush',season:'autumn',points:[[.4,.4]],strength:1,softness:.25,diameter:.15};
 const empty=same(blend(p,cache.read([])),images.summer);
 const weights=cache.read([stroke]);let finite=true;
 const output=blend(p,weights,(k,layer)=>{finite &&= layer.data.every(Number.isFinite)});
 const different=!same(output,blendDirect(p,weights));
 const strength=.05;
 const weak=blend(p,cache.read([{...stroke,id:3,strength}]));
 let channels=0, maxError=0;
 for(let i=0;i<output.length;i++){
   if(i%4===3 || output[i]===0 || output[i]===255 || output[i]===images.summer[i]) continue;
   const expected=images.summer[i]+strength*(output[i]-images.summer[i]);
   maxError=Math.max(maxError,Math.abs(weak[i]-expected));
   channels++;
 }
 // Each byte is rounded. The full-strength reference contributes at most another 0.05 * 0.5.
 const tolerance=.526;
 const lowStrength=channels>0 && maxError<=tolerance;
 const erased=cache.read([stroke,{...stroke,id:2,tool:'eraser',diameter:.4,softness:0}]);
 return {checks:{empty,different,lowStrength,range:finite&&output.every(x=>x>=0&&x<=255),
                 erased:same(blend(p,erased),images.summer)},
         response:{strength,channels,maxError,tolerance}};
})()"""


class ProcessCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in (
            "peak_ws",
            "ws",
            "peak_pool",
            "pool",
            "peak_nonpaged",
            "nonpaged",
            "page",
            "peak_page",
            "private",
        )
    ]


class ProcessCountersEx2(ProcessCounters):
    _fields_ = [("private_ws", ctypes.c_size_t), ("shared_commit", ctypes.c_uint64)]


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_uint64)
        for name in (
            "total",
            "available",
            "total_commit",
            "available_commit",
            "total_virtual",
            "available_virtual",
            "extended",
        )
    ]


def physical_memory():
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ctypes.WinError()
    return {
        name + "_mib": round(getattr(status, name) / 2**20, 1)
        for name in ("total", "available")
    }


def edge_memory(browser, *, private_working_set=False):
    """Read Win32 counters only for processes reported by this Edge instance."""

    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    query = ctypes.windll.psapi.GetProcessMemoryInfo
    counters_type = ProcessCountersEx2 if private_working_set else ProcessCounters
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(counters_type), wintypes.DWORD]
    groups, missed = {}, []
    for item in browser.call("SystemInfo.getProcessInfo")["processInfo"]:
        handle = kernel.OpenProcess(0x410, False, item["id"])
        if not handle:
            missed.append(item["type"])
            continue
        try:
            counters = counters_type()
            counters.cb = ctypes.sizeof(counters)
            if not query(handle, ctypes.byref(counters), counters.cb):
                missed.append(item["type"])
                continue
            group = groups.setdefault(item["type"], [0, 0, 0, 0])
            group[0] += 1
            group[1] += counters.private
            group[2] += counters.ws
            if private_working_set:
                group[3] += counters.private_ws
        finally:
            kernel.CloseHandle(handle)

    def in_mib(count, private, working_set, private_ws):
        result = dict(
            processes=count,
            private_mib=round(private / 2**20, 1),
            working_set_sum_mib=round(working_set / 2**20, 1),
        )
        if private_working_set:
            result["private_working_set_mib"] = round(private_ws / 2**20, 1)
        return result

    if not groups:
        raise RuntimeError(f"No readable Edge process counters: {missed}")
    totals = in_mib(*(sum(column) for column in zip(*groups.values())))
    return dict(
        **totals, missed=missed, by_type={k: in_mib(*v) for k, v in groups.items()}
    )


def private_mib(browser):
    return edge_memory(browser)["private_mib"]


SHORT_STROKES = ((0.28, 0.36), (0.43, 0.43))


def short_stroke(page, x, y, *, read_held=False, settle_press=False):
    rect = page.js(
        "document.querySelector('#painting').getBoundingClientRect().toJSON()"
    )
    point = dict(x=rect["x"] + x * rect["width"], y=rect["y"] + y * rect["height"])
    hit = page.js(f"document.elementFromPoint({point['x']},{point['y']})?.id")
    assert hit == "painting", (rect, point, hit)
    page.call(
        "Input.dispatchMouseEvent",
        type="mousePressed",
        button="left",
        buttons=1,
        clickCount=1,
        **point,
    )
    if settle_press:
        page.ready()
    point["x"] += 30
    page.call("Input.dispatchMouseEvent", type="mouseMoved", buttons=1, **point)
    page.ready()
    held = page.painting() if read_held else None
    page.call(
        "Input.dispatchMouseEvent",
        type="mouseReleased",
        button="left",
        clickCount=1,
        **point,
    )
    page.ready()
    return held


def undo_shortcut(page):
    page.call(
        "Input.dispatchKeyEvent",
        type="keyDown",
        key="z",
        code="KeyZ",
        modifiers=2,
        windowsVirtualKeyCode=90,
    )
    page.call("Input.dispatchKeyEvent", type="keyUp", key="z", code="KeyZ")
    page.ready()


def measure_demo_memory(page, browser, url, download):
    """Observe a clean normal session from Windows while the studio runs uninstrumented."""
    page.call("Runtime.enable")
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1440,
        height=980,
        deviceScaleFactor=1,
        mobile=False,
    )
    page.call(
        "Browser.setDownloadBehavior", behavior="allow", downloadPath=str(download)
    )
    start = time.perf_counter()
    samples = []
    lock = threading.Lock()
    stop = threading.Event()
    current = "blank"

    def capture(kind):
        # The lock serializes the browser CDP socket and the phase name.
        begin = time.perf_counter()
        counters = edge_memory(browser, private_working_set=True)
        available = physical_memory()["available_mib"]
        end = time.perf_counter()
        samples.append(
            dict(
                phase=current,
                kind=kind,
                t_ms=round(((begin + end) / 2 - start) * 1000, 1),
                read_ms=round((end - begin) * 1000, 1),
                available_physical_mib=available,
                **counters,
            )
        )

    def observe():
        while not stop.wait(0.2):
            with lock:
                capture("periodic")

    @contextmanager
    def phase(name):
        nonlocal current
        with lock:
            current = name
        yield
        with lock:
            capture("end")

    count = lambda: page.js("document.querySelector('#stroke-count').textContent")
    files = {}
    with lock:
        capture("end")
    with ThreadPoolExecutor(max_workers=1) as observer:
        background = observer.submit(observe)
        try:
            with phase("open_bridge"):
                page.call("Page.navigate", url=url)
                page.ready()
            with phase("paint_two"):
                for x, y in SHORT_STROKES:
                    short_stroke(page, x, y)
                assert count() == "2 笔"
            with phase("compare_modes"):
                for _ in range(2):
                    page.click("#mode")
                    page.ready()
            with phase("undo"):
                undo_shortcut(page)
                assert count() == "1 笔"
            for name, selector, suffix in (
                ("single", "#export-open", "画笺"),
                ("quad", '[value="quad"]', "四季四联"),
            ):
                with phase(name + "_layout"):
                    page.click(selector)
                    until(
                        lambda: page.js("!document.querySelector('#download').disabled")
                    )
                with phase(name + "_download"):
                    page.click("#download")
                    files[name] = download / f"江南溪桥-{suffix}.png"
                    until(files[name].is_file)
            with phase("close_sheet"):
                page.click("#export-dialog .close-dialog")
                until(
                    lambda: page.js(
                        "document.querySelector('#print-preview').width === 0"
                    )
                )
            for cycle in (1, 2):
                for scene in ("temple", "pavilion", "bridge"):
                    with phase(f"cycle_{cycle}_{scene}"):
                        page.click(f'#scenes [data-id="{scene}"]')
                        page.ready()
                assert count() == "1 笔"
            with phase("idle_2s"):
                time.sleep(2)
        finally:
            stop.set()
            background.result()

    # Decode the actual downloads in Python, outside the browser and after sampling.
    downloads = {}
    for name, expected in (("single", (880, 964)), ("quad", (2010, 685))):
        with Image.open(files[name]) as im:
            im.load()
            assert im.format == "PNG" and im.size == expected, (im.format, im.size)
            downloads[name] = dict(pixels=im.size, bytes=files[name].stat().st_size)
    page.js("document.readyState")  # Drain outstanding exception events.
    assert not page.errors, page.errors
    # Keep the process-type breakdown at each maximum and tree totals throughout.
    highs = {}
    for metric in ("private_mib", "private_working_set_mib", "working_set_sum_mib"):
        i = max(range(len(samples)), key=lambda n: samples[n][metric])
        highs[metric] = dict(sample_index=i, by_type=samples[i]["by_type"])
    for sample in samples:
        del sample["by_type"]
    return dict(downloads=downloads, errors=page.errors, highs=highs, samples=samples)


def sheet_view(page):
    return page.js("""(() => {
        const canvas = document.querySelector('#print-preview');
        const rect = canvas.getBoundingClientRect();
        const mat = document.querySelector('#preview-mat');
        const area = mat.getBoundingClientRect();
        const download = document.querySelector('#download');
        const button = download.getBoundingClientRect();
        return {
            viewport: [innerWidth, innerHeight],
            native: [canvas.width, canvas.height],
            display: [rect.width, rect.height],
            origin: [rect.x, rect.y],
            scroll: [mat.scrollLeft, mat.scrollTop],
            visible_area: [area.x, area.y, mat.clientWidth, mat.clientHeight],
            download_visible: document.elementFromPoint(button.x + button.width/2, button.y + button.height/2)?.closest('#download') === download,
        };
    })()""")


def inspect_narrow_sheet(page, layout):
    overview = sheet_view(page)
    page.snap(f"mobile_{layout}")
    observed = {"overview": overview}
    if not page.js("!!document.querySelector('#preview-scale')"):
        return observed  # Archived studios only offered the fitted preview.

    if layout == "single":
        page.click("#preview-scale")
    else:
        # Centre of the fourth 456 px painting in the downloaded quadriptych.
        x, y = 60 + 3 * (456 + 22) + 228, 60 + 228
        w, h = overview["native"]
        cx, cy = overview["origin"]
        dw, dh = overview["display"]
        click = dict(x=cx + dw * x / w, y=cy + dh * y / h)
        for kind in ["mousePressed", "mouseReleased"]:
            page.call(
                "Input.dispatchMouseEvent",
                type=kind,
                button="left",
                clickCount=1,
                **click,
            )
        observed["target_png_xy"] = [x, y]

    detail = observed["detail"] = sheet_view(page)
    assert detail["display"] == overview["native"], detail
    if layout == "single":
        page.click("#preview-scale")
    else:
        left, top, width, height = detail["visible_area"]
        target_x, target_y = detail["origin"][0] + x, detail["origin"][1] + y
        assert left <= target_x < left + width and top <= target_y < top + height, (
            detail
        )
        page.snap("mobile_quad_detail")
        for key_event in ["rawKeyDown", "keyUp"]:
            page.call(
                "Input.dispatchKeyEvent",
                type=key_event,
                key="Escape",
                code="Escape",
                windowsVirtualKeyCode=27,
            )

    restored = observed["restored"] = sheet_view(page)
    assert (
        restored["download_visible"] and restored["display"] == overview["display"]
    ), restored
    return observed


def verify_sheet_titles(page, download):
    bridge_titles = {"single": "溪桥秋意", "quad": "一溪四时"}
    field = "document.querySelector('#inscription')"
    named = download / "inscribed"
    long_names = download / "long-inscriptions"
    named.mkdir()
    long_names.mkdir()
    narrow = {}

    page.click("#export-open")
    for layout, title in bridge_titles.items():
        page.click(f'[name="format"][value="{layout}"]')
        until(lambda: page.js("!document.querySelector('#download').disabled"))
        narrow[layout] = inspect_narrow_sheet(page, layout)
        suffix = "画笺" if layout == "single" else "四季四联"
        filename = f"江南溪桥-{suffix}.png"
        page.replace_text(
            "#inscription",
            "江南溪桥四时图记，桥畔春花初放，两岸秋叶渐红，远山初雪映一溪碧水",
        )
        page.replace_text(
            "#signature", "写于初冬午后，记溪桥春花秋叶与远山薄雪，谨赠曾同游的朋友"
        )
        page.call(
            "Browser.setDownloadBehavior",
            behavior="allow",
            downloadPath=str(long_names),
        )
        page.click("#download")
        long_sheet = long_names / filename
        until(long_sheet.is_file)
        with (
            Image.open(long_sheet) as inked,
            Image.open(FIG / f"verify_{layout}.png") as plain,
        ):
            width, height = plain.size
            # The long signature occupies the lower line between the scene name and seal.
            lower_line = (width // 3, height - 58, width - 130, height - 19)
            lower_ink = ImageChops.difference(
                inked.crop(lower_line).convert("RGB"),
                plain.crop(lower_line).convert("RGB"),
            )
            assert lower_ink.getbbox(), (
                f"Long {layout} signature missing from its second line"
            )
        (FIG / f"verify_long_{layout}.png").write_bytes(long_sheet.read_bytes())

        page.replace_text("#inscription", title)
        page.replace_text("#signature", "溪上客")
        page.call(
            "Browser.setDownloadBehavior", behavior="allow", downloadPath=str(named)
        )
        if layout == "quad":
            # The user can close the dialog as soon as the download starts.
            closed_size = page.js("""new Promise(done => {
              const dialog = document.querySelector('#export-dialog');
              const canvas = document.querySelector('#print-preview');
              dialog.addEventListener('close', () => done([canvas.width, canvas.height]), {once:true});
              document.querySelector('#download').click();
              dialog.querySelector('.close-dialog').click();
            })""")
        else:
            page.click("#download")
        saved = named / filename
        until(saved.is_file)
        (FIG / f"verify_inscribed_{layout}.png").write_bytes(saved.read_bytes())

    page.click('#scenes [data-id="temple"]')
    page.ready()
    page.click("#export-open")
    page.click('[value="quad"]')
    observed = {"temple_quad": page.js(f"{field}.value")}
    page.click("#export-dialog .close-dialog")

    page.click('#scenes [data-id="bridge"]')
    page.ready()
    page.click("#export-open")
    observed["single"] = page.js(f"{field}.value")
    page.click('[value="quad"]')
    observed["quad"] = page.js(f"{field}.value")
    page.click("#export-dialog .close-dialog")
    expected = {**bridge_titles, "temple_quad": "山中四时"}
    assert observed == expected, (observed, expected)
    assert closed_size == [0, 0], closed_size
    return observed, closed_size, narrow


def set_brush(page, choice, diameter, strength, softness):
    selector = (
        '[data-tool="eraser"]'
        if choice == "eraser"
        else f'#seasons [data-id="{choice}"]'
    )
    page.click(selector)
    settings = dict(diameter=diameter, strength=strength, softness=softness)
    page.js(f"""for (const [id, value] of Object.entries({json.dumps(settings)})) {{
      const slider = document.getElementById(id);
      slider.value = value;
      slider.dispatchEvent(new Event('input', {{bubbles:true}}));
    }}""")


def draw_polyline(page, stroke, *, separate_moves=False):
    choice, diameter, strength, softness, points = stroke
    set_brush(page, choice, diameter, strength, softness)
    rect = page.js(
        "document.querySelector('#painting').getBoundingClientRect().toJSON()"
    )
    positions = [
        dict(x=rect["x"] + x * rect["width"], y=rect["y"] + y * rect["height"])
        for x, y in points
    ]
    page.call(
        "Input.dispatchMouseEvent",
        type="mousePressed",
        button="left",
        buttons=1,
        clickCount=1,
        **positions[0],
    )
    for point in positions[1:]:
        page.call("Input.dispatchMouseEvent", type="mouseMoved", buttons=1, **point)
        if separate_moves:
            page.js(
                "new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
            )
    page.call(
        "Input.dispatchMouseEvent",
        type="mouseReleased",
        button="left",
        clickCount=1,
        **positions[-1],
    )
    page.ready()


def single_sheet_title(page, *, keep_open=False):
    page.click("#export-open")
    until(lambda: page.js("!document.querySelector('#download').disabled"))
    title = page.js("document.querySelector('#inscription').value")
    if not keep_open:
        page.click("#export-dialog .close-dialog")
    return title


def paint_scene_sheets(page, url, download):
    """Paint the temple and pavilion album leaves and save their actual PNG downloads."""
    page.call("Runtime.enable")
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1440,
        height=980,
        deviceScaleFactor=1,
        mobile=False,
    )
    page.call("Page.navigate", url=url)
    page.ready()
    page.call(
        "Browser.setDownloadBehavior", behavior="allow", downloadPath=str(download)
    )
    # Coordinates are on the 768-pixel paintings. Narrow the brush where the steps recede.
    works = (
        (
            "temple",
            "temple-snow.png",
            "winter",
            "spring",
            [
                (
                    64,
                    94,
                    62,
                    [
                        (333, 376),
                        (387, 368),
                        (441, 352),
                        (500, 343),
                        (548, 325),
                        (569, 355),
                    ],
                ),
                (
                    56,
                    95,
                    58,
                    [(467, 321), (505, 316), (546, 298), (600, 289), (655, 273)],
                ),
                (
                    87,
                    96,
                    66,
                    [
                        (25, 753),
                        (62, 724),
                        (106, 690),
                        (147, 659),
                        (193, 622),
                        (222, 594),
                        (264, 572),
                    ],
                ),
                (
                    55,
                    92,
                    62,
                    [
                        (260, 573),
                        (303, 561),
                        (341, 548),
                        (367, 529),
                        (353, 515),
                        (316, 501),
                    ],
                ),
                (
                    35,
                    90,
                    55,
                    [
                        (314, 501),
                        (350, 497),
                        (388, 488),
                        (411, 472),
                        (443, 456),
                        (461, 447),
                    ],
                ),
            ],
        ),
        (
            "pavilion",
            "pavilion-spring.png",
            "spring",
            "autumn",
            [
                (
                    81,
                    98,
                    64,
                    [
                        (23, 250),
                        (54, 242),
                        (91, 231),
                        (128, 227),
                        (162, 245),
                        (204, 241),
                        (228, 252),
                    ],
                ),
                (
                    91,
                    92,
                    70,
                    [(215, 392), (239, 345), (272, 314), (312, 306), (344, 312)],
                ),
                (
                    74,
                    92,
                    68,
                    [(317, 288), (335, 240), (370, 206), (405, 202), (433, 221)],
                ),
                (
                    68,
                    96,
                    65,
                    [(395, 480), (435, 457), (466, 432), (510, 423), (550, 436)],
                ),
                (
                    66,
                    94,
                    68,
                    [(603, 445), (645, 427), (677, 398), (698, 354), (725, 322)],
                ),
            ],
        ),
    )
    records = {}
    for scene_id, filename, season, next_season, strokes in works:
        page.click(f'#scenes [data-id="{scene_id}"]')
        page.ready()
        scene_name = page.js("document.querySelector('#scene-name').textContent")
        empty_title = single_sheet_title(page)
        for diameter, strength, softness, points in strokes:
            draw_polyline(
                page,
                (
                    season,
                    diameter,
                    strength,
                    softness,
                    [(x / 768, y / 768) for x, y in points],
                ),
            )
        painted_title = single_sheet_title(page)
        page.click(f'#seasons [data-id="{next_season}"]')
        ready_title = single_sheet_title(page, keep_open=True)
        page.replace_text("#signature", "画中四时")
        page.click("#download")
        saved = download / f"{scene_name}-画笺.png"
        until(saved.is_file)
        with Image.open(saved) as sheet:
            sheet.load()
            dimensions = sheet.size
        (FIG / filename).write_bytes(saved.read_bytes())
        page.click("#export-dialog .close-dialog")
        stroke_count = page.js(
            "parseInt(document.querySelector('#stroke-count').textContent, 10)"
        )
        records[scene_id] = dict(
            empty=empty_title,
            painted=painted_title,
            after_brush_switch=ready_title,
            strokes=stroke_count,
            download=filename,
            size=dimensions,
        )

    page.click('#scenes [data-id="bridge"]')
    page.ready()
    tree, hill = [(0.25, 0.40)], [(0.70, 0.22)]
    titles = {}
    for step, tool, diameter, points in (
        ("autumn", "autumn", 32, tree),
        ("two_seasons", "winter", 32, hill),
        ("winter_erased", "eraser", 64, hill),
        ("all_erased", "eraser", 64, tree),
    ):
        draw_polyline(page, (tool, diameter, 100, 0, points))
        titles[step] = single_sheet_title(page)
    page.click("#undo")
    page.ready()
    titles["undo_erase"] = single_sheet_title(page, keep_open=True)
    page.replace_text("#inscription", "")
    page.click("#export-dialog .close-dialog")
    titles["manually_blank"] = single_sheet_title(page)
    return dict(scenes=records, bridge=titles, errors=page.errors)


def download_bridge_sheets(page, incoming, output):
    """Save both real downloads under their original Chinese filenames."""
    incoming.mkdir(parents=True)
    output.mkdir(parents=True, exist_ok=True)
    page.call(
        "Browser.setDownloadBehavior", behavior="allow", downloadPath=str(incoming)
    )
    page.click("#export-open")
    for layout, suffix in (("single", "画笺"), ("quad", "四季四联")):
        if layout == "quad":
            page.click('[name="format"][value="quad"]')
        until(lambda: page.js("!document.querySelector('#download').disabled"))
        page.click("#download")
        png = incoming / f"江南溪桥-{suffix}.png"
        until(png.is_file)
        (output / png.name).write_bytes(png.read_bytes())
    page.click("#export-dialog .close-dialog")


def paint_crossing_orders(page, download, raw, canopy):
    # Keep the canopy stroke and cross it at its middle waypoint.
    paths = {"autumn": canopy, "winter": [(0.33, 0.22), (0.33, 0.57)]}
    records = {}
    for order in (("autumn", "winter"), ("winter", "autumn")):
        while not page.js("document.querySelector('#undo').disabled"):
            page.click("#undo")
            page.ready()
        for season in order:
            draw_polyline(
                page, (season, 88, 50, 55, paths[season]), separate_moves=True
            )
        name = "_".join(order)
        for mode in ("pyramid", "direct"):
            is_direct = page.js(
                "document.querySelector('#mode').getAttribute('aria-pressed') === 'true'"
            )
            if is_direct != (mode == "direct"):
                page.click("#mode")
                page.ready()
            download_bridge_sheets(page, download / name / mode, raw / name / mode)
        # Analyse the actual captured pointer positions, including browser rounding.
        records[name] = until(
            lambda: page.js(
                """(() => {
            const key = Object.keys(sessionStorage).find(k => k.startsWith('painted-seasons:draft:'));
            const strokes = JSON.parse(sessionStorage.getItem(key))?.drafts.bridge.strokes;
            return strokes?.map(s => s.season).join('_') === %s ? strokes : null;
        })()"""
                % json.dumps(name)
            )
        )
    return records


def measure_brush_layers(page, url, download):
    """Compare a summer stroke with an eraser on the same two-season painting."""
    from blend_figures import brush_layer_figure

    page.call("Runtime.enable")
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1440,
        height=980,
        deviceScaleFactor=1,
        mobile=False,
    )
    page.call("Page.navigate", url=url)
    page.ready()
    raw = EVIDENCE / "brush_layers_raw"
    raw.mkdir(parents=True, exist_ok=True)
    source = page.painting()
    source.save(raw / "original.png")
    points = [(0.13, 0.33), (0.33, 0.40), (0.60, 0.46)]
    brush = (88, 50, 55, points)
    for season in ("autumn", "winter"):
        draw_polyline(page, (season, *brush))
    mixed = page.painting()
    mixed.save(raw / "two_strokes.png")

    seasons = ("spring", "summer", "autumn", "winter")
    core = (
        246,
        299,
        262,
        315,
    )  # Inside the unfeathered core (19.8 px radius) at the middle waypoint.
    rows = {}
    result = dict(
        date=date.today().isoformat(),
        os=platform.platform(),
        python=platform.python_version(),
        scene="bridge",
        mode=page.js("document.querySelector('#mode').textContent"),
        studio=page.js(
            "document.querySelector('script[type=module]').src.split('/').pop()"
        ),
        viewport_css_px=[1440, 980],
        device_scale_factor=1,
        source_size=list(source.size),
        first_two=["autumn", "winter"],
        points_xy_normalized=points,
        diameter_px=brush[0],
        strength_percent=brush[1],
        softness_percent=brush[2],
        core_xyxy=core,
        two_stroke_core_vs_original=pixel_error(source.crop(core), mixed.crop(core)),
        two_strokes_vs_original=pixel_error(source, mixed),
        branches={},
    )
    for tool in ("summer", "eraser"):
        # Restore the exact two-stroke painting before the second branch.
        if tool == "eraser":
            page.click("#undo")
            page.ready()
            result["restored_start_vs_two_strokes"] = pixel_error(
                mixed, page.painting()
            )
        draw_polyline(page, (tool, *brush))
        canvas = page.painting()
        branch = dict(
            feedback=page.js("document.querySelector('#status').textContent"),
            count=page.js("document.querySelector('#stroke-count').textContent"),
            canvas_vs_original=pixel_error(source, canvas),
            canvas_vs_two_strokes=pixel_error(mixed, canvas),
            core_vs_original=pixel_error(source.crop(core), canvas.crop(core)),
        )
        folder = raw / tool
        download_bridge_sheets(page, download / tool, folder)
        canvas.save(folder / "canvas.png")
        for layout, suffix in (("single", "画笺"), ("quad", "四季四联")):
            with Image.open(folder / f"江南溪桥-{suffix}.png") as png:
                sheet = png.convert("RGB")
            expected = (880, 964) if layout == "single" else (2010, 685)
            if sheet.size != expected or source.size != (768, 768):
                raise ValueError(
                    f"Sheet {sheet.size} and painting {source.size} do not match the measured layout"
                )
            if layout == "single":
                single = sheet.crop((56, 56, 56 + source.width, 56 + source.height))
                branch["single_vs_canvas"] = pixel_error(single, canvas)
            else:
                tiles = [
                    sheet.crop((left, 60, left + 456, 516))
                    for left in (60, 538, 1016, 1494)
                ]
        rows[tool] = [single, *tiles]
        result["branches"][tool] = branch

    result["summer_vs_eraser"] = {
        name: pixel_error(first, second)
        for name, first, second in zip(
            ("single", *seasons), rows["summer"], rows["eraser"]
        )
    }
    crop = (192, 256, 320, 352)
    result["figure_crop_xyxy_at_768"] = crop
    brush_layer_figure(rows, crop, FIG / "brush_layers.png")
    result["crossing_strokes"] = paint_crossing_orders(page, download, raw, points)
    result["errors"] = page.errors
    return result


def measure_canvas_edge(page, download, summer):
    points = [
        (0.15, 0.30),
        (0.06, 0.30),
        (-0.08, 0.30),
        (-0.08, 0.62),
        (-0.012, 0.62),
        (-0.012, 0.76),
        (0.15, 0.76),
    ]
    page.js("""(() => {
      const canvas = document.querySelector('#painting'), stop = new AbortController();
      window.edgeEvents = [];
      function record(e) {
        const r = canvas.getBoundingClientRect();
        if (e.buttons || e.type === 'pointerup') {
          window.edgeEvents.push({type:e.type, target:e.target.id, captured:canvas.hasPointerCapture(e.pointerId),
            x_px:(e.clientX-r.left)*canvas.width/r.width, y_px:(e.clientY-r.top)*canvas.height/r.height});
        }
        if (e.type === 'pointerup') stop.abort();
      }
      for (const type of ['pointerdown','pointermove','pointerup']) {
        document.addEventListener(type, record, {capture:true, signal:stop.signal});
      }
    })()""")
    draw_polyline(page, ("autumn", 40, 100, 25, points), separate_moves=True)
    events = page.js("window.edgeEvents")
    painted = page.painting()
    summer.save(FIG / "history_canvas_original.png")
    painted.save(FIG / "history_canvas_edge.png")
    # The vertical path is first 61.44 px outside, then only 9.216 px outside.
    # A 20 px brush radius covers the second strip and cannot reach the first.
    far, near = (0, 300, 24, 420), (0, 506, 7, 551)
    shortcut = (
        59,
        326,
        94,
        416,
    )  # Between the last and next in-canvas samples, away from the real path.
    page.click('#scenes [data-id="temple"]')
    page.click('#scenes [data-id="bridge"]')
    page.ready()
    revisit = pixel_error(painted, page.painting())
    count = page.js("document.querySelector('#stroke-count').textContent")
    folder = download / "canvas_edge"
    folder.mkdir()
    page.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(folder))
    page.click("#export-open")
    until(lambda: page.js("!document.querySelector('#download').disabled"))
    page.click("#download")
    png = folder / "江南溪桥-画笺.png"
    until(png.is_file)
    with Image.open(png) as sheet:
        margin = (sheet.width - painted.width) // 2
        interior = sheet.crop(
            (margin, margin, margin + painted.width, margin + painted.height)
        ).convert("RGB")
        exported = pixel_error(painted, interior)
    page.click("#export-dialog .close-dialog")
    undo_shortcut(page)
    return dict(
        points=points,
        pointer_events=events,
        diameter_px=40,
        strength=1,
        softness=0.25,
        far_xyxy=far,
        far=pixel_error(summer.crop(far), painted.crop(far)),
        shortcut_xyxy=shortcut,
        shortcut=pixel_error(summer.crop(shortcut), painted.crop(shortcut)),
        near_xyxy=near,
        near=pixel_error(summer.crop(near), painted.crop(near)),
        revisit=revisit,
        revisit_count=count,
        single_export=exported,
        undo=pixel_error(summer, page.painting()),
    )


def measure_erased_quad(page, save_quad, summer):
    tree = [(0.20, 0.40), (0.27, 0.34), (0.34, 0.36)]
    bank = [(0.75, 0.81), (0.82, 0.85)]
    draw_polyline(page, ("autumn", 88, 88, 55, tree))
    tree_canvas = page.painting()
    transfers = {"tree": save_quad("coverage_tree")}
    draw_polyline(page, ("winter", 48, 100, 25, bank))
    bank_pixels = pixel_error(tree_canvas, page.painting())
    transfers["tree_and_bank"] = save_quad("coverage_tree_and_bank")
    draw_polyline(page, ("eraser", 96, 100, 0, bank))
    restored_tree = pixel_error(tree_canvas, page.painting())
    transfers["bank_erased"] = save_quad("coverage_bank_erased")
    draw_polyline(page, ("eraser", 140, 100, 0, tree))
    restored_summer = pixel_error(summer, page.painting())
    transfers["both_erased"] = save_quad("coverage_both_erased")

    def compare_downloads(first, second):
        first_png = FIG / f"history_{first}.png"
        second_png = FIG / f"history_{second}.png"
        with Image.open(first_png) as a, Image.open(second_png) as b:
            assert a.size == b.size
            delta = ImageChops.difference(a.convert("RGBA"), b.convert("RGBA"))
            assert delta.getbbox(alpha_only=False) is None, (
                f"Restored {first} four-panel pixels differ"
            )
        return first_png.read_bytes() == second_png.read_bytes()

    identical_tree = compare_downloads("coverage_tree", "coverage_bank_erased")
    identical_blank = compare_downloads("blank_quad", "coverage_both_erased")
    assert (
        bank_pixels["changed"] > 0
        and restored_tree["changed"] == restored_summer["changed"] == 0
    )
    tree_bytes = sum(transfers["tree"]["bytes"])
    assert (
        sum(transfers["bank_erased"]["bytes"])
        <= tree_bytes
        < sum(transfers["tree_and_bank"]["bytes"])
    )
    return dict(
        tree_points=tree,
        bank_points=bank,
        transfers=transfers,
        added_bank=bank_pixels,
        after_bank_eraser=restored_tree,
        after_both_erasers=restored_summer,
        identical_tree_quad=identical_tree,
        identical_blank_quad=identical_blank,
    )


BRIDGE_WITNESSES = {"tree": (216, 276), "mountain": (578, 52)}


def observe_bridge_return(page, reference, capture=None):
    """Read the same painted pixels at scene selection, button enablement and final render."""
    stages = page.js(
        """new Promise(done => {
      const canvas = document.querySelector('#painting'), ctx = canvas.getContext('2d');
      const original = document.querySelector('#original'), button = document.querySelector('#export-open');
      const points = WITNESSES, stages = {}, start = performance.now();
      function sample(name) {
        const entry = stages[name] = {ms: performance.now() - start, enabled: !button.disabled,
          busy: canvas.getAttribute('aria-busy'), status: document.querySelector('#status').textContent};
        for (const [key, [x,y]] of Object.entries(points)) entry[key] = Array.from(ctx.getImageData(x,y,1,1).data);
        if (CAPTURE) {
          entry.raster = canvas.toDataURL();
          if (name === 'controls' && original.complete && original.naturalWidth &&
              new URL(original.currentSrc).pathname.endsWith('/bridge/summer.webp')) {
            const view = document.createElement('canvas');
            view.width = canvas.width;
            view.height = canvas.height;
            const paint = view.getContext('2d');
            paint.drawImage(original, 0, 0, view.width, view.height);
            paint.drawImage(canvas, 0, 0);
            entry.visible = view.toDataURL();
          }
        }
      }
      function check() {
        if (button.disabled) return;
        if (!stages.controls) sample('controls');
        if (canvas.getAttribute('aria-busy') === 'false') {
          sample('settled');
          observer.disconnect();
          done(stages);
        }
      }
      const observer = new MutationObserver(check);
      observer.observe(button, {attributes:true, attributeFilter:['disabled']});
      observer.observe(canvas, {attributes:true, attributeFilter:['aria-busy']});
      document.querySelector('#scenes [data-id="bridge"]').click();
      sample('selected');
      check();
    })""".replace("CAPTURE", json.dumps(capture is not None)).replace(
            "WITNESSES", json.dumps(BRIDGE_WITNESSES)
        )
    )
    if capture:
        for name, entry in stages.items():
            for kind in ("raster", "visible"):
                if kind not in entry:
                    continue
                data = base64.b64decode(entry.pop(kind).split(",", 1)[1])
                (FIG / f"{capture}_{name}_{kind}.png").write_bytes(data)
                with Image.open(io.BytesIO(data)) as image:
                    entry[kind] = dict(
                        opaque=image.convert("RGBA").getchannel("A").histogram()[255],
                        **pixel_error(reference, image.convert("RGB")),
                    )
    return stages


def measure_history(page, download):
    """Time the six-stroke bridge demonstration through the normal studio controls."""
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1440,
        height=980,
        deviceScaleFactor=1,
        mobile=False,
    )
    page.click("#undo")  # The standard scenario ends with one bridge stroke.
    page.ready()
    brush = [
        (
            "autumn",
            88,
            88,
            55,
            [
                (0.035, 0.264),
                (0.105, 0.231),
                (0.204, 0.248),
                (0.300, 0.24),
                (0.42, 0.288),
            ],
        ),
        (
            "autumn",
            134,
            88,
            74,
            [
                (0.015, 0.36),
                (0.11, 0.332),
                (0.22, 0.297),
                (0.33, 0.34),
                (0.46, 0.35),
                (0.60, 0.386),
            ],
        ),
        (
            "autumn",
            134,
            88,
            74,
            [
                (0.055, 0.445),
                (0.14, 0.415),
                (0.266, 0.391),
                (0.36, 0.395),
                (0.485, 0.405),
            ],
        ),
        (
            "autumn",
            134,
            88,
            74,
            [(0.051, 0.469), (0.123, 0.49), (0.224, 0.449), (0.32, 0.436)],
        ),
        (
            "winter",
            95,
            65,
            84,
            [
                (0.47, 0.124),
                (0.57, 0.088),
                (0.67, 0.096),
                (0.735, 0.06),
                (0.807, 0.05),
                (0.896, 0.081),
                (0.98, 0.062),
            ],
        ),
        (
            "winter",
            95,
            65,
            84,
            [(0.34, 0.171), (0.40, 0.158), (0.48, 0.176), (0.57, 0.188)],
        ),
    ]

    def timed_click(selector, *, sheet=False):
        target, attribute = (
            ("#download", "disabled") if sheet else ("#painting", "aria-busy")
        )
        settled = (
            "!target.disabled"
            if sheet
            else "target.getAttribute('aria-busy') === 'false'"
        )
        return page.js(f"""new Promise(done => {{
          const target = document.querySelector({json.dumps(target)});
          const observer = new MutationObserver(() => {{
            if ({settled}) {{ observer.disconnect(); done(performance.now() - start); }}
          }});
          observer.observe(target, {{attributes:true, attributeFilter:[{json.dumps(attribute)}]}});
          const start = performance.now();
          document.querySelector({json.dumps(selector)}).click();
        }})""")

    references = [page.painting()]
    for stroke in brush[:5]:
        draw_polyline(page, stroke)
        references.append(page.painting())
    count = lambda: page.js("document.querySelector('#stroke-count').textContent")
    assert count() == "5 笔", count()
    five = references[-1]
    five.save(FIG / "history_five.png")
    trials, restored, scene_returns = [], {}, []
    history_download = download / "history"
    history_download.mkdir()
    page.call(
        "Browser.setDownloadBehavior",
        behavior="allow",
        downloadPath=str(history_download),
    )
    for trial in range(6):
        draw_polyline(page, brush[5])
        if trial == 0:
            page.painting().save(FIG / "history_six.png")
        undo = timed_click("#undo")
        if trial == 5:
            restored["undo"] = pixel_error(five, page.painting())
        page.click('#scenes [data-id="temple"]')
        page.ready()
        stages = observe_bridge_return(page, five, "return" if trial == 0 else None)
        scene_returns.append(stages)
        revisit = stages["settled"]["ms"]
        if trial == 5:
            restored["revisit"] = pixel_error(five, page.painting())
        page.click("#export-open")
        until(lambda: page.js("!document.querySelector('#download').disabled"))
        quad = timed_click('[name="format"][value="quad"]', sheet=True)
        if trial == 5:
            page.click("#download")
            saved = history_download / "江南溪桥-四季四联.png"
            until(saved.is_file)
            (FIG / "history_quad.png").write_bytes(saved.read_bytes())
        page.click("#export-dialog .close-dialog")
        if trial > 0:
            trials.append(dict(undo_ms=undo, revisit_ms=revisit, quad_ms=quad))

    def save_quad(name):
        folder = history_download / name
        folder.mkdir()
        page.call(
            "Browser.setDownloadBehavior", behavior="allow", downloadPath=str(folder)
        )
        page.click("#export-open")
        page.click('[name="format"][value="quad"]')
        until(lambda: page.js("!document.querySelector('#download').disabled"))
        page.click("#download")
        png = folder / "江南溪桥-四季四联.png"
        until(png.is_file)
        (FIG / f"history_{name}.png").write_bytes(png.read_bytes())
        transfer = page.js("window.sheetTransfers.at(-1)")
        page.click("#export-dialog .close-dialog")
        return transfer

    # The same worker supports the older full-frame request. Keep the five
    # strokes and material cache fixed and alternate which request goes first.
    page.click("#export-open")
    until(lambda: page.js("!document.querySelector('#download').disabled"))
    transport_pairs = []
    for trial in range(7):
        order = ("full", "regional") if trial % 2 == 0 else ("regional", "full")
        pair = []
        for transport in order:
            page.js("window.measureFullQuad = " + json.dumps(transport == "full"))
            elapsed = timed_click('[name="format"][value="quad"]', sheet=True)
            message = page.js("window.sheetTransfers.at(-1)")
            pair.append(
                dict(request=transport, elapsed_ms=elapsed, bytes=sum(message["bytes"]))
            )
            timed_click('[name="format"][value="single"]', sheet=True)
        if trial:
            transport_pairs.append(pair)
    page.click("#export-dialog .close-dialog")
    page.js("window.measureFullQuad = true")
    full_transfer = save_quad("full_quad")
    page.js("delete window.measureFullQuad")
    regional_png, full_png = FIG / "history_quad.png", FIG / "history_full_quad.png"
    matched_quad = regional_png.read_bytes() == full_png.read_bytes()
    with Image.open(regional_png) as regional_sheet, Image.open(full_png) as full_sheet:
        difference = ImageChops.difference(
            regional_sheet.convert("RGBA"), full_sheet.convert("RGBA")
        )
        assert difference.getbbox(alpha_only=False) is None, (
            "Five-stroke quad pixels differ"
        )

    page.click("#mode")
    page.ready()
    direct_transfer = save_quad("direct_quad")
    page.click('#scenes [data-id="temple"]')
    page.ready()
    page.click("#mode")
    page.ready()
    mode_return = observe_bridge_return(page, five, "return_changed_mode")
    expected = {
        name: [*five.getpixel(xy), 255] for name, xy in BRIDGE_WITNESSES.items()
    }
    # A settled draft is visible on selection. After a mode change the studio may
    # wait for reconstruction, but every enabled control must refer to the displayed draft.
    for stages in scene_returns:
        assert all(
            stages["selected"][key] == value for key, value in expected.items()
        ), stages["selected"]
    for stages in [*scene_returns, mode_return]:
        for name in ("controls", "settled"):
            sample = stages[name]
            assert all(sample[key] == value for key, value in expected.items()), sample
            if "raster" in sample:
                assert (
                    sample["raster"]["changed"] == 0
                    and sample["raster"]["opaque"] == five.width * five.height
                ), sample
    initial = mode_return["selected"]["raster"]
    assert initial["opaque"] == 0 or (
        initial["opaque"] == five.width * five.height and initial["changed"] == 0
    ), initial
    # Restore paint hidden under a full-strength eraser, then step back
    # through the same saved drawing states down to the original summer scene.
    draw_polyline(
        page, ("eraser", 95, 100, 0, [(0.70, 0.084), (0.755, 0.068), (0.806, 0.065)])
    )
    after_eraser = page.painting()
    erased = pixel_error(five, after_eraser)
    core = (568, 40, 592, 64)  # Entirely within the 95 px full-strength eraser.
    summer_core = references[0].crop(core)
    eraser_core = dict(
        tool=page.js(
            "document.querySelector('[data-tool][aria-pressed=true]').dataset.tool"
        ),
        xyxy=core,
        before=pixel_error(summer_core, five.crop(core)),
        after=pixel_error(summer_core, after_eraser.crop(core)),
    )
    page.click("#undo")
    page.ready()
    restored["undo_eraser"] = pixel_error(five, page.painting())
    for remaining in range(4, -1, -1):
        page.click("#undo")
        page.ready()
        restored[f"undo_to_{remaining}"] = pixel_error(
            references[remaining], page.painting()
        )
    assert erased["changed"] > 0, erased
    assert all(error["changed"] == 0 for error in restored.values()), restored
    blank_transfer = save_quad("blank_quad")
    edge = measure_canvas_edge(page, download, references[0])
    eraser_ok = (
        eraser_core["tool"] == "eraser"
        and eraser_core["before"]["changed"] > 0
        and eraser_core["after"]["changed"] == 0
    )
    edge_ok = (
        edge["far"]["changed"] == 0
        and edge["shortcut"]["changed"] == 0
        and edge["near"]["changed"] > 0
        and edge["revisit_count"] == "1 笔"
    )
    assert eraser_ok and edge_ok, json.dumps(
        dict(eraser_core=eraser_core, canvas_edge=edge), ensure_ascii=False
    )
    assert all(
        edge[action]["changed"] == 0 for action in ("undo", "revisit", "single_export")
    ), edge
    history_transfers = page.js("window.sheetTransfers")
    erased_quad = measure_erased_quad(page, save_quad, references[0])
    frames = measure_frame_delivery(page)
    return dict(
        warmup=1,
        trials=trials,
        restored=restored,
        eraser=erased,
        frame_delivery=frames,
        scene_return=dict(
            points=BRIDGE_WITNESSES, runs=scene_returns, changed_mode=mode_return
        ),
        eraser_core=eraser_core,
        canvas_edge=edge,
        export_transfers=history_transfers,
        erased_quad=erased_quad,
        quad_transport=dict(
            pairs=transport_pairs,
            identical_five_stroke_png=matched_quad,
            full=full_transfer,
            direct=direct_transfer,
            blank=blank_transfer,
        ),
    )


def measure_frame_delivery(page):
    """Alternate full and regional messages for the same normal desktop stroke."""
    while page.js("!document.querySelector('#undo').disabled"):
        undo_shortcut(page)
    set_brush(page, "autumn", 88, 88, 55)
    original = page.painting()
    samples, trials = {}, []
    for pair in range(7):
        order = ("full", "regional") if pair % 2 == 0 else ("regional", "full")
        for transport in order:
            page.js("window.measureFullFrame = " + json.dumps(transport == "full"))
            first_frame, first_time = page.js(
                "[frameTransfers.length, paintTimes.length]"
            )
            held = short_stroke(
                page, *SHORT_STROKES[0], settle_press=True, read_held=pair == 0
            )
            if pair == 0:
                samples[transport] = {"held": held, "settled": page.painting()}
            undo_shortcut(page)
            if pair == 0:
                samples[transport]["undone"] = page.painting()
            else:
                trials.append(
                    dict(
                        pair=pair,
                        transport=transport,
                        frames=page.js(f"frameTransfers.slice({first_frame})"),
                        event_to_canvas_ms=page.js(f"paintTimes.slice({first_time})"),
                    )
                )
    page.js("delete window.measureFullFrame")
    equivalence = {
        state: pixel_error(image, samples["regional"][state])
        for state, image in samples["full"].items()
    }
    restored = pixel_error(original, samples["regional"]["undone"])
    painted = pixel_error(original, samples["regional"]["held"])
    assert (
        painted["changed"]
        and restored["changed"] == 0
        and all(row["changed"] == 0 for row in equivalence.values())
    )
    return dict(
        warmup_pairs=1,
        measured_pairs=6,
        start_xy=SHORT_STROKES[0],
        dx_css_px=30,
        diameter_px=88,
        strength_percent=88,
        softness_percent=55,
        mode="pyramid",
        steps=["press", "move", "release", "undo"],
        painted=painted,
        full_vs_regional=equivalence,
        undo_vs_original=restored,
        trials=trials,
    )


def verify(page, browser, url, download):
    page.call("Runtime.enable")
    page.call("Page.enable")
    # Record message sizes without retaining the transferred pixel buffers.
    page.call(
        "Page.addScriptToEvaluateOnNewDocument",
        source="""
      window.sheetTransfers = [];
      window.frameTransfers = [];
      window.Worker = class extends Worker {
        postMessage(message, ...rest) {
          if (message.type === 'load') this.sceneName = message.scene;
          if (message.type === 'frame') {
            if (window.compareDragFrame) window.dragInput = {strokes:message.strokes, active:message.active, mode:message.mode};
            this.frameRequest = {sent:performance.now(), strokes:message.strokes.length,
              active_points:message.active?.points.length ?? 0, mode:message.mode};
            if (window.measureFullFrame) {
              const { acceptsFrameRegion, ...legacy } = message;
              return super.postMessage(legacy, ...rest);
            }
          }
          if (window.measureFullQuad && message.type === 'export' && message.format === 'quad') {
            const { acceptsQuadRegion, ...legacy } = message;
            return super.postMessage(legacy, ...rest);
          }
          return super.postMessage(message, ...rest);
        }
        constructor(...args) {
          super(...args);
          this.addEventListener('message', ({data}) => {
            if (data.type === 'frame') {
              const {sent, ...request} = this.frameRequest;
              window.frameTransfers.push({...request, scene:this.sceneName, epoch:data.epoch, revision:data.revision,
                size:data.size, region:data.region ?? null, bytes:data.buffers.reduce((n,b) => n+b.byteLength,0),
                roundtrip_ms:performance.now()-sent});
            }
            if (data.type === 'export') window.sheetTransfers.push({
              request: data.requestId, size: data.size, region: data.region ?? null,
              bytes: data.buffers.map(buffer => buffer.byteLength)
            });
          });
        }
      };
    """,
    )
    page.call(
        "Browser.setDownloadBehavior", behavior="allow", downloadPath=str(download)
    )

    def viewport(w, h):
        page.call(
            "Emulation.setDeviceMetricsOverride",
            width=w,
            height=h,
            deviceScaleFactor=1,
            mobile=False,
        )

    viewport(1440, 980)
    page.call("Page.navigate", url=url)
    page.ready()
    page.snap("desktop_entry")
    viewport(390, 844)
    page.snap("mobile_entry")
    viewport(1440, 980)
    measured = page.js(UNIT)
    checks = measured["checks"]
    assert all(checks.values()), measured
    memory = {"initial_after_units": private_mib(browser)}
    for scene in ["temple", "pavilion", "bridge"]:
        page.click(f'#scenes [data-id="{scene}"]')
        page.ready()
    page.js(
        "window.trace=[]; for(const t of ['pointerdown','pointerup','pointercancel','lostpointercapture']) document.addEventListener(t,e=>trace.push([t,e.target.id,e.button,e.clientX,e.clientY]),true)"
    )
    page.js("""(() => {
      const canvas = document.querySelector('#painting');
      window.paintTimes = [];
      let stroke = 0, start = 0, latest = 0, phase = '';
      canvas.addEventListener('pointerdown', () => {
        stroke++; start = latest = performance.now(); phase = 'held';
      }, true);
      canvas.addEventListener('pointermove', e => {
        if (e.buttons) { latest = performance.now(); phase = 'held'; }
      }, true);
      canvas.addEventListener('pointerup', () => {
        start = latest = performance.now(); phase = 'settled';
      }, true);
      new MutationObserver(() => {
        if (!phase || canvas.getAttribute('aria-busy') !== 'false') return;
        const now = performance.now();
        paintTimes.push({stroke, phase, since_start_ms: now-start, since_latest_ms: now-latest});
        phase = '';
      }).observe(canvas, {attributes:true, attributeFilter:['aria-busy']});
    })()""")
    previews = []
    for expected, (x, y) in enumerate(SHORT_STROKES, 1):
        held = short_stroke(page, x, y, read_held=True)
        settled = page.painting()
        far_corner = (512, 512, 768, 768)  # Untouched by either fixed stroke.
        previews.append(
            dict(
                stroke=expected,
                whole=pixel_error(held, settled),
                far_corner=pixel_error(held.crop(far_corner), settled.crop(far_corner)),
            )
        )
        assert previews[-1]["whole"]["changed"] == 0, previews[-1]
        if expected == 1:
            held.save(FIG / "preview_held.png")
            settled.save(FIG / "preview_settled.png")
        actual = page.js("document.querySelector('#stroke-count').textContent")
        assert actual == f"{expected} 笔", (actual, page.js("trace"))
    count = lambda: page.js("document.querySelector('#stroke-count').textContent")
    assert count() == "2 笔", (
        count(),
        page.errors,
        page.js("document.querySelector(\x27#status\x27).textContent"),
    )
    rendered = lambda: page.js("document.querySelector('#painting').toDataURL()")
    before = rendered()
    page.click("#mode")
    page.ready()
    assert rendered() != before and count() == "2 笔"
    page.click("#mode")
    page.ready()
    assert rendered() == before
    memory["painted"] = private_mib(browser)
    page.snap("desktop")
    undo_shortcut(page)
    assert count() == "1 笔"
    page.click("#export-open")
    dimensions = {}
    for name, w, h in [("single", 880, 964), ("quad", 2010, 685)]:
        if name == "quad":
            page.click('[value="quad"]')
        until(lambda: page.js("!document.querySelector('#download').disabled"))
        page.click("#download")
        suffix = "画笺" if name == "single" else "四季四联"
        png = until(lambda: next(download.glob("*-" + suffix + ".png"), None))
        with Image.open(png) as im:
            im.load()
            assert im.size == (w, h), im.size
            dimensions[name] = im.size
        (FIG / f"verify_{name}.png").write_bytes(png.read_bytes())
    page.click("#export-dialog .close-dialog")
    memory["after_export"] = private_mib(browser)
    for cycle in range(2):
        for scene in ["temple", "pavilion", "bridge"]:
            page.click(f'#scenes [data-id="{scene}"]')
            page.ready()
        assert count() == "1 笔"
        memory[f"scene_cycle_{cycle + 1}"] = private_mib(browser)
    viewport(390, 844)
    page.snap("mobile")
    timings = page.js("paintTimes")
    sheet_titles, closed_sheet_size, narrow = verify_sheet_titles(page, download)
    assert not page.errors, page.errors
    return dict(
        private_commit_mib=memory,
        units=checks,
        low_strength_response=measured["response"],
        held_vs_settled=previews,
        event_to_canvas_ms=timings,
        frame_transfers=page.js("window.frameTransfers"),
        scenes=["bridge", "temple", "pavilion"],
        strokes=2,
        undo=1,
        mode_roundtrip=True,
        downloads=dimensions,
        export_transfers=page.js("window.sheetTransfers"),
        sheet_titles=sheet_titles,
        narrow_previews=narrow,
        closed_sheet_size=closed_sheet_size,
        errors=page.errors,
    )


def measure_long_drag(page, download):
    """Follow the archived canopy path out and back, waiting for the canvas after each input."""
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1440,
        height=980,
        deviceScaleFactor=1,
        mobile=False,
    )
    undo_shortcut(page)  # The standard studio workflow leaves a one-stroke bridge.
    cases = json.loads((HERE / "metrics_blend.json").read_text(encoding="utf-8"))
    canopy = next(
        row["stroke"]["points"]
        for row in cases
        if row["scene"] == "bridge" and row["size"] == 768
    )
    draw_polyline(page, ("winter", 88, 50, 55, canopy))
    set_brush(page, "autumn", 88, 88, 55)
    rect = page.js(
        "document.querySelector('#painting').getBoundingClientRect().toJSON()"
    )
    knots = canopy + canopy[-2::-1]
    points = [canopy[0]]
    for (x, y), (end_x, end_y) in zip(knots, knots[1:]):
        for step in range(1, 17):
            points.append([x + (end_x - x) * step / 16, y + (end_y - y) * step / 16])
    screen = [
        dict(x=rect["x"] + x * rect["width"], y=rect["y"] + y * rect["height"])
        for x, y in points
    ]
    page.js("""window.waitDrag = () => new Promise(done => {
      const c = document.querySelector('#painting');
      if (c.getAttribute('aria-busy') === 'false') { done(); return; }
      const watcher = new MutationObserver(() => {
        if (c.getAttribute('aria-busy') === 'false') { watcher.disconnect(); done(); }
      });
      watcher.observe(c, {attributes:true, attributeFilter:['aria-busy']});
    })""")
    raw = EVIDENCE / "drag_downloads"
    raw.mkdir(exist_ok=True)
    incoming = download / "long-drag"
    incoming.mkdir()
    trials, reference = [], {}
    for trial in range(
        7
    ):  # Warm once, measure five passes, then compare outside the timing trials.
        checking = trial == 6
        if checking:
            page.js("""(async () => {
              const {blend,blendDirect,preparePainting,StrokeMasks} = await import('./blend.js');
              const images = {};
              for (const id of ['spring','summer','autumn','winter']) {
                const bmp = await createImageBitmap(await (await fetch('./art/bridge/'+id+'.webp')).blob());
                const ctx = new OffscreenCanvas(768,768).getContext('2d');
                ctx.drawImage(bmp,0,0); bmp.close(); images[id] = ctx.getImageData(0,0,768,768).data;
              }
              const art = preparePainting(images,768), masks = new StrokeMasks(768);
              let previous;
              window.compareDragFrame = () => {
                const {strokes,active,mode} = window.dragInput;
                const weights = masks.read(strokes,active);
                const expected = mode === 'direct' ? blendDirect(art,weights) : blend(art,weights);
                const actual = document.querySelector('#painting').getContext('2d').getImageData(0,0,768,768).data;
                let changed = 0, largest = 0, sincePrevious = 0;
                for (let i=0; i<actual.length; i+=4) {
                  const d = Math.max(Math.abs(expected[i]-actual[i]), Math.abs(expected[i+1]-actual[i+1]),
                    Math.abs(expected[i+2]-actual[i+2]), Math.abs(expected[i+3]-actual[i+3]));
                  if (d) changed++;
                  largest = Math.max(d,largest);
                  if (previous && (previous[i]!==actual[i] || previous[i+1]!==actual[i+1] ||
                      previous[i+2]!==actual[i+2] || previous[i+3]!==actual[i+3])) sincePrevious++;
                }
                const result = {active_points:active?.points.length ?? 0, committed:strokes.length,
                  changed, largest, changed_since_previous:previous ? sincePrevious : null};
                previous = actual;
                return result;
              };
            })()""")
        first_frame, first_time = page.js("[frameTransfers.length,paintTimes.length]")
        for index, point in enumerate(screen):
            if index == 0:
                page.call(
                    "Input.dispatchMouseEvent",
                    type="mousePressed",
                    button="left",
                    buttons=1,
                    clickCount=1,
                    **point,
                )
            else:
                page.call(
                    "Input.dispatchMouseEvent", type="mouseMoved", buttons=1, **point
                )
            page.js("waitDrag()")
            if checking:
                reference[str(index + 1)] = page.js("compareDragFrame()")
        page.call(
            "Input.dispatchMouseEvent",
            type="mouseReleased",
            button="left",
            clickCount=1,
            **screen[-1],
        )
        page.js("waitDrag()")
        if 1 <= trial <= 5:
            frames = page.js(f"frameTransfers.slice({first_frame})")
            times = page.js(f"paintTimes.slice({first_time})")
            assert [f["active_points"] for f in frames] == list(
                range(1, len(points) + 1)
            ) + [0]
            assert len(times) == len(frames)
            trials.append(
                [
                    dict(
                        points=f["active_points"],
                        roundtrip_ms=f["roundtrip_ms"],
                        to_canvas_ms=t["since_latest_ms"],
                        region=f["region"],
                        bytes=f["bytes"],
                    )
                    for f, t in zip(frames, times)
                ]
            )
        if checking:
            reference["released"] = page.js("compareDragFrame()")
            painted = page.painting()
            page.call(
                "Browser.setDownloadBehavior",
                behavior="allow",
                downloadPath=str(incoming),
            )
            page.click("#export-open")
            for layout, filename in (
                ("single", "江南溪桥-画笺.png"),
                ("quad", "江南溪桥-四季四联.png"),
            ):
                if layout == "quad":
                    page.click('[value="quad"]')
                until(lambda: page.js("!document.querySelector('#download').disabled"))
                page.click("#download")
                actual = incoming / filename
                until(actual.is_file)
                with Image.open(actual) as sheet:
                    sheet.load()
                    if layout == "single":
                        reference["single_painting"] = pixel_error(
                            painted, sheet.convert("RGB").crop((56, 56, 824, 824))
                        )
                (raw / filename).write_bytes(actual.read_bytes())
            page.click("#export-dialog .close-dialog")
        undo_shortcut(page)
        if checking:
            reference["undone"] = page.js("compareDragFrame()")
    # Retrace part of the winter base with the eraser, then leave that path at pen-up.
    set_brush(page, "eraser", 56, 72, 55)
    page.click("#mode")
    page.ready()
    reference["before_eraser"] = page.js("compareDragFrame()")
    page.call(
        "Input.dispatchMouseEvent",
        type="mousePressed",
        button="left",
        buttons=1,
        clickCount=1,
        **screen[0],
    )
    page.js("waitDrag()")
    reference["eraser_start"] = page.js("compareDragFrame()")
    for tag, index in (("eraser_out", 16), ("eraser_back", 0)):
        page.call(
            "Input.dispatchMouseEvent", type="mouseMoved", buttons=1, **screen[index]
        )
        page.js("waitDrag()")
        reference[tag] = page.js("compareDragFrame()")
    turn = dict(x=screen[8]["x"], y=screen[8]["y"] + 0.032 * rect["height"])
    page.call(
        "Input.dispatchMouseEvent",
        type="mouseReleased",
        button="left",
        clickCount=1,
        **turn,
    )
    page.js("waitDrag()")
    reference["eraser_new_tip_at_release"] = page.js("compareDragFrame()")
    assert reference["eraser_back"]["changed_since_previous"] == 0
    assert reference["eraser_new_tip_at_release"]["changed_since_previous"] > 0
    assert all(row["changed"] == 0 for row in reference.values()), reference
    return dict(
        knots=knots,
        segments_per_leg=16,
        points=len(points),
        warmup=1,
        measured=5,
        reference=reference,
        trials=trials,
    )


def measure_original_shortcut(page):
    """After a pointer undo, hold Space over the remaining bridge stroke."""
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1440,
        height=980,
        deviceScaleFactor=1,
        mobile=False,
    )
    page.js("window.scrollTo(0, 0)")
    page.ready()
    canvas = page.js(
        "document.querySelector('#painting').getBoundingClientRect().toJSON()"
    )
    x, y = SHORT_STROKES[0]
    clip = dict(
        x=round(canvas["x"] + canvas["width"] * x) - 24,
        y=round(canvas["y"] + canvas["height"] * y) - 32,
        width=80,
        height=64,
        scale=1,
    )

    def visible_crop():
        shot = page.call("Page.captureScreenshot", format="png", clip=clip)
        with Image.open(io.BytesIO(base64.b64decode(shot["data"]))) as image:
            return image.convert("RGB")

    def pointer(selector, pressed):
        bounds = page.js(
            f"document.querySelector('{selector}').getBoundingClientRect().toJSON()"
        )
        point = dict(
            x=bounds["x"] + bounds["width"] / 2, y=bounds["y"] + bounds["height"] / 2
        )
        if pressed:
            page.call("Input.dispatchMouseEvent", type="mouseMoved", **point)
        page.call(
            "Input.dispatchMouseEvent",
            type="mousePressed" if pressed else "mouseReleased",
            button="left",
            buttons=int(pressed),
            clickCount=1,
            **point,
        )

    def key(action, value=" ", code="Space", vk=32):
        page.call(
            "Input.dispatchKeyEvent",
            type=action,
            key=value,
            code=code,
            windowsVirtualKeyCode=vk,
        )

    def state():
        return page.js("""({strokes: document.querySelector('#stroke-count').textContent,
            focus: document.activeElement.id, original: document.querySelector('#compare').getAttribute('aria-pressed') === 'true'})""")

    first = page.painting()
    pointer("#compare", True)
    summer = visible_crop()
    pointer("#compare", False)
    painted = visible_crop()
    assert state()["strokes"] == "1 笔"
    short_stroke(page, *SHORT_STROKES[1])
    assert state()["strokes"] == "2 笔"
    pointer("#undo", True)
    pointer("#undo", False)
    page.ready()
    after_click = state()
    key("rawKeyDown")
    held = state()
    held_image = visible_crop()
    key("keyUp")
    page.ready()
    released = state()
    released_image = visible_crop()
    whole = pixel_error(first, page.painting())

    # Tab into the toolbar as a keyboard user, then activate the focused mode button with Space.
    page.js("document.querySelector('#painting').focus()")
    key("rawKeyDown", "Tab", "Tab", 9)
    key("keyUp", "Tab", "Tab", 9)
    tab_focus = state()["focus"]
    mode_before = page.js("document.querySelector('#mode').textContent")
    key("rawKeyDown")
    keyboard_held = state()
    key("keyUp")
    page.ready()
    mode_after = page.js("document.querySelector('#mode').textContent")

    painted_vs_summer = pixel_error(painted, summer)
    held_vs_summer = pixel_error(held_image, summer)
    released_vs_painted = pixel_error(released_image, painted)
    return dict(
        screen_clip_css_px=clip,
        after_pointer_undo=after_click,
        held=held,
        released=released,
        painted_vs_summer=painted_vs_summer,
        held_vs_summer=held_vs_summer,
        released_vs_painted=released_vs_painted,
        remaining_stroke_vs_reference=whole,
        keyboard=dict(
            tab_focus=tab_focus,
            held=keyboard_held,
            before=mode_before,
            after=mode_after,
        ),
        checks=dict(
            painted_sample=painted_vs_summer["changed"] > 0,
            held_original=held["original"] and held_vs_summer["changed"] == 0,
            retained_stroke=after_click["strokes"] == released["strokes"] == "1 笔"
            and whole["changed"] == 0,
            released_painting=not released["original"]
            and released_vs_painted["changed"] == 0,
            keyboard_activation=tab_focus == "mode"
            and not keyboard_held["original"]
            and mode_before != mode_after,
        ),
    )


def measure_draft_reload(page, download):
    """Follow the studio's hard-refresh instruction with committed work in two scenes."""
    page.call(
        "Emulation.setDeviceMetricsOverride",
        width=1440,
        height=980,
        deviceScaleFactor=1,
        mobile=False,
    )

    def select_scene(name):
        page.click(f'#scenes [data-id="{name}"]')
        page.ready()

    def hard_reload():
        origin = page.js("performance.timeOrigin")
        page.call("Page.reload", ignoreCache=True)
        until(lambda: page.js("performance.timeOrigin") != origin)
        page.ready()

    def controls():
        return page.js("""(() => {
          const value = id => document.getElementById(id).value;
          const pick = id => document.querySelector('#' + id + ' [aria-pressed=true]').dataset.id;
          return {scene:pick('scenes'), season:pick('seasons'), tool:document.querySelector('[data-tool][aria-pressed=true]').dataset.tool,
            count:document.getElementById('stroke-count').textContent, mode:document.getElementById('mode').textContent,
            brush:['diameter','strength','softness'].map(id => Number(value(id))), signature:value('signature')};
        })()""")

    bridge = (
        page.painting()
    )  # One autumn stroke and two titled PNGs from the standard route.
    select_scene("temple")
    page.click("#mode")
    page.ready()
    draw_polyline(
        page, ("winter", 95, 65, 84, [(0.45, 0.49), (0.59, 0.45), (0.78, 0.38)])
    )
    first = page.painting()
    draw_polyline(
        page, ("spring", 64, 72, 30, [(0.08, 0.33), (0.21, 0.36), (0.35, 0.40)])
    )
    temple = page.painting()
    page.click('[data-tool="eraser"]')
    # Start editing before the export worker replies, then type with that selection.
    page.js("""{
      document.querySelector('#export-open').click();
      const field = document.querySelector('#inscription');
      field.focus();
      field.select();
    }""")
    until(lambda: page.js("!document.querySelector('#download').disabled"))
    page.call("Input.insertText", text="寺前春雪")
    page.click('[value="quad"]')
    page.replace_text("#inscription", "山寺四时")
    before = controls()
    hard_reload()
    landing = controls()
    storage_bytes = page.js(
        "Object.values(sessionStorage).reduce((n,v) => n+new TextEncoder().encode(v).length, 0)"
    )
    select_scene("temple")
    seen = page.painting()
    differences = {"temple": pixel_error(temple, seen)}
    page.click("#export-open")
    title = "document.querySelector('#inscription').value"
    titles = {"single": page.js(title)}
    page.click('[value="quad"]')
    titles["quad"] = page.js(title)
    page.click("#export-dialog .close-dialog")

    draw_polyline(page, ("autumn", 88, 88, 55, [(0.22, 0.51), (0.30, 0.49)]))
    new_stroke = pixel_error(seen, page.painting())
    page.click("#undo")
    page.ready()
    differences["undo_new_stroke"] = pixel_error(temple, page.painting())
    page.click("#undo")
    page.ready()
    hard_reload()
    second_landing = controls()
    select_scene("temple")
    differences["undo_restored_stroke_after_reload"] = pixel_error(
        first, page.painting()
    )
    select_scene("bridge")
    if page.js(
        "document.querySelector('#mode').getAttribute('aria-pressed') === 'true'"
    ):
        page.click("#mode")
        page.ready()
    differences["bridge"] = pixel_error(bridge, page.painting())
    output = download / "after-reload"
    output.mkdir()
    page.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(output))
    page.click("#export-open")
    sheets = {}
    for layout, suffix in (("single", "画笺"), ("quad", "四季四联")):
        page.click(f'[value="{layout}"]')
        until(lambda: page.js("!document.querySelector('#download').disabled"))
        page.click("#download")
        saved = output / f"江南溪桥-{suffix}.png"
        until(saved.is_file)
        earlier = FIG / f"verify_inscribed_{layout}.png"
        with Image.open(earlier) as original, Image.open(saved) as latest:
            sheets[layout] = dict(
                dimensions=latest.size,
                **pixel_error(original.convert("RGB"), latest.convert("RGB")),
                byte_identical=earlier.read_bytes() == saved.read_bytes(),
            )
    page.click("#export-dialog .close-dialog")
    checks = dict(
        landing=landing == before,
        temple_titles=titles == {"single": "寺前春雪", "quad": "山寺四时"},
        editable_after_reload=new_stroke["changed"] > 0,
        latest_undo=second_landing["scene"] == "temple"
        and second_landing["count"] == "1 笔",
        restored_paintings=all(d["changed"] == 0 for d in differences.values()),
        downloads=all(
            s["byte_identical"] and s["changed"] == 0 for s in sheets.values()
        ),
    )
    return dict(
        before=before,
        landing=landing,
        second_landing=second_landing,
        temple_titles=titles,
        storage_value_utf8_bytes=storage_bytes,
        differences=differences,
        new_stroke=new_stroke,
        sheets=sheets,
        checks=checks,
    )


def run_edge(url, args):
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        profile = Path(tmp) / "profile"
        if args.memory:
            before = physical_memory()
        process = subprocess.Popen(
            [
                os.environ.get(
                    "EDGE_EXE",
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                ),
                "--headless=new",
                "--no-first-run",
                "--disable-extensions",
                "--remote-debugging-port=0",
                f"--user-data-dir={profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            active = profile / "DevToolsActivePort"
            active_lines = until(lambda: read_debug_port(active))
            port = active_lines[0]
            targets = json.load(
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list")
            )
            page = Page(
                next(t["webSocketDebuggerUrl"] for t in targets if t["type"] == "page")
            )
            browser = Page(f"ws://127.0.0.1:{port}" + active_lines[1])
            if args.memory:
                result = measure_demo_memory(page, browser, url, Path(tmp))
                result["physical_before_edge"] = before
            elif args.layers:
                result = measure_brush_layers(page, url, Path(tmp))
            elif args.scene_sheets:
                result = paint_scene_sheets(page, url, Path(tmp))
            else:
                result = verify(page, browser, url, Path(tmp))
            if args.history:
                result["history"] = measure_history(page, Path(tmp))
                assert not page.errors, page.errors
            if args.reload:
                result["reload"] = measure_draft_reload(page, Path(tmp))
                assert not page.errors, page.errors
            if args.drag:
                result["long_drag"] = measure_long_drag(page, Path(tmp))
                assert not page.errors, page.errors
            if not any(
                (
                    args.memory,
                    args.layers,
                    args.history,
                    args.reload,
                    args.drag,
                    args.scene_sheets,
                )
            ):
                result["original_shortcut"] = measure_original_shortcut(page)
                assert not page.errors, page.errors
            result["browser"] = page.call("Browser.getVersion")["product"]
            page.call("Browser.close")
            return result
        finally:
            if process.poll() is None:
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait()


def read_debug_port(active):
    if active.exists():
        lines = active.read_text().splitlines()
        if len(lines) == 2:
            return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--web-dir",
        type=Path,
        default=HERE.parent / "web",
        help="Serve an archived studio's web directory for a same-machine comparison.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--drag",
        action="store_true",
        help="Time a continuous out-and-back stroke on the bridge canopy.",
    )
    mode.add_argument(
        "--history",
        action="store_true",
        help="Measure undo, scene restore and mounting a four-panel sheet.",
    )
    mode.add_argument(
        "--reload",
        action="store_true",
        help="Hard-refresh two editable drafts, undo and compare the titled downloads.",
    )
    mode.add_argument(
        "--memory",
        action="store_true",
        help="Sample three fresh Edge sessions while painting, exporting and switching scenes.",
    )
    mode.add_argument(
        "--layers",
        action="store_true",
        help="Download layered paintings to compare a summer stroke, an eraser and the order of crossing brushstrokes.",
    )
    mode.add_argument(
        "--scene-sheets",
        action="store_true",
        help="Paint and download the temple and pavilion example sheets.",
    )
    args = parser.parse_args()
    (EVIDENCE if args.memory else FIG).mkdir(parents=True, exist_ok=True)
    handler = functools.partial(
        SimpleHTTPRequestHandler, directory=args.web_dir.resolve()
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/index.html"
            if args.memory:
                result = dict(
                    date=date.today().isoformat(),
                    os=platform.platform(),
                    python=platform.python_version(),
                    viewport_css_px=[1440, 980],
                    device_scale_factor=1,
                    periodic_wait_ms=200,
                    method="Three successive launches of installed headless Edge, each with a fresh profile. "
                    "Win32 PrivateUsage, PrivateWorkingSetSize and WorkingSetSize summed over "
                    "SystemInfo.getProcessInfo. Total working sets include shared pages. "
                    "GlobalMemoryStatusEx for system availability. Sizes in MiB. Clock at the midpoint of each read. "
                    "Additional samples at phase ends. Downloads decoded after observation.",
                    runs=[run_edge(url, args) for _ in range(3)],
                )
                name = "verify_memory.json"
            else:
                result = run_edge(url, args)
                name = "verify_studio.json"
                if args.reload:
                    name = "verify_reload.json"
                elif args.layers:
                    name = "brush_layers.json"
                elif args.drag:
                    name = "verify_drag.json"
                elif args.scene_sheets:
                    name = "scene_sheets.json"
            (EVIDENCE / name).write_text(
                json.dumps(result, indent=2) + "\n", encoding="utf-8"
            )
            if "original_shortcut" in result:
                checks = result["original_shortcut"]["checks"]
                assert all(checks.values()), checks
            if args.scene_sheets:
                for scene_id, summer, painted in (
                    ("temple", "山寺清夏", "山寺初雪"),
                    ("pavilion", "湖亭清夏", "亭畔春色"),
                ):
                    sheet = result["scenes"][scene_id]
                    assert sheet["painted"] == sheet["after_brush_switch"] == painted, (
                        sheet
                    )
                    assert sheet["empty"] == summer and sheet["strokes"] == 5, sheet
                assert result["bridge"] == dict(
                    autumn="一溪秋色",
                    two_seasons="溪山小景",
                    winter_erased="一溪秋色",
                    all_erased="溪桥清夏",
                    undo_erase="一溪秋色",
                    manually_blank="",
                ), result["bridge"]
                assert not result["errors"], result["errors"]
            if args.reload:
                failed = [
                    name
                    for name, passed in result["reload"]["checks"].items()
                    if not passed
                ]
                assert not failed, f"Lost work during hard refresh: {', '.join(failed)}"
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
