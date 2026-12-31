"""Identify and verify local build recipes and apply reviewed OAF patches."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
RECIPE_FILES = ("build_inputs.py", "build.sh", "prepare.py", "configure-feeds.py")


def patch_files(root=ROOT):
    patches = sorted((Path(root) / "patches").glob("*.patch"))
    if not patches:
        raise RuntimeError("Required OAF accounting patches are missing")
    return patches


def recipe_sha256(root=ROOT):
    root = Path(root)
    digest = hashlib.sha256()
    for path in [root / name for name in RECIPE_FILES] + patch_files(root):
        name = path.relative_to(root).as_posix().encode()
        data = path.read_bytes()
        # Length-prefix each field so both filenames and file boundaries matter.
        for field in (name, data):
            digest.update(len(field).to_bytes(8, "big"))
            digest.update(field)
    return digest.hexdigest()


def verify_plan(plan_path, root=ROOT):
    plan = json.loads(Path(plan_path).read_text())
    if plan.get("recipe_sha256") != recipe_sha256(root):
        raise RuntimeError("Build recipe changed after discovery; generate a new build plan")


def apply_patches(package_dir, root=ROOT):
    patches = [str(path.resolve()) for path in patch_files(root)]
    # Check the complete series before changing a recipe. Never ignore a failed
    # hunk or silently publish an unpatched upstream revision.
    subprocess.run(["git", "apply", "--no-index", "--check", *patches],
                   cwd=package_dir, check=True)
    subprocess.run(["git", "apply", "--no-index", *patches],
                   cwd=package_dir, check=True)


if __name__ == "__main__":
    verify_plan(sys.argv[1])
