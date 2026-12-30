"""MAGI-2 pack I/O. H3 folder layout from AIMixer/ComfyUI_MiniMaxH3_Director
director/pack.py (Apache-2.0, Copyright 2026 ComfyUI-Bernini Contributors).
Modified to use timeline.json only and write media under generated names.
"""
from __future__ import annotations

import json
import re
import shutil
import stat
import tempfile
import zipfile
import zlib
from pathlib import Path

if __package__:
    from .timeline import _MEDIA, resolve_media
else:  # Standalone unit tests
    from timeline import _MEDIA, resolve_media

MAX_BYTES = 512 * 1024**2
MAX_ENTRIES = 1024
MAX_TIMELINE = 4 * 1024**2
_MEDIA_FILE = re.compile(r"(?:assets|shared_params|asset_groups/[0-9]+|source_video|extra)/[^/]+")
_EXTENSIONS = set.union(*_MEDIA.values())


def _encode(data):
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_TIMELINE:
        raise ValueError("timeline.json 超出 4 MiB 限制")
    return encoded


def export_pack(data: dict, input_root: Path, zip_path: Path) -> None:
    if (not isinstance(data, dict) or type(data.get("version")) is not int
            or data["version"] != 1 or not isinstance(data.get("segments"), list)):
        raise ValueError("只能导出 MAGI-2 v1 时间线")
    timeline = json.loads(_encode(data))  # Preserve the live timeline and separate repeated refs.
    assets = {}

    def pack_file(name, kind):
        path = resolve_media(input_root, name, kind)
        if path not in assets:
            if len(assets) + 2 > MAX_ENTRIES:
                raise ValueError("导演包文件过多")
            assets[path] = f"assets/{len(assets)+1:04d}{path.suffix.lower()}"
        return assets[path]

    for block in [timeline.get("global", {}), *timeline["segments"]]:
        if not isinstance(block, dict) or not isinstance(block.get("refs", []), list):
            raise ValueError("无效的分镜或参考素材列表")
        if block.get("firstImage"):
            block["firstImage"] = pack_file(block["firstImage"], "image")
        for ref in block.get("refs", []):
            if not isinstance(ref, dict) or ref.get("kind") not in ("image", "video", "audio"):
                raise ValueError("无效的参考素材类型")
            ref["file"] = pack_file(ref.get("file"), ref["kind"])

    manifest = _encode(timeline)
    if len(manifest) + sum(path.stat().st_size for path in assets) > MAX_BYTES:
        raise ValueError("导演包超出 512 MiB 限制")
    target = Path(zip_path)
    if target.resolve() in assets:
        raise ValueError("导演包不能覆盖原素材")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        packed = Path(tmp) / "director.zip"
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("timeline.json", manifest)
            for path, name in assets.items():
                archive.write(path, name)
        if packed.stat().st_size > MAX_BYTES:
            raise ValueError("导演包超出 512 MiB 限制")
        packed.replace(target)


def _contents(archive):
    if len(archive.infolist()) > MAX_ENTRIES:
        raise ValueError("导演包文件过多")
    seen, media = set(), []
    total = 0
    for info in archive.infolist():
        name = info.orig_filename
        if (name != info.filename or "\\" in name or ":" in name
                or any(p in ("", ".", "..") for p in name.removesuffix("/").split("/"))
                or stat.S_ISLNK(info.external_attr >> 16)):
            raise ValueError("导演包包含不安全的路径或符号链接")
        if name.casefold() in seen:
            raise ValueError("导演包中有重复文件名")
        seen.add(name.casefold())
        if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("仅支持未加密的标准存储或 Deflate ZIP")
        total += info.file_size
        if total > MAX_BYTES:
            raise ValueError("导演包解压后超出 512 MiB 限制")
        if _MEDIA_FILE.fullmatch(name) and Path(name).suffix.lower() in _EXTENSIONS:
            media.append(info)
    if "timeline.json" not in archive.namelist():
        raise ValueError("导演包缺少 timeline.json")
    if archive.getinfo("timeline.json").file_size > MAX_TIMELINE:
        raise ValueError("timeline.json 超出 4 MiB 限制")
    timeline = json.loads(archive.read("timeline.json").decode("utf-8-sig"))
    if not isinstance(timeline, dict):
        raise ValueError("timeline.json 必须是对象")
    _encode(timeline)  # Reject NaN and infinity before writing media or returning JSON to the browser.
    return timeline, media


def import_pack(zip_path: Path, input_root: Path) -> tuple[dict, dict[str, str]]:
    if Path(zip_path).stat().st_size > MAX_BYTES:
        raise ValueError("导演包超出 512 MiB 限制")
    root = Path(input_root).resolve()
    base = root / "magi2_director"
    folder, mapping, made_base = None, {}, False
    try:
        with zipfile.ZipFile(zip_path) as archive:
            timeline, media = _contents(archive)
            if not media:
                return timeline, mapping
            try:
                base.mkdir(parents=True)
                made_base = True
            except FileExistsError:
                pass
            if base.resolve() != base:
                raise ValueError("素材目录不能为符号链接")
            folder = Path(tempfile.mkdtemp(dir=base, prefix="pack_"))
            for i, info in enumerate(media, 1):
                path = folder / f"{i:04d}{Path(info.filename).suffix.lower()}"
                with archive.open(info) as src, path.open("xb") as dest:
                    shutil.copyfileobj(src, dest, length=1024**2)
                    if dest.tell() != info.file_size:
                        raise ValueError("导演包素材不完整")
                mapping[info.filename] = path.relative_to(root).as_posix()
        return timeline, mapping
    except Exception as exc:
        if folder is not None:
            shutil.rmtree(folder)
        if made_base:
            try:
                base.rmdir()
            except OSError:
                pass  # Another import may be using the directory.
        if isinstance(exc, (zipfile.BadZipFile, zlib.error, EOFError)):
            raise ValueError("导演包不是有效的 ZIP 或文件已损坏") from exc
        raise
