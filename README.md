# x-media-downloader

下載 X（原 Twitter）貼文中**最高畫質**的照片與影片。

- Python 3.14、`httpx.AsyncClient` 非同步並行下載
- 透過 **X 官方 REST API v2**（App-only Bearer Token）取得推文
- Provider 架構：推文來源與下載流程解耦，方便日後擴充
- **第一版：CLI**（`xmd`）
- **第二版：AWS Lambda（Serverless）+ Web 介面**，先把推文的媒體網址存成 JSON 清單並在 Gallery 顯示，使用者挑選後才下載、打包成 zip 並提供限時下載連結
- Web 介面採用 **LeoKit Design System**，以 **Cognito 邀請制登入**（密碼或 passkey），每人每日有下載工作上限
- 管理員有獨立的**管理後台**：邀請使用者（寄信額度用完時自動排到隔天寄送）、管理帳號、查看用量、更換 X API Bearer Token
- **XMDLogger**：以正體中文輸出 log，terminal 為易讀文字、CloudWatch 為可查詢的 JSON

## 畫質選擇規則

| 媒體 | 規則 |
| --- | --- |
| 照片 | 改寫網址查詢參數為 `name=orig`，例如 `?format=jpg&name=small` → `?format=jpg&name=orig`；`.../ABC.jpg` 形式的網址也會轉成 `.../ABC?format=jpg&name=orig` |
| 影片 | 從 `variants` 中挑選**位元率最高**的 `video/mp4` 版本；位元率相同或缺漏時以網址中的解析度決定；HLS 播放清單（`.m3u8`）不採用 |
| GIF 動畫 | X 實際以 MP4 提供，依影片規則下載並存成 `.mp4` |

## 需求

- X API v2 的 **Bearer Token**（需在 [X Developer Console](https://developer.x.com/) 建立 App；讀取推文需付費方案）
- 以 App-only 認證只能讀取**公開**推文

關於認證方式：X API v2 支援 OAuth 2.0 App-Only（Bearer Token）、OAuth 2.0 Authorization Code + PKCE 與 OAuth 1.0a。官方文件說明 Bearer Token 用於讀取公開資料（例如 `GET /2/tweets`）；OAuth 2.0 PKCE 則是「代表使用者」操作（私訊、非公開指標等）的建議方式，OAuth 1.0a 列為舊版做法。本專案只讀取公開貼文的媒體，因此使用 App-only。Developer Console 建議的 OAuth 2.0 指的是 App 的「User authentication settings」，不需要設定。

## 開發環境

### Dev Container（建議）

以 VS Code 開啟專案，執行「Dev Containers: Reopen in Container」。容器包含：

- Python 3.14、uv
- AWS CLI、AWS SAM CLI（第二版部署用）
- Node.js 26（更新 LeoKit 用）
- 建立後自動執行 `uv sync --locked --all-extras`

### 本機環境

需要 [uv](https://docs.astral.sh/uv/)（會自動安裝 Python 3.14）：

```bash
uv sync --all-extras
```

## 第一版：CLI

```bash
cp .env.example .env   # 填入 Dev（與 Prod）App 的 X API 憑證

# 下載一則推文
uv run xmd download https://x.com/someone/status/1234567890123456789

# 一次下載多則（網址或 ID 皆可），指定輸出目錄
uv run xmd download 1234567890123456789 https://x.com/a/status/42 -o ~/Pictures/x

# 一併下載被引用推文的媒體
uv run xmd download https://x.com/someone/status/1234567890123456789 --include-quoted

# 改用 Prod App 的憑證（預設為 XMD_ENV 或 dev）
uv run xmd download 1234567890123456789 --env prod

# 從 urls.json 讀取要下載的推文
cp urls.example.json urls.json   # 編輯 urls 陣列
uv run xmd download -i urls.json
uv run xmd download -i urls.json --include-quoted
```

`urls.json` 只包含 `urls` 陣列，也就是後端 `POST /api/jobs` body 中的 `urls` 欄位；同一份檔案可以給 CLI 在本機下載，也可以直接送給已部署的 API（例如 `curl -d @urls.json`，此時 `include_quoted` 為預設的 `false`）：

```json
{
  "urls": [
    "https://x.com/someone/status/1234567890123456789",
    "https://twitter.com/another/status/9876543210987654321/photo/1",
    "1111111111111111111"
  ]
}
```

- `urls`：必填，至少一個字串；每個是推文網址（`x.com`、`twitter.com` 及其子網域）或數字 ID。重複的推文只下載一次。
- 檔案不能有 `urls` 以外的欄位；是否下載被引用推文的媒體由 `--include-quoted` 決定，寫在檔案裡的 `include_quoted` 會被拒絕。
- 可以同時在命令列加上其他網址：檔案中的在前、命令列的在後。
- 格式不正確時以結束代碼 `2` 結束並說明原因（例如「請提供至少一個推文網址（urls）」，與 API 的 `400` 回應相同）。
- CLI 沒有推文數量上限；送給 API 時每個工作最多 20 則。`urls.json` 已列在 `.gitignore`，範本為 `urls.example.json`。

輸出範例：

```text
正在下載 1 則推文到 downloads
已儲存 someone/1234567890123456789/image_1.jpg
已儲存 someone/1234567890123456789/video_2.mp4

完成：已儲存 2、已略過 0、失敗 0。
```

在 terminal 中執行時，下載期間會以 Rich 顯示進度條：上方為總進度（已完成的檔案數與百分比；取得推文期間以動畫表示），下方列出正在下載的檔案（最多等於並行數），各自顯示百分比、大小、速度與剩餘時間。完成的檔案與 log 照常印在進度條上方，下載結束後進度條會清除：

```text
已儲存 someone/1234567890123456789/image_1.jpg
總進度                           ━━━━━━━━━━━━━━━━━━━━━━╸━━━━━━━━━━━━━━━━━━━━━━  50% 1/2
…1234567890123456789/video_2.mp4 ━━━━━━━━━━━━━━━━━━━╸━━━━━━━━━━━━━━━━━━━━━━━━━  45% 12.2/27.0 MB 3.2 MB/s 0:00:05
```

- stdout 或 stderr 被導向檔案或 pipe 時自動不顯示進度條，輸出與先前相同；在 terminal 中也可以用 `--no-progress` 關閉。
- 檔案大小取自 CDN 回應的 `Content-Length`；沒有時只顯示已下載的大小。重試時該檔案的進度從 0 重新開始。
- 檔案路徑太長時省略開頭，保留推文 ID 與檔名。

檔案存放規則為 `{XMD_OUTPUT_DIR}/{screen_name}/{tweet_id}/{類型}_{n}.{ext}`：每則推文一個資料夾；類型為 `image`（照片）、`video`（影片）或 `gif`（GIF，存成 mp4）；`n` 為媒體在推文中的順序（從 1 起算），因此同一則推文的檔名不會重複，排序也與推文一致。例如：

```text
downloads/alice/1234567890/image_1.jpg
downloads/alice/1234567890/image_2.jpg
downloads/alice/1234567890/video_3.mp4
downloads/bob/9876543210/gif_1.mp4
```

網頁版的 zip 也使用相同的路徑（不含 `downloads/`）。

| 選項 | 說明 |
| --- | --- |
| `-i, --input` | 從 JSON 檔讀取推文網址，格式為 `{"urls": [...]}`（見 `urls.example.json`） |
| `-o, --output` | 輸出目錄（預設 `XMD_OUTPUT_DIR` 或 `downloads`） |
| `--include-quoted` | 一併下載被引用推文的媒體，存放在原作者與原推文的資料夾 |
| `--overwrite` | 覆寫已存在的檔案（預設略過） |
| `-c, --concurrency` | 同時下載數量（預設 `XMD_CONCURRENCY` 或 4） |
| `-e, --env` | 使用哪一組 X API 憑證：`dev` 或 `prod`（預設 `XMD_ENV` 或 `dev`） |
| `--env-file` | 改用指定的設定檔，取代 `./.env` |
| `-v, --verbose` | log 加上除錯訊息（每個請求與檔案的細節） |
| `--no-progress` | 不顯示進度條（輸出不是 terminal 時會自動關閉） |

結束代碼：`0` 全部成功（含略過已存在的檔案）、`1` 有推文或檔案失敗、`2` 參數或設定錯誤。

### CLI 設定

設定來源優先順序：CLI 選項 > 環境變數 > `.env`；留空的值視為未設定。

**X API 憑證**：Dev 與 Prod 各一組，對應 X Developer Console 中兩個環境的 App（「Keys and tokens」頁面的 API Key、API Key Secret 與 Bearer Token）。本機以 CLI 測試時用 Dev（預設）；部署到 Lambda 的服務使用 Prod，Lambda 從 SSM 讀取 Prod 的 Bearer Token（可用 `scripts/put-bearer-token.sh` 把 `.env` 中 Prod 的值存進 SSM，見 [部署指南](docs/DEPLOY.md#3-把-x-api-bearer-token-存進-ssm)）。

| 環境變數 | 預設值 | 說明 |
| --- | --- | --- |
| `XMD_ENV` | `dev` | 使用哪一組憑證：`dev` 或 `prod`（不分大小寫） |
| `XMD_DEV_X_API_CONSUMER_KEY` / `XMD_DEV_X_API_CONSUMER_SECRET` | 空白 | Dev App 的 Consumer Key 與 Secret |
| `XMD_DEV_X_API_BEARER_TOKEN` | 空白 | Dev App 的 Bearer Token |
| `XMD_PROD_X_API_CONSUMER_KEY` / `XMD_PROD_X_API_CONSUMER_SECRET` | 空白 | Prod App 的 Consumer Key 與 Secret |
| `XMD_PROD_X_API_BEARER_TOKEN` | 空白 | Prod App 的 Bearer Token |
| `XMD_X_API_BEARER_TOKEN` | 空白 | 直接指定 Bearer Token；有值時優先使用，不看 `XMD_ENV` |
| `XMD_OUTPUT_DIR` | `downloads` | 輸出目錄 |
| `XMD_CONCURRENCY` | `4` | 同時下載數量（1～32） |
| `XMD_TIMEOUT` | `30` | HTTP 逾時秒數 |
| `XMD_RETRIES` | `2` | 下載遇到網路錯誤、HTTP 429/5xx 時的重試次數（0～10） |
| `XMD_LOG_LEVEL` | `INFO` | log 最低等級：`DEBUG`、`INFO`、`WARNING`、`ERROR`（不分大小寫） |
| `XMD_LOG_FORMAT` | `auto` | `auto`（Lambda 用 JSON、其餘用文字）、`text` 或 `json` |

每一組憑證填 Bearer Token，或 Consumer Key 與 Secret 其中一種即可：有 Bearer Token 時直接使用；只有 Consumer Key 與 Secret 時，執行時先向 X 的 `POST /oauth2/token`（OAuth 2.0 client credentials）換取 Bearer Token。log 只會記錄用的是哪一組設定（例如 `XMD_DEV_X_API_BEARER_TOKEN`），不會記錄憑證本身。

## 第二版：AWS Lambda + Web 介面

### 架構

```mermaid
flowchart LR
    Browser["瀏覽器<br/>web/"] -->|"登入（Code + PKCE）"| Cognito["Cognito<br/>managed login<br/>密碼／passkey"]
    Browser -->|HTTPS| CF["CloudFront"]
    CF -->|"/*"| WebBucket[("S3<br/>靜態網頁")]
    CF -->|"/api/*（ID token）"| APIGW["API Gateway REST API<br/>Cognito authorizer"]
    APIGW -.->|驗證 token| Cognito
    APIGW --> ApiFn["API Lambda"]
    ApiFn -->|每人每日配額| Usage[("DynamoDB<br/>每日用量（TTL）")]
    ApiFn -->|建立／查詢工作| DDB[("DynamoDB<br/>下載工作（TTL）")]
    ApiFn -->|非同步呼叫| WorkerFn["Worker Lambda"]
    WorkerFn -->|Bearer Token| SSM["SSM Parameter Store"]
    WorkerFn -->|GET /2/tweets| XAPI["X API v2"]
    WorkerFn -->|"按下下載時下載媒體"| CDN["X 媒體 CDN"]
    WorkerFn -->|"媒體清單 JSON；按下下載時上傳 zip"| Archive[("S3<br/>媒體清單與 zip（lifecycle 1 天）")]
    ApiFn -->|讀取媒體清單| Archive
    WorkerFn -->|更新狀態| DDB
    ApiFn -.->|presigned URL| Archive
    ApiFn -->|"邀請（管理後台）"| Invites[("DynamoDB<br/>邀請（TTL）")]
    ApiFn -->|"建立帳號、管理使用者"| Cognito
    ApiFn -.->|"更換 Bearer Token（管理後台）"| SSM
    Cognito -->|寄信前| MessageFn["自訂訊息 Lambda<br/>附網址的邀請信"]
    MessageFn -->|記錄寄信數量| Usage
    Schedule["EventBridge<br/>每小時"] --> SenderFn["排程寄送 Lambda"]
    SenderFn -->|到期的邀請| Invites
    SenderFn -->|AdminCreateUser| Cognito
```

流程：

1. 使用者在 Cognito managed login 以密碼或 passkey 登入，Web 介面以 Authorization Code + PKCE 取得 token；之後每個 API 請求都在 `Authorization` 標頭帶上 ID token，由 API Gateway 的 Cognito authorizer 驗證。
2. Web 介面送出 `POST /api/jobs`，API Lambda 先扣除使用者今天的配額，再建立工作（DynamoDB）並**非同步**呼叫 Worker Lambda，立即回應工作 ID。
3. Worker Lambda 從 SSM 讀取 Bearer Token，透過 X API 取得推文，重用第一版的畫質選擇（`service.run_plan`）找出每個媒體最高畫質的網址，存成**媒體清單** JSON（`manifests/<工作 ID>.json`）後更新工作狀態。這時**還沒有下載任何媒體**。
4. Web 介面輪詢 `GET /api/jobs/{job_id}`（間隔 2 秒起逐步拉長到 10 秒）；完成後 API 讀取媒體清單一併回傳，Web 介面顯示 **Gallery**：縮圖網格（照片、影片、GIF），可以勾選要下載的檔案，或「全部下載（zip）」。每位使用者只能查詢自己的工作。
5. 使用者按下「全部下載」或「下載選取的 N 個」時，Web 介面才送出 `POST /api/jobs/{job_id}/selections`（全部下載時為所有檔案）。Worker 從媒體清單取得這些檔案的網址，重用第一版的下載器（`service.run_tasks`）從 X 的 CDN 下載，打包成 zip（`archives/`）；下載失敗的檔案會略過並列出，全部失敗時才算失敗。Worker 最多每 2 秒把進度寫進打包紀錄，Web 介面輪詢時顯示進度條與已下載的檔案數，輪詢到完成後自動開始下載。同一組檔案只會打包一次，之後再按直接沿用。

邀請使用者（管理員）：

1. 管理員在管理後台的「邀請管理」輸入電子郵件，API Lambda 以 Cognito `AdminCreateUser` 建立帳號，Cognito 寄出邀請信；已經有帳號但還沒完成首次登入的人會重寄邀請信（產生新的臨時密碼）。
2. Cognito 寄信前會呼叫自訂訊息 Lambda：它把邀請信換成附上登入網址的中文信件，並記錄今天寄出的信件數量（邀請信、驗證碼、忘記密碼的信都算在內）。
3. Cognito 內建的寄信功能每個 AWS 帳號每天最多 50 封。寄信前先確認今天的額度，**額度用完時把其餘的邀請排到隔天（台灣時間零點）之後寄送**；排程 Lambda 每小時執行一次，依邀請的先後順序寄出到期的邀請，額度再次用完時其餘的繼續排程。
4. Cognito 的額度何時重置沒有公開說明；若本地計數還有額度、Cognito 卻回報已用完，會在一小時後重試，直到寄出為止。

| 項目 | 設計 |
| --- | --- |
| 部署 | AWS SAM（`template.yaml`），以 Makefile + uv 依 `uv.lock` 建置 |
| Lambda | Python 3.14、arm64（Graviton） |
| 登入 | Cognito User Pool（Essentials 方案）邀請制：只有管理員能建立帳號；以密碼或 passkey 登入，最長維持 30 天 |
| 管理後台 | `admins` 群組的使用者可以使用：邀請管理（一次最多 10 位，寄信額度用完時排到隔天自動寄送）、使用者管理、用量總覽、憑證管理 |
| 用量限制 | 每人每日 20 個下載工作（`Asia/Taipei` 零點重置，超過回應 `429`）；整個 API 另有每秒 5 次、瞬間 10 次的流量上限 |
| 單次上限 | 每個工作最多 20 則推文 |
| 保留期限 | 媒體清單、zip 檔與工作紀錄保留 1 天；zip 下載連結有效 1 小時（每次查詢會重新簽發） |
| Gallery 縮圖 | 直接從 X 的 CDN（`pbs.twimg.com`）載入：照片使用 `name=small`，影片與 GIF 使用 X API 的預覽圖 |
| 逾時 | Worker 最長 15 分鐘；超過 16 分鐘仍未完成的工作會回報逾時 |

### 部署

> 完整的手把手步驟（事前準備、GitHub Actions 設定、第一位管理員、日常維運、疑難排解與移除）見 **[docs/DEPLOY.md](docs/DEPLOY.md)**；以下為摘要。

合併到 `main` 後會由 GitHub Actions 自動部署（見下方的「自動部署（GitHub Actions CD）」）；以下是在本機手動部署的步驟，第一次設定 Bearer Token 與管理員時也會用到。

前置作業：已設定 AWS 認證（`aws configure` 或 SSO），並安裝 AWS CLI 與 SAM CLI（Dev Container 已內建）。

1. 把 X API Bearer Token 存到 SSM Parameter Store（SecureString）：

   ```bash
   aws ssm put-parameter \
     --name /x-media-downloader/x-api-bearer-token \
     --type SecureString \
     --value '<你的 Bearer Token>'
   ```

2. 建置並部署（第一次加上 `--guided` 以選擇區域等設定）：

   ```bash
   scripts/deploy.sh --guided
   ```

   腳本會依序執行 `sam build`、`sam deploy`，依 stack 輸出產生 `web/config.json`（Cognito 登入網址與 app client ID，不含祕密），再把 `web/` 同步到 S3 並清除 CloudFront 快取，最後印出 Web 網址。

   Cognito 登入頁使用前綴網域 `xmd-<帳號 ID>.auth.<區域>.amazoncognito.com`；同一個帳號與區域要部署第二份 stack 時，請以 `AuthDomainPrefix` 指定其他前綴。

3. 設定第一位管理員（只需要做一次）：

   ```bash
   scripts/invite-user.sh you@example.com   # 邀請自己，收信後完成首次登入
   scripts/add-admin.sh you@example.com     # 加入 admins 群組
   ```

   重新登入 Web 介面後，頁首會出現「管理後台」。

4. 之後在管理後台的「邀請管理」邀請使用者即可：邀請信會附上臨時密碼與登入網址。使用者首次登入時設定新密碼，之後可以按「新增 passkey」，改用 Face ID、Touch ID 等方式登入。臨時密碼 7 天內有效，過期時在邀請清單按「重新寄送」。

可在部署時覆寫的參數（`sam deploy --parameter-overrides`）：

| 參數 | 預設值 | 說明 |
| --- | --- | --- |
| `BearerTokenParameterName` | `x-media-downloader/x-api-bearer-token` | SSM 參數名稱（不含開頭的 `/`） |
| `AuthDomainPrefix` | 空白（`xmd-<帳號 ID>`） | Cognito 登入頁的前綴網域，同一區域內不可重複 |
| `ExtraCallbackUrl` | 空白 | 額外允許的登入回呼網址，例如 CloudFront 的自訂網域 `https://dl.example.com/` |
| `DailyJobLimit` | `20` | 每位使用者每天可建立的下載工作數量 |
| `QuotaTimezone` | `Asia/Taipei` | 每日配額與寄信額度的時區，每天零點重置 |
| `EmailDailyLimit` | `50` | Cognito 每天可以寄出的信件數量；調低可保留額度給忘記密碼等信件 |
| `ApiRateLimit` / `ApiBurstLimit` | `5` / `10` | 整個 API 的每秒請求數與瞬間請求數上限（所有使用者共用） |
| `MaxTweetsPerJob` | `20` | 每個工作最多推文數 |
| `ArchiveRetentionDays` | `1` | 媒體清單、zip 檔與工作紀錄保留天數 |
| `DownloadUrlExpiresSeconds` | `3600` | 下載連結有效秒數 |
| `WorkerMemorySize` | `1024` | Worker 記憶體（MB） |
| `WorkerEphemeralStorageSize` | `2048` | Worker `/tmp` 空間（MB），需容納一次下載的所有媒體 |
| `LogLevel` | `INFO` | 寫到 CloudWatch Logs 的最低等級 |

### 自動部署（GitHub Actions CD）

`.github/workflows/cd.yml`：push 到 `main`（例如合併 Pull Request）時，先跑完 CI（`ci.yml`），通過後在 GitHub Environment `production` 執行 `scripts/deploy.sh`（`SAM_CONFIG_ENV=ci`：不需確認 change set，沒有變更也不算失敗），完成後在 Environment 顯示 Web 網址。也可以在 Actions 頁面手動執行（Run workflow）。同一時間只部署一次，後來的部署排隊等候。

GitHub Actions 以 **OIDC** 取得暫時的 AWS 憑證，GitHub 上不存放任何 AWS 金鑰。第一次設定：

1. 依上方手動部署的步驟 1 建立 Bearer Token 的 SSM 參數（CD 不會碰這個值，之後可在管理後台更換）。
2. 用有 IAM 管理權限的 AWS 憑證執行一次 bootstrap（每個帳號與區域一次）：

   ```bash
   scripts/bootstrap-cd.sh ap-northeast-1
   ```

   會以 `deploy/cd-bootstrap.yaml` 建立 stack `xmd-github-cd`：

   - **GitHub 的 OIDC provider**：帳號已經有時沿用。
   - **GitHub Actions 部署角色**：只有 `leoho0722/x-media-downloader` 在 `production` Environment 執行的 job 能取得。只能對 `x-media-downloader` stack 建立與執行 change set、上傳建置產物、同步網頁 bucket 與清除 CloudFront 快取。
   - **CloudFormation 執行角色**：只有 CloudFormation 能取得，用來建立 `template.yaml` 的資源；IAM、Lambda、DynamoDB、S3、EventBridge、SSM 的權限限縮在這個 stack 建立的資源名稱。
   - **SAM 建置產物 bucket**：30 天後自動刪除。

   要用於其他 repository、Environment 或 stack 名稱時，以環境變數 `GITHUB_REPOSITORY`、`GITHUB_ENVIRONMENT`、`STACK_NAME` 指定。

3. 在 GitHub repository 的 **Settings → Environments** 建立 `production`，把腳本印出的值設為這個 Environment 的變數（Variables，不是 Secrets）：

   | 變數 | 說明 |
   | --- | --- |
   | `AWS_REGION` | 部署的區域 |
   | `AWS_DEPLOY_ROLE_ARN` | GitHub Actions 部署角色 |
   | `AWS_CFN_EXECUTION_ROLE_ARN` | CloudFormation 執行角色 |
   | `SAM_ARTIFACTS_BUCKET` | SAM 建置產物 bucket |
   | `SAM_PARAMETER_OVERRIDES`（選填） | 覆寫上表的參數，例如 `AuthDomainPrefix=my-xmd EmailDailyLimit=40` |
   | `STACK_NAME`（選填） | 預設 `x-media-downloader`；需與 bootstrap 時相同 |

   建議在 Environment 設定 **Deployment branches** 只允許 `main`；需要人工核准時加上 **Required reviewers**。

4. 合併到 `main` 或手動執行 CD 即會部署。第一次部署完成後，再依手動部署的步驟 3 設定第一位管理員。

注意：

- 還沒設定上述變數時，CD 會略過部署並留下警告；只設定了一部分則會失敗。
- `SAM_PARAMETER_OVERRIDES` 沒有列出的參數一律使用預設值（CloudFormation 不會沿用先前手動部署時的值），請把需要的參數都列上。
- `template.yaml` 使用新的 AWS 服務時，要在 `deploy/cd-bootstrap.yaml` 的 CloudFormation 執行角色加上對應權限，再重新執行 `scripts/bootstrap-cd.sh`。
- 能 push 到 `main` 的人就能部署（包括修改 Lambda 的 IAM 角色），請以 branch protection 保護 `main`。

### Web 介面（LeoKit Design System）

`web/` 以 [LeoKit](https://github.com/leoho0722/LeoKit) 的 Web 實作組成，沒有打包工具，也沒有其他前端相依：

- `web/vendor/leokit/`：LeoKit **v0.1.0**（目前最新版）的建置產物：`tokens.css`（語意 token）、`leokit.css`（`.lk-*` 元件樣式）、`leokit.iife.js`（`window.LeoKit` 元件工廠）。
- 畫面全部由 LeoKit 元件組成：`AppBar`、`Card`、`EmptyState`、`Tip`、`TextField`、`Checkbox`、`Button`、`Spinner`、`Badge`、`Progress`、`Banner`、`List`／`ListRow`；管理後台另外使用 `Table`、`Chip`、`Tabs`、`Combobox`、`Dialog`。
- 檔案：`auth.js`（登入）、`common.js`（API 呼叫、欄位、對話框等共用工具）、`admin.js`（管理後台）、`app.js`（下載頁、Gallery、登入畫面與路由）。
- **Gallery**：工作完成後依媒體清單以縮圖網格列出所有檔案（影片與 GIF 標示種類與長度，縮圖載入失敗時改顯示種類）。每個縮圖都是可切換的按鈕（`aria-pressed`，鍵盤也能勾選），有「全選」與「取消全選」。沒有勾選時「全部下載（zip）」是主要按鈕；勾選後改由「下載選取的 N 個」擔任主要按鈕，畫面上只有一個主要按鈕。按下後才請後端下載並打包 zip，打包期間按鈕顯示載入狀態，另一個下載按鈕暫時停用，下方顯示進度條：下載中為百分比與「已下載 3/10 個檔案」，Worker 還沒開始或正在打包 zip 時改為不確定的進度條（超過 1 秒才顯示，已打包過的檔案組不會閃現）；部分檔案下載失敗時以警告列出。
- 主題跟隨系統的淺色／深色設定；深色主題的卡片改用 flat（LeoKit Card 規範）。
- 依 LeoKit 規範處理：欄位錯誤態（紅框加圖示加文字，焦點移到錯誤欄位）、狀態以圖示加文字的 `Badge` 表達、超過 1 秒才顯示進度條、畫面上只保留一個主要按鈕。

登入（`web/auth.js`）：

- 以 Authorization Code + PKCE（S256）導向 Cognito managed login（正體中文介面），`state` 與 code verifier 暫存在 `sessionStorage`，導回後立即從網址清除授權碼。
- token 存在 `localStorage`：ID token 每小時到期，到期前以 refresh token 自動換新；refresh token 30 天後失效，需要重新登入。API 回 `401` 時會先換新 token 重試一次。
- 登出時撤銷 refresh token、清除本機 token，並導向 Cognito 登出頁清除登入頁的 session。
管理後台（`admin.js`，網址 `#admin/<功能>`）：

- 管理員（ID token 的 `cognito:groups` 含 `admins`）的頁首多一個「管理後台」；主頁與一般使用者看到的完全相同。一般使用者打開 `#admin` 仍然只會看到下載頁。
- 版面：頁首標示「管理後台」並有「返回下載」；桌機是左側選單，手機改為內容上方的分頁。目前的功能記在網址，可以用瀏覽器的上一頁、重新整理後也停在同一個功能。
- **邀請管理**：統計卡（今日寄信額度、已寄出、排程中、失敗）、依狀態篩選與依時間排序的表格；「新增邀請」開啟對話框。已寄出或失敗的邀請可以「重新寄送」。
- **使用者管理**：統計卡、依電子郵件搜尋、所有帳號的狀態與角色；可停用／啟用帳號、設為或取消管理員（會先確認）。不能停用自己或取消自己的管理員身分。
- **用量總覽**：今天的下載工作總數、活躍使用者、寄信額度，以及每位使用者的用量與使用比例。
- **憑證管理**：
  - X API Bearer Token：顯示是否已設定、末 4 碼與最後更新時間，可以更換（寫入 SSM SecureString）。Worker 每個工作都重新讀取，更換後立即生效。
  - 使用者登入憑證：選擇使用者後，寄送重設密碼的驗證碼，或讓對方在所有裝置登出。passkey 只能由使用者本人登入後移除（Cognito 的限制）。
- 對話框使用原生 `dialog`（焦點鎖、Esc 關閉交給瀏覽器），外觀沿用 LeoKit Dialog；破壞性操作的確認按鈕使用 destructive 樣式。
- 是否為管理員由 API 依驗證過的 token 判斷，前端只用來決定是否顯示。
- 因為 token 存在 `localStorage`，頁面以 Content-Security-Policy 限制只能載入本站的程式與樣式，並只允許連線到本站與 Cognito；圖片另外允許 Gallery 縮圖所在的 `pbs.twimg.com`。

`web/config.json` 由部署腳本產生、不進版控，格式見 `web/config.example.json`。

LeoKit 的 npm 套件放在需要認證的 GitHub Packages，因此改從公開 repo 的 tag 建置後放進 repo。要更新版本時執行：

```bash
scripts/update-leokit.sh v0.2.0   # 省略參數則重新建置 VERSION 記錄的版本
```

### API

所有請求都需要在 `Authorization` 標頭帶上 Cognito 的 ID token；未登入或 token 無效回應 `401`，超過流量上限回應 `429`。

`POST /api/jobs`：建立下載工作，回應 `202`，內容為工作狀態（同下方 `GET`）加上今天的配額 `quota`。body 的 `urls` 與 CLI 的 `urls.json` 相同（`urls.json` 可以直接當成 body），`include_quoted` 選填、預設 `false`；`urls` 可以放多則推文，一次請求建立一個工作、只扣 1 個每日配額，去除重複後最多 20 則。今天的工作數已達上限時回應 `429`：

```json
{"urls": ["https://x.com/someone/status/1234567890123456789"], "include_quoted": false}
```

```json
{
  "message": "今天已達每日 20 個下載工作的上限，請明天再試。",
  "quota": {"limit": 20, "used": 20, "remaining": 0, "resets_at": "2026-09-28T00:00:00+08:00"}
}
```

`GET /api/quota`：查詢今天的配額（不會扣除），格式同上方的 `quota`。

管理後台 API（`/api/admin/*`，限 `admins` 群組，其他人回應 `403`）：

| 方法與路徑 | 說明 |
| --- | --- |
| `GET /api/admin/invitations` | 最近的邀請（新的在前）與今天的寄信額度 |
| `POST /api/admin/invitations` | 邀請使用者，body 為 `{"emails": [...]}`；一次最多 10 位，電子郵件轉成小寫並去除重複 |
| `GET /api/admin/users` | 所有使用者（電子郵件、帳號狀態、是否啟用、是否為管理員） |
| `POST /api/admin/users/{user_id}/actions` | 對使用者執行操作，body 為 `{"action": "..."}`：`disable`、`enable`、`grant_admin`、`revoke_admin`、`reset_password`、`sign_out` |
| `GET /api/admin/usage` | 今天每位使用者的下載工作數量與寄信額度 |
| `GET /api/admin/credentials/x-api` | X API Bearer Token 的狀態（只含末 4 碼） |
| `PUT /api/admin/credentials/x-api` | 更換 token，body 為 `{"token": "..."}` |

邀請結果中每一位的 `status` 為 `sent`（已寄出）、`queued`（排程中，`send_after` 之後寄出）、`exists`（已經完成註冊）或 `failed`（無法寄出，原因在 `error`）：

```json
{
  "invitations": [
    {"email": "friend@example.com", "status": "queued", "send_after": "2026-09-28T00:00:00+08:00", "sent_at": null, "error": null, "…": "…"}
  ],
  "email_quota": {"limit": 50, "used": 50, "remaining": 0, "resets_at": "2026-09-28T00:00:00+08:00"}
}
```

`GET /api/jobs/{job_id}`：查詢自己的工作（別人的工作與過期的工作一律回應 `404`）。`status` 為 `pending`、`running`、`succeeded` 或 `failed`；成功時附上 S3 上的媒體清單 `media`（格式與 `manifests/<工作 ID>.json` 相同：key 為 `{作者}_{推文 ID}`，value 為該推文的媒體陣列），`expires_at` 是媒體清單與工作紀錄的保留期限；媒體清單已被刪除時回應 `410`。這時還沒有下載任何媒體，要下載時請用下面的 selections API。

```json
{
  "job_id": "3f0c…",
  "status": "succeeded",
  "tweet_ids": ["1234567890123456789"],
  "include_quoted": false,
  "media_count": 2,
  "failures": [],
  "tweets_without_media": [],
  "error": null,
  "expires_at": "2026-09-28T12:00:00+00:00",
  "media": {
    "alice_1234567890123456789": [
      {"file": "alice/1234567890123456789/image_1.jpg", "type": "photo", "url": "https://pbs.twimg.com/media/…?format=jpg&name=orig", "thumbnail_url": "https://pbs.twimg.com/media/…?format=jpg&name=small", "duration_ms": null},
      {"file": "alice/1234567890123456789/video_2.mp4", "type": "video", "url": "https://video.twimg.com/…/1280x720/….mp4", "thumbnail_url": "https://pbs.twimg.com/…/img/….jpg", "duration_ms": 15250}
    ]
  }
}
```

`POST /api/jobs/{job_id}/selections`：依媒體清單下載要的檔案並打包成 zip，body 為 `{"keys": ["alice/1234567890123456789/video_2.mp4"]}`，回應 `202`。「全部下載」時 `keys` 為所有檔案。`keys` 必須是媒體清單中的 `file`；同一組檔案（不論順序）會沿用同一次打包，每個工作最多打包 20 組不同的檔案（超過回應 `429`），工作還沒完成時回應 `409`。

`GET /api/jobs/{job_id}/selections/{selection_id}`：查詢打包狀態（`pending`、`running`、`succeeded`、`failed`）；`progress` 為 Worker 回報的進度（開始下載前為 `null`），`saved` 為放進 zip 的檔案數，`failures` 列出下載失敗的檔案（`{"file": …, "reason": …}`），完成時附上 `download_url` 與 `download_expires_at`。下載檔名為 `x-media-<建立時間>.zip`，只選取部分檔案時為 `x-media-<建立時間>-selected-<檔案數>.zip`。

打包中的回應（Worker 最多每 2 秒更新一次 `progress`）：

```json
{
  "selection_id": "fedcba9876543210",
  "status": "running",
  "files": 10,
  "progress": {"stage": "downloading", "done": 3, "total": 10, "percent": 45}
}
```

- `stage`：`downloading`（從 X 的 CDN 下載中）或 `packing`（檔案都下載完了，正在打包 zip 並上傳，`percent` 為 `100`）。
- `done`：已結束（成功或失敗）的檔案數；`total`：要下載的檔案數。
- `percent`：（`done` + 下載中檔案已完成的比例）÷ `total`，大影片下載中也會前進；不知道大小的檔案在結束前以 0 計算。
- 打包結束後保留最後一次的進度。

## Log（XMDLogger）

所有模組都透過 `x_media_downloader.logger.get_logger()` 取得 `XMDLogger`，訊息以正體中文撰寫，並以關鍵字參數附加結構化欄位：

```python
from x_media_downloader.logger import get_logger, log_context

logger = get_logger("downloader")
logger.info("已儲存檔案", key="alice/100/image_1.jpg")

with log_context(job_id=job.id):  # 區塊內的每一筆 log 都會帶上 job_id
    logger.warning("下載失敗，稍後重試", attempt=1)
```

**terminal**（CLI，輸出到 stderr，不會混進下載結果）：

```text
2026-09-27 12:00:01 資訊 x_api｜X API 回傳推文（requested=1，returned=1，missing=0）
2026-09-27 12:00:02 警告 downloader｜下載失敗，稍後重試（key=alice/100/video_2.mp4，error=HTTP 503，attempt=1，wait_seconds=1.0）
```

CLI 與 Lambda 預設都顯示 `INFO` 以上的 log；CLI 加上 `-v` 會再顯示除錯訊息，也可以用 `XMD_LOG_LEVEL` 調整。

**CloudWatch**（在 Lambda 上自動改用 JSON，每行一個物件，中文不跳脫）：

```json
{"time": "2026-09-27T04:00:02.123Z", "level": "INFO", "level_label": "資訊", "logger": "worker", "message": "下載工作完成", "aws_request_id": "8f5c…", "job_id": "3f0c…", "media": 2, "failures": 0}
```

Lambda 的每一筆 log 都帶著 `aws_request_id`，Worker 另外帶 `job_id`，可以直接在 CloudWatch Logs Insights 查詢：

```text
fields @timestamp, level_label, logger, message
| filter job_id = "3f0c…"
| sort @timestamp asc
```

## 程式架構

| 模組 | 職責 |
| --- | --- |
| `models.py` | 與 Provider 無關的領域模型（`Tweet`、`Media`、`VideoVariant`） |
| `download_request.py` | `POST /api/jobs` 的 body（`urls`、`include_quoted`）與 CLI 的 `urls.json`（只有 `urls`）的驗證 |
| `providers/base.py` | `TweetProvider` 介面：取得推文並轉換成領域模型 |
| `providers/x_api_provider.py` | X API v2 實作：一次最多查 100 則、錯誤轉換（401／429／網路錯誤） |
| `quality.py` | 照片 `name=orig` 改寫、影片最高位元率挑選 |
| `naming.py` | 產生 `{screen_name}/{tweet_id}/{類型}_{n}.{ext}` 儲存鍵 |
| `downloader.py` | 並行下載、暫時性錯誤重試、略過已存在的檔案；以 `DownloadProgress` 回報每個檔案的下載進度 |
| `progress.py` | CLI 的 Rich 進度條：總進度與正在下載的檔案 |
| `storage.py` | `Storage` 介面與本機實作（先寫 `.part` 再改名，避免殘留不完整檔案） |
| `service.py` | 串接 Provider → 下載規劃 → 下載，CLI 與 Lambda 共用（Lambda 分成只取清單的 `run_plan` 與只下載指定檔案的 `run_tasks`） |
| `cli.py` | 第一版 Typer CLI |
| `logger.py` | XMDLogger：正體中文 log，terminal 文字／CloudWatch JSON |
| `serverless/api.py` | 第二版 API Lambda：確認登入身分、建立／查詢工作、查詢配額 |
| `serverless/apigw.py` | API Gateway 請求與回應的共用工具（JSON、錯誤、claims） |
| `serverless/admin_api.py` | 管理後台 API（限 `admins` 群組） |
| `serverless/users.py` | Cognito 使用者管理：列出帳號、停用／啟用、管理員、重設密碼、登出所有裝置 |
| `serverless/credentials.py` | X API Bearer Token 的狀態與更換（SSM SecureString） |
| `serverless/worker.py` | 第二版 Worker Lambda：取得推文並儲存媒體清單；按下下載時依清單下載並打包 zip |
| `serverless/jobs.py` | 下載工作模型與 DynamoDB 儲存庫 |
| `serverless/selection_progress.py` | Worker 打包時的進度：計算百分比並節流寫進打包紀錄 |
| `serverless/usage.py` | 每人每日配額（DynamoDB 條件式計數）與 Cognito 的每日寄信額度 |
| `serverless/invitations.py` | 邀請使用者：Cognito 建立帳號／重寄、寄信額度用完時排程 |
| `serverless/messages.py` | Cognito 自訂訊息 Lambda：附網址的邀請信、記錄寄信數量 |
| `serverless/invitation_sender.py` | 排程 Lambda：每小時寄出到期的邀請 |
| `serverless/manifest.py` | 媒體清單（key 為 `{作者}_{推文 ID}` 的 JSON） |
| `serverless/archive.py` | S3 上的媒體清單、zip 打包與上傳、presigned URL |
| `web/` | 第二版 Web 介面（LeoKit Design System，原生 JS） |
| `template.yaml` | 第二版 AWS 基礎設施（SAM） |
| `deploy/cd-bootstrap.yaml` | CD 用的 AWS 資源：GitHub OIDC provider、部署角色、CloudFormation 執行角色、建置產物 bucket |
| `.github/workflows/` | `ci.yml`（lint、測試、template 與 workflow 檢查）與 `cd.yml`（main 通過 CI 後部署） |

設計重點：

- **Provider 架構**：`service` 只依賴 `TweetProvider` 介面，新增推文來源只需實作 `get_tweets()` 並在 `providers/factory.py` 建立。
- **Bearer Token 不外洩**：Provider 與下載器共用同一個 `httpx.AsyncClient`，但 Token 只加在 X API 請求上，不會送到媒體 CDN。
- **個別失敗不中斷整批**：找不到的推文、下載失敗的檔案會列在報告中；只有認證失敗、速率限制等影響整批的錯誤才會中止。
- **配額不會超用**：每日配額以 DynamoDB 的條件式更新計數，同時送出的請求也不會超過上限；工作無法啟動時退回配額。
- **不會把自己鎖在後台外**：管理員不能停用自己或取消自己的管理員身分；Bearer Token 只回傳末 4 碼，也不會寫進 log。
- **邀請不會因寄信額度而遺失**：額度用完時邀請會保存在 DynamoDB 並排程寄送；自訂訊息 Lambda 的任何錯誤都只記錄 log，不會讓 Cognito 的寄信（例如忘記密碼）失敗。
- **Worker 不重複執行**：以 DynamoDB 條件式更新確保同一工作只處理一次，並關閉 Lambda 非同步呼叫的自動重試，避免重複消耗 X API 額度。

## 開發

```bash
uv run ruff check .          # Lint（PEP 8、PEP 257 等規則）
uv run ruff format .         # 格式化（每行 79 字元）
uv run pytest                # 測試（AWS 服務以 moto 模擬，HTTP 以 respx 模擬）
sam validate --lint          # 驗證 SAM template
scripts/update-leokit.sh     # 重新建置並更新 web/vendor/leokit
```

- 程式註解與 docstring 一律使用正體中文；class、property、常數皆需撰寫 docstring。
- CI（GitHub Actions）會在每個 Pull Request 與 push 到 `main`（由 CD 呼叫）時執行 lint、格式檢查、測試、template 驗證、workflow 檢查（actionlint）、shell 腳本檢查（shellcheck）與前端語法檢查。

## 授權

[MIT](LICENSE)
