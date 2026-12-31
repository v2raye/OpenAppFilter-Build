#!/usr/bin/env bash
set -Eeuo pipefail
export LC_ALL=C TZ=UTC
ROOT_DIR="$(pwd)"
BUILD_ROOT="${RUNNER_TEMP:-$ROOT_DIR/.build}/oaf-latest"
mkdir -p "$BUILD_ROOT" "$ROOT_DIR/diagnostics"
exec > >(tee "$ROOT_DIR/diagnostics/build.log") 2>&1
trap 'echo "Build failed at line $LINENO. No completed release will be published."' ERR
PLAN="$ROOT_DIR/build-plan.json"
python3 "$ROOT_DIR/build_inputs.py" "$PLAN"
read_plan() { python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$PLAN" "$1"; }
SDK_FILE="$(read_plan sdk_name)"
SDK_URL="$(read_plan sdk_url)"
SDK_SHA256="$(read_plan sdk_sha256)"
SOURCE_COMMIT="$(read_plan oaf_commit)"
EXPECTED_KERNEL="$(read_plan kernel)"
EXPECTED_KERNEL_PACKAGE="$(read_plan kernel_package)"
cd "$BUILD_ROOT"
curl --fail --location --retry 3 --connect-timeout 30 "$SDK_URL" -o "$SDK_FILE"
printf '%s  %s\n' "$SDK_SHA256" "$SDK_FILE" | sha256sum --check -
mkdir -p sdk
tar -xf "$SDK_FILE" --strip-components=1 -C sdk
git init source
git -C source remote add origin https://github.com/destan19/OpenAppFilter.git
git -C source fetch --depth 1 origin "$SOURCE_COMMIT"
git -C source checkout --detach FETCH_HEAD
test "$(git -C source rev-parse HEAD)" = "$SOURCE_COMMIT"
cd sdk
python3 "$ROOT_DIR/configure-feeds.py" "$PWD" "$PLAN"
./scripts/feeds update base packages luci
./scripts/feeds install libuci-lua libsqlite3 libcurl luci-compat luci-lib-jsonc
python3 "$ROOT_DIR/prepare.py" "$PWD" "$BUILD_ROOT/source" "$BUILD_ROOT/excluded-sdk-recipes"
sh "$ROOT_DIR/tests/accounting/run-tests.sh" "$PWD/package/oaf/src"
cat >> .config <<'CONFIG'
CONFIG_PACKAGE_kmod-oaf=m
CONFIG_PACKAGE_appfilter=m
CONFIG_PACKAGE_luci-app-oaf=m
CONFIG_LUCI_LANG_zh_Hans=y
CONFIG_PACKAGE_luci-i18n-oaf-zh-cn=m
CONFIG
make defconfig
cp .config "$ROOT_DIR/diagnostics/sdk.config"
make -j2 package/oaf/download package/appfilter/download package/luci-app-oaf/download V=s
make -j2 package/oaf/compile V=s
make -j2 package/appfilter/compile V=s
make -j2 package/luci-app-oaf/compile V=s
APK_TOOL="$PWD/staging_dir/host/bin/apk"
test -x "$APK_TOOL"
mapfile -t KMOD_APKS < <(find bin -type f -name 'kmod-oaf*.apk')
test "${#KMOD_APKS[@]}" -eq 1
"$APK_TOOL" adbdump "${KMOD_APKS[0]}" > "$ROOT_DIR/diagnostics/kmod-oaf.metadata.txt"
grep -F "$EXPECTED_KERNEL_PACKAGE" "$ROOT_DIR/diagnostics/kmod-oaf.metadata.txt"
grep -F 'x86_64' "$ROOT_DIR/diagnostics/kmod-oaf.metadata.txt"
mapfile -t MODULES < <(find build_dir -type f -name oaf.ko)
test "${#MODULES[@]}" -ge 1
modinfo -F vermagic "${MODULES[0]}" | tee "$ROOT_DIR/diagnostics/module-vermagic.txt"
grep -Eq "^${EXPECTED_KERNEL//./\\.} " "$ROOT_DIR/diagnostics/module-vermagic.txt"
mkdir -p "$ROOT_DIR/artifacts"
find bin -type f \( -name 'kmod-oaf*.apk' -o -name 'appfilter-*.apk' -o -name 'luci-app-oaf*.apk' -o -name 'luci-i18n-oaf-zh-cn*.apk' \) -exec cp {} "$ROOT_DIR/artifacts/" \;
for prefix in appfilter kmod-oaf luci-app-oaf luci-i18n-oaf-zh-cn; do
    mapfile -t PACKAGES < <(find "$ROOT_DIR/artifacts" -type f -name "$prefix-*.apk")
    test "${#PACKAGES[@]}" -eq 1
done
cp "$PLAN" "$ROOT_DIR/artifacts/build-plan.json"
cp "$ROOT_DIR/patches/"*.patch "$ROOT_DIR/artifacts/"
# Individual package compile targets do not guarantee APK signing keys exist.
# Keep the private key in the SDK; publish only the corresponding PEM public key.
OPENSSL="$PWD/staging_dir/host/bin/openssl"
if [[ ! -s private-key.pem ]]; then
    "$OPENSSL" ecparam -name prime256v1 -genkey -noout -out private-key.pem
fi
"$OPENSSL" ec -in private-key.pem -pubout -out public-key.pem
"$OPENSSL" pkey -pubin -in public-key.pem -noout
cp public-key.pem "$ROOT_DIR/artifacts/"
KEYS_DIR="$(mktemp -d "$BUILD_ROOT/apk-keys.XXXXXX")"
cp public-key.pem "$KEYS_DIR/"
for package in "$ROOT_DIR/artifacts/"*.apk; do
    "$APK_TOOL" adbsign --allow-untrusted --reset-signatures --sign-key "$PWD/private-key.pem" "$package"
    "$APK_TOOL" verify --keys-dir "$KEYS_DIR" "$package"
done
rm -rf "$KEYS_DIR"
cp "$ROOT_DIR/diagnostics/kmod-oaf.metadata.txt" "$ROOT_DIR/diagnostics/module-vermagic.txt" "$ROOT_DIR/artifacts/"
python3 - "$PLAN" "$ROOT_DIR/artifacts/BUILD-INFO.txt" <<'PY'
import json,sys
p=json.load(open(sys.argv[1]))
with open(sys.argv[2],"w") as f:
    for key,value in p.items():
        if key != "feeds": f.write(f"{key}: {value}\n")
    f.write("Built only for this firmware and exact kernel ABI. No automatic router installation.\n")
    f.write("Back up settings and feature libraries; migrate 6.x settings before installing 7.x.\n")
PY
cd "$ROOT_DIR/artifacts"
sha256sum -- *.apk public-key.pem *.patch > SHA256SUMS
echo 'Build and ABI checks passed.'
