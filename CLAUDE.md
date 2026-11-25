# CLAUDE.md

在這個 repository 工作時的指引。給使用者看的說明在 `README.md`；部署文件在 `docs/`：`DEPLOY.md`（總覽與選擇）、`deploy-local.md`（本地部署）、`deploy-github-actions.md`（GitHub Actions 自動部署）。各版本的變更紀錄在 `docs/change-logs/CHANGELOG.md`（給開發者），Release 說明在 `docs/release-notes/release-v<版本>.md`（給一般使用者，不寫技術細節）。

## 專案概要

X（Twitter）媒體下載器，下載推文中最高畫質的照片與影片。

- 推文**只透過 X 官方 REST API v2** 取得（App-only Bearer Token），不使用爬蟲或非官方 API。
- 畫質：照片改寫為 `name=orig`，影片取位元率最高的 MP4，GIF 存成 MP4。
- 第一版：本機 CLI `xmd`。
- 第二版：AWS Lambda（SAM）加上 Web 介面，包含 Cognito 邀請制登入（使用者可在登入畫面申請，由管理員核准）、每人每日配額、管理後台，以及下載完成後的 Gallery。

## 協作原則

- 需求資訊不足、或有多種合理解讀時，先提出問題討論，不要自行猜測補完。
- 新增或升級套件一律使用最新版本。GitHub Actions 與 CI 用到的工具（SAM CLI、cfn-lint、actionlint、shellcheck）要寫死版本號。
- 行為改變時，同步更新 `README.md`、`docs/` 的部署文件與範本檔（`.env.example`、`urls.example.json`、`web/config.example.json`）。兩份部署指南刻意各自完整（讀者只看其中一份），兩邊共同的步驟（AWS 身分、第一位管理員、疑難排解等）修改時要一起改。
- commit 訊息使用正體中文：第一行摘要改了什麼，需要時再以條列說明。
- 發布新版本時，版本號要同時更新 `pyproject.toml`（再執行 `uv lock`）、`web/config.example.json`、`docs/change-logs/CHANGELOG.md` 最上面的版本，並新增 `docs/release-notes/release-v<版本>.md`；`tests/test_release.py` 會檢查這幾處一致。網頁頁首的版本號由 `scripts/deploy.sh` 從 `pyproject.toml` 寫進 `web/config.json`。

## 常用指令

```bash
uv sync --locked --all-extras          # 安裝相依套件（含 dev 群組與 aws extra）
uv run ruff format .                   # 格式化
uv run ruff check .                    # lint
uv run pytest                          # 全部測試
uv run pytest tests/test_cli.py -k input
GITHUB_ACTIONS=true uv run pytest      # 重現 CI 上 Rich 的色碼與 80 欄斷行

uv run xmd download <網址或 ID>...     # 本機下載（讀取 ./.env）
uv run xmd download -i urls.json --include-quoted

uvx cfn-lint@1.57.0 template.yaml deploy/cd-bootstrap.yaml
uvx --from shellcheck-py@0.11.0.1 shellcheck scripts/*.sh
for f in web/*.js; do node --check "$f"; done
sam validate --lint && sam build       # 檢查完刪除 .aws-sam/
```

CI（`.github/workflows/ci.yml`）會執行上面所有檢查，另外加上 actionlint。push 前至少要跑過 `ruff format --check`、`ruff check` 與 `pytest`。

## 架構

### 核心：`src/x_media_downloader/`（CLI 與 Lambda 共用）

處理流程依序為：

1. `tweet_url`：解析推文網址。
2. `providers`：取得推文。`TweetProvider` 是介面，`XApiProvider` 是實作，`factory.create_provider` 依設定選擇憑證。
3. `service`：規劃下載。畫質由 `quality` 挑選，路徑由 `naming` 產生。
4. `downloader`：以共用的 `httpx.AsyncClient` 並行下載，遇到 429、5xx 或網路錯誤時重試。
5. `storage`：先寫入 `.part` 再改名。

其他模組：

- `cli.py`：Typer 指令 `xmd download`。
- `progress.py`：CLI 的 Rich 進度條，實作 `downloader.DownloadProgress`；只在 stdout 與 stderr 都是 terminal 時顯示。
- `config.py`：以 pydantic-settings 讀取 `XMD_*` 環境變數與 `.env`。
- `logger.py`：XMDLogger。

### 其他目錄與檔案

- `serverless/`：各個 Lambda。
  - API：`api.py`、`admin_api.py`，共用 `apigw.py`。
  - Worker：`worker.py`；打包進度由 `selection_progress.py` 計算並節流寫進 DynamoDB 的打包紀錄。
  - Cognito 自訂訊息：`messages.py`。
  - 邀請申請：`invitation_requests.py`（不需要登入；每個 IP 每小時與整個服務每天的上限），申請以「待核准」存在邀請資料表，管理員核准時沿用 `invitations.py` 的寄送流程。
  - 來源驗證：`origin.py`。API 只接受 CloudFront 轉送的請求（`X-Origin-Verify` 標頭），`api.handle_request` 在所有路由之前檢查。
  - Passkey 查詢：`passkeys.py`，以使用者的 access token 呼叫 `ListWebAuthnCredentials`（Cognito 沒有管理員版的 API，也不經過 IAM）。
  - 排程寄送邀請：`invitation_sender.py`。
  - AWS client 與設定集中在 `aws.py`，以 `@cache` 建立。
- `web/`：原生 JavaScript，沒有建置步驟。
  - 載入順序為 LeoKit → `auth.js` → `common.js` → `admin.js` → `url-list.js` → `app.js`。
  - `web/vendor/leokit/` 是 vendored 的 LeoKit，不要手動修改，用 `scripts/update-leokit.sh <tag>` 更新。
- `template.yaml`：SAM 範本，涵蓋 Lambda（python3.14、arm64）、API Gateway 加 Cognito authorizer、DynamoDB、S3、CloudFront、SSM 與 Secrets Manager。
- `Makefile`：SAM（`BuildMethod: makefile`）建置 Lambda 套件時呼叫的目標。
- `deploy/cd-bootstrap.yaml`、`scripts/bootstrap-cd.sh`：CD 用的 GitHub OIDC 部署角色、CloudFormation 執行角色，以及建置產物 bucket。
- `.github/workflows/cd.yml`：push 到 main 時先呼叫 `ci.yml`，通過後部署到 GitHub Environment `production`。

### 容易改壞的約定

- **檔名**：`{screen_name}_{tweet_id}_{image|video|gif}_{n}.{ext}`，由 `naming.media_key` 產生，所有檔案平鋪在同一層、不分資料夾（讓使用者可以一次全選）；`n` 是媒體在推文中的順序（從 1 起算）。CLI 的輸出目錄、媒體清單的 `file` 與 zip 內的檔名都共用這個規則。screen name 可能含底線，推文 ID 只含數字，因此不會重複，也能從最後的數字段拆回推文 ID。
- **Web 下載流程**：
  - Worker 只把媒體資訊存成 `manifests/{job_id}.json`，key 為 `{作者}_{推文 ID}`，此時不下載媒體。
  - 使用者按下「全部下載」或「下載選取的」之後，Worker 才依清單從 X 的 CDN 下載，打包成 `archives/{job_id}/{selection_id}.zip`。
  - 下載失敗的檔案會略過，並記錄在 `failures`。
  - 打包進度（`progress`）最多每 2 秒寫入一次；網頁輪詢時顯示進度條。
- **推文網址規則**：後端的 `tweet_url.parse_tweet_id` 與網頁的 `url-list.js`（`parseTweetId`）使用相同規則，修改時兩邊要一起改。網頁的網址輸入框上限取自 `GET /api/quota` 的 `max_tweets_per_job`（部署參數 `MaxTweetsPerJob`）。
- **下載請求格式**：兩者都由 `download_request.py` 驗證。
  - `POST /api/jobs` 的 body 為 `{"urls": [...], "include_quoted": false}`。
  - CLI 的 `urls.json` 只能是 `{"urls": [...]}`，有其他欄位時拒絕；是否下載被引用推文由 `--include-quoted` 決定。

## 程式風格

- Python 3.14，遵守 PEP 8，每行最多 79 個字元，ruff 規則見 `pyproject.toml`。
- **所有註解、docstring 與使用者看得到的文字一律使用正體中文**。
  - 使用者看得到的文字包含 CLI 輸出、錯誤訊息、API 回應、log 與 Web 介面。
  - 標點使用全形（，：；（）｜）。
- 每個模組、class、函式、屬性與常數都要有 docstring。屬性與常數的 docstring 寫在定義的下一行。測試函式以名稱描述情境，不寫 docstring。
- 例外：IAM Role 的 `Description` 只接受 ASCII 與 Latin-1 字元（cfn-lint E3031），要用英文撰寫，並在旁邊加上中文註解說明原因。
- 型別標註要完整。`mypy --strict` 不在 CI 中，但除了 boto3、moto 等套件缺少型別資訊（import-untyped）的警告外，應該要能通過。資料類別使用 `@dataclass(frozen=True, slots=True)`，HTTP 請求一律使用 `httpx`。
- log 使用 `get_logger(name)` 與 `log_context(...)`，不要用 `print` 或直接用標準 `logging`。預設等級為 `INFO`，逐筆的細節用 `debug`。
- Web：
  - 使用 LeoKit 的元件與 tokens，字型沿用系統字，主題跟隨系統。
  - 頁面有 Content-Security-Policy，不能使用 inline script、inline style 或外部資源；外部圖片只允許 `pbs.twimg.com`。
  - CSP 啟用了 Trusted Types（`trusted-types 'none'`）：不能把字串寫入 `innerHTML`、`outerHTML`、`insertAdjacentHTML` 等 HTML sink，一律以 `LeoKit.h`、`textContent`、`replaceChildren` 建立畫面。
  - 對話框用 `common.js` 的 `confirmDialog`／`formDialog`（原生 `dialog`、`h1` 標題、`autofocus` 決定初始焦點），不要自己管焦點或 Esc。

## 機密與安全

- **X API 憑證**：
  - 本機 CLI 讀取 `.env`。`XMD_ENV` 預設為 `dev`，Dev 與 Prod 各有一組 Consumer Key、Secret、Bearer Token；`XMD_X_API_BEARER_TOKEN` 優先。
  - Lambda 只從 SSM SecureString 讀取 Prod 的 Bearer Token。
- 憑證不可以放進 GitHub（Secrets 或 Variables）、Lambda 環境變數、程式碼、log 或錯誤訊息。`.env`、`urls.json`、`web/config.json` 已列在 `.gitignore`。
- 設定中的憑證欄位使用 `SecretStr`，不能出現在 `repr` 中。
- `POST /api/invitation-requests` 是唯一不需要登入的 API（`template.yaml` 中唯一的 `Auth: Authorizer: NONE`，`tests/test_template.py` 檢查）。回應不能透露電子郵件是否已有帳號或已經申請過；只保存 IP 的雜湊值。新增不需要登入的 API 前先討論。
- API 只接受經由 CloudFront 轉送的請求：CloudFront 以 `X-Origin-Verify` 標頭附加 Secrets Manager 產生的值（`OriginVerifySecret`），API Lambda 執行時讀取並比對。這個值不能寫進 log、錯誤訊息、Lambda 環境變數（只放 ARN）或程式碼。`apigw.client_ip` 信任 `X-Forwarded-For` 的前提就是這個檢查。
- Web 的 access token 只以 `X-Cognito-Access-Token` 標頭交給 `GET /api/passkeys`；其他 API 一律以 ID token 驗證。API 不能把 access token 寫進 log 或錯誤訊息。
- shell 腳本傳遞機密時，用 stdin 或暫存檔（例如 `curl --config -`、`aws ... file://`），不要放在指令參數。腳本不 `source` `.env`，只讀取需要的鍵。

## 測試

- 使用 pytest，`asyncio_mode = "auto"`。httpx 以 `respx` mock，AWS 以 `moto` mock。
- `tests/serverless/conftest.py` 提供 DynamoDB table、S3、SSM、`FakeClock`、`FakeLauncher` 等 fixture。API 測試的事件要帶 `ORIGIN_HEADERS`（CloudFront 附加的來源驗證標頭），否則會被拒絕。
- Worker 透過 `serverless/aws.py` 取得的依賴，以 `monkeypatch.setattr(worker, "aws", SimpleNamespace(...))` 替換，寫法見 `tests/serverless/test_worker.py`。
- Typer 的錯誤訊息放在 Rich 的框線中，CI 上會加色碼並依 80 欄斷行。比對這類訊息時使用 `tests/test_cli.py` 的 `_has_error`。
- CLI 測試的輸出不是 terminal，不會顯示進度條。要測試進度條時設定 `TTY_COMPATIBLE=1`，並用 `tests/test_cli.py` 的 `progress_bars` fixture 檢查。
- 新功能與修正都要加上測試。repository 中的範本檔（`.env.example`、`urls.example.json`）都有測試確認可以正確載入，修改範本時要一起更新。
- CI 對 Web 只檢查 JavaScript 語法。改動 Web 時，用 Playwright 加 Chromium 做端對端檢查，並以 route mock Cognito、API 與 S3。

## 部署

- 本機以 `scripts/deploy.sh` 部署；CD 使用相同的腳本，但設定 `SAM_CONFIG_ENV=ci`（設定組見 `samconfig.toml`）。
- 部署參數覆寫（`--parameter-overrides`、`SAM_PARAMETER_OVERRIDES`）只會改列出的參數；沒有列出的參數沿用上一次部署的值（`sam deploy` 對它們送出 `UsePreviousValue`），不會回到預設值。
- 在 `template.yaml` 新增資源或權限時，要一併檢查 `deploy/cd-bootstrap.yaml` 中 CloudFormation 執行角色的權限，否則 CD 會部署失敗。
- CD 的部署角色以 GitHub OIDC token 的 `sub` 比對。這個 repository 建立於 2026-07-15 之後，GitHub 簽發 immutable 格式（`repo:leoho0722@73574800/x-media-downloader@1390037948:environment:production`），只有名稱的舊格式會被 STS 拒絕（`Not authorized to perform sts:AssumeRoleWithWebIdentity`）。`tests/test_template.py` 檢查部署角色的條件。
- `scripts/deploy.sh` 上傳網頁檔案時一律加上 `Cache-Control: no-cache`（先 `s3 cp --recursive` 全部上傳，再 `s3 sync --delete`），避免部署後瀏覽器混用新舊檔案而一片空白；`tests/test_deploy_script.py` 檢查。
- `.aws-sam/` 是建置產物，不要提交。
