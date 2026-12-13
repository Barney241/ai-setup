#!/usr/bin/env python3
import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import stat
import sys
import tempfile
import warnings
import zlib
from pathlib import Path

try:
    import PIL
    from PIL import Image, ImageChops, ImageDraw, ImageOps
except ImportError:
    PIL = None

EXIT_OK = 0
EXIT_INSUFFICIENT = 3
SCHEMA = 1
PREVIEW_EDGE = 1024
JPEG_QUALITY = 80
MAX_PIXELS = 80_000_000
LOSSLESS_MAX_PIXELS = 25_000_000
SHEET_CELLS = 16
SHEET_COLUMNS = 4
LABEL_BAND = 18
TILE = 16
MERGE_GAP_TILES = 2
MAX_REGIONS = 4
CROP_PAD = 24
LARGE_CHANGE_RATIO = 0.6
LABEL_LIMIT = 40
PRIVATE_FILE = 0o600
PRIVATE_DIR = 0o700
EIGHT_BIT_MODES = ("1", "L", "LA", "P", "PA", "RGB", "RGBA", "CMYK", "YCbCr", "LAB", "HSV")


class UnsafeLayout(Exception):
    pass


class Layout:
    def __init__(self, root):
        self.root = Path(root)
        self.originals = self.root / "orig"
        self.previews = self.root / "preview"
        self.sheets = self.root / "sheets"
        self.diffs = self.root / "diff"
        self.manifest = self.root / "manifest.json"

    def make(self):
        for directory in (self.root, self.originals, self.previews, self.sheets, self.diffs):
            directory.mkdir(mode=PRIVATE_DIR, parents=True, exist_ok=True)
            if directory.is_symlink() or not directory.is_dir():
                raise UnsafeLayout(f"{directory.name} is not a plain folder")

    @contextlib.contextmanager
    def locked(self):
        descriptor = os.open(self.root / ".lock", os.O_WRONLY | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW, PRIVATE_FILE)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise UnsafeLayout(".lock is not a plain file")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)

    def relative(self, path):
        return str(Path(path).relative_to(self.root))


def sanitize(text):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip(".-")
    return cleaned[:LABEL_LIMIT] or "shot"


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_atomic(path, writer):
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            writer(handle)
        os.chmod(temporary, PRIVATE_FILE)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def existing_evidence(layout):
    return [
        path
        for folder in (layout.originals, layout.previews, layout.sheets, layout.diffs)
        for path in folder.iterdir()
        if not path.name.startswith(".tmp-")
    ]


IMAGE_STATUSES = ("ok", "duplicate", "missing", "copy-failed", "unprocessed", "unreadable", "output-failed")
DIFF_STATUSES = ("changed", "no-change", "fallback", "insufficient")


def plain_file(layout, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        return False
    current = layout.root
    for part in Path(relative).parts:
        current = current / part
        try:
            info = os.lstat(current)
        except OSError:
            return False
        if stat.S_ISLNK(info.st_mode):
            return False
    return stat.S_ISREG(info.st_mode)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def image_problem(layout, images, entry):
    status = entry.get("status")
    if status not in IMAGE_STATUSES or not isinstance(entry.get("label"), str):
        return "an image record has no valid status or label"
    if status not in ("missing", "copy-failed") and not plain_file(layout, entry.get("orig")):
        return f"original of image {entry['id']} is missing"
    if status in ("ok", "duplicate"):
        if not plain_file(layout, entry.get("preview")):
            return f"preview of image {entry['id']} is missing"
        if not all(isinstance(entry.get(key), int) for key in ("preview_bytes", "width", "height")) or not is_number(entry.get("scale")) or not isinstance(entry.get("pixel_sha256"), str):
            return f"image {entry['id']} has an incomplete record"
    if status == "duplicate":
        twin = entry.get("duplicate_of")
        if not isinstance(twin, int) or not 1 <= twin < entry["id"] or images[twin - 1].get("status") != "ok":
            return f"image {entry['id']} points at no original preview"
    return None


def diff_problem(layout, record):
    status = record.get("status")
    if status not in DIFF_STATUSES:
        return "a diff record has no valid status"
    if status == "fallback" and not (isinstance(record.get("full_previews"), list) and all(plain_file(layout, path) for path in record["full_previews"])):
        return "a diff fallback preview is missing"
    if status == "changed":
        regions = record.get("regions")
        paths = [record.get("overview", {}).get("path") if isinstance(record.get("overview"), dict) else None]
        if not isinstance(regions, list) or not all(isinstance(region, dict) and isinstance(region.get("before"), dict) and isinstance(region.get("after"), dict) for region in regions):
            return "a diff record has malformed regions"
        paths += [region[side].get("path") for region in regions for side in ("before", "after")]
        if not all(plain_file(layout, path) for path in paths):
            return "a diff crop is missing"
    return None


def manifest_problem(layout, loaded):
    if not isinstance(loaded, dict) or loaded.get("schema") != SCHEMA:
        return "manifest.json is malformed"
    sections = [loaded.get(name, []) for name in ("images", "sheets", "diffs")]
    if not all(isinstance(section, list) and all(isinstance(item, dict) for item in section) for section in sections):
        return "manifest.json is malformed"
    images, sheets, diffs = sections
    if [item.get("id") for item in images] != list(range(1, len(images) + 1)):
        return "manifest.json is malformed"
    if not images and existing_evidence(layout):
        return "evidence exists but manifest.json records none of it"
    errors = loaded.get("errors", [])
    if not isinstance(errors, list) or not all(isinstance(item, dict) for item in errors):
        return "manifest.json is malformed"
    if not all(isinstance(entry.get("orig"), (str, type(None))) for entry in images):
        return "manifest.json is malformed"
    kept = {entry["orig"] for entry in images if entry.get("orig")}
    for path in layout.originals.iterdir():
        if not path.name.startswith(".tmp-") and stat.S_ISREG(os.lstat(path).st_mode) and layout.relative(path) not in kept:
            return "an original is not recorded in manifest.json"
    for entry in images:
        problem = image_problem(layout, images, entry)
        if problem:
            return problem
    for sheet in sheets:
        if not plain_file(layout, sheet.get("path")):
            return "a contact sheet is missing"
    for record in diffs:
        problem = diff_problem(layout, record)
        if problem:
            return problem
    return None


def load_manifest(layout):
    if not layout.manifest.exists() and not layout.manifest.is_symlink():
        if existing_evidence(layout):
            raise UnsafeLayout("evidence exists without manifest.json; left untouched")
        return {"schema": SCHEMA, "tool": "ai-setup-shots", "images": [], "sheets": [], "diffs": []}
    try:
        if not layout.manifest.is_file() or layout.manifest.is_symlink():
            raise ValueError("not a plain file")
        loaded = json.loads(layout.manifest.read_text())
    except (OSError, ValueError) as error:
        raise UnsafeLayout(f"manifest.json unreadable ({type(error).__name__}); left untouched") from error
    problem = manifest_problem(layout, loaded)
    if problem:
        raise UnsafeLayout(f"{problem}; left untouched")
    for name in ("images", "sheets", "diffs"):
        loaded.setdefault(name, [])
    return loaded


def save_manifest(layout, manifest):
    manifest["backend"] = {"name": "pillow", "version": PIL.__version__} if PIL else None
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    write_atomic(layout.manifest, lambda handle: handle.write(text.encode()))


def copy_original(layout, source):
    digest = file_sha256(source)
    suffix = sanitize(Path(source).suffix.lstrip(".")).lower()
    stem = f"{sanitize(Path(source).stem)}-{digest[:16]}"
    descriptor, temporary = tempfile.mkstemp(dir=layout.originals, prefix=".tmp-")
    try:
        copied = hashlib.sha256()
        with os.fdopen(descriptor, "wb") as target, open(source, "rb") as origin:
            for block in iter(lambda: origin.read(1 << 20), b""):
                copied.update(block)
                target.write(block)
        if copied.hexdigest() != digest:
            raise OSError(0, "source changed while copying")
        counter = 0
        while True:
            destination = layout.originals / f"{stem}{'' if counter == 0 else f'-{counter}'}.{suffix}"
            if not (destination.exists() or destination.is_symlink()):
                os.rename(temporary, destination)
                return destination, digest
            if not destination.is_symlink() and destination.is_file() and file_sha256(destination) == digest:
                return destination, digest
            counter += 1
    finally:
        Path(temporary).unlink(missing_ok=True)


def flatten(image):
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    if rgba.getextrema()[3][0] == 255:
        return rgba.convert("RGB")
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(background, rgba).convert("RGB")


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_END = b"\x00\x00\x00\x00IEND\xaeB`\x82"


def png_facts(path):
    with open(path, "rb") as handle:
        head = handle.read(26)
        if not head.startswith(PNG_SIGNATURE):
            return None
        handle.seek(-12, os.SEEK_END)
        return {"bit_depth": head[24], "complete": handle.read(12) == PNG_END}


def decode(path):
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as probe:
            probe.verify()
        with Image.open(path) as opened:
            frames = getattr(opened, "n_frames", 1)
            opened.load()
            image = ImageOps.exif_transpose(opened)
    return image, frames


def low_byte_plane(path):
    with Image.open(path) as opened:
        tile = opened.tile[0]
        rawmode = tile.args if isinstance(tile.args, str) else tile.args[0]
        if not rawmode.endswith(";16B"):
            raise ValueError("not 16-bit big-endian samples")
        swapped = rawmode.replace(";16B", ";16L")
        opened.tile = [tile._replace(args=swapped if isinstance(tile.args, str) else (swapped, *tile.args[1:]))]
        opened.load()
        return ImageOps.exif_transpose(opened)


ORIENTATION_TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT if PIL else None,
    3: Image.Transpose.ROTATE_180 if PIL else None,
    4: Image.Transpose.FLIP_TOP_BOTTOM if PIL else None,
    5: Image.Transpose.TRANSPOSE if PIL else None,
    6: Image.Transpose.ROTATE_270 if PIL else None,
    7: Image.Transpose.TRANSVERSE if PIL else None,
    8: Image.Transpose.ROTATE_90 if PIL else None,
}


def png_chunk(kind, body):
    return len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")


def gray_alpha_plane(path):
    with Image.open(path) as opened:
        orientation = opened.getexif().get(274)
    data = Path(path).read_bytes()
    position, header, pixels = len(PNG_SIGNATURE), None, []
    while position + 8 <= len(data):
        length, kind = int.from_bytes(data[position:position + 4], "big"), data[position + 4:position + 8]
        body = data[position + 8:position + 8 + length]
        position += 12 + length
        if kind == b"IHDR":
            header = body
        elif kind == b"IDAT":
            pixels.append(png_chunk(kind, body))
    if header is None or header[8:10] != b"\x10\x04":
        raise ValueError("not 16-bit gray+alpha")
    rewritten = PNG_SIGNATURE + png_chunk(b"IHDR", header[:8] + b"\x08\x06" + header[10:]) + b"".join(pixels) + png_chunk(b"IEND", b"")
    with Image.open(io.BytesIO(rewritten)) as plane:
        plane.load()
        plane = plane.copy()
    return plane.transpose(ORIENTATION_TRANSPOSE[orientation]) if orientation in ORIENTATION_TRANSPOSE else plane


def sixteen_bit_digest(path, image, default, file_digest):
    if "transparency" in image.info:
        return "file:" + file_digest
    if image.mode.startswith("I"):
        return default
    if image.mode not in ("RGB", "RGBA") or image.width * image.height > LOSSLESS_MAX_PIXELS:
        return "file:" + file_digest
    try:
        gray_alpha = image.mode == "RGBA" and Path(path).read_bytes()[:26][25] == 4
        low = gray_alpha_plane(path) if gray_alpha else low_byte_plane(path)
    except Exception:
        return "file:" + file_digest
    if low.size != image.size or low.mode != image.mode:
        return "file:" + file_digest
    digest = hashlib.sha256(f"png16:{'LA' if gray_alpha else image.mode}:{image.width}x{image.height}:".encode())
    if not gray_alpha:
        digest.update(image.tobytes())
    digest.update(low.tobytes())
    return digest.hexdigest()


def pixel_digest(image, rgba):
    digest = hashlib.sha256()
    if image.mode in EIGHT_BIT_MODES:
        normalized = rgba
        digest.update(f"rgba:{normalized.width}x{normalized.height}:".encode())
        digest.update(normalized.tobytes())
    else:
        digest.update(f"{image.mode}:{image.width}x{image.height}:".encode())
        digest.update(image.tobytes())
    return digest.hexdigest()


def write_preview(layout, rgba, entry_id, label):
    preview = flatten(rgba)
    scale = min(1.0, PREVIEW_EDGE / max(preview.size))
    if scale < 1.0:
        preview.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE), Image.Resampling.LANCZOS)
    destination = layout.previews / f"{entry_id:03d}-{sanitize(label)}.jpg"
    extra = 1
    while destination.exists() or destination.is_symlink():
        extra += 1
        destination = layout.previews / f"{entry_id:03d}-{sanitize(label)}-{extra}.jpg"
    write_atomic(destination, lambda handle: preview.save(handle, "JPEG", quality=JPEG_QUALITY, optimize=True))
    return destination, scale, preview


def ingest(layout, manifest, source, label):
    entry = {"id": len(manifest["images"]) + 1, "label": sanitize(label), "source_name": Path(source).name}
    manifest["images"].append(entry)
    if not Path(source).is_file():
        entry.update(status="missing", reason="not a readable file")
        return entry
    try:
        original, digest = copy_original(layout, source)
    except OSError as error:
        entry.update(status="copy-failed", reason=error.strerror or "copy failed")
        return entry
    entry.update(orig=layout.relative(original), bytes=original.stat().st_size, sha256=digest)
    if PIL is None:
        entry.update(status="unprocessed", reason="backend-unavailable")
        return entry
    try:
        image, frames = decode(original)
        rgba = image if image.mode == "RGBA" else image.convert("RGBA")
        digest_of_pixels = pixel_digest(image, rgba)
    except Exception as error:
        entry.update(status="unreadable", reason=type(error).__name__)
        return entry
    facts = png_facts(original)
    if facts and not facts["complete"]:
        entry.update(status="unreadable", reason="png-incomplete")
        return entry
    entry.update(width=image.width, height=image.height, mode=image.mode, pixel_sha256=digest_of_pixels)
    if facts and facts["bit_depth"] == 16:
        entry.update(mode=f"{image.mode}-16bit", pixel_sha256=sixteen_bit_digest(original, image, digest_of_pixels, digest))
    if frames > 1:
        entry["warning"] = f"{frames} frames; only the first is used"
    if entry["mode"] not in EIGHT_BIT_MODES:
        entry["warning"] = f"{entry['mode']} is previewed clipped to 8 bits"
    twin = next(
        (
            other
            for other in manifest["images"][:-1]
            if other.get("pixel_sha256") == entry["pixel_sha256"] and other.get("preview") and (layout.root / other["preview"]).is_file()
        ),
        None,
    )
    if twin:
        entry.update(status="duplicate", duplicate_of=twin["id"], preview=twin["preview"], preview_bytes=twin["preview_bytes"], scale=twin["scale"])
        return entry
    try:
        preview, scale, preview_image = write_preview(layout, rgba, entry["id"], entry["label"])
    except Exception as error:
        entry.update(status="output-failed", reason=getattr(error, "strerror", None) or type(error).__name__)
        return entry
    entry.update(status="ok", preview=layout.relative(preview), preview_bytes=preview.stat().st_size, scale=round(scale, 4))
    if scale < 0.5:
        entry["warning"] = f"downscaled to {scale:.2f}; use diff crops for detail"
    entry["_preview_image"] = preview_image
    return entry


def make_sheets(layout, manifest, entries):
    fresh = [entry for entry in entries if entry["status"] == "ok"]
    if len(fresh) < 2:
        return []
    cell = PREVIEW_EDGE // SHEET_COLUMNS
    written = []
    number = len(manifest["sheets"]) + 1
    for start in range(0, len(fresh), SHEET_CELLS):
        group = fresh[start:start + SHEET_CELLS]
        rows = -(-len(group) // SHEET_COLUMNS)
        sheet = Image.new("RGB", (cell * SHEET_COLUMNS, cell * rows), (32, 32, 32))
        draw = ImageDraw.Draw(sheet)
        for position, entry in enumerate(group):
            left, top = (position % SHEET_COLUMNS) * cell, (position // SHEET_COLUMNS) * cell
            thumb = entry["_preview_image"].copy()
            thumb.thumbnail((cell - 4, cell - LABEL_BAND - 4), Image.Resampling.BOX)
            sheet.paste(thumb, (left + (cell - thumb.width) // 2, top + LABEL_BAND + 2))
            draw.text((left + 4, top + 3), f"{entry['id']}: {entry['label']}"[:34], fill=(255, 255, 255))
        while any(layout.sheets.glob(f"sheet-{number:02d}.*")):
            number += 1
        destination = layout.sheets / f"sheet-{number:02d}.jpg"
        write_atomic(destination, lambda handle: sheet.save(handle, "JPEG", quality=JPEG_QUALITY))
        record = {"path": layout.relative(destination), "bytes": destination.stat().st_size, "images": [entry["id"] for entry in group]}
        manifest["sheets"].append(record)
        written.append(record)
        number += 1
    return written


def changed_mask(before, after, tolerance):
    difference = ImageChops.difference(before.convert("RGBA"), after.convert("RGBA"))
    red, green, blue, alpha = difference.split()
    strongest = ImageChops.lighter(ImageChops.lighter(red, green), ImageChops.lighter(blue, alpha))
    return strongest.point(lambda value: 255 if value > tolerance else 0)


def changed_regions(mask):
    width, height = mask.size
    columns, rows = -(-width // TILE), -(-height // TILE)
    reduced = mask.reduce(TILE)
    cells = reduced.load()
    if reduced.point(lambda value: 255 if value else 0).histogram()[255] > LARGE_CHANGE_RATIO * columns * rows:
        return [(0, 0, width, height)]
    seen = set()
    regions = []
    for row in range(rows):
        for column in range(columns):
            if not cells[column, row] or (column, row) in seen:
                continue
            stack, members = [(column, row)], []
            seen.add((column, row))
            while stack:
                x, y = stack.pop()
                members.append((x, y))
                for dx in range(-MERGE_GAP_TILES - 1, MERGE_GAP_TILES + 2):
                    for dy in range(-MERGE_GAP_TILES - 1, MERGE_GAP_TILES + 2):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < columns and 0 <= ny < rows and cells[nx, ny] and (nx, ny) not in seen:
                            seen.add((nx, ny))
                            stack.append((nx, ny))
            regions.append(members)
    boxes = []
    for members in regions:
        xs, ys = [m[0] for m in members], [m[1] for m in members]
        box = (min(xs) * TILE, min(ys) * TILE, min(width, (max(xs) + 1) * TILE), min(height, (max(ys) + 1) * TILE))
        tight = mask.crop(box).getbbox()
        if tight:
            boxes.append((box[0] + tight[0], box[1] + tight[1], box[0] + tight[2], box[1] + tight[3]))
    return boxes


def union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def pad(box, size):
    return (max(0, box[0] - CROP_PAD), max(0, box[1] - CROP_PAD), min(size[0], box[2] + CROP_PAD), min(size[1], box[3] + CROP_PAD))


def area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def save_crop(layout, image, box, name, written):
    crop = image.crop(box).convert("RGBA")
    if crop.getextrema()[3][0] == 255:
        crop = crop.convert("RGB")
    scale = min(1.0, PREVIEW_EDGE / max(crop.size))
    if scale < 1.0:
        crop.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE), Image.Resampling.LANCZOS)
    destination = layout.diffs / name
    write_atomic(destination, lambda handle: crop.save(handle, "PNG"))
    written.append(destination)
    return {"path": layout.relative(destination), "bytes": destination.stat().st_size, "scale": round(scale, 4)}


def marked_overview(layout, after, boxes, name, written):
    overview = flatten(after)
    draw = ImageDraw.Draw(overview)
    for box in boxes:
        draw.rectangle(box, outline=(255, 0, 0), width=max(2, max(overview.size) // 400))
    scale = min(1.0, PREVIEW_EDGE / max(overview.size))
    if scale < 1.0:
        overview.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE), Image.Resampling.LANCZOS)
    destination = layout.diffs / name
    write_atomic(destination, lambda handle: overview.save(handle, "JPEG", quality=JPEG_QUALITY))
    written.append(destination)
    return {"path": layout.relative(destination), "bytes": destination.stat().st_size}


def compare(layout, before_entry, after_entry, name, tolerance, written, index):
    record = {"name": sanitize(name), "before": before_entry["id"], "after": after_entry["id"], "tolerance": tolerance}
    if before_entry.get("pixel_sha256") == after_entry.get("pixel_sha256"):
        record["status"] = "no-change"
        return record
    if before_entry["mode"] not in EIGHT_BIT_MODES or after_entry["mode"] not in EIGHT_BIT_MODES:
        record.update(status="fallback", reason="unsupported-mode", modes=[before_entry["mode"], after_entry["mode"]], full_previews=[before_entry["preview"], after_entry["preview"]])
        return record
    before, _ = decode(layout.root / before_entry["orig"])
    after, _ = decode(layout.root / after_entry["orig"])
    if before.size != after.size:
        record.update(status="fallback", reason="size-mismatch", sizes=[list(before.size), list(after.size)], full_previews=[before_entry["preview"], after_entry["preview"]])
        return record
    boxes = changed_regions(changed_mask(before, after, tolerance))
    if not boxes:
        record["status"] = "no-change"
        record["note"] = "pixels differ only within tolerance"
        return record
    if len(boxes) > MAX_REGIONS:
        boxes = [union(boxes)]
    padded = [pad(box, after.size) for box in boxes]
    changed_area = sum(area(box) for box in boxes)
    if sum(area(box) for box in padded) > LARGE_CHANGE_RATIO * after.width * after.height:
        record.update(status="fallback", reason="large-change", changed_ratio=round(changed_area / (after.width * after.height), 4), full_previews=[before_entry["preview"], after_entry["preview"]])
        return record
    stem = f"{free_diff_index(layout, index):02d}-{record['name']}"
    record["status"] = "changed"
    record["overview"] = marked_overview(layout, after, padded, f"{stem}-overview.jpg", written)
    record["regions"] = [
        {
            "box": list(box),
            "before": save_crop(layout, before, box, f"{stem}-r{index}-before.png", written),
            "after": save_crop(layout, after, box, f"{stem}-r{index}-after.png", written),
        }
        for index, box in enumerate(padded, 1)
    ]
    return record


def parse_shot(argument):
    if Path(argument).is_file() or "=" not in argument:
        return argument, Path(argument).stem
    label, path = argument.split("=", 1)
    return path, label


def evidence_gaps(manifest):
    gaps = [entry for entry in manifest["images"] if entry["status"] not in ("ok", "duplicate")]
    gaps += [record for record in manifest["diffs"] if record["status"] == "insufficient"]
    return gaps + manifest.get("errors", [])


def finish(layout, manifest, entries, verdict_lines, problems=()):
    for entry in entries:
        entry.pop("_preview_image", None)
    bad = [entry for entry in entries if entry["status"] not in ("ok", "duplicate")]
    manifest["status"] = "insufficient" if evidence_gaps(manifest) else "ok"
    try:
        save_manifest(layout, manifest)
    except OSError as error:
        print(f"shots: manifest not written: {error.strerror}", file=sys.stderr)
        return EXIT_INSUFFICIENT
    for line in verdict_lines:
        print(line)
    for entry in bad:
        print(f"INSUFFICIENT {entry['label']}: {entry.get('reason', entry['status'])} (original kept: {entry.get('orig', 'no')})")
    for problem in problems:
        print(f"INSUFFICIENT {problem}")
    if manifest["status"] == "insufficient" and not bad and not problems:
        print("manifest still insufficient: earlier failures in this proof folder")
    print(f"manifest: {layout.manifest}")
    return EXIT_INSUFFICIENT if bad or problems else EXIT_OK


def preview_lines(entries):
    return [
        f"{entry['id']} {entry['label']}: {entry['preview']} {entry['preview_bytes']}B"
        + (f" (duplicate of {entry['duplicate_of']})" if entry["status"] == "duplicate" else "")
        + (f" [{entry['warning']}]" if entry.get("warning") else "")
        for entry in entries
        if entry["status"] in ("ok", "duplicate")
    ]


def run_add(arguments, layout, manifest):
    entries = [ingest(layout, manifest, *parse_shot(shot)) for shot in arguments.shots]
    problems = []
    sheets = []
    if not arguments.no_sheet and PIL is not None:
        try:
            sheets = make_sheets(layout, manifest, entries)
        except Exception as error:
            reason = getattr(error, "strerror", None) or type(error).__name__
            manifest.setdefault("errors", []).append({"step": "sheet", "reason": reason})
            problems.append(f"sheet: {reason} (previews kept)")
    lines = preview_lines(entries) + [f"sheet: {sheet['path']} {sheet['bytes']}B" for sheet in sheets]
    return finish(layout, manifest, entries, lines, problems)


def run_diff(arguments, layout, manifest):
    entries = [
        ingest(layout, manifest, arguments.before, arguments.name + "-before"),
        ingest(layout, manifest, arguments.after, arguments.name + "-after"),
    ]
    lines = preview_lines(entries)
    problems = []
    if all(entry["status"] in ("ok", "duplicate") for entry in entries):
        for entry in entries:
            entry.pop("_preview_image", None)
        written = []
        try:
            record = compare(layout, entries[0], entries[1], arguments.name, arguments.tolerance, written, len(manifest["diffs"]) + 1)
        except Exception as error:
            leftover = []
            for path in written:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    leftover.append(layout.relative(path))
            reason = f"compare-failed: {getattr(error, 'strerror', None) or type(error).__name__}"
            record = {"name": sanitize(arguments.name), "before": entries[0]["id"], "after": entries[1]["id"], "status": "insufficient", "reason": reason, "leftover": leftover}
            problems.append(f"diff {record['name']}: {reason}")
        manifest["diffs"].append(record)
        lines.append(diff_line(record))
    return finish(layout, manifest, entries, lines, problems)


def free_diff_index(layout, start):
    index = start
    while any(layout.diffs.glob(f"{index:02d}-*")):
        index += 1
    return index


def diff_line(record):
    if record["status"] == "changed":
        return "diff: changed, overview " + record["overview"]["path"] + "; " + "; ".join(
            f"region {r['box']} {r['before']['path']} -> {r['after']['path']}" for r in record["regions"]
        )
    if record["status"] == "fallback":
        return f"diff: fallback ({record['reason']}); use full previews {record['full_previews']}"
    return f"diff: {record['status']}" + (f" ({record['reason']})" if record.get("reason") else "")


def build_parser():
    parser = argparse.ArgumentParser(prog="ai-setup-shots", description="Keep screenshot originals, give agents small previews, sheets and changed-region crops.")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="keep originals, write previews, dedupe, build labeled sheets")
    add.add_argument("out", help="proof folder (created private)")
    add.add_argument("shots", nargs="+", help="PATH or LABEL=PATH")
    add.add_argument("--no-sheet", action="store_true")
    add.set_defaults(run=run_add)
    diff = commands.add_parser("diff", help="compare two screenshots and crop changed regions")
    diff.add_argument("out")
    diff.add_argument("before")
    diff.add_argument("after")
    diff.add_argument("--name", default="diff")
    diff.add_argument("--tolerance", type=int, default=0, help="per-channel difference ignored (default exact)")
    diff.set_defaults(run=run_diff)
    return parser


def main(argv=None):
    arguments = build_parser().parse_args(argv)
    layout = Layout(arguments.out)
    with contextlib.ExitStack() as stack:
        try:
            layout.make()
            stack.enter_context(layout.locked())
            manifest = load_manifest(layout)
            for stale in layout.originals.glob(".tmp-*"):
                stale.unlink(missing_ok=True)
        except (UnsafeLayout, OSError) as error:
            print(f"INSUFFICIENT proof folder unusable: {getattr(error, 'strerror', None) or error}", file=sys.stderr)
            return EXIT_INSUFFICIENT
        return arguments.run(arguments, layout, manifest)


if __name__ == "__main__":
    sys.exit(main())
