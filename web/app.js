"use strict";

/** LeoKit 的元件工廠，由 vendor/leokit/leokit.iife.js 掛在 window 上。 */
const LK = window.LeoKit;

/** 建立與查詢下載工作的 API 路徑（經 CloudFront 轉送到 API Gateway）。 */
const JOBS_API = "/api/jobs";

/** 查詢今天剩餘配額的 API 路徑。 */
const QUOTA_API = "/api/quota";

/** 邀請使用者的 API 路徑（限管理員）。 */
const INVITATIONS_API = "/api/invitations";

/** 每次最多邀請的人數，需與後端設定一致。 */
const MAX_INVITES = 10;

/** 電子郵件的基本格式；詳細驗證交給伺服器與 Cognito。 */
const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** 登入、登出後導回的網址；需與 Cognito app client 的 callback URL 一致。 */
const REDIRECT_URI = `${window.location.origin}/`;

/** 管理員的分頁；`hash` 是網址上對應的片段，重新整理後停在同一個分頁。 */
const TABS = [
  { value: "download", label: "下載", hash: "" },
  { value: "invitations", label: "邀請使用者", hash: "#invitations" },
];

/** 在 localStorage 記錄「不再顯示 passkey 提示」時使用的鍵。 */
const PASSKEY_TIP_STORAGE_KEY = "xmd.passkeyTipDismissed";

/** 每個工作最多可包含的推文數，需與後端設定一致。 */
const MAX_URLS = 20;

/** 第一次輪詢前等待的毫秒數；之後每次增加相同間隔。 */
const POLL_STEP_MS = 2000;

/** 輪詢間隔上限（毫秒），避免觸發 API 的流量限制。 */
const POLL_MAX_INTERVAL_MS = 10000;

/** 放棄輪詢前的最長等待時間（毫秒），略長於 Worker 的 15 分鐘上限。 */
const POLL_TIMEOUT_MS = 17 * 60 * 1000;

/** 超過這個毫秒數才顯示進度條，避免很快完成時閃現（LeoKit Progress 規範）。 */
const PROGRESS_DELAY_MS = 1000;

/** 各種工作狀態對應的 Badge：狀態一律由圖示加文字表達，不只靠顏色。 */
const STATUS_BADGES = {
  pending: { label: "排隊中", tone: "neutral", icon: "clock" },
  running: { label: "下載中", tone: "brand", icon: "clock" },
  succeeded: { label: "已完成", tone: "success", icon: "check" },
  failed: { label: "失敗", tone: "danger", icon: "alert" },
};

/** 各種邀請狀態對應的 Badge。 */
const INVITATION_BADGES = {
  sent: { label: "已寄出", tone: "success", icon: "check" },
  queued: { label: "排程中", tone: "warning", icon: "clock" },
  exists: { label: "已有帳號", tone: "neutral", icon: "user" },
  failed: { label: "失敗", tone: "danger", icon: "alert" },
};

/** 追蹤系統深色模式的媒體查詢；主題一律跟隨系統，不另做切換器。 */
const darkScheme = window.matchMedia("(prefers-color-scheme: dark)");

/** 顯示時間用的格式（24 小時制，到分鐘）。 */
const timeFormat = new Intl.DateTimeFormat("zh-TW", {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** 顯示日期與時間用的格式（例如配額重置、排程寄送的時間）。 */
const dateTimeFormat = new Intl.DateTimeFormat("zh-TW", {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/**
 * 登入狀態；頁面初始化後才會有值。
 * @type {null | CognitoAuth}
 */
let auth = null;

/** API 回應錯誤。 */
class ApiError extends Error {
  /**
   * @param {number} status HTTP 狀態碼。
   * @param {string} message 伺服器回傳或依狀態碼產生的錯誤訊息。
   * @param {any} [data] 回應的 JSON 內容。
   */
  constructor(status, message, data) {
    super(message);
    /** HTTP 狀態碼。 */
    this.status = status;
    /** 伺服器指出的無效推文網址。 */
    this.invalid = Array.isArray(data?.invalid) ? data.invalid : [];
    /** 每日配額用完時，伺服器回傳的配額狀態。 */
    this.quota = data?.quota ?? null;
  }
}

/**
 * 可重建的 LeoKit 文字欄位。
 *
 * LeoKit 的 TextField 是無狀態的工廠，錯誤狀態改變時以同樣的設定重建，
 * 並保留使用者已輸入的內容與焦點。
 */
class FieldSlot {
  /**
   * @param {object} options 傳給 `LeoKit.TextField` 的設定（需含 `id`）。
   */
  constructor(options) {
    /** 建立欄位的固定設定。 */
    this.options = options;
    /** 目前的錯誤訊息；沒有錯誤時為空字串。 */
    this.error = "";
    /** 目前掛在畫面上的欄位元素。 */
    this.element = LK.TextField(options);
  }

  /** 欄位內的輸入元素。 */
  get input() {
    return this.element.querySelector(".lk-input");
  }

  /** 使用者輸入的內容。 */
  get value() {
    return this.input.value;
  }

  /**
   * 顯示或清除錯誤訊息。
   * @param {string} error 錯誤訊息；空字串代表清除。
   */
  setError(error) {
    if (error === this.error) {
      return;
    }
    const hadFocus = document.activeElement === this.input;
    const next = LK.TextField({
      ...this.options,
      value: this.value,
      error: error || undefined,
    });
    this.element.replaceWith(next);
    this.element = next;
    this.error = error;
    if (hadFocus) {
      this.input.focus();
    }
  }
}

/**
 * 把輸入內容拆成清單（每行一個，忽略空行）。
 * @param {string} text 使用者輸入的內容。
 * @returns {string[]}
 */
function parseLines(text) {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

/**
 * 依 HTTP 狀態碼與回應內容產生錯誤訊息。
 * @param {number} status HTTP 狀態碼。
 * @param {any} data 回應的 JSON 內容。
 * @returns {string}
 */
function errorMessage(status, data) {
  if (typeof data?.message === "string" && data.message) {
    return data.message;
  }
  if (status === 403) {
    return "伺服器拒絕這個請求，請重新整理頁面後再試。";
  }
  if (status === 429) {
    return "請求太頻繁，請稍後再試。";
  }
  return `伺服器發生錯誤（HTTP ${status}），請稍後再試。`;
}

/**
 * 帶著 ID token 呼叫 API 並回傳 JSON 內容。
 *
 * 收到 401 時先換新 token 再重試一次；仍然 401 表示登入已失效。
 * @param {string} method HTTP 方法。
 * @param {string} path API 路徑。
 * @param {object} [body] 請求內容。
 * @returns {Promise<any>}
 */
async function callApi(method, path, body) {
  const send = async () =>
    fetch(path, {
      method,
      headers: {
        "Content-Type": "application/json",
        Authorization: await auth.idToken(),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
  let response;
  try {
    response = await send();
    if (response.status === 401) {
      await auth.refresh();
      response = await send();
    }
  } catch (error) {
    if (error instanceof AuthError) {
      throw error;
    }
    throw new ApiError(0, "無法連線到伺服器，請檢查網路後再試一次。");
  }
  if (response.status === 401) {
    auth.clear();
    throw new AuthError("登入已過期，請重新登入。", { expired: true });
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    // 回應不是 JSON（例如 CloudFront 錯誤頁），交由狀態碼判斷。
  }
  if (!response.ok) {
    throw new ApiError(
      response.status,
      errorMessage(response.status, data),
      data,
    );
  }
  return data;
}

/**
 * 等待指定毫秒數。
 * @param {number} ms 毫秒數。
 * @returns {Promise<void>}
 */
function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * 確保文字以全形句號結尾，方便把後端訊息放進 Banner。
 * @param {string} text 原始文字。
 * @returns {string}
 */
function sentence(text) {
  return /[。！？]$/.test(text) ? text : `${text}。`;
}

/**
 * 建立一個 `h2` 區塊標題與說明。
 * @param {string} title 標題。
 * @param {string} [subtitle] 說明文字。
 * @returns {HTMLElement[]}
 */
function sectionHeading(title, subtitle) {
  const heading = [
    LK.h("h2", { class: "section-title title-3", text: title }),
  ];
  if (subtitle) {
    heading.push(
      LK.h("p", { class: "section-sub callout", text: subtitle }),
    );
  }
  return heading;
}

/** 頁面上的元件與狀態。 */
const ui = {
  /** 推文網址欄位。 */
  urls: new FieldSlot({
    id: "urls",
    label: "推文網址",
    multiline: true,
    placeholder: "例：https://x.com/someone/status/1234567890123456789",
    help: `每行一個推文網址或 ID，最多 ${MAX_URLS} 則。`,
  }),
  /** 「一併下載被引用推文的媒體」勾選框。 */
  includeQuoted: LK.Checkbox({
    label: "一併下載被引用推文的媒體",
    description: "被引用推文的媒體會存放在原作者的資料夾。",
    checked: false,
  }),
  /** 送出表單的按鈕。 */
  submit: LK.Button({ label: "開始下載", type: "submit" }),
  /** 表單層級提示（Banner）的位置。 */
  formBanner: LK.h("div", { class: "form-banner" }),
  /** 今天剩餘配額的說明。 */
  quota: LK.h("span", { id: "quota", class: "quota footnote tabular" }),
  /** 邀請使用者的電子郵件欄位（限管理員）。 */
  inviteEmails: new FieldSlot({
    id: "invite-emails",
    label: "電子郵件",
    multiline: true,
    placeholder: "例：friend@example.com",
    help: `每行一個電子郵件，一次最多 ${MAX_INVITES} 位。`,
  }),
  /** 寄出邀請的按鈕；邀請分頁中唯一的主要按鈕。 */
  inviteSubmit: LK.Button({ label: "寄出邀請", type: "submit" }),
  /** 邀請結果提示（Banner）的位置。 */
  inviteBanner: LK.h("div", { class: "form-banner" }),
  /** 今天剩餘寄信額度的說明。 */
  emailQuota: LK.h("span", { id: "email-quota", class: "quota footnote tabular" }),
  /** 最近邀請清單的位置。 */
  invitationList: LK.h("div", { id: "invitations", class: "lk-stack" }),
  /** 頁首的位置；登入狀態改變時重建。 */
  appBar: LK.h("div"),
  /** 主要內容的位置；依登入狀態切換。 */
  main: LK.h("main", { class: "page lk-stack lk-stack--loose" }),
  /** 下載工作卡片。 */
  jobCard: null,
  /** 工作狀態 Badge 的位置。 */
  jobBadge: LK.h("span", { class: "job-badge" }),
  /** 工作狀態說明文字。 */
  jobStatus: LK.h("p", { id: "job-status", class: "section-sub callout" }),
  /** 進度條的位置。 */
  jobProgress: LK.h("div", { class: "job-progress" }),
  /** 下載結果的位置。 */
  jobResult: LK.h("div", { class: "job-result lk-stack" }),
  /** 只給螢幕閱讀器的狀態播報區。 */
  announcer: LK.h("p", {
    class: "visually-hidden",
    role: "status",
    "aria-live": "polite",
  }),
  /** 各分頁的內容區，依分頁的 `value` 對應；一般使用者沒有分頁。 */
  panels: {},
  /** 所有卡片，用來依主題切換陰影。 */
  cards: [],
  /** 延遲顯示進度條的計時器。 */
  progressTimer: 0,
};

/**
 * 依系統主題設定 LeoKit 的主題；深色主題的卡片不用陰影（LeoKit Card 規範）。
 */
function applyTheme() {
  const theme = darkScheme.matches ? "dark" : "light";
  LK.setTheme(theme);
  for (const card of ui.cards) {
    card.classList.toggle("lk-card--flat", theme === "dark");
  }
}

/**
 * 在表單下方顯示提示；傳入 `null` 則清除。
 * @param {null | {tone: string, message: string, title?: string}} banner
 *   提示內容。
 */
function showFormBanner(banner) {
  if (banner === null) {
    ui.formBanner.replaceChildren();
    return;
  }
  ui.formBanner.replaceChildren(
    LK.Banner({
      ...banner,
      icon: banner.tone === "danger" ? "alert" : "info",
    }),
  );
}

/**
 * 切換送出按鈕的載入狀態：保留原尺寸，把標籤換成 spinner 並鎖住互動。
 *
 * 不使用 `disabled`：停用態會降低不透明度，看起來像「不能按」而不是
 * 「處理中」。互動改由 `aria-busy` 與 {@link isBusy} 鎖住。
 * @param {boolean} busy 是否處理中。
 */
function setBusy(busy) {
  setButtonBusy(ui.submit, busy, "開始下載");
}

/**
 * 切換按鈕的載入狀態（見 {@link setBusy}）。
 * @param {HTMLButtonElement} button 要切換的按鈕。
 * @param {boolean} busy 是否處理中。
 * @param {string} label 結束後恢復的按鈕文字。
 */
function setButtonBusy(button, busy, label) {
  if (busy) {
    button.style.width = `${button.offsetWidth}px`;
    button.setAttribute("aria-busy", "true");
    button.setAttribute("aria-label", "處理中");
    button.replaceChildren(LK.Spinner({ ariaLabel: "處理中" }));
    return;
  }
  button.style.removeProperty("width");
  button.removeAttribute("aria-busy");
  button.removeAttribute("aria-label");
  button.replaceChildren(label);
}

/**
 * 回傳是否有下載工作正在進行。
 * @returns {boolean}
 */
function isBusy() {
  return ui.submit.getAttribute("aria-busy") === "true";
}

/**
 * 切換送出按鈕的層級：下載連結出現時它退為次要，畫面上只留一個主要按鈕。
 * @param {boolean} primary 是否為主要按鈕。
 */
function setSubmitPrimary(primary) {
  ui.submit.classList.toggle("lk-btn--primary", primary);
  ui.submit.classList.toggle("lk-btn--secondary", !primary);
}

/**
 * 驗證表單，有錯誤時在欄位上顯示並把焦點移到第一個錯誤欄位。
 * @returns {null | {urls: string[]}} 驗證通過的內容。
 */
function validateForm() {
  const urls = parseLines(ui.urls.value);

  let urlsError = "";
  if (urls.length === 0) {
    urlsError = "還沒有輸入推文網址，請至少貼上一則。";
  } else if (urls.length > MAX_URLS) {
    urlsError = `一次最多 ${MAX_URLS} 則推文，請分批下載。`;
  }

  ui.urls.setError(urlsError);
  if (urlsError) {
    ui.urls.input.focus();
    return null;
  }
  return { urls };
}

/**
 * 顯示今天剩餘的配額。
 * @param {any} quota API 回傳的配額狀態；無法取得時為 `null`。
 */
function renderQuota(quota) {
  if (!quota || !Number.isFinite(quota.remaining)) {
    ui.quota.textContent = "";
    return;
  }
  if (quota.remaining > 0) {
    ui.quota.textContent = `今天還可以建立 ${quota.remaining} 個下載工作`;
    return;
  }
  const resetsAt = new Date(quota.resets_at);
  ui.quota.textContent = Number.isNaN(resetsAt.getTime())
    ? "今天的下載工作已用完"
    : `今天的下載工作已用完，${dateTimeFormat.format(resetsAt)} 重置`;
}

/** 向伺服器查詢今天剩餘的配額；失敗時只清空顯示，不影響其他操作。 */
async function refreshQuota() {
  try {
    renderQuota(await callApi("GET", QUOTA_API));
  } catch (error) {
    renderQuota(null);
    if (error instanceof AuthError && error.expired) {
      showSignedOut(error.message);
    }
  }
}

/**
 * 顯示下載工作卡片，並把內容重設為「建立中」。
 */
function startJobView() {
  window.clearTimeout(ui.progressTimer);
  ui.jobCard.hidden = false;
  ui.jobBadge.replaceChildren();
  ui.jobStatus.textContent = "正在建立下載工作…";
  ui.jobProgress.replaceChildren();
  ui.jobResult.replaceChildren();
  ui.progressTimer = window.setTimeout(() => {
    ui.jobProgress.replaceChildren(
      LK.Progress({ ariaLabel: "正在下載並打包媒體" }),
    );
  }, PROGRESS_DELAY_MS);
}

/**
 * 結束進度顯示。
 */
function stopProgress() {
  window.clearTimeout(ui.progressTimer);
  ui.jobProgress.replaceChildren();
}

/**
 * 產生工作狀態的說明文字。
 * @param {any} job API 回傳的工作內容。
 * @returns {string}
 */
function statusText(job) {
  const count = job.tweet_ids?.length ?? 0;
  switch (job.status) {
    case "pending":
      return `已建立 ${count} 則推文的下載工作，等待開始處理。`;
    case "running":
      return `正在下載 ${count} 則推文的媒體並打包成 zip 檔。`;
    case "succeeded":
      return `已把 ${job.saved} 個檔案打包成 zip 檔。`;
    default:
      return "這次下載沒有完成。";
  }
}

/**
 * 產生未完成推文的清單（失敗或沒有媒體）。
 * @param {any} job API 回傳的工作內容。
 * @returns {HTMLElement[]}
 */
function issueRows(job) {
  const failed = (job.failures ?? []).map((failure) =>
    LK.ListRow({
      title: `推文 ${failure.tweet_id}`,
      subtitle: failure.reason,
      trailing: LK.Badge({ label: "失敗", tone: "danger", icon: "alert" }),
    }),
  );
  const empty = (job.tweets_without_media ?? []).map((tweetId) =>
    LK.ListRow({
      title: `推文 ${tweetId}`,
      subtitle: "這則推文沒有照片或影片",
      trailing: LK.Badge({ label: "無媒體", tone: "neutral" }),
    }),
  );
  return [...failed, ...empty];
}

/**
 * 產生成功工作的摘要與下載連結。
 * @param {any} job API 回傳的工作內容。
 * @param {HTMLElement[]} issues 未完成推文的清單列。
 * @returns {HTMLElement[]}
 */
function successView(job, issues) {
  const nodes = [];
  if (issues.length) {
    nodes.push(
      LK.Banner({
        tone: "warning",
        icon: "alert",
        message: `有 ${issues.length} 則推文沒有完整下載，原因列在下方；其餘媒體已打包。`,
      }),
    );
  }
  const rows = [
    LK.ListRow({
      title: "推文",
      value: `${job.tweet_ids.length} 則`,
      class: "tabular",
    }),
    LK.ListRow({
      title: "已打包的檔案",
      value: `${job.saved} 個`,
      class: "tabular",
    }),
  ];
  const expires = new Date(job.download_expires_at);
  if (!Number.isNaN(expires.getTime())) {
    rows.push(
      LK.ListRow({
        title: "下載連結有效至",
        value: timeFormat.format(expires),
        class: "tabular",
      }),
    );
  }
  nodes.push(LK.List({ children: rows }));
  const url = job.download_url;
  if (typeof url === "string" && url.startsWith("https://")) {
    nodes.push(
      LK.h("div", { class: "lk-card__foot" }, [
        LK.h("span", { class: "lk-spacer" }),
        LK.h(
          "a",
          {
            id: "download-link",
            class: "lk-btn lk-btn--primary label",
            href: url,
          },
          ["下載 zip 檔"],
        ),
      ]),
    );
  }
  return nodes;
}

/**
 * 依工作內容更新下載工作卡片。
 * @param {any} job API 回傳的工作內容。
 */
function renderJob(job) {
  const badge = STATUS_BADGES[job.status] ?? STATUS_BADGES.pending;
  const previous = ui.jobCard.dataset.status;
  ui.jobCard.dataset.status = job.status;
  ui.jobBadge.replaceChildren(LK.Badge(badge));
  ui.jobStatus.textContent = statusText(job);

  const finished = job.status === "succeeded" || job.status === "failed";
  if (!finished) {
    if (previous !== job.status) {
      ui.announcer.textContent = `下載工作${badge.label}`;
    }
    return;
  }

  stopProgress();
  const issues = issueRows(job);
  const nodes =
    job.status === "succeeded"
      ? successView(job, issues)
      : [
          LK.Banner({
            tone: "danger",
            icon: "alert",
            title: "下載失敗",
            message: sentence(job.error ?? "發生未預期的錯誤"),
          }),
        ];
  if (issues.length) {
    nodes.push(
      LK.h("h3", { class: "section-title subhead", text: "未完成的推文" }),
      LK.List({ children: issues }),
    );
  }
  ui.jobResult.replaceChildren(...nodes);
  setSubmitPrimary(job.status !== "succeeded");
  ui.announcer.textContent =
    job.status === "succeeded"
      ? `下載工作已完成，已打包 ${job.saved} 個檔案。`
      : "下載工作失敗。";
}

/**
 * 輪詢工作直到結束；間隔逐次拉長以節省 API 配額。
 * @param {string} jobId 工作 ID。
 * @returns {Promise<any>} 結束時的工作內容。
 */
async function waitForJob(jobId) {
  const deadline = Date.now() + POLL_TIMEOUT_MS;
  let interval = POLL_STEP_MS;
  while (Date.now() < deadline) {
    await sleep(interval);
    interval = Math.min(interval + POLL_STEP_MS, POLL_MAX_INTERVAL_MS);
    let job;
    try {
      job = await callApi("GET", `${JOBS_API}/${jobId}`);
    } catch (error) {
      if (error instanceof ApiError && error.status === 429) {
        // 被限流時稍後重試，而不是讓整個工作失敗。
        ui.jobStatus.textContent = "請求太頻繁，稍後會自動重試。";
        interval = POLL_MAX_INTERVAL_MS;
        continue;
      }
      throw error;
    }
    renderJob(job);
    if (job.status === "succeeded" || job.status === "failed") {
      return job;
    }
  }
  throw new ApiError(0, "等待逾時，請重新整理頁面後再試一次。");
}

/**
 * 把錯誤顯示在對應的位置：欄位錯誤顯示在欄位上，其餘顯示在表單下方。
 * @param {unknown} error 發生的錯誤。
 * @param {boolean} jobCreated 下載工作是否已經建立。
 */
function showError(error, jobCreated) {
  stopProgress();
  if (error instanceof AuthError && error.expired) {
    showSignedOut(error.message);
    return;
  }
  if (!jobCreated) {
    ui.jobCard.hidden = true;
  }
  if (error instanceof ApiError && error.quota) {
    renderQuota(error.quota);
  }
  if (error instanceof ApiError && error.status === 400) {
    const hint = error.invalid.length ? "請修正後重新送出。" : "";
    ui.urls.setError(`${sentence(error.message)}${hint}`);
    ui.urls.input.focus();
    return;
  }
  const tone =
    error instanceof ApiError && error.status === 429 ? "warning" : "danger";
  const message =
    error instanceof Error && error.message
      ? error.message
      : "發生未預期的錯誤，請稍後再試。";
  showFormBanner({ tone, message: sentence(message) });
}

/**
 * 送出表單：建立工作並等待完成。
 * @param {SubmitEvent} event 表單送出事件。
 */
async function handleSubmit(event) {
  event.preventDefault();
  if (isBusy()) {
    return;
  }
  showFormBanner(null);
  const values = validateForm();
  if (values === null) {
    return;
  }

  setBusy(true);
  setSubmitPrimary(true);
  startJobView();
  let jobCreated = false;
  try {
    const job = await callApi("POST", JOBS_API, {
      urls: values.urls,
      include_quoted:
        ui.includeQuoted.getAttribute("aria-checked") === "true",
    });
    jobCreated = true;
    renderQuota(job.quota);
    renderJob(job);
    await waitForJob(job.job_id);
  } catch (error) {
    showError(error, jobCreated);
  } finally {
    setBusy(false);
  }
}

/**
 * 在邀請卡片中顯示提示；傳入 `null` 則清除。
 * @param {null | {tone: string, message: string}} banner 提示內容。
 */
function showInviteBanner(banner) {
  if (banner === null) {
    ui.inviteBanner.replaceChildren();
    return;
  }
  const icons = { success: "check", danger: "alert", warning: "alert" };
  ui.inviteBanner.replaceChildren(
    LK.Banner({ ...banner, icon: icons[banner.tone] ?? "info" }),
  );
}

/**
 * 顯示今天剩餘的寄信額度。
 * @param {any} quota API 回傳的額度狀態；無法取得時為 `null`。
 */
function renderEmailQuota(quota) {
  if (!quota || !Number.isFinite(quota.remaining)) {
    ui.emailQuota.textContent = "";
    return;
  }
  if (quota.remaining > 0) {
    ui.emailQuota.textContent = `今天還可以寄出 ${quota.remaining} 封信`;
    return;
  }
  const resetsAt = new Date(quota.resets_at);
  ui.emailQuota.textContent = Number.isNaN(resetsAt.getTime())
    ? "今天的寄信額度已用完"
    : `今天的寄信額度已用完，${dateTimeFormat.format(resetsAt)} 重置`;
}

/**
 * 把 ISO 8601 時間轉成顯示用的文字。
 * @param {string | null} value 時間字串。
 * @returns {string}
 */
function formatTime(value) {
  const time = new Date(value ?? "");
  return Number.isNaN(time.getTime()) ? "" : dateTimeFormat.format(time);
}

/**
 * 產生邀請狀態的說明文字。
 * @param {any} invitation API 回傳的邀請。
 * @returns {string}
 */
function invitationSubtitle(invitation) {
  switch (invitation.status) {
    case "sent":
      return `${formatTime(invitation.sent_at)} 寄出`;
    case "queued":
      return invitation.error
        ? `${sentence(invitation.error)}${formatTime(invitation.send_after)} 後重試`
        : `今天的寄信額度已用完，${formatTime(invitation.send_after)} 後自動寄出`;
    case "exists":
      return "已經完成註冊，不需要邀請";
    default:
      return invitation.error ?? "無法寄出邀請";
  }
}

/**
 * 顯示最近的邀請清單。
 * @param {any[]} invitations API 回傳的邀請（新的在前）。
 */
function renderInvitations(invitations) {
  if (!invitations.length) {
    ui.invitationList.replaceChildren();
    return;
  }
  const rows = invitations.map((invitation) => {
    const trailing = [
      LK.Badge(INVITATION_BADGES[invitation.status] ?? INVITATION_BADGES.failed),
    ];
    // 已寄出的可重寄（例如臨時密碼過期）；失敗的可再試一次。
    if (invitation.status === "sent" || invitation.status === "failed") {
      trailing.push(
        LK.Button({
          label: "重新寄送",
          variant: "plain",
          size: "sm",
          ariaLabel: `重新寄送邀請給 ${invitation.email}`,
          onClick: () => sendInvitations([invitation.email], false),
        }),
      );
    }
    return LK.ListRow({
      title: invitation.email,
      subtitle: invitationSubtitle(invitation),
      trailing: LK.h("span", { class: "invite-trail" }, trailing),
    });
  });
  ui.invitationList.replaceChildren(
    LK.h("h3", { class: "section-title subhead", text: "最近的邀請" }),
    LK.List({ children: rows }),
  );
}

/**
 * 摘要一次邀請的結果。
 * @param {any[]} invitations API 回傳的邀請結果。
 * @returns {{tone: string, message: string}}
 */
function inviteSummary(invitations) {
  const count = (status) =>
    invitations.filter((invitation) => invitation.status === status);
  const sent = count("sent");
  const queued = count("queued");
  const exists = count("exists");
  const failed = count("failed");
  const parts = [];
  if (sent.length) {
    parts.push(`已寄出 ${sent.length} 封邀請`);
  }
  if (queued.length) {
    const first = queued
      .map((invitation) => invitation.send_after)
      .filter(Boolean)
      .sort()[0];
    parts.push(
      first
        ? `${queued.length} 封暫時無法寄出，將於 ${formatTime(first)} 後自動寄出`
        : `${queued.length} 封暫時無法寄出，稍後會自動寄出`,
    );
  }
  if (exists.length) {
    parts.push(`${exists.length} 位已經有帳號`);
  }
  if (failed.length) {
    parts.push(`${failed.length} 封無法寄出，原因列在下方`);
  }
  let tone = "success";
  if (failed.length) {
    tone = "danger";
  } else if (queued.length) {
    tone = "warning";
  } else if (!sent.length) {
    tone = "info";
  }
  return { tone, message: `${parts.join("；")}。` };
}

/**
 * 顯示邀請相關的錯誤；登入失效時回到登入畫面。
 * @param {unknown} error 發生的錯誤。
 */
function showInviteError(error) {
  if (error instanceof AuthError && error.expired) {
    showSignedOut(error.message);
    return;
  }
  if (error instanceof ApiError && error.status === 400) {
    ui.inviteEmails.setError(sentence(error.message));
    ui.inviteEmails.input.focus();
    return;
  }
  const message =
    error instanceof Error && error.message
      ? error.message
      : "發生未預期的錯誤，請稍後再試。";
  const tone =
    error instanceof ApiError && error.status === 429 ? "warning" : "danger";
  showInviteBanner({ tone, message: sentence(message) });
}

/** 向伺服器查詢最近的邀請與寄信額度。 */
async function refreshInvitations() {
  try {
    const data = await callApi("GET", INVITATIONS_API);
    renderEmailQuota(data.email_quota);
    renderInvitations(Array.isArray(data.invitations) ? data.invitations : []);
  } catch (error) {
    showInviteError(error);
  }
}

/**
 * 寄出邀請，並更新結果與清單。
 * @param {string[]} emails 要邀請的電子郵件。
 * @param {boolean} fromForm 是否由表單送出；成功後清空欄位。
 */
async function sendInvitations(emails, fromForm) {
  const button = ui.inviteSubmit;
  if (button.getAttribute("aria-busy") === "true") {
    return;
  }
  showInviteBanner(null);
  setButtonBusy(button, true, "寄出邀請");
  try {
    const data = await callApi("POST", INVITATIONS_API, { emails });
    const invitations = Array.isArray(data.invitations) ? data.invitations : [];
    const summary = inviteSummary(invitations);
    renderEmailQuota(data.email_quota);
    showInviteBanner(summary);
    ui.announcer.textContent = summary.message;
    if (fromForm) {
      ui.inviteEmails.input.value = "";
    }
    await refreshInvitations();
  } catch (error) {
    showInviteError(error);
  } finally {
    setButtonBusy(button, false, "寄出邀請");
  }
}

/**
 * 驗證邀請表單，有錯誤時在欄位上顯示。
 * @returns {null | string[]} 去除重複後的電子郵件（小寫）。
 */
function validateInvites() {
  const emails = [
    ...new Set(parseLines(ui.inviteEmails.value).map((e) => e.toLowerCase())),
  ];
  const invalid = emails.filter((email) => !EMAIL_PATTERN.test(email));
  let error = "";
  if (emails.length === 0) {
    error = "還沒有輸入電子郵件，請至少輸入一個。";
  } else if (invalid.length) {
    error = `這些不是有效的電子郵件：${invalid.join("、")}。`;
  } else if (emails.length > MAX_INVITES) {
    error = `一次最多邀請 ${MAX_INVITES} 位，請分批寄出。`;
  }
  ui.inviteEmails.setError(error);
  if (error) {
    ui.inviteEmails.input.focus();
    return null;
  }
  return emails;
}

/**
 * 送出邀請表單。
 * @param {SubmitEvent} event 表單送出事件。
 */
async function handleInviteSubmit(event) {
  event.preventDefault();
  const emails = validateInvites();
  if (emails !== null) {
    await sendInvitations(emails, true);
  }
}

/**
 * 建立管理員「邀請使用者」分頁中的卡片。
 * @returns {HTMLElement}
 */
function invitationCard() {
  ui.inviteSubmit.id = "invite-submit";
  const form = LK.h("form", { id: "invite-form", class: "lk-stack", novalidate: true }, [
    ...sectionHeading(
      "新增邀請",
      "邀請信會附上臨時密碼與登入網址；今天的寄信額度用完時，其餘的會排到隔天自動寄出。",
    ),
    ui.inviteEmails.element,
    ui.inviteBanner,
    LK.h("div", { class: "lk-card__foot" }, [
      ui.emailQuota,
      LK.h("span", { class: "lk-spacer" }),
      ui.inviteSubmit,
    ]),
  ]);
  form.addEventListener("submit", handleInviteSubmit);
  const card = LK.Card({ class: "lk-stack", children: [form, ui.invitationList] });
  card.id = "invite-card";
  return card;
}

/**
 * 顯示指定的分頁，並把分頁記在網址上。
 * @param {string} value 分頁的 `value`。
 */
function selectTab(value) {
  const tab = TABS.find((item) => item.value === value) ?? TABS[0];
  for (const [name, panel] of Object.entries(ui.panels)) {
    panel.hidden = name !== tab.value;
  }
  const url = new URL(window.location.href);
  url.hash = tab.hash;
  window.history.replaceState(null, "", url.hash ? url : url.pathname);
  if (tab.value === "invitations") {
    // 打開時才查詢，而且每次都重新整理：排程寄出的邀請狀態會隨時間改變。
    refreshInvitations();
  }
}

/**
 * 建立管理員的分頁列，並讓分頁與內容區互相標示（無障礙）。
 * @param {string} current 目前的分頁。
 * @returns {HTMLElement}
 */
function buildTabs(current) {
  const tabs = LK.Tabs({
    items: TABS.map(({ value, label }) => ({ value, label })),
    value: current,
    fill: true,
    ariaLabel: "功能",
    onChange: selectTab,
  });
  tabs.id = "tabs";
  for (const button of tabs.querySelectorAll("[role=tab]")) {
    const value = button.dataset.value;
    button.id = `tab-${value}`;
    button.setAttribute("aria-controls", `panel-${value}`);
    ui.panels[value].setAttribute("aria-labelledby", button.id);
  }
  return tabs;
}

/**
 * 重建頁首：登入後顯示使用者與登出按鈕。
 * @param {string | null} email 登入使用者的電子郵件；未登入時為 `null`。
 */
function renderAppBar(email) {
  const actions = [];
  if (email !== null) {
    actions.push(
      LK.h("span", { id: "account", class: "account footnote", text: email }),
      LK.Button({
        label: "登出",
        variant: "plain",
        size: "sm",
        onClick: () => auth.signOut(),
      }),
    );
  }
  const bar = LK.AppBar({ title: "X 媒體下載器", class: "page-bar", actions });
  ui.appBar.replaceWith(bar);
  ui.appBar = bar;
}

/**
 * 顯示載入中的畫面。
 * @param {string} message 說明文字。
 */
function showLoading(message) {
  renderAppBar(null);
  ui.main.replaceChildren(
    LK.h("div", { class: "page-loading" }, [
      LK.Spinner({ ariaLabel: message }),
      LK.h("p", { class: "callout", text: message }),
    ]),
  );
}

/**
 * 顯示無法使用的畫面（例如登入設定載入失敗）。
 * @param {string} message 錯誤訊息。
 */
function showUnavailable(message) {
  renderAppBar(null);
  ui.main.replaceChildren(
    LK.Banner({ tone: "danger", icon: "alert", title: "無法使用", message }),
  );
}

/**
 * 顯示登入畫面。
 * @param {string} [message] 顯示在登入卡片上方的提示，例如登入已過期。
 */
function showSignedOut(message) {
  renderAppBar(null);
  const signIn = LK.Button({
    label: "登入",
    onClick: async () => {
      // 前往登入頁前顯示載入態，保留按鈕原尺寸。
      signIn.style.width = `${signIn.offsetWidth}px`;
      signIn.setAttribute("aria-busy", "true");
      signIn.replaceChildren(LK.Spinner({ ariaLabel: "正在前往登入頁" }));
      await auth.signIn();
    },
  });
  signIn.id = "sign-in";
  const card = LK.Card({
    children: [
      LK.EmptyState({
        icon: "user",
        title: "登入後開始下載",
        body: "這是邀請制服務，請使用邀請信上的電子郵件登入；可以使用密碼或 passkey。",
        actions: [signIn],
      }),
    ],
  });
  ui.cards = [card];
  const children = [];
  if (message) {
    children.push(
      LK.Banner({ tone: "warning", icon: "info", message: sentence(message) }),
    );
  }
  ui.main.replaceChildren(...children, card);
  applyTheme();
}

/**
 * 建立「改用 passkey 登入」的提示；使用者關閉後不再顯示。
 * @returns {HTMLElement | null}
 */
function passkeyTip() {
  const dismissed = safeStorage(
    () => localStorage.getItem(PASSKEY_TIP_STORAGE_KEY) === "1",
    false,
  );
  if (dismissed) {
    return null;
  }
  const tip = LK.Tip({
    title: "改用 passkey 登入",
    message: "設定後可以用 Face ID、Touch ID 或裝置螢幕鎖登入，不必輸入密碼。",
    actions: [
      LK.Button({
        label: "新增 passkey",
        variant: "secondary",
        size: "sm",
        onClick: () => window.location.assign(auth.passkeyUrl),
      }),
    ],
    onDismiss: () => {
      safeStorage(
        () => localStorage.setItem(PASSKEY_TIP_STORAGE_KEY, "1"),
        undefined,
      );
      tip.remove();
    },
  });
  tip.id = "passkey-tip";
  return tip;
}

/** 顯示下載畫面，並查詢今天剩餘的配額。 */
function showSignedIn() {
  renderAppBar(auth.email);
  ui.includeQuoted.id = "include-quoted";
  ui.submit.id = "submit";

  const form = LK.h("form", { id: "download-form", class: "lk-stack", novalidate: true }, [
    ...sectionHeading("新增下載", "貼上推文網址，下載最高畫質的照片與影片。"),
    ui.urls.element,
    ui.includeQuoted,
    ui.formBanner,
    LK.h("div", { class: "lk-card__foot" }, [
      ui.quota,
      LK.h("span", { class: "lk-spacer" }),
      ui.submit,
    ]),
  ]);
  form.addEventListener("submit", handleSubmit);

  const formCard = LK.Card({ children: [form] });
  ui.jobCard = LK.Card({
    class: "lk-stack",
    children: [
      LK.h("div", { class: "job-head" }, [
        LK.h("h2", { class: "section-title title-3", text: "下載工作" }),
        LK.h("span", { class: "lk-spacer" }),
        ui.jobBadge,
      ]),
      ui.jobStatus,
      ui.jobProgress,
      ui.jobResult,
    ],
  });
  ui.jobCard.id = "job";
  ui.jobCard.hidden = true;
  ui.cards = [formCard, ui.jobCard];

  const addPasskey = LK.Button({
    label: "新增 passkey",
    variant: "plain",
    size: "sm",
    onClick: () => window.location.assign(auth.passkeyUrl),
  });
  addPasskey.id = "add-passkey";
  const downloadPanel = LK.h(
    "section",
    { id: "panel-download", class: "lk-stack lk-stack--loose" },
    [
      LK.h("p", {
        class: "page-intro callout",
        text: "照片以原始尺寸下載，影片選擇最高位元率的版本，完成後打包成一個 zip 檔。",
      }),
      passkeyTip(),
      formCard,
      ui.jobCard,
      LK.h("div", { class: "page-note" }, [
        LK.h("p", {
          class: "footnote",
          text: "zip 檔保留 1 天，下載連結 1 小時內有效；逾期請重新下載。",
        }),
        addPasskey,
      ]),
    ].filter(Boolean),
  );

  if (!auth.isAdmin) {
    // 一般使用者只有下載功能，不顯示分頁。
    ui.panels = {};
    ui.main.replaceChildren(downloadPanel, ui.announcer);
  } else {
    const inviteCard = invitationCard();
    ui.cards.push(inviteCard);
    ui.panels = {
      download: downloadPanel,
      invitations: LK.h(
        "section",
        { id: "panel-invitations", class: "lk-stack lk-stack--loose" },
        [inviteCard],
      ),
    };
    for (const panel of Object.values(ui.panels)) {
      panel.setAttribute("role", "tabpanel");
    }
    const current =
      TABS.find((tab) => tab.hash && tab.hash === window.location.hash)
        ?.value ?? "download";
    ui.main.replaceChildren(
      buildTabs(current),
      ...Object.values(ui.panels),
      ui.announcer,
    );
    selectTab(current);
  }
  applyTheme();
  refreshQuota();
}

/** 初始化頁面：處理登入導回、依登入狀態顯示畫面，並跟隨系統主題。 */
async function init() {
  document.getElementById("app").replaceChildren(ui.appBar, ui.main);
  darkScheme.addEventListener("change", applyTheme);
  showLoading("正在確認登入狀態…");
  applyTheme();

  try {
    auth = await CognitoAuth.load(REDIRECT_URI);
  } catch (error) {
    showUnavailable(error.message);
    return;
  }
  try {
    await auth.handleRedirect();
  } catch (error) {
    showSignedOut(error.message);
    return;
  }
  if (auth.signedIn) {
    showSignedIn();
  } else {
    showSignedOut();
  }
}

init();
