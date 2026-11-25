# 變更紀錄

這個專案的重要變更都記錄在這裡，給開發者與部署者參考；給一般使用者看的說明在 [`docs/release-notes/`](../release-notes/)。

格式參考 [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)，版本號遵循 [Semantic Versioning](https://semver.org/)，對應的 Git tag 為 `release-v<版本>`。

## [0.3.3] - 2026-11-26

### 變更

- Web：依 [modern-web-guidance](https://www.npmjs.com/package/modern-web-guidance) 的指引整理網頁程式
  - CSP 加上 Trusted Types（`require-trusted-types-for 'script'; trusted-types 'none'`），擋下所有寫入 `innerHTML` 等 HTML sink 的字串；畫面原本就只以 DOM API 建立，LeoKit 也沒有使用 HTML sink。CSP 的 `<meta>` 移到其他會載入資源的標籤之前
  - 對話框：標題改為 `h1`，以 `aria-labelledby` 命名；初始焦點改由 `autofocus` 決定，破壞性操作的預設焦點在「取消」；確認對話框的按鈕改用 `<form method="dialog">`，並可以點背景取消（`closedby="any"`，Safari 不支援，以 pointer 事件補上）；含輸入欄位的對話框點背景不會關閉；開啟時背後的頁面不跟著捲動（`overscroll-behavior`）
  - 對 API、Cognito 與 `config.json` 的請求最多等待 35 秒（`AbortSignal.timeout`，略長於 API Gateway 的 29 秒上限），逾時顯示「伺服器太久沒有回應」，不會一直停在載入中；`ApiError`、`AuthError` 帶上原始錯誤（`cause`）
  - 剩餘配額與 Passkey 的查詢以低優先順序送出（`fetch` 的 `priority: "low"`）
  - 表單：申請邀請的電子郵件欄位加上 `autocomplete="email"`；網址、電子郵件與搜尋欄關閉自動更正與自動大寫；Bearer Token 欄位加上 `autocomplete="off"`。`FieldSlot` 可以另外設定輸入元素的屬性（重建後保留），沒有錯誤時明確設定 `aria-invalid="false"`
  - 管理後台：篩選與搜尋放在 `<search>` 中；表格的捲動容器可以用鍵盤取得焦點（`common.js` 的 `scrollableTable`：`tabindex="0"`、`role="region"`，以表格標題命名）
  - CSS：`:root` 依主題設定 `color-scheme`，捲軸與表單控制項跟著深色模式變色；`100vh` 改為 `100dvh`；`.visually-hidden` 改用 `clip-path`（`clip` 已淘汰）；標題與說明文字加上 `text-wrap`；提示中的長檔名與電子郵件可以在任意位置換行；位置與尺寸改用邏輯屬性
  - 登入畫面的頁面標題改為「登入｜X 媒體下載器」
- CLAUDE.md 加上 Web 不能寫入 `innerHTML`、對話框一律用 `confirmDialog`／`formDialog` 的規則
- 沒有新的 AWS 資源或權限，CD 不需要重新執行 bootstrap

### 修正

- Web：登入畫面沒有螢幕閱讀器的播報區，送出邀請申請後不會朗讀「已送出申請」。播報區改為一直留在頁面上（原本每次切換畫面時重新插入 `main`，重新插入的 live region 也不一定會被朗讀）

## [0.3.2] - 2026-10-03

### 變更

- 檔名改為平鋪的 `{screen_name}_{tweet_id}_{image|video|gif}_{n}.{ext}`（例如 `Panda526_YE_2105612905215676809_image_1.jpg`），不再依作者與推文分資料夾（原本為 `{screen_name}/{tweet_id}/{image|video|gif}_{n}.{ext}`），解壓縮後可以一次全選
  - Web：zip 內的所有檔案都在最上層
  - CLI：所有檔案直接存在輸出目錄（`-o`／`XMD_OUTPUT_DIR`）中
  - `naming.media_key` 產生新的格式；媒體清單的 `file`、`POST /api/jobs/{job_id}/selections` 的 `keys` 與打包結果的 `failures[].file` 都改為新的檔名，API 的格式不變
  - screen name 可能含底線，但推文 ID 只含數字，因此檔名不會重複（媒體清單的 key `{作者}_{推文 ID}` 原本就以同樣的方式拆開），依檔名排序時同一則推文的檔案也會排在一起
  - Web：部署前建立、還沒過期的工作，媒體清單是舊的格式，打包的 zip 仍然分資料夾；重新建立工作即可
  - CLI：0.3.1 以前下載到 `{screen_name}/{tweet_id}/` 資料夾的檔案不會被視為已存在，同一則推文再下載一次時會以新的檔名重新下載（舊的檔案不會刪除）
- Web：「一併下載被引用推文的媒體」的說明改為「被引用推文的媒體會以原作者與原推文命名。」
- 沒有新的 AWS 資源或權限，CD 不需要重新執行 bootstrap

## [0.3.1] - 2026-09-30

### 修正

- Web：以「加入主畫面」的網頁 App（iOS）打開時，0.3.0 更新後畫面一片空白。網頁檔案原本上傳時沒有 `Cache-Control`，瀏覽器依最後修改時間自行快取數小時；網頁 App 的快取與 Safari 分開，更新後沿用舊的 `index.html`（沒有載入新增的 `url-list.js`）卻取得新的 `app.js`，`TweetUrlList` 未定義而整個程式沒有執行
  - `scripts/deploy.sh` 上傳網頁檔案時一律加上 `Cache-Control: no-cache`：瀏覽器每次載入都向 CloudFront 確認有沒有新版，沒有變更時只回應 `304`、不重新下載
  - `aws s3 sync` 會略過沒有變更的檔案（這些檔案就不會加上標頭），改為先以 `aws s3 cp --recursive` 上傳全部檔案，再以 `sync --delete` 刪除已經不存在的檔案
  - 已經出現空白的網頁 App，刪除主畫面的圖示後重新加入即可恢復；0.3.1 部署後，舊的快取過期（最多數小時）也會恢復
  - 新增 `tests/test_deploy_script.py`：以假的 sam、uv、aws 執行部署腳本，檢查上傳的參數與順序

## [0.3.0] - 2026-09-30

### 變更

- Web：推文網址改為一格一則（`web/url-list.js` 的 `TweetUrlList`），取代原本每行一個網址的多行文字框
  - 貼上網址或按 Enter 且網址有效時，自動新增下一格並把焦點移過去；網址無效時留在原本那一格、顯示錯誤並選取內容，直接貼上就能取代。在既有內容中間貼上時照瀏覽器預設處理。空白的最後一格按 Enter 會送出表單；輸入法組字中的 Enter 不處理
  - 一次貼上多個網址時自動拆成多格：逐行以空白與逗號（含全形與頓號）分開，只取出有效的推文網址或 ID（同一行的其他文字略過）；一行中沒有有效網址時整行放進一格並標示錯誤。重複的推文與超過上限的部分不加入，並在清單下方說明
  - 每格右側有移除按鈕，只剩一格時改為清空內容；清單上方顯示「已填／上限」的計數。與前面的格子是同一則推文時標示重複（以推文 ID 比對，不同網址形式也算）
  - 網址規則與後端的 `tweet_url.parse_tweet_id` 相同（`parseTweetId`），送出後仍由伺服器驗證；後端回報的無效網址標示在對應的格子
  - 上限跟著部署參數 `MaxTweetsPerJob`：取得 `GET /api/quota` 的回應前先使用預設的 20；上限在輸入後變小時不刪除內容，送出時提示
- API：`GET /api/quota` 另外回傳 `max_tweets_per_job`（`MaxTweetsPerJob` 的值）。沒有新的 AWS 資源或權限，CD 不需要重新執行 bootstrap

## [0.2.0] - 2026-09-28

### 新增

- Web：頁首標題右側以小字顯示版本號（例如 `v0.2.0`）。`scripts/deploy.sh` 以 `uv version --short --offline` 讀取 `pyproject.toml` 的版本，寫進 `web/config.json` 的 `version`；沒有或格式不正確時不顯示
- 使用者可以在登入畫面申請邀請，由管理員核准後才寄出邀請信
  - API：`POST /api/invitation-requests`（**不需要登入**，template 中唯一的 `Auth: Authorizer: NONE`），body 為 `{"email": "..."}`，回應 `202` 與固定的訊息，不透露電子郵件是否已有帳號或已經申請過；格式不正確回應 `400`
  - 防濫用：同一個 IP 每小時的申請次數（`InvitationRequestsPerIpPerHour`，預設 3）與整個服務每天的新申請數量（`InvitationRequestDailyLimit`，預設 20）有上限，超過回應 `429`。計數存在每日用量資料表，以條件式更新避免超過上限；IP 只保存雜湊值，2 小時後由 TTL 刪除。IP 取自 CloudFront 附加在 `X-Forwarded-For` 的值
  - 申請以新的狀態 `requested`（待核准）存在邀請資料表；已有帳號、已經申請過或已有邀請紀錄的電子郵件不會重複建立，也不用掉每日名額
  - 管理 API：`POST /api/admin/invitations/reject` 拒絕申請（狀態 `rejected`，保留 30 天，這段期間同一個電子郵件再申請不會列出）；核准沿用 `POST /api/admin/invitations`，寄信額度用完時照常排到隔天
  - Web：登入畫面新增「申請邀請」對話框；管理後台的「邀請管理」新增「待核准」統計卡、「待核准」與「已拒絕」篩選，以及「核准」「拒絕」按鈕（拒絕前會先確認）；「邀請者」欄改為「處理者」

### 變更

- API Lambda 新增環境變數 `XMD_INVITATION_REQUESTS_PER_IP_PER_HOUR`、`XMD_INVITATION_REQUEST_DAILY_LIMIT`（申請邀請沿用既有的 DynamoDB 與 `cognito-idp:AdminGetUser` 權限），以及 `XMD_ORIGIN_VERIFY_SECRET_ID`（來源驗證值的 secret ARN，見下方「安全性」）與讀取這個 secret 的權限
- CD：CloudFormation 執行角色新增 Secrets Manager 權限（限 `<stack 名稱>/` 開頭的 secret，另加沒有資源 ARN 的 `secretsmanager:GetRandomPassword`）。**已經設定 CD 的環境，合併這個版本前要先依部署指南 14.5 重新執行 `scripts/bootstrap-cd.sh`**，否則部署會在建立 secret 時失敗
- stack 輸出值 `ApiUrl` 的說明改為「直接呼叫會被拒絕」

### 安全性

- API 只接受經由 CloudFront 轉送的請求。CloudFront 轉送 `/api/*` 時以 `X-Origin-Verify` 標頭附加一個驗證值：第一次部署時由 Secrets Manager 產生（`OriginVerifySecret`，64 個英數字元），以 dynamic reference 交給 CloudFront；API Lambda 從 Secrets Manager 讀取（每個執行環境一次），在處理任何路由之前以固定時間比對，不符時回應 `403`「請透過網站使用這個服務」。驗證值不寫進 log、錯誤訊息或環境變數
  - 知道 API Gateway 的網址也無法繞過 CloudFront 直接呼叫；`X-Forwarded-For` 中的使用者 IP 因此可以信任，申請邀請的每個 IP 上限無法以偽造的標頭繞過
  - 部署這個版本時，CloudFront 更新完成前（約數分鐘），部分 API 請求可能回應 `403`，更新完成後恢復
  - Secrets Manager 每個 secret 每月約 0.40 美元

## [0.1.1] - 2026-09-28

### 新增

- API：`GET /api/passkeys` 回應使用者是否已經註冊 Passkey（`{"registered": true}`）。除了 ID token，另外以 `X-Cognito-Access-Token` 標頭帶入 access token；API Lambda 以它呼叫 Cognito 的 `ListWebAuthnCredentials`（不經過 IAM，Lambda 角色不需要額外權限），access token 不寫進 log

### 變更

- Web：登入後在 `localStorage` 另外保存 access token，與 ID token 一起換新；0.1.0 保存的登入狀態沒有 access token，第一次查詢 Passkey 時自動以 refresh token 換新

### 修正

- Web：已經註冊 Passkey 的使用者，下載頁不再顯示「改用 Passkey 登入」的提示。提示一開始隱藏，每次載入頁面查詢一次，還沒有 Passkey 才顯示；查詢失敗時不顯示。頁面下方的「新增 Passkey」保留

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
- Cognito 邀請制登入：密碼或 Passkey（managed login v2）；Web 以 Authorization Code + PKCE 取得 token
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

[0.3.3]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.3.3
[0.3.2]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.3.2
[0.3.1]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.3.1
[0.3.0]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.3.0
[0.2.0]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.2.0
[0.1.1]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.1.1
[0.1.0]: https://github.com/leoho0722/x-media-downloader/releases/tag/release-v0.1.0
