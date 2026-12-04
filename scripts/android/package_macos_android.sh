#!/usr/bin/env bash
# Build the maintainer's Mac test package with the Android emulator (docs/android-on-upstream-design.md 3.4).
#
# 1. upstream's scripts/package_macos.sh, unchanged, stages artifacts/MaaNikki.app (and its own zip, left as it is);
# 2. scripts/android/package_android.py copies that app into --out and adds the synthesised interface (version
#    <upstream>-android.<N>, which upstream's telemetry gate treats as a debug build), resource_android/ and
#    maafw/MaaAgentBinary, and checks the ADB control unit;
# 3. every Mach-O file is signed ad hoc again as upstream signs it, the app is zipped and its SHA-256 written;
# 4. the zip is verified against its checksum and contents, and upstream's tracked files are checked untouched.
#
# Usage: scripts/android/package_macos_android.sh [--out DIR] [--build N] [upstream options: --python DIR, --skip-build]
#   --out    where the Android package goes (default .build/android-package); never upstream's artifacts/
#   --build  the N in <upstream>-android.<N> (default 1)
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"

out=".build/android-package"
build=1
upstream_args=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) out="$2"; shift 2 ;;
    --build) build="$2"; shift 2 ;;
    --python) upstream_args+=("$1" "$2"); shift 2 ;;
    --skip-build) upstream_args+=("$1"); shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

tracked_before="$(git status --porcelain=v1 --untracked-files=no)"

echo "== Upstream's package (scripts/package_macos.sh, unchanged)"
bash scripts/package_macos.sh ${upstream_args[@]+"${upstream_args[@]}"}

app="artifacts/MaaNikki.app"
py="$app/Contents/Resources/app/python/bin/python3"  # the bundled CPython 3.12: the helper needs only its stdlib
echo "== Android additions into $out"
"$py" -I -B scripts/android/package_android.py assemble --app "$app" --out "$out" --build "$build"
version="$("$py" -I -B -c 'import json, sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["version"])' \
  "$out/MaaNikki.app/Contents/Resources/app/interface.json")"
bin_dir="$out/MaaNikki.app/Contents/Resources/app"

echo "== Signing ad hoc again and zipping ($version)"
while IFS= read -r -d '' f; do
  if file -b "$f" | grep -q 'Mach-O'; then
    codesign --force --sign - "$f" 2>/dev/null || { echo "codesign failed: $f" >&2; exit 1; }
  fi
done < <(find "$bin_dir" -type f -print0)
codesign --force --sign - --identifier org.maanikki.desktop "$bin_dir/MaaNikki"
codesign --verify "$bin_dir/MaaNikki"
zip_name="MaaNikki-v${version}-macos-arm64.zip"
rm -f "$out/$zip_name" "$out/MaaNikki-v${version}-macos-arm64-SHA256SUMS.txt"
ditto -c -k --keepParent "$out/MaaNikki.app" "$out/$zip_name"
(cd "$out" && shasum -a 256 "$zip_name" > "MaaNikki-v${version}-macos-arm64-SHA256SUMS.txt")

echo "== Verifying"
"$py" -I -B scripts/android/package_android.py verify --out "$out"
tracked_after="$(git status --porcelain=v1 --untracked-files=no)"
[[ "$tracked_before" == "$tracked_after" ]] || { echo "upstream's tracked files changed during packaging" >&2; exit 1; }
du -sh "$out/MaaNikki.app" "$out/$zip_name"
echo "Done: $out/$zip_name"
