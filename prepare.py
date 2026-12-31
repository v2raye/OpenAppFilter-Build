"""Replace existing OAF recipes in an isolated SDK without changing its kernel ABI."""
from pathlib import Path
import re
import shutil
from build_inputs import apply_patches


def prepare(sdk, source, saved):
    sdk, source, saved = map(Path, (sdk, source, saved))
    package = sdk / "package"
    saved.mkdir(parents=True, exist_ok=True)
    aliases = {"appfilter", "oaf", "OpenAppFilter", "open-app-filter", "luci-app-appfilter", "luci-app-oaf"}
    # rglob does not descend into directory symlinks; remove competing feed links first.
    for path in list(package.rglob("*")):
        if path.is_symlink() and path.name in aliases:
            path.unlink()
            print("Removed competing feed link:", path.relative_to(sdk))
    pattern = re.compile(r"^\s*(?:PKG_NAME\s*:?=\s*(?:appfilter|oaf|open-app-filter|luci-app-appfilter|luci-app-oaf)\s*$|define\s+(?:KernelPackage/oaf|Package/appfilter)\s*$)", re.M)
    for makefile in list(package.rglob("Makefile")):
        if pattern.search(makefile.read_text(errors="replace")):
            folder = makefile.parent
            destination = saved / "_".join(folder.relative_to(package).parts)
            if destination.exists():
                raise RuntimeError(f"Backup destination already exists: {destination}")
            shutil.move(str(folder), destination)
            print("Saved competing recipe:", folder.relative_to(sdk))
    # SDK records original precompiled package symbols here. Keeping the old OAF
    # stub while adding its source creates a Kconfig self-dependency. Remove only
    # those package declarations, never kernel configuration or vermagic data.
    config = sdk / "Config-build.in"
    original = config.read_text()
    shutil.copy2(config, saved / "Config-build.in.original")
    symbols = r"PACKAGE_(?:kmod-oaf|appfilter|luci-app-appfilter|luci-app-oaf|luci-i18n-(?:appfilter|oaf)-zh-cn)"
    stub = re.compile(rf"(?ms)^[ \t]*(?:config|menuconfig) ({symbols})\s*\n.*?(?=^[ \t]*(?:config|menuconfig|menu|endmenu|choice|endchoice|if|endif|comment|source)\b|\Z)")
    updated, count = stub.subn("", original)
    config.write_text(updated)
    print("Removed old OAF package declarations:", count)
    for source_name, package_name in (("oaf", "oaf"), ("open-app-filter", "appfilter"), ("luci-app-oaf", "luci-app-oaf")):
        target = package / package_name
        if target.exists():
            raise RuntimeError(f"Package target still exists: {target}")
        shutil.copytree(source / source_name, target)
    apply_patches(package)
    print("Applied local client traffic accounting patches")


if __name__ == "__main__":
    import sys
    prepare(*sys.argv[1:])
