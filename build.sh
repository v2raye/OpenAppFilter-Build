#!/usr/bin/env bash
set -Eeuo pipefail
export LC_ALL=C TZ=UTC
ROOT_DIR="$(pwd)"
BUILD_ROOT="${RUNNER_TEMP:-$ROOT_DIR/.build}/oaf-immortalwrt-25.12.2"
BASE_URL='https://downloads.immortalwrt.org/releases/25.12.2/targets/x86/64'
SDK_FILE='immortalwrt-sdk-25.12.2-x86-64_gcc-14.3.0_musl.Linux-x86_64.tar.zst'
SDK_SHA256='4d4631f134c2f27215a91aa7ef5bf9a01ea96c2450d3b8a5c38048c32462ac60'
SOURCE_COMMIT='0814b87f57181ef238b9a21604c999e98de73cf2'
EXPECTED_KERNEL='6.12.103'
EXPECTED_ABI='0413601b1c3f0490e17f340fe09229ea'
EXPECTED_KERNEL_PACKAGE="${EXPECTED_KERNEL}~${EXPECTED_ABI}-r1"
mkdir -p "$BUILD_ROOT" "$ROOT_DIR/diagnostics"
exec > >(tee "$ROOT_DIR/diagnostics/build.log") 2>&1
trap 'echo "Build failed at line $LINENO. No installable artifact is published."' ERR
cd "$BUILD_ROOT"

curl --fail --location --retry 3 --connect-timeout 30 "$BASE_URL/$SDK_FILE" -o "$SDK_FILE"
printf '%s  %s\n' "$SDK_SHA256" "$SDK_FILE" | sha256sum --check -
mkdir -p sdk
tar --zstd -xf "$SDK_FILE" --strip-components=1 -C sdk
git clone --depth 1 --branch v7.0.2 https://github.com/destan19/OpenAppFilter.git source
test "$(git -C source rev-parse HEAD)" = "$SOURCE_COMMIT"
cd sdk

# Use exactly the feeds used to produce the installed firmware.
cat > feeds.conf.default <<'FEEDS'
src-git packages https://github.com/immortalwrt/packages.git^84bd86384928955b568988ca0e09e2c78c75173d
src-git luci https://github.com/immortalwrt/luci.git^d6167ea0645cbd1327708d85f94824f42d0eb872
src-git routing https://github.com/openwrt/routing.git^e49d76035aafb85ddc993b59271d8c7ba56b5362
src-git telephony https://github.com/openwrt/telephony.git^2618106d5846a4a542fdf5809f0d3ed228ce439b
FEEDS
./scripts/feeds update -a
./scripts/feeds install -a

# Remove only feed symlinks for competing OAF recipes in this isolated SDK.
find package/feeds -type l \( -name appfilter -o -name oaf -o -name luci-app-oaf -o -name luci-app-appfilter \) -delete
mkdir -p package/local-oaf
cp -a "$BUILD_ROOT/source/oaf" "$BUILD_ROOT/source/open-app-filter" "$BUILD_ROOT/source/luci-app-oaf" package/local-oaf/
cat >> .config <<'CONFIG'
CONFIG_PACKAGE_kmod-oaf=m
CONFIG_PACKAGE_appfilter=m
CONFIG_PACKAGE_luci-app-oaf=m
CONFIG_LUCI_LANG_zh_Hans=y
CONFIG_PACKAGE_luci-i18n-oaf-zh-cn=m
CONFIG
make defconfig
cp .config "$ROOT_DIR/diagnostics/sdk.config"
make -j2 package/local-oaf/oaf/download package/local-oaf/open-app-filter/download package/local-oaf/luci-app-oaf/download V=s
make -j2 package/local-oaf/oaf/compile V=s
make -j2 package/local-oaf/open-app-filter/compile V=s
make -j2 package/local-oaf/luci-app-oaf/compile V=s

# Fail closed: package architecture, module release and kernel ABI must match.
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
test "$(find "$ROOT_DIR/artifacts" -name '*.apk' | wc -l)" -ge 3
cp "$ROOT_DIR/diagnostics/kmod-oaf.metadata.txt" "$ROOT_DIR/diagnostics/module-vermagic.txt" "$ROOT_DIR/artifacts/"
cat > "$ROOT_DIR/artifacts/BUILD-INFO.txt" <<INFO
OpenAppFilter: 7.0.2
Source commit: $SOURCE_COMMIT
ImmortalWrt: 25.12.2 r38135-0c4cd0f9920a
Target: x86/64 (x86_64, musl, GCC 14.3.0)
Kernel dependency: $EXPECTED_KERNEL_PACKAGE
SDK SHA-256: $SDK_SHA256
No router credentials or configuration were uploaded.
This workflow compiles packages only; it never installs or flashes a router.
Before installing: back up existing appfilter configuration and feature library.
Version 7 uses a new configuration/library layout; migrate settings separately.
INFO
cd "$ROOT_DIR/artifacts"
sha256sum -- *.apk > SHA256SUMS
echo 'Build and ABI checks passed.'
