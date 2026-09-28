#!/usr/bin/env bash
# 部署第二版：以 SAM 建置並部署後端，再把 web/ 上傳到 S3 並清除 CloudFront 快取。
#
# 用法：scripts/deploy.sh [sam deploy 的其他參數，例如 --guided 或 --region]
# 前置作業：先建立存放 X API Bearer Token 的 SSM SecureString 參數（見 README）。
# GitHub Actions 的 CD 以 SAM_CONFIG_ENV=ci 執行（見 samconfig.toml）。
set -euo pipefail

cd "$(dirname "$0")/.."

# 與 samconfig.toml 的 stack_name 一致；可用環境變數 STACK_NAME 覆寫。
stack_name="${STACK_NAME:-x-media-downloader}"
# samconfig.toml 中使用的設定組。
config_env="${SAM_CONFIG_ENV:-default}"

sam build --config-env "${config_env}"
sam deploy --config-env "${config_env}" --stack-name "${stack_name}" "$@"

# 讀取 CloudFormation stack 的輸出值。
stack_output() {
  aws cloudformation describe-stacks \
    --stack-name "${stack_name}" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" \
    --output text
}

web_bucket="$(stack_output WebBucketName)"
distribution_id="$(stack_output DistributionId)"

# 網頁頁首顯示的版本，取自 pyproject.toml（只讀取，不會更新 uv.lock）。
version="$(uv version --short --offline)"

# 產生 Web 登入需要的 Cognito 設定與版本（不含任何祕密，可公開）。
cat >web/config.json <<JSON
{
  "authDomain": "$(stack_output AuthDomain)",
  "clientId": "$(stack_output UserPoolClientId)",
  "version": "${version}"
}
JSON

aws s3 sync web/ "s3://${web_bucket}/" --delete \
  --exclude "config.example.json"
aws cloudfront create-invalidation \
  --distribution-id "${distribution_id}" \
  --paths "/*" \
  --output text >/dev/null

echo "Web 介面：$(stack_output WebUrl)"
echo "第一位管理員：scripts/invite-user.sh <email> 後執行 scripts/add-admin.sh <email>；"
echo "之後可在 Web 介面邀請使用者。"
