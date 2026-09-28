#!/usr/bin/env bash
# 把 .env 中 Prod App 的 X API Bearer Token 存進 SSM Parameter Store，
# 部署到 Lambda 的服務會使用這個值（本機的 CLI 預設用 Dev）。
#
# 用法：scripts/put-bearer-token.sh [.env 檔案]（預設為 repository 根目錄的 .env）
# 有 XMD_PROD_X_API_BEARER_TOKEN 時直接存入；沒有時以
# XMD_PROD_X_API_CONSUMER_KEY 與 XMD_PROD_X_API_CONSUMER_SECRET 向 X 換取。
# SSM 參數名稱預設為 /x-media-downloader/x-api-bearer-token，可用環境變數
# BEARER_TOKEN_PARAMETER 覆寫（需與部署參數 BearerTokenParameterName 一致）。
# token 不會顯示在畫面上，也不會出現在指令參數中。
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
env_file="${1:-${root}/.env}"
parameter="${BEARER_TOKEN_PARAMETER:-/x-media-downloader/x-api-bearer-token}"

if [[ ! -f "${env_file}" ]]; then
  echo "找不到 ${env_file}；請先由 .env.example 複製並填入 Prod 的憑證。" >&2
  exit 2
fi

# 讀取 .env 中指定鍵的值（不執行檔案內容），去除前後空白與引號。
env_value() {
  local value
  value="$(sed -n "s/^[[:space:]]*$1[[:space:]]*=//p" "${env_file}" | tail -n 1)"
  value="${value%$'\r'}"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  value="${value#\"}"
  value="${value%\"}"
  value="${value#\'}"
  value="${value%\'}"
  printf '%s' "${value}"
}

token="$(env_value XMD_PROD_X_API_BEARER_TOKEN)"
if [[ -z "${token}" ]]; then
  key="$(env_value XMD_PROD_X_API_CONSUMER_KEY)"
  secret="$(env_value XMD_PROD_X_API_CONSUMER_SECRET)"
  if [[ -z "${key}" || -z "${secret}" ]]; then
    echo "請在 ${env_file} 填入 XMD_PROD_X_API_BEARER_TOKEN，" >&2
    echo "或 XMD_PROD_X_API_CONSUMER_KEY 與 XMD_PROD_X_API_CONSUMER_SECRET。" >&2
    exit 2
  fi
  echo "以 Prod 的 Consumer Key 與 Secret 向 X 換取 Bearer Token…"
  # 以 --config 從標準輸入傳入帳密，避免出現在指令參數中。
  if ! response="$(curl --silent --show-error --fail-with-body \
    --config - \
    --data 'grant_type=client_credentials' \
    https://api.x.com/oauth2/token <<<"user = \"${key}:${secret}\"")"; then
    echo "X 拒絕了 Prod 的 Consumer Key 與 Secret，請確認 ${env_file} 中的值。" >&2
    exit 1
  fi
  token="$(printf '%s' "${response}" |
    sed -n 's/.*"access_token"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
  if [[ -z "${token}" ]]; then
    echo "X 回傳的內容中沒有 Bearer Token。" >&2
    exit 1
  fi
fi

# 以檔案傳入 token，避免出現在指令參數中；結束時刪除。
value_file="$(mktemp)"
trap 'rm -f "${value_file}"' EXIT
chmod 600 "${value_file}"
printf '%s' "${token}" >"${value_file}"

version="$(aws ssm put-parameter \
  --name "${parameter}" \
  --type SecureString \
  --overwrite \
  --value "file://${value_file}" \
  --query Version \
  --output text)"
echo "已更新 SSM 參數 ${parameter}（第 ${version} 版）；下一個下載工作就會使用。"
