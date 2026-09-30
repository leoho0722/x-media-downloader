# 部署指南

把 X 媒體下載器的第二版（AWS Lambda + Web 介面）部署到自己的 AWS 帳號。有兩種部署方式，**選一種照著做即可**；每份指南都從準備一路寫到完成、日常維運、疑難排解與移除，不需要在文件之間來回跳。

第一版 CLI 不需要部署，使用方式見 [README](../README.md#第一版cli)。

## 選擇部署方式

| | [本地部署](deploy-local.md) | [GitHub Actions 自動部署](deploy-github-actions.md) |
| --- | --- | --- |
| 在哪裡建置與部署 | 自己的電腦執行 `scripts/deploy.sh` | GitHub Actions：合併到 `main` 後先跑 CI，通過才部署 |
| 需要安裝的工具 | Git、uv、AWS CLI、AWS SAM CLI（Dev Container 已內建） | 不需要；一次性設定在瀏覽器中的 AWS CloudShell 完成 |
| AWS 認證 | 在電腦上設定 AWS CLI（IAM Identity Center 或存取金鑰） | 只需要能登入 AWS 主控台；GitHub 以 OIDC 取得暫時權限，不存放 AWS 金鑰 |
| X API Bearer Token | `.env` 中 Prod 的值以 `scripts/put-bearer-token.sh` 存進 SSM | 部署後在 Web 的「管理後台 → 憑證管理」貼上 |
| 更新程式 | 取得新版後再執行一次 `scripts/deploy.sh` | 合併 Pull Request 即自動部署 |
| 適合 | 試用、自己一個人維護、不使用 GitHub Actions | 長期使用、多人協作，希望部署前一定通過 CI |

不確定時：想先試用就選**本地部署**；打算長期使用就選 **GitHub Actions 自動部署**。之後也可以從本地部署改用 GitHub Actions（見下方）。

## 部署了什麼

兩種方式部署的內容完全相同：AWS 帳號中會有一個名為 `x-media-downloader` 的 CloudFormation stack（由 `template.yaml` 定義），包含：

| 元件 | 用途 |
| --- | --- |
| CloudFront + S3（網頁 bucket） | 提供 Web 介面；`/api/*` 轉送到 API Gateway |
| Cognito User Pool（Essentials 方案） | 邀請制登入（密碼或 Passkey）、`admins` 群組 |
| API Gateway + API Lambda | 下載工作、配額、管理後台的 API |
| Worker Lambda | 呼叫 X API 產生媒體清單；使用者按下下載時下載並打包 zip |
| 自訂訊息 Lambda、排程寄送 Lambda | 附登入網址的邀請信、寄信額度用完時排到隔天寄送 |
| DynamoDB（3 個資料表） | 下載工作、每日用量、邀請 |
| S3（檔案 bucket） | 媒體清單 JSON 與 zip，依保留天數自動刪除 |
| SSM 參數 | Web 網址（stack 自動建立）；X API Bearer Token（部署時不會建立，依指南設定） |
| Secrets Manager | CloudFront 轉送 API 請求時附加的驗證值（stack 自動產生，不需要管理；API 只接受帶有這個值的請求） |

GitHub Actions 自動部署另外會建立 stack `xmd-github-cd`（GitHub OIDC provider、部署角色、CloudFormation 執行角色與建置產物 bucket）；本地部署則由 SAM CLI 自動建立存放建置產物的 stack `aws-sam-cli-managed-default`。

兩種方式共通的做法：

- **X API 憑證**：部署的服務使用 X Developer Console 中 **Prod** App 的 Bearer Token，加密存放在 SSM Parameter Store，不會放進 GitHub、程式碼或 Lambda 環境變數；本機以 CLI 測試時使用 Dev App（見 [README](../README.md#第一版cli)）。
- **使用者**：採邀請制。第一位管理員以腳本建立，之後在 Web 的「管理後台 → 邀請管理」邀請其他人；使用者也可以在登入畫面申請，由管理員核准後寄出邀請信。
- **部署參數**：`template.yaml` 的參數（每日工作上限、寄信額度等）見 [README 的參數表](../README.md#部署參數)。覆寫時只會改列出的參數，沒有列出的參數沿用上一次部署的值。

## 從本地部署改用 GitHub Actions

已經以本地部署建立好服務，之後想改成自動部署時，不需要重新部署或重新邀請使用者：

1. 依 [GitHub Actions 自動部署](deploy-github-actions.md)的第 4～9 節設定（登入主控台的身分、CloudShell、bootstrap、Environment 與變數、保護 `main`）。
2. 本地部署時以 `--parameter-overrides` 改過的參數，寫進變數 `SAM_PARAMETER_OVERRIDES`，讓設定集中在 GitHub。
3. 到 **Actions** 頁面手動執行 CD 一次，確認成功。Bearer Token、使用者與下載紀錄都會保留，不需要做第 11、12 節。
4. 之後只用 GitHub Actions 部署。同一個 stack 同時用兩種方式部署時，兩邊的參數容易互相覆蓋。
5. （選用）不再需要時，刪除 stack `aws-sam-cli-managed-default` 與其 bucket（先清空 bucket）。

## 附錄

### 腳本一覽

| 腳本 | 用途 | 用在 | 可用的環境變數 |
| --- | --- | --- | --- |
| `scripts/deploy.sh [sam deploy 參數]` | 建置、部署、產生 `web/config.json`、同步網頁（加上 `Cache-Control: no-cache`） | 本地部署；CD 也以 `SAM_CONFIG_ENV=ci` 執行 | `STACK_NAME`、`SAM_CONFIG_ENV` |
| `scripts/put-bearer-token.sh [.env 檔案]` | 把 `.env` 中 Prod 的 Bearer Token（或以 Consumer Key 與 Secret 換取）存進 SSM | 本地部署 | `BEARER_TOKEN_PARAMETER`（預設 `/x-media-downloader/x-api-bearer-token`） |
| `scripts/bootstrap-cd.sh <區域>` | 建立 CD 的 AWS 資源（一次） | GitHub Actions | `BOOTSTRAP_STACK_NAME`（預設 `xmd-github-cd`）、`STACK_NAME`、`GITHUB_REPOSITORY`（需同時指定 `GITHUB_OWNER_ID`、`GITHUB_REPOSITORY_ID`）、`GITHUB_ENVIRONMENT` |
| `scripts/invite-user.sh <email>...` | 邀請使用者（第一位管理員用） | 兩者 | `STACK_NAME` |
| `scripts/add-admin.sh <email>...` | 把使用者加入 `admins` 群組 | 兩者 | `STACK_NAME` |

### 相關檔案

| 檔案 | 內容 |
| --- | --- |
| `template.yaml` | 應用程式的 AWS 資源（SAM） |
| `samconfig.toml` | SAM CLI 設定：`default`（本地部署）與 `ci`（CD）兩組 |
| `Makefile` | SAM 建置 Lambda 套件時執行的目標 |
| `deploy/cd-bootstrap.yaml` | CD 的 AWS 資源：OIDC provider、部署角色、CloudFormation 執行角色、建置產物 bucket |
| `.github/workflows/ci.yml` | CI：Pull Request 與 CD 呼叫 |
| `.github/workflows/cd.yml` | CD：`main` 通過 CI 後部署到 production |

### 費用

實際費用依使用量與區域而定，主要來自：

- **Cognito**：Essentials 方案依每月活躍使用者（MAU）計費。
- **Lambda、API Gateway、DynamoDB（隨需）**：依請求數與執行時間計費，少量使用時費用很低。
- **S3 與 CloudFront**：依儲存量與傳輸量計費；媒體清單與 zip 依保留天數自動刪除。
- **Secrets Manager**：1 個 secret（CloudFront 的來源驗證值），每月約 0.40 美元；API Lambda 每個執行環境只讀取一次。
- **CloudWatch Logs**：依 log 寫入量與保存量計費。
- **X API**：依 X 的方案另外計費，與 AWS 無關。

GitHub Actions 自動部署使用的 CloudShell 不另外收費。可在 AWS 主控台的 **Billing and Cost Management → Budgets** 設定預算警示。
