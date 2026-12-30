"""Shot planning adapted from AIMixer's H3 Director (Apache-2.0).
MAGI-2 uses 12.5/25 fps and a different VAE grid. Keep cuts on the output grid.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TIMELINE = json.dumps({
    "version": 1,
    "global": {"prompt": "", "refs": []},
    "segments": [{
        "taskType": "t2v", "durationSec": 5, "enabled": True, "continuity": False,
        "prompt": "清晨的山谷，薄雾掠过松林，镜头缓慢向前推进。远处传来鸟鸣和溪流声。",
        "seed": None, "firstImage": "", "refs": [],
    }],
}, ensure_ascii=False)

_MEDIA = {
    "image": {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"},
    "video": {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"},
    "audio": {".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a", ".opus"},
}
# Do not use \b here. Chinese text frequently touches the @tag on either side.
_TAG = re.compile(r"(?<![a-z0-9_.@])@(image|figure|video|audio|ref)([0-9]+)(?![a-z0-9_])", re.I | re.ASCII)
_H3_TAG = re.compile(r"<\s*(Picture|Video|Audio)\s*\d+\s*>", re.I)


def resolve_media(root: Path, name: str, kind: str) -> Path:
    if not isinstance(name, str) or not name or ":" in name or "\0" in name:
        raise ValueError("素材须使用 input 内的相对文件名")
    name = name.replace("\\", "/")
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise ValueError(f"非法素材路径 {name!r}")
    root = Path(root).resolve()
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() not in _MEDIA[kind]:
        raise ValueError(f"仅支持 input 内的 {kind} 素材，收到 {name!r}")
    if not path.is_file():
        raise ValueError(f"未找到 input/{name}，请重新上传或修正文件名")
    return path


def _references(block, root):
    refs = block.get("refs", [])
    if not isinstance(refs, list):
        raise ValueError("refs 应为素材列表")
    for ref in refs:
        if not isinstance(ref, dict) or ref.get("kind") not in _MEDIA:
            raise ValueError("参考素材类型应为 image、video 或 audio")
        kind = ref["kind"]
        if not isinstance(ref.get("includeAudio", False), bool):
            raise ValueError("includeAudio 应为布尔值")
        file = str(resolve_media(root, ref.get("file"), kind))
        group = {kind + "_path": file}
        if kind == "video" and ref.get("includeAudio", False):
            group["audio_path"] = file
        yield group


def normalize_tags(prompt: str, groups: list) -> str:
    counts = {"figure": 0, "video": 0, "audio": 0, "ref": len(groups)}
    for group in groups:
        kind = "figure" if group.get("image_path") else "video" if group.get("video_path") else "audio"
        counts[kind] += 1
    if counts["figure"] > 50 or counts["video"] > 10 or counts["audio"] > 10:
        raise ValueError("每段最多 50 张图片、10 个视频、10 条独立音频")
    if _H3_TAG.search(prompt):
        raise ValueError("发现未绑定的 H3 素材标签，请核对素材后改用 @Image1、@Video1、@Audio1")

    def convert(match):
        kind, n = match.group(1).lower(), int(match.group(2))
        if kind == "image":
            kind = "figure"
        if not 1 <= n <= counts[kind]:
            raise ValueError(f"{match.group()} 没有对应的参考素材，当前有 {counts[kind]} 个")
        return f"{kind}_{n}"

    return _TAG.sub(convert, prompt)


@dataclass
class Shot:
    number: int
    mode: str
    prompt: str
    seconds: float
    frames: int
    seed: int
    continuity: bool
    image: object = None  # input Path, or a single-image batch on a ComfyUI wire
    references: dict | None = None

    def sampling_seconds(self, fps):
        # A continuation discards the conditioned frame. Request enough video for
        # the cut, but never exceed MAGI-2's 15s limit (its VAE rounds upward).
        return min(15.0, max(self.seconds, (self.frames + int(self.continuity)) / fps))


@dataclass
class Plan:
    width: int
    height: int
    fps: float
    shots: list[Shot]

    @property
    def frame_count(self):
        return sum(s.frames for s in self.shots)

    def report(self):
        total = self.frame_count
        lines = [f"MAGI-2  ·  {self.width} × {self.height}  ·  {self.fps:g} fps  ·  "
                 f"{len(self.shots)} 段  ·  {total} 帧  ·  {total / self.fps:.2f} 秒"]
        start = 0
        for s in self.shots:
            refs = len(s.references["groups"]) if s.references else 0
            suffix = "  ·  上段末帧续拍" if s.continuity else ""
            lines.append(f"#{s.number:02d}  {s.mode.upper()}  {start/self.fps:.2f}–{(start+s.frames)/self.fps:.2f}s"
                         f"  ·  {s.frames} 帧  ·  seed {s.seed}  ·  {refs} 组参考{suffix}\n{s.prompt}")
            start += s.frames
        return "\n\n".join(lines)


def _text(block):
    value = block.get("prompt", "")
    if not isinstance(value, str):
        raise ValueError("提示词必须为文本")
    return value.strip()


def build_plan(timeline_data, width, height, fps, base_seed, input_root, first_image=None, references=None,
               format_prompt=None) -> Plan:
    try:
        data = json.loads(timeline_data)
    except (TypeError, ValueError) as exc:
        raise ValueError("timeline_data 必须是有效的时间线 JSON") from exc
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("需要 MAGI-2 v1 时间线，H3 工作流请通过导演台上的导入按钮转换")
    shared, segments = data.get("global", {}), data.get("segments")
    if not isinstance(shared, dict) or not isinstance(segments, list):
        raise ValueError("时间线须包含 global 对象和 segments 列表")
    fps = float(fps)
    if fps not in (12.5, 25.0):
        raise ValueError("帧率应为 12.5 或 25")
    if any(not isinstance(v, int) or not 64 <= v <= 2048 or v % 16 for v in (width, height)):
        raise ValueError("宽和高均须在 64–2048 之间且为 16 的倍数")
    plan = Plan(width, height, fps, [])
    elapsed = 0.0
    end = wire_index = 0
    common = _text(shared)
    if format_prompt and common:
        common = format_prompt(common)
    for i, row in enumerate(segments):
        if not isinstance(row, dict) or not isinstance(row.get("enabled", True), bool):
            raise ValueError(f"第 {i+1} 段格式错误")
        mode = row.get("taskType", "t2v")
        use_wire = mode == "i2v" and not row.get("firstImage")
        index = wire_index
        wire_index += int(use_wire)
        if not row.get("enabled", True):
            continue
        try:
            if mode not in ("t2v", "i2v", "r2v"):
                raise ValueError(f"不支持的模式 {mode!r}")
            duration = float(row.get("durationSec", 5))
            if isinstance(row.get("durationSec"), bool) or not 1.0 <= duration <= 15.0:
                raise ValueError("单段时长为 1–15 秒")
            seed = row.get("seed")
            if seed is None:
                seed = (base_seed + i) % (1 << 32)
            if type(seed) is not int or not 0 <= seed <= 0xFFFFFFFF:
                raise ValueError("种子应为 0–4294967295 之间的整数")
            continuation = row.get("continuity", False)
            if not isinstance(continuation, bool):
                raise ValueError("continuity 应为布尔值")
            if continuation and (mode == "i2v" or not plan.shots or plan.shots[-1].number != i):
                raise ValueError("续拍需要启用紧邻的上一段，且本段不能已有图生首帧")
            image = None
            groups = []
            if mode == "i2v":
                if not use_wire:
                    image = resolve_media(input_root, row["firstImage"], "image")
                elif first_image is None or first_image.ndim != 4 or first_image.shape[-1] < 3:
                    raise ValueError("请上传首帧或连接 first_image 的 IMAGE 接口")
                else:
                    j = 0 if len(first_image) == 1 else index
                    if j >= len(first_image):
                        raise ValueError(f"first_image 批次缺少第 {j+1} 张图")
                    image = first_image[j:j+1, ..., :3]
            elif mode == "r2v":
                groups.extend(_references(shared, input_root))
                groups.extend(_references(row, input_root))
                if references is not None:
                    groups.extend(references["groups"])
                if not groups:
                    raise ValueError("请添加参考素材或连接 MAGI2_REF_SPEC")
            local = _text(row)
            if format_prompt and local:
                local = format_prompt(local)
            prompt = "\n\n".join(p for p in (common, local) if p)
            if not prompt:
                raise ValueError("请填写公共提示词或分镜提示词")
            prompt = normalize_tags(prompt, groups)
            # Round *cumulative* time. For example two 5s shots at 12.5fps are 63+62.
            elapsed += duration
            next_end = math.floor(elapsed * fps + 0.5 + 1e-8)
            plan.shots.append(Shot(i+1, mode, prompt, duration, next_end-end, seed, continuation,
                                   image, {"groups": groups} if groups else None))
            end = next_end
        except (ValueError, TypeError, KeyError, OSError) as exc:
            raise ValueError(f"第 {i+1} 段，{exc}") from exc
    if not plan.shots:
        raise ValueError("请至少启用一段分镜")
    return plan
