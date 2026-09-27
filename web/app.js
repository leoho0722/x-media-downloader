"use strict";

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

/** 各種工作狀態顯示給使用者的文字。 */
const STATUS_TEXT = {
  pending: "排隊中…",
  running: "下載並打包中…",
  succeeded: "完成！",
  failed: "失敗",
};

/** API 回應錯誤。 */
class ApiError extends Error {
  /**
   * @param {number} status HTTP 狀態碼。
   * @param {string} message 顯示給使用者的錯誤訊息。
   */
  constructor(status, message) {
    super(message);
    /** HTTP 狀態碼。 */
    this.status = status;
  }
}

/** 頁面上會用到的元素。 */
const elements = {
  form: document.getElementById("download-form"),
  apiKey: document.getElementById("api-key"),
  rememberKey: document.getElementById("remember-key"),
  urls: document.getElementById("urls"),
  includeQuoted: document.getElementById("include-quoted"),
  formError: document.getElementById("form-error"),
  submit: document.getElementById("submit"),
  job: document.getElementById("job"),
  jobStatus: document.getElementById("job-status"),
  jobSummary: document.getElementById("job-summary"),
  downloadLink: document.getElementById("download-link"),
  downloadExpires: document.getElementById("download-expires"),
  jobIssues: document.getElementById("job-issues"),
};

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
 * 依 HTTP 狀態碼與回應內容產生錯誤訊息。
 * @param {number} status HTTP 狀態碼。
 * @param {any} data 回應的 JSON 內容。
 * @returns {string}
 */
function errorMessage(status, data) {
  if (status === 403) {
    return "API Key 不正確或未提供。";
  }
  if (status === 429) {
    return "請求過於頻繁或已達今日配額，請稍後再試。";
  }
  return data?.message ?? `伺服器錯誤（HTTP ${status}）`;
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
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", "x-api-key": apiKey },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    // 回應不是 JSON（例如 CloudFront 錯誤頁），交由狀態碼判斷。
  }
  if (!response.ok) {
    throw new ApiError(response.status, errorMessage(response.status, data));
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
        showStatus("請求過於頻繁，稍後自動重試…");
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
  throw new Error("等待逾時，請稍後重新整理頁面再試。");
}

/**
 * 顯示工作狀態文字。
 * @param {string} text 狀態文字。
 * @param {"info" | "success" | "error"} [tone] 顯示樣式。
 */
function showStatus(text, tone = "info") {
  elements.job.hidden = false;
  elements.jobStatus.textContent = text;
  elements.jobStatus.dataset.tone = tone;
}

/** 清除上一次工作的結果。 */
function resetJob() {
  elements.jobSummary.textContent = "";
  elements.downloadLink.hidden = true;
  elements.downloadLink.removeAttribute("href");
  elements.downloadExpires.hidden = true;
  elements.jobIssues.replaceChildren();
}

/**
 * 依工作內容更新畫面。
 * @param {any} job API 回傳的工作內容。
 */
function renderJob(job) {
  const tone = { succeeded: "success", failed: "error" }[job.status];
  const text = STATUS_TEXT[job.status] ?? job.status;
  showStatus(job.error ? `${text}：${job.error}` : text, tone);

  const tweetCount = job.tweet_ids?.length ?? 0;
  elements.jobSummary.textContent = job.status === "succeeded"
    ? `共 ${tweetCount} 則推文，已打包 ${job.saved} 個檔案。`
    : `共 ${tweetCount} 則推文。`;

  const url = job.download_url;
  if (typeof url === "string" && url.startsWith("https://")) {
    elements.downloadLink.href = url;
    elements.downloadLink.hidden = false;
    const expires = new Date(job.download_expires_at);
    elements.downloadExpires.textContent =
      `下載連結將於 ${expires.toLocaleTimeString("zh-TW")} 失效。`;
    elements.downloadExpires.hidden = Number.isNaN(expires.getTime());
  }

  const issues = [
    ...(job.failures ?? []).map(
      (failure) => `推文 ${failure.tweet_id}：${failure.reason}`,
    ),
    ...(job.tweets_without_media ?? []).map(
      (tweetId) => `推文 ${tweetId}：沒有可下載的媒體`,
    ),
  ];
  elements.jobIssues.replaceChildren(
    ...issues.map((issue) => {
      const item = document.createElement("li");
      item.textContent = issue;
      return item;
    }),
  );
}

/**
 * 在表單下方顯示錯誤訊息；傳入空字串則隱藏。
 * @param {string} message 錯誤訊息。
 */
function showFormError(message) {
  elements.formError.textContent = message;
  elements.formError.hidden = !message;
}

/** 依「記住 API Key」選項保存或清除 API Key。 */
function persistApiKey() {
  safeStorage(() => {
    if (elements.rememberKey.checked) {
      localStorage.setItem(API_KEY_STORAGE_KEY, elements.apiKey.value);
    } else {
      localStorage.removeItem(API_KEY_STORAGE_KEY);
    }
  }, undefined);
}

/**
 * 送出表單：建立工作並等待完成。
 * @param {SubmitEvent} event 表單送出事件。
 */
async function handleSubmit(event) {
  event.preventDefault();
  const apiKey = elements.apiKey.value.trim();
  const urls = elements.urls.value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

  if (!apiKey) {
    showFormError("請輸入 API Key。");
    return;
  }
  if (urls.length === 0) {
    showFormError("請輸入至少一個推文網址。");
    return;
  }
  if (urls.length > MAX_URLS) {
    showFormError(`每次最多 ${MAX_URLS} 則推文。`);
    return;
  }
  showFormError("");
  persistApiKey();

  elements.submit.disabled = true;
  resetJob();
  showStatus("建立下載工作…");
  try {
    const job = await callApi("POST", JOBS_API, apiKey, {
      urls,
      include_quoted: elements.includeQuoted.checked,
    });
    renderJob(job);
    await waitForJob(job.job_id, apiKey);
  } catch (error) {
    showStatus(error.message || "發生未預期的錯誤。", "error");
  } finally {
    elements.submit.disabled = false;
  }
}

/** 初始化頁面：還原已保存的 API Key 並綁定事件。 */
function init() {
  const savedKey = safeStorage(
    () => localStorage.getItem(API_KEY_STORAGE_KEY),
    null,
  );
  if (savedKey) {
    elements.apiKey.value = savedKey;
    elements.rememberKey.checked = true;
  }
  elements.rememberKey.addEventListener("change", persistApiKey);
  elements.form.addEventListener("submit", handleSubmit);
}

init();
