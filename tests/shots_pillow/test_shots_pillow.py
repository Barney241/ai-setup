import contextlib
import hashlib
import importlib.util
import io
import json
import os
import resource
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

from PIL import Image, PngImagePlugin

SCRIPT = Path(__file__).resolve().parent.parent.parent / "bin" / "ai-setup-shots.py"
PAGE = (1440, 900)


def page(size=PAGE, color=(240, 240, 245)):
    image = Image.new("RGB", size, color)
    for x in range(0, size[0], 40):
        for y in range(0, size[1], 40):
            if (x // 40 + y // 40) % 2:
                image.paste((220, 225, 235), (x, y, x + 40, y + 40))
    return image


class ShotsTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.out = self.root / "proof"

    def save(self, name, image, **options):
        path = self.root / name
        image.save(path, **options)
        return path

    def shots(self, *arguments):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, arguments)], capture_output=True, text=True)

    def manifest(self):
        return json.loads((self.out / "manifest.json").read_text())

    def seed(self):
        result = self.shots("add", self.out, f"seed={self.save('seed.png', page((90, 90), (9, 9, 9)))}")
        self.assertEqual(result.returncode, 0, result.stderr)

    def sha(self, path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class PreviewTest(ShotsTest):
    def test_preview_is_capped_jpeg_and_original_is_untouched(self):
        shot = self.save("home.png", page())
        before = self.sha(shot)
        result = self.shots("add", self.out, shot)
        self.assertEqual(result.returncode, 0, result.stderr)
        entry = self.manifest()["images"][0]
        with Image.open(self.out / entry["preview"]) as preview:
            self.assertEqual(preview.format, "JPEG")
            self.assertLessEqual(max(preview.size), 1024)
        self.assertEqual(self.sha(self.out / entry["orig"]), before)
        self.assertEqual(self.sha(shot), before)
        self.assertEqual(entry["width"], 1440)
        self.assertEqual(entry["preview_bytes"], (self.out / entry["preview"]).stat().st_size)

    def test_small_images_are_never_upscaled(self):
        shot = self.save("tiny.png", page((300, 200)))
        self.shots("add", self.out, shot)
        with Image.open(self.out / self.manifest()["images"][0]["preview"]) as preview:
            self.assertEqual(preview.size, (300, 200))

    def test_tall_page_warns_that_the_preview_lost_detail(self):
        shot = self.save("tall.png", page((1280, 6000)))
        self.shots("add", self.out, shot)
        entry = self.manifest()["images"][0]
        self.assertLess(entry["scale"], 0.5)
        self.assertIn("use diff crops", entry["warning"])

    def test_transparent_screenshot_is_flattened_over_white(self):
        shot = self.save("alpha.png", Image.new("RGBA", (50, 50), (255, 0, 0, 0)))
        self.shots("add", self.out, shot)
        with Image.open(self.out / self.manifest()["images"][0]["preview"]) as preview:
            self.assertGreater(min(preview.getpixel((25, 25))), 240)

    def test_animated_input_keeps_going_with_a_warning(self):
        frames = [Image.new("RGB", (20, 20), color) for color in ((255, 0, 0), (0, 255, 0))]
        shot = self.root / "anim.gif"
        frames[0].save(shot, save_all=True, append_images=frames[1:])
        result = self.shots("add", self.out, shot)
        self.assertEqual(result.returncode, 0)
        self.assertIn("2 frames", self.manifest()["images"][0]["warning"])


class DedupeTest(ShotsTest):
    def test_identical_pixels_with_different_metadata_dedupe_but_keep_both_originals(self):
        image = page()
        first = self.save("a.png", image)
        info = PngImagePlugin.PngInfo()
        info.add_text("note", "different bytes")
        second = self.save("b.png", image, pnginfo=info)
        self.assertNotEqual(self.sha(first), self.sha(second))
        result = self.shots("add", self.out, first, second)
        self.assertEqual(result.returncode, 0)
        images = self.manifest()["images"]
        self.assertEqual([entry["status"] for entry in images], ["ok", "duplicate"])
        self.assertEqual(images[1]["duplicate_of"], 1)
        self.assertEqual(len(list((self.out / "preview").iterdir())), 1)
        self.assertEqual(len(list((self.out / "orig").iterdir())), 2)

    def test_one_pixel_difference_is_not_a_duplicate(self):
        first = page()
        second = first.copy()
        second.putpixel((700, 400), (0, 0, 0))
        self.shots("add", self.out, self.save("a.png", first), self.save("b.png", second))
        self.assertEqual([e["status"] for e in self.manifest()["images"]], ["ok", "ok"])

    def test_opaque_rgb_difference_is_not_hidden_by_equal_alpha(self):
        first = Image.new("RGBA", (64, 64), (10, 20, 30, 255))
        second = first.copy()
        second.putpixel((5, 5), (200, 20, 30, 255))
        self.shots("add", self.out, self.save("a.png", first), self.save("b.png", second))
        self.assertEqual([e["status"] for e in self.manifest()["images"]], ["ok", "ok"])

    def test_rgb_and_fully_opaque_rgba_of_the_same_pixels_dedupe(self):
        rgb = page((120, 80))
        self.shots("add", self.out, self.save("a.png", rgb), self.save("b.png", rgb.convert("RGBA")))
        self.assertEqual(self.manifest()["images"][1]["status"], "duplicate")

    def test_dedupe_works_across_invocations(self):
        shot = self.save("a.png", page())
        self.shots("add", self.out, shot)
        self.shots("add", self.out, shot)
        manifest = self.manifest()
        self.assertEqual([e["status"] for e in manifest["images"]], ["ok", "duplicate"])
        self.assertEqual(len(list((self.out / "orig").iterdir())), 1)


class SheetTest(ShotsTest):
    def test_labeled_sheet_is_capped_and_lists_its_images(self):
        shots = [self.save(f"s{i}.png", page((800, 600), (i * 20, 100, 200))) for i in range(3)]
        result = self.shots("add", self.out, *[f"{name}={shot}" for name, shot in zip(("home", "cart", "pay"), shots)])
        self.assertEqual(result.returncode, 0)
        sheet = self.manifest()["sheets"][0]
        self.assertEqual(sheet["images"], [1, 2, 3])
        with Image.open(self.out / sheet["path"]) as image:
            self.assertLessEqual(max(image.size), 1024)
            label_band = image.crop((0, 0, 256, 18))
            self.assertGreater(max(label_band.getextrema()[0]), 200)

    def test_more_than_sixteen_images_spill_to_a_second_sheet(self):
        shots = [self.save(f"s{i}.png", Image.new("RGB", (64, 64), (i * 10, 0, 0))) for i in range(17)]
        self.shots("add", self.out, *shots)
        self.assertEqual([len(s["images"]) for s in self.manifest()["sheets"]], [16, 1])

    def test_single_image_and_no_sheet_flag_make_no_sheet(self):
        self.shots("add", self.out, self.save("a.png", page()))
        self.assertEqual(self.manifest()["sheets"], [])
        self.shots("add", self.out, "--no-sheet", self.save("b.png", page((100, 100))), self.save("c.png", page((101, 100))))
        self.assertEqual(self.manifest()["sheets"], [])


class DiffTest(ShotsTest):
    def pair(self, mutate):
        before = page()
        after = before.copy()
        mutate(after)
        return self.save("before.png", before), self.save("after.png", after), before, after

    def diff(self, before, after, *extra):
        return self.shots("diff", self.out, before, after, "--name", "case", *extra)

    def record(self):
        return self.manifest()["diffs"][-1]

    def test_no_change_reports_no_change_and_writes_no_crops(self):
        before, after, *_ = self.pair(lambda image: None)
        result = self.diff(before, after)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.record()["status"], "no-change")
        self.assertEqual(list((self.out / "diff").iterdir()), [])

    def test_small_regression_is_cropped_at_native_detail(self):
        before, after, before_image, after_image = self.pair(lambda image: image.paste((200, 30, 30), (1000, 500, 1012, 512)))
        result = self.diff(before, after)
        self.assertEqual(result.returncode, 0, result.stderr)
        record = self.record()
        self.assertEqual(record["status"], "changed")
        self.assertEqual(len(record["regions"]), 1)
        region = record["regions"][0]
        left, top, right, bottom = region["box"]
        self.assertTrue(left <= 1000 and top <= 500 and right >= 1012 and bottom >= 512)
        self.assertLess(right - left, 120)
        with Image.open(self.out / region["after"]["path"]) as crop:
            self.assertEqual(crop.size, (right - left, bottom - top))
            self.assertEqual(crop.convert("RGB").tobytes(), after_image.crop(region["box"]).tobytes())
        with Image.open(self.out / region["before"]["path"]) as crop:
            self.assertEqual(crop.convert("RGB").tobytes(), before_image.crop(region["box"]).tobytes())
        self.assertLess(region["after"]["bytes"], 4000)
        with Image.open(self.out / record["overview"]["path"]) as overview:
            self.assertLessEqual(max(overview.size), 1024)

    def test_single_pixel_change_is_found(self):
        before, after, *_ = self.pair(lambda image: image.putpixel((3, 897), (0, 0, 0)))
        self.diff(before, after)
        record = self.record()
        self.assertEqual(record["status"], "changed")
        self.assertEqual(record["regions"][0]["box"][2], 28)

    def test_rgb_only_difference_under_opaque_alpha_is_found(self):
        first = Image.new("RGBA", (300, 300), (10, 20, 30, 255))
        second = first.copy()
        second.paste((250, 20, 30, 255), (100, 100, 110, 110))
        self.diff(self.save("a.png", first), self.save("b.png", second))
        self.assertEqual(self.record()["status"], "changed")

    def test_two_distant_changes_make_two_regions(self):
        def mutate(image):
            image.paste((255, 0, 0), (50, 50, 60, 60))
            image.paste((0, 0, 255), (1300, 800, 1310, 810))

        before, after, *_ = self.pair(mutate)
        self.diff(before, after)
        self.assertEqual(len(self.record()["regions"]), 2)

    def test_size_mismatch_falls_back_to_full_previews(self):
        first = self.save("a.png", page())
        second = self.save("b.png", page((1440, 901)))
        result = self.diff(first, second)
        self.assertEqual(result.returncode, 0)
        record = self.record()
        self.assertEqual((record["status"], record["reason"]), ("fallback", "size-mismatch"))
        for preview in record["full_previews"]:
            self.assertTrue((self.out / preview).is_file())

    def test_large_change_falls_back_to_full_previews(self):
        before, after, *_ = self.pair(lambda image: image.paste((0, 0, 0), (0, 0, 1440, 700)))
        result = self.diff(before, after)
        self.assertEqual(result.returncode, 0)
        record = self.record()
        self.assertEqual((record["status"], record["reason"]), ("fallback", "large-change"))
        self.assertEqual(len(record["full_previews"]), 2)

    def test_tolerance_ignores_faint_noise_but_not_real_changes(self):
        def mutate(image):
            image.putpixel((10, 10), (241, 240, 245))
            image.paste((255, 0, 0), (700, 400, 720, 420))

        before, after, *_ = self.pair(mutate)
        self.diff(before, after, "--tolerance", "3")
        record = self.record()
        self.assertEqual(len(record["regions"]), 1)
        self.assertGreater(record["regions"][0]["box"][0], 600)

    def test_noise_below_tolerance_only_is_no_change(self):
        before, after, *_ = self.pair(lambda image: image.putpixel((10, 10), (241, 240, 245)))
        self.diff(before, after, "--tolerance", "3")
        self.assertEqual(self.record()["status"], "no-change")


class FailurePathTest(ShotsTest):
    def bomb(self):
        def chunk(kind, data):
            body = kind + data
            return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

        path = self.root / "bomb.png"
        path.write_bytes(
            b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")
        )
        return path

    def test_bad_inputs_exit_3_keep_originals_and_keep_the_valid_evidence(self):
        good = self.save("good.png", page())
        garbage = self.root / "garbage.png"
        garbage.write_bytes(b"this is not a png at all")
        empty = self.root / "empty.png"
        empty.write_bytes(b"")
        truncated = self.root / "truncated.png"
        truncated.write_bytes(good.read_bytes()[:300])
        result = self.shots("add", self.out, good, garbage, empty, truncated, self.bomb())
        self.assertEqual(result.returncode, 3, result.stderr)
        images = self.manifest()["images"]
        self.assertEqual([e["status"] for e in images], ["ok", "unreadable", "unreadable", "unreadable", "unreadable"])
        self.assertTrue((self.out / images[0]["preview"]).is_file())
        for entry, source in zip(images[1:4], (garbage, empty, truncated)):
            self.assertEqual((self.out / entry["orig"]).read_bytes(), source.read_bytes())
        self.assertIn("DecompressionBombError", images[4]["reason"])
        self.assertEqual(self.manifest()["status"], "insufficient")
        self.assertEqual(result.stdout.count("INSUFFICIENT"), 4)

    def test_unwritable_preview_is_output_failed_with_original_kept(self):
        self.seed()
        (self.out / "preview").chmod(0o500)
        self.addCleanup((self.out / "preview").chmod, 0o700)
        shot = self.save("a.png", page())
        result = self.shots("add", self.out, shot)
        self.assertEqual(result.returncode, 3)
        entry = self.manifest()["images"][-1]
        self.assertEqual(entry["status"], "output-failed")
        self.assertEqual(self.sha(self.out / entry["orig"]), self.sha(shot))

    def test_diff_with_an_unreadable_side_is_insufficient_and_never_compares(self):
        good = self.save("good.png", page())
        garbage = self.root / "garbage.png"
        garbage.write_bytes(b"nope")
        result = self.shots("diff", self.out, good, garbage)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.manifest()["diffs"], [])
        self.assertTrue((self.out / self.manifest()["images"][0]["preview"]).is_file())

    def test_nothing_in_the_output_is_larger_than_the_cap(self):
        shot = self.save("huge.png", page((4000, 3000)))
        self.shots("add", self.out, shot)
        for path in (self.out / "preview").iterdir():
            with Image.open(path) as image:
                self.assertLessEqual(max(image.size), 1024)


class HardeningTest(ShotsTest):
    def test_damaged_pngs_are_unreadable_not_ok(self):
        good = self.save("good.png", page((200, 200)))
        raw = good.read_bytes()
        truncated = self.root / "cut.png"
        truncated.write_bytes(raw[:-12])
        flipped = bytearray(raw)
        position = raw.index(b"IDAT")
        length = int.from_bytes(raw[position - 4:position], "big")
        flipped[position + 4 + length] ^= 1
        crc = self.root / "crc.png"
        crc.write_bytes(bytes(flipped))
        result = self.shots("add", self.out, truncated, crc)
        self.assertEqual(result.returncode, 3)
        self.assertEqual([e["status"] for e in self.manifest()["images"]], ["unreadable", "unreadable"])

    def test_images_over_the_pixel_limit_are_rejected_even_when_pillow_only_warns(self):
        big = self.save("big.png", Image.new("1", (10000, 8001)))
        result = self.shots("add", self.out, big)
        self.assertEqual(result.returncode, 3)
        entry = self.manifest()["images"][0]
        self.assertEqual(entry["status"], "unreadable")
        self.assertTrue((self.out / entry["orig"]).is_file())

    def test_sixteen_bit_difference_is_never_reported_as_no_change(self):
        low = self.save("lo.png", Image.new("I;16", (128, 128), 1000))
        high = self.save("hi.png", Image.new("I;16", (128, 128), 60000))
        result = self.shots("diff", self.out, low, high, "--name", "depth")
        self.assertEqual(result.returncode, 0)
        record = self.manifest()["diffs"][0]
        self.assertEqual((record["status"], record["reason"]), ("fallback", "unsupported-mode"))
        self.assertIn("clipped", self.manifest()["images"][0]["warning"])

    def test_alpha_only_difference_is_found(self):
        first = Image.new("RGBA", (200, 200), (10, 20, 30, 255))
        second = first.copy()
        second.paste((10, 20, 30, 128), (50, 50, 60, 60))
        self.shots("diff", self.out, self.save("a.png", first), self.save("b.png", second))
        self.assertEqual(self.manifest()["diffs"][0]["status"], "changed")

    def test_second_diff_with_the_same_name_keeps_the_first_evidence(self):
        base = page()
        red, green = base.copy(), base.copy()
        red.paste((255, 0, 0), (100, 100, 112, 112))
        green.paste((0, 255, 0), (100, 100, 112, 112))
        paths = [self.save(name, image) for name, image in (("base.png", base), ("red.png", red), ("green.png", green))]
        self.shots("diff", self.out, paths[0], paths[1])
        self.shots("diff", self.out, paths[0], paths[2])
        first, second = self.manifest()["diffs"]
        self.assertNotEqual(first["regions"][0]["after"]["path"], second["regions"][0]["after"]["path"])
        with Image.open(self.out / first["regions"][0]["after"]["path"]) as crop:
            self.assertEqual(crop.convert("RGB").getpixel((24, 24)), (255, 0, 0))
        with Image.open(self.out / second["regions"][0]["after"]["path"]) as crop:
            self.assertEqual(crop.convert("RGB").getpixel((24, 24)), (0, 255, 0))

    def test_concurrent_adds_with_the_same_label_keep_both_captures(self):
        first = self.save("one.png", page((300, 300), (1, 2, 3)))
        second = self.save("two.png", page((300, 300), (9, 8, 7)))
        runs = [subprocess.Popen([sys.executable, str(SCRIPT), "add", str(self.out), f"home={shot}"], stdout=subprocess.DEVNULL) for shot in (first, second)]
        self.assertEqual([run.wait() for run in runs], [0, 0])
        images = self.manifest()["images"]
        self.assertEqual(sorted(e["id"] for e in images), [1, 2])
        self.assertEqual(len(list((self.out / "preview").iterdir())), 2)

    def test_sheet_write_failure_exits_3_and_still_writes_the_manifest(self):
        (self.out / "sheets").mkdir(parents=True)
        (self.out / "sheets").chmod(0o500)
        self.addCleanup((self.out / "sheets").chmod, 0o700)
        result = self.shots("add", self.out, self.save("a.png", page((200, 200))), self.save("b.png", page((201, 200))))
        self.assertEqual(result.returncode, 3)
        self.assertNotIn("Traceback", result.stderr)
        manifest = self.manifest()
        self.assertEqual(manifest["status"], "insufficient")
        self.assertEqual(len(list((self.out / "preview").iterdir())), 2)

    def test_a_later_sheet_failure_keeps_the_earlier_sheet_indexed(self):
        spec = importlib.util.spec_from_file_location("shots_sheets", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = module.write_atomic

        def flaky(path, writer):
            if path.name == "sheet-02.jpg":
                raise OSError(28, "No space left on device")
            return original(path, writer)

        module.write_atomic = flaky
        shots = [str(self.save(f"s{i}.png", Image.new("RGB", (64, 64), (i * 10, 0, 0)))) for i in range(17)]
        with contextlib.redirect_stdout(io.StringIO()):
            code = module.main(["add", str(self.out), *shots])
        self.assertEqual(code, 3)
        manifest = self.manifest()
        self.assertEqual([sheet["path"] for sheet in manifest["sheets"]], ["sheets/sheet-01.jpg"])
        self.assertEqual(manifest["status"], "insufficient")

    def test_occupied_sheet_name_is_skipped_not_overwritten(self):
        self.seed()
        (self.out / "sheets").mkdir(parents=True, exist_ok=True)
        (self.out / "sheets" / "sheet-01.jpg").write_bytes(b"orphan")
        self.shots("add", self.out, self.save("a.png", page((200, 200))), self.save("b.png", page((201, 200))))
        self.assertEqual((self.out / "sheets" / "sheet-01.jpg").read_bytes(), b"orphan")
        self.assertEqual(self.manifest()["sheets"][-1]["path"], "sheets/sheet-02.jpg")

    def test_fifo_lock_file_is_refused_not_hung_on(self):
        self.out.mkdir()
        os.mkfifo(self.out / ".lock")
        result = subprocess.run([sys.executable, str(SCRIPT), "add", str(self.out), str(self.save("a.png", page((100, 100))))], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 3)

    def test_stale_temporary_originals_are_swept(self):
        (self.out / "orig").mkdir(parents=True)
        (self.out / "orig" / ".tmp-left").write_bytes(b"x")
        self.shots("add", self.out, self.save("a.png", page((100, 100))))
        self.assertFalse((self.out / "orig" / ".tmp-left").exists())

    def test_stdout_failure_is_not_blamed_on_the_proof_folder(self):
        with open("/dev/full", "w") as full:
            result = subprocess.run([sys.executable, str(SCRIPT), "add", str(self.out), str(self.save("a.png", page((100, 100))))], stdout=full, stderr=subprocess.PIPE, text=True)
        self.assertNotIn("proof folder unusable", result.stderr)
        self.assertEqual(self.manifest()["status"], "ok")

    def test_png_with_a_damaged_tail_is_unreadable(self):
        raw = self.save("a.png", page((100, 100))).read_bytes()
        cut = self.root / "cut.png"
        cut.write_bytes(raw[:-4])
        flipped = bytearray(raw)
        flipped[-1] ^= 1
        bad = self.root / "bad.png"
        bad.write_bytes(bytes(flipped))
        result = self.shots("add", self.out, cut, bad)
        self.assertEqual(result.returncode, 3)
        self.assertEqual([e["status"] for e in self.manifest()["images"]], ["unreadable", "unreadable"])

    def test_sixteen_bit_color_low_byte_difference_is_neither_deduped_nor_no_change(self):
        def chunk(kind, data):
            body = kind + data
            return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

        def png16(value):
            row = b"\x00" + struct.pack(">HHH", value, value, value) * 4
            return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 16, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(row * 4)) + chunk(b"IEND", b"")

        first, second = self.root / "a.png", self.root / "b.png"
        first.write_bytes(png16(0x2200))
        second.write_bytes(png16(0x22FF))
        result = self.shots("diff", self.out, first, second)
        self.assertEqual(result.returncode, 0, result.stderr)
        images = self.manifest()["images"]
        self.assertEqual([e["status"] for e in images], ["ok", "ok"])
        self.assertEqual(self.manifest()["diffs"][0]["reason"], "unsupported-mode")

    def test_symlinked_originals_folder_is_refused(self):
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.out.mkdir()
        (self.out / "orig").symlink_to(elsewhere)
        result = self.shots("add", self.out, self.save("a.png", page((100, 100))))
        self.assertEqual(result.returncode, 3)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_symlink_with_the_expected_original_name_is_not_reused(self):
        shot = self.save("a.png", page((100, 100)))
        name = f"a-{self.sha(shot)[:16]}.png"
        self.seed()
        (self.out / "orig").mkdir(parents=True, exist_ok=True)
        decoy = self.root / "decoy.png"
        decoy.write_bytes(shot.read_bytes())
        (self.out / "orig" / name).symlink_to(decoy)
        self.shots("add", self.out, shot)
        entry = self.manifest()["images"][-1]
        real = self.out / entry["orig"]
        self.assertFalse(real.is_symlink())
        self.assertNotEqual(real.name, name)
        decoy.unlink()
        self.assertEqual(self.sha(real), self.sha(shot))

    def test_a_deleted_preview_makes_the_next_run_fail_closed(self):
        shot = self.save("a.png", page((100, 100)))
        self.shots("add", self.out, shot)
        (self.out / self.manifest()["images"][0]["preview"]).unlink()
        before = {str(p): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        self.assertEqual(self.shots("add", self.out, shot).returncode, 3)
        self.assertEqual({str(p): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}, before)

    def test_manifest_stays_insufficient_after_a_later_good_add(self):
        self.shots("add", self.out, self.root / "missing.png")
        result = self.shots("add", self.out, self.save("a.png", page((100, 100))))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.manifest()["status"], "insufficient")
        self.assertIn("earlier failures", result.stdout)

    def test_failed_crop_write_removes_partial_diff_files_and_records_the_gap(self):
        spec = importlib.util.spec_from_file_location("shots_under_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original, calls = module.save_crop, []

        def flaky(*arguments):
            calls.append(1)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return original(*arguments)

        module.save_crop = flaky
        base = page()
        changed = base.copy()
        changed.paste((255, 0, 0), (100, 100, 112, 112))
        with contextlib.redirect_stdout(io.StringIO()):
            code = module.main(["diff", str(self.out), str(self.save("a.png", base)), str(self.save("b.png", changed)), "--name", "case"])
        self.assertEqual(code, 3)
        self.assertEqual(list((self.out / "diff").iterdir()), [])
        manifest = self.manifest()
        self.assertEqual(manifest["diffs"][0]["status"], "insufficient")
        self.assertIn("No space left", manifest["diffs"][0]["reason"])
        self.assertEqual(manifest["status"], "insufficient")

    def test_output_folder_that_cannot_be_created_exits_3_without_a_traceback(self):
        blocker = self.root / "file"
        blocker.write_text("x")
        result = self.shots("add", blocker / "proof", self.save("a.png", page((100, 100))))
        self.assertEqual(result.returncode, 3)
        self.assertNotIn("Traceback", result.stderr)

    def test_failed_original_copy_leaves_no_partial_file(self):
        shot = self.save("a.png", Image.frombytes("RGB", (200, 200), os.urandom(200 * 200 * 3)))
        self.assertGreater(shot.stat().st_size, 2048)

        def limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (2048, 2048))

        result = subprocess.run([sys.executable, str(SCRIPT), "add", str(self.out), str(shot)], capture_output=True, text=True, preexec_fn=limit)
        self.assertEqual(result.returncode, 3)
        self.assertEqual(list((self.out / "orig").iterdir()), [])


class StrongerAssertionsTest(ShotsTest):
    def test_sheet_cells_show_the_previews(self):
        shots = [self.save(f"s{i}.png", Image.new("RGB", (400, 300), color)) for i, color in enumerate(((200, 0, 0), (0, 200, 0)))]
        self.shots("add", self.out, *shots)
        with Image.open(self.out / self.manifest()["sheets"][0]["path"]) as sheet:
            first, second = sheet.getpixel((128, 128)), sheet.getpixel((256 + 128, 128))
        self.assertGreater(first[0], 150)
        self.assertGreater(second[1], 150)

    def test_overview_marks_the_changed_region_in_red(self):
        base = page()
        changed = base.copy()
        changed.paste((0, 0, 255), (700, 400, 712, 412))
        self.shots("diff", self.out, self.save("a.png", base), self.save("b.png", changed))
        with Image.open(self.out / self.manifest()["diffs"][0]["overview"]["path"]) as overview:
            reds = [px for px in overview.convert("RGB").getdata() if px[0] > 200 and px[1] < 60 and px[2] < 60]
        self.assertGreater(len(reds), 20)

    def test_fallbacks_reference_two_distinct_existing_previews(self):
        first = self.save("a.png", page())
        second = self.save("b.png", page((1440, 901)))
        self.shots("diff", self.out, first, second)
        before, after = self.manifest()["diffs"][0]["full_previews"]
        self.assertNotEqual(before, after)
        self.assertTrue((self.out / before).is_file() and (self.out / after).is_file())

    def test_large_pages_still_get_a_preview_and_a_clean_exit(self):
        result = self.shots("add", self.out, self.save("huge.png", page((4000, 3000))), "--no-sheet")
        self.assertEqual(result.returncode, 0)
        entry = self.manifest()["images"][0]
        self.assertEqual(entry["status"], "ok")
        self.assertTrue((self.out / entry["preview"]).is_file())


def exif_chunk(orientation):
    exif = Image.Exif()
    exif[274] = orientation
    body = b"eXIf" + exif.tobytes()[6:]
    return struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body))


def png16(rows, filtered=False, extra=b""):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    width = len(rows[0])
    lines = b""
    for row in rows:
        raw = b"".join(struct.pack(">HHH", *pixel) for pixel in row)
        if filtered:
            raw = bytes((raw[i] - (raw[i - 6] if i >= 6 else 0)) & 255 for i in range(len(raw)))
        lines += bytes([1 if filtered else 0]) + raw
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 16, 2, 0, 0, 0))
        + extra
        + chunk(b"IDAT", zlib.compress(lines))
        + chunk(b"IEND", b"")
    )


def gradient(low=0):
    return [[(x * 700 + y * 31 + low, x * 300 + 5, y * 900 + 7) for x in range(6)] for y in range(4)]


class ExistingEvidenceTest(ShotsTest):
    def snapshot(self):
        return {str(p.relative_to(self.out)): p.read_bytes() for p in sorted(self.out.rglob("*")) if p.is_file() and p.name != ".lock"}

    def test_truncated_manifest_then_same_label_leaves_all_evidence_untouched(self):
        self.shots("add", self.out, f"home={self.save('a.png', page((300, 200)))}", f"other={self.save('o.png', page((300, 201)))}")
        manifest = self.out / "manifest.json"
        manifest.write_bytes(manifest.read_bytes()[:40])
        before = self.snapshot()
        result = self.shots("add", self.out, f"home={self.save('b.png', page((300, 202), (1, 2, 3)))}")
        self.assertEqual(result.returncode, 3)
        self.assertIn("left untouched", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_malformed_but_parseable_manifests_fail_closed(self):
        self.shots("add", self.out, self.save("a.png", page((300, 200))))
        good = (self.out / "manifest.json").read_text()
        broken = [
            "[]",
            json.dumps({"schema": 2, "images": []}),
            json.dumps({"schema": 1, "images": "x"}),
            json.dumps({"schema": 1, "images": [{"id": 7}]}),
            json.dumps({"schema": 1, "images": [], "sheets": {}}),
            json.dumps({"schema": 1, "images": [], "diffs": [1]}),
        ]
        for text in broken:
            with self.subTest(text=text):
                (self.out / "manifest.json").write_text(text)
                before = self.snapshot()
                for command in (("add", self.out, self.save("n.png", page((200, 200)))), ("diff", self.out, self.root / "n.png", self.root / "n.png")):
                    self.assertEqual(self.shots(*command).returncode, 3)
                self.assertEqual(self.snapshot(), before)
        (self.out / "manifest.json").write_text(good)
        self.assertEqual(self.shots("add", self.out, self.root / "n.png").returncode, 0)

    def test_unreadable_and_symlinked_manifest_fail_closed(self):
        self.shots("add", self.out, self.save("a.png", page((300, 200))))
        manifest = self.out / "manifest.json"
        (self.root / "elsewhere.json").write_bytes(manifest.read_bytes())
        manifest.unlink()
        manifest.symlink_to(self.root / "elsewhere.json")
        before = self.snapshot()
        self.assertEqual(self.shots("add", self.out, self.save("n.png", page((200, 200)))).returncode, 3)
        self.assertEqual(self.snapshot(), before)
        manifest.unlink()
        manifest.mkdir()
        self.assertEqual(self.shots("add", self.out, self.root / "n.png").returncode, 3)

    def test_missing_manifest_with_existing_evidence_fails_closed(self):
        self.shots("add", self.out, self.save("a.png", page((300, 200))), self.save("b.png", page((300, 201))))
        (self.out / "manifest.json").unlink()
        before = self.snapshot()
        result = self.shots("add", self.out, self.save("n.png", page((200, 200))))
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.out / "manifest.json").exists())

    def test_missing_manifest_with_empty_folders_still_works(self):
        for name in ("orig", "preview", "sheets", "diff"):
            (self.out / name).mkdir(parents=True)
        self.assertEqual(self.shots("add", self.out, self.save("a.png", page((300, 200)))).returncode, 0)

    def test_same_label_collisions_keep_every_earlier_preview_original_and_sheet(self):
        first = self.shots("add", self.out, f"home={self.save('a.png', page((300, 200)))}", f"home={self.save('b.png', page((300, 201)))}")
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.snapshot()
        second = self.shots("add", self.out, f"home={self.save('c.png', page((300, 202)))}", f"home={self.save('d.png', page((300, 203)))}")
        self.assertEqual(second.returncode, 0, second.stderr)
        after = self.snapshot()
        for name, content in before.items():
            if name != "manifest.json":
                self.assertEqual(after[name], content, name)
        self.assertEqual(len(self.manifest()["images"]), 4)
        self.assertEqual(len({e["preview"] for e in self.manifest()["images"]}), 4)
        self.assertEqual(len(self.manifest()["sheets"]), 2)

    def test_orphan_file_at_the_next_preview_name_is_not_overwritten(self):
        self.shots("add", self.out, self.save("a.png", page((300, 200))))
        orphan = self.out / "preview" / "002-home.jpg"
        orphan.write_bytes(b"orphan")
        self.shots("add", self.out, f"home={self.save('b.png', page((300, 201)))}")
        self.assertEqual(orphan.read_bytes(), b"orphan")
        self.assertEqual(len(self.manifest()["images"]), 2)
        self.assertNotEqual(self.manifest()["images"][1]["preview"], "preview/002-home.jpg")


class SixteenBitDedupeTest(ShotsTest):
    def add(self, *payloads):
        paths = []
        for index, payload in enumerate(payloads):
            path = self.root / f"s{index}" / "screen.png"
            path.parent.mkdir()
            path.write_bytes(payload)
            paths.append(path)
        result = self.shots("add", self.out, *paths)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.manifest()["images"]

    def text_chunk(self):
        body = b"tEXtModel\x00test"
        return struct.pack(">I", 10) + body + struct.pack(">I", zlib.crc32(body))

    def test_identical_samples_with_different_metadata_share_one_preview(self):
        plain, tagged = png16(gradient()), png16(gradient(), extra=self.text_chunk())
        self.assertNotEqual(plain, tagged)
        images = self.add(plain, tagged)
        self.assertEqual([e["status"] for e in images], ["ok", "duplicate"])
        self.assertEqual(images[1]["preview"], images[0]["preview"])

    def test_identical_samples_with_different_png_filters_share_one_preview(self):
        images = self.add(png16(gradient()), png16(gradient(), filtered=True))
        self.assertEqual([e["status"] for e in images], ["ok", "duplicate"])

    def test_samples_that_differ_only_in_the_low_byte_are_not_merged(self):
        images = self.add(png16(gradient(0)), png16(gradient(1)))
        self.assertEqual([e["status"] for e in images], ["ok", "ok"])
        self.assertNotEqual(images[0]["preview"], images[1]["preview"])

    def test_grayscale_16_bit_follows_the_same_rule(self):
        base = Image.new("I;16", (16, 16), 1029)
        other = Image.new("I;16", (16, 16), 1030)
        tagged = PngImagePlugin.PngInfo()
        tagged.add_text("Model", "test")
        paths = []
        for name, image, info in (("a", base, None), ("b", base, tagged), ("c", other, None)):
            path = self.root / f"{name}.png"
            image.save(path, pnginfo=info)
            paths.append(path)
        result = self.shots("add", self.out, *paths)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([e["status"] for e in self.manifest()["images"]], ["ok", "duplicate", "ok"])


class IncompleteStateTest(ShotsTest):
    def snapshot(self):
        return {str(p.relative_to(self.out)): p.read_bytes() for p in sorted(self.out.rglob("*")) if p.is_file() and p.name != ".lock"}

    def seeded(self):
        a, b = self.save("a.png", page((300, 200))), self.save("b.png", page((300, 201)))
        self.assertEqual(self.shots("add", self.out, f"home={a}", f"other={b}", f"dup={a}").returncode, 0)
        return json.loads((self.out / "manifest.json").read_text())

    def write(self, data):
        (self.out / "manifest.json").write_text(json.dumps(data))

    def assert_refused(self, *command):
        before = self.snapshot()
        result = self.shots(*command)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def both_commands(self):
        extra = self.save("n.png", page((310, 200)))
        return [("add", self.out, extra), ("diff", self.out, extra, extra)]

    def test_record_without_status_is_refused_before_any_write(self):
        data = self.seeded()
        del data["images"][0]["status"]
        self.write(data)
        for command in self.both_commands():
            self.assert_refused(*command)

    def test_record_missing_fields_or_with_wrong_types_is_refused(self):
        for mutate in (
            lambda d: d["images"][0].pop("preview"),
            lambda d: d["images"][0].pop("orig"),
            lambda d: d["images"][0].update(preview="../../etc/passwd"),
            lambda d: d["images"][0].update(preview="/etc/passwd"),
            lambda d: d["images"][0].update(width="wide"),
            lambda d: d["images"][0].update(status="mystery"),
            lambda d: d["images"][2].update(duplicate_of=99),
            lambda d: d["images"][0].update(label=7),
        ):
            with self.subTest(mutate=mutate):
                shutil.rmtree(self.out, ignore_errors=True)
                data = self.seeded()
                mutate(data)
                self.write(data)
                for command in self.both_commands():
                    self.assert_refused(*command)

    def test_lost_records_with_surviving_evidence_are_refused(self):
        self.seeded()
        self.write({"schema": 1, "images": [], "sheets": [], "diffs": []})
        for command in self.both_commands():
            self.assert_refused(*command)

    def test_missing_preview_original_sheet_or_diff_file_is_refused(self):
        data = self.seeded()
        for target in (data["images"][0]["preview"], data["images"][0]["orig"], data["sheets"][0]["path"]):
            with self.subTest(target=target):
                path = self.out / target
                saved = path.read_bytes()
                path.unlink()
                for command in self.both_commands():
                    self.assert_refused(*command)
                path.write_bytes(saved)

    def test_missing_diff_crop_is_refused(self):
        self.seeded()
        a, b = self.save("c.png", page((300, 200))), self.root / "d.png"
        changed = page((300, 200))
        changed.paste((255, 0, 0), (50, 50, 80, 80))
        changed.save(b)
        self.assertEqual(self.shots("diff", self.out, a, b).returncode, 0)
        crop = next((self.out / "diff").glob("*before.png"))
        crop.unlink()
        for command in self.both_commands():
            self.assert_refused(*command)

    def test_symlinked_evidence_file_is_not_followed(self):
        data = self.seeded()
        target = self.out / data["images"][0]["preview"]
        outside = self.root / "outside.jpg"
        outside.write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to(outside)
        for command in self.both_commands():
            self.assert_refused(*command)
        self.assertTrue(outside.is_file())

    def test_valid_empty_skipped_duplicate_and_collision_states_still_work(self):
        self.assertEqual(self.shots("add", self.out, self.root / "absent.png").returncode, 3)
        self.assertEqual(self.shots("add", self.out, self.save("a.png", page((300, 200)))).returncode, 0)
        self.assertEqual(self.shots("add", self.out, f"x={self.root / 'a.png'}", f"x={self.root / 'a.png'}").returncode, 0)
        self.assertEqual(self.shots("diff", self.out, self.root / "a.png", self.save("c.png", page((300, 200)))).returncode, 0)
        statuses = [e["status"] for e in self.manifest()["images"]]
        self.assertIn("missing", statuses)
        self.assertIn("duplicate", statuses)
        self.assertEqual(self.shots("add", self.out, self.save("e.png", page((301, 200)))).returncode, 0)

    def test_empty_manifest_with_empty_folders_is_accepted(self):
        self.out.mkdir()
        self.write({"schema": 1, "images": [], "sheets": [], "diffs": []})
        self.assertEqual(self.shots("add", self.out, self.save("a.png", page((300, 200)))).returncode, 0)


class OrientedSixteenBitTest(ShotsTest):
    def pair(self, first, second):
        paths = []
        for index, payload in enumerate((first, second)):
            path = self.root / f"p{index}.png"
            path.write_bytes(payload)
            paths.append(path)
        return paths

    def test_full_size_capture_with_metadata_twin_dedupes_and_low_bit_change_does_not(self):
        rows = [[(0x28A0 + x % 17, 0x78F5 - x % 13, 0xC100) for x in range(1440)]] * 900
        low = [[(0x28A1 + x % 17, 0x78F5 - x % 13, 0xC100) for x in range(1440)]] * 900
        plain, tagged = png16(rows), png16(rows, extra=struct.pack(">I", 10) + b"tEXtModel\x00test" + struct.pack(">I", zlib.crc32(b"tEXtModel\x00test")))
        paths = self.pair(plain, tagged)
        third = self.root / "p2.png"
        third.write_bytes(png16(low))
        result = self.shots("add", self.out, *paths, third)
        self.assertEqual(result.returncode, 0, result.stderr)
        images = self.manifest()["images"]
        self.assertEqual([e["status"] for e in images], ["ok", "duplicate", "ok"])
        self.assertFalse(images[0]["pixel_sha256"].startswith("file:"))

    def test_exif_rotation_changes_identity_and_diff_never_says_no_change(self):
        rows = [[(0x1000 + x * 7 + y, 0x2000, 0x3000 + y) for x in range(12)] for y in range(8)]
        upright, rotated = self.pair(png16(rows), png16(rows, extra=exif_chunk(6)))
        result = self.shots("diff", self.out, upright, rotated)
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = self.manifest()
        self.assertEqual([e["status"] for e in manifest["images"]], ["ok", "ok"])
        self.assertEqual([(e["width"], e["height"]) for e in manifest["images"]], [(12, 8), (8, 12)])
        self.assertNotEqual(manifest["diffs"][0]["status"], "no-change")

    def test_same_rotation_and_samples_still_dedupe(self):
        rows = [[(0x1000 + x * 7 + y, 0x2000, 0x3000 + y) for x in range(12)] for y in range(8)]
        first, second = self.pair(png16(rows, extra=exif_chunk(6)), png16(rows, extra=exif_chunk(6), filtered=True))
        self.assertEqual(self.shots("add", self.out, first, second).returncode, 0)
        self.assertEqual([e["status"] for e in self.manifest()["images"]], ["ok", "duplicate"])

    def test_undecodable_low_plane_falls_back_to_file_identity(self):
        spec = importlib.util.spec_from_file_location("shots_low", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        def broken(path):
            raise ValueError("no low plane")

        module.low_byte_plane = broken
        rows = [[(0x1000 + x, 0x2000, 0x3000) for x in range(12)] for y in range(8)]
        first, second = self.pair(png16(rows), png16(rows, extra=exif_chunk(1)))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(["diff", str(self.out), str(first), str(second)]), 0)
        manifest = self.manifest()
        self.assertTrue(all(e["pixel_sha256"].startswith("file:") for e in manifest["images"]))
        self.assertNotEqual(manifest["diffs"][0]["status"], "no-change")


def la16(rows, extra=b""):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    lines = b"".join(b"\x00" + b"".join(struct.pack(">HH", *pixel) for pixel in row) for row in rows)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", len(rows[0]), len(rows), 16, 4, 0, 0, 0))
        + extra
        + chunk(b"IDAT", zlib.compress(lines))
        + chunk(b"IEND", b"")
    )


class GrayAlphaAndTailTest(ShotsTest):
    def snapshot(self):
        return {str(p.relative_to(self.out)): p.read_bytes() for p in sorted(self.out.rglob("*")) if p.is_file() and p.name != ".lock"}

    def files(self, *payloads):
        paths = []
        for index, payload in enumerate(payloads):
            path = self.root / f"g{index}.png"
            path.write_bytes(payload)
            paths.append(path)
        return paths

    def rows(self, gray=0x1234, alpha=0xF0F0):
        return [[(gray + x * 11 + y, alpha - x) for x in range(12)] for y in range(8)]

    def test_gray_alpha_metadata_twins_dedupe(self):
        tagged = b"\x00\x00\x00\x0atEXtModel\x00test" + struct.pack(">I", zlib.crc32(b"tEXtModel\x00test"))
        paths = self.files(la16(self.rows()), la16(self.rows(), extra=tagged))
        self.assertEqual(self.shots("add", self.out, *paths).returncode, 0)
        images = self.manifest()["images"]
        self.assertEqual([e["status"] for e in images], ["ok", "duplicate"])
        self.assertFalse(images[0]["pixel_sha256"].startswith("file:"))

    def test_low_byte_and_alpha_changes_are_distinct(self):
        paths = self.files(la16(self.rows()), la16(self.rows(gray=0x1235)), la16(self.rows(alpha=0xF0F1)))
        self.assertEqual(self.shots("add", self.out, *paths).returncode, 0)
        images = self.manifest()["images"]
        self.assertEqual([e["status"] for e in images], ["ok", "ok", "ok"])
        self.assertEqual(len({e["pixel_sha256"] for e in images}), 3)

    def test_gray_alpha_orientation_is_part_of_identity(self):
        paths = self.files(la16(self.rows()), la16(self.rows(), extra=exif_chunk(6)))
        result = self.shots("diff", self.out, *paths)
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = self.manifest()
        self.assertEqual([(e["width"], e["height"]) for e in manifest["images"]], [(12, 8), (8, 12)])
        self.assertNotEqual(manifest["diffs"][0]["status"], "no-change")

    def test_errors_null_is_refused_before_any_write(self):
        self.seed()
        data = self.manifest()
        data["errors"] = None
        (self.out / "manifest.json").write_text(json.dumps(data))
        before = self.snapshot()
        extra = self.save("n.png", page((310, 200)))
        for command in (("add", self.out, extra), ("diff", self.out, extra, extra)):
            result = self.shots(*command)
            self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(self.snapshot(), before)

    def test_lost_tail_record_with_surviving_evidence_is_refused(self):
        a, b = self.save("a.png", page((300, 200))), self.save("b.png", page((300, 201)))
        self.assertEqual(self.shots("add", self.out, f"home={a}", f"form={b}").returncode, 0)
        data = self.manifest()
        data["images"].pop()
        (self.out / "manifest.json").write_text(json.dumps(data))
        before = self.snapshot()
        extra = self.save("n.png", page((310, 200)))
        for command in (("add", self.out, extra), ("diff", self.out, extra, extra)):
            result = self.shots(*command)
            self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
            self.assertEqual(self.snapshot(), before)


class TransparencyAndOrigTypeTest(ShotsTest):
    def snapshot(self):
        return {str(p.relative_to(self.out)): p.read_bytes() for p in sorted(self.out.rglob("*")) if p.is_file() and p.name != ".lock"}

    def rgb16_with_trns(self, color, key=(0x1818, 0x4646, 0x7272)):
        def chunk(kind, data):
            body = kind + data
            return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

        row = b"\x00" + struct.pack(">HHH", *color) * 4
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 16, 2, 0, 0, 0))
            + chunk(b"tRNS", struct.pack(">HHH", *key))
            + chunk(b"IDAT", zlib.compress(row * 4))
            + chunk(b"IEND", b"")
        )

    def test_trns_matching_and_non_matching_colors_are_never_merged(self):
        paths = []
        for name, key in (("t.png", (0x1818, 0x4646, 0x7272)), ("o.png", (0x1818, 0x4646, 0x7273))):
            path = self.root / name
            path.write_bytes(self.rgb16_with_trns((0x1818, 0x4646, 0x7272), key))
            paths.append(path)
        self.assertEqual(self.shots("add", self.out, *paths).returncode, 0)
        self.assertEqual([e["status"] for e in self.manifest()["images"]], ["ok", "ok"])
        out = self.root / "diffout"
        self.assertEqual(self.shots("diff", out, *paths).returncode, 0)
        self.assertNotEqual(json.loads((out / "manifest.json").read_text())["diffs"][0]["status"], "no-change")

    def test_refused_manifest_preserves_interrupted_copy(self):
        self.seed()
        data = self.manifest()
        data["images"][0]["orig"] = []
        (self.out / "manifest.json").write_text(json.dumps(data))
        extra = self.save("n.png", page((310, 200)))
        for command in (("add", self.out, extra), ("diff", self.out, extra, extra)):
            with self.subTest(command=command[0]):
                (self.out / "orig" / ".tmp-interrupted").write_bytes(b"partial")
                before = self.snapshot()
                self.assertEqual(self.shots(*command).returncode, 3)
                self.assertEqual(self.snapshot(), before)

    def test_non_string_orig_is_refused_before_any_write(self):
        for bad in ([], ["a"], {"a": 1}, 5, True):
            out = self.root / f"o{abs(hash(json.dumps(bad)))}"
            self.out = out
            self.seed()
            data = self.manifest()
            data["images"][0]["orig"] = bad
            (out / "manifest.json").write_text(json.dumps(data))
            before = self.snapshot()
            extra = self.save("n.png", page((310, 200)))
            for command in (("add", out, extra), ("diff", out, extra, extra)):
                result = self.shots(*command)
                self.assertEqual(result.returncode, 3, f"{bad!r} {result.stdout}{result.stderr}")
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
