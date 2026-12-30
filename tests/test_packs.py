import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import packs


class PackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.src, self.dest, self.zip = root / "source", root / "input", root / "director.zip"
        self.src.mkdir()
        self.dest.mkdir()

    def make_zip(self, entries, method=zipfile.ZIP_STORED):
        with zipfile.ZipFile(self.zip, "w", compression=method) as archive:
            for name, content in entries.items():
                archive.writestr(name, content)

    def test_round_trip_deduplicates_without_editing_the_source(self):
        (self.src / "图").mkdir()
        (self.src / "图" / "第一帧.PNG").write_bytes(b"image")
        (self.src / "voice.flac").write_bytes(b"audio")
        ref = {"kind": "image", "file": "图/第一帧.PNG"}
        data = {"version": 1, "global": {"refs": [ref]}, "segments": [
            {"firstImage": r"图\第一帧.PNG"}, {"refs": [ref, {"kind": "audio", "file": "voice.flac"}]},
        ]}
        before = json.dumps(data)
        packs.export_pack(data, self.src, self.zip)
        self.assertEqual(before, json.dumps(data))
        timeline, paths = packs.import_pack(self.zip, self.dest)
        self.assertEqual(len(paths), 2)
        image = timeline["segments"][0]["firstImage"]
        self.assertTrue(image.startswith("assets/"))
        self.assertEqual(image, timeline["global"]["refs"][0]["file"])
        self.assertEqual(image, timeline["segments"][1]["refs"][0]["file"])
        self.assertEqual((self.dest / paths[image]).read_bytes(), b"image")
        _, second = packs.import_pack(self.zip, self.dest)
        self.assertTrue(set(paths.values()).isdisjoint(second.values()))

    def test_h3_layout_imports_only_supported_media_and_preserves_the_manifest(self):
        data = {"version": 5, "global": {"refs": [{"imageFile": "shared_params/Picture1.jpg"}]}}
        valid = ["shared_params/Picture1.jpg", "asset_groups/01/Audio1.wav", "source_video/clip_1.mp4",
                 "extra/preview.webp"]
        self.make_zip({"timeline.json": json.dumps(data), "asset_groups/01/group.json": "{}",
                       "shared_params/not_media.exe": "", "elsewhere/Audio1.wav": "", "assets/sub/file.png": "",
                       **{name: "media" for name in valid}}, zipfile.ZIP_DEFLATED)
        timeline, paths = packs.import_pack(self.zip, self.dest)
        self.assertEqual(timeline, data)
        self.assertEqual(set(paths), set(valid))
        for rel in paths.values():
            self.assertRegex(rel, r"^magi2_director/pack_[^/]+/\d+\.\w+$")
        self.assertEqual({p.relative_to(self.dest).as_posix() for p in self.dest.rglob("*") if p.is_file()},
                         set(paths.values()))

    def test_export_rejects_unsafe_or_missing_inputs_without_replacing_existing_zip(self):
        self.zip.write_bytes(b"existing")
        (self.src.parent / "outside.png").write_bytes(b"outside")
        for name in ["../outside.png", "C:/outside.png", "absent.png", "wrong.txt"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                packs.export_pack({"version": 1, "segments": [{"firstImage": name}]}, self.src, self.zip)
        self.assertEqual(self.zip.read_bytes(), b"existing")

    def test_reject_unsafe_paths_links_duplicates_and_invalid_manifests(self):
        link = zipfile.ZipInfo("assets/link.jpg")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ["../escape.png", "/abs.png", "assets/../a.mp3", r"assets\..\x.jpg", "C:/bad.mp4",
                     "TIMELINE.JSON", link]:
            self.make_zip({"timeline.json": "{}", name: "unsafe"})
            with self.subTest(name=name), self.assertRaises(ValueError):
                packs.import_pack(self.zip, self.dest)
        for entries in [{"pack.json": "{}"}, {"timeline.json": "{"}, {"timeline.json": "[]"}]:
            self.make_zip(entries)
            with self.assertRaises(ValueError):
                packs.import_pack(self.zip, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_size_and_count_limits_before_unpacking(self):
        self.make_zip({"timeline.json": "{}", "assets/a.png": b"x" * 8192}, zipfile.ZIP_DEFLATED)
        self.assertLess(self.zip.stat().st_size, 1024)
        for key, limit in [("MAX_BYTES", 1024), ("MAX_ENTRIES", 1), ("MAX_TIMELINE", 1)]:
            with patch.object(packs, key, limit), self.assertRaises(ValueError):
                packs.import_pack(self.zip, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_corrupt_media_rolls_back_only_the_current_import(self):
        self.make_zip({"timeline.json": "{}", "assets/a.png": b"first", "assets/b.png": b"second"})
        _, original = packs.import_pack(self.zip, self.dest)
        self.zip.write_bytes(self.zip.read_bytes().replace(b"second", b"broken"))
        with self.assertRaises(ValueError):
            packs.import_pack(self.zip, self.dest)
        self.assertEqual((self.dest / original["assets/b.png"]).read_bytes(), b"second")
        self.assertEqual(len(list((self.dest / "magi2_director").iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
