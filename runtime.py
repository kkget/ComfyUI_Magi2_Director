"""MAGI-2-ComfyUI adapter. No model loading or inference imports at registration."""
from __future__ import annotations

import logging
import re
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from .segment_cache import cache_key, load_cache, save_cache

log = logging.getLogger(__name__)
ENCODER = "qwen3.5_27b_w4a8_int.safetensors"


def registry():
    from nodes import NODE_CLASS_MAPPINGS
    return NODE_CLASS_MAPPINGS


def binding(name):
    cls = registry().get("MAGI2W4A8" + name)
    if cls is None:
        raise RuntimeError(f"缺少 MAGI2W4A8{name}，请安装或更新 MAGI-2-ComfyUI 后重启 ComfyUI")
    return cls


def format_prompt(text):
    cls = registry().get("MAGI2W4A8PromptFormat")
    if cls and text.lstrip().startswith("{"):
        return cls().format(prompt=text, convert_at_tags=False)[0].strip()
    return text


def _backend(name):
    package = binding("TextEncode").__module__.rsplit(".", 1)[0]
    return import_module(package + ".backend." + name)


def readiness(plan):
    """Non-blocking check of the standard MAGI-2 install. No torch or GPU needed."""
    lines = ["默认模型目录检查（不含工作流另指定的路径）"]
    try:
        paths = _backend("paths")
        code = paths.find_magi2_code_dir()
        if code:
            lines.append("已找到 MAGI-2 推理代码。")
        models = paths.discover_models("model")
        if not models:
            lines.append("缺少主模型 magi2_w4a8_int.safetensors 或 w4a8_sharded 分片目录。")
        try:
            paths.find_audio_stats(next(iter(models.values()), code / "ckpt"), code)
        except FileNotFoundError:
            lines.append("缺少 audio_latent_stats.safetensors。")
        required = ["video_decoder", "audio_decoder"]
        if any(s.image is not None or s.continuity or s.references for s in plan.shots):
            required.append("vae")
        for kind in required:
            if paths.DEFAULTS[kind] not in paths.discover_models(kind):
                lines.append(f"未找到默认文件或目录 {paths.DEFAULTS[kind]}。")
        encoder = paths.discover_models("text_encoder").get(ENCODER)
        if encoder is None:
            lines.append(f"未找到默认文本编码器 {ENCODER}。")
        try:
            paths.find_tokenizer_dir(encoder or code / ENCODER, code)
        except FileNotFoundError:
            lines.append("未找到 Qwen3.5-27B 分词器配置。")
        src = (code / "inference/model/text_encoder.py").read_text(encoding="utf-8")
        match = re.search(r"""^TRANSFORMERS_VERSION\s*=\s*["']([^"']+)""", src, re.M)
        try:
            actual = version("transformers")
        except PackageNotFoundError:
            actual = "未安装"
        if match and match[1] != actual:
            lines.append(f"内置编码器要求 transformers=={match[1]}，当前 {actual}。")
        if len(lines) == 2:
            lines.append("已发现默认资源，尚未加载或校验权重。")
    except (ImportError, OSError, RuntimeError, AttributeError) as exc:
        lines.append(f"未完成资源检查，{exc}")
    return "\n".join(lines)


def _image(value):
    if not isinstance(value, Path):
        return value
    import numpy as np
    import torch
    from PIL import Image, ImageOps
    with Image.open(value) as src:
        rgb = ImageOps.exif_transpose(src).convert("RGB")
        return torch.from_numpy(np.asarray(rgb, dtype=np.float32) / 255.0).unsqueeze(0)


def prepare(model, plan, settings):
    """Resolve dependencies and check every reference before any costly sampling."""
    paths = _backend("paths")
    need_refs = any(s.references for s in plan.shots)
    need_frame = any(s.image is not None or s.continuity for s in plan.shots)
    if need_refs and settings.get("clip") is not None:
        raise ValueError("R2V 需要内置 Qwen3.5-27B 视觉编码器，请断开 clip")
    assets = {}
    required = ["video_decoder", "audio_decoder"]
    if need_frame or need_refs:
        required.append("vae")
    if settings.get("clip") is None:
        required.append("text_encoder")
    for name in required:
        assets[name] = paths.resolve_asset(name, settings[name])
    code = model["code_dir"]
    assets["stats"] = paths.find_audio_stats(model["model_path"], code, settings["audio_stats_override"])
    pipe = _backend("pipeline")
    pipe.ensure_magi2_imports(code)
    if "text_encoder" in assets:
        from inference.model.text_encoder import TRANSFORMERS_VERSION
        actual = version("transformers")
        if actual != TRANSFORMERS_VERSION:
            raise RuntimeError(f"MAGI-2 内置文本编码器要求 transformers=={TRANSFORMERS_VERSION}，当前 {actual}。"
                               "请使用匹配的 MAGI-2 环境。纯文生、首帧图生也可外接原生 Qwen3.5-27B CLIP。")
        if assets["text_encoder"].is_file():
            assets["tokenizer_dir"] = paths.find_tokenizer_dir(assets["text_encoder"], code, settings["tokenizer_dir"])
    if need_refs:
        from inference.pipeline.references import parse_groups
        for shot in plan.shots:
            if shot.references:
                try:
                    parse_groups(shot.references["groups"])
                except (ValueError, OSError) as exc:
                    raise ValueError(f"第 {shot.number} 段的参考素材无效，{exc}") from exc
    return assets


def _sample(model, shot, first, params, settings, stats):
    code = str(model["code_dir"])
    cond, = binding("TextEncode")().encode(
        text_encoder=settings["text_encoder"], prompt=shot.prompt, clip=settings.get("clip"),
        references=shot.references, tokenizer_dir=settings["tokenizer_dir"], magi2_code_dir=code,
    )
    first_frame = ref_latents = None
    if first is not None:
        first_frame, = binding("EncodeFrame")().encode(
            vae=settings["vae"], image=first, width=params["width"], height=params["height"], magi2_code_dir=code,
        )
    if shot.references:
        ref_latents, = binding("EncodeReferences")().encode(
            references=shot.references, vae=settings["vae"], audio_decoder=settings["audio_decoder"],
            audio_stats_override=stats, magi2_code_dir=code,
        )
    return binding("Sampler")().sample(
        model=model, cond=cond, batch_size=1, first_frame=first_frame, ref_latents=ref_latents,
        sampler=settings.get("sampler"), sigmas=settings.get("sigmas"),
        save_resume_checkpoint=settings["save_resume_checkpoint"], preview_step=settings["preview_step"],
        **params,
    )[0]


def render(model, plan, settings, assets, cache_root):
    """Stream decoded clips into the final CPU batch without a second full-film copy."""
    import torch
    import comfy.model_management as mm

    fps = plan.fps
    use_cache = settings["segment_cache"]
    lines = [plan.report()]
    if use_cache and any(settings.get(k) is not None for k in ("clip", "sampler", "sigmas")):
        use_cache = False
        lines.append("接入外部 CLIP、SAMPLER 或 SIGMAS 时跳过分段缓存。")
    stats = str(assets["stats"])
    result = soundtrack = None
    start = 0
    sr = 44100
    for pos, shot in enumerate(plan.shots, 1):
        mm.throw_exception_if_processing_interrupted()
        first = result[start-1:start] if shot.continuity else _image(shot.image)
        log.info("MAGI-2 Director %s/%s · #%02d %s · seed %s", pos, len(plan.shots), shot.number, shot.mode, shot.seed)
        params = {k: settings[k] for k in (
            "steps", "top_k", "cache_mode", "sampler_name", "scheduler",
            "video_shift", "audio_shift", "attention_backend",
        )}
        params.update(width=plan.width, height=plan.height, fps=fps, seconds=shot.sampling_seconds(fps), seed=shot.seed)
        key = ""
        if use_cache:
            key = cache_key(model, {**params, **assets, "prompt": shot.prompt}, shot.references, first)
        samples = load_cache(cache_root, key, model) if key else None
        hit = samples is not None
        if not hit:
            samples = _sample(model, shot, first, params, settings, stats)
            if key:
                save_cache(cache_root, key, samples)
        frames, audio, actual_fps = binding("Decode")().decode(
            samples=samples, video_decoder=settings["video_decoder"], audio_decoder=settings["audio_decoder"],
            tile_size=settings["tile_size"], audio_stats_override=stats,
        )
        skip = int(shot.continuity)
        wave = audio["waveform"]
        if (actual_fps != fps or audio["sample_rate"] != sr or wave.shape[:2] != (1, 2)
                or frames.shape[1:] != (plan.height, plan.width, 3) or len(frames) < shot.frames + skip):
            raise RuntimeError(f"第 {shot.number} 段 MAGI-2 解码输出异常，收到 {tuple(frames.shape)} @ {actual_fps} fps，"
                               f"音频 {tuple(wave.shape)} @ {audio['sample_rate']} Hz")
        if result is None:
            result = torch.empty((plan.frame_count, plan.height, plan.width, 3), dtype=frames.dtype, device="cpu")
            soundtrack = torch.zeros((1, 2, round(plan.frame_count * sr / fps)), dtype=wave.dtype, device="cpu")
        stop = start + shot.frames
        result[start:stop].copy_(frames[skip:skip+shot.frames])
        a, b, offset = (round(n * sr / fps) for n in (start, stop, skip))
        keep = wave[..., offset:offset+b-a]
        soundtrack[..., a:a+keep.shape[-1]].copy_(keep)
        lines.append(f"#{shot.number:02d}  {'复用采样缓存' if hit else '已采样'}  ·  解码 {len(frames)} 帧，保留 {shot.frames} 帧")
        start = stop
        del samples, frames, wave, audio, keep, first
    return result, {"waveform": soundtrack, "sample_rate": sr}, fps, start, "\n".join(lines)
