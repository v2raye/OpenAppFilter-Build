import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import build_inputs
import check

ROOT = Path(__file__).resolve().parents[1]


class BuildInputTests(unittest.TestCase):
    def test_recipe_and_patch_changes_invalidate_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "patches").mkdir()
            for name in build_inputs.RECIPE_FILES:
                (root / name).write_text("original")
            source_patch = root / "patches/fix.patch"
            source_patch.write_text("patch")
            before = build_inputs.recipe_sha256(root)
            plan = root / "plan.json"
            plan.write_text(json.dumps({"recipe_sha256": before}))
            build_inputs.verify_plan(plan, root)
            for path in [root / name for name in build_inputs.RECIPE_FILES] + [source_patch]:
                with self.subTest(path=path.name):
                    original = path.read_bytes()
                    path.write_bytes(original + b"change")
                    self.assertNotEqual(before, build_inputs.recipe_sha256(root))
                    with self.assertRaisesRegex(RuntimeError, "recipe changed"):
                        build_inputs.verify_plan(plan, root)
                    path.write_bytes(original)
            source_patch.unlink()
            with self.assertRaisesRegex(RuntimeError, "patches are missing"):
                build_inputs.recipe_sha256(root)

    def test_failed_patch_does_not_modify_source(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory)
            source = package / "oaf/src/fwx_client.c"
            source.parent.mkdir(parents=True)
            source.write_text("incompatible upstream source\n")
            result = subprocess.run(
                ["git", "apply", "--no-index", "--check",
                 *map(str, build_inputs.patch_files())], cwd=package,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(source.read_text(), "incompatible upstream source\n")
            self.assertFalse((source.parent / "fwx_accounting_logic.h").exists())

    def test_recipe_changes_release_tag_without_upstream_changes(self):
        firmware = "25.12.2"
        sdk = "immortalwrt-sdk-25.12.2-x86-64_gcc-14_musl.Linux-x86_64.tar.zst"
        metadata = {
            "feeds.buildinfo": b"src-git packages https://example.com^abc\n",
            "version.buildinfo": b"r123\n",
            f"immortalwrt-{firmware}-x86-64.manifest":
                b"kernel - 6.12.103~0413601b1c3f0490e17f340fe09229ea-r1\n",
        }
        sums = f"{'a' * 64}  {sdk}\n" + "".join(
            f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in metadata.items())

        def request(url):
            if url == check.DOWNLOADS:
                return b'<a href="25.12.2/">25.12.2</a>'
            if url.endswith("/sha256sums"):
                return sums.encode()
            return metadata[url.rsplit("/", 1)[-1]]

        oaf = dict(oaf_source="master", oaf_tag="v7.0.3-master-282ea05",
                   oaf_version="7.0.3-master-282ea05", oaf_commit="2" * 40,
                   prerelease=True)
        with patch.object(check, "request", side_effect=request), \
                patch.object(check, "discover_oaf", return_value=oaf), \
                patch.object(check, "recipe_sha256", side_effect=["a" * 64, "b" * 64]):
            before = check.discover("master")
            after = check.discover("master")
        self.assertEqual(before["oaf_commit"], after["oaf_commit"])
        self.assertEqual(before["sdk_sha256"], after["sdk_sha256"])
        self.assertNotEqual(before["release_tag"], after["release_tag"])
        self.assertEqual(after["recipe_sha256"], "b" * 64)

    def test_production_accounting_helper(self):
        with tempfile.TemporaryDirectory() as directory:
            # Materialize only the new helper, directly from the shipped patch.
            subprocess.run(["git", "apply", "--no-index",
                            "--include=oaf/src/fwx_accounting_logic.h",
                            *map(str, build_inputs.patch_files())],
                           cwd=directory, check=True)
            subprocess.run(["sh", str(ROOT / "tests/accounting/run-tests.sh"),
                            str(Path(directory) / "oaf/src")], check=True)
            # The new hook is present in full in this additive patch. Compile
            # those production lines, rather than a Python reimplementation.
            additions = "\n".join(line[1:] for line in build_inputs.patch_files()[0].read_text().splitlines()
                                  if line.startswith(("+", " ")) and not line.startswith("+++"))
            start = additions.index("static unsigned int af_client_redir_hook(")
            end = additions.index("\n}\n#endif", start) + 2
            Path(directory, "redir_hook.inc").write_text(additions[start:end] + "\n")
            subprocess.run(["cc", "-std=c99", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-parameter", "-pedantic", "-fsanitize=undefined",
                            "-fno-sanitize-recover=all", "-I", directory,
                            "-I", str(Path(directory) / "oaf/src"),
                            str(ROOT / "tests/accounting/test_redir_hook.c"),
                            "-o", str(Path(directory) / "test_hook")], check=True)
            subprocess.run([str(Path(directory) / "test_hook")], check=True)



if __name__ == "__main__":
    unittest.main()
