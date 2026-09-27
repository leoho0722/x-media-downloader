# x-media-downloader

下載 X（原 Twitter）貼文中**最高畫質**的照片與影片。

- Python 3.14、`httpx.AsyncClient` 非同步並行下載
- 透過 **X 官方 REST API v2**（App-only Bearer Token）取得推文
- Provider 架構：推文來源與下載流程解耦，方便日後擴充
- **第一版：CLI**（`xmd`）
- **第二版：AWS Lambda（Serverless）+ Web 介面**，下載結果打包成 zip 並提供限時下載連結
- Web 介面採用 **LeoKit Design System**
- **XMDLogger**：以正體中文輸出 log，terminal 為易讀文字、CloudWatch 為可查詢的 JSON

## 畫質選擇規則

| 媒體 | 規則 |
| --- | --- |
| 照片 | 改寫網址查詢參數為 `name=orig`，例如 `?format=jpg&name=small` → `?format=jpg&name=orig`；`.../ABC.jpg` 形式的網址也會轉成 `.../ABC?format=jpg&name=orig` |
| 影片 | 從 `variants` 中挑選**位元率最高**的 `video/mp4` 版本；位元率相同或缺漏時以網址中的解析度決定；HLS 播放清單（`.m3u8`）不採用 |
| GIF 動畫 | X 實際以 MP4 提供，依影片規則下載並存成 `.mp4` |

## 需求

- X API v2 的 **Bearer Token**（需在 [X Developer Portal](https://developer.x.com/) 建立 App；讀取推文需付費方案）
- 以 App-only 認證只能讀取**公開**推文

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
cp .env.example .env   # 填入 XMD_X_API_BEARER_TOKEN

# 下載一則推文
uv run xmd download https://x.com/someone/status/1234567890123456789

# 一次下載多則（網址或 ID 皆可），指定輸出目錄
uv run xmd download 1234567890123456789 https://x.com/a/status/42 -o ~/Pictures/x

# 一併下載被引用推文的媒體
uv run xmd download https://x.com/someone/status/1234567890123456789 --include-quoted
```

輸出範例：

```text
正在下載 1 則推文到 downloads
已儲存 someone/1234567890123456789_1.jpg
已儲存 someone/1234567890123456789_2.mp4

完成：已儲存 2、已略過 0、失敗 0。
```

檔案存放規則為 `{輸出目錄}/{screen_name}/{tweet_id}_{n}.{ext}`，`n` 為媒體在推文中的順序（從 1 起算）。

| 選項 | 說明 |
| --- | --- |
| `-o, --output` | 輸出目錄（預設 `XMD_OUTPUT_DIR` 或 `downloads`） |
| `--include-quoted` | 一併下載被引用推文的媒體，存放在原作者的資料夾 |
| `--overwrite` | 覆寫已存在的檔案（預設略過） |
| `-c, --concurrency` | 同時下載數量（預設 `XMD_CONCURRENCY` 或 4） |
| `--env-file` | 改用指定的設定檔，取代 `./.env` |
| `-v, --verbose` | 在 stderr 顯示處理過程的 log；`-vv` 再加上除錯訊息 |

結束代碼：`0` 全部成功（含略過已存在的檔案）、`1` 有推文或檔案失敗、`2` 參數或設定錯誤。

### CLI 設定

設定來源優先順序：CLI 選項 > 環境變數 > `.env`。

| 環境變數 | 預設值 | 說明 |
| --- | --- | --- |
| `XMD_X_API_BEARER_TOKEN` | （必填） | X API v2 的 App-only Bearer Token |
| `XMD_OUTPUT_DIR` | `downloads` | 輸出目錄 |
| `XMD_CONCURRENCY` | `4` | 同時下載數量（1～32） |
| `XMD_TIMEOUT` | `30` | HTTP 逾時秒數 |
| `XMD_RETRIES` | `2` | 下載遇到網路錯誤、HTTP 429/5xx 時的重試次數（0～10） |
| `XMD_LOG_LEVEL` | CLI `WARNING`／Lambda `INFO` | log 最低等級：`DEBUG`、`INFO`、`WARNING`、`ERROR`（不分大小寫） |
| `XMD_LOG_FORMAT` | `auto` | `auto`（Lambda 用 JSON、其餘用文字）、`text` 或 `json` |

## 第二版：AWS Lambda + Web 介面

### 架構

```mermaid
flowchart LR
    Browser["瀏覽器<br/>web/"] -->|HTTPS| CF["CloudFront"]
    CF -->|"/*"| WebBucket[("S3<br/>靜態網頁")]
    CF -->|"/api/*（x-api-key）"| APIGW["API Gateway REST API<br/>API Key + Usage Plan"]
    APIGW --> ApiFn["API Lambda"]
    ApiFn -->|建立／查詢工作| DDB[("DynamoDB<br/>下載工作（TTL）")]
    ApiFn -->|非同步呼叫| WorkerFn["Worker Lambda"]
    WorkerFn -->|Bearer Token| SSM["SSM Parameter Store"]
    WorkerFn -->|GET /2/tweets| XAPI["X API v2"]
    WorkerFn -->|下載媒體| CDN["X 媒體 CDN"]
    WorkerFn -->|上傳 zip| Archive[("S3<br/>zip（lifecycle 1 天）")]
    WorkerFn -->|更新狀態| DDB
    ApiFn -.->|presigned URL| Archive
```

流程：

1. Web 介面送出 `POST /api/jobs`，API Lambda 建立工作（DynamoDB）並**非同步**呼叫 Worker Lambda，立即回應工作 ID。
2. Worker Lambda 從 SSM 讀取 Bearer Token，重用第一版的下載流程（`service.run_download`）把媒體下載到 `/tmp`，打包成 zip 上傳 S3，最後更新工作狀態。
3. Web 介面輪詢 `GET /api/jobs/{job_id}`（間隔 2 秒起逐步拉長到 10 秒，節省配額）；完成後取得 zip 的 presigned 下載連結。

| 項目 | 設計 |
| --- | --- |
| 部署 | AWS SAM（`template.yaml`），以 Makefile + uv 依 `uv.lock` 建置 |
| Lambda | Python 3.14、arm64（Graviton） |
| 存取控制 | API Gateway 原生 API Key + Usage Plan（預設每秒 1 次、每日 200 次） |
| 單次上限 | 每個工作最多 20 則推文 |
| 保留期限 | zip 檔與工作紀錄保留 1 天；下載連結有效 1 小時（每次查詢會重新簽發） |
| 逾時 | Worker 最長 15 分鐘；超過 16 分鐘仍未完成的工作會回報逾時 |

### 部署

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

   腳本會依序執行 `sam build`、`sam deploy`，再把 `web/` 同步到 S3 並清除 CloudFront 快取，最後印出 Web 網址與取得 API Key 的指令。

3. 取得 API Key 的值：

   ```bash
   aws apigateway get-api-key --api-key <ApiKeyId> --include-value --query value --output text
   ```

4. 開啟 Web 網址，輸入 API Key 與推文網址即可下載。

可在部署時覆寫的參數（`sam deploy --parameter-overrides`）：

| 參數 | 預設值 | 說明 |
| --- | --- | --- |
| `BearerTokenParameterName` | `x-media-downloader/x-api-bearer-token` | SSM 參數名稱（不含開頭的 `/`） |
| `ApiRateLimit` / `ApiBurstLimit` | `1` / `2` | 每秒請求數與瞬間請求數上限 |
| `ApiDailyQuota` | `200` | 每日請求數上限（含建立工作與輪詢） |
| `MaxTweetsPerJob` | `20` | 每個工作最多推文數 |
| `ArchiveRetentionDays` | `1` | zip 檔與工作紀錄保留天數 |
| `DownloadUrlExpiresSeconds` | `3600` | 下載連結有效秒數 |
| `WorkerMemorySize` | `1024` | Worker 記憶體（MB） |
| `WorkerEphemeralStorageSize` | `2048` | Worker `/tmp` 空間（MB），需容納一次下載的所有媒體 |
| `LogLevel` | `INFO` | 寫到 CloudWatch Logs 的最低等級 |

### Web 介面（LeoKit Design System）

`web/` 以 [LeoKit](https://github.com/leoho0722/LeoKit) 的 Web 實作組成，沒有打包工具，也沒有其他前端相依：

- `web/vendor/leokit/`：LeoKit **v0.1.0**（目前最新版）的建置產物：`tokens.css`（語意 token）、`leokit.css`（`.lk-*` 元件樣式）、`leokit.iife.js`（`window.LeoKit` 元件工廠）。
- 畫面全部由 LeoKit 元件組成：`AppBar`、`Card`、`TextField`、`Checkbox`、`Toggle`、`Button`、`Badge`、`Progress`、`Banner`、`List`／`ListRow`。
- 主題跟隨系統的淺色／深色設定；深色主題的卡片改用 flat（LeoKit Card 規範）。
- 依 LeoKit 規範處理：欄位錯誤態（紅框加圖示加文字，焦點移到錯誤欄位）、狀態以圖示加文字的 `Badge` 表達、超過 1 秒才顯示進度條、畫面上只保留一個主要按鈕。

LeoKit 的 npm 套件放在需要認證的 GitHub Packages，因此改從公開 repo 的 tag 建置後放進 repo。要更新版本時執行：

```bash
scripts/update-leokit.sh v0.2.0   # 省略參數則重新建置 VERSION 記錄的版本
```

### API

所有請求都需要 `x-api-key` 標頭；未帶或錯誤回應 `403`，超過限流或配額回應 `429`。

`POST /api/jobs`：建立下載工作，回應 `202`。

```json
{"urls": ["https://x.com/someone/status/1234567890123456789"], "include_quoted": false}
```

`GET /api/jobs/{job_id}`：查詢工作。`status` 為 `pending`、`running`、`succeeded` 或 `failed`；成功時附上 `download_url` 與 `download_expires_at`。

```json
{
  "job_id": "3f0c…",
  "status": "succeeded",
  "tweet_ids": ["1234567890123456789"],
  "include_quoted": false,
  "saved": 2,
  "failures": [],
  "tweets_without_media": [],
  "error": null,
  "download_url": "https://….s3.ap-northeast-1.amazonaws.com/archives/3f0c….zip?X-Amz-…",
  "download_expires_at": "2026-09-27T13:00:00+00:00"
}
```

## Log（XMDLogger）

所有模組都透過 `x_media_downloader.logger.get_logger()` 取得 `XMDLogger`，訊息以正體中文撰寫，並以關鍵字參數附加結構化欄位：

```python
from x_media_downloader.logger import get_logger, log_context

logger = get_logger("downloader")
logger.info("已儲存檔案", key="alice/100_1.jpg")

with log_context(job_id=job.id):  # 區塊內的每一筆 log 都會帶上 job_id
    logger.warning("下載失敗，稍後重試", attempt=1)
```

**terminal**（CLI，輸出到 stderr，不會混進下載結果）：

```text
2026-09-27 12:00:01 資訊 x_api｜X API 回傳推文（requested=1，returned=1，missing=0）
2026-09-27 12:00:02 警告 downloader｜下載失敗，稍後重試（key=alice/100_2.mp4，error=HTTP 503，attempt=1，wait_seconds=1.0）
```

CLI 預設只顯示警告與錯誤；加上 `-v` 顯示處理過程，`-vv` 再加上除錯訊息，也可以用 `XMD_LOG_LEVEL` 設定。

**CloudWatch**（在 Lambda 上自動改用 JSON，每行一個物件，中文不跳脫）：

```json
{"time": "2026-09-27T04:00:02.123Z", "level": "INFO", "level_label": "資訊", "logger": "worker", "message": "下載工作完成", "aws_request_id": "8f5c…", "job_id": "3f0c…", "saved": 2, "failures": 0}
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
| `providers/base.py` | `TweetProvider` 介面：取得推文並轉換成領域模型 |
| `providers/x_api_provider.py` | X API v2 實作：一次最多查 100 則、錯誤轉換（401／429／網路錯誤） |
| `quality.py` | 照片 `name=orig` 改寫、影片最高位元率挑選 |
| `naming.py` | 產生 `{screen_name}/{tweet_id}_{n}.{ext}` 儲存鍵 |
| `downloader.py` | 並行下載、暫時性錯誤重試、略過已存在的檔案 |
| `storage.py` | `Storage` 介面與本機實作（先寫 `.part` 再改名，避免殘留不完整檔案） |
| `service.py` | 串接 Provider → 下載規劃 → 下載，CLI 與 Lambda 共用 |
| `cli.py` | 第一版 Typer CLI |
| `logger.py` | XMDLogger：正體中文 log，terminal 文字／CloudWatch JSON |
| `serverless/api.py` | 第二版 API Lambda：建立／查詢工作 |
| `serverless/worker.py` | 第二版 Worker Lambda：下載、打包 zip、上傳 S3 |
| `serverless/jobs.py` | 下載工作模型與 DynamoDB 儲存庫 |
| `serverless/archive.py` | zip 打包、S3 上傳與 presigned URL |
| `web/` | 第二版 Web 介面（LeoKit Design System，原生 JS） |
| `template.yaml` | 第二版 AWS 基礎設施（SAM） |

設計重點：

- **Provider 架構**：`service` 只依賴 `TweetProvider` 介面，新增推文來源只需實作 `get_tweets()` 並在 `providers/factory.py` 建立。
- **Bearer Token 不外洩**：Provider 與下載器共用同一個 `httpx.AsyncClient`，但 Token 只加在 X API 請求上，不會送到媒體 CDN。
- **個別失敗不中斷整批**：找不到的推文、下載失敗的檔案會列在報告中；只有認證失敗、速率限制等影響整批的錯誤才會中止。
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
- CI（GitHub Actions）會在 push 到 `main` 與每個 Pull Request 執行 lint、格式檢查、測試、template 驗證與前端語法檢查。

## 授權

[MIT](LICENSE)
