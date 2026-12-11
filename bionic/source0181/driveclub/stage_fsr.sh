#!/usr/bin/env bash
set -euo pipefail

source_tree="$1"
work_dir="$2"
scripts="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
revision=5547c1d27264ef4918f083baee17697dd7a705fe
repository=https://github.com/erickmendes22/driveclub-recomp-Arm64-Aot-.git
sources="$work_dir/driveclub-fsr-$revision"
sdk="$sources/gpu/third_party/fsr-vulkan"

if [[ ! -s "$sdk/CMakeLists.txt" ]]; then
    mkdir -p "$sources"
    git -C "$sources" init -q
    git -C "$sources" remote get-url origin >/dev/null 2>&1 ||
        git -C "$sources" remote add origin "$repository"
    git -C "$sources" sparse-checkout set gpu/third_party/fsr-vulkan
    git -C "$sources" fetch -q --depth=1 --filter=blob:none origin "$revision"
    git -C "$sources" checkout -q --detach FETCH_HEAD
fi
test "$(git -C "$sources" rev-parse HEAD)" = "$revision"
python3 "$scripts/stage_drive_fsr.py" --sdk "$sdk" \
    --vulkan-header "$source_tree/externals/vulkan-headers/include/vulkan/vulkan_core.h" \
    --bridge "$work_dir/driveclub-fsr-dispatch.cpp"
