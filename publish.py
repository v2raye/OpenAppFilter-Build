"""Publish validated APKs to a durable GitHub Release, via a draft."""
import json
import os
from pathlib import Path
import urllib.error
import urllib.parse
from check import API, complete_release, github, request


def mutate(url, payload, method="POST"):
    return json.loads(request(url, authenticated=True, method=method,
                              data=json.dumps(payload).encode(), content_type="application/json"))


def main():
    plan = json.loads(Path("build-plan.json").read_text())
    repository = os.environ["GITHUB_REPOSITORY"]
    base = f"{API}/repos/{repository}/releases"
    try:
        release = github(f"/repos/{repository}/releases/tags/{plan['release_tag']}")
        if complete_release(release):
            print("Already published.")
            return
        if not release.get("draft"):
            raise RuntimeError("Existing published release incomplete; refusing to overwrite it")
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        body = (f"ImmortalWrt **{plan['firmware']}** / OpenAppFilter **{plan['oaf_tag']}** / x86_64\n\n"
                f"Kernel dependency: `{plan['kernel_package']}`\n\n"
                "Packages are for this exact firmware and kernel ABI. They are not installed automatically. "
                "Back up and migrate existing OAF settings and feature libraries before upgrading.\n\n"
                f"OAF source: {plan['oaf_commit']}\nSDK SHA-256: {plan['sdk_sha256']}")
        release = mutate(base, {"tag_name": plan["release_tag"], "target_commitish": os.environ["GITHUB_SHA"],
                               "name": f"ImmortalWrt {plan['firmware']} - OAF {plan['oaf_tag']} - x86_64",
                               "body": body, "draft": True, "prerelease": False})
    files = sorted(path for path in Path("artifacts").iterdir() if path.is_file())
    if not files or not any(path.name.startswith("kmod-oaf-") for path in files):
        raise RuntimeError("Validated packages missing")
    existing = {asset["name"]: asset for asset in release.get("assets", [])}
    for path in files:
        if asset := existing.get(path.name):
            request(f"{base}/assets/{asset['id']}", authenticated=True, method="DELETE")
        url = release["upload_url"].split("{")[0] + "?" + urllib.parse.urlencode({"name": path.name})
        request(url, authenticated=True, method="POST", data=path.read_bytes(), content_type="application/octet-stream")
    uploaded = github(f"/repos/{repository}/releases/{release['id']}")
    if not complete_release({**uploaded, "draft": False}):
        raise RuntimeError("Required assets missing; release remains a draft")
    published = mutate(f"{base}/{release['id']}", {"draft": False, "make_latest": "true"}, method="PATCH")
    print("Published: " + published["html_url"])
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write(f"\n## Packages\n\n[Download this build]({published['html_url']})\n")


if __name__ == "__main__":
    main()
