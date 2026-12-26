"""Video reading helpers (PyAV): probe and upright frames."""
import av
import numpy as np

FPS = 24


def upright(frame):
    """rgb24 array with the rotation flag of phone videos applied."""
    rgb = frame.to_ndarray(format="rgb24")
    turns = int(round((getattr(frame, "rotation", 0) or 0) / 90)) % 4
    return np.rot90(rgb, turns).copy() if turns else rgb


def _stream_seconds(container, stream):
    if stream.duration is not None and stream.time_base is not None:
        return float(stream.duration * stream.time_base)
    if container.duration is not None:
        return container.duration / 1_000_000
    return None


def probe(source):
    """(width, height, fps, seconds, has_audio) of a video file or buffer."""
    with av.open(source) as container:
        vs = container.streams.video[0]
        fps = float(vs.average_rate) if vs.average_rate else float(FPS)
        seconds = _stream_seconds(container, vs)
        w, h = vs.codec_context.width, vs.codec_context.height
        first = next(container.decode(vs), None)
        if first is not None and round((getattr(first, "rotation", 0) or 0) / 90) % 2:
            w, h = h, w
        return w, h, fps, seconds, len(container.streams.audio) > 0
