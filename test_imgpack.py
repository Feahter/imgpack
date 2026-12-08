import concurrent.futures
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import zlib

from PIL import Image


ROOT = Path(__file__).resolve().parent
CLI = ROOT / "imgpack"


class ImgpackTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix=".imgpack-test-", dir=ROOT)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.out = self.root / "out"
        caps = subprocess.run([CLI, "capabilities"], capture_output=True, text=True, check=True)
        self.formats = json.loads(caps.stdout)["formats"]

    def run_cli(self, *args, code=0):
        run = subprocess.run([CLI, *map(str, args)], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, code, (run.stdout, run.stderr))
        data = json.loads(run.stdout)
        self.assertEqual(data["schema_version"], 1)
        return data

    def image(self, name, mode="RGB", color="red", **options):
        src = self.root / name
        Image.new(mode, (32, 24), color).save(src, **options)
        return src

    def convert(self, *inputs, to="webp", code=0, options=()):
        return self.run_cli("convert", *inputs, "--to", to, "--quality", 90,
                            "--out-dir", self.out, *options, code=code)

    def test_real_codecs_and_capabilities(self):
        caps = self.run_cli("capabilities")
        for fmt in ("png", "jpeg", "webp", "avif", "tiff", "bmp", "gif"):
            if fmt not in self.formats["input"]:
                continue
            with self.subTest(input=fmt):
                src = self.image("input." + fmt)
                self.convert(src, to="png")
                (self.out / "input.png").unlink()
        src = self.image("source.bmp")
        before = src.read_bytes()
        for fmt in ("png", "jpeg", "webp", "tiff"):
            if fmt not in self.formats["output"]:
                continue
            with self.subTest(output=fmt):
                result, = self.convert(src, to=fmt)["results"]
                with Image.open(result["output"]) as image:
                    image.load()
                    self.assertEqual(image.format, fmt.upper())
                    self.assertEqual(image.size, (32, 24))
                    r, g, b = image.convert("RGB").getpixel((10, 10))
                    self.assertGreater(r, 240)
                    self.assertLess(max(g, b), 20)
        self.assertEqual(src.read_bytes(), before)

    def test_compress_smaller_or_identical_original(self):
        big = self.image("big.png", compress_level=0)
        tiny = self.root / "tiny.png"
        Image.new("RGB", (1, 1)).save(tiny, optimize=True)
        originals = [src.read_bytes() for src in (big, tiny)]
        results = self.run_cli("compress", big, tiny, "--out-dir", self.out)["results"]
        self.assertEqual([r["status"] for r in results], ["compressed", "copied_original"])
        self.assertLess((self.out / big.name).stat().st_size, len(originals[0]))
        self.assertEqual((self.out / tiny.name).read_bytes(), originals[1])
        for src, before in zip((big, tiny), originals):
            self.assertEqual(src.read_bytes(), before)

    def test_mixed_batch_and_classified_errors(self):
        src = self.image("good.png")
        bad = self.root / "bad.png"
        bad.write_bytes(b"broken image")
        ico = self.image("unsupported.ico")
        data = self.convert(src, bad, self.root / "missing.png", ico, self.root, code=1)
        self.assertEqual([r["status"] for r in data["results"]], ["converted"] + ["error"] * 4)
        self.assertEqual([r["error"]["code"] for r in data["results"][1:]],
                         ["invalid_image", "input_not_found", "unsupported_input", "input_io_error"])
        self.assertTrue((self.out / "good.webp").is_file())
        bad_args = self.run_cli("convert", src, "--to", "webp", "--quality", "101",
                                "--out-dir", self.out, code=2)
        self.assertEqual(bad_args["error"]["code"], "usage_error")
        self.assertEqual(self.run_cli("compress", self.image("pic.gif"), "--out-dir", self.out,
                                      code=1)["results"][0]["error"]["code"], "unsupported_output")

    def test_dry_run_validates_and_creates_nothing(self):
        src = self.image("dry.png")
        result, = self.convert(src, options=("--dry-run",))["results"]
        self.assertEqual(result["status"], "converted")
        self.assertTrue(result["dry_run"])
        self.assertGreater(result["output_bytes"], 0)
        self.assertFalse(self.out.exists())
        self.out.mkdir()
        (self.out / "dry.webp").write_bytes(b"existing")
        result, = self.convert(src, code=1, options=("--dry-run",))["results"]
        self.assertEqual(result["error"]["code"], "output_exists")

    def test_refuses_overwrite_of_original_and_dangling_symlink(self):
        src = self.image("pic.png")
        before = src.read_bytes()
        result, = self.run_cli("compress", src, "--out-dir", self.root, code=1)["results"]
        self.assertEqual(result["error"]["code"], "output_exists")
        self.out.mkdir()
        dest = self.out / "pic.webp"
        dest.symlink_to(self.out / "missing")
        result, = self.convert(src, code=1)["results"]
        self.assertEqual(result["error"]["code"], "output_exists")
        self.assertTrue(dest.is_symlink())
        self.assertEqual(src.read_bytes(), before)

    def test_concurrent_publish_has_exactly_one_winner(self):
        src = self.image("race.png")
        args = [CLI, "convert", src, "--to", "webp", "--out-dir", self.out]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            runs = list(pool.map(lambda _: subprocess.run(args, capture_output=True, timeout=30), range(4)))
        self.assertEqual(sorted(r.returncode for r in runs), [0, 1, 1, 1])
        for run in runs:
            if run.returncode:
                self.assertEqual(json.loads(run.stdout)["results"][0]["error"]["code"], "output_exists")
        self.assertEqual(list(self.out.iterdir()), [self.out / "race.webp"])
        with Image.open(self.out / "race.webp") as image:
            image.load()
            self.assertEqual(image.format, "WEBP")

    def test_rejects_animation_and_multipage(self):
        frame = Image.new("RGB", (32, 24), "blue")
        for fmt in ("gif", "png", "webp", "avif", "tiff"):
            if fmt not in self.formats["input"]:
                continue
            src = self.image("multi." + fmt, save_all=True, append_images=[frame])
            with self.subTest(fmt=fmt):
                result, = self.convert(src, code=1)["results"]
                self.assertEqual(result["error"]["code"], "multiframe_input")
        self.assertFalse(self.out.exists())

    def test_high_bit_depth_preserves_samples_or_refuses(self):
        src = self.image("gray16.png", mode="I;16", color=50000)
        for to in ("webp", "avif", "jpeg"):
            if to not in self.formats["output"]:
                continue
            result, = self.convert(src, to=to, code=1)["results"]
            self.assertEqual(result["error"]["code"], "unsupported_bit_depth")
        result, = self.convert(src, to="tiff")["results"]
        with Image.open(result["output"]) as image:
            self.assertEqual(image.getpixel((0, 0)), 50000)
            self.assertEqual(image.tag_v2[258], (16,))
        # Pillow itself exposes this 16-bit RGB image as ordinary 8-bit RGB.
        rgb16 = self.root / "rgb16.png"
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        rgb16.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 16, 2, 0, 0, 0))
                          + chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\x00\x00\x80\x80")) + chunk(b"IEND", b""))
        result, = self.convert(rgb16, to="tiff", code=1)["results"]
        self.assertEqual(result["error"]["code"], "unsupported_bit_depth")

    def test_alpha_requires_explicit_jpeg_matte(self):
        src = self.image("alpha.png", mode="RGBA", color=(255, 0, 0, 0))
        result, = self.convert(src, to="jpeg", code=1)["results"]
        self.assertEqual(result["error"]["code"], "matte_required")
        result, = self.convert(src, to="jpeg", options=("--matte", "#00ff00"))["results"]
        with Image.open(result["output"]) as image:
            r, g, b = image.getpixel((10, 10))
            self.assertGreater(g, 245)
            self.assertLess(max(r, b), 10)
        result, = self.convert(src)["results"]
        with Image.open(result["output"]) as image:
            self.assertEqual(image.convert("RGBA").getpixel((10, 10))[3], 0)

    def test_exif_orientation_normalizes_pixels_and_strips_metadata(self):
        exif = Image.Exif()
        exif[274] = 6
        exif[270] = "test comment"
        src = self.root / "oriented.jpg"
        image = Image.new("RGB", (32, 24), "red")
        image.paste("blue", (0, 12, 32, 24))
        image.save(src, exif=exif)
        before = hashlib.sha256(src.read_bytes()).digest()
        result, = self.convert(src, to="png")["results"]
        with Image.open(result["output"]) as output:
            self.assertEqual(output.size, (24, 32))
            self.assertGreater(output.getpixel((0, 0))[2], 240)
            self.assertGreater(output.getpixel((23, 0))[0], 240)
            self.assertNotIn(274, output.getexif())
            self.assertNotIn(270, output.getexif())
        self.assertEqual(hashlib.sha256(src.read_bytes()).digest(), before)


if __name__ == "__main__":
    unittest.main()
