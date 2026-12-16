"""Offline image validation, local drafts and the shelf thumbnail."""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from PIL import Image, features

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from novelkit import cover_store as store
from novelkit import storage


def sample(fmt="PNG", size=(40, 60), *, mode="RGB", color="teal", **options):
    with io.BytesIO() as buf, Image.new(mode, size, color) as fixture:
        fixture.save(buf, format=fmt, **options)
        return buf.getvalue()


class ImageChecks(unittest.TestCase):
    def test_supported_formats_and_rejection_of_renamed_or_truncated_files(self):
        for fmt in ("PNG", "JPEG", "WEBP"):
            if fmt == "WEBP" and not features.check("webp"):
                continue
            with self.subTest(fmt=fmt):
                result = store.inspect_image(sample(fmt))
                self.assertEqual(result[:3], (fmt, 40, 60))
        for raw in (sample("GIF"), sample("BMP"), sample()[:32], b"", b"not a png"):
            with self.assertRaises(store.Error):
                store.inspect_image(raw)

    def test_only_single_frame_stills(self):
        with Image.new("RGB", (40, 60), "orange") as second:
            animated = sample(save_all=True, append_images=[second])
        with self.assertRaisesRegex(store.Error, "单帧"):
            store.inspect_image(animated)

    def test_dimension_and_pixel_limits_independent_of_encoded_bytes(self):
        for size in ((16385, 1), (1, 16385), (5000, 4801)):
            with self.subTest(size=size):
                tiny_file = sample(size=size, mode="1", color=0)
                with self.assertRaisesRegex(store.Error, "像素"):
                    store.inspect_image(tiny_file)
        with patch.object(store, "MAX_PIXELS", 40 * 60):
            self.assertEqual(store.inspect_image(sample())[1:3], (40, 60))

    def test_upload_checks_before_and_after_base64_decoding(self):
        self.assertEqual(store.MAX_UPLOAD, 10 * 1024**2)
        with patch.object(store, "MAX_UPLOAD", 4):

            def encoded(data):
                return base64.b64encode(data).decode("ascii")

            self.assertEqual(store.decode(encoded(b"1234")), b"1234")
            # Four and five bytes both use eight Base64 characters.
            for value in (encoded(b"12345"), encoded(b"1234567"), "%%%%", "非", None):
                with self.assertRaises(store.Error):
                    store.decode(value)

    def test_transparent_reference_is_composited_on_white(self):
        raw = sample(mode="RGBA", color=(0, 0, 0, 0))
        for outbound in (False, True):
            jpeg = store.inspect_image(raw, outbound=outbound)[3]
            with Image.open(io.BytesIO(jpeg)) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.mode, "RGB")
                self.assertEqual(image.getpixel((20, 20)), (255, 255, 255))


class CoverStore(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.work = self.root / "云海 #1"
        self.work.mkdir()
        self.folder = self.work / ".covers"
        self.path = self.folder / "state.json"
        self.raw = sample()

    def add(self, kind="generated", raw=None, **kwargs):
        with storage.locked():
            return store.add(
                self.work,
                store.read(self.work),
                kind,
                "封面.jpg",
                self.raw if raw is None else raw,
                **kwargs,
            )

    def test_read_is_lazy_and_versions_are_bound_to_book_and_content(self):
        original = store.read(self.work)
        self.assertFalse(self.folder.exists())
        self.assertEqual(store.thumbnail(self.work), "")
        second = self.root / "另一部"
        second.mkdir()
        with self.assertRaises(storage.Conflict):
            store.checked(second, original["version"])
        data = store.checked(self.work, original["version"])
        data.update(
            settings={"image": {"model": "ink", "profile_id": "p", "mode": "chat"}},
            brief="雾中的灯塔",
            summary="少年回乡",
            source_version="manuscript",
        )
        result = store.save(self.work, data)
        self.assertNotIn("version", json.loads(self.path.read_bytes()))
        self.assertEqual(result, store.read(self.work))
        self.assertEqual(result["brief"], "雾中的灯塔")
        self.assertEqual(result["settings"]["image"]["mode"], "chat")
        with self.assertRaises(storage.Conflict):
            store.checked(self.work, original["version"])

    def test_original_is_byte_identical_and_derivatives_strip_metadata(self):
        exif = Image.Exif()
        exif[274] = 6  # Display 90° clockwise.
        exif[270] = "private-location"
        raw = sample("JPEG", (3000, 1500), exif=exif, icc_profile=b"private-profile")
        self.assertIn(b"private-location", raw)
        (item,) = self.add("content", raw)["assets"]
        self.assertEqual((item["width"], item["height"]), (1500, 3000))
        self.assertEqual(store.image_bytes(self.work, item), raw)
        self.assertNotIn(b"private-location", self.path.read_bytes())
        thumb = store.image_bytes(self.work, item, thumb=True)
        outbound = store.inspect_image(raw, outbound=True)[3]
        for jpeg, expected in ((thumb, (180, 360)), (outbound, (1280, 2560))):
            self.assertNotIn(b"private-", jpeg)
            with Image.open(io.BytesIO(jpeg)) as image:
                self.assertEqual(image.size, expected)
                self.assertEqual(image.format, "JPEG")
                self.assertFalse(image.getexif())
                self.assertNotIn("icc_profile", image.info)
        if os.name != "nt":
            for path in (self.folder, *self.folder.iterdir()):
                self.assertFalse(path.stat().st_mode & 0o077)

    def test_reference_size_also_checked_without_base64(self):
        with patch.object(store, "MAX_UPLOAD", len(self.raw) - 1):
            for kind in ("genre", "content"):
                with self.assertRaises(store.Error):
                    self.add(kind)
            self.assertFalse(self.folder.exists())
            self.assertEqual(len(self.add("generated")["assets"]), 1)
        with patch.object(store, "MAX_UPLOAD", len(self.raw)):
            self.assertEqual(len(self.add("content")["assets"]), 2)

    def test_settings_preserve_model_references_without_copying_credentials(self):
        data = store.settings(
            {
                "summary": {"profile_id": "s", "model": "short", "api_key": "private"},
                "image": {"profile_id": "i", "model": "ink", "address": "private"},
                "unknown": "private",
            }
        )
        self.assertEqual(
            data,
            {
                "summary": {"profile_id": "s", "model": "short"},
                "image": {"profile_id": "i", "model": "ink", "mode": "auto"},
            },
        )
        for invalid in (
            {"model": "x" * 257},
            {"profile_id": "x" * 33},
            {"mode": "invalid"},
            None,
        ):
            with self.assertRaises(store.Error):
                store.settings({"image": invalid})

    def test_six_reference_limit_is_shared_and_excludes_generated_art(self):
        for kind in ("genre", "content") * 3:
            self.add(kind)
        before = self.path.read_bytes()
        for kind in ("genre", "content", "unknown"):
            with self.assertRaises(store.Error):
                self.add(kind)
        self.assertEqual(self.path.read_bytes(), before)
        data = self.add(model="ink", instruction="加一只小船")
        self.assertEqual(len(data["assets"]), 7)
        candidate = data["assets"][-1]
        self.assertEqual(candidate["format"], "PNG")  # Filename ends in .jpg.
        self.assertEqual(candidate["instruction"], "加一只小船")
        self.assertEqual(store.thumbnail(self.work), "")
        store.remove(self.work, data, data["assets"][0]["id"])
        self.assertEqual(len(self.add("genre")["assets"]), 7)

    def test_selected_cover_protected_until_replaced_and_deleted_files_are_gone(self):
        data = self.add()
        token = data["assets"][0]["id"]
        data = store.save(self.work, {**data, "selected_id": token})
        url = f"/api/works/{quote(self.work.name, safe='')}/cover/assets/{token}"
        self.assertEqual(store.asset_url(self.work, token), url)
        self.assertEqual(store.thumbnail(self.work), url + "?thumb=1")
        with self.assertRaises(store.Error):
            store.remove(self.work, data, token)
        self.assertEqual(store.read(self.work), data)
        newer = self.add(source_id=token)
        newer["selected_id"] = newer["assets"][-1]["id"]
        saved = store.save(self.work, newer)
        updated = store.remove(self.work, saved, token)
        with self.assertRaises(store.Error):
            store.find(updated, token)
        self.assertFalse(list(self.folder.glob(token + ".*")))
        self.assertEqual(store.image_bytes(self.work, updated["assets"][0]), self.raw)
        self.assertIn(updated["selected_id"], store.thumbnail(self.work))

    def test_tampered_or_missing_files_and_broken_shelf_thumbnail(self):
        data = self.add()
        (item,) = data["assets"]
        token = item["id"]
        store.save(self.work, {**data, "selected_id": token})
        image = self.folder / (token + ".img")
        image.write_bytes(sample(color="navy"))
        with self.assertRaises(store.Error):
            store.image_bytes(self.work, item)
        image.unlink()
        with self.assertRaises(store.Error):
            store.image_bytes(self.work, item)
        (self.folder / (token + ".thumb")).unlink()
        self.assertEqual(store.thumbnail(self.work), "")
        with self.assertRaises(store.Error):
            store.image_bytes(self.work, item, thumb=True)

    def test_invalid_state_does_not_hide_shelf_or_overwrite_record(self):
        data = self.add()
        (item,) = data["assets"]
        broken = [
            b"{",
            b"null",
            b'{"assets":[{}]}',
            b'{"settings":{"image":{"mode":"bad"}}}',
        ]
        for change in ({"id": "../image"}, {"kind": "other"}, {"format": "GIF"}):
            broken.append(json.dumps({"assets": [{**item, **change}]}).encode())
        for content in broken:
            self.path.write_bytes(content)
            with self.assertRaises(store.Error):
                store.read(self.work)
            self.assertEqual(store.thumbnail(self.work), "")
            self.assertEqual(self.path.read_bytes(), content)

    def test_content_can_be_selected_but_genre_and_unknown_tokens_cannot(self):
        self.add("genre")
        data = self.add("content")
        genre, content = data["assets"]
        selected = store.save(self.work, {**data, "selected_id": content["id"]})
        self.assertIn(content["id"], store.thumbnail(self.work))
        with self.assertRaises(store.Error):
            store.remove(self.work, selected, content["id"])
        for changes in (
            {"selected_id": genre["id"]},
            {"selected_id": "0" * 32},
            {"assets": [content, content]},
        ):
            self.path.write_text(json.dumps({**selected, **changes}), encoding="utf-8")
            with self.assertRaises(store.Error):
                store.read(self.work)
            self.assertEqual(store.thumbnail(self.work), "")

    def test_failed_write_leaves_no_orphan_files(self):
        data = self.add()
        original = sorted(self.folder.iterdir())
        with (
            patch.object(store, "save", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            self.add()
        self.assertEqual(sorted(self.folder.iterdir()), original)
        self.assertEqual(store.read(self.work), data)

    @unittest.skipIf(os.name == "nt", "symlinks may require administrator permissions")
    def test_symlinks_are_not_followed_on_read_write_or_remove(self):
        target = self.root / "unrelated"
        target.write_bytes(self.raw)
        data = self.add()
        (item,) = data["assets"]
        for suffix in (".thumb", ".img"):
            path = self.folder / (item["id"] + suffix)
            path.unlink()
            path.symlink_to(target)
            with self.assertRaises(store.Error):
                store.image_bytes(self.work, item, thumb=suffix == ".thumb")
            with self.assertRaises(store.Error):
                store.remove(self.work, data, item["id"])
            path.unlink()
        self.path.unlink()
        self.path.symlink_to(target)
        with self.assertRaises(store.Error):
            store.save(self.work, data)
        with self.assertRaises(store.Error):
            store.read(self.work)
        self.folder.rename(self.root / "real")
        self.folder.symlink_to(self.root / "real", target_is_directory=True)
        self.assertEqual(store.thumbnail(self.work), "")
        with self.assertRaises(store.Error):
            self.add()
        link = self.root / "book-link"
        link.symlink_to(self.work, target_is_directory=True)
        with self.assertRaises(storage.Conflict):
            store.read(link)
        self.assertEqual(target.read_bytes(), self.raw)


if __name__ == "__main__":
    unittest.main()
