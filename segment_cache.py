"""Optional, content-addressed cache of single-shot MAGI-2 video/audio latents."""

import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, is_dataclass
from pathlib import Path

log = logging.getLogger(__name__)


def _stamp(path):
    stat = path.stat()
    return str(path), stat.st_size, stat.st_mtime_ns


def _identity(value, field=""):
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, dict):
        return {k: _identity(v, k) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_identity(v, field) for v in value]
    if isinstance(value, Path) or (
        isinstance(value, str) and value and field != "prompt"
        and (field == "path" or field.endswith(("_path", "_dir")) or Path(value).is_absolute())
    ):
        path = Path(value).resolve()
        if field in ("code_dir", "magi2_code_dir"):
            files = [path / "configs" / "magi2.json", *(path / "inference").rglob("*.py")]
        elif field == "model_path" and (path.is_dir() or path.name.endswith(".index.json")):
            # Inspect the index, never the checkpoint contents or unrelated files on the drive.
            index = path / "model.safetensors.index.json" if path.is_dir() else path
            shards = set(json.loads(index.read_text(encoding="utf-8"))["weight_map"].values())
            files = [index, *(index.parent / name for name in shards)]
        elif path.is_dir():
            files = [p for p in path.iterdir() if p.is_file()]
            files.extend((path / "pretrained_weight").glob("*.pyt"))
        else:
            return _stamp(path)
        return str(path), [_stamp(p) for p in sorted(files)]
    return value


def _digest(metadata, *tensors):
    import torch

    h = hashlib.sha256(json.dumps(metadata, sort_keys=True, allow_nan=False).encode())
    for t in tensors:
        h.update(str((tuple(t.shape), t.dtype)).encode())
        h.update(t.detach().cpu().contiguous().view(torch.uint8).numpy())
    return h.hexdigest()


def cache_key(model, options, references, first_image):
    """Invalidate on changes to any input, including a previous shot's last frame."""
    try:
        identity = _identity([1, model, options, references])
        return _digest(identity) if first_image is None else _digest(identity, first_image)
    except Exception as exc:
        log.warning("Skipping MAGI-2 shot cache, cannot fingerprint inputs: %s", exc)
        return ""


def _path(root, key):
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Invalid cache key")
    return Path(root) / (key + ".safetensors")


def load_cache(root, key, model):
    if not key:
        return None
    try:
        from safetensors import safe_open

        path = _path(root, key)
        if not path.is_file():
            return None
        with safe_open(str(path), framework="pt", device="cpu") as f:
            meta = f.metadata()
            if meta["key"] != key:
                raise ValueError("Cache key mismatch")
            video, audio = f.get_tensor("video_lat"), f.get_tensor("audio_lat")
            checksum = meta.pop("checksum")
            if checksum != _digest(meta, video, audio):
                raise ValueError("Cache checksum mismatch")
        width, height, fps = int(meta["width"]), int(meta["height"]), float(meta["fps"])
        if (video.ndim != 4 or video.shape[0] != 48 or video.shape[-2:] != (height // 16, width // 16)
                or audio.ndim != 2 or audio.shape[1] != 64 or fps not in (12.5, 25)):
            raise ValueError("Unexpected MAGI-2 latent dimensions or fps")
        return {
            "video_lat": video, "audio_lat": audio, "video_lats": [video], "audio_lats": [audio],
            "width": width, "height": height, "fps": fps, "batch_size": 1,
            "model_path": model["model_path"], "code_dir": model["code_dir"],
            "recommended_tile_size": int(meta["recommended_tile_size"]),
        }
    except Exception as exc:
        log.warning("Ignoring invalid MAGI-2 shot cache: %s", exc)
        return None


def save_cache(root, key, samples):
    if not key:
        return
    try:
        from safetensors.torch import save_file

        path = _path(root, key)
        if samples.get("batch_size", 1) != 1:
            raise ValueError("Only single-shot samples can be cached")
        tensors = {k: samples[k].detach().cpu().contiguous() for k in ("video_lat", "audio_lat")}
        meta = {k: str(samples[k]) for k in ("width", "height", "fps")}
        meta.update(key=key, recommended_tile_size=str(samples.get("recommended_tile_size", 512)))
        meta["checksum"] = _digest(meta, *tensors.values())
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            pass
        try:
            save_file(tensors, tmp.name, metadata=meta)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    except Exception as exc:
        log.warning("Cannot write MAGI-2 shot cache: %s", exc)
