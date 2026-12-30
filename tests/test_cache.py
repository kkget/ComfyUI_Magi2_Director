import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch

import segment_cache as cache


class ShotCacheTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "cache"
        self.weights = self.root / "weights"
        self.weights.mkdir()
        self.code = self.root / "code"
        (self.code / "configs").mkdir(parents=True)
        self.files = [
            self.weights / "part.safetensors", self.weights / "model.safetensors.index.json",
            self.code / "configs" / "magi2.json", self.root / "lora.safetensors",
            self.root / "encoder.safetensors", self.root / "ref.png",
        ]
        for path in self.files:
            path.touch()
        self.files[1].write_text('{"weight_map":{"weight":"part.safetensors"}}')
        self.model = {
            "model_path": self.weights, "code_dir": self.code,
            "loras": [{"path": self.files[3], "strength": 1.0}],
        }
        self.options = {"prompt": "晨光", "seed": 123, "text_encoder": str(self.files[4])}
        self.refs = {"groups": [{"image_path": str(self.files[5])}]}
        self.image = torch.zeros(1, 64, 64, 3)
        self.samples = {
            "video_lat": torch.randn(48, 4, 4, 4).transpose(2, 3),
            "audio_lat": torch.randn(45, 64), "fps": 12.5, "width": 64, "height": 64,
            "recommended_tile_size": 256,
        }

    def key(self):
        return cache.cache_key(self.model, self.options, self.refs, self.image)

    def test_identity(self):
        key = self.key()
        self.assertTrue(key)
        self.options = dict(reversed(self.options.items()))
        self.assertEqual(key, self.key())
        for path in self.files:
            before = self.key()
            with path.open("ab") as stream:
                stream.write(b" ")
            self.assertNotEqual(before, self.key(), path)
        for obj, field, value in [(self.options, "seed", 42), (self.options, "prompt", "落日"),
                                  (self.model["loras"][0], "strength", 0.5)]:
            before = self.key()
            obj[field] = value
            self.assertNotEqual(before, self.key())
        before = self.key()
        self.image[0, 2, 3, 1] = 1
        self.assertNotEqual(before, self.key())

    def test_roundtrip_and_corruption(self):
        key = self.key()
        self.assertIsNone(cache.load_cache(self.output, key, self.model))
        cache.save_cache(self.output, key, self.samples)
        hit = cache.load_cache(self.output, key, self.model)
        for name, value in self.samples.items():
            if torch.is_tensor(value):
                self.assertTrue(torch.equal(value, hit[name]))
            else:
                self.assertEqual(hit[name], value)
        self.assertEqual(hit["model_path"], self.weights)
        self.assertEqual(hit["code_dir"], self.code)
        del hit
        path, = self.output.iterdir()
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.write_bytes(data)
        with self.assertLogs(cache.log, level="WARNING"):
            self.assertIsNone(cache.load_cache(self.output, key, self.model))

    def test_failed_write_preserves_previous_data(self):
        key = self.key()
        cache.save_cache(self.output, key, self.samples)
        path, = self.output.iterdir()
        before = path.read_bytes()
        self.samples["video_lat"].zero_()
        with patch.object(cache.os, "replace", side_effect=OSError), self.assertLogs(cache.log):
            cache.save_cache(self.output, key, self.samples)
        self.assertEqual(list(self.output.iterdir()), [path])
        self.assertEqual(path.read_bytes(), before)
        with self.assertLogs(cache.log):
            cache.save_cache(self.output, "../unsafe", self.samples)
        self.assertFalse((self.root / "unsafe.safetensors").exists())


if __name__ == "__main__":
    unittest.main()
