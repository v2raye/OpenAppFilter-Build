"""Discover stable upstream releases; skip combinations already published."""
import argparse
import base64
import hashlib
import html
import http.client
import json
import os
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from build_inputs import patch_files, recipe_sha256

DOWNLOADS = "https://downloads.immortalwrt.org/releases/"
API = "https://api.github.com"


def request(url, *, authenticated=False, method="GET", data=None, content_type=None):
    headers = {"User-Agent": "OpenAppFilter-Build", "Accept": "application/vnd.github+json"}
    if authenticated:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in ("api.github.com", "uploads.github.com"):
            raise ValueError("Refusing to send credentials outside GitHub API")
        if token := os.environ.get("GH_TOKEN"):
            headers["Authorization"] = f"Bearer {token}"
    if content_type:
        headers["Content-Type"] = content_type
    # Retry reads only: repeating release creation or uploads can create duplicates.
    retries = 3 if method == "GET" else 0
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    url, data=data, headers=headers, method=method), timeout=90) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if attempt == retries or not (error.code == 429 or 500 <= error.code < 600):
                raise
            error.close()
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException):
            if attempt == retries:
                raise
        time.sleep(2 ** attempt)


def github(path):
    return json.loads(request(API + path, authenticated=True))


def find_release(repository, tag):
    """List releases with authentication so draft releases are visible too."""
    matches = []
    page = 1
    while True:
        releases = github(f"/repos/{repository}/releases?per_page=100&page={page}")
        matches.extend(release for release in releases if release["tag_name"] == tag)
        if len(releases) < 100:
            break
        page += 1
    published = [release for release in matches if not release.get("draft")]
    if published:
        return published[0]
    if len(matches) > 1:
        raise RuntimeError(f"Multiple draft releases for {tag}; remove duplicates before retrying")
    return matches[0] if matches else None


def needs_build_for_release(release):
    if release is None or release.get("draft"):
        return True
    if not complete_release(release):
        raise RuntimeError("Existing published release incomplete; refusing to overwrite it")
    return False


def complete_release(release):
    if release.get("draft"):
        return False
    names = {asset["name"] for asset in release.get("assets", [])}
    required = {"BUILD-INFO.txt", "SHA256SUMS", "build-plan.json", "public-key.pem"}
    required.update(path.name for path in patch_files())
    return required <= names and all(
        any(name.startswith(prefix) and name.endswith(".apk") for name in names)
        for prefix in ("appfilter-", "kmod-oaf-", "luci-app-oaf-", "luci-i18n-oaf-zh-cn-")
    )


def discover_oaf(oaf_source="release"):
    if oaf_source == "release":
        release = github("/repos/destan19/OpenAppFilter/releases/latest")
        if release.get("prerelease") or release.get("draft"):
            raise RuntimeError("OAF latest endpoint returned a non-stable release")
        tag = release["tag_name"]
        if not re.fullmatch(r"v?\d+\.\d+(?:\.\d+)?", tag):
            raise RuntimeError(f"Unsupported OAF version tag: {tag}")
        commit = github("/repos/destan19/OpenAppFilter/commits/" + urllib.parse.quote(tag, safe=""))["sha"]
        if not re.fullmatch(r"[a-f0-9]{40}", commit):
            raise RuntimeError("Invalid source commit")
        return {
            "oaf_source": "release",
            "oaf_tag": tag,
            "oaf_version": tag.removeprefix("v"),
            "oaf_commit": commit,
            "prerelease": False,
        }
    if oaf_source == "master":
        commit = github("/repos/destan19/OpenAppFilter/commits/master")["sha"]
        if not re.fullmatch(r"[a-f0-9]{40}", commit):
            raise RuntimeError("Invalid source commit")
        version_file = github(f"/repos/destan19/OpenAppFilter/contents/open-app-filter/files/oaf_version?ref={commit}")
        if version_file.get("encoding") != "base64":
            raise RuntimeError("Unexpected encoding for OAF version file")
        version = base64.b64decode(version_file["content"]).decode("utf-8").strip()
        if not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", version):
            raise RuntimeError(f"Unsupported OAF version in master: {version}")
        return {
            "oaf_source": "master",
            "oaf_tag": f"v{version}-master-{commit[:7]}",
            "oaf_version": f"{version}-master-{commit[:7]}",
            "oaf_commit": commit,
            "prerelease": True,
        }
    raise RuntimeError(f"Unsupported OAF source: {oaf_source}")


def discover(oaf_source="release"):
    if oaf_source not in ("release", "master"):
        raise RuntimeError(f"Unsupported OAF source: {oaf_source}")
    listing = request(DOWNLOADS).decode()
    versions = set(re.findall(r'href=[\"\'](?:\./)?(\d+\.\d+\.\d+)/[\"\']', listing))
    if not versions:
        raise RuntimeError("No official stable ImmortalWrt release found")
    firmware = max(versions, key=lambda value: tuple(map(int, value.split("."))))
    base = f"{DOWNLOADS}{firmware}/targets/x86/64"
    sums = {}
    for line in request(f"{base}/sha256sums").decode().splitlines():
        if match := re.fullmatch(r"([a-fA-F0-9]{64})\s+\*?(\S+)", line.strip()):
            sums[match[2]] = match[1].lower()
    sdk_names = [name for name in sums if re.fullmatch(
        rf"immortalwrt-sdk-{re.escape(firmware)}-x86-64_.*musl\.Linux-x86_64\.tar\.(?:zst|xz)", name)]
    if len(sdk_names) != 1:
        raise RuntimeError(f"Expected exactly one SDK for {firmware}; got {sdk_names}")
    sdk = sdk_names[0]
    metadata = {}
    for name in ("feeds.buildinfo", "version.buildinfo", f"immortalwrt-{firmware}-x86-64.manifest"):
        data = request(f"{base}/{name}")
        if name not in sums or hashlib.sha256(data).hexdigest() != sums[name]:
            raise RuntimeError(f"Official metadata checksum mismatch: {name}")
        metadata[name] = data.decode()
    manifest = metadata[f"immortalwrt-{firmware}-x86-64.manifest"]
    match = re.search(r"^kernel - (\d+\.\d+\.\d+)~([a-f0-9]{32})-r(\d+)\s*$", manifest, re.M)
    if not match:
        raise RuntimeError("Cannot determine exact kernel ABI from official manifest")
    kernel, abi, revision = match.groups()
    oaf = discover_oaf(oaf_source)
    recipe = recipe_sha256()
    fingerprint = hashlib.sha256(
        f"{firmware}|{oaf['oaf_commit']}|{sums[sdk]}|{recipe}".encode()).hexdigest()[:12]
    return {
        "firmware": firmware, "firmware_revision": metadata["version.buildinfo"].strip(),
        "target": "x86/64", "architecture": "x86_64",
        "kernel": kernel, "kernel_abi": abi, "kernel_package": f"{kernel}~{abi}-r{revision}",
        "sdk_url": f"{base}/{sdk}", "sdk_name": sdk, "sdk_sha256": sums[sdk],
        "feeds": metadata["feeds.buildinfo"],
        "oaf_source": oaf["oaf_source"], "oaf_tag": oaf["oaf_tag"], "oaf_commit": oaf["oaf_commit"],
        "prerelease": oaf["prerelease"],
        "recipe_sha256": recipe,
        "release_tag": f"immortalwrt-{firmware}-oaf-{oaf['oaf_version']}-x86_64-{fingerprint}",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--source", choices=("release", "master"),
                        default=os.environ.get("OAF_SOURCE") or "release")
    args = parser.parse_args()
    plan = discover(args.source)
    needs_build = True
    if not args.plan_only:
        repository = os.environ["GITHUB_REPOSITORY"]
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
            raise RuntimeError("Invalid repository")
        release = find_release(repository, plan["release_tag"])
        needs_build = needs_build_for_release(release)
    Path("build-plan.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as file:
            file.write(f"needs_build={str(needs_build).lower()}\n")
    status = "New combination: build required" if needs_build else "Already published: no build needed"
    print(f"ImmortalWrt {plan['firmware']} / OAF {plan['oaf_tag']} ({plan['oaf_source']}) / kernel {plan['kernel']}")
    print(status)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write(f"## Release check\n\n{html.escape(status)}\n\n")
            file.write(
                f"- ImmortalWrt: {plan['firmware']}\n"
                f"- OAF: {plan['oaf_tag']} ({plan['oaf_source']})\n"
                f"- Kernel: `{plan['kernel_package']}`\n"
            )


if __name__ == "__main__":
    main()
