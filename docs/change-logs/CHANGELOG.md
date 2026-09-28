# 變更紀錄

這個專案的重要變更都記錄在這裡，給開發者與部署者參考；給一般使用者看的說明在 [`docs/release-notes/`](../release-notes/)。

格式參考 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)，版本號遵循 [Semantic Versioning](https://semver.org/)，對應的 Git tag 為 `release-v<版本>`。

## [0.1.1] - 2026-09-28

### 新增

- API：`GET /api/passkeys` 回應使用者是否已經註冊 passkey（`{"registered": true}`）。除了 ID token，另外以 `X-Cognito-Access-Token` 標頭帶入 access token；API Lambda 以它呼叫 Cognito 的 `ListWebAuthnCredentials`（不經過 IAM，Lambda 角色不需要額外權限），access token 不寫進 log

### 變更

- Web：登入後在 `localStorage` 另外保存 access token，與 ID token 一起換新；0.1.0 保存的登入狀態沒有 access token，第一次查詢 passkey 時自動以 refresh token 換新

### 修正

- Web：已經註冊 passkey 的使用者，下載頁不再顯示「改用 passkey 登入」的提示。提示一開始隱藏，每次載入頁面查詢一次，還沒有 passkey 才顯示；查詢失敗時不顯示。頁面下方的「新增 passkey」保留

## [0.1.0] - 2026-09-28

第一個版本。

### 新增

#### 核心（CLI 與 Lambda 共用）

- 只透過 X 官方 REST API v2（App-only Bearer Token）取得推文，每 100 則批次查詢；`TweetProvider` 介面與 `XApiProvider` 實作
- 畫質：照片改寫為 `name=orig`，影片取位元率最高的 MP4，GIF 存成 MP4
- 以共用的 `httpx.AsyncClient` 並行下載，遇到 429、5xx 或網路錯誤時重試；先寫入 `.part` 再改名
- 檔案路徑為 `{screen_name}/{tweet_id}/{image|video|gif}_{n}.{ext}`，`n` 是媒體在推文中的順序
- X API 憑證：`XMD_ENV`（`dev`／`prod`）各一組 Consumer Key、Secret 與 Bearer Token；Bearer Token 留空時以 Consumer Key 與 Secret 換取
- XMDLogger：terminal 為單行文字，Lambda 上為 JSON（`XMD_LOG_LEVEL`、`XMD_LOG_FORMAT`）

#### CLI（`xmd`）

- `xmd download <網址或 ID>...`，選項有 `-i／--input`、`-o`、`--include-quoted`、`--overwrite`、`-c`、`-e／--env`、`--env-file`、`-v`、`--no-progress`
- `urls.json` 只包含 `urls` 陣列，也可以直接當成 `POST /api/jobs` 的 body
- stdout 與 stderr 都是 terminal 時，以 Rich 顯示總進度與下載中的檔案

#### Web 與 API（AWS Lambda）

- SAM 範本：Lambda（Python 3.14、arm64）、API Gateway、DynamoDB、S3、CloudFront、Cognito 與 SSM
- Cognito 邀請制登入：密碼或 passkey（managed login v2）；Web 以 Authorization Code + PKCE 取得 token
- 每人每日下載工作上限（`DailyJobLimit`，預設 20）與每個工作的推文上限（`MaxTweetsPerJob`，預設 20）
- 下載流程：Worker 先把媒體清單存成 `manifests/{job_id}.json`，使用者在 Gallery 勾選或全部下載後，才下載並打包成 `archives/{job_id}/{selection_id}.zip`；下載失敗的檔案略過並列在 `failures`，打包進度最多每 2 秒更新一次
- 管理後台：邀請管理（寄信額度用完時排到隔天寄送）、使用者管理、用量總覽、X API Bearer Token 與使用者登入憑證的管理
- API：
  - `POST /api/jobs`、`GET /api/jobs/{job_id}`
  - `POST /api/jobs/{job_id}/selections`、`GET /api/jobs/{job_id}/selections/{selection_id}`
  - `GET /api/quota`
  - `/api/admin/invitations`、`/api/admin/users`、`/api/admin/users/{user_id}/actions`、`/api/admin/usage`、`/api/admin/credentials/x-api`（限 `admins` 群組）
- Web 介面以 LeoKit v0.1.0 建置，頁面有 Content-Security-Policy
- Lambda 只從 SSM SecureString 讀取 Prod 的 X API Bearer Token

#### 部署

- 本地部署：`scripts/deploy.sh`（建置、部署、產生 `web/config.json`、同步網頁）、`scripts/put-bearer-token.sh`（把 `.env` 中 Prod 的 Bearer Token 存進 SSM）
- GitHub Actions CD：合併到 `main` 後先跑 CI，通過才部署到 GitHub Environment `production`
  - 以 OIDC 取得部署角色，信任條件使用 GitHub 的 immutable `sub`（含 owner 與 repository 的數字 ID）
  - `scripts/bootstrap-cd.sh` 以 `deploy/cd-bootstrap.yaml` 建立 OIDC provider、部署角色、CloudFormation 執行角色與建置產物 bucket
- 第一位管理員：`scripts/invite-user.sh`、`scripts/add-admin.sh`
- 部署文件：`docs/DEPLOY.md`（總覽）、`docs/deploy-local.md`、`docs/deploy-github-actions.md`

#### 開發

- uv、ruff、pytest（respx、moto）與 Dev Container
- CI：ruff、pytest、cfn-lint、actionlint、shellcheck 與 Web 的 JavaScript 語法檢查

[0.1.1]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.1.1
[0.1.0]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.1.0
