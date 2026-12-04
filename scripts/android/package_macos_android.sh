#!/usr/bin/env bash
# Build the maintainer's Mac test package with the Android emulator (docs/android-on-upstream-design.md 3.4).
#
# 0. preflight: the package inputs are committed, --out is a directory this wrapper may write (under .build/ inside the
#    repository, never inside another worktree, empty or carrying the wrapper's marker), and --skip-build reuses only an
#    executable this wrapper built from the same client tree (its stamp);
# 1. upstream's scripts/package_macos.sh, unchanged, stages artifacts/MaaNikki.app (and its own zip, left as it is);
#    its build runs with CARGO_TARGET_DIR pinned to the directory upstream stages from, and the wrapper then stamps
#    the executable (with the bundled Python 3.12);
# 2. scripts/android/package_android.py copies that app into --out and adds the synthesised interface (version
#    <upstream>-android.<N>, which upstream's telemetry gate treats as a debug build), resource_android/ and
#    maafw/MaaAgentBinary, drops upstream's telemetry and statistics endpoints, checks the ADB control unit and writes
#    the Chinese notes (README-android-preview.txt);
# 3. every Mach-O file is signed ad hoc again as upstream signs it, the app and the notes are zipped, SHA-256 written;
# 4. the zip is verified against its checksum, the committed resource_android/ and agent/ files (by Git blob id), the
#    interface and the notes, and upstream's tracked files are checked untouched.
#
# Usage: scripts/android/package_macos_android.sh [--out DIR] [--build N] [upstream options: --python DIR, --skip-build]
#   --out    where the Android package goes (default .build/android-package); never upstream's artifacts/
#   --build  the N in <upstream>-android.<N> (default 1)
set -euo pipefail

root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$root"

out=".build/android-package"
build=1
skip_build=""
upstream_args=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) out="$2"; shift 2 ;;
    --build) build="$2"; shift 2 ;;
    --python) upstream_args+=("$1" "$2"); shift 2 ;;
    --skip-build) upstream_args+=("$1"); skip_build="--skip-build"; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

echo "== Preflight"
python3 -I -B scripts/android/package_android.py preflight --out "$out" $skip_build
tracked_before="$(git status --porcelain=v1 --untracked-files=no)"

echo "== Upstream's package (scripts/package_macos.sh, unchanged)"
# Cargo must build where upstream takes the executable from (client/src-tauri/target/release/mxu).
export CARGO_TARGET_DIR="$root/client/src-tauri/target"
bash scripts/package_macos.sh ${upstream_args[@]+"${upstream_args[@]}"}

app="artifacts/MaaNikki.app"
py="$app/Contents/Resources/app/python/bin/python3"  # the bundled CPython 3.12: the helper needs only its stdlib
if [[ -z "$skip_build" ]]; then
  "$py" -I -B scripts/android/package_android.py stamp
fi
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
(cd "$out" && zip -q -X "$zip_name" README-android-preview.txt)
(cd "$out" && shasum -a 256 "$zip_name" > "MaaNikki-v${version}-macos-arm64-SHA256SUMS.txt")

echo "== Verifying"
"$py" -I -B scripts/android/package_android.py verify --out "$out"
tracked_after="$(git status --porcelain=v1 --untracked-files=no)"
[[ "$tracked_before" == "$tracked_after" ]] || { echo "upstream's tracked files changed during packaging" >&2; exit 1; }
du -sh "$out/MaaNikki.app" "$out/$zip_name"
echo "Done: $out/$zip_name"
