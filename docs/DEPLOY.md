# 部署指南

這份文件一步一步說明如何把 X 媒體下載器的第二版（AWS Lambda + Web 介面）部署到自己的 AWS 帳號，從準備工具、設定 GitHub Actions 自動部署，到邀請第一位管理員、日常維運、疑難排解與移除。

第一版 CLI 不需要部署，使用方式見 [README](../README.md#第一版cli)。

## 目錄

1. [部署內容與流程總覽](#1-部署內容與流程總覽)
2. [事前準備](#2-事前準備)
3. [把 X API Bearer Token 存進 SSM](#3-把-x-api-bearer-token-存進-ssm)
4. [方式 A：GitHub Actions 自動部署（建議）](#4-方式-agithub-actions-自動部署建議)
5. [方式 B：從本機手動部署](#5-方式-b從本機手動部署)
6. [設定第一位管理員](#6-設定第一位管理員)
7. [確認服務正常](#7-確認服務正常)
8. [日常維運](#8-日常維運)
9. [疑難排解](#9-疑難排解)
10. [移除所有資源](#10-移除所有資源)
11. [附錄](#11-附錄)

---

## 1. 部署內容與流程總覽

部署後，AWS 帳號中會有一個名為 `x-media-downloader` 的 CloudFormation stack（由 `template.yaml` 定義），包含：

| 元件 | 用途 |
| --- | --- |
| CloudFront + S3（網頁 bucket） | 提供 Web 介面；`/api/*` 轉送到 API Gateway |
| Cognito User Pool（Essentials 方案） | 邀請制登入（密碼或 passkey）、`admins` 群組 |
| API Gateway + API Lambda | 下載工作、配額、管理後台的 API |
| Worker Lambda | 呼叫 X API 產生媒體清單；使用者按下下載時下載並打包 zip |
| 自訂訊息 Lambda、排程寄送 Lambda | 附登入網址的邀請信、寄信額度用完時排到隔天寄送 |
| DynamoDB（3 個資料表） | 下載工作、每日用量、邀請 |
| S3（檔案 bucket） | 媒體清單 JSON 與 zip，依保留天數自動刪除 |
| SSM 參數 | Web 網址（stack 自動建立）；X API Bearer Token（**需自行建立**） |

有兩種部署方式，擇一即可：

- **方式 A：GitHub Actions 自動部署（建議）**：做一次設定後，每次合併到 `main` 都會先跑 CI，通過後自動部署。GitHub 以 OIDC 取得暫時的 AWS 權限，不需要在 GitHub 存放 AWS 金鑰。
- **方式 B：從本機手動部署**：在自己的電腦執行 `scripts/deploy.sh`。適合試用或沒有使用 GitHub Actions 的情況。

不論哪一種方式，都需要先完成第 2、3 節，部署完成後再做第 6 節（設定第一位管理員）。

```mermaid
flowchart LR
    Prep["2. 事前準備"] --> Token["3. Bearer Token 存進 SSM"]
    Token --> A["4. 方式 A：GitHub Actions"]
    Token --> B["5. 方式 B：本機手動部署"]
    A --> Admin["6. 設定第一位管理員"]
    B --> Admin
    Admin --> Check["7. 確認服務正常"]
```

---

## 2. 事前準備

### 2.1 帳號與權限

| 需要 | 說明 |
| --- | --- |
| AWS 帳號 | 設定期間需要能建立 IAM 角色、CloudFormation stack 的權限（例如 `AdministratorAccess`）。方式 A 設定完成後，日常部署不再需要個人的 AWS 權限。 |
| GitHub repository 的管理權限 | 方式 A 需要設定 Environments、變數與 branch protection。 |
| X Developer 帳號 | 需要可以讀取推文（`GET /2/tweets`）的 X API 方案。建議建立 Dev 與 Prod 兩個 App：本機 CLI 測試用 Dev，部署的服務用 Prod（見 2.5）。 |
| 可收信的電子郵件 | 第一位管理員的帳號。 |

### 2.2 工具

建議使用 Dev Container（VS Code 執行「Dev Containers: Reopen in Container」），已內建以下所有工具。自行安裝時需要：

| 工具 | 版本 | 用途 |
| --- | --- | --- |
| Git | 任意 | 取得程式碼 |
| [uv](https://docs.astral.sh/uv/) | 0.12 以上 | 建置 Lambda 套件（會自動安裝 Python 3.14） |
| [AWS CLI](https://aws.amazon.com/cli/) | v2 | 建立 SSM 參數、執行各種腳本 |
| [AWS SAM CLI](https://github.com/aws/aws-sam-cli) | 1.166.2（與 CD 相同） | 方式 B 建置與部署；方式 A 只在本機驗證時需要 |
| [GitHub CLI](https://cli.github.com/)（選用） | 任意 | 以指令設定 GitHub 變數 |

安裝後確認版本：

```bash
git --version
uv --version
aws --version
sam --version
```

取得程式碼：

```bash
git clone https://github.com/leoho0722/x-media-downloader.git
cd x-media-downloader
```

### 2.3 設定 AWS 認證

使用 IAM Identity Center（SSO）時：

```bash
aws configure sso          # 依提示登入並選擇帳號與角色
export AWS_PROFILE=<剛才建立的 profile 名稱>
```

使用 IAM 使用者的存取金鑰時：

```bash
aws configure
```

確認目前的身分：

```bash
aws sts get-caller-identity
```

輸出中的 `Account` 就是要部署的 AWS 帳號 ID。

### 2.4 選擇區域

這份文件以東京（`ap-northeast-1`）為例。選好區域後，在**每個終端機**先設定環境變數，之後的 AWS CLI、SAM CLI 與所有腳本都會使用這個區域：

```bash
export AWS_REGION=ap-northeast-1
export AWS_DEFAULT_REGION=ap-northeast-1
```

> 區域需要支援 Lambda 的 Python 3.14（arm64）執行環境與 Cognito 的 passkey；主要的商用區域都支援。部署後要換區域，需要在新區域重新部署，使用者也要重新邀請。

### 2.5 取得 X API 憑證並填入 `.env`

1. 登入 [X Developer Console](https://developer.x.com/)。
2. 建立（或選擇）一個 Project，並為 Dev 與 Prod 各建立一個 App（例如環境分別設為 Development 與 Production）。
3. 在每個 App 的「Keys and tokens」頁面取得憑證，並先複製到安全的地方（只會顯示一次，遺失時需要重新產生）：
   - **API Key** 與 **API Key Secret**（即 Consumer Key 與 Consumer Secret）
   - **Bearer Token**（也可以不產生，改由程式以 Consumer Key 與 Secret 換取）
4. 在 repository 根目錄建立 `.env`，填入兩組憑證（`.env` 已列在 `.gitignore`，不會被提交）：

   ```bash
   cp .env.example .env
   ```

   ```text
   XMD_ENV=dev

   XMD_DEV_X_API_CONSUMER_KEY=<Dev 的 API Key>
   XMD_DEV_X_API_CONSUMER_SECRET=<Dev 的 API Key Secret>
   XMD_DEV_X_API_BEARER_TOKEN=<Dev 的 Bearer Token，可留空>

   XMD_PROD_X_API_CONSUMER_KEY=<Prod 的 API Key>
   XMD_PROD_X_API_CONSUMER_SECRET=<Prod 的 API Key Secret>
   XMD_PROD_X_API_BEARER_TOKEN=<Prod 的 Bearer Token，可留空>
   ```

   每一組至少要有 Bearer Token，或 Consumer Key 與 Secret 其中一種。

5. （建議）用 CLI 確認兩組憑證都能使用：

   ```bash
   uv run xmd download <一則公開推文的網址>              # 使用 Dev
   uv run xmd download <一則公開推文的網址> --env prod   # 使用 Prod
   ```

   log 的「使用 X API 憑證」會顯示用的是哪一組設定。

不需要設定 App 的「User authentication settings」（OAuth 2.0 PKCE）：本服務以 App-only 的 Bearer Token 讀取公開推文，原因見 [README 的「需求」](../README.md#需求)。

---

## 3. 把 X API Bearer Token 存進 SSM

部署到 Lambda 的服務使用 **Prod** App 的憑證：Worker 每次處理下載工作時，會從 SSM Parameter Store 讀取 Prod 的 Bearer Token。這個值不會放進 GitHub，也不會由部署流程建立或修改。

用腳本把 `.env` 中 Prod 的值存進 SSM（有 `XMD_PROD_X_API_BEARER_TOKEN` 就直接使用，沒有時以 Prod 的 Consumer Key 與 Secret 向 X 換取；token 不會顯示在畫面上）：

```bash
scripts/put-bearer-token.sh
```

也可以直接用 AWS CLI 存入：

```bash
aws ssm put-parameter \
  --name /x-media-downloader/x-api-bearer-token \
  --type SecureString \
  --overwrite \
  --value '<Prod 的 Bearer Token>'
```

確認已建立（只顯示版本，不顯示內容）：

```bash
aws ssm get-parameter \
  --name /x-media-downloader/x-api-bearer-token \
  --query Parameter.Version
```

- 要使用其他參數名稱時，部署時以參數 `BearerTokenParameterName` 指定（**不含**開頭的 `/`，例如 `my-app/x-token`），腳本則以環境變數 `BEARER_TOKEN_PARAMETER=/my-app/x-token` 指定（含開頭的 `/`）。
- 也可以先跳過這一步，等部署完成、設定好管理員之後，在 Web 的「管理後台 → 憑證管理」直接輸入 Bearer Token；在這之前建立的下載工作會失敗。

---

## 4. 方式 A：GitHub Actions 自動部署（建議）

設定完成後的流程：push 到 `main`（例如合併 Pull Request）→ 執行 `.github/workflows/cd.yml` → 先跑 CI（lint、測試、template 與 workflow 檢查）→ 通過後在 GitHub Environment `production` 部署 → 在 Environment 顯示 Web 網址。

### 4.1 建立 AWS 端的 CD 資源（bootstrap）

在 repository 根目錄，以有 IAM 管理權限的 AWS 認證執行（每個 AWS 帳號與區域只需要一次）：

```bash
scripts/bootstrap-cd.sh ap-northeast-1
```

腳本會以 `deploy/cd-bootstrap.yaml` 建立 CloudFormation stack **`xmd-github-cd`**：

| 資源 | 說明 |
| --- | --- |
| GitHub OIDC provider | 讓 GitHub Actions 以 OIDC token 換取暫時的 AWS 憑證。一個帳號只能有一個，腳本偵測到帳號已經有時會沿用；刪除 bootstrap stack 時會保留。 |
| GitHub Actions 部署角色 | 只有 `leoho0722/x-media-downloader` 在 `production` Environment 執行的 job 能取得。只能部署 `x-media-downloader` stack、上傳建置產物、同步網頁 bucket 與清除 CloudFront 快取。 |
| CloudFormation 執行角色 | 只有 CloudFormation 能取得，用來建立 `template.yaml` 中的資源；IAM、Lambda、DynamoDB、S3 等權限限縮在這個 stack 建立的資源名稱。 |
| SAM 建置產物 bucket | 存放每次部署上傳的 Lambda 套件，30 天後自動刪除。 |

執行成功後，最後會印出類似下面的內容，**請保留這些值**，下一步會用到：

```text
  AWS_REGION                  ap-northeast-1
  AWS_DEPLOY_ROLE_ARN         arn:aws:iam::123456789012:role/xmd-github-cd-GitHubDeployRole-AbCdEf
  AWS_CFN_EXECUTION_ROLE_ARN  arn:aws:iam::123456789012:role/xmd-github-cd-CloudFormationExecutionRole-GhIjKl
  SAM_ARTIFACTS_BUCKET        xmd-github-cd-artifactsbucket-mnopqr
```

之後忘記這些值時，可以再查詢：

```bash
aws cloudformation describe-stacks \
  --stack-name xmd-github-cd \
  --query "Stacks[0].Outputs" \
  --output table
```

補充：

- 腳本可以重複執行（沿用第一次對 OIDC provider 的選擇），沒有變更時不會做任何事；修改 `deploy/cd-bootstrap.yaml` 後重新執行即可更新。
- fork 到其他 repository、改用其他 Environment 或 stack 名稱時，以環境變數指定：

  ```bash
  GITHUB_REPOSITORY=<owner>/<repo> \
  GITHUB_ENVIRONMENT=production \
  STACK_NAME=x-media-downloader \
  scripts/bootstrap-cd.sh ap-northeast-1
  ```

  `STACK_NAME` 請使用小寫英數字與 `-`，且之後 GitHub 變數 `STACK_NAME` 要設成相同的值。

### 4.2 建立 GitHub Environment `production`

1. 開啟 GitHub repository，進入 **Settings → Environments**。
2. 按 **New environment**，名稱輸入 `production`（必須與 bootstrap 時相同），按 **Configure environment**。
3. 在 **Deployment branches and tags** 選擇 **Selected branches and tags**，按 **Add deployment branch or tag rule**，輸入 `main`。這樣只有 `main` 能部署。
4. （選用）需要人工核准才部署時，勾選 **Required reviewers** 並加入核准者。每次部署前，GitHub 會等核准者在 Actions 頁面按下核准。

### 4.3 設定 Environment 變數

在剛才的 `production` Environment 頁面，於 **Environment variables** 按 **Add environment variable**，依序加入 4.1 取得的值。這些都是**變數（Variables）**，不是 Secrets（ARN 與 bucket 名稱不是祕密）。

| 變數 | 必填 | 值 |
| --- | --- | --- |
| `AWS_REGION` | 是 | 部署的區域，例如 `ap-northeast-1` |
| `AWS_DEPLOY_ROLE_ARN` | 是 | GitHub Actions 部署角色的 ARN |
| `AWS_CFN_EXECUTION_ROLE_ARN` | 是 | CloudFormation 執行角色的 ARN |
| `SAM_ARTIFACTS_BUCKET` | 是 | SAM 建置產物 bucket 的名稱 |
| `SAM_PARAMETER_OVERRIDES` | 否 | 覆寫 `template.yaml` 的參數（見 4.4） |
| `STACK_NAME` | 否 | 預設 `x-media-downloader`；要與 bootstrap 時相同 |

也可以用 GitHub CLI 設定（先以 `gh auth login` 登入）：

```bash
gh variable set AWS_REGION --env production --body ap-northeast-1
gh variable set AWS_DEPLOY_ROLE_ARN --env production --body '<部署角色 ARN>'
gh variable set AWS_CFN_EXECUTION_ROLE_ARN --env production --body '<CloudFormation 執行角色 ARN>'
gh variable set SAM_ARTIFACTS_BUCKET --env production --body '<建置產物 bucket 名稱>'
```

> 還沒設定這些變數時，CD 會**略過部署**並在執行結果留下警告，不會失敗；只設定了一部分則會失敗並列出缺少的變數。

### 4.4 （選用）覆寫部署參數

`template.yaml` 的參數（每日工作上限、寄信額度、Cognito 網域前綴等，完整列表見 [README 的參數表](../README.md#部署)）都有預設值。要修改時，把「參數=值」以空白分隔，設成變數 `SAM_PARAMETER_OVERRIDES`，例如：

```text
AuthDomainPrefix=my-xmd DailyJobLimit=30 EmailDailyLimit=40
```

注意：

- 這個變數**沒有列出的參數一律使用預設值**，不會沿用上一次部署的值。請把所有要改的參數都寫在同一個變數裡。
- 修改後，到 Actions 頁面手動執行 CD（見 4.6）才會生效。

### 4.5 保護 `main` 分支

能 push 到 `main` 的人就能部署（包括修改 Lambda 的 IAM 權限），建議設定保護規則：

1. 進入 **Settings → Rules → Rulesets**，按 **New ruleset → New branch ruleset**。
2. **Target branches** 加入 `main`（Include default branch）。
3. 勾選：
   - **Restrict deletions**、**Block force pushes**
   - **Require a pull request before merging**
   - **Require status checks to pass**，加入 `Lint & Test`
4. 按 **Create**。

### 4.6 執行第一次部署

`cd.yml` 要在 `main` 上才會被 GitHub 執行，因此第一次部署的方式是：

- **合併含有 `cd.yml` 的 Pull Request 到 `main`**：合併後自動開始。
- 或者，`cd.yml` 已經在 `main` 上時：到 **Actions** 頁面，左側選 **CD**，按 **Run workflow**，Branch 選 `main`，再按 **Run workflow**。

在 Actions 頁面點進這次執行，可以看到兩個 job：

1. **CI / Lint & Test**：lint、測試與各種檢查，約 1 分鐘。
2. **部署到 production**：建置 Lambda 套件、`sam deploy`、同步網頁、清除 CloudFront 快取。第一次部署會建立 CloudFront distribution 等資源，約需 10～20 分鐘；之後的部署通常幾分鐘內完成。

有設定 Required reviewers 時，第 2 個 job 會停在「Waiting」，核准者按 **Review deployments → Approve and deploy** 後才開始。

### 4.7 確認部署結果

部署成功後：

- 執行頁面的 **Summary** 會顯示「已部署到 production：https://xxxx.cloudfront.net」。
- repository 首頁右側的 **Deployments → production** 也會顯示 Web 網址。

也可以用 AWS CLI 查詢 stack 的所有輸出：

```bash
aws cloudformation describe-stacks \
  --stack-name x-media-downloader \
  --query "Stacks[0].Outputs" \
  --output table
```

接著到第 6 節設定第一位管理員。

---

## 5. 方式 B：從本機手動部署

確認已完成第 2、3 節，並設定好 `AWS_REGION`、`AWS_DEFAULT_REGION` 環境變數，然後在 repository 根目錄執行：

```bash
scripts/deploy.sh
```

腳本會依序：

1. `sam build`：以 `Makefile` 與 uv 依 `uv.lock` 建置 4 個 Lambda 的 arm64 套件。
2. `sam deploy`：建立 change set 並列出變更內容，**詢問是否部署時輸入 `y`**。建置產物放在 SAM 自動建立的 bucket（stack `aws-sam-cli-managed-default`）。
3. 依 stack 輸出產生 `web/config.json`（Cognito 登入網址與 app client ID，不含祕密）。
4. 把 `web/` 同步到網頁 bucket，並清除 CloudFront 快取。
5. 印出 Web 網址。

要覆寫參數時，加上 `--parameter-overrides`：

```bash
scripts/deploy.sh --parameter-overrides "AuthDomainPrefix=my-xmd DailyJobLimit=30"
```

補充：

- 之後更新時執行同樣的指令即可；沒有變更時 `sam deploy` 會顯示「No changes to deploy」並結束。
- 也可以第一次加上 `--guided`，以互動方式設定參數；若選擇把設定存進 `samconfig.toml`，會修改 repository 中的檔案，請留意是否要提交。
- **同一個 stack 不建議同時用方式 A 與方式 B 部署**：兩邊的參數不一致時，每次部署都會互相覆蓋。

---

## 6. 設定第一位管理員

使用者只能由管理員邀請，因此第一位管理員要用腳本建立。以下指令都在 repository 根目錄、以部署時的 AWS 認證與區域執行。

1. 邀請自己：

   ```bash
   scripts/invite-user.sh you@example.com
   ```

2. 收信：寄件者為 Cognito（`no-reply@verificationemail.com`），信中有**臨時密碼**與「前往登入」連結。沒收到時請檢查垃圾郵件。臨時密碼 7 天內有效。
3. 開啟信中的連結（也就是 Web 網址），按「登入」，輸入電子郵件與臨時密碼，依畫面設定新密碼。
4. 把自己加入 `admins` 群組：

   ```bash
   scripts/add-admin.sh you@example.com
   ```

5. 回到 Web 介面，**登出後重新登入**（群組資訊在登入時才會寫進 token）。頁首出現「管理後台」即完成。
6. （建議）按「新增 passkey」，改用 Face ID、Touch ID 或裝置螢幕鎖登入。

之後的使用者請在「管理後台 → 邀請管理 → 新增邀請」邀請。每天可寄出的信件數量有上限（預設 50 封），超過時邀請會自動排到隔天寄出。

如果第 3 節沒有先建立 Bearer Token，現在到「管理後台 → 憑證管理」輸入。

---

## 7. 確認服務正常

1. 以管理員登入 Web 介面。
2. 在「新增下載」貼上一則含照片或影片的公開推文網址，按「開始下載」。
3. 幾秒後工作狀態變為「已完成」，下方出現 Gallery（推文中的照片與影片縮圖）。
4. 按「全部下載（zip）」，等待打包完成後瀏覽器會開始下載 zip。解壓縮後確認檔案為原始畫質。
5. 到「管理後台 → 用量總覽」，確認今天的下載工作數量增加了 1。

如果任何一步失敗，見第 9 節。

---

## 8. 日常維運

### 8.1 更新程式

- **方式 A**：合併 Pull Request 到 `main` 即自動部署。需要重新部署同一個版本時，到 Actions 頁面手動執行 CD。
- **方式 B**：更新程式碼後再執行一次 `scripts/deploy.sh`。

### 8.2 修改部署參數

- **方式 A**：修改 `production` Environment 的變數 `SAM_PARAMETER_OVERRIDES`，再手動執行 CD。
- **方式 B**：`scripts/deploy.sh --parameter-overrides "..."`。

### 8.3 更換 X API 憑證

- **部署的服務（Prod）**：在「管理後台 → 憑證管理」輸入新的 Bearer Token；或更新 `.env` 中 Prod 的值後執行 `scripts/put-bearer-token.sh`。下一個下載工作就會使用新值。
- **本機 CLI**：直接修改 `.env` 中對應環境的值。

### 8.4 查看 log

每個 Lambda 的 log 在 CloudWatch Logs 的 log group `/aws/lambda/x-media-downloader-<函式名稱>-<亂數>`，每行都是 JSON（中文不跳脫），包含 `level`、`logger`、`message`、`aws_request_id`，以及 `job_id`、`selection_id`、`user` 等欄位。

在 CloudWatch **Logs Insights** 選擇 Worker 的 log group，查詢最近的錯誤：

```text
fields @timestamp, level, message, job_id, error
| filter level = "ERROR" or level = "WARNING"
| sort @timestamp desc
| limit 50
```

查詢某個下載工作的完整過程（工作 ID 可在瀏覽器開發者工具的 API 回應中找到）：

```text
fields @timestamp, level, logger, message
| filter job_id = "<工作 ID>"
| sort @timestamp asc
```

要看更詳細的 log，把參數 `LogLevel` 設為 `DEBUG` 後重新部署。

### 8.5 調整 CD 的 AWS 權限

`template.yaml` 使用新的 AWS 服務（或第一次部署時遇到權限不足）時：

1. 在 `deploy/cd-bootstrap.yaml` 的 `CloudFormationExecutionRole` 加上對應的權限。
2. 以管理權限重新執行 `scripts/bootstrap-cd.sh <區域>`。
3. 重新執行 CD。

### 8.6 更新工具版本

CD 使用的工具版本寫在 `.github/workflows/cd.yml`（SAM CLI、uv、各個 action）與 `.github/workflows/ci.yml`（cfn-lint、actionlint、shellcheck）。更新 SAM CLI 時，建議一併更新 `.devcontainer/devcontainer.json` 中的版本。

---

## 9. 疑難排解

### 9.1 GitHub Actions

| 症狀 | 原因與處理 |
| --- | --- |
| CD 成功，但出現「略過部署」警告 | 還沒設定 `production` Environment 的變數（4.3）。設定後手動執行 CD。 |
| CD 失敗：「部署設定不完整」 | 只設定了部分變數，依錯誤訊息補上缺少的變數。 |
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | 部署角色只允許 bootstrap 時指定的 repository 與 Environment。確認 Environment 名稱是 `production`、repository 名稱正確（fork 後需要以 `GITHUB_REPOSITORY` 重新 bootstrap），以及 `AWS_DEPLOY_ROLE_ARN` 沒有貼錯。 |
| `Could not load credentials` 或區域錯誤 | `AWS_REGION` 必須與 bootstrap 時的區域相同。 |
| Actions 頁面沒有「Run workflow」按鈕 | `cd.yml` 還不在 `main` 上。先合併 Pull Request。 |
| 部署 job 一直顯示 Waiting | Environment 設定了 Required reviewers，需要核准；或 `Deployment branches` 不允許目前的分支。 |

### 9.2 CloudFormation

失敗原因可在 AWS 主控台的 CloudFormation → stack → **Events**（事件）找到，或執行：

```bash
aws cloudformation describe-stack-events \
  --stack-name x-media-downloader \
  --query "StackEvents[?contains(ResourceStatus, 'FAILED')].[LogicalResourceId, ResourceStatusReason]" \
  --output table
```

| 症狀 | 原因與處理 |
| --- | --- |
| `... is not authorized to perform: <動作>` | CloudFormation 執行角色缺少權限。依 8.5 補上後重新部署。 |
| Cognito 網域已被使用（`UserPoolDomain` 失敗） | 預設前綴 `xmd-<帳號 ID>` 已被同一帳號的其他 stack 使用。以參數 `AuthDomainPrefix` 指定其他前綴（小寫英數字與 `-`）。 |
| stack 狀態為 `ROLLBACK_COMPLETE` | 第一次部署失敗後，stack 無法直接更新，必須先刪除。先修正原因，再以個人的 AWS 認證執行 `aws cloudformation delete-stack --stack-name x-media-downloader`，等刪除完成後重新部署（CD 的部署角色沒有刪除 stack 的權限）。 |
| `UPDATE_ROLLBACK_COMPLETE` | 更新失敗並已還原成上一版，服務仍可使用。修正原因後重新部署即可。 |

### 9.3 Web 與下載

| 症狀 | 原因與處理 |
| --- | --- |
| 部署後網頁仍是舊版 | CloudFront 清除快取需要幾分鐘；或瀏覽器快取，強制重新整理（Ctrl/Cmd + Shift + R）。 |
| 登入時出現 `redirect_mismatch` | 不是從 CloudFront 網址開啟。若使用自訂網域，以參數 `ExtraCallbackUrl` 加入該網址（結尾需有 `/`）。 |
| 下載工作一開始就失敗：「發生未預期的錯誤」 | 多半是找不到 Bearer Token。確認第 3 節的 SSM 參數存在、名稱與 `BearerTokenParameterName` 一致，或在管理後台的憑證管理設定。Worker 的 log 會出現 `ParameterNotFound`。 |
| 下載工作失敗，訊息含 `HTTP 401` | SSM 中的 Bearer Token 無效或已重新產生，依 8.3 更換。 |
| `scripts/put-bearer-token.sh`：「X 拒絕了 Prod 的 Consumer Key 與 Secret」 | `.env` 中 Prod 的 API Key 或 API Key Secret 不正確，或已在 X Developer Console 重新產生。 |
| CLI：「缺少 X API 憑證（XMD_ENV=dev）」 | `.env` 中 Dev 那一組沒有填值；填入 Dev 的憑證，或以 `--env prod` 改用 Prod。 |
| 下載工作失敗，訊息含 `HTTP 429` | 超過 X API 方案的速率或用量限制，稍後再試或調整方案。 |
| 部分檔案「無法下載」 | 推文在建立工作後被刪除或設為不公開，其餘檔案仍會打包。 |
| 查詢工作時出現「媒體清單已過期」 | 超過保留天數（`ArchiveRetentionDays`，預設 1 天），請重新建立下載工作。 |
| 收不到邀請信 | 檢查垃圾郵件；到「管理後台 → 邀請管理」確認是否因每日寄信額度用完而排程到隔天。 |
| 無法新增 passkey | passkey 綁定在 Cognito 的登入網域；請使用支援 passkey 的瀏覽器與裝置，並從 Web 介面的「新增 passkey」進入。 |

---

## 10. 移除所有資源

> 以下操作會刪除所有使用者帳號、下載紀錄與設定，無法復原。

1. 清空 stack 中的兩個 S3 bucket（CloudFormation 無法刪除有內容的 bucket）：

   ```bash
   web_bucket="$(aws cloudformation describe-stacks \
     --stack-name x-media-downloader \
     --query "Stacks[0].Outputs[?OutputKey=='WebBucketName'].OutputValue" \
     --output text)"
   archive_bucket="$(aws cloudformation describe-stack-resource \
     --stack-name x-media-downloader \
     --logical-resource-id ArchiveBucket \
     --query StackResourceDetail.PhysicalResourceId \
     --output text)"
   aws s3 rm "s3://${web_bucket}" --recursive
   aws s3 rm "s3://${archive_bucket}" --recursive
   ```

2. 刪除應用程式 stack（CloudFront 需要一段時間，約 10～20 分鐘）：

   ```bash
   aws cloudformation delete-stack --stack-name x-media-downloader
   aws cloudformation wait stack-delete-complete --stack-name x-media-downloader
   ```

3. 刪除 Bearer Token：

   ```bash
   aws ssm delete-parameter --name /x-media-downloader/x-api-bearer-token
   ```

4. 使用方式 A 時，刪除 CD 的 AWS 資源。建置產物 bucket 設為保留，需要另外清空並刪除：

   ```bash
   artifacts_bucket="$(aws cloudformation describe-stacks \
     --stack-name xmd-github-cd \
     --query "Stacks[0].Outputs[?OutputKey=='ArtifactsBucketName'].OutputValue" \
     --output text)"
   aws cloudformation delete-stack --stack-name xmd-github-cd
   aws cloudformation wait stack-delete-complete --stack-name xmd-github-cd
   aws s3 rb "s3://${artifacts_bucket}" --force
   ```

   GitHub OIDC provider 會保留下來（帳號中的其他服務可能也在使用）。確定不再需要時再刪除：

   ```bash
   account_id="$(aws sts get-caller-identity --query Account --output text)"
   aws iam delete-open-id-connect-provider \
     --open-id-connect-provider-arn "arn:aws:iam::${account_id}:oidc-provider/token.actions.githubusercontent.com"
   ```

5. 使用方式 B 時，SAM 自動建立的 `aws-sam-cli-managed-default` stack 與其 bucket 可以保留給其他 SAM 專案使用；不需要時同樣先清空 bucket 再刪除 stack。
6. 在 GitHub 刪除 `production` Environment，並停用或刪除 `.github/workflows/cd.yml`。

---

## 11. 附錄

### 11.1 腳本一覽

| 腳本 | 用途 | 可用的環境變數 |
| --- | --- | --- |
| `scripts/bootstrap-cd.sh <區域>` | 建立 CD 的 AWS 資源（方式 A，一次） | `BOOTSTRAP_STACK_NAME`（預設 `xmd-github-cd`）、`STACK_NAME`、`GITHUB_REPOSITORY`、`GITHUB_ENVIRONMENT` |
| `scripts/deploy.sh [sam deploy 參數]` | 建置、部署、產生 `web/config.json`、同步網頁 | `STACK_NAME`、`SAM_CONFIG_ENV`（CD 使用 `ci`） |
| `scripts/invite-user.sh <email>...` | 邀請使用者（第一位管理員用） | `STACK_NAME` |
| `scripts/add-admin.sh <email>...` | 把使用者加入 `admins` 群組 | `STACK_NAME` |
| `scripts/put-bearer-token.sh [.env 檔案]` | 把 `.env` 中 Prod 的 Bearer Token（或以 Consumer Key 與 Secret 換取）存進 SSM | `BEARER_TOKEN_PARAMETER`（預設 `/x-media-downloader/x-api-bearer-token`） |

### 11.2 相關檔案

| 檔案 | 內容 |
| --- | --- |
| `template.yaml` | 應用程式的 AWS 資源（SAM） |
| `samconfig.toml` | SAM CLI 設定：`default`（本機）與 `ci`（CD）兩組 |
| `Makefile` | SAM 建置 Lambda 套件時執行的目標 |
| `deploy/cd-bootstrap.yaml` | CD 的 AWS 資源：OIDC provider、部署角色、CloudFormation 執行角色、建置產物 bucket |
| `.github/workflows/ci.yml` | CI：Pull Request 與 CD 呼叫 |
| `.github/workflows/cd.yml` | CD：`main` 通過 CI 後部署到 production |

### 11.3 費用

實際費用依使用量與區域而定，主要來自：

- **Cognito**：Essentials 方案依每月活躍使用者（MAU）計費。
- **Lambda、API Gateway、DynamoDB（隨需）**：依請求數與執行時間計費，少量使用時費用很低。
- **S3 與 CloudFront**：依儲存量與傳輸量計費；媒體清單與 zip 依保留天數自動刪除。
- **CloudWatch Logs**：依 log 寫入量與保存量計費。
- **X API**：依 X 的方案另外計費，與 AWS 無關。

可在 AWS 主控台的 **Billing and Cost Management → Budgets** 設定預算警示。
