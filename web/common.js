"use strict";

/*
 * 下載頁與管理後台共用的工具：API 呼叫、欄位、格式、對話框與頁面外框。
 * 依 index.html 的順序載入：LeoKit → auth.js → common.js → admin.js → app.js。
 */

/** LeoKit 的元件工廠，由 vendor/leokit/leokit.iife.js 掛在 window 上。 */
const LK = window.LeoKit;

/** 電子郵件的基本格式；詳細驗證交給伺服器與 Cognito。 */
const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** 追蹤系統深色模式的媒體查詢；主題一律跟隨系統，不另做切換器。 */
const darkScheme = window.matchMedia("(prefers-color-scheme: dark)");

/** 顯示日期與時間用的格式（例如配額重置、排程寄送的時間）。 */
const dateTimeFormat = new Intl.DateTimeFormat("zh-TW", {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/**
 * 登入狀態；頁面初始化後才會有值（由 app.js 設定）。
 * @type {null | CognitoAuth}
 */
let auth = null;

/** 頁面外框：頁首、主要內容與螢幕閱讀器播報區。 */
const shell = {
  /** 頁首的位置；切換畫面時重建。 */
  appBar: LK.h("div"),
  /** 主要內容的位置；依畫面切換。 */
  main: LK.h("main", { class: "page lk-stack lk-stack--loose" }),
  /** 只給螢幕閱讀器的狀態播報區。 */
  announcer: LK.h("p", {
    class: "visually-hidden",
    role: "status",
    "aria-live": "polite",
  }),
};

/** API 回應錯誤。 */
class ApiError extends Error {
  /**
   * @param {number} status HTTP 狀態碼；沒有收到回應時為 0。
   * @param {string} message 伺服器回傳或依狀態碼產生的錯誤訊息。
   * @param {any} [data] 回應的 JSON 內容。
   * @param {{cause?: unknown}} [options] `cause` 為造成這個錯誤的原始錯誤
   *   （例如連線失敗時 `fetch` 拋出的錯誤）。
   */
  constructor(status, message, data, options = {}) {
    super(message, { cause: options.cause });
    /** HTTP 狀態碼。 */
    this.status = status;
    /** 伺服器指出的無效輸入（例如推文網址或電子郵件）。 */
    this.invalid = Array.isArray(data?.invalid) ? data.invalid : [];
    /** 每日配額用完時，伺服器回傳的配額狀態。 */
    this.quota = data?.quota ?? null;
  }
}

/**
 * 在 LeoKit 欄位的輸入元素上設定 TextField 沒有提供的屬性（例如
 * `autocomplete`、`required`）。
 * @param {HTMLElement} input 輸入元素。
 * @param {Record<string, string | boolean>} attributes 屬性；`true` 代表
 *   不帶值的布林屬性。
 */
function setInputAttributes(input, attributes) {
  for (const [name, value] of Object.entries(attributes)) {
    input.setAttribute(name, value === true ? "" : String(value));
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
   * @param {Record<string, string | boolean>} [inputAttributes] 另外設定在
   *   輸入元素上的屬性，重建後也會保留。
   */
  constructor(options, inputAttributes = {}) {
    /** 建立欄位的固定設定。 */
    this.options = options;
    /** 另外設定在輸入元素上的屬性。 */
    this.inputAttributes = inputAttributes;
    /** 目前的錯誤訊息；沒有錯誤時為空字串。 */
    this.error = "";
    /** 目前掛在畫面上的欄位元素。 */
    this.element = this.build("");
  }

  /**
   * 建立欄位元素。
   *
   * 沒有錯誤時明確設定 `aria-invalid="false"`：Firefox 與 Safari 會把空白
   * 的 `required` 欄位一開始就當成無效，使用者還沒輸入就朗讀「無效」。
   * @param {string} error 錯誤訊息；空字串代表沒有錯誤。
   * @param {string} [value] 欄位的內容。
   * @returns {HTMLElement}
   */
  build(error, value) {
    const element = LK.TextField({
      ...this.options,
      value: value ?? this.options.value,
      error: error || undefined,
    });
    const input = element.querySelector(".lk-input");
    setInputAttributes(input, this.inputAttributes);
    if (!error) {
      input.setAttribute("aria-invalid", "false");
    }
    return element;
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
    const next = this.build(error, this.value);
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

/** 把 access token 交給 API 時使用的請求標頭；需與 API Lambda 一致。 */
const ACCESS_TOKEN_HEADER = "X-Cognito-Access-Token";

/** 無法連線到 API 時顯示的訊息。 */
const CONNECTION_ERROR_MESSAGE = "無法連線到伺服器，請檢查網路後再試一次。";

/**
 * 帶著 ID token 呼叫 API 並回傳 JSON 內容。
 *
 * 收到 401 時先換新 token 再重試一次；仍然 401 表示登入已失效。每次請求
 * 最多等待 `REQUEST_TIMEOUT_MS`（auth.js）。
 * @param {string} method HTTP 方法。
 * @param {string} path API 路徑。
 * @param {object} [body] 請求內容。
 * @param {{withAccessToken?: boolean, priority?: RequestPriority}} [options]
 *   `withAccessToken` 為 true 時另外以 `X-Cognito-Access-Token` 標頭帶入
 *   access token；`priority` 為 `"low"` 時讓這個請求讓出頻寬給使用者操作
 *   觸發的請求（不支援的瀏覽器會忽略）。
 * @returns {Promise<any>}
 */
async function callApi(method, path, body, options = {}) {
  const send = async () => {
    const headers = {
      "Content-Type": "application/json",
      Authorization: await auth.idToken(),
    };
    if (options.withAccessToken) {
      headers[ACCESS_TOKEN_HEADER] = await auth.accessToken();
    }
    return fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      priority: options.priority ?? "auto",
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  };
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
    throw new ApiError(
      0,
      networkErrorMessage(error, CONNECTION_ERROR_MESSAGE),
      undefined,
      { cause: error },
    );
  }
  if (response.status === 401) {
    auth.clear();
    throw new AuthError("登入已過期，請重新登入。", { expired: true });
  }
  return readResponse(response);
}

/**
 * 呼叫不需要登入的 API（例如申請邀請）並回傳 JSON 內容；不帶任何 token。
 * @param {string} method HTTP 方法。
 * @param {string} path API 路徑。
 * @param {object} body 請求內容。
 * @returns {Promise<any>}
 */
async function callPublicApi(method, path, body) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (error) {
    throw new ApiError(
      0,
      networkErrorMessage(error, CONNECTION_ERROR_MESSAGE),
      undefined,
      { cause: error },
    );
  }
  return readResponse(response);
}

/**
 * 讀取 API 回應的 JSON 內容；狀態碼不是 2xx 時拋出 `ApiError`。
 * @param {Response} response API 回應。
 * @returns {Promise<any>}
 */
async function readResponse(response) {
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    // 讀取內容途中逾時：沒有拿到完整的回應，視為連線失敗。
    if (error instanceof DOMException && error.name === "TimeoutError") {
      throw new ApiError(0, networkErrorMessage(error, ""), undefined, {
        cause: error,
      });
    }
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
 * 把 ISO 8601 時間轉成顯示用的文字。
 * @param {string | null | undefined} value 時間字串。
 * @returns {string}
 */
function formatTime(value) {
  const time = new Date(value ?? "");
  return Number.isNaN(time.getTime()) ? "" : dateTimeFormat.format(time);
}

/**
 * 回傳錯誤要顯示給使用者的訊息。
 * @param {unknown} error 發生的錯誤。
 * @returns {string}
 */
function describeError(error) {
  return error instanceof Error && error.message
    ? sentence(error.message)
    : "發生未預期的錯誤，請稍後再試。";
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

/**
 * 在指定位置顯示 Banner；傳入 `null` 則清除。
 * @param {HTMLElement} slot Banner 的位置。
 * @param {null | {tone: string, message: string, title?: string}} banner
 *   提示內容。
 * @param {boolean} [dismissible] 是否可以關閉。
 */
function showBanner(slot, banner, dismissible = false) {
  if (banner === null) {
    slot.replaceChildren();
    return;
  }
  const icons = { success: "check", danger: "alert", warning: "alert" };
  slot.replaceChildren(
    LK.Banner({
      ...banner,
      icon: icons[banner.tone] ?? "info",
      onDismiss: dismissible ? () => slot.replaceChildren() : undefined,
    }),
  );
}

/**
 * 切換按鈕的載入狀態：保留原尺寸，把標籤換成 spinner 並鎖住互動。
 *
 * 不使用 `disabled`：停用態會降低不透明度，看起來像「不能按」而不是
 * 「處理中」。互動改由 `aria-busy` 鎖住（見 style.css）。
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
 * 回傳按鈕是否在載入狀態。
 * @param {HTMLButtonElement} button 按鈕。
 * @returns {boolean}
 */
function isButtonBusy(button) {
  return button.getAttribute("aria-busy") === "true";
}

/**
 * 依系統主題設定 LeoKit 的主題；深色主題的卡片不用陰影（LeoKit Card 規範）。
 * 每次畫面重建後呼叫，讓新的卡片也套用。
 */
function applyTheme() {
  const theme = darkScheme.matches ? "dark" : "light";
  LK.setTheme(theme);
  for (const card of document.querySelectorAll(".lk-card")) {
    card.classList.toggle("lk-card--flat", theme === "dark");
  }
}

/**
 * 重建頁首。
 * @param {object} options 頁首內容。
 * @param {string} [options.title] 標題。
 * @param {HTMLElement[]} [options.actions] 右側的動作。
 * @param {boolean} [options.signedIn] 是否顯示使用者與登出按鈕。
 */
function renderAppBar({ title = "X 媒體下載器", actions = [], signedIn = false }) {
  const items = [...actions];
  if (signedIn) {
    items.push(
      LK.h("span", {
        id: "account",
        class: cxClass("account footnote", actions.length && "account--compact"),
        text: auth.email,
      }),
      LK.Button({
        label: "登出",
        variant: "plain",
        size: "sm",
        onClick: () => auth.signOut(),
      }),
    );
  }
  const bar = LK.AppBar({ title, class: "page-bar", actions: items });
  if (auth?.version) {
    // 版本號接在標題右側，以較小、較淡的字顯示。
    bar.querySelector(".lk-appbar__title").append(
      " ",
      LK.h("span", {
        id: "app-version",
        class: "app-version caption tabular",
        text: `v${auth.version}`,
      }),
    );
  }
  shell.appBar.replaceWith(bar);
  shell.appBar = bar;
}

/**
 * 合併 class 名稱，略過空值。
 * @param {...(string | false | 0 | null | undefined)} names class 名稱。
 * @returns {string}
 */
function cxClass(...names) {
  return names.filter(Boolean).join(" ");
}

/**
 * 回傳點擊位置是否在對話框的外框之外（也就是點在背景上）。
 *
 * 不能只看 `event.target`：點在對話框本身的 padding 或子元素之間的空隙時，
 * target 也是 dialog。
 * @param {PointerEvent} event 指標事件。
 * @param {HTMLDialogElement} dialog 對話框。
 * @returns {boolean}
 */
function isOutsideDialog(event, dialog) {
  const rect = dialog.getBoundingClientRect();
  return (
    event.clientX < rect.left ||
    event.clientX > rect.right ||
    event.clientY < rect.top ||
    event.clientY > rect.bottom
  );
}

/**
 * 為不支援 `closedby` 的瀏覽器（Safari）補上點背景關閉。按下與放開都要在
 * 背景上，避免從對話框內拖曳選取文字、在背景放開時誤關。
 * @param {HTMLDialogElement} dialog 對話框。
 */
function addLightDismissFallback(dialog) {
  let pressedOutside = false;
  dialog.addEventListener("pointerdown", (event) => {
    pressedOutside = isOutsideDialog(event, dialog);
  });
  dialog.addEventListener("pointerup", (event) => {
    if (pressedOutside && isOutsideDialog(event, dialog)) {
      dialog.close();
    }
  });
}

/**
 * 以原生 `dialog` 開啟對話框：焦點鎖、Esc 與返回手勢關閉、背景遮罩以及
 * 關閉後把焦點還給原本的按鈕，都交給瀏覽器（LeoKit Dialog 的建議做法）。
 * 一開始的焦點由內容中帶有 `autofocus` 的元素決定。關閉後自動移除。
 * @param {HTMLElement} panel 對話框內容。
 * @param {string} titleId 對話框標題的 id，作為朗讀的名稱。
 * @param {{lightDismiss?: boolean}} [options] `lightDismiss` 為 true 時，
 *   點背景也會關閉（`closedby="any"`）；有輸入內容的表單不要使用，以免誤觸
 *   而失去輸入的內容。
 * @returns {HTMLDialogElement}
 */
function openModal(panel, titleId, options = {}) {
  const dialog = /** @type {HTMLDialogElement} */ (
    LK.h(
      "dialog",
      {
        class: "modal",
        "aria-labelledby": titleId,
        closedby: options.lightDismiss ? "any" : null,
      },
      [panel],
    )
  );
  if (options.lightDismiss && !("closedBy" in HTMLDialogElement.prototype)) {
    addLightDismissFallback(dialog);
  }
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

/**
 * 建立對話框的標題。對話框是獨立於頁面的視窗，標題使用 `h1`；外觀沿用
 * LeoKit Dialog。
 * @param {string} title 標題文字。
 * @returns {HTMLElement}
 */
function dialogTitle(title) {
  return LK.h("h1", {
    id: LK.uid("dialog-title"),
    class: "lk-dialog__title title-3",
    text: title,
  });
}

/**
 * 顯示確認對話框。
 *
 * 按鈕放在 `<form method="dialog">` 中，按下後由瀏覽器關閉對話框，並把按鈕
 * 的 `value` 設為 `returnValue`；按 Esc 或點背景關閉時 `returnValue` 是
 * 空字串，視為取消。破壞性操作的預設焦點在「取消」，避免直接按 Enter 就執行。
 * @param {object} options 對話框內容。
 * @param {string} options.title 問句，說明要做什麼。
 * @param {string} options.body 說明後果。
 * @param {string} options.confirmLabel 確認按鈕的文字（動詞）。
 * @param {boolean} [options.destructive] 是否為破壞性操作。
 * @returns {Promise<boolean>} 是否確認。
 */
function confirmDialog({ title, body, confirmLabel, destructive = false }) {
  return new Promise((resolve) => {
    const cancel = LK.Button({
      label: "取消",
      variant: "secondary",
      type: "submit",
    });
    cancel.value = "cancel";
    const confirm = LK.Button({
      label: confirmLabel,
      variant: destructive ? "destructive" : "primary",
      type: "submit",
    });
    confirm.value = "confirm";
    confirm.id = "confirm-action";
    (destructive ? cancel : confirm).autofocus = true;
    const heading = dialogTitle(title);
    const panel = LK.h("form", { method: "dialog", class: "lk-dialog" }, [
      heading,
      LK.h("p", { class: "lk-dialog__body callout", text: body }),
      LK.h("div", { class: "lk-dialog__actions" }, [cancel, confirm]),
    ]);
    const dialog = openModal(panel, heading.id, { lightDismiss: true });
    dialog.setAttribute("role", "alertdialog");
    dialog.addEventListener("close", () =>
      resolve(dialog.returnValue === "confirm"),
    );
  });
}

/**
 * 顯示含表單的對話框（沿用 LeoKit Dialog 的外觀）。
 *
 * 要一開始取得焦點的欄位，在輸入元素加上 `autofocus`。按 Esc 或返回手勢
 * 仍可關閉，但點背景不會，以免誤觸而失去輸入的內容。
 * @param {object} options 對話框內容。
 * @param {string} options.id 表單的 id。
 * @param {string} options.title 標題。
 * @param {string} [options.body] 說明。
 * @param {HTMLElement[]} options.fields 表單欄位。
 * @param {HTMLElement[]} options.actions 按鈕（取消在左、主要動作在右）。
 * @returns {{dialog: HTMLDialogElement, form: HTMLFormElement, banner: HTMLElement}}
 */
function formDialog({ id, title, body, fields, actions }) {
  const banner = LK.h("div", { class: "form-banner" });
  const heading = dialogTitle(title);
  const form = LK.h("form", { id, class: "lk-dialog modal-form", novalidate: true }, [
    heading,
    body ? LK.h("p", { class: "lk-dialog__body callout", text: body }) : null,
    LK.h("div", { class: "lk-stack" }, fields),
    banner,
    LK.h("div", { class: "lk-dialog__actions" }, actions),
  ]);
  const dialog = openModal(form, heading.id);
  return { dialog, form, banner };
}

/**
 * 讓 LeoKit 表格的捲動容器可以用鍵盤操作：窄螢幕上表格在容器內水平捲動，
 * 容器要能取得焦點，只用鍵盤的人才能捲動；並以表格標題命名這個區域。
 * @param {HTMLElement} table `LeoKit.Table` 回傳的元素（捲動容器）。
 * @returns {HTMLElement}
 */
function scrollableTable(table) {
  const caption = table.querySelector("caption");
  if (caption) {
    caption.id ||= LK.uid("table-caption");
    table.setAttribute("aria-labelledby", caption.id);
  }
  table.setAttribute("role", "region");
  table.tabIndex = 0;
  return table;
}
