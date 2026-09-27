"use strict";

/*
 * 下載頁、登入畫面與路由。共用工具在 common.js，管理後台在 admin.js。
 */

/** 建立與查詢下載工作的 API 路徑（經 CloudFront 轉送到 API Gateway）。 */
const JOBS_API = "/api/jobs";

/** 查詢今天剩餘配額的 API 路徑。 */
const QUOTA_API = "/api/quota";

/** 登入、登出後導回的網址；需與 Cognito app client 的 callback URL 一致。 */
const REDIRECT_URI = `${window.location.origin}/`;

/** 管理後台的網址片段：`#admin` 或 `#admin/<功能>`。 */
const ADMIN_ROUTE = /^#admin(?:\/([a-z-]+))?$/;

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
  /** 下載頁的內容；第一次顯示時建立，之後切換畫面也保留輸入與進度。 */
  view: null,
  /** 延遲顯示進度條的計時器。 */
  progressTimer: 0,
};

/**
 * 在表單下方顯示提示；傳入 `null` 則清除。
 * @param {null | {tone: string, message: string, title?: string}} banner
 *   提示內容。
 */
function showFormBanner(banner) {
  showBanner(ui.formBanner, banner);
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
 * 回傳是否有下載工作正在進行。
 * @returns {boolean}
 */
function isBusy() {
  return isButtonBusy(ui.submit);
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
      shell.announcer.textContent = `下載工作${badge.label}`;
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
  shell.announcer.textContent =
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
  showFormBanner({ tone, message: describeError(error) });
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
 * 顯示載入中的畫面。
 * @param {string} message 說明文字。
 */
function showLoading(message) {
  renderAppBar({});
  shell.main.className = "page lk-stack lk-stack--loose";
  shell.main.replaceChildren(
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
  renderAppBar({});
  shell.main.className = "page lk-stack lk-stack--loose";
  shell.main.replaceChildren(
    LK.Banner({ tone: "danger", icon: "alert", title: "無法使用", message }),
  );
}

/**
 * 顯示登入畫面。
 * @param {string} [message] 顯示在登入卡片上方的提示，例如登入已過期。
 */
function showSignedOut(message) {
  renderAppBar({});
  document.title = "X 媒體下載器";
  shell.main.className = "page lk-stack lk-stack--loose";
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
  const children = [];
  if (message) {
    children.push(
      LK.Banner({ tone: "warning", icon: "info", message: sentence(message) }),
    );
  }
  shell.main.replaceChildren(...children, card);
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

/**
 * 建立下載頁的內容（只建立一次）。
 * @returns {HTMLElement}
 */
function buildDownloadView() {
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

  const addPasskey = LK.Button({
    label: "新增 passkey",
    variant: "plain",
    size: "sm",
    onClick: () => window.location.assign(auth.passkeyUrl),
  });
  addPasskey.id = "add-passkey";
  return LK.h(
    "section",
    { id: "download", class: "lk-stack lk-stack--loose" },
    [
      LK.h("p", {
        class: "page-intro callout",
        text: "照片以原始尺寸下載，影片選擇最高位元率的版本，完成後打包成一個 zip 檔。",
      }),
      passkeyTip(),
      LK.Card({ children: [form] }),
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
}

/** 顯示下載頁，並查詢今天剩餘的配額；管理員的頁首多一個「管理後台」。 */
function showSignedIn() {
  const actions = [];
  if (auth.isAdmin) {
    const open = LK.Button({
      label: "管理後台",
      variant: "plain",
      size: "sm",
      onClick: () => navigate("#admin"),
    });
    open.id = "open-admin";
    actions.push(open);
  }
  renderAppBar({ actions, signedIn: true });
  document.title = "X 媒體下載器";
  ui.view ??= buildDownloadView();
  shell.main.className = "page lk-stack lk-stack--loose";
  shell.main.replaceChildren(ui.view, shell.announcer);
  applyTheme();
  refreshQuota();
}

/**
 * 切換畫面：`#admin/...` 是管理後台，其餘是下載頁。
 * @param {string} hash 目標網址片段；空字串代表下載頁。
 */
function navigate(hash) {
  if (hash) {
    window.location.hash = hash;
    return;
  }
  // 回到沒有片段的網址，避免留下多餘的「#」。
  window.history.pushState(null, "", window.location.pathname);
  route();
}

/** 依網址片段顯示對應的畫面；非管理員一律顯示下載頁。 */
function route() {
  if (!auth?.signedIn) {
    return;
  }
  const match = ADMIN_ROUTE.exec(window.location.hash);
  if (match && auth.isAdmin) {
    showAdmin(match[1] ?? ADMIN_SECTIONS[0].value);
    return;
  }
  showSignedIn();
}

/** 初始化頁面：處理登入導回、依登入狀態顯示畫面，並跟隨系統主題。 */
async function init() {
  document.getElementById("app").replaceChildren(shell.appBar, shell.main);
  darkScheme.addEventListener("change", applyTheme);
  window.addEventListener("hashchange", route);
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
    route();
  } else {
    showSignedOut();
  }
}

init();
