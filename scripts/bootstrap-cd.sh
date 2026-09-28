#!/usr/bin/env bash
# 建立 GitHub Actions CD 需要的 AWS 資源（每個 AWS 帳號與區域執行一次）：
# GitHub OIDC provider（帳號已有就沿用）、GitHub Actions 部署角色、
# CloudFormation 執行角色與 SAM 建置產物 bucket（見 deploy/cd-bootstrap.yaml）。
#
# 用法：scripts/bootstrap-cd.sh <區域>，例如 scripts/bootstrap-cd.sh ap-northeast-1
# 需要可以建立 IAM 角色的 AWS 憑證（例如管理員）。完成後依輸出設定 GitHub 變數。
set -euo pipefail

cd "$(dirname "$0")/.."

region="${1:-${AWS_REGION:-}}"
if [[ -z "${region}" ]]; then
  echo "用法：$0 <區域>，例如 $0 ap-northeast-1" >&2
  exit 2
fi

# bootstrap 的 stack 名稱；不要以應用程式 stack 名稱加「-」開頭，
# 以免落在 CloudFormation 執行角色的權限範圍內。
bootstrap_stack="${BOOTSTRAP_STACK_NAME:-xmd-github-cd}"
# 與 samconfig.toml 的 stack_name 一致；可用環境變數 STACK_NAME 覆寫。
app_stack="${STACK_NAME:-x-media-downloader}"
repository="${GITHUB_REPOSITORY:-leoho0722/x-media-downloader}"
environment="${GITHUB_ENVIRONMENT:-production}"
# GitHub OIDC token 的 sub 帶有 owner 與 repository 的數字 ID（見
# deploy/cd-bootstrap.yaml）。預設值是 leoho0722/x-media-downloader 的 ID；
# 以 GITHUB_REPOSITORY 指定其他 repository 時要一併指定。
if [[ -n "${GITHUB_REPOSITORY:-}" ]] &&
  [[ -z "${GITHUB_OWNER_ID:-}" || -z "${GITHUB_REPOSITORY_ID:-}" ]]; then
  echo "指定 GITHUB_REPOSITORY 時，也要指定 GITHUB_OWNER_ID 與 GITHUB_REPOSITORY_ID（見 docs/deploy-github-actions.md 第 6 節）。" >&2
  exit 2
fi
owner_id="${GITHUB_OWNER_ID:-73574800}"
repository_id="${GITHUB_REPOSITORY_ID:-1390037948}"

# 重新執行時沿用第一次的選擇：provider 若是由這個 stack 建立的，改成
# false 會讓 CloudFormation 把它刪除。
create_provider="$(aws cloudformation describe-stacks \
  --region "${region}" \
  --stack-name "${bootstrap_stack}" \
  --query "Stacks[0].Parameters[?ParameterKey=='CreateOidcProvider'].ParameterValue" \
  --output text 2>/dev/null || true)"
if [[ "${create_provider}" != "true" && "${create_provider}" != "false" ]]; then
  # 第一次建立：一個帳號只能有一個 GitHub OIDC provider，已經有時沿用。
  providers="$(aws iam list-open-id-connect-providers \
    --query "length(OpenIDConnectProviderList[?ends_with(Arn, '/token.actions.githubusercontent.com')])" \
    --output text)"
  if [[ "${providers}" == "0" ]]; then
    create_provider=true
  else
    create_provider=false
    echo "沿用帳號中已有的 GitHub OIDC provider。"
  fi
fi

aws cloudformation deploy \
  --region "${region}" \
  --stack-name "${bootstrap_stack}" \
  --template-file deploy/cd-bootstrap.yaml \
  --capabilities CAPABILITY_IAM \
  --no-fail-on-empty-changeset \
  --parameter-overrides \
    "GitHubRepository=${repository}" \
    "GitHubOwnerId=${owner_id}" \
    "GitHubRepositoryId=${repository_id}" \
    "GitHubEnvironment=${environment}" \
    "AppStackName=${app_stack}" \
    "CreateOidcProvider=${create_provider}"

# 讀取 bootstrap stack 的輸出值。
stack_output() {
  aws cloudformation describe-stacks \
    --region "${region}" \
    --stack-name "${bootstrap_stack}" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" \
    --output text
}

cat <<TEXT

完成。請在 GitHub repository 的 Settings → Environments 建立「${environment}」，
並在其中設定以下變數（Variables，不是 Secrets）：

  AWS_REGION                  ${region}
  AWS_DEPLOY_ROLE_ARN         $(stack_output DeployRoleArn)
  AWS_CFN_EXECUTION_ROLE_ARN  $(stack_output CloudFormationExecutionRoleArn)
  SAM_ARTIFACTS_BUCKET        $(stack_output ArtifactsBucketName)

也可以用 GitHub CLI 設定，例如：
  gh variable set AWS_REGION --env ${environment} --body ${region}

需要覆寫 template.yaml 的參數時，另外設定 SAM_PARAMETER_OVERRIDES，
例如「AuthDomainPrefix=my-xmd EmailDailyLimit=40」。

部署角色只接受 sub 為以下值的 OIDC token（CD 無法取得角色時，與 CD 記錄
中「顯示 OIDC token 的 sub」印出的值比對）：

  $(stack_output DeployRoleSubject)
TEXT
