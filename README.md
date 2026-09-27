# x-media-downloader

下載 X（原 Twitter）貼文中**最高畫質**的照片與影片。

- Python 3.14、`httpx.AsyncClient` 非同步並行下載
- 透過 **X 官方 REST API v2**（App-only Bearer Token）取得推文
- Provider 架構：推文來源與下載流程解耦，方便日後擴充
- 第一版提供 CLI；第二版規劃 AWS Lambda（Serverless）+ Web 介面

## 畫質選擇規則

| 媒體 | 規則 |
| --- | --- |
| 照片 | 改寫網址查詢參數為 `name=orig`，例如 `?format=jpg&name=small` → `?format=jpg&name=orig`；`.../ABC.jpg` 形式的網址也會轉成 `.../ABC?format=jpg&name=orig` |
| 影片 | 從 `variants` 中挑選**位元率最高**的 `video/mp4` 版本；位元率相同或缺漏時以網址中的解析度決定；HLS 播放清單（`.m3u8`）不採用 |
| GIF 動畫 | X 實際以 MP4 提供，依影片規則下載並存成 `.mp4` |

## 需求

- X API v2 的 **Bearer Token**（需在 [X Developer Portal](https://developer.x.com/) 建立 App；讀取推文需付費方案）
- 以 App-only 認證只能讀取**公開**推文

## 快速開始

### 使用 Dev Container（建議）

1. 以 VS Code 開啟專案，執行「Dev Containers: Reopen in Container」。
2. 容器建立後會自動執行 `uv sync --locked` 安裝所有相依套件。
3. 複製設定檔並填入 Bearer Token：

   ```bash
   cp .env.example .env
   ```

### 本機環境

需要 [uv](https://docs.astral.sh/uv/)（會自動安裝 Python 3.14）：

```bash
uv sync
cp .env.example .env   # 填入 XMD_X_API_BEARER_TOKEN
```

## 使用方式

```bash
# 下載一則推文
uv run xmd download https://x.com/someone/status/1234567890123456789

# 一次下載多則（網址或 ID 皆可），指定輸出目錄
uv run xmd download 1234567890123456789 https://x.com/a/status/42 -o ~/Pictures/x

# 一併下載被引用推文的媒體
uv run xmd download https://x.com/someone/status/1234567890123456789 --include-quoted
```

檔案存放規則為 `{輸出目錄}/{screen_name}/{tweet_id}_{n}.{ext}`，`n` 為媒體在推文中的順序（從 1 起算）：

```text
downloads/
└── someone/
    ├── 1234567890123456789_1.jpg
    └── 1234567890123456789_2.mp4
```

| 選項 | 說明 |
| --- | --- |
| `-o, --output` | 輸出目錄（預設 `XMD_OUTPUT_DIR` 或 `downloads`） |
| `--include-quoted` | 一併下載被引用推文的媒體，存放在原作者的資料夾 |
| `--overwrite` | 覆寫已存在的檔案（預設略過） |
| `-c, --concurrency` | 同時下載數量（預設 `XMD_CONCURRENCY` 或 4） |
| `--env-file` | 改用指定的設定檔，取代 `./.env` |

結束代碼：`0` 全部成功（含略過已存在的檔案）、`1` 有推文或檔案失敗、`2` 參數或設定錯誤。

## 設定

設定來源優先順序：CLI 選項 > 環境變數 > `.env`。

| 環境變數 | 預設值 | 說明 |
| --- | --- | --- |
| `XMD_X_API_BEARER_TOKEN` | （必填） | X API v2 的 App-only Bearer Token |
| `XMD_OUTPUT_DIR` | `downloads` | 輸出目錄 |
| `XMD_CONCURRENCY` | `4` | 同時下載數量（1～32） |
| `XMD_TIMEOUT` | `30` | HTTP 逾時秒數 |
| `XMD_RETRIES` | `2` | 下載遇到網路錯誤、HTTP 429/5xx 時的重試次數（0～10） |

## 架構

```mermaid
flowchart LR
    CLI["cli.py<br/>Typer CLI"] --> Service["service.py<br/>下載流程"]
    Lambda["（第二版）Lambda handler"] -.-> Service
    Service --> Provider["TweetProvider<br/>（介面）"]
    Provider --> XApi["XApiProvider<br/>GET /2/tweets"]
    Service --> Quality["quality.py<br/>最高畫質選擇"]
    Service --> Downloader["MediaDownloader<br/>httpx.AsyncClient"]
    Downloader --> Storage["Storage<br/>（介面）"]
    Storage --> Local["LocalStorage"]
    Storage -.-> S3["（第二版）S3Storage"]
```

| 模組 | 職責 |
| --- | --- |
| `models.py` | 與 Provider 無關的領域模型（`Tweet`、`Media`、`VideoVariant`） |
| `providers/base.py` | `TweetProvider` 介面：取得推文並轉換成領域模型 |
| `providers/x_api_provider.py` | X API v2 實作：一次最多查 100 則、錯誤轉換（401／429／其他） |
| `quality.py` | 照片 `name=orig` 改寫、影片最高位元率挑選 |
| `naming.py` | 產生 `{screen_name}/{tweet_id}_{n}.{ext}` 儲存鍵 |
| `downloader.py` | 並行下載、暫時性錯誤重試、略過已存在的檔案 |
| `storage.py` | `Storage` 介面與本機實作（先寫 `.part` 再改名，避免殘留不完整檔案） |
| `service.py` | 串接 Provider → 下載規劃 → 下載，產出 `DownloadReport` |
| `cli.py` | Typer CLI、輸出結果與結束代碼 |

設計重點：

- **Provider 架構**：`service` 只依賴 `TweetProvider` 介面，新增推文來源只需實作 `get_tweets()` 並在 `providers/factory.py` 建立。
- **Bearer Token 不外洩**：Provider 與下載器共用同一個 `httpx.AsyncClient`，但 Token 只加在 X API 請求上，不會送到媒體 CDN。
- **個別失敗不中斷整批**：找不到的推文、下載失敗的檔案會列在報告中；只有認證失敗、速率限制等影響整批的錯誤才會中止。

## 第二版規劃：AWS Lambda + Web 介面

第一版已把下載流程（`service.run_download`）與介面、儲存位置解耦，第二版預計：

1. 新增 `S3Storage` 實作 `Storage` 介面，以 multipart upload 串流寫入 S3。
2. 新增 Lambda handler，重用 `run_download(settings, tweet_ids, storage=S3Storage(...))`；Bearer Token 由 Secrets Manager／環境變數提供。
3. 透過 API Gateway（或 Lambda Function URL）提供 API，回傳 S3 presigned URL 供下載。
4. 提供 Web 前端輸入推文網址並顯示下載結果。

## 開發

```bash
uv run ruff check .          # Lint（PEP 8、PEP 257 等規則）
uv run ruff format .         # 格式化（每行 79 字元）
uv run pytest                # 測試
```

- 程式註解與 docstring 一律使用正體中文；class、property、常數皆需撰寫 docstring。
- CI（GitHub Actions）會在 push 到 `main` 與每個 Pull Request 執行 lint、格式檢查與測試。

## 授權

[MIT](LICENSE)
