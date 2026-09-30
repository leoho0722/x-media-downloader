# GitHub Actions 自動部署

設定一次後，每次合併到 `main` 都會先跑 CI，通過後由 GitHub Actions 自動部署 X 媒體下載器的第二版（AWS Lambda + Web 介面）。

- **本機不需要安裝任何工具**：一次性的 AWS 設定都在瀏覽器中的 AWS CloudShell 完成。
- **GitHub 上不存放 AWS 金鑰**：GitHub Actions 以 OIDC 取得暫時的 AWS 權限。

依第 1 節到第 13 節的順序做完即可使用；第 14 節以後是日常維運、疑難排解與移除。

> 兩種部署方式的比較見[部署指南總覽](DEPLOY.md)。想在自己的電腦建置與部署，請改看[本地部署](deploy-local.md)。

## 目錄

1. [流程總覽](#1-流程總覽)
2. [準備帳號](#2-準備帳號)
3. [選擇區域](#3-選擇區域)
4. [建立登入 AWS 主控台的身分](#4-建立登入-aws-主控台的身分)
5. [在 AWS CloudShell 取得程式碼](#5-在-aws-cloudshell-取得程式碼)
6. [建立 AWS 端的 CD 資源（bootstrap）](#6-建立-aws-端的-cd-資源bootstrap)
7. [建立 GitHub Environment 與變數](#7-建立-github-environment-與變數)
8. [（選用）覆寫部署參數](#8-選用覆寫部署參數)
9. [保護 `main` 分支](#9-保護-main-分支)
10. [執行第一次部署](#10-執行第一次部署)
11. [設定第一位管理員](#11-設定第一位管理員)
12. [設定 X API Bearer Token](#12-設定-x-api-bearer-token)
13. [確認服務正常](#13-確認服務正常)
14. [日常維運](#14-日常維運)
15. [疑難排解](#15-疑難排解)
16. [移除所有資源](#16-移除所有資源)

---

## 1. 流程總覽

```mermaid
flowchart LR
    Prep["準備（2～4）"] --> Shell["CloudShell<br>取得程式碼（5）"]
    Shell --> Boot["bootstrap（6）"]
    Boot --> GitHub["GitHub 設定（7～9）"]
    GitHub --> Deploy["第一次部署（10）"]
    Deploy --> Admin["第一位管理員（11）"]
    Admin --> Token["Bearer Token（12）"]
    Token --> Check["確認服務（13）"]
```

每一步都在瀏覽器中完成：

| 在哪裡 | 做什麼 |
| --- | --- |
| AWS 主控台與 CloudShell | 建立身分、bootstrap、邀請第一位管理員、移除資源 |
| GitHub | 建立 Environment 與變數、保護 `main`、執行部署 |
| X Developer Console | 取得 Prod App 的 Bearer Token |
| 部署好的 Web 介面 | 設定 Bearer Token、邀請其他使用者 |

設定完成後，部署的流程是：push 到 `main`（例如合併 Pull Request）→ 執行 `.github/workflows/cd.yml` → 先跑 CI（lint、測試、template 與 workflow 檢查）→ 通過後在 GitHub Environment `production` 部署 → 在 Environment 顯示 Web 網址。

部署後 AWS 帳號中會有 CloudFormation stack `x-media-downloader`，包含的資源見[總覽的「部署了什麼」](DEPLOY.md#部署了什麼)。

---

## 2. 準備帳號

| 需要 | 說明 |
| --- | --- |
| AWS 帳號 | 設定期間需要能建立 IAM 角色與 CloudFormation stack 的權限（例如 `AdministratorAccess`），第 4 節說明怎麼建立。設定完成後，日常部署不需要個人的 AWS 權限。 |
| GitHub repository 的管理權限 | 設定 Environments、變數與分支保護。 |
| X Developer 帳號 | 需要可以讀取推文（`GET /2/tweets`）的 X API 方案，並有一個部署用的 App（Prod），第 12 節會用到它的 Bearer Token。本機以 CLI 測試時建議另建 Dev App（見 [README](../README.md#第一版cli)）。 |
| 可收信的電子郵件 | 第一位管理員的帳號。 |

---

## 3. 選擇區域

這份文件以東京（`ap-northeast-1`）為例。第 4 節的 IAM Identity Center、第 5 節的 CloudShell 與之後的部署都使用這個區域：在 AWS 主控台右上角切換區域，CloudShell 會自動使用主控台目前的區域。

> 區域需要支援 Lambda 的 Python 3.14（arm64）執行環境與 Cognito 的 Passkey；主要的商用區域都支援。部署後要換區域，需要在新區域重新設定與部署，使用者也要重新邀請。

---

## 4. 建立登入 AWS 主控台的身分

bootstrap 與邀請管理員要在 AWS 主控台的 CloudShell 中，以有管理權限的身分執行。**不要使用 root 使用者**（註冊 AWS 時用的電子郵件帳號）：root 擁有帳號的全部權限、無法限制，只適合做帳號層級的管理。

AWS 帳號由公司或他人管理時，請管理者提供有 `AdministratorAccess`（或相當權限）、可以登入主控台的身分，直接跳到第 5 節。

**先保護 root 使用者**：以 root 登入 [AWS 主控台](https://console.aws.amazon.com/) → 右上角帳號名稱 →「Security credentials」→「Multi-factor authentication (MFA)」→「Assign MFA device」，建議使用 Passkey 或驗證器 App。

接著擇一建立日常使用的身分：

| 選項 | 登入方式 | 適合 |
| --- | --- | --- |
| **1. IAM Identity Center（建議）** | 從 AWS access portal 登入，取得暫時權限 | 大多數情況 |
| **2. IAM 使用者** | 以帳號 ID、使用者名稱與密碼登入主控台 | 無法啟用 AWS Organizations 的帳號 |

兩種選項都不需要建立存取金鑰。

### 選項 1：IAM Identity Center（建議）

1. 以 root 登入 AWS 主控台，右上角先切換到第 3 節選的區域。IAM Identity Center 會以目前的區域作為主要區域，之後無法更換。
2. 搜尋並開啟「IAM Identity Center」→「Enable」，選擇**搭配 AWS Organizations 啟用**（organization instance）。帳號還沒有 organization 時，AWS 會以這個帳號建立一個（這個帳號成為 management account，不另外收費）。
   - **不要選「account instance」**：account instance 沒有 permission set，無法用來登入 AWS 帳號。
   - 執行個體設定選「**單一區域執行個體**」（single-Region instance）。「多區域執行個體」會另外建立客戶管理的 KMS 多區域金鑰（主要金鑰與複本各每月 1 美元），並把 IAM Identity Center 複寫到另一個區域，讓主要區域故障時仍能登入 AWS 帳號。這個身分只用在部署與維運，服務的使用者以 Cognito 登入，不受影響；主要區域故障時也可以改用 root 登入。之後真的需要時，可以再複寫到其他區域。
   - AWS Organizations 會寄驗證信到帳號的電子郵件，連結 24 小時內有效，請點選完成驗證。
3. 左側「Users」→「Add user」：填使用者名稱、電子郵件與姓名，密碼選「Send an email to this user with password setup instructions」→「Next」（不需要加入群組）→「Add user」。收到邀請信後按「Accept invitation」設定密碼，並依畫面指示註冊 MFA 裝置。
4. 左側「Permission sets」→「Create permission set」→「Predefined permission set」→ 選 **AdministratorAccess** →「Next」→ 其餘維持預設 →「Create」。
5. 左側「AWS accounts」→ 勾選要部署的帳號 →「Assign users or groups」→ 在「Users」分頁勾選第 3 步的使用者 →「Next」→ 勾選 **AdministratorAccess** →「Next」→「Submit」。
6. 回到「Dashboard」，在「Settings summary」記下 **AWS access portal URL**（例如 `https://d-xxxxxxxxxx.awsapps.com/start`）。

之後的登入方式：開啟 AWS access portal URL → 以第 3 步的使用者登入 → 展開帳號 → 按 **AdministratorAccess** 開啟主控台。不再使用 root。

> IAM Identity Center 的使用者**只能從 AWS access portal URL 登入**（網址也在第 3 步的邀請信中）。一般的 AWS 主控台登入頁會要求輸入帳號 ID 或別名，那是給 IAM 使用者用的，Identity Center 的使用者名稱與密碼在那裡無法登入。帳號 ID（12 位數字）屬於 AWS 帳號而不是使用者，可以在 access portal 的帳號清單、主控台右上角的帳號選單，或以 `aws sts get-caller-identity` 查到。

### 選項 2：IAM 使用者

1. 以 root 登入 AWS 主控台，開啟「IAM」→「Users」→「Create user」。
2. 填使用者名稱（例如 `xmd-admin`），勾選「Provide user access to the AWS Management Console」→ 選「I want to create an IAM user」→ 設定主控台密碼 →「Next」。
3. 選「Attach policies directly」→ 勾選 **AdministratorAccess** →「Next」→「Create user」。
4. 記下畫面上的主控台登入網址（`https://<帳號 ID>.signin.aws.amazon.com/console`）。
5. 以這個使用者登入後，到右上角使用者名稱 →「Security credentials」→「Assign MFA device」設定 MFA。

之後以這個使用者登入主控台，不再使用 root。

---

## 5. 在 AWS CloudShell 取得程式碼

AWS CloudShell 是 AWS 主控台內建的終端機：已安裝 AWS CLI 與 Git，並直接使用主控台目前的登入身分與區域，不需要另外設定認證。bootstrap（第 6 節）與邀請管理員（第 11 節）的腳本都在這裡執行。

### 5.1 建立 GitHub 存取權杖

repository 是私有的，在 CloudShell 中 clone 時需要 GitHub 的 personal access token（只在這裡使用，權限為唯讀）：

1. GitHub 右上角頭像 →「Settings」→「Developer settings」→「Personal access tokens」→「Fine-grained tokens」→「Generate new token」。
2. **Token name** 填 `cloudshell-xmd`；**Expiration** 選 7 天；**Repository access** 選「Only select repositories」，並選擇 `x-media-downloader`。
3. **Permissions → Repository permissions** 中，把 **Contents** 設為「Read-only」。
4. 按「Generate token」，複製畫面上的 token（只會顯示一次）。

> 公開的 repository 不需要這一步，clone 時也不會詢問帳號與密碼。

### 5.2 開啟 CloudShell 並 clone

1. 以第 4 節的身分登入 AWS 主控台，確認右上角是第 3 節選的區域。
2. 按主控台上方工具列的 **CloudShell** 圖示（或搜尋「CloudShell」），等待終端機啟動。
3. 確認目前的身分與區域：

   ```bash
   aws sts get-caller-identity
   echo "$AWS_REGION"
   ```

   `Arn` 應該是 `…:assumed-role/AWSReservedSSO_AdministratorAccess_…/<使用者名稱>`（選項 1）或 `…:user/xmd-admin`（選項 2），結尾**不是** `:root`；`AWS_REGION` 應該是第 3 節選的區域。

4. 取得程式碼：

   ```bash
   git clone https://github.com/leoho0722/x-media-downloader.git
   cd x-media-downloader
   ```

   `Username` 輸入 GitHub 帳號，`Password` 貼上 5.1 的 token（畫面不會顯示）。

CloudShell 的注意事項：

- home 目錄中的檔案（包含 clone 的 repository）會保留；一段時間沒有操作會中斷連線，重新開啟後執行 `cd ~/x-media-downloader` 即可。
- 每個區域的 CloudShell 是各自獨立的環境，檔案不共用；請一律在第 3 節選的區域操作。
- 之後需要最新的程式碼時，在 repository 中執行 `git pull`（會再次詢問帳號與 token；token 過期時依 5.1 重新建立）。

---

## 6. 建立 AWS 端的 CD 資源（bootstrap）

在 CloudShell 的 repository 目錄執行（每個 AWS 帳號與區域只需要一次）：

```bash
scripts/bootstrap-cd.sh "$AWS_REGION"
```

腳本會以 `deploy/cd-bootstrap.yaml` 建立 CloudFormation stack **`xmd-github-cd`**：

| 資源 | 說明 |
| --- | --- |
| GitHub OIDC provider | 讓 GitHub Actions 以 OIDC token 換取暫時的 AWS 憑證。一個帳號只能有一個，腳本偵測到帳號已經有時會沿用；刪除 bootstrap stack 時會保留。 |
| GitHub Actions 部署角色 | 只有 `leoho0722/x-media-downloader` 在 `production` Environment 執行的 job 能取得（以 repository 與 owner 的數字 ID 比對，見下方補充）。只能部署 `x-media-downloader` stack、上傳建置產物、同步網頁 bucket 與清除 CloudFront 快取。 |
| CloudFormation 執行角色 | 只有 CloudFormation 能取得，用來建立 `template.yaml` 中的資源；IAM、Lambda、DynamoDB、S3、Secrets Manager 等權限限縮在這個 stack 建立的資源名稱。 |
| SAM 建置產物 bucket | 存放每次部署上傳的 Lambda 套件，30 天後自動刪除。 |

執行成功後，最後會印出類似下面的內容，**請保留這些值**，第 7 節會用到：

```text
  AWS_REGION                  ap-northeast-1
  AWS_DEPLOY_ROLE_ARN         arn:aws:iam::123456789012:role/xmd-github-cd-GitHubDeployRole-AbCdEf
  AWS_CFN_EXECUTION_ROLE_ARN  arn:aws:iam::123456789012:role/xmd-github-cd-CloudFormationExecutionRole-GhIjKl
  SAM_ARTIFACTS_BUCKET        xmd-github-cd-artifactsbucket-mnopqr
```

最後一段是部署角色接受的 OIDC token `sub`，CD 無法取得部署角色時用來比對（見 15.1）：

```text
  repo:leoho0722@73574800/x-media-downloader@1390037948:environment:production
```

之後忘記這些值時，可以在 CloudShell 查詢：

```bash
aws cloudformation describe-stacks \
  --stack-name xmd-github-cd \
  --query "Stacks[0].Outputs" \
  --output table
```

補充：

- 腳本可以重複執行（沿用第一次對 OIDC provider 的選擇），沒有變更時不會做任何事；修改 `deploy/cd-bootstrap.yaml` 後重新執行即可更新（見 14.5）。
- 部署角色比對的是 GitHub 簽發的 OIDC token 中的 `sub`。GitHub 從 2026-07-15 起，新建立（以及改名、移轉）的 repository 使用 immutable 格式：owner 與 repository 名稱後面以 `@` 接上數字 ID，例如 `repo:leoho0722@73574800/x-media-downloader@1390037948:environment:production`。repository 名稱之後被別人重新註冊，ID 也不會相同，因此無法冒用。腳本預設使用這個 repository 的 owner ID `73574800` 與 repository ID `1390037948`；repository **改名或移轉**後 `sub` 中的名稱會改變，要重新執行 bootstrap。
- fork 到其他 repository、改用其他 Environment 或 stack 名稱時，以環境變數指定。指定 `GITHUB_REPOSITORY` 時必須一併指定該 repository 的 owner ID 與 repository ID：

  ```bash
  GITHUB_REPOSITORY=<owner>/<repo> \
  GITHUB_OWNER_ID=<owner ID> \
  GITHUB_REPOSITORY_ID=<repository ID> \
  GITHUB_ENVIRONMENT=production \
  STACK_NAME=x-media-downloader \
  scripts/bootstrap-cd.sh "$AWS_REGION"
  ```

  兩個 ID 可以在已登入 GitHub CLI 的電腦查詢：`gh api repos/<owner>/<repo> --jq '.owner.id, .id'`（第一行是 owner ID，第二行是 repository ID）。`STACK_NAME` 請使用小寫英數字與 `-`，且第 7 節的 GitHub 變數 `STACK_NAME` 要設成相同的值。

---

## 7. 建立 GitHub Environment 與變數

### 7.1 建立 Environment `production`

1. 開啟 GitHub repository，進入 **Settings → Environments**。
2. 按 **New environment**，名稱輸入 `production`（必須與 bootstrap 時相同），按 **Configure environment**。
3. 在 **Deployment branches and tags** 選擇 **Selected branches and tags**，按 **Add deployment branch or tag rule**，輸入 `main`。這樣只有 `main` 能部署。
4. （選用）需要人工核准才部署時，勾選 **Required reviewers** 並加入核准者。每次部署前，GitHub 會等核准者在 Actions 頁面按下核准。

### 7.2 設定變數

在 `production` Environment 頁面的 **Environment variables** 按 **Add environment variable**，依序加入第 6 節取得的值。這些都是**變數（Variables）**，不是 Secrets（ARN 與 bucket 名稱不是祕密）。

| 變數 | 必填 | 值 |
| --- | --- | --- |
| `AWS_REGION` | 是 | 部署的區域，例如 `ap-northeast-1` |
| `AWS_DEPLOY_ROLE_ARN` | 是 | GitHub Actions 部署角色的 ARN |
| `AWS_CFN_EXECUTION_ROLE_ARN` | 是 | CloudFormation 執行角色的 ARN |
| `SAM_ARTIFACTS_BUCKET` | 是 | SAM 建置產物 bucket 的名稱 |
| `SAM_PARAMETER_OVERRIDES` | 否 | 覆寫 `template.yaml` 的參數（見第 8 節） |
| `STACK_NAME` | 否 | 預設 `x-media-downloader`；要與 bootstrap 時相同 |

> 還沒設定這些變數時，CD 會**略過部署**並在執行結果留下警告，不會失敗；只設定了一部分則會失敗並列出缺少的變數。

---

## 8. （選用）覆寫部署參數

`template.yaml` 的參數（每日工作上限、寄信額度、Cognito 網域前綴等，完整列表見 [README 的參數表](../README.md#部署參數)）都有預設值。要修改時，把「參數=值」以空白分隔，設成 `production` Environment 的變數 `SAM_PARAMETER_OVERRIDES`，例如：

```text
AuthDomainPrefix=my-xmd DailyJobLimit=30 EmailDailyLimit=40
```

- 變數中的參數每次部署都會套用；**沒有列出的參數沿用上一次部署的值**（第一次部署時為預設值）。
- 從變數中刪除某個參數，不會把它改回預設值；要改回時請明確寫出預設值（例如 `DailyJobLimit=20`）。
- 修改後要重新執行 CD（見 14.2）才會生效。

---

## 9. 保護 `main` 分支

能 push 到 `main` 的人就能部署（包括修改 Lambda 的 IAM 權限），建議設定保護規則：

1. 進入 **Settings → Rules → Rulesets**，按 **New ruleset → New branch ruleset**。
2. **Target branches** 加入 `main`（Include default branch）。
3. 勾選：
   - **Restrict deletions**、**Block force pushes**
   - **Require a pull request before merging**
   - **Require status checks to pass**，加入 `Lint & Test`
4. 按 **Create**。

---

## 10. 執行第一次部署

`cd.yml` 要在 `main` 上才會被 GitHub 執行，因此第一次部署的方式是：

- **合併含有 `cd.yml` 的 Pull Request 到 `main`**：合併後自動開始。
- 或者，`cd.yml` 已經在 `main` 上時：到 **Actions** 頁面，左側選 **CD**，按 **Run workflow**，Branch 選 `main`，再按 **Run workflow**。

在 Actions 頁面點進這次執行，可以看到兩個 job：

1. **CI / Lint & Test**：lint、測試與各種檢查，約 1 分鐘。
2. **部署到 production**：建置 Lambda 套件、`sam deploy`、同步網頁、清除 CloudFront 快取。第一次部署會建立 CloudFront distribution 等資源，約需 10～20 分鐘；之後的部署通常幾分鐘內完成。

有設定 Required reviewers 時，第 2 個 job 會停在「Waiting」，核准者按 **Review deployments → Approve and deploy** 後才開始。

部署成功後：

- 執行頁面的 **Summary** 會顯示「已部署到 production：https://xxxx.cloudfront.net」。
- repository 首頁右側的 **Deployments → production** 也會顯示 Web 網址。

---

## 11. 設定第一位管理員

使用者只能由管理員邀請，因此第一位管理員要在 CloudShell 以腳本建立（CloudShell 中斷過時，先執行 `cd ~/x-media-downloader`）。

1. 邀請自己：

   ```bash
   scripts/invite-user.sh you@example.com
   ```

2. 收信：寄件者為 Cognito（`no-reply@verificationemail.com`），信中有**臨時密碼**與「前往登入」連結。沒收到時請檢查垃圾郵件。臨時密碼 7 天內有效。
3. 開啟信中的連結（也就是 Web 網址），按「登入」，輸入電子郵件與臨時密碼，依畫面設定新密碼。
4. 回到 CloudShell，把自己加入 `admins` 群組：

   ```bash
   scripts/add-admin.sh you@example.com
   ```

5. 回到 Web 介面，**登出後重新登入**（群組資訊在登入時才會寫進 token）。頁首出現「管理後台」即完成。
6. （建議）按「新增 Passkey」，改用 Face ID、Touch ID 或裝置螢幕鎖登入。

之後的使用者請在「管理後台 → 邀請管理 → 新增邀請」邀請。每天可寄出的信件數量有上限（預設 50 封），超過時邀請會自動排到隔天寄出。

使用者也可以在 Web 的登入畫面按「申請邀請」自行申請。申請會以「待核准」列在「管理後台 → 邀請管理」，按「核准」才會寄出邀請信，按「拒絕」則不寄信。同一個 IP 每小時最多申請 3 次、每天最多接受 20 件申請，可用部署參數 `InvitationRequestsPerIpPerHour`、`InvitationRequestDailyLimit` 調整（見 [README 的參數表](../README.md#部署參數)）。

---

## 12. 設定 X API Bearer Token

部署的服務使用 **Prod** App 的 Bearer Token 呼叫 X API。它加密存放在 SSM Parameter Store，GitHub 與 CD 都不會接觸這個值；在設定之前，下載工作會失敗。

1. 登入 [X Developer Console](https://developer.x.com/)，開啟部署用的 App（Prod）的「Keys and tokens」頁面，在 **Bearer Token** 按「Generate」並複製（只會顯示一次；已經有且還保存著時可以沿用，按「Regenerate」會讓舊的失效）。
2. 在 Web 介面開啟「管理後台 → 憑證管理」，在「X API Bearer Token」按「設定 token」，貼上後按「儲存」。
3. 狀態變成「已設定」，並顯示 token 的末 4 碼即完成。

不需要設定 App 的「User authentication settings」（OAuth 2.0 PKCE）：本服務以 App-only 的 Bearer Token 讀取公開推文，原因見 [README 的「需求」](../README.md#需求)。

---

## 13. 確認服務正常

1. 以管理員登入 Web 介面。
2. 在「新增下載」貼上一則含照片或影片的公開推文網址，按「開始下載」。
3. 幾秒後工作狀態變為「已完成」，下方出現 Gallery（推文中的照片與影片縮圖）。
4. 按「全部下載（zip）」，等待打包完成後瀏覽器會開始下載 zip。解壓縮後確認檔案為原始畫質。
5. 到「管理後台 → 用量總覽」，確認今天的下載工作數量增加了 1。

如果任何一步失敗，見第 15 節。

---

## 14. 日常維運

### 14.1 更新程式

合併 Pull Request 到 `main` 即自動部署。需要重新部署同一個版本時，到 **Actions** 頁面選 **CD** → **Run workflow**。

### 14.2 修改部署參數

修改 `production` Environment 的變數 `SAM_PARAMETER_OVERRIDES`（寫法與規則見第 8 節），再到 **Actions** 頁面手動執行 CD。

### 14.3 更換 X API Bearer Token

在「管理後台 → 憑證管理」按「更換 token」輸入新的 Bearer Token。下一個下載工作就會使用新值。

### 14.4 查看 log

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

要看更詳細的 log，在 `SAM_PARAMETER_OVERRIDES` 加上 `LogLevel=DEBUG` 後重新執行 CD；看完後改成 `LogLevel=INFO` 再執行一次（只刪除這一項不會改回來，見第 8 節）。

### 14.5 更新 CD 的 AWS 資源（bootstrap）

`template.yaml` 使用新的 AWS 服務、部署時遇到權限不足，或 `deploy/cd-bootstrap.yaml` 有其他變更（例如部署角色的信任條件）時：

1. （權限不足時）以 Pull Request 在 `deploy/cd-bootstrap.yaml` 的 `CloudFormationExecutionRole` 加上對應的權限，並合併到 `main`。
2. 在 CloudShell 更新程式碼並重新執行 bootstrap：

   ```bash
   cd ~/x-media-downloader
   git pull
   scripts/bootstrap-cd.sh "$AWS_REGION"
   ```

3. 到 **Actions** 頁面重新執行 CD。

### 14.6 更新工具版本

CD 使用的工具版本寫在 `.github/workflows/cd.yml`（SAM CLI、uv、各個 action）與 `.github/workflows/ci.yml`（cfn-lint、actionlint、shellcheck）。更新 SAM CLI 時，建議一併更新 `.devcontainer/devcontainer.json` 中的版本。

---

## 15. 疑難排解

### 15.1 GitHub Actions

| 症狀 | 原因與處理 |
| --- | --- |
| CD 成功，但出現「略過部署」警告 | 還沒設定 `production` Environment 的變數（第 7 節）。設定後手動執行 CD。 |
| CD 失敗：「部署設定不完整」 | 只設定了部分變數，依錯誤訊息補上缺少的變數。 |
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | job 的 OIDC token `sub` 與部署角色接受的不同。比對失敗 job 中「顯示 OIDC token 的 sub」印出的值，與 bootstrap 最後印出的值（或 stack `xmd-github-cd` 的輸出值 `DeployRoleSubject`）：<br>・stack `xmd-github-cd` 沒有輸出值 `DeployRoleSubject`：部署角色是以舊版的 bootstrap 建立的，只接受沒有數字 ID 的舊格式（`repo:leoho0722/x-media-downloader:…`）。依 14.5 的第 2、3 步更新程式碼並重新執行 bootstrap，再重新執行 CD。<br>・Environment 名稱不同（例如大小寫）：Environment 要命名為 `production`。<br>・repository 名稱或 ID 不同：fork、改名或移轉後，依第 6 節的補充以 `GITHUB_REPOSITORY`、`GITHUB_OWNER_ID`、`GITHUB_REPOSITORY_ID` 重新 bootstrap。<br>兩者相同時，確認 `AWS_DEPLOY_ROLE_ARN` 沒有貼錯。 |
| `Could not load credentials` 或區域錯誤 | `AWS_REGION` 必須與 bootstrap 時的區域相同。 |
| Actions 頁面沒有「Run workflow」按鈕 | `cd.yml` 還不在 `main` 上。先合併 Pull Request。 |
| 部署 job 一直顯示 Waiting | Environment 設定了 Required reviewers，需要核准；或 **Deployment branches** 不允許目前的分支。 |

### 15.2 CloudShell

| 症狀 | 原因與處理 |
| --- | --- |
| `git clone` 出現 `Authentication failed` 或 `Repository not found` | token 錯誤、已過期，或沒有授權這個 repository。依 5.1 重新建立，並確認 **Repository access** 選了這個 repository、**Contents** 為「Read-only」。 |
| 找不到先前 clone 的資料夾 | 每個區域的 CloudShell 各自獨立，確認主控台右上角的區域；或 CloudShell 長時間沒有使用，home 目錄被清除，重新 clone 即可。 |
| `aws sts get-caller-identity` 的 `Arn` 結尾是 `:root` | 正以 root 登入主控台。登出後改用第 4 節建立的身分。 |
| 腳本出現 `... is not authorized to perform: <動作>` | 主控台身分的權限不足。確認 permission set 或 IAM 使用者附加了 `AdministratorAccess`。 |
| 登入 AWS access portal 後看不到任何帳號 | 還沒把使用者與 permission set 指派到帳號，依第 4 節選項 1 的第 5 步指派。 |
| 登入頁要求輸入帳號 ID（Account ID）或別名 | 開到的是 IAM 使用者的登入頁。IAM Identity Center 的使用者要從 AWS access portal URL 登入（第 4 節選項 1 第 6 步記下的網址，也在邀請信中）。 |

### 15.3 CloudFormation

失敗原因可在 AWS 主控台的 **CloudFormation → Stacks → `x-media-downloader` → Events** 找到，或在 CloudShell 執行：

```bash
aws cloudformation describe-stack-events \
  --stack-name x-media-downloader \
  --query "reverse(StackEvents[?contains(ResourceStatus, 'FAILED') && ResourceStatusReason!='Resource creation cancelled'])[].[LogicalResourceId, ResourceStatusReason]" \
  --output table
```

最上面那一列就是最先失敗的資源，通常就是根本原因。其他資源只會顯示「Resource creation cancelled」（被連帶取消），這個指令已經過濾掉。

| 症狀 | 原因與處理 |
| --- | --- |
| `... is not authorized to perform: <動作>` | CloudFormation 執行角色缺少權限。依 14.5 補上後重新部署。 |
| Cognito 網域已被使用（`UserPoolDomain` 失敗） | 預設前綴 `xmd-<帳號 ID>` 已被同一帳號的其他 stack 使用。以參數 `AuthDomainPrefix` 指定其他前綴（小寫英數字與 `-`，見第 8 節）。 |
| stack 狀態為 `ROLLBACK_COMPLETE` | 第一次部署失敗後，stack 無法直接更新，必須先刪除（CD 的部署角色沒有刪除 stack 的權限）。修正原因後，在 CloudShell 執行 `aws cloudformation delete-stack --stack-name x-media-downloader`，等刪除完成後重新執行 CD。 |
| `UPDATE_ROLLBACK_COMPLETE` | 更新失敗並已還原成上一版，服務仍可使用。修正原因後重新部署即可。 |

### 15.4 Web 與下載

| 症狀 | 原因與處理 |
| --- | --- |
| 部署後網頁仍是舊版 | CloudFront 清除快取需要幾分鐘；或瀏覽器快取，強制重新整理（Ctrl/Cmd + Shift + R）。 |
| 加到主畫面的網頁 App 打開後一片空白，用瀏覽器打開卻正常 | 網頁 App 沿用了更新前快取的舊檔案（0.3.1 以前的部署沒有設定 `Cache-Control`）。刪除主畫面的圖示後，從瀏覽器重新加入即可；0.3.1 起每次打開都會確認是否有新版。 |
| 登入時出現 `redirect_mismatch` | 不是從 CloudFront 網址開啟。若使用自訂網域，以參數 `ExtraCallbackUrl` 加入該網址（結尾需有 `/`）。 |
| 下載工作一開始就失敗：「發生未預期的錯誤」 | 多半是還沒設定 Bearer Token，依第 12 節設定。Worker 的 log 會出現 `ParameterNotFound`。 |
| 下載工作失敗，訊息含 `HTTP 401` | Bearer Token 無效或已在 X Developer Console 重新產生，依 14.3 更換。 |
| 下載工作失敗，訊息含 `HTTP 429` | 超過 X API 方案的速率或用量限制，稍後再試或調整方案。 |
| 部分檔案「無法下載」 | 推文在建立工作後被刪除或設為不公開，其餘檔案仍會打包。 |
| 查詢工作時出現「媒體清單已過期」 | 超過保留天數（`ArchiveRetentionDays`，預設 1 天），請重新建立下載工作。 |
| 收不到邀請信 | 檢查垃圾郵件；到「管理後台 → 邀請管理」確認是否因每日寄信額度用完而排程到隔天。自己在登入畫面申請的，要等管理員核准後才會寄出。 |
| 申請邀請時出現「申請次數太多」或「今天的申請名額已滿」 | 同一個 IP 每小時與整個服務每天的申請數量有上限（`InvitationRequestsPerIpPerHour`、`InvitationRequestDailyLimit`）。稍後再試，或由管理員直接邀請。 |
| 無法新增 Passkey | Passkey 綁定在 Cognito 的登入網域；請使用支援 Passkey 的瀏覽器與裝置，並從 Web 介面的「新增 Passkey」進入。 |
| 操作時出現「請透過網站使用這個服務」（HTTP 403） | API 只接受經由 CloudFront 轉送的請求。剛部署完、CloudFront 還在更新時（約數分鐘）也會出現，稍後重新整理即可；直接呼叫 API Gateway 的網址（`ApiUrl`）會被拒絕，請改用 Web 網址的 `/api`。 |

---

## 16. 移除所有資源

> 以下操作會刪除所有使用者帳號、下載紀錄與設定，無法復原。指令都在 CloudShell 中執行。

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

4. 刪除 CD 的 AWS 資源。建置產物 bucket 設為保留，需要另外清空並刪除：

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

5. 在 GitHub 刪除 `production` Environment，並停用或刪除 `.github/workflows/cd.yml`。
6. 在 GitHub 的「Fine-grained tokens」刪除 5.1 建立的 token（過期的也可以刪除）。
7. （選用）不再需要第 4 節建立的身分時：選項 1 在 IAM Identity Center 移除帳號指派與使用者；選項 2 刪除 IAM 使用者。
