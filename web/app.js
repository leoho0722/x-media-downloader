"use strict";

/** LeoKit 的元件工廠，由 vendor/leokit/leokit.iife.js 掛在 window 上。 */
const LK = window.LeoKit;

/** 建立與查詢下載工作的 API 路徑（經 CloudFront 轉送到 API Gateway）。 */
const JOBS_API = "/api/jobs";

/** 在 localStorage 保存 API Key 時使用的鍵。 */
const API_KEY_STORAGE_KEY = "xmd.apiKey";

/** 每個工作最多可包含的推文數，需與後端設定一致。 */
const MAX_URLS = 20;

/** 第一次輪詢前等待的毫秒數；之後每次增加相同間隔。 */
const POLL_STEP_MS = 2000;

/** 輪詢間隔上限（毫秒），避免耗盡每日 API 配額。 */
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

/** 追蹤系統深色模式的媒體查詢；主題一律跟隨系統，不另做切換器。 */
const darkScheme = window.matchMedia("(prefers-color-scheme: dark)");

/** 顯示時間用的格式（24 小時制，到分鐘）。 */
const timeFormat = new Intl.DateTimeFormat("zh-TW", {
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** API 回應錯誤。 */
class ApiError extends Error {
  /**
   * @param {number} status HTTP 狀態碼。
   * @param {string} message 伺服器回傳或依狀態碼產生的錯誤訊息。
   * @param {string[]} invalid 伺服器指出的無效推文網址。
   */
  constructor(status, message, invalid) {
    super(message);
    /** HTTP 狀態碼。 */
    this.status = status;
    /** 伺服器指出的無效推文網址。 */
    this.invalid = invalid;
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
 * 讀寫 localStorage；瀏覽器封鎖儲存空間時不影響頁面運作。
 * @param {() => T} action 要執行的動作。
 * @param {T} fallback 失敗時的回傳值。
 * @returns {T}
 * @template T
 */
function safeStorage(action, fallback) {
  try {
    return action();
  } catch {
    return fallback;
  }
}

/**
 * 把輸入內容拆成推文網址清單（每行一個，忽略空行）。
 * @param {string} text 使用者輸入的內容。
 * @returns {string[]}
 */
function parseUrls(text) {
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
  if (status === 403) {
    return "API Key 不正確或已失效，請確認後重新輸入。";
  }
  if (status === 429) {
    return "請求太頻繁或已達今日配額，請稍後再試。";
  }
  return data?.message ?? `伺服器發生錯誤（HTTP ${status}），請稍後再試。`;
}

/**
 * 呼叫 API 並回傳 JSON 內容。
 * @param {string} method HTTP 方法。
 * @param {string} path API 路徑。
 * @param {string} apiKey API Key。
 * @param {object} [body] 請求內容。
 * @returns {Promise<any>}
 */
async function callApi(method, path, apiKey, body) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: { "Content-Type": "application/json", "x-api-key": apiKey },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "無法連線到伺服器，請檢查網路後再試一次。", []);
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    // 回應不是 JSON（例如 CloudFront 錯誤頁），交由狀態碼判斷。
  }
  if (!response.ok) {
    const invalid = Array.isArray(data?.invalid) ? data.invalid : [];
    throw new ApiError(
      response.status,
      errorMessage(response.status, data),
      invalid,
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
  /** API Key 欄位。 */
  apiKey: new FieldSlot({
    id: "api-key",
    label: "API Key",
    type: "password",
    help: "由部署這個服務的人提供，只會送到本站的 API。",
  }),
  /** 「一併下載被引用推文的媒體」勾選框。 */
  includeQuoted: LK.Checkbox({
    label: "一併下載被引用推文的媒體",
    description: "被引用推文的媒體會存放在原作者的資料夾。",
    checked: false,
  }),
  /** 「在此瀏覽器記住 API Key」開關；切換後立即生效。 */
  rememberKey: null,
  /** 送出表單的按鈕。 */
  submit: LK.Button({ label: "開始下載", type: "submit" }),
  /** 表單層級提示（Banner）的位置。 */
  formBanner: LK.h("div", { class: "form-banner" }),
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
 * 保存或清除 API Key，依「記住 API Key」開關決定。
 * @param {boolean} remember 是否記住。
 */
function persistApiKey(remember) {
  safeStorage(() => {
    const key = ui.apiKey.value.trim();
    if (remember && key) {
      localStorage.setItem(API_KEY_STORAGE_KEY, key);
    } else if (!remember) {
      localStorage.removeItem(API_KEY_STORAGE_KEY);
    }
  }, undefined);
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
  const button = ui.submit;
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
  button.replaceChildren("開始下載");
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
 * @returns {null | {urls: string[], apiKey: string}} 驗證通過的內容。
 */
function validateForm() {
  const urls = parseUrls(ui.urls.value);
  const apiKey = ui.apiKey.value.trim();

  let urlsError = "";
  if (urls.length === 0) {
    urlsError = "還沒有輸入推文網址，請至少貼上一則。";
  } else if (urls.length > MAX_URLS) {
    urlsError = `一次最多 ${MAX_URLS} 則推文，請分批下載。`;
  }
  const keyError = apiKey ? "" : "還沒有輸入 API Key，請貼上取得的金鑰。";

  ui.urls.setError(urlsError);
  ui.apiKey.setError(keyError);
  const invalid = [ui.urls, ui.apiKey].find((field) => field.error);
  if (invalid) {
    invalid.input.focus();
    return null;
  }
  return { urls, apiKey };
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
 * @param {string} apiKey API Key。
 * @returns {Promise<any>} 結束時的工作內容。
 */
async function waitForJob(jobId, apiKey) {
  const deadline = Date.now() + POLL_TIMEOUT_MS;
  let interval = POLL_STEP_MS;
  while (Date.now() < deadline) {
    await sleep(interval);
    interval = Math.min(interval + POLL_STEP_MS, POLL_MAX_INTERVAL_MS);
    let job;
    try {
      job = await callApi("GET", `${JOBS_API}/${jobId}`, apiKey);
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
  throw new ApiError(0, "等待逾時，請重新整理頁面後再試一次。", []);
}

/**
 * 把錯誤顯示在對應的位置：欄位錯誤顯示在欄位上，其餘顯示在表單下方。
 * @param {unknown} error 發生的錯誤。
 * @param {boolean} jobCreated 下載工作是否已經建立。
 */
function showError(error, jobCreated) {
  stopProgress();
  if (!jobCreated) {
    ui.jobCard.hidden = true;
  }
  if (error instanceof ApiError && error.status === 403) {
    ui.apiKey.setError(error.message);
    ui.apiKey.input.focus();
    return;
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
  showFormBanner({ tone, message });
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
  if (ui.rememberKey.getAttribute("aria-checked") === "true") {
    persistApiKey(true);
  }

  setBusy(true);
  setSubmitPrimary(true);
  startJobView();
  let jobCreated = false;
  try {
    const job = await callApi("POST", JOBS_API, values.apiKey, {
      urls: values.urls,
      include_quoted:
        ui.includeQuoted.getAttribute("aria-checked") === "true",
    });
    jobCreated = true;
    renderJob(job);
    await waitForJob(job.job_id, values.apiKey);
  } catch (error) {
    showError(error, jobCreated);
  } finally {
    setBusy(false);
  }
}

/**
 * 建立整個頁面。
 * @returns {HTMLElement[]}
 */
function buildPage() {
  const savedKey = safeStorage(
    () => localStorage.getItem(API_KEY_STORAGE_KEY),
    null,
  );
  if (savedKey) {
    ui.apiKey.input.value = savedKey;
  }
  ui.rememberKey = LK.Toggle({
    label: "在此瀏覽器記住 API Key",
    checked: Boolean(savedKey),
    onChange: persistApiKey,
  });
  ui.rememberKey.id = "remember-key";
  ui.includeQuoted.id = "include-quoted";
  ui.submit.id = "submit";

  const form = LK.h("form", { id: "download-form", class: "lk-stack", novalidate: true }, [
    ...sectionHeading("新增下載", "貼上推文網址，下載最高畫質的照片與影片。"),
    ui.urls.element,
    ui.includeQuoted,
    LK.h("hr", { class: "lk-divider" }),
    ui.apiKey.element,
    ui.rememberKey,
    ui.formBanner,
    LK.h("div", { class: "lk-card__foot" }, [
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

  return [
    LK.AppBar({ title: "X 媒體下載器", class: "page-bar" }),
    LK.h("main", { class: "page lk-stack lk-stack--loose" }, [
      LK.h("p", {
        class: "page-intro callout",
        text: "照片以原始尺寸下載，影片選擇最高位元率的版本，完成後打包成一個 zip 檔。",
      }),
      formCard,
      ui.jobCard,
      LK.h("p", {
        class: "page-note footnote",
        text: "zip 檔保留 1 天，下載連結 1 小時內有效；逾期請重新下載。",
      }),
      ui.announcer,
    ]),
  ];
}

/** 初始化頁面：建立畫面並跟隨系統主題。 */
function init() {
  document.getElementById("app").replaceChildren(...buildPage());
  applyTheme();
  darkScheme.addEventListener("change", applyTheme);
}

init();
