#!/usr/bin/env bash
# 從 LeoKit repo 的指定版本建置 Web 套件，並更新 web/vendor/leokit/。
#
# 用法：scripts/update-leokit.sh [tag]（預設為目前 VERSION 檔記錄的版本）
# 需求：git、Node.js 與 npm。
#
# LeoKit 的 npm 套件發佈在需要認證的 GitHub Packages，因此改從公開 repo
# 的 tag 自行建置，再把產物放進 repo，部署時不需要任何 token。
set -euo pipefail

cd "$(dirname "$0")/.."

dest="web/vendor/leokit"
tag="${1:-$(cat "${dest}/VERSION")}"
workdir="$(mktemp -d)"
trap 'rm -rf "${workdir}"' EXIT

git clone --quiet --depth 1 --branch "${tag}" \
  https://github.com/leoho0722/LeoKit.git "${workdir}/leokit"
(
  cd "${workdir}/leokit/web"
  npm ci --no-audit --no-fund
  npm run build
  npm test
)

mkdir -p "${dest}"
cp "${workdir}/leokit/web/dist/tokens.css" \
  "${workdir}/leokit/web/dist/leokit.css" \
  "${workdir}/leokit/web/dist/leokit.iife.js" \
  "${dest}/"
cp "${workdir}/leokit/LICENSE" "${dest}/LICENSE"
echo "${tag}" >"${dest}/VERSION"

echo "已更新 LeoKit 至 ${tag}"
