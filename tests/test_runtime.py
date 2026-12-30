"""Exercise the real W4A8 ComfyUI bindings on CPU, replacing expensive model operations."""

import json
import math
import sys
import tempfile
import unittest
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import torch

ROOT = Path(__file__).resolve().parents[1]


def sample(model, cond, width, height, seconds, fps, steps, top_k, seed, **kwargs):
    # MAGI-2 VAE generates 4k+1 frames, plus a tail frame at 25 fps.
    tail = int(fps == 25)
    t = math.ceil((seconds * fps - 1 - tail - 1e-6) / 4) + 1
    n = 4 * (t - 1) + 1 + tail
    return {
        "video_lat": torch.full((48, t, height // 16, width // 16), float(seed)),
        "audio_lat": torch.zeros(math.ceil(n * 44100 / fps / 1024), 64),
        "fps": fps, "width": width, "height": height,
    }


def decode(samples, *args, **kwargs):
    # Give each frame and its exact audio interval the same identifiable marker.
    video, fps = samples["video_lat"], samples["fps"]
    n = 4 * (video.shape[1] - 1) + 1 + int(fps == 25)
    markers = video[0, 0, 0, 0] / 128 + torch.arange(n) / 1024
    frames = markers[:, None, None, None].expand(-1, samples["height"], samples["width"], 3)
    channel = markers.repeat_interleave(round(44100 / fps))
    wave = torch.stack((channel, -channel)).unsqueeze(0)
    return frames, {"waveform": wave, "sample_rate": 44100}, fps


@unittest.skipUnless((ROOT.parent / "MAGI-2-ComfyUI" / "nodes.py").exists(),
                     "Install MAGI-2-ComfyUI alongside the Director for the binding test")
class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(sys, "path", [str(ROOT.parent), *sys.path]):
            cls.plugin = import_module(ROOT.name)
            cls.native = import_module("MAGI-2-ComfyUI").NODE_CLASS_MAPPINGS
            cls.pipeline = import_module("MAGI-2-ComfyUI.backend.pipeline")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = self.root = Path(temp.name).resolve()
        self.check = Mock()
        mm = SimpleNamespace(throw_exception_if_processing_interrupted=self.check)
        self.parse = Mock(side_effect=lambda groups: groups)
        modules = {
            "nodes": SimpleNamespace(NODE_CLASS_MAPPINGS=self.native),
            "folder_paths": SimpleNamespace(models_dir=str(root), get_folder_paths=lambda _: [],
                                            get_input_directory=lambda: root, get_output_directory=lambda: root),
            "comfy": SimpleNamespace(model_management=mm), "comfy.model_management": mm,
            "inference.model.text_encoder": SimpleNamespace(TRANSFORMERS_VERSION="test"),
            "inference.pipeline.references": SimpleNamespace(parse_groups=self.parse),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        self.enterContext(patch.object(self.plugin.runtime, "version", return_value="test"))
        self.enterContext(patch.object(self.pipeline, "ensure_magi2_imports"))
        for method in ("encode_text", "encode_first_frame", "encode_references", "sample_latents", "decode_samples"):
            setattr(self, method, self.enterContext(patch.object(self.pipeline, method, autospec=True)))
        self.encode_text.side_effect = lambda path, prompt, *args, **kwargs: {"prompt": prompt}
        self.encode_first_frame.side_effect = lambda vae, image, *args: image.permute(3, 0, 1, 2)
        self.encode_references.return_value = {"ref_images": [torch.ones(1)]}
        self.sample_latents.side_effect = sample
        self.decode_samples.side_effect = decode

        # Exercise native asset resolution, using empty files in an isolated model directory.
        for file in ("configs/magi2.json", "inference/model/magi2.py", "model.safetensors",
                     "audio_latent_stats.safetensors", "config.json", "tokenizer.json", "qwen.safetensors",
                     "wan.pth", "shared.png", "local.mp4", "wire.wav"):
            (root / file).parent.mkdir(parents=True, exist_ok=True)
            (root / file).touch()
        loader = self.native["MAGI2W4A8ModelLoader"]()
        self.model, = loader.load(str(root / "model.safetensors"), magi2_code_dir=str(root))
        self.refs, = self.native["MAGI2W4A8ReferenceMedia"]().build(audio_path=str(root / "wire.wav"))
        self.image = torch.full((1, 64, 80, 3), 0.8)
        self.data = {
            "version": 1, "global": {"prompt": "清晨", "refs": [{"kind": "image", "file": "shared.png"}]},
            "segments": [
                {"durationSec": 1, "taskType": "t2v", "prompt": "远景"},
                {"durationSec": 1, "taskType": "i2v", "prompt": "推近", "seed": 7},
                {"durationSec": 1, "taskType": "r2v", "prompt": "让@Image1跟随@Video1，声音@Audio1",
                 "continuity": True, "refs": [{"kind": "video", "file": "local.mp4", "includeAudio": True}]},
            ],
        }
        self.node = self.plugin.NODE_CLASS_MAPPINGS["MAGI2Director"]()
        self.settings = {
            "text_encoder": str(root / "qwen.safetensors"), "vae": str(root / "wan.pth"),
            "video_decoder": str(root), "audio_decoder": str(root), "audio_stats_override": "",
            "tokenizer_dir": "", "steps": 5, "top_k": 4, "cache_mode": "Fast (1.5x)",
            "sampler_name": "euler", "scheduler": "magi2_shifted", "video_shift": 6.5,
            "audio_shift": 3.5, "attention_backend": "Default", "preview_step": 2,
            "save_resume_checkpoint": False, "tile_size": 256, "segment_cache": False,
        }

    def run_timeline(self, fps="12.5", **kwargs):
        return self.node.direct(self.model, json.dumps(self.data), 80, 64, fps, 41,
                                first_image=self.image, references=self.refs,
                                **{**self.settings, **kwargs})["result"]

    def test_mixed_shots_real_bindings(self):
        for fps, lengths in [(12.5, (13, 12, 13)), (25.0, (25, 25, 25))]:
            with self.subTest(fps=fps):
                frames, audio, actual_fps, count, report = self.run_timeline(str(fps))
                self.assertEqual((actual_fps, count, audio["sample_rate"]), (fps, sum(lengths), 44100))
                self.assertEqual(frames.shape, (count, 64, 80, 3))
                seeds = [41, 7, 43]
                expected = torch.cat([seed / 128 + (torch.arange(n) + skip) / 1024
                                      for seed, n, skip in zip(seeds, lengths, [0, 0, 1])])
                self.assertTrue(torch.equal(frames[:, 0, 0, 0], expected))
                wave = expected.repeat_interleave(round(44100 / fps))
                self.assertTrue(torch.equal(audio["waveform"], torch.stack((wave, -wave))[None]))
                self.assertIn("#03", report)
                calls = self.sample_latents.call_args_list[-3:]
                self.assertEqual([c.args[8] for c in calls], seeds)
                for call in calls:
                    self.assertIs(call.args[0], self.model)
                    self.assertEqual(call.args[2:4], (80, 64))
                    self.assertEqual(call.args[5:8], (fps, 5, 4))
                    self.assertEqual(call.kwargs["batch_size"], 1)
                    for name in ("video_shift", "audio_shift", "sampler_name", "scheduler", "cache_mode",
                                 "attention_backend", "preview_step", "save_resume_checkpoint"):
                        self.assertEqual(call.kwargs[name], self.settings[name])
                self.assertAlmostEqual(calls[2].args[4], (lengths[2] + 1) / fps)
                self.assertIsNone(calls[0].kwargs["first_frame"])
                self.assertIsNone(calls[1].kwargs["ref_latents"])
                self.assertIs(calls[2].kwargs["ref_latents"], self.encode_references.return_value)
                self.assertTrue(torch.equal(self.encode_first_frame.call_args_list[-2].args[1], self.image))
                last = frames[lengths[0] + lengths[1] - 1]
                self.assertTrue(torch.equal(calls[2].kwargs["first_frame"], last[None].permute(3, 0, 1, 2)))
                groups = [{"image_path": str(self.root / "shared.png")},
                          {"video_path": str(self.root / "local.mp4"), "audio_path": str(self.root / "local.mp4")},
                          {"audio_path": str(self.root / "wire.wav")}]
                self.assertEqual(calls[2].args[1]["prompt"], "清晨\n\n让figure_1跟随video_1，声音audio_1")
                self.assertEqual(self.parse.call_args.args[0], groups)
                self.assertEqual(self.encode_text.call_args.kwargs["reference_groups"], groups)
                self.assertEqual(self.encode_references.call_args.args[0]["groups"], groups)
                self.assertEqual(self.decode_samples.call_args.kwargs["tile_size"], 256)
        self.assertEqual(self.check.call_count, 6)

    def test_preflight_rejects_native_clip_before_sampling(self):
        with self.assertRaisesRegex(ValueError, "R2V"):
            self.run_timeline(clip=object())
        self.encode_text.assert_not_called()
        self.sample_latents.assert_not_called()

    def test_partial_resampling(self):
        self.run_timeline(segment_cache=True)
        self.data["segments"][2]["prompt"] = "新镜头"
        self.run_timeline(segment_cache=True)
        self.assertEqual([c.args[8] for c in self.sample_latents.call_args_list], [41, 7, 43, 43])
        self.assertEqual(self.decode_samples.call_count, 6)
