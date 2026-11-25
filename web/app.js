"use strict";

/*
 * 下載頁、登入畫面與路由。共用工具在 common.js，管理後台在 admin.js。
 */

/** 建立與查詢下載工作的 API 路徑（經 CloudFront 轉送到 API Gateway）。 */
const JOBS_API = "/api/jobs";

/** 查詢今天剩餘配額的 API 路徑。 */
const QUOTA_API = "/api/quota";

/** 查詢使用者是否已經有 Passkey 的 API 路徑。 */
const PASSKEYS_API = "/api/passkeys";

/** 申請邀請的 API 路徑（不需要登入）。 */
const INVITATION_REQUESTS_API = "/api/invitation-requests";

/** 登入、登出後導回的網址；需與 Cognito app client 的 callback URL 一致。 */
const REDIRECT_URI = `${window.location.origin}/`;

/** 管理後台的網址片段：`#admin` 或 `#admin/<功能>`。 */
const ADMIN_ROUTE = /^#admin(?:\/([a-z-]+))?$/;

/** 在 localStorage 記錄「不再顯示 Passkey 提示」時使用的鍵。 */
const PASSKEY_TIP_STORAGE_KEY = "xmd.passkeyTipDismissed";

/**
 * 每個工作最多可包含的推文數：部署參數 `MaxTweetsPerJob` 的預設值。
 * 取得 `GET /api/quota` 的回應後改用伺服器的設定。
 */
const DEFAULT_MAX_URLS = 20;

/** 第一次輪詢前等待的毫秒數；之後每次增加相同間隔。 */
const POLL_STEP_MS = 2000;

/** 輪詢間隔上限（毫秒），避免觸發 API 的流量限制。 */
const POLL_MAX_INTERVAL_MS = 10000;

/** 放棄輪詢前的最長等待時間（毫秒），略長於 Worker 的 15 分鐘上限。 */
const POLL_TIMEOUT_MS = 17 * 60 * 1000;

/** 超過這個毫秒數才顯示進度條，避免很快完成時閃現（LeoKit Progress 規範）。 */
const PROGRESS_DELAY_MS = 1000;

/** 各種媒體的名稱。 */
const MEDIA_TYPE_LABELS = {
  photo: "照片",
  video: "影片",
  animated_gif: "GIF",
};

/** 各種工作狀態對應的 Badge：狀態一律由圖示加文字表達，不只靠顏色。 */
const STATUS_BADGES = {
  pending: { label: "排隊中", tone: "neutral", icon: "clock" },
  running: { label: "處理中", tone: "brand", icon: "clock" },
  succeeded: { label: "已完成", tone: "success", icon: "check" },
  failed: { label: "失敗", tone: "danger", icon: "alert" },
};

/** 頁面上的元件與狀態。 */
const ui = {
  /** 推文網址清單：一格一則，填滿時把焦點移到送出按鈕。 */
  urls: new TweetUrlList({
    max: DEFAULT_MAX_URLS,
    onFull: () => ui.submit.focus(),
  }),
  /** 「一併下載被引用推文的媒體」勾選框。 */
  includeQuoted: LK.Checkbox({
    label: "一併下載被引用推文的媒體",
    description: "被引用推文的媒體會以原作者與原推文命名。",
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
  /**
   * Gallery 的狀態；下載工作成功後才有值。
   * @type {null | {job: any, items: any[], selected: Set<string>, count: HTMLElement,
   *   actions: HTMLElement, banner: HTMLElement, tiles: Map<string, HTMLElement>,
   *   downloadAll: HTMLButtonElement, downloadSelected: HTMLButtonElement,
   *   packing: boolean}}
   */
  gallery: null,
  /** 下載頁的內容；第一次顯示時建立，之後切換畫面也保留輸入與進度。 */
  view: null,
  /**
   * 「改用 Passkey 登入」的提示；使用者關閉過則為 `null`。
   * @type {null | HTMLElement}
   */
  passkeyTip: null,
  /** 這次載入頁面後是否已經查詢過 Passkey。 */
  passkeyChecked: false,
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
  const urls = ui.urls.check();
  return urls === null ? null : { urls };
}

/**
 * 顯示今天剩餘的配額；`GET /api/quota` 的回應另外帶有每個工作的推文上限。
 * @param {any} quota API 回傳的配額狀態；無法取得時為 `null`。
 */
function renderQuota(quota) {
  ui.urls.setMax(quota?.max_tweets_per_job);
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

/**
 * 向伺服器查詢今天剩餘的配額；失敗時只清空顯示，不影響其他操作。
 *
 * 配額只是輔助資訊，請求以低優先順序送出，不和使用者的操作搶頻寬。
 */
async function refreshQuota() {
  try {
    renderQuota(
      await callApi("GET", QUOTA_API, undefined, { priority: "low" }),
    );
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
  ui.gallery = null;
  ui.jobCard.hidden = false;
  ui.jobBadge.replaceChildren();
  ui.jobStatus.textContent = "正在建立下載工作…";
  ui.jobProgress.replaceChildren();
  ui.jobResult.replaceChildren();
  ui.progressTimer = window.setTimeout(() => {
    ui.jobProgress.replaceChildren(
      LK.Progress({ ariaLabel: "正在取得媒體清單" }),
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
      return `正在取得 ${count} 則推文的媒體清單。`;
    case "succeeded":
      return `找到 ${job.media_count} 個檔案。勾選要下載的檔案，或全部下載成 zip 檔。`;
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
 * 把毫秒轉成「分:秒」。
 * @param {number | null | undefined} ms 毫秒數。
 * @returns {string}
 */
function formatDuration(ms) {
  if (!Number.isFinite(ms)) {
    return "";
  }
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/**
 * 把 API 回傳的媒體清單（key 為 `{作者}_{推文 ID}`）攤平成依推文順序
 * 排列的媒體陣列；格式不正確的項目略過。
 * @param {any} media API 回傳的 `media`。
 * @returns {any[]}
 */
function manifestItems(media) {
  if (!media || typeof media !== "object") {
    return [];
  }
  return Object.values(media)
    .flatMap((items) => (Array.isArray(items) ? items : []))
    .filter((item) => typeof item?.file === "string");
}

/**
 * 建立一個 Gallery 項目的縮圖；沒有縮圖或載入失敗時顯示媒體種類。
 * @param {any} item 媒體清單中的一個媒體。
 * @returns {HTMLElement}
 */
function galleryThumbnail(item) {
  const fallback = LK.h("span", {
    class: "gallery-fallback footnote",
    text: MEDIA_TYPE_LABELS[item.type] ?? "檔案",
  });
  if (typeof item.thumbnail_url !== "string" || !item.thumbnail_url.startsWith("https://")) {
    return fallback;
  }
  const image = LK.h("img", {
    class: "gallery-image",
    src: item.thumbnail_url,
    alt: "",
    loading: "lazy",
    decoding: "async",
  });
  image.addEventListener("error", () => image.replaceWith(fallback));
  return image;
}

/**
 * 建立一個 Gallery 項目：按下切換是否選取。
 * @param {any} item 媒體清單中的一個媒體。
 * @returns {HTMLElement}
 */
function galleryItem(item) {
  const typeLabel = MEDIA_TYPE_LABELS[item.type] ?? "檔案";
  const children = [
    galleryThumbnail(item),
    LK.h("span", { class: "gallery-check", "aria-hidden": "true" }, [
      LK.icon("check"),
    ]),
  ];
  if (item.type !== "photo") {
    const duration = formatDuration(item.duration_ms);
    children.push(
      LK.Badge({
        label: duration ? `${typeLabel} ${duration}` : typeLabel,
        tone: "neutral",
        class: "gallery-badge",
      }),
    );
  }
  const tile = LK.h(
    "button",
    {
      type: "button",
      class: "gallery-item",
      "aria-pressed": "false",
      "aria-label": `選取${typeLabel}：${item.file}`,
      title: item.file,
    },
    children,
  );
  tile.addEventListener("click", () => toggleGalleryItem(item.file));
  ui.gallery.tiles.set(item.file, tile);
  return LK.h("li", { class: "gallery-cell" }, [tile]);
}

/**
 * 切換一個檔案的選取狀態。
 * @param {string} key 檔案在 zip 內的檔名（媒體清單的 `file`）。
 */
function toggleGalleryItem(key) {
  const { selected } = ui.gallery;
  if (selected.has(key)) {
    selected.delete(key);
  } else {
    selected.add(key);
  }
  renderGallerySelection();
}

/**
 * 全選或取消全選。
 * @param {boolean} all 是否全選。
 */
function selectAllGallery(all) {
  const { items, selected } = ui.gallery;
  selected.clear();
  if (all) {
    for (const item of items) {
      selected.add(item.file);
    }
  }
  renderGallerySelection();
}

/**
 * 依選取狀態更新項目、數量與下載按鈕：沒有選取時「全部下載」是主要按鈕，
 * 有選取時改由「下載選取的檔案」擔任，畫面上只有一個主要按鈕。
 */
function renderGallerySelection() {
  const { items, selected, count, actions, tiles, downloadAll, downloadSelected } =
    ui.gallery;
  for (const [key, tile] of tiles) {
    tile.setAttribute("aria-pressed", String(selected.has(key)));
  }
  count.textContent = `已選取 ${selected.size} / ${items.length} 個檔案`;
  downloadAll.classList.toggle("lk-btn--primary", !selected.size);
  downloadAll.classList.toggle("lk-btn--secondary", selected.size > 0);
  const buttons = [downloadAll];
  // 打包中的按鈕保留在畫面上，即使使用者取消了全部的選取。
  if (selected.size || isButtonBusy(downloadSelected)) {
    if (!isButtonBusy(downloadSelected)) {
      downloadSelected.replaceChildren(`下載選取的 ${selected.size} 個`);
    }
    buttons.push(downloadSelected);
  }
  actions.replaceChildren(LK.h("span", { class: "lk-spacer" }), ...buttons);
}

/**
 * 請後端依媒體清單下載檔案並打包成 zip，完成後開始下載。檔案只在使用者
 * 按下時才下載；同一組檔案打包過就直接沿用。
 * @param {"all" | "selected"} scope 下載全部或選取的檔案。
 */
async function downloadGalleryFiles(scope) {
  const gallery = ui.gallery;
  const { job, items, selected, banner } = gallery;
  const all = scope === "all";
  const button = all ? gallery.downloadAll : gallery.downloadSelected;
  const other = all ? gallery.downloadSelected : gallery.downloadAll;
  if (gallery.packing || (!all && !selected.size)) {
    return;
  }
  const keys = items
    .map((item) => item.file)
    .filter((key) => all || selected.has(key));
  const what =
    keys.length === items.length
      ? `全部 ${keys.length} 個檔案`
      : `選取的 ${keys.length} 個檔案`;
  const label = button.textContent;
  gallery.packing = true;
  showBanner(banner, null);
  setButtonBusy(button, true, label);
  other.disabled = true;
  shell.announcer.textContent = `正在下載並打包${what}。`;
  // 很快就完成（例如同一組檔案已經打包過）時不顯示進度，避免閃現。
  gallery.progressTimer = window.setTimeout(
    () => renderPackingProgress(gallery.progress, null),
    PROGRESS_DELAY_MS,
  );
  try {
    const base = `${JOBS_API}/${job.job_id}/selections`;
    let selection = await callApi("POST", base, { keys });
    const deadline = Date.now() + POLL_TIMEOUT_MS;
    let interval = POLL_STEP_MS;
    while (
      (selection.status === "pending" || selection.status === "running") &&
      Date.now() < deadline
    ) {
      if (ui.gallery === gallery && selection.progress) {
        window.clearTimeout(gallery.progressTimer);
        renderPackingProgress(gallery.progress, selection.progress);
      }
      await sleep(interval);
      // 下載大檔案可能要一段時間，間隔逐步拉長以免觸發流量限制。
      interval = Math.min(interval + POLL_STEP_MS, POLL_MAX_INTERVAL_MS);
      try {
        selection = await callApi(
          "GET",
          `${base}/${encodeURIComponent(selection.selection_id)}`,
        );
      } catch (error) {
        // 被限流時稍後重試，而不是讓整次打包失敗。
        if (!(error instanceof ApiError && error.status === 429)) {
          throw error;
        }
      }
    }
    if (ui.gallery !== gallery) {
      return;
    }
    const failures = Array.isArray(selection.failures) ? selection.failures : [];
    if (selection.status === "succeeded" && selection.download_url) {
      window.location.assign(selection.download_url);
      const again = LK.h(
        "a",
        { class: "lk-btn lk-btn--plain lk-btn--sm label-sm", href: selection.download_url },
        ["重新下載"],
      );
      const partial = failures.length
        ? `zip 內有 ${selection.saved} 個檔案；${failures.length} 個檔案無法下載：${describeFileFailures(failures)}。`
        : "";
      showBanner(banner, {
        tone: failures.length ? "warning" : "success",
        message: `已開始下載${what}（zip）。${partial}沒有開始的話，請按「重新下載」。`,
        actions: [again],
      });
      shell.announcer.textContent = `已開始下載${what}。`;
    } else {
      const reason = sentence(
        selection.error ??
          (Date.now() >= deadline ? "打包逾時" : "無法打包檔案"),
      );
      showBanner(banner, {
        tone: "danger",
        message: failures.length
          ? `${reason}無法下載的檔案：${describeFileFailures(failures)}。`
          : reason,
      });
    }
  } catch (error) {
    if (error instanceof AuthError && error.expired) {
      showSignedOut(error.message);
      return;
    }
    const tone =
      error instanceof ApiError && error.status === 429 ? "warning" : "danger";
    showBanner(banner, { tone, message: describeError(error) });
  } finally {
    window.clearTimeout(gallery.progressTimer);
    gallery.progress.hidden = true;
    gallery.progress.replaceChildren();
    gallery.packing = false;
    other.disabled = false;
    setButtonBusy(button, false, label);
    if (ui.gallery === gallery) {
      renderGallerySelection();
    }
  }
}

/**
 * 顯示打包進度。下載中顯示百分比與已下載的檔案數；還沒開始下載或正在
 * 打包 zip 時，不知道還要多久，改用不確定的進度條。
 * @param {HTMLElement} area 顯示進度的區塊。
 * @param {null | {stage: string, done: number, total: number, percent: number}} progress
 *   後端回傳的進度；null 表示 Worker 還沒開始下載。
 */
function renderPackingProgress(area, progress) {
  const downloading = progress?.stage === "downloading";
  const percent = downloading ? Math.round(progress.percent) : null;
  let text = "正在準備下載…";
  if (downloading) {
    text = `已下載 ${progress.done}/${progress.total} 個檔案`;
  } else if (progress?.stage === "packing") {
    text = "檔案都下載好了，正在打包 zip…";
  }
  area.hidden = false;
  area.replaceChildren(
    LK.h("div", { class: "gallery-progress-row" }, [
      LK.Progress({ value: percent, ariaLabel: "下載並打包的進度" }),
      percent === null
        ? null
        : LK.h("span", { class: "footnote tabular", text: `${percent}%` }),
    ]),
    LK.h("p", { class: "gallery-progress-text footnote", text }),
  );
}

/**
 * 列出下載失敗的檔案，最多列 3 個，其餘以數量表示。
 * @param {{file: string, reason: string}[]} failures 下載失敗的檔案。
 * @returns {string}
 */
function describeFileFailures(failures) {
  const shown = failures
    .slice(0, 3)
    .map((failure) => `${failure.file}（${failure.reason}）`);
  const more = failures.length - shown.length;
  return more > 0 ? `${shown.join("、")} 等 ${failures.length} 個` : shown.join("、");
}

/**
 * 產生成功工作的 Gallery：勾選要下載的檔案，或全部下載。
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
        message: `有 ${issues.length} 則推文無法取得媒體，原因列在下方；其餘媒體列在 Gallery。`,
      }),
    );
  }
  const items = manifestItems(job.media);
  if (!items.length) {
    return nodes;
  }
  const downloadAll = LK.Button({
    label: "全部下載（zip）",
    onClick: () => downloadGalleryFiles("all"),
  });
  downloadAll.id = "download-all";
  const downloadSelected = LK.Button({
    label: "下載選取的檔案",
    onClick: () => downloadGalleryFiles("selected"),
  });
  downloadSelected.id = "download-selected";
  ui.gallery = {
    job,
    items,
    selected: new Set(),
    count: LK.h("span", { id: "gallery-count", class: "footnote tabular" }),
    actions: LK.h("div", { class: "lk-card__foot gallery-actions" }),
    banner: LK.h("div", { id: "gallery-banner", class: "form-banner" }),
    progress: LK.h("div", {
      id: "gallery-progress",
      class: "gallery-progress",
      hidden: true,
    }),
    progressTimer: 0,
    tiles: new Map(),
    downloadAll,
    downloadSelected,
    packing: false,
  };
  const toolbar = LK.h("div", { class: "gallery-toolbar" }, [
    ui.gallery.count,
    LK.h("span", { class: "lk-spacer" }),
    LK.Button({
      label: "全選",
      variant: "plain",
      size: "sm",
      onClick: () => selectAllGallery(true),
    }),
    LK.Button({
      label: "取消全選",
      variant: "plain",
      size: "sm",
      onClick: () => selectAllGallery(false),
    }),
  ]);
  nodes.push(
    toolbar,
    LK.h(
      "ul",
      { id: "gallery", class: "gallery", "aria-label": "下載的媒體" },
      items.map(galleryItem),
    ),
  );
  const expires = new Date(job.expires_at);
  const retention = Number.isNaN(expires.getTime())
    ? ""
    : `媒體清單保留到 ${dateTimeFormat.format(expires)}；`;
  nodes.push(
    LK.h("p", {
      class: "gallery-note footnote",
      text: `${retention}按下下載後才會從 X 下載檔案並打包成 zip，檔案較多時需要等候一下。`,
    }),
    ui.gallery.banner,
    ui.gallery.actions,
    ui.gallery.progress,
  );
  renderGallerySelection();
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
      ? `下載工作已完成，找到 ${job.media_count} 個檔案。`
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
    ui.urls.showServerError(error.message, error.invalid);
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
  document.title = "登入｜X 媒體下載器";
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
  const requestInvitation = LK.Button({
    label: "申請邀請",
    variant: "secondary",
    onClick: openRequestDialog,
  });
  requestInvitation.id = "request-invitation";
  const card = LK.Card({
    children: [
      LK.EmptyState({
        icon: "user",
        title: "登入後開始下載",
        body: "這是邀請制服務，請使用邀請信上的電子郵件登入；可以使用密碼或 Passkey。還沒有帳號的話可以申請邀請，管理員核准後會寄出邀請信。",
        actions: [signIn, requestInvitation],
      }),
    ],
  });
  const children = [signedOutBanner];
  showBanner(signedOutBanner, null);
  if (message) {
    children.push(
      LK.Banner({ tone: "warning", icon: "info", message: sentence(message) }),
    );
  }
  shell.main.replaceChildren(...children, card);
  applyTheme();
}

/** 登入畫面上方的提示位置（例如申請已送出）。 */
const signedOutBanner = LK.h("div", {
  id: "signed-out-banner",
  class: "form-banner",
});

/**
 * 驗證申請邀請的電子郵件，有錯誤時在欄位上顯示。
 * @param {FieldSlot} field 電子郵件欄位。
 * @returns {null | string} 小寫的電子郵件；有錯誤時為 `null`。
 */
function validateRequestEmail(field) {
  const email = field.value.trim().toLowerCase();
  let error = "";
  if (!email) {
    error = "還沒有輸入電子郵件。";
  } else if (!EMAIL_PATTERN.test(email)) {
    error = "這不是有效的電子郵件，請再確認一次。";
  }
  field.setError(error);
  if (error) {
    field.input.focus();
    return null;
  }
  return email;
}

/** 開啟「申請邀請」對話框（不需要登入）。 */
function openRequestDialog() {
  const field = new FieldSlot(
    {
      id: "request-email",
      label: "電子郵件",
      type: "email",
      placeholder: "例：you@example.com",
      help: "管理員核准後，邀請信會寄到這個電子郵件。",
    },
    {
      // 使用者自己的電子郵件：讓瀏覽器自動填入，並關閉自動更正與大寫。
      name: "email",
      autocomplete: "email",
      inputmode: "email",
      autocapitalize: "none",
      autocorrect: "off",
      spellcheck: "false",
      enterkeyhint: "send",
      required: true,
      autofocus: true,
    },
  );
  const submit = LK.Button({ label: "送出申請", type: "submit" });
  submit.id = "request-submit";
  const cancel = LK.Button({
    label: "取消",
    variant: "secondary",
    onClick: () => dialog.close(),
  });
  const { dialog, form, banner } = formDialog({
    id: "request-form",
    title: "申請邀請",
    body: "送出後由管理員確認；核准後會寄出附上臨時密碼與登入網址的邀請信。",
    fields: [field.element],
    actions: [cancel, submit],
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isButtonBusy(submit)) {
      return;
    }
    showBanner(banner, null);
    const email = validateRequestEmail(field);
    if (email === null) {
      return;
    }
    setButtonBusy(submit, true, "送出申請");
    try {
      const data = await callPublicApi("POST", INVITATION_REQUESTS_API, {
        email,
      });
      dialog.close();
      showBanner(
        signedOutBanner,
        {
          tone: "success",
          title: "已送出申請",
          message: sentence(data?.message ?? "管理員核准後會寄出邀請信"),
        },
        true,
      );
      shell.announcer.textContent = "已送出申請";
    } catch (error) {
      if (error instanceof ApiError && error.status === 400) {
        field.setError(sentence(error.message));
        field.input.focus();
      } else {
        const tone =
          error instanceof ApiError && error.status === 429 ? "warning" : "danger";
        showBanner(banner, { tone, message: describeError(error) });
      }
    } finally {
      setButtonBusy(submit, false, "送出申請");
    }
  });
}

/**
 * 建立「改用 Passkey 登入」的提示；使用者關閉後不再顯示。
 *
 * 一開始先隱藏，查詢到使用者還沒有 Passkey 才顯示（見 `refreshPasskeyTip`）。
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
    title: "改用 Passkey 登入",
    message: "設定後可以用 Face ID、Touch ID 或裝置螢幕鎖登入，不必輸入密碼。",
    actions: [
      LK.Button({
        label: "新增 Passkey",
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
      ui.passkeyTip = null;
    },
  });
  tip.id = "passkey-tip";
  tip.hidden = true;
  return tip;
}

/**
 * 查詢使用者是否已經有 Passkey，還沒有才顯示提示。
 *
 * 新增 Passkey 要先前往 Cognito 的頁面，回到本站時會重新載入，所以每次載入
 * 只查詢一次；查詢失敗時維持隱藏。提示不影響操作，請求以低優先順序送出。
 */
async function refreshPasskeyTip() {
  if (!ui.passkeyTip || ui.passkeyChecked) {
    return;
  }
  ui.passkeyChecked = true;
  try {
    const data = await callApi("GET", PASSKEYS_API, undefined, {
      withAccessToken: true,
      priority: "low",
    });
    if (ui.passkeyTip) {
      ui.passkeyTip.hidden = data?.registered !== false;
    }
  } catch (error) {
    if (error instanceof AuthError && error.expired) {
      showSignedOut(error.message);
    }
  }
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
    label: "新增 Passkey",
    variant: "plain",
    size: "sm",
    onClick: () => window.location.assign(auth.passkeyUrl),
  });
  addPasskey.id = "add-passkey";
  ui.passkeyTip = passkeyTip();
  return LK.h(
    "section",
    { id: "download", class: "lk-stack lk-stack--loose" },
    [
      LK.h("p", {
        class: "page-intro callout",
        text: "照片以原始尺寸下載，影片選擇最高位元率的版本；先列出推文中的媒體，挑選後再下載並打包成 zip 檔。",
      }),
      ui.passkeyTip,
      LK.Card({ children: [form] }),
      ui.jobCard,
      LK.h("div", { class: "page-note" }, [
        LK.h("p", {
          class: "footnote",
          text: "媒體清單保留 1 天，zip 下載連結 1 小時內有效；逾期請重新建立下載工作。",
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
  shell.main.replaceChildren(ui.view);
  applyTheme();
  refreshQuota();
  refreshPasskeyTip();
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
  // 播報區一直留在頁面上：切換畫面時重新插入的 live region，螢幕閱讀器
  // 不一定會朗讀，登入畫面原本也沒有播報區。
  document
    .getElementById("app")
    .replaceChildren(shell.appBar, shell.main, shell.announcer);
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
