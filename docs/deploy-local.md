# 本地部署

在自己的電腦建置 X 媒體下載器的第二版（AWS Lambda + Web 介面），並部署到自己的 AWS 帳號。依第 1 節到第 10 節的順序做完即可使用；第 11 節以後是日常維運、疑難排解與移除。

> 兩種部署方式的比較見[部署指南總覽](DEPLOY.md)。想讓合併到 `main` 後自動部署，請改看 [GitHub Actions 自動部署](deploy-github-actions.md)。

## 目錄

1. [流程總覽](#1-流程總覽)
2. [準備帳號與工具](#2-準備帳號與工具)
3. [選擇區域](#3-選擇區域)
4. [建立部署用的 AWS 身分](#4-建立部署用的-aws-身分)
5. [設定 AWS CLI 認證](#5-設定-aws-cli-認證)
6. [取得 X API 憑證並填入 `.env`](#6-取得-x-api-憑證並填入-env)
7. [把 Bearer Token 存進 SSM](#7-把-bearer-token-存進-ssm)
8. [部署](#8-部署)
9. [設定第一位管理員](#9-設定第一位管理員)
10. [確認服務正常](#10-確認服務正常)
11. [日常維運](#11-日常維運)
12. [疑難排解](#12-疑難排解)
13. [移除所有資源](#13-移除所有資源)

---

## 1. 流程總覽

所有指令都在自己電腦的終端機、repository 根目錄執行：

```mermaid
flowchart LR
    Prep["準備<br>2～6"] --> Token["Bearer Token<br>存進 SSM（7）"]
    Token --> Deploy["部署（8）<br>scripts/deploy.sh"]
    Deploy --> Admin["第一位管理員（9）"]
    Admin --> Check["確認服務（10）"]
```

部署後 AWS 帳號中會有 CloudFormation stack `x-media-downloader`，包含的資源見[總覽的「部署了什麼」](DEPLOY.md#部署了什麼)。

---

## 2. 準備帳號與工具

### 2.1 帳號

| 需要 | 說明 |
| --- | --- |
| AWS 帳號 | 需要能建立 IAM 角色與 CloudFormation stack 的權限（例如 `AdministratorAccess`），第 4 節說明怎麼建立。 |
| X Developer 帳號 | 需要可以讀取推文（`GET /2/tweets`）的 X API 方案。建議建立 Dev 與 Prod 兩個 App：本機 CLI 測試用 Dev，部署的服務用 Prod（第 6 節）。 |
| 可收信的電子郵件 | 第一位管理員的帳號。 |

### 2.2 工具

建議使用 Dev Container（VS Code 執行「Dev Containers: Reopen in Container」），已內建以下所有工具。自行安裝時需要：

| 工具 | 版本 | 用途 |
| --- | --- | --- |
| Git | 任意 | 取得程式碼 |
| [uv](https://docs.astral.sh/uv/) | 0.12 以上 | 建置 Lambda 套件（會自動安裝 Python 3.14） |
| [AWS CLI](https://aws.amazon.com/cli/) | v2 | 認證、建立 SSM 參數、執行各種腳本 |
| [AWS SAM CLI](https://github.com/aws/aws-sam-cli) | 1.166.2 | 建置與部署 |

安裝後確認版本：

```bash
git --version
uv --version
aws --version
sam --version
```

取得程式碼（私有 repository 需要先登入 GitHub，例如 `gh auth login`）：

```bash
git clone https://github.com/leoho0722/x-media-downloader.git
cd x-media-downloader
```

---

## 3. 選擇區域

這份文件以東京（`ap-northeast-1`）為例。第 4 節的 IAM Identity Center、第 5 節的 AWS CLI 與之後的部署都使用這個區域。

在**每個終端機**先設定環境變數，之後的 AWS CLI、SAM CLI 與所有腳本都會使用這個區域：

```bash
export AWS_REGION=ap-northeast-1
export AWS_DEFAULT_REGION=ap-northeast-1
```

> 區域需要支援 Lambda 的 Python 3.14（arm64）執行環境與 Cognito 的 Passkey；主要的商用區域都支援。部署後要換區域，需要在新區域重新部署，使用者也要重新邀請。

---

## 4. 建立部署用的 AWS 身分

第 5 節的 AWS CLI 需要一個有部署權限的身分，之後部署、存入 SSM、邀請管理員與移除資源都用它。**不要使用 root 使用者**（註冊 AWS 時用的電子郵件帳號）：root 擁有帳號的全部權限、無法限制，只適合做帳號層級的管理。

AWS 帳號由公司或他人管理時，請管理者提供有 `AdministratorAccess`（或相當權限）的身分，直接跳到第 5 節。

**先保護 root 使用者**：以 root 登入 [AWS 主控台](https://console.aws.amazon.com/) → 右上角帳號名稱 →「Security credentials」→「Multi-factor authentication (MFA)」→「Assign MFA device」，建議使用 Passkey 或驗證器 App。

接著擇一建立日常使用的身分：

| 選項 | 認證方式 | 適合 |
| --- | --- | --- |
| **1. IAM Identity Center（建議）** | 以瀏覽器登入取得暫時憑證，電腦上不會留下長期有效的金鑰 | 大多數情況 |
| **2. IAM 使用者與存取金鑰** | 長期有效的存取金鑰，外洩時風險較高 | 無法啟用 AWS Organizations 的帳號 |

### 選項 1：IAM Identity Center（建議）

1. 以 root 登入 AWS 主控台，右上角先切換到第 3 節選的區域。IAM Identity Center 會以目前的區域作為主要區域，之後無法更換。
2. 搜尋並開啟「IAM Identity Center」→「Enable」，選擇**搭配 AWS Organizations 啟用**（organization instance）。帳號還沒有 organization 時，AWS 會以這個帳號建立一個（這個帳號成為 management account，不另外收費）。
   - **不要選「account instance」**：account instance 沒有 permission set，無法用來登入 AWS 帳號。
   - 執行個體設定選「**單一區域執行個體**」（single-Region instance）。「多區域執行個體」會另外建立客戶管理的 KMS 多區域金鑰（主要金鑰與複本各每月 1 美元），並把 IAM Identity Center 複寫到另一個區域，讓主要區域故障時仍能登入 AWS 帳號。這個身分只用在部署與維運，服務的使用者以 Cognito 登入，不受影響；主要區域故障時也可以改用 root 登入。之後真的需要時，可以再複寫到其他區域。
   - AWS Organizations 會寄驗證信到帳號的電子郵件，連結 24 小時內有效，請點選完成驗證。
3. 左側「Users」→「Add user」：填使用者名稱、電子郵件與姓名，密碼選「Send an email to this user with password setup instructions」→「Next」（不需要加入群組）→「Add user」。收到邀請信後按「Accept invitation」設定密碼，並依畫面指示註冊 MFA 裝置。
4. 左側「Permission sets」→「Create permission set」→「Predefined permission set」→ 選 **AdministratorAccess** →「Next」→ 其餘維持預設 →「Create」。
5. 左側「AWS accounts」→ 勾選要部署的帳號 →「Assign users or groups」→ 在「Users」分頁勾選第 3 步的使用者 →「Next」→ 勾選 **AdministratorAccess** →「Next」→「Submit」。
6. 回到「Dashboard」，在「Settings summary」記下兩個值，第 5 節會用到：
   - **AWS access portal URL**（例如 `https://d-xxxxxxxxxx.awsapps.com/start`）
   - IAM Identity Center 所在的**區域**（第 1 步選的區域）

之後以這個使用者操作，不再使用 root。需要進入 AWS 主控台時：開啟 AWS access portal URL → 以第 3 步的使用者登入 → 展開帳號 → 按 **AdministratorAccess**。

> IAM Identity Center 的使用者**只能從 AWS access portal URL 登入**（網址也在第 3 步的邀請信中）。一般的 AWS 主控台登入頁會要求輸入帳號 ID 或別名，那是給 IAM 使用者用的，Identity Center 的使用者名稱與密碼在那裡無法登入。帳號 ID（12 位數字）屬於 AWS 帳號而不是使用者，可以在 access portal 的帳號清單、主控台右上角的帳號選單，或以 `aws sts get-caller-identity` 查到。

### 選項 2：IAM 使用者與存取金鑰

1. 以 root 登入 AWS 主控台，開啟「IAM」→「Users」→「Create user」。
2. 填使用者名稱（例如 `xmd-deployer`），不需要勾選主控台存取 →「Next」。
3. 選「Attach policies directly」→ 勾選 **AdministratorAccess** →「Next」→「Create user」。
4. 點進剛建立的使用者 →「Security credentials」分頁 →「Access keys」→「Create access key」→ 用途選「Command Line Interface (CLI)」→ 勾選確認 →「Next」→「Create access key」。
5. 記下 **Access key ID** 與 **Secret access key**。Secret 只會顯示這一次，可以按「Download .csv file」保存到安全的地方。

> 存取金鑰長期有效：不要提交到 Git、不要貼到聊天或文件中；不再使用時，到同一頁停用並刪除。

---

## 5. 設定 AWS CLI 認證

依第 4 節選擇的選項設定 AWS CLI。

### 選項 1（IAM Identity Center）

```bash
aws configure sso
```

依提示輸入（`<>` 換成第 4 節記下的值）：

```text
SSO session name (Recommended): xmd
SSO start URL [None]: <AWS access portal URL>
SSO region [None]: <IAM Identity Center 所在的區域>
SSO registration scopes [None]: sso:account:access
```

瀏覽器會開啟登入頁，登入後按「Allow access」。回到終端機，選擇要部署的帳號與 `AdministratorAccess`（只有一個時會自動選取），再輸入：

```text
CLI default client Region [None]: ap-northeast-1    # 第 3 節選的區域
CLI default output format [None]: json
CLI profile name [...]: xmd
```

之後在**每個終端機**指定使用這個 profile：

```bash
export AWS_PROFILE=xmd
```

- 在 Dev Container 或遠端主機中執行時，瀏覽器在另一台電腦上，登入後無法回到終端機。請改用 `aws configure sso --use-device-code`，在任何瀏覽器開啟畫面上的網址並輸入代碼。
- 登入狀態會過期（IAM Identity Center 預設 8 小時）。之後執行指令出現 `Token has expired` 或 `The SSO session associated with this profile has expired` 時，重新登入即可：

  ```bash
  aws sso login    # Dev Container 中加上 --use-device-code
  ```

### 選項 2（存取金鑰）

```bash
aws configure
```

```text
AWS Access Key ID [None]: <Access key ID>
AWS Secret Access Key [None]: <Secret access key>
Default region name [None]: ap-northeast-1    # 第 3 節選的區域
Default output format [None]: json
```

金鑰會存在 `~/.aws/credentials`，不在 repository 中。

### 確認目前的身分

```bash
aws sts get-caller-identity
```

輸出中的 `Account` 就是要部署的 AWS 帳號 ID。`Arn` 應該是 `…:assumed-role/AWSReservedSSO_AdministratorAccess_…/<使用者名稱>`（選項 1）或 `…:user/xmd-deployer`（選項 2）；若結尾是 `:root`，表示正在使用 root 的金鑰，請改用第 4 節建立的身分。

> 兩種選項的設定都存在 `~/.aws`。Dev Container 沒有掛載主機的 `~/.aws`，重建 container 後需要重新設定。

---

## 6. 取得 X API 憑證並填入 `.env`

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

## 7. 把 Bearer Token 存進 SSM

部署的服務使用 **Prod** App 的憑證：Worker 每次處理下載工作時，從 SSM Parameter Store 讀取 Prod 的 Bearer Token。這個值不會放進程式碼或 Lambda 環境變數，部署流程也不會建立或修改它。

用腳本把 `.env` 中 Prod 的值存進 SSM（有 `XMD_PROD_X_API_BEARER_TOKEN` 就直接使用，沒有時以 Prod 的 Consumer Key 與 Secret 向 X 換取；token 不會顯示在畫面上）：

```bash
scripts/put-bearer-token.sh
```

確認已建立（只顯示版本，不顯示內容）：

```bash
aws ssm get-parameter \
  --name /x-media-downloader/x-api-bearer-token \
  --query Parameter.Version
```

- 要使用其他參數名稱時，部署時以參數 `BearerTokenParameterName` 指定（**不含**開頭的 `/`，例如 `my-app/x-token`），腳本則以環境變數 `BEARER_TOKEN_PARAMETER=/my-app/x-token` 指定（含開頭的 `/`）。
- 也可以先跳過這一步，等部署完成、設定好管理員之後，在 Web 的「管理後台 → 憑證管理」輸入 Bearer Token；在這之前建立的下載工作會失敗。

---

## 8. 部署

確認已設定 `AWS_REGION`、`AWS_DEFAULT_REGION`（第 3 節）與 AWS 認證（第 5 節），然後在 repository 根目錄執行：

```bash
scripts/deploy.sh
```

腳本會依序：

1. `sam build`：以 `Makefile` 與 uv 依 `uv.lock` 建置 4 個 Lambda 的 arm64 套件。
2. `sam deploy`：建立 change set 並列出變更內容，**詢問是否部署時輸入 `y`**。建置產物放在 SAM 自動建立的 bucket（stack `aws-sam-cli-managed-default`）。
3. 依 stack 輸出產生 `web/config.json`（Cognito 登入網址與 app client ID，不含祕密）。
4. 把 `web/` 同步到網頁 bucket，並清除 CloudFront 快取。
5. 印出 Web 網址。

第一次部署會建立 CloudFront distribution 等資源，約需 10～20 分鐘；之後的部署通常幾分鐘內完成。忘記 Web 網址時，可以查詢 stack 的輸出：

```bash
aws cloudformation describe-stacks \
  --stack-name x-media-downloader \
  --query "Stacks[0].Outputs" \
  --output table
```

### 覆寫部署參數

`template.yaml` 的參數（每日工作上限、寄信額度、Cognito 網域前綴等，完整列表見 [README 的參數表](../README.md#部署參數)）都有預設值。要修改時，加上 `--parameter-overrides`：

```bash
scripts/deploy.sh --parameter-overrides "AuthDomainPrefix=my-xmd DailyJobLimit=30"
```

- 只有列出的參數會改變；**沒有列出的參數沿用上一次部署的值**（第一次部署時為預設值）。之後的部署不需要每次都帶上相同的參數。
- 要改回預設值時，必須明確寫出預設值，例如 `DailyJobLimit=20`。
- 也可以加上 `--guided`，以互動方式設定參數；若選擇把設定存進 `samconfig.toml`，會修改 repository 中的檔案，請留意是否要提交。

---

## 9. 設定第一位管理員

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
6. （建議）按「新增 Passkey」，改用 Face ID、Touch ID 或裝置螢幕鎖登入。

之後的使用者請在「管理後台 → 邀請管理 → 新增邀請」邀請。每天可寄出的信件數量有上限（預設 50 封），超過時邀請會自動排到隔天寄出。

使用者也可以在 Web 的登入畫面按「申請邀請」自行申請。申請會以「待核准」列在「管理後台 → 邀請管理」，按「核准」才會寄出邀請信，按「拒絕」則不寄信。同一個 IP 每小時最多申請 3 次、每天最多接受 20 件申請，可用部署參數 `InvitationRequestsPerIpPerHour`、`InvitationRequestDailyLimit` 調整（見 [README 的參數表](../README.md#部署參數)）。

如果第 7 節沒有先存入 Bearer Token，現在到「管理後台 → 憑證管理」按「設定 token」輸入。

---

## 10. 確認服務正常

1. 以管理員登入 Web 介面。
2. 在「新增下載」貼上一則含照片或影片的公開推文網址，按「開始下載」。
3. 幾秒後工作狀態變為「已完成」，下方出現 Gallery（推文中的照片與影片縮圖）。
4. 按「全部下載（zip）」，等待打包完成後瀏覽器會開始下載 zip。解壓縮後確認檔案為原始畫質。
5. 到「管理後台 → 用量總覽」，確認今天的下載工作數量增加了 1。

如果任何一步失敗，見第 12 節。

---

## 11. 日常維運

### 11.1 更新程式

取得新版程式碼後再部署一次：

```bash
git pull
scripts/deploy.sh
```

沒有變更時 `sam deploy` 會顯示「No changes to deploy」並結束。

### 11.2 修改部署參數

```bash
scripts/deploy.sh --parameter-overrides "DailyJobLimit=30"
```

只會改列出的參數，其餘沿用上一次部署的值（見第 8 節）。

### 11.3 更換 X API 憑證

- **部署的服務（Prod）**：在「管理後台 → 憑證管理」按「更換 token」輸入新的 Bearer Token；或更新 `.env` 中 Prod 的值後執行 `scripts/put-bearer-token.sh`。下一個下載工作就會使用新值。
- **本機 CLI**：直接修改 `.env` 中對應環境的值。

### 11.4 查看 log

每個 Lambda 的 log 在 CloudWatch Logs 的 log group `/aws/lambda/x-media-downloader-<函式名稱>-<亂數>`，每行都是 JSON（中文不跳脫），包含 `level`、`logger`、`message`、`aws_request_id`，以及 `job_id`、`selection_id`、`user` 等欄位。

在 AWS 主控台的 **CloudWatch → Logs Insights** 選擇 Worker 的 log group，查詢最近的錯誤：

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

要看更詳細的 log，以 `--parameter-overrides "LogLevel=DEBUG"` 重新部署；看完後以 `LogLevel=INFO` 改回來。

### 11.5 更新工具版本

更新 SAM CLI 時，一併更新 `.devcontainer/devcontainer.json` 中的版本，讓 Dev Container 與文件一致。

---

## 12. 疑難排解

### 12.1 本機的 AWS 認證

| 症狀 | 原因與處理 |
| --- | --- |
| `Unable to locate credentials` | 這個終端機沒有設定 `AWS_PROFILE`（選項 1），或 Dev Container 重建後 `~/.aws` 被清空。執行 `export AWS_PROFILE=xmd`，或依第 5 節重新設定。 |
| `Token has expired and refresh failed`、`The SSO session associated with this profile has expired` | IAM Identity Center 的登入狀態過期。執行 `aws sso login`（Dev Container 中加上 `--use-device-code`）。 |
| `aws configure sso` 在瀏覽器登入後，終端機一直停在等待 | 在 Dev Container 或遠端主機中執行，瀏覽器無法回到終端機。改用 `aws configure sso --use-device-code`。 |
| 登入 AWS access portal 後看不到任何帳號 | 還沒把使用者與 permission set 指派到帳號，依第 4 節選項 1 的第 5 步指派。 |
| 登入頁要求輸入帳號 ID（Account ID）或別名 | 開到的是 IAM 使用者的登入頁。IAM Identity Center 的使用者要從 AWS access portal URL 登入（第 4 節選項 1 第 6 步記下的網址，也在邀請信中）。 |
| 執行腳本或部署時出現 `... is not authorized to perform: <動作>` | 第 4 節建立的身分權限不足。確認 permission set 或 IAM 使用者附加了 `AdministratorAccess`。 |
| `aws sts get-caller-identity` 的 `Arn` 結尾是 `:root` | 正在使用 root 的存取金鑰。改用第 4 節建立的身分，並到 root 的「Security credentials」刪除 root 的存取金鑰。 |

### 12.2 部署（CloudFormation）

失敗原因可在 AWS 主控台的 CloudFormation → stack → **Events**（事件）找到，或執行：

```bash
aws cloudformation describe-stack-events \
  --stack-name x-media-downloader \
  --query "reverse(StackEvents[?contains(ResourceStatus, 'FAILED') && ResourceStatusReason!='Resource creation cancelled'])[].[LogicalResourceId, ResourceStatusReason]" \
  --output table
```

最上面那一列就是最先失敗的資源，通常就是根本原因。其他資源只會顯示「Resource creation cancelled」（被連帶取消），這個指令已經過濾掉。

| 症狀 | 原因與處理 |
| --- | --- |
| `sam build` 失敗 | 確認 `uv --version` 為 0.12 以上，並可以連線到 PyPI。 |
| Cognito 網域已被使用（`UserPoolDomain` 失敗） | 預設前綴 `xmd-<帳號 ID>` 已被同一帳號的其他 stack 使用。以參數 `AuthDomainPrefix` 指定其他前綴（小寫英數字與 `-`）。 |
| stack 狀態為 `ROLLBACK_COMPLETE` | 第一次部署失敗後，stack 無法直接更新，必須先刪除。修正原因後執行 `aws cloudformation delete-stack --stack-name x-media-downloader`，等刪除完成後重新部署。 |
| `UPDATE_ROLLBACK_COMPLETE` | 更新失敗並已還原成上一版，服務仍可使用。修正原因後重新部署即可。 |

### 12.3 Web 與下載

| 症狀 | 原因與處理 |
| --- | --- |
| 部署後網頁仍是舊版 | CloudFront 清除快取需要幾分鐘；或瀏覽器快取，強制重新整理（Ctrl/Cmd + Shift + R）。 |
| 加到主畫面的網頁 App 打開後一片空白，用瀏覽器打開卻正常 | 網頁 App 沿用了更新前快取的舊檔案（0.3.1 以前的部署沒有設定 `Cache-Control`）。刪除主畫面的圖示後，從瀏覽器重新加入即可；0.3.1 起每次打開都會確認是否有新版。 |
| 登入時出現 `redirect_mismatch` | 不是從 CloudFront 網址開啟。若使用自訂網域，以參數 `ExtraCallbackUrl` 加入該網址（結尾需有 `/`）。 |
| 下載工作一開始就失敗：「發生未預期的錯誤」 | 多半是找不到 Bearer Token。確認第 7 節的 SSM 參數存在、名稱與 `BearerTokenParameterName` 一致，或在管理後台的憑證管理設定。Worker 的 log 會出現 `ParameterNotFound`。 |
| 下載工作失敗，訊息含 `HTTP 401` | SSM 中的 Bearer Token 無效或已重新產生，依 11.3 更換。 |
| `scripts/put-bearer-token.sh`：「X 拒絕了 Prod 的 Consumer Key 與 Secret」 | `.env` 中 Prod 的 API Key 或 API Key Secret 不正確，或已在 X Developer Console 重新產生。 |
| CLI：「缺少 X API 憑證（XMD_ENV=dev）」 | `.env` 中 Dev 那一組沒有填值；填入 Dev 的憑證，或以 `--env prod` 改用 Prod。 |
| 下載工作失敗，訊息含 `HTTP 429` | 超過 X API 方案的速率或用量限制，稍後再試或調整方案。 |
| 部分檔案「無法下載」 | 推文在建立工作後被刪除或設為不公開，其餘檔案仍會打包。 |
| 查詢工作時出現「媒體清單已過期」 | 超過保留天數（`ArchiveRetentionDays`，預設 1 天），請重新建立下載工作。 |
| 收不到邀請信 | 檢查垃圾郵件；到「管理後台 → 邀請管理」確認是否因每日寄信額度用完而排程到隔天。自己在登入畫面申請的，要等管理員核准後才會寄出。 |
| 申請邀請時出現「申請次數太多」或「今天的申請名額已滿」 | 同一個 IP 每小時與整個服務每天的申請數量有上限（`InvitationRequestsPerIpPerHour`、`InvitationRequestDailyLimit`）。稍後再試，或由管理員直接邀請。 |
| 無法新增 Passkey | Passkey 綁定在 Cognito 的登入網域；請使用支援 Passkey 的瀏覽器與裝置，並從 Web 介面的「新增 Passkey」進入。 |
| 操作時出現「請透過網站使用這個服務」（HTTP 403） | API 只接受經由 CloudFront 轉送的請求。剛部署完、CloudFront 還在更新時（約數分鐘）也會出現，稍後重新整理即可；直接呼叫 API Gateway 的網址（`ApiUrl`）會被拒絕，請改用 Web 網址的 `/api`。 |

---

## 13. 移除所有資源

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

4. （選用）SAM 自動建立的 `aws-sam-cli-managed-default` stack 與其 bucket 可以保留給其他 SAM 專案使用；不需要時先清空 bucket 再刪除 stack。
5. （選用）不再需要第 4 節建立的身分時：選項 1 在 IAM Identity Center 移除帳號指派與使用者；選項 2 刪除 IAM 使用者的存取金鑰與使用者本身。
