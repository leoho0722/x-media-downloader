#!/usr/bin/env bash
# 把已經有帳號的使用者加入 admins 群組，讓他可以在 Web 介面邀請使用者。
#
# 用法：scripts/add-admin.sh <email> [<email> ...]
# 第一位管理員：先以 scripts/invite-user.sh 邀請自己並完成首次登入，再執行
# 這支腳本；之後重新登入 Web 介面即可看到「邀請使用者」。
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
  aws cognito-idp admin-add-user-to-group \
    --user-pool-id "${user_pool_id}" \
    --username "${email}" \
    --group-name admins
  echo "已設為管理員：${email}"
done
