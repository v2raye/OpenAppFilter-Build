"""Publish validated APKs to a durable GitHub Release, via a draft."""
import json
import os
from pathlib import Path
import urllib.parse
from check import API, complete_release, find_release, github, needs_build_for_release, request


def mutate(url, payload, method="POST"):
    return json.loads(request(url, authenticated=True, method=method,
                              data=json.dumps(payload).encode(), content_type="application/json"))


def main():
    plan = json.loads(Path("build-plan.json").read_text())
    repository = os.environ["GITHUB_REPOSITORY"]
    base = f"{API}/repos/{repository}/releases"
    release = find_release(repository, plan["release_tag"])
    if not needs_build_for_release(release):
        print("Already published.")
        return
    files = sorted(path for path in Path("artifacts").iterdir() if path.is_file())
    if not complete_release({"draft": False, "assets": [{"name": path.name} for path in files]}):
        raise RuntimeError("Validated packages missing")
    prerelease = bool(plan.get("prerelease", False))
    if release is None:
        source_kind = plan.get("oaf_source", "release")
        body = (f"ImmortalWrt **{plan['firmware']}** / OpenAppFilter **{plan['oaf_tag']}** / x86_64\n\n"
                f"Kernel dependency: `{plan['kernel_package']}`\n\n"
                "Packages are for this exact firmware and kernel ABI. They are not installed automatically. "
                "Back up and migrate existing OAF settings and feature libraries before upgrading.\n\n"
                f"OAF source: {plan['oaf_commit']} ({source_kind})\nSDK SHA-256: {plan['sdk_sha256']}\n"
                f"Build recipe SHA-256: {plan.get('recipe_sha256', 'legacy')}\n\n"
                "Includes local first-interval and IPv4 TCP REDIRECT accounting fixes; "
                "see the attached source patch and repository documentation for scope and validation.")
        release = mutate(base, {"tag_name": plan["release_tag"], "target_commitish": os.environ["GITHUB_SHA"],
                               "name": f"ImmortalWrt {plan['firmware']} - OAF {plan['oaf_tag']} - x86_64",
                               "body": body, "draft": True, "prerelease": prerelease})
    existing = {asset["name"]: asset for asset in release.get("assets", [])}
    for path in files:
        if asset := existing.get(path.name):
            request(f"{base}/assets/{asset['id']}", authenticated=True, method="DELETE")
        url = release["upload_url"].split("{")[0] + "?" + urllib.parse.urlencode({"name": path.name})
        request(url, authenticated=True, method="POST", data=path.read_bytes(), content_type="application/octet-stream")
    uploaded = github(f"/repos/{repository}/releases/{release['id']}")
    if not complete_release({**uploaded, "draft": False}):
        raise RuntimeError("Required assets missing; release remains a draft")
    published = mutate(f"{base}/{release['id']}", {
        "draft": False,
        "prerelease": prerelease,
        "make_latest": "false" if prerelease else "true",
    }, method="PATCH")
    print("Published: " + published["html_url"])
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write(f"\n## Packages\n\n[Download this build]({published['html_url']})\n")


if __name__ == "__main__":
    main()
