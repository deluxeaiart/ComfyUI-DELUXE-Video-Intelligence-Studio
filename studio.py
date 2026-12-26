"""Backend of the Video Intelligence Studio: uploads, analysis jobs, model loading and the web routes."""
import asyncio
import gc
import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote

from aiohttp import web
from PIL import Image

from . import engine as E
from . import media

LOG = logging.getLogger("DELUXE Video Intelligence Studio")
PREFIX = "/deluxe_vi_studio"
WEB = Path(__file__).resolve().parent / "web"
VIDEO_TYPES = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
MODES = {"quick": "quick", "deep": "deep", "director": "director", "motion": "motion"}
NO_MODEL = "none"


def log(msg):
    LOG.info("[DELUXE Video Intelligence Studio] %s", msg)


# ------------------------------------------------------------------------------------------------------ Vision model

def list_models():
    """Files in models/text_encoders. Files that cannot describe pictures are marked, not hidden."""
    import folder_paths
    out = []
    for name in sorted(folder_paths.get_filename_list("text_encoders")):
        low = os.path.basename(name).lower()
        bad = "minimax" in low or "h3" in low.replace("qwen3", "")
        likely = "qwen" in low and "vl" in low and not bad
        out.append(dict(name=name, likely=likely, note="Video-generation text encoder: cannot describe pictures" if bad else ""))
    return sorted(out, key=lambda m: (not m["likely"], m["name"].lower()))


def load_vision(name):
    import comfy.sd
    import folder_paths
    path = folder_paths.get_full_path_or_raise("text_encoders", name)
    return comfy.sd.load_clip(ckpt_paths=[path], embedding_directory=folder_paths.get_folder_paths("embeddings"),
                              clip_type=comfy.sd.CLIPType.STABLE_DIFFUSION)


def release_models():
    try:
        import comfy.model_management as mm
        mm.unload_all_models()
        gc.collect()
        mm.soft_empty_cache()
    except Exception:  # memory cleanup must never fail an analysis
        pass


def ask(clip, question, images, max_length):
    """One answer from the vision model. Pictures are float tensors [1, H, W, 3]."""
    model = getattr(clip, "cond_stage_model", None)
    if any(c.__module__ == "comfy.text_encoders.minimax" for c in type(model).__mro__):
        raise ValueError("This file is the video-generation text encoder. It cannot describe pictures. "
                         "Choose a complete Qwen3-VL file (2B, 4B or 8B).")
    try:
        tokens = clip.tokenize(question, images=images, min_length=1, thinking=False)
        ids = clip.generate(tokens, do_sample=False, max_length=max_length, repetition_penalty=1.05, seed=0)
    except (AttributeError, NotImplementedError, TypeError) as exc:
        raise ValueError("This file cannot describe pictures. Choose a complete Qwen3-VL file (2B, 4B or 8B). "
                         f"({type(exc).__name__}: {exc})") from exc
    return clip.decode(ids)


def to_tensor(picture):
    import torch
    return torch.from_numpy(picture).float().div(255).unsqueeze(0)


# ---------------------------------------------------------------------------------------------------------- Jobs

def valid_id(value):
    return bool(re.fullmatch(r"[0-9a-f]{32}", str(value)))


def clean_settings(raw):
    s = raw or {}
    num = lambda k, d, lo, hi, cast: cast(max(lo, min(hi, cast(s.get(k, d)))))
    return dict(mode=MODES.get(s.get("mode"), "deep"), model=str(s.get("model") or NO_MODEL)[:300],
                frames=num("frames", 4, 1, 12, int), sensitivity=num("sensitivity", 0.5, 0.0, 1.0, float),
                max_shot=num("max_shot", 10.0, 2.0, 120.0, float), focus=str(s.get("focus") or "")[:500])


class Cancelled(Exception):
    pass


class Studio:
    def __init__(self, root, input_dir):
        self.root = Path(root)
        self.jobs_dir = self.root / "jobs"
        self.uploads = self.root / "uploads"
        self.input_dir = Path(input_dir)
        for d in (self.jobs_dir, self.uploads):
            d.mkdir(parents=True, exist_ok=True)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="DELUXE_VI")
        self.lock = threading.RLock()
        self.live = {}      # job id -> dict(progress, stage, cancel)
        self.loaded = None  # (model name, clip) while a job is running
        for p in self.jobs_dir.glob("*/report.json"):  # a job left running by a closed ComfyUI can be continued
            try:
                r = json.loads(p.read_text(encoding="utf-8"))
                if r.get("state") in ("running", "queued"):
                    r["state"], r["stage"] = "interrupted", "Stopped. Press Continue to go on where it stopped."
                    self.save(r)
            except (OSError, ValueError):
                continue

    # --- files
    def path_of(self, job_id):
        return self.jobs_dir / job_id / "report.json"

    def load(self, job_id):
        p = self.path_of(job_id)
        return json.loads(p.read_text(encoding="utf-8")) if valid_id(job_id) and p.is_file() else None

    def save(self, report):
        p = self.path_of(report["id"])
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)

    def input_videos(self):
        found = []
        if self.input_dir.is_dir():
            for dirpath, dirs, names in os.walk(self.input_dir):
                dirs[:] = [d for d in dirs if d not in ("3d", "_output_images_will_be_put_here")][:50]
                for n in names:
                    if Path(n).suffix.lower() in VIDEO_TYPES:
                        found.append(os.path.relpath(os.path.join(dirpath, n), self.input_dir).replace(os.sep, "/"))
                if len(found) > 500:
                    break
        return sorted(found, key=str.lower)

    def resolve_input(self, name):
        root = self.input_dir.resolve()
        path = (root / name).resolve()
        try:
            inside = os.path.commonpath((str(path), str(root))) == str(root)
        except ValueError:
            inside = False
        return path if inside and path.is_file() and path.suffix.lower() in VIDEO_TYPES else None

    # --- jobs
    def register(self, name, path, settings):
        info = media.probe(str(path))
        w, h, fps, seconds, has_audio = info
        if not seconds or seconds <= 0:
            raise ValueError("The length of this video could not be read.")
        job_id = uuid.uuid4().hex
        r = dict(id=job_id, state="queued", stage="Waiting", progress=0.0, created=time.time(),
                 video=dict(name=name, width=w, height=h, fps=fps, duration=seconds), settings=clean_settings(settings),
                 video_file=str(path), shots=[], cuts=0, story="", subjects="", style="", warnings=[], edits={})
        self.save(r)
        self.start(job_id)
        return job_id

    def start(self, job_id):
        with self.lock:
            self.live[job_id] = dict(cancel=False)
        self.pool.submit(self.work, job_id)

    def update(self, r, stage=None, progress=None):
        if stage is not None:
            r["stage"] = stage
        if progress is not None:
            r["progress"] = round(progress, 4)
        self.save(r)
        if self.live.get(r["id"], {}).get("cancel"):
            raise Cancelled()

    def work(self, job_id):
        r = self.load(job_id)
        if not r:
            return
        try:
            r["state"] = "running"
            self.update(r, "Reading the video", 0.01)
            self.analyze(r)
            r["state"], r["stage"], r["progress"] = "completed", "Done", 1.0
            self.save(r)
        except Cancelled:
            r["state"], r["stage"] = "interrupted", "Stopped. Press Continue to go on where it stopped."
            self.save(r)
        except Exception as exc:
            LOG.exception("analysis failed")
            r["state"], r["stage"] = "error", f"{type(exc).__name__}: {str(exc)[:600]}"
            self.save(r)
        finally:
            self.loaded = None
            release_models()

    def analyze(self, r):
        s, v = r["settings"], r["video"]
        src = r["video_file"]
        folder = self.jobs_dir / r["id"]
        total = float(v["duration"])
        if not r.get("cut_list_done"):
            def prog(t):
                self.update(r, "Looking for cuts", 0.01 + 0.19 * min(1.0, t / total))
            small, times = E.read_small(src, 0.0, total, prog)
            cuts = E.find_cuts(small, times, s["sensitivity"])
            r["end"] = float(min(total, times[-1] + 1 / max(1.0, v["fps"])))
            r["cut_times"], r["cut_list_done"] = cuts, True
            del small
        r["cuts"] = len(r["cut_times"])
        shots = E.make_shots(0.0, r["end"], r["cut_times"], s["max_shot"])
        old = {x["key"]: x for x in r.get("shots", []) if x.get("done")}
        for sh in shots:
            sh["key"] = E.edit_key(sh)
            sh.update({k: old[sh["key"]].get(k, "") for k in E.KEYS} if sh["key"] in old else {})
            sh["done"] = sh["key"] in old
            sh["thumb"] = f"shot-{sh['key']}.jpg"
        r["shots"] = shots
        self.save(r)

        clip = None
        if s["model"] != NO_MODEL:
            self.update(r, "Loading the vision model", 0.2)
            clip = load_vision(s["model"])
            self.loaded = (s["model"], clip)
        else:
            r["warnings"] = ["No vision model chosen: cuts and pictures only, no descriptions."]
        n = len(shots)
        for i, sh in enumerate(shots):
            self.update(r, f"Describing shot {i + 1} of {n}" if clip else f"Making pictures {i + 1} of {n}", 0.2 + 0.75 * i / n)
            thumb = folder / sh["thumb"]
            if not thumb.exists() or (clip is not None and not sh["done"]):
                times = E.sample_times(sh, s["frames"] if clip else 1)
                stills = E.grab_frames(lambda: src, times, 768)
                if not thumb.exists():
                    im = Image.fromarray(stills[len(stills) // 2])
                    im.thumbnail((480, 480))
                    im.save(thumb, quality=88)
                if clip is not None and not sh["done"]:
                    raw = ask(clip, E.shot_question(sh, times, s["mode"], s["focus"]), [to_tensor(f) for f in stills], 700)
                    answer = E.parse_answer(raw, E.KEYS)
                    if any(answer.values()):
                        sh.update(answer)
                    else:
                        r["warnings"].append(f"Shot {sh['index']}: the vision model gave no usable answer.")
                    sh["done"] = True
            sh["described"] = any(sh.get(k) for k in E.KEYS)
            self.save(r)
        if clip is not None and any(x["described"] for x in shots):
            self.update(r, "Writing the story", 0.96)
            saved = E.parse_answer(ask(clip, E.story_question(shots), [], 900), ["story", "subjects", "style"])
            r.update(saved)

    # --- views of a job
    def view(self, r, with_edits=True):
        out = {k: v for k, v in r.items() if k not in ("video_file", "cut_times", "cut_list_done")}
        shots = E.apply_edits(r["shots"], r.get("edits") or {}) if with_edits else r["shots"]
        out["shots"] = [dict(s, text=E.shot_text(s)) for s in shots]
        return out

    def analysis(self, r):
        shots = E.apply_edits(r["shots"], r.get("edits") or {})
        return dict(video=dict(name=r["video"]["name"], width=r["video"]["width"], height=r["video"]["height"],
                               fps=r["video"]["fps"]), start=0.0, end=r.get("end", r["video"]["duration"]), cuts=r["cuts"],
                    shots=shots, warnings=r.get("warnings", []), story=r.get("story", ""), subjects=r.get("subjects", ""),
                    style=r.get("style", ""))

    def runs(self, limit=20):
        out = []
        for p in sorted(self.jobs_dir.glob("*/report.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
            try:
                r = json.loads(p.read_text(encoding="utf-8"))
                out.append(dict(id=r["id"], state=r["state"], name=r["video"]["name"], shots=len(r["shots"]), created=r["created"]))
            except (OSError, ValueError, KeyError):
                continue
        return out


# ---------------------------------------------------------------------------------------------------------- Routes

def make_routes(studio, routes=None):
    """Registers the studio's routes on `routes` (ComfyUI's route table) or on a new table."""
    routes = web.RouteTableDef() if routes is None else routes

    def job_or_404(req):
        r = studio.load(req.match_info.get("job", ""))
        if not r:
            raise web.HTTPNotFound(text="This analysis was not found.")
        return r

    @routes.get(PREFIX)
    async def home_redirect(req):
        raise web.HTTPFound(PREFIX + "/")

    @routes.get(PREFIX + "/")
    async def home(req):
        return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    @routes.get(PREFIX + "/web/{name}")
    async def static(req):
        name = req.match_info["name"]
        if name not in ("app.css", "app.js"):
            raise web.HTTPNotFound()
        return web.FileResponse(WEB / name, headers={"Cache-Control": "no-cache"})

    @routes.get(PREFIX + "/api/setup")
    async def setup(req):
        return web.json_response(dict(models=await asyncio.to_thread(list_models), videos=await asyncio.to_thread(studio.input_videos),
                                      runs=studio.runs()))

    @routes.post(PREFIX + "/api/upload")
    async def upload(req):
        raw = unquote(str(req.headers.get("X-File-Name", "video.mp4")))
        name = re.sub(r"[^A-Za-z0-9._() -]", "_", Path(raw.replace("\\", "/")).name)[:150] or "video.mp4"
        ext = Path(name).suffix.lower()
        if ext not in VIDEO_TYPES:
            raise web.HTTPBadRequest(text="This file type is not supported. Use MP4, MOV, WEBM, MKV, AVI or M4V.")
        token = uuid.uuid4().hex
        path = studio.uploads / (token + ext)
        size = 0
        try:
            with path.open("wb") as f:
                async for chunk in req.content.iter_chunked(1 << 20):
                    size += len(chunk)
                    f.write(chunk)
            if not size:
                raise web.HTTPBadRequest(text="The file is empty.")
            info = await asyncio.to_thread(media.probe, str(path))
        except web.HTTPException:
            path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            path.unlink(missing_ok=True)
            raise web.HTTPBadRequest(text=f"This video could not be read: {str(exc)[:300]}") from exc
        w, h, fps, seconds, _ = info
        return web.json_response(dict(token=token, name=name, video=dict(width=w, height=h, fps=fps, duration=seconds)))

    @routes.post(PREFIX + "/api/analyze")
    async def analyze(req):
        body = await req.json()
        source = body.get("source") or {}
        if source.get("kind") == "upload" and valid_id(source.get("token", "")):
            matches = list(studio.uploads.glob(source["token"] + ".*"))
            path, name = (matches[0], str(source.get("name") or matches[0].name)) if matches else (None, "")
        elif source.get("kind") == "input":
            path = studio.resolve_input(str(source.get("name", "")))
            name = Path(str(source.get("name", ""))).name
        else:
            path, name = None, ""
        if path is None:
            raise web.HTTPBadRequest(text="The video was not found. Choose it again.")
        try:
            job_id = await asyncio.to_thread(studio.register, name, path, body.get("settings"))
        except Exception as exc:
            raise web.HTTPBadRequest(text=str(exc)[:400]) from exc
        return web.json_response(dict(job=job_id), status=202)

    @routes.get(PREFIX + "/api/jobs/{job}")
    async def report(req):
        return web.json_response(studio.view(job_or_404(req)))

    @routes.post(PREFIX + "/api/jobs/{job}/cancel")
    async def cancel(req):
        job_or_404(req)
        with studio.lock:
            if req.match_info["job"] in studio.live:
                studio.live[req.match_info["job"]]["cancel"] = True
        return web.json_response(dict(ok=True))

    @routes.post(PREFIX + "/api/jobs/{job}/continue")
    async def resume(req):
        r = job_or_404(req)
        if r["state"] not in ("interrupted", "error"):
            raise web.HTTPConflict(text="Only a stopped analysis can be continued.")
        r["state"], r["stage"] = "queued", "Waiting"
        studio.save(r)
        studio.start(r["id"])
        return web.json_response(dict(ok=True))

    @routes.get(PREFIX + "/api/jobs/{job}/video")
    async def video(req):
        r = job_or_404(req)
        f = Path(r["video_file"])
        if not f.is_file():
            raise web.HTTPNotFound(text="The video file is gone.")
        return web.FileResponse(f, headers={"Cache-Control": "private, max-age=600"})

    @routes.get(PREFIX + "/api/jobs/{job}/thumb/{name}")
    async def thumb(req):
        r = job_or_404(req)
        name = req.match_info["name"]
        if not re.fullmatch(r"shot-[0-9]+-[0-9]+\.jpg", name):
            raise web.HTTPNotFound()
        f = studio.jobs_dir / r["id"] / name
        if not f.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(f, headers={"Cache-Control": "private, max-age=600"})

    @routes.post(PREFIX + "/api/jobs/{job}/edit")
    async def edit(req):
        r = job_or_404(req)
        body = await req.json()
        key, fields = str(body.get("key", "")), body.get("fields") or {}
        if not any(s["key"] == key for s in r["shots"]):
            raise web.HTTPNotFound(text="Shot not found.")
        cleaned = {k: str(v)[:4000] for k, v in fields.items() if k in E.KEYS}
        edits = r.setdefault("edits", {})
        if cleaned:
            edits[key] = {**edits.get(key, {}), **cleaned}
        else:
            edits.pop(key, None)
        studio.save(r)
        return web.json_response(studio.view(r))

    @routes.get(PREFIX + "/api/jobs/{job}/export")
    async def export(req):
        r = job_or_404(req)
        a = studio.analysis(r)
        kind = req.query.get("kind", "storyboard")
        described = any(s.get("described") for s in a["shots"])
        if kind == "storyboard":
            if not described:
                raise web.HTTPConflict(text="There are no descriptions yet. Run the analysis with a vision model first.")
            text = E.storyboard_text(a, req.query.get("aspect", "16:9"))
        elif kind == "prompts":
            if not described:
                raise web.HTTPConflict(text="There are no descriptions yet. Run the analysis with a vision model first.")
            text = "\n\n".join(f"{i + 1}. {p}" for i, p in enumerate(E.shot_prompt(s, a["style"]) for s in a["shots"]) if p)
        elif kind == "analysis":
            text = E.report_text(a)
        elif kind == "json":
            text = json.dumps(a, ensure_ascii=False, indent=2)
        else:
            raise web.HTTPBadRequest(text="Unknown export type.")
        if req.query.get("download") == "1":
            ext = "json" if kind == "json" else "txt"
            return web.Response(text=text, content_type="application/json" if ext == "json" else "text/plain", charset="utf-8",
                                headers={"Content-Disposition": f'attachment; filename="video-analysis-{kind}.{ext}"'})
        return web.json_response(dict(text=text))

    return routes
