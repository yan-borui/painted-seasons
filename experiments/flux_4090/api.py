import base64
import io
import json
import sys
import threading
import time
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import urlopen, Request
from PIL import Image

sys.path.insert(0, "tools")
from studio_ai_server import SynthesisEngine, make_handler, resolve_model_source

output = Path(sys.argv[1])
engine = SynthesisEngine(*resolve_model_source(str(Path("model").resolve())))


def request(route, body=None):
    payload = json.dumps(body).encode() if body else None
    req = Request(
        url + route, data=payload, headers={"Content-Type": "application/json"}
    )
    with urlopen(req, timeout=120) as response:
        return json.load(response)


with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(engine)) as server:
    url = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        health = request("/api/health")
        print(health)
        assert health["ok"] and health["device"] == "cuda" and health["modelCached"]
        summer = base64.b64encode(
            Path("web/art/bridge/summer.webp").read_bytes()
        ).decode()
        job_id = request(
            "/api/synthesize",
            dict(image="data:image/webp;base64," + summer, geoLock=True, seed=42),
        )["jobId"]
        progress = []
        while True:
            job = request("/api/jobs/" + job_id)
            observation = [job["stage"], job["progress"]]
            if not progress or observation != progress[-1]:
                progress.append(observation)
                print(observation)
            if job["status"] in ("done", "error", "cancelled"):
                break
            time.sleep(0.5)
        assert job["status"] == "done", job.get("error")
        assert set(job["images"]) == {"spring", "summer", "autumn", "winter"}
        sizes = {}
        for season, data in job["images"].items():
            png = base64.b64decode(data.split(",", 1)[1], validate=True)
            with Image.open(io.BytesIO(png)) as image:
                image.load()
                assert image.format == "PNG" and image.size == (768, 768)
                sizes[season] = image.size
            (output / ("api_" + season + ".png")).write_bytes(png)
        record = dict(
            health=health, progress=progress, sizes=sizes, elapsedSec=job["elapsedSec"]
        )
        (output / "api.json").write_text(json.dumps(record, indent=2))
    finally:
        server.shutdown()
        thread.join()
