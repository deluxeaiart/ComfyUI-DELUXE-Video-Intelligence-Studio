"""Cut detection, shots, vision-model questions, answers and text exports. Imports nothing from ComfyUI."""
import json
import re

import av
import numpy as np

from . import media

THUMB_W, THUMB_H = 48, 27
FIELDS = [("subject", "Subject"), ("action", "Action"), ("setting", "Setting"), ("camera", "Camera"),
          ("lighting", "Lighting"), ("objects", "Objects"), ("uncertain", "Uncertain")]
KEYS = [k for k, _ in FIELDS]


# ----------------------------------------------------------------------------------------------------- Reading video

def read_small(source, start, seconds, progress=None):
    """Every frame in the range as tiny RGB, plus its time in the file. About 4 kB per frame."""
    frames, times = [], []
    with av.open(source) as container:
        vs = container.streams.video[0]
        vs.thread_type = "AUTO"
        tb = float(vs.time_base)
        if start > 0:
            container.seek(int(start / tb), stream=vs, backward=True, any_frame=False)
        for frame in container.decode(vs):
            if frame.pts is None:
                continue
            t = frame.pts * tb
            if t < start - 1e-6:
                continue
            if t >= start + seconds:
                break
            frames.append(frame.reformat(THUMB_W, THUMB_H, "rgb24", interpolation="AREA").to_ndarray())
            times.append(t)
            if progress and len(frames) % 24 == 0:
                progress(t - start)
    if not frames:
        raise ValueError("No video frames could be read in the selected range.")
    return np.stack(frames), np.asarray(times)


def grab_frames(source_factory, times, max_side=768):
    """The frame on screen at each time, as uint8 RGB arrays."""
    out = []
    with av.open(source_factory()) as container:
        vs = container.streams.video[0]
        vs.thread_type = "AUTO"
        tb = float(vs.time_base)
        for t in times:
            container.seek(max(0, int(t / tb)), stream=vs, backward=True, any_frame=False)
            best = None
            for frame in container.decode(vs):
                if frame.pts is None:
                    continue
                if best is not None and frame.pts * tb > t + 1e-6:
                    break
                best = frame
            if best is None:
                raise ValueError(f"No frame could be read at {t:.2f}s.")
            s = min(1.0, max_side / max(best.width, best.height))
            if s < 1:
                small = best.reformat(max(2, round(best.width * s)), max(2, round(best.height * s)), "rgb24",
                                      interpolation="AREA")
                turns = int(round((getattr(best, "rotation", 0) or 0) / 90)) % 4
                out.append(np.rot90(small.to_ndarray(), turns).copy())
            else:
                out.append(media.upright(best))
    return out


# ---------------------------------------------------------------------------------------------------- Cut detection

def _diff(a, b):
    return np.abs(a.astype(np.float32) - b.astype(np.float32)).mean(axis=tuple(range(1, a.ndim))) / 255.0


def hard_cuts(x, sensitivity):
    """Frame indices where the picture jumps. Each jump is compared with the motion around it, so dark or similar shots
    are found and fast motion is not mistaken for a cut."""
    n = len(x)
    if n < 3:
        return []
    d = np.zeros(n, np.float32)
    for a in range(1, n, 2000):
        b = min(n, a + 2000)
        d[a:b] = _diff(x[a:b], x[a - 1:b - 1])
    least = 0.085 - 0.07 * sensitivity
    ratio = 6.0 - 4.0 * sensitivity
    cuts = []
    for i in np.flatnonzero(d >= least):
        lo, hi = max(1, i - 12), min(n, i + 13)
        around = np.concatenate([d[lo:i], d[i + 1:hi]])
        if len(around) and d[i] < ratio * (np.percentile(around, 80) + 0.004):
            continue
        # a flash or a single broken frame: the old picture comes straight back
        back = [_diff(x[i - 1:i], x[j:j + 1])[0] for j in range(i + 1, min(n, i + 5))]
        came = [_diff(x[j:j + 1], x[i:i + 1])[0] for j in range(max(0, i - 5), i - 1)]
        if (back and min(back) < 0.35 * d[i]) or (came and min(came) < 0.35 * d[i]):
            continue
        cuts.append(int(i))
    return cuts


def soft_cuts(x, fps, sensitivity, taken):
    """Dissolves and fades: halfway through, the picture is the average of the picture before and after."""
    n = len(x)
    least = 0.13 - 0.10 * sensitivity
    found = []
    for seconds in (0.4, 0.8, 1.4):
        half = max(2, int(round(seconds * fps / 2)))
        for i in range(half, n - half, max(1, half // 6)):
            a, b, m = (x[j].astype(np.float32) for j in (i - half, i + half, i))
            size = np.abs(a - b).mean() / 255
            if size < least:
                continue
            q1, q3 = x[i - half // 2].astype(np.float32), x[i + half // 2].astype(np.float32)
            w = (half // 2) / (2 * half)
            err = max(np.abs(m - (a + b) / 2).mean(), np.abs(q1 - (a * (0.5 + w) + b * (0.5 - w))).mean(),
                      np.abs(q3 - (a * (0.5 - w) + b * (0.5 + w))).mean()) / 255 / size
            if err > 0.2:
                continue
            ga, gb = a.mean(-1) - a.mean(), b.mean(-1) - b.mean()
            same = float((ga * gb).sum() / (np.sqrt((ga ** 2).sum() * (gb ** 2).sum()) + 1e-3))
            if same > 0.75:  # same picture getting lighter or darker
                continue
            found.append((-size, err, i))
    kept = []
    for _, _, i in sorted(found):
        if all(abs(i - j) > fps for j in kept + list(taken)):
            kept.append(i)
    return kept


def find_cuts(x, times, sensitivity, min_gap=0.4):
    """Sorted cut times (seconds in the file)."""
    fps = (len(times) - 1) / max(1e-6, times[-1] - times[0]) if len(times) > 1 else 24.0
    hard = hard_cuts(x, sensitivity)
    both = sorted(hard + soft_cuts(x, fps, sensitivity, hard))
    out = []
    for i in both:
        t = float(times[i])
        if t - (out[-1] if out else times[0]) >= min_gap and times[-1] - t >= min_gap / 2:
            out.append(round(t, 4))
    return out


def make_shots(start, end, cuts, max_seconds):
    """Shots between cuts; long takes are divided into parts so their description stays precise."""
    marks = [start] + list(cuts) + [end]
    shots = []
    for k, (a, b) in enumerate(zip(marks, marks[1:])):
        parts = max(1, int(np.ceil((b - a) / max_seconds - 1e-6)))
        for j in range(parts):
            shots.append(dict(index=len(shots) + 1, start=round(a + j * (b - a) / parts, 4),
                              end=round(a + (j + 1) * (b - a) / parts, 4), cut=j == 0 and k > 0))
    return shots


def shot_at(shots, t):
    for s in shots:
        if s["start"] <= t < s["end"]:
            return s
    return None


def sample_times(shot, count):
    a, b = shot["start"], shot["end"]
    if count == 1:
        return [(a + b) / 2]
    return [a + (b - a) * (0.08 + 0.84 * i / (count - 1)) for i in range(count)]


# ----------------------------------------------------------------------------------------------------- Vision model

DETAIL = {
    "quick": "Keep every value to one short sentence.",
    "deep": "Be precise and complete: one to three sentences per value.",
    "director": "Write for a storyboard artist: shot size, angle, where everyone stands in the frame, how the shot begins "
                "and ends. One to three sentences per value.",
    "motion": "Put the detail into action and camera: what moves, direction, order, speed and rhythm of every movement. "
              "Keep the other values short.",
}


def shot_question(shot, times, detail, focus=""):
    stamps = ", ".join(f"{t - shot['start']:.1f}s" for t in times)
    lines = [
        f"These {len(times)} pictures are frames from one video shot, in order, taken at {stamps} of a "
        f"{shot['end'] - shot['start']:.1f} second shot.",
        "Describe only what is visible. Do not invent sound, dialogue, names or events between the frames.",
        "Answer with one JSON object and nothing else. Every value is a plain English string; use \"\" if it is not visible.",
        "{\"subject\": who or what the shot is about (people, animals, objects) and how they look,",
        "\"action\": what happens from the first to the last frame: what the people do, and what moves or changes,",
        "\"setting\": the place and background,",
        "\"camera\": shot size, angle and camera movement,",
        "\"lighting\": light, colours and visual style,",
        "\"objects\": objects that are used or stand out,",
        "\"uncertain\": anything you are not sure about}",
        DETAIL[detail]]
    if focus.strip():
        lines.append("Pay special attention to: " + focus.strip())
    return "\n".join(lines)


def story_question(shots, limit=16000):
    lines = [f"Shot {s['index']} ({clock(s['start'])}): " + " ".join(
        f"{title}: {s[key]}" for key, title in FIELDS[:3] if s.get(key)) for s in shots if s.get("described")]
    text = "\n".join(lines)
    if len(text) > limit:  # keep the whole story in view: shorten every shot instead of dropping the last ones
        each = max(60, limit // len(lines))
        text = "\n".join(line[:each] for line in lines)
    return ("Below are descriptions of the shots of one video, in order. The same subject may be described in different "
            "words in different shots.\nAnswer with one JSON object and nothing else:\n"
            "{\"story\": what happens in the whole video, in three to six sentences,\n"
            "\"subjects\": every different person, animal or main object once, each as \"label: look (shots ...)\", separated by \" | \",\n"
            "\"style\": the overall visual style in one sentence}\nUse only what the descriptions say.\n\n" + text)


def parse_answer(text, keys):
    """The JSON object in a model's answer, also when it is wrapped in other text or cut off."""
    text = text.split("</think>")[-1].strip()
    a, b = text.find("{"), text.rfind("}")
    if a >= 0 and b > a:
        try:
            data = json.loads(text[a:b + 1], strict=False)
            if isinstance(data, dict):
                return {k: _plain(data.get(k)) for k in keys}
        except ValueError:
            pass
    out = {}
    for k in keys:
        m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)' % re.escape(k), text, re.S)
        out[k] = m.group(1).replace('\\"', '"').replace("\\n", " ").strip() if m else ""
    return out


def _plain(value):
    if value is None:
        return ""
    if isinstance(value, dict):
        return ", ".join(f"{k}: {_plain(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return " | ".join(_plain(v) for v in value)
    return str(value).strip()


# ---------------------------------------------------------------------------------------------------- Edits, exports

def edit_key(shot):
    return f"{round(shot['start'] * 1000)}-{round(shot['end'] * 1000)}"


def apply_edits(shots, edits_json):
    """Corrections typed in the dashboard. They belong to a time range, so they vanish safely when the cuts change."""
    if isinstance(edits_json, dict):
        edits = edits_json
    else:
        try:
            edits = json.loads(edits_json) if edits_json.strip() else {}
        except ValueError:
            edits = {}
    out = []
    for s in shots:
        change = edits.get(edit_key(s)) if isinstance(edits, dict) else None
        if isinstance(change, dict):
            s = dict(s, **{k: str(v) for k, v in change.items() if k in KEYS}, edited=True)
            s["described"] = any(s.get(k) for k in KEYS)
        out.append(s)
    return out


def clock(t):
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m):02}:{s:05.2f}"


def shot_text(shot):
    lines = [f"{title}: {shot[key]}" for key, title in FIELDS if shot.get(key)]
    lines += [f"Speech: {d['text']}" for d in shot.get("speech", [])]
    return "\n".join(lines) or "Not described."


def shot_prompt(shot, style=""):
    keys = ["subject", "action", "setting", "camera", "lighting"]
    parts = [shot[k].strip().rstrip(".") + "." for k in keys if (shot.get(k) or "").strip()]
    if style and parts:
        parts.append(style.strip().rstrip(".") + ".")
    return " ".join(parts)


def report_text(a):
    v = a["video"]
    lines = ["VIDEO ANALYSIS", f"Source: {v['name']}", f"Size: {v['width']} x {v['height']}, {v['fps']:.3g} fps",
             f"Range: {clock(a['start'])} - {clock(a['end'])}", f"Shots: {len(a['shots'])}, cuts: {a['cuts']}", ""]
    for title, key in (("STORY", "story"), ("SUBJECTS", "subjects"), ("STYLE", "style")):
        if a.get(key):
            lines += [title, a[key].replace(" | ", "\n"), ""]
    for s in a["shots"]:
        lines += [f"SHOT {s['index']}  {clock(s['start'])} - {clock(s['end'])}", shot_text(s), ""]
    lines += ["Descriptions are automatic and can be wrong."] + a["warnings"]
    return "\n".join(lines)


def storyboard_text(a, aspect):
    return ("Create a detailed visual storyboard from the video analysis below.\n"
            f"Draw the panels in {aspect} format, one panel per shot, more only if a shot needs them.\n"
            "Keep the visual style, the order, the people, actions, objects, places and camera framing of the source.\n"
            "The same subject looks the same in every panel. If I add reference images, use them for identity.\n"
            "Do not invent events, people or dialogue. Point out missing or uncertain details.\n\n" + report_text(a))
