#!/usr/bin/env bash
# 邀請使用者：在 Cognito User Pool 建立帳號，並寄出含臨時密碼的邀請信。
#
# 用法：scripts/invite-user.sh <email> [<email> ...]
# 使用者以臨時密碼首次登入時需設定新密碼，之後可在 Web 介面設定 passkey。
# 平常建議由管理員在 Web 介面邀請（會在寄信額度用完時自動排到隔天）；
# 這支腳本用來邀請第一位管理員（見 scripts/add-admin.sh）。
set -euo pipefail

if [[ $# -eq 0 ]]; then
  echo "用法：$0 <email> [<email> ...]" >&2
  exit 2
fi

# 與 samconfig.toml 的 stack_name 一致；可用環境變數 STACK_NAME 覆寫。
stack_name="${STACK_NAME:-x-media-downloader}"

user_pool_id="$(aws cloudformation describe-stacks \
  --stack-name "${stack_name}" \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" \
  --output text)"

for email in "$@"; do
  aws cognito-idp admin-create-user \
    --user-pool-id "${user_pool_id}" \
    --username "${email}" \
    --user-attributes Name=email,Value="${email}" Name=email_verified,Value=true \
    --desired-delivery-mediums EMAIL \
    --output text >/dev/null
  echo "已寄出邀請信：${email}"
done
