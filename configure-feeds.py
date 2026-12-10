"""Keep the SDK's pinned base feed while pinning additional release feeds."""
import json
from pathlib import Path
import sys


def configure(sdk, plan):
    path = Path(sdk) / "feeds.conf.default"
    original = path.read_text()
    base = [line for line in original.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
            and "base" in line.split()[:-1]]
    if len(base) != 1 or "^" not in base[0].split()[-1]:
        raise RuntimeError("Expected exactly one commit-pinned SDK base feed")
    extras = json.loads(Path(plan).read_text())["feeds"]
    if any("base" in line.split()[:-1] for line in extras.splitlines()
           if line.strip() and not line.lstrip().startswith("#")):
        raise RuntimeError("Additional release feeds must not replace SDK base")
    path.with_name("feeds.conf.sdk-original").write_text(original)
    path.write_text(base[0] + "\n" + extras.rstrip() + "\n")
    print("Preserved SDK base feed:", base[0])


if __name__ == "__main__":
    configure(*sys.argv[1:])
