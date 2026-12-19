"""Exercise release selection and byte-identical ZIP rebuilds using synthetic data."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPTS = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("integrated_release", SCRIPTS / "integrated-release.py")
release_tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_tools)
REPO = "example/assets"
REV = "a" * 40
CURRENT = {
    "sourceRegion": "jp", "versionName": "16.1.1", "versionCode": 1601010,
    "datasetId": "jp-1601010-aaaaaaaaaaaaaaaa", "buildId": "jp-1601010-aaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb"
}
TAG = "integrated-jp-1601010-15-1"


def release(tag=TAG, draft=False, at="2026-12-17T07:24:35Z"):
    return {"tag_name": tag, "draft": draft, "prerelease": False,
            "target_commitish": REV, "id": 1, "published_at": at, "assets": []}


def identity(path):
    return {"size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


class ReleaseTests(unittest.TestCase):
    def test_existing_release(self):
        old = release("integrated-jp-1601010-14-1", at="2026-12-17T07:00:00Z")
        draft = release("integrated-jp-1601010-16-1", draft=True, at=None)
        plan = release_tools.select_release(CURRENT, [old, release(), draft], "b" * 40)
        self.assertEqual((plan["mode"], plan["tag"], plan["revision"]), ("published", TAG, REV))

    def test_new_tag_is_deterministic(self):
        first = release_tools.select_release(CURRENT, [], REV)
        second = release_tools.select_release(CURRENT, [], "b" * 40)
        self.assertEqual(first["tag"], second["tag"])
        self.assertEqual(first["tag"], "integrated-jp-1601010-1-1")
        self.assertEqual(first["mode"], "new")

    def test_draft_retry(self):
        draft = release(draft=True, at=None)
        plan = release_tools.select_release(CURRENT, [draft], "b" * 40)
        self.assertEqual((plan["mode"], plan["tag"], plan["revision"]), ("draft", TAG, REV))
        with self.assertRaises(ValueError):
            release_tools.select_release(CURRENT, [draft, release("integrated-jp-1601010-16-1", True, None)], REV)

    def test_package_and_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta = root / "metadata/jp"
            meta.mkdir(parents=True)
            (meta / "current.json").write_text(json.dumps(CURRENT))
            entries = {}
            for group in sorted(release_tools.FULL):
                name = group + "/sample.txt"
                path = root / "jp/Integrated-data" / name
                path.parent.mkdir(parents=True)
                path.write_bytes(("Synthetic " + group).encode())
                entries[name] = identity(path)
            inventory = {"header": CURRENT, "files": entries}
            (meta / "integrated.json").write_text(json.dumps(inventory))
            base = dict(CURRENT, versionCode=1601000, versionName="16.1.0", buildId="previous")
            base_release = root / "base-release.json"
            base_inventory = root / "base-inventory.json"
            base_release.write_text(json.dumps({"tag": "integrated-jp-1601000-14-1", "revision": "c" * 40, "header": base}))
            base_inventory.write_text(json.dumps({"header": base, "files": entries}))
            def package(out):
                subprocess.run([sys.executable, str(SCRIPTS / "package-integrated.py"), str(root),
                                str(out), REV, REPO, TAG, "--base", str(base_release), str(base_inventory)],
                               check=True, capture_output=True)
            output = root / "published"
            rebuild = root / "rebuild"
            package(output)
            package(rebuild)
            published = release()
            manifest = output / "manifest.json"
            for path in sorted(output.iterdir()):
                ident = identity(path)
                published["assets"].append({"name": path.name, "state": "uploaded",
                                             "size": ident["size"], "digest": "sha256:" + ident["sha256"]})
                if path.suffix == ".zip":
                    with zipfile.ZipFile(path) as archive:
                        names = archive.namelist()
                        self.assertEqual(len(names), len(set(names)))
            self.assertEqual(len(published["assets"]), 21)
            release_tools.verify_release(CURRENT, manifest, published, REPO, rebuild)
            with self.assertRaisesRegex(ValueError, "Same-version publication differs"):
                release_tools.verify_release(dict(CURRENT, buildId="changed"), manifest, published, REPO)
            published["assets"].append(published["assets"][0])
            with self.assertRaisesRegex(ValueError, "Duplicate release asset"):
                release_tools.verify_release(CURRENT, manifest, published, REPO)
            published["assets"].pop()
            (rebuild / "Data.zip").write_bytes(b"Different")
            with self.assertRaisesRegex(ValueError, "Rebuilt asset differs"):
                release_tools.verify_release(CURRENT, manifest, published, REPO, rebuild)
            (rebuild / "extra.zip").write_bytes(b"Extra")
            with self.assertRaisesRegex(ValueError, "Rebuilt archive inventory differs"):
                release_tools.verify_release(CURRENT, manifest, published, REPO, rebuild)


if __name__ == "__main__":
    unittest.main()
