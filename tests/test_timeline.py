"""Validate the director's shot plan on CPU, without ComfyUI or model weights."""
import json
import tempfile
import unittest
from pathlib import Path

import torch

from timeline import DEFAULT_TIMELINE, build_plan, normalize_tags, resolve_media


class TimelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.image = self.root / "参考" / "first.PNG"
        self.image.parent.mkdir()
        self.image.touch()

    def plan(self, rows, shared=None, **options):
        data = {"version": 1, "global": shared if shared is not None else {"prompt": "清晨"}, "segments": rows}
        params = dict(width=640, height=352, fps=12.5, base_seed=42, input_root=self.root)
        return build_plan(json.dumps(data), **{**params, **options})

    def test_default_and_cumulative_cuts(self):
        default = build_plan(DEFAULT_TIMELINE, 640, 352, 12.5, 42, self.root)
        self.assertEqual(default.frame_count, 63)
        self.assertEqual(default.shots[0].mode, "t2v")
        rows = [{"durationSec": 5}, {"durationSec": 5, "continuity": True}]
        for fps, expected in [(12.5, [63, 62]), (25, [125, 125])]:
            with self.subTest(fps=fps):
                plan = self.plan(rows, fps=fps)
                self.assertEqual([s.frames for s in plan.shots], expected)
                self.assertEqual(plan.frame_count, fps * 10)
                self.assertGreaterEqual(plan.shots[1].sampling_seconds(fps) * fps, expected[1] + 1)
                self.assertIn("#02", plan.report())
        last = self.plan([{}, {"durationSec": 15, "continuity": True}]).shots[-1]
        self.assertEqual(last.sampling_seconds(12.5), 15)

    def test_selection_keeps_original_numbers_and_seeds(self):
        plan = self.plan([{}, {"enabled": False}, {"prompt": "晚霞"}, {"seed": 0}], base_seed=0xFFFFFFFF)
        self.assertEqual([(s.number, s.seed) for s in plan.shots], [(1, 0xFFFFFFFF), (3, 1), (4, 0)])
        self.assertEqual(plan.frame_count, 188)
        self.assertEqual(plan.shots[1].prompt, "清晨\n\n晚霞")
        with self.assertRaisesRegex(ValueError, "至少启用"):
            self.plan([{"enabled": False}])

    def test_continuation_requires_adjacent_enabled_shot_and_no_first_frame(self):
        for rows in [
            [{"continuity": True}],
            [{}, {"enabled": False}, {"continuity": True}],
            [{}, {"continuity": True, "taskType": "i2v", "firstImage": "参考/first.PNG"}],
        ]:
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "续拍"):
                self.plan(rows)

    def test_i2v_wire_order_and_single_image_reuse(self):
        # Skipping a shot must not shift all subsequent wired first frames.
        batch = torch.arange(2 * 3 * 4 * 4).reshape(2, 3, 4, 4)
        wired = {"taskType": "i2v"}
        rows = [{**wired, "enabled": False}, {**wired, "firstImage": r"参考\first.PNG"}, wired]
        file_shot, wired_shot = self.plan(rows, first_image=batch).shots
        self.assertEqual(file_shot.image, self.image)
        self.assertTrue(torch.equal(wired_shot.image, batch[1:2, ..., :3]))
        repeated = self.plan([wired, wired], first_image=batch[:1]).shots
        self.assertTrue(torch.equal(repeated[0].image, repeated[1].image))
        with self.assertRaisesRegex(ValueError, "first_image"):
            self.plan([wired, wired, wired], first_image=batch)

    def test_r2v_orders_shared_local_and_wired_references(self):
        clip = self.root / "clip.mp4"
        clip.touch()
        shared = {"prompt": "按@Image1构图", "refs": [{"kind": "image", "file": "参考/first.PNG"}]}
        local = {"taskType": "r2v", "prompt": "跟随@Video1，声音@Audio1，@Ref3。",
                 "refs": [{"kind": "video", "file": clip.name, "includeAudio": True}], "continuity": True}
        wire = {"groups": [{"audio_path": "external.wav"}]}
        shot = self.plan([{"taskType": "r2v"}, local], shared, references=wire).shots[-1]
        self.assertTrue(shot.continuity)
        self.assertEqual(shot.prompt, "按figure_1构图\n\n跟随video_1，声音audio_1，ref_3。")
        self.assertEqual(shot.references["groups"], [
            {"image_path": str(self.image)}, {"video_path": str(clip), "audio_path": str(clip)},
            {"audio_path": "external.wav"},
        ])
        self.assertEqual(len(wire["groups"]), 1)

    def test_tag_binding_and_limits(self):
        groups = [{"image_path": "a.png"}]
        self.assertEqual(normalize_tags("a@image1.com @Figure1", groups), "a@image1.com figure_1")
        for tag in ["@Image0", "@Audio1", "@Ref2", "<Picture 1>"]:
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                normalize_tags(tag, groups)
        for kind, limit in [("image", 50), ("video", 10), ("audio", 10)]:
            groups = [{kind + "_path": "asset"}] * limit
            self.assertEqual(normalize_tags("ok", groups), "ok")
            with self.assertRaises(ValueError):
                normalize_tags("ok", groups + groups[:1])

    def test_media_paths_reject_unsafe_missing_or_wrong_kind(self):
        for name in ["", "../first.PNG", "/first.PNG", r"C:\first.PNG", "参考//first.PNG",
                     "参考/./first.PNG", "参考/first.exe", "missing.jpg", "first\0.png"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                resolve_media(self.root, name, "image")
        with self.assertRaises(ValueError):
            resolve_media(self.root, "参考/first.PNG", "video")

    def test_schema_and_render_settings(self):
        for raw in ["{", "[]", '{"version": 5}', '{"version": 1, "segments": {}}']:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                build_plan(raw, 640, 352, 25, 42, self.root)
        for options in [{"width": 65}, {"height": 48}, {"width": 2064}, {"fps": 24}]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.plan([{}], **options)
        with self.assertRaisesRegex(ValueError, "提示词"):
            self.plan([{"prompt": "  "}], shared={})

    def test_invalid_shot_reports_original_position(self):
        for bad in [{"taskType": "v2v"}, {"durationSec": 0.9}, {"durationSec": 15.1}, {"seed": True},
                    {"durationSec": True}, {"taskType": "r2v", "refs": [{"kind": "video", "includeAudio": "false"}]},
                    {"seed": -1}, {"seed": 2**32}, {"enabled": 1}, {"continuity": "false"},
                    {"taskType": "i2v"}, {"taskType": "r2v"}, {"taskType": "r2v", "refs": [{"kind": "other"}]}]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "第 2 段"):
                self.plan([{}, bad])


if __name__ == "__main__":
    unittest.main()
