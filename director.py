"""ComfyUI registration and execution of MAGI-2 timeline nodes."""
from __future__ import annotations

import json
from pathlib import Path

from . import runtime
from .timeline import DEFAULT_TIMELINE, build_plan, resolve_media


def _timeline_inputs():
    return {
        "timeline_data": ("STRING", {"default": DEFAULT_TIMELINE, "dynamicPrompts": False}),
        "width": ("INT", {"default": 640, "min": 64, "max": 2048, "step": 16}),
        "height": ("INT", {"default": 352, "min": 64, "max": 2048, "step": 16}),
        "fps": (["12.5", "25"], {"default": "12.5"}),
        "base_seed": ("INT", {"default": 42, "min": 0, "max": 0xFFFFFFFF, "control_after_generate": False}),
    }


def _media_inputs():
    return {
        "first_image": ("IMAGE", {"tooltip": "未单独上传首帧的 I2V 分镜使用此图，支持单图或按顺序提供的批次。"}),
        "references": ("MAGI2_REF_SPEC", {"tooltip": "接 MAGI-2 Reference Media。顺序为公共、本段、外接，限 R2V。"}),
    }


def _render_inputs():
    # Resolve choices on /object_info, after all custom nodes have registered.
    # Don't guess an encoder from unrelated Qwen checkpoints in the shared models folder.
    reg = runtime.registry()
    def choices(name, field, default):
        cls = reg.get("MAGI2W4A8" + name)
        values = cls.INPUT_TYPES()["required"][field][0] if cls else []
        if field == "text_encoder":
            values = [v for v in values if v != "auto"]
        return (list(dict.fromkeys([default, *values])), {"default": default})

    sampler = reg.get("MAGI2W4A8Sampler")
    schema = sampler.INPUT_TYPES() if sampler else {}
    supported = {**schema.get("required", {}), **schema.get("optional", {})}
    return {
        "steps": ("INT", {"default": 16, "min": 1, "max": 32}),
        "top_k": ("INT", {"default": 8, "min": 1, "max": 8}),
        "cache_mode": supported.get("cache_mode", (["Off (Exact)"],)),
        "sampler_name": supported.get("sampler_name", (["euler"],)),
        "scheduler": supported.get("scheduler", (["magi2_shifted"],)),
        "video_shift": ("FLOAT", {"default": 7.0, "min": 0.5, "max": 15.0, "step": 0.5}),
        "audio_shift": ("FLOAT", {"default": 3.0, "min": 0.5, "max": 15.0, "step": 0.5}),
        "attention_backend": supported.get("attention_backend", (["Default"],)),
        "preview_step": ("INT", {"default": 0, "min": 0, "max": 32}),
        "save_resume_checkpoint": ("BOOLEAN", {"default": False}),
        "segment_cache": ("BOOLEAN", {"default": False}),
        "text_encoder": choices("TextEncode", "text_encoder", runtime.ENCODER),
        "video_decoder": choices("Decode", "video_decoder", "turbo_vae"),
        "audio_decoder": choices("Decode", "audio_decoder", "ear_vae"),
        "vae": choices("EncodeFrame", "vae", "Wan2.2_VAE.pth"),
        "tile_size": ("INT", {"default": -1, "min": -1, "max": 2048}),
        "tokenizer_dir": ("STRING", {"default": "", "dynamicPrompts": False}),
        "audio_stats_override": ("STRING", {"default": "", "dynamicPrompts": False}),
    }


def _plan(timeline_data, width, height, fps, base_seed, first_image, references):
    import folder_paths
    return build_plan(timeline_data, width, height, fps, base_seed, folder_paths.get_input_directory(),
                      first_image, references, runtime.format_prompt)


class _DirectorBase:
    CATEGORY = "MAGI-2/Director"

    @classmethod
    def IS_CHANGED(cls, timeline_data, **kwargs):
        # ComfyUI already tracks literal widget and wire changes. Also invalidate
        # when an uploaded file is replaced in-place between runs.
        import folder_paths
        try:
            data = json.loads(timeline_data)
            files = set()
            for block in [data.get("global", {}), *data["segments"]]:
                if block.get("firstImage"):
                    files.add(("image", block["firstImage"]))
                files.update((r["kind"], r["file"]) for r in block.get("refs", []))
            stamps = []
            for kind, name in sorted(files):
                try:
                    path = resolve_media(folder_paths.get_input_directory(), name, kind)
                    info = path.stat()
                    stamps.append((name, info.st_size, info.st_mtime_ns))
                except (ValueError, OSError, KeyError):
                    stamps.append((name, None))
            return json.dumps(stamps)
        except (KeyError, TypeError, AttributeError, ValueError):
            return float("nan")


class MAGI2DirectorPlan(_DirectorBase):
    DESCRIPTION = "编辑并检查分镜、素材、提示词引用和帧数。可独立运行，无需模型。timeline 输出可连接到 MAGI-2 导演台。"
    RETURN_TYPES = ("MAGI2_TIMELINE", "STRING", "INT")
    RETURN_NAMES = ("timeline", "report", "frame_count")
    OUTPUT_NODE = True
    FUNCTION = "plan"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": _timeline_inputs(), "optional": _media_inputs()}

    def plan(self, timeline_data, width, height, fps, base_seed, first_image=None, references=None):
        plan = _plan(timeline_data, width, height, fps, base_seed, first_image, references)
        report = plan.report() + "\n\n" + runtime.readiness(plan)
        return {"ui": {"magi2_report": [report]}, "result": (plan, report, plan.frame_count)}


class MAGI2Director(_DirectorBase):
    DESCRIPTION = "MAGI-2 多段音视频导演台。连接 MAGI-2 W4A8 Load Model，输出接 CreateVideo 和 SaveVideo。"
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT", "INT", "STRING")
    RETURN_NAMES = ("images", "audio", "fps", "frame_count", "report")
    FUNCTION = "direct"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {"model": ("MAGI2_MODEL",), **_timeline_inputs(), **_render_inputs()},
            "optional": {
                **_media_inputs(),
                "timeline": ("MAGI2_TIMELINE", {"tooltip": "外部分镜预检优先，包括尺寸、帧率、种子、素材。"}),
                "clip": ("CLIP", {"tooltip": "仅 T2V/I2V 可接原生 Qwen3.5-27B。R2V 须断开。"}),
                "sampler": ("SAMPLER",),
                "sigmas": ("SIGMAS",),
            },
        }

    def direct(self, model, timeline_data, width, height, fps, base_seed,
               first_image=None, references=None, timeline=None, **settings):
        import folder_paths
        if timeline is not None:
            if first_image is not None or references is not None:
                raise ValueError("已有外部时间线，请将首帧及参考素材连接到分镜预检节点")
            plan = timeline
        else:
            plan = _plan(timeline_data, width, height, fps, base_seed, first_image, references)
        assets = runtime.prepare(model, plan, settings)
        root = Path(folder_paths.get_output_directory()) / "magi2_director_cache"
        result = runtime.render(model, plan, settings, assets, root)
        return {"ui": {"magi2_report": [result[-1]]}, "result": result}
