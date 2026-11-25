"use strict";

/*
 * 下載頁的推文網址清單：一格一則，貼上或按 Enter 後自動新增下一格。
 * 依 index.html 的順序在 common.js 之後、app.js 之前載入。
 */

/** 推文 ID 的格式：1 到 20 位數字；需與後端的 tweet_url 模組一致。 */
const TWEET_ID_PATTERN = /^\d{1,20}$/;

/** 可接受的網域，其子網域（如 www、mobile）也可接受；需與後端一致。 */
const TWEET_HOSTS = ["x.com", "twitter.com"];

/** 網址路徑中緊接在推文 ID 之前的片段；需與後端一致。 */
const STATUS_SEGMENTS = ["status", "statuses"];

/** 同一行中多個網址之間的分隔字元：空白與逗號（含全形與頓號）。 */
const URL_SEPARATORS = /[\s,，、]+/u;

/** 第一格的範例文字。 */
const FIRST_URL_PLACEHOLDER =
  "例：https://x.com/someone/status/1234567890123456789";

/** 第二格以後的提示文字。 */
const NEXT_URL_PLACEHOLDER = "貼上下一則推文網址";

/** 無法辨識的網址或 ID 的錯誤訊息。 */
const INVALID_URL_MESSAGE =
  "無法辨識這個網址，請貼上 x.com 或 twitter.com 的推文網址或推文 ID。";

/**
 * 回傳推文網址或 ID 所指的推文 ID；無法辨識時回傳 `null`。
 *
 * 規則與後端的 `tweet_url.parse_tweet_id` 相同；送出後仍由伺服器驗證。
 * @param {string} value 使用者輸入的網址或 ID。
 * @returns {string | null}
 */
function parseTweetId(value) {
  const text = value.trim();
  if (TWEET_ID_PATTERN.test(text)) {
    return text;
  }
  let url;
  try {
    url = new URL(text.includes("://") ? text : `https://${text}`);
  } catch {
    return null;
  }
  const host = url.hostname.toLowerCase();
  const knownHost = TWEET_HOSTS.some(
    (name) => host === name || host.endsWith(`.${name}`),
  );
  if (!["http:", "https:"].includes(url.protocol) || !knownHost) {
    return null;
  }
  const segments = url.pathname.split("/").filter(Boolean);
  for (let i = 0; i + 1 < segments.length; i += 1) {
    if (
      STATUS_SEGMENTS.includes(segments[i]) &&
      TWEET_ID_PATTERN.test(segments[i + 1])
    ) {
      return segments[i + 1];
    }
  }
  return null;
}

/**
 * 從貼上的文字取出網址：逐行取出有效的推文網址或 ID（略過同一行的其他
 * 文字，例如「看這個 https://x.com/… 很棒」）；一行中沒有任何有效的網址
 * 時保留整行，讓使用者看到並修正。
 * @param {string} text 貼上的文字。
 * @returns {string[]}
 */
function splitPastedUrls(text) {
  const values = [];
  for (const line of text.split(/\r?\n|\r/)) {
    const words = line.split(URL_SEPARATORS).filter(Boolean);
    const found = words.filter((word) => parseTweetId(word) !== null);
    if (found.length) {
      values.push(...found);
    } else if (words.length) {
      values.push(line.trim());
    }
  }
  return values;
}

/**
 * 推文網址清單：一格一則推文網址，最多 `max` 則。
 *
 * - 貼上或按 Enter 且網址有效時，自動新增下一格並把焦點移過去；網址無效時
 *   留在原本那一格並顯示錯誤。
 * - 一次貼上多個網址時自動拆成多格；重複的推文與超過上限的部分不加入。
 * - 每格右側有移除按鈕；只剩一格時改為清空內容。
 */
class TweetUrlList {
  /**
   * @param {{max: number, onFull: () => void}} options `max` 為最多幾則；
   *   `onFull` 在清單已滿、沒有空白的格子可以移過去時呼叫。
   */
  constructor(options) {
    /** 最多可以輸入幾則推文。 */
    this.max = options.max;
    /** 清單已滿時的處理（例如把焦點移到送出按鈕）。 */
    this.onFull = options.onFull;
    /**
     * 每一格的元素與狀態。
     * @type {{item: HTMLElement, field: HTMLElement, input: HTMLInputElement,
     *   remove: HTMLButtonElement, errorNode: null | HTMLElement,
     *   error: string, touched: boolean}[]}
     */
    this.rows = [];
    /**
     * 清單下方的訊息；`null` 表示顯示預設的說明。
     * @type {null | {tone: "status" | "error", text: string}}
     */
    this.message = null;

    const labelId = LK.uid("url-list-label");
    /** 已填入幾則與上限。 */
    this.count = LK.h("span", { class: "url-list__count footnote tabular" });
    /** 所有格子。 */
    this.list = LK.h("ol", { class: "url-list__rows", role: "list" });
    /** 說明、狀態與錯誤訊息；內容改變時由螢幕閱讀器播報。 */
    this.note = LK.h("div", { class: "url-list__note", "aria-live": "polite" });
    /** 整個清單的元素。 */
    this.element = LK.h(
      "div",
      {
        id: "tweet-urls",
        class: "lk-field url-list",
        role: "group",
        "aria-labelledby": labelId,
      },
      [
        LK.h("div", { class: "url-list__head" }, [
          LK.h("span", {
            id: labelId,
            class: "lk-field__label subhead",
            text: "推文網址",
          }),
          this.count,
        ]),
        this.list,
        this.note,
      ],
    );
    this.insertRow(0);
    this.refresh();
  }

  /**
   * 回傳所有已填入的網址（去除前後空白、略過空白的格子）。
   * @returns {string[]}
   */
  values() {
    return this.rows.map((row) => row.input.value.trim()).filter(Boolean);
  }

  /**
   * 改變上限（例如從 API 取得部署參數後）；已經輸入的內容不會被刪除。
   * @param {unknown} max 新的上限。
   */
  setMax(max) {
    if (!Number.isInteger(max) || max < 1 || max === this.max) {
      return;
    }
    this.max = /** @type {number} */ (max);
    this.refresh();
  }

  /**
   * 送出前檢查所有格子；有錯誤時顯示並把焦點移到第一個錯誤的格子。
   * @returns {null | string[]} 通過時回傳所有網址。
   */
  check() {
    for (const row of this.rows) {
      row.touched = row.touched || Boolean(row.input.value.trim());
    }
    this.validate();
    const values = this.values();
    const invalid = this.rows.filter((row) => row.error);
    let error = "";
    if (values.length === 0) {
      error = "還沒有輸入推文網址，請至少貼上一則。";
    } else if (invalid.length) {
      error = `有 ${invalid.length} 則網址需要修正，請修正或移除後再送出。`;
    } else if (values.length > this.max) {
      error = `一次最多 ${this.max} 則推文，請移除多出來的網址。`;
    }
    this.message = error ? { tone: "error", text: error } : null;
    this.refresh();
    if (error) {
      this.focusRow(invalid[0] ?? this.rows[0]);
      return null;
    }
    return values;
  }

  /**
   * 顯示伺服器回報的錯誤；`invalid` 中的網址標示在對應的格子。
   * @param {string} message 伺服器的錯誤訊息。
   * @param {unknown[]} invalid 伺服器指出的無效網址。
   */
  showServerError(message, invalid) {
    const rejected = new Set(invalid.map((value) => String(value).trim()));
    const rows = this.rows.filter((row) =>
      rejected.has(row.input.value.trim()),
    );
    for (const row of rows) {
      row.touched = true;
      row.error = INVALID_URL_MESSAGE;
    }
    const hint = rows.length ? "請修正後重新送出。" : "";
    this.message = { tone: "error", text: `${sentence(message)}${hint}` };
    this.refresh();
    this.focusRow(rows[0] ?? this.rows[0]);
  }

  /**
   * 在指定位置新增一格。
   * @param {number} index 新格子的位置。
   * @param {string} [value] 格子的內容。
   * @returns {TweetUrlList["rows"][number]}
   */
  insertRow(index, value = "") {
    const input = /** @type {HTMLInputElement} */ (
      // 網址是識別碼而不是文章：關閉自動更正、自動大寫與拼字檢查。
      LK.h("input", {
        class: "lk-input body url-row__input",
        type: "text",
        name: "urls",
        inputmode: "url",
        enterkeyhint: "next",
        autocomplete: "off",
        autocapitalize: "none",
        autocorrect: "off",
        spellcheck: "false",
      })
    );
    input.value = value;
    const remove = /** @type {HTMLButtonElement} */ (
      LK.Button({ variant: "plain", icon: "close", class: "url-row__remove" })
    );
    const field = LK.h("div", { class: "lk-field url-row__field" }, [
      LK.h("div", { class: "url-row__line" }, [
        LK.h("div", { class: "lk-field__wrap" }, [input]),
        remove,
      ]),
    ]);
    const row = {
      item: LK.h("li", { class: "url-row" }, [field]),
      field,
      input,
      remove,
      errorNode: null,
      error: "",
      touched: false,
    };
    input.addEventListener("paste", (event) => this.handlePaste(row, event));
    input.addEventListener("keydown", (event) =>
      this.handleKeydown(row, event),
    );
    input.addEventListener("input", () => this.handleInput());
    input.addEventListener("change", () => {
      row.touched = true;
      this.validate();
      this.refresh();
    });
    remove.addEventListener("click", () => this.removeRow(row));

    const next = this.rows[index];
    this.list.insertBefore(row.item, next ? next.item : null);
    this.rows.splice(index, 0, row);
    return row;
  }

  /**
   * 移除一格；只剩一格時改為清空內容。焦點移到遞補上來的格子。
   * @param {TweetUrlList["rows"][number]} row 要移除的格子。
   */
  removeRow(row) {
    const index = this.rows.indexOf(row);
    if (this.rows.length === 1) {
      row.input.value = "";
      row.touched = false;
      row.error = "";
    } else {
      this.rows.splice(index, 1);
      row.item.remove();
    }
    this.message = null;
    this.validate();
    this.refresh();
    this.rows[Math.min(index, this.rows.length - 1)].input.focus();
  }

  /**
   * 貼上時：一次貼上多個網址就拆成多格；貼上一個網址且有效就移到下一格。
   * 在既有內容中間貼上一個網址時交給瀏覽器處理（離開或按 Enter 時再檢查）。
   * @param {TweetUrlList["rows"][number]} row 貼上的格子。
   * @param {ClipboardEvent} event 貼上事件。
   */
  handlePaste(row, event) {
    const text = event.clipboardData?.getData("text") ?? "";
    const values = splitPastedUrls(text);
    const { input } = row;
    const replacing =
      input.selectionStart === 0 && input.selectionEnd === input.value.length;
    if (values.length === 0 || (values.length === 1 && !replacing)) {
      return;
    }
    event.preventDefault();
    if (values.length === 1) {
      input.value = values[0];
      this.commit(row);
    } else {
      this.fillRows(row, values, replacing);
    }
  }

  /**
   * 按 Enter 時：有內容就檢查並移到下一格（不送出表單）；空白的格子照常
   * 送出表單。輸入法組字中的 Enter 不處理。
   * @param {TweetUrlList["rows"][number]} row 按下 Enter 的格子。
   * @param {KeyboardEvent} event 按鍵事件。
   */
  handleKeydown(row, event) {
    if (event.key !== "Enter" || event.isComposing || event.keyCode === 229) {
      return;
    }
    if (!row.input.value.trim()) {
      return;
    }
    event.preventDefault();
    this.commit(row);
  }

  /** 輸入時：只讓已經修正的錯誤消失，不在打字途中顯示新的錯誤。 */
  handleInput() {
    if (this.message?.tone !== "status") {
      this.message = null;
    }
    this.validate({ onlyClear: true });
    // 打字途中不新增格子，等貼上、按 Enter 或離開這一格時才新增。
    this.refresh({ grow: false });
  }

  /**
   * 完成一格：網址有效時移到下一個空白的格子，無效時留在原地並選取內容，
   * 方便直接貼上正確的網址。
   * @param {TweetUrlList["rows"][number]} row 完成的格子。
   */
  commit(row) {
    row.touched = true;
    this.message = null;
    this.validate();
    this.refresh();
    if (row.error) {
      this.focusRow(row);
      return;
    }
    this.focusAfter(row);
  }

  /**
   * 把一次貼上的多個網址填進清單：取代目前的格子時第一個放進這一格，其餘
   * 接在後面。重複的推文與超過上限的部分不加入，並在清單下方說明。
   * @param {TweetUrlList["rows"][number]} row 貼上的格子。
   * @param {string[]} values 貼上的網址。
   * @param {boolean} replace 是否取代這一格原本的內容（空白或全選時）；
   *   否則保留原本的內容，全部接在後面。
   */
  fillRows(row, values, replace) {
    const others = replace ? this.rows.filter((item) => item !== row) : this.rows;
    const known = new Set(
      others.map((item) => parseTweetId(item.input.value)).filter(Boolean),
    );
    let filled = others.filter((item) => item.input.value.trim()).length;
    const accepted = [];
    let duplicates = 0;
    let overflow = 0;
    for (const value of values) {
      const id = parseTweetId(value);
      if (id !== null && known.has(id)) {
        duplicates += 1;
      } else if (filled >= this.max) {
        overflow += 1;
      } else {
        if (id !== null) {
          known.add(id);
        }
        accepted.push(value);
        filled += 1;
      }
    }

    const placed = [];
    let queue = accepted;
    if (replace) {
      row.input.value = accepted[0] ?? "";
      if (accepted.length) {
        placed.push(row);
      }
      queue = accepted.slice(1);
    }
    let index = this.rows.indexOf(row);
    for (const value of queue) {
      index += 1;
      placed.push(this.insertRow(index, value));
    }
    for (const item of placed) {
      item.touched = true;
    }
    this.validate();
    const invalid = placed.filter((item) => item.error);

    const parts = [`已加入 ${accepted.length} 則。`];
    if (invalid.length) {
      parts.push(`其中 ${invalid.length} 則無法辨識，請修正或移除。`);
    }
    if (duplicates) {
      parts.push(`略過 ${duplicates} 則重複的推文。`);
    }
    if (overflow) {
      parts.push(`已達 ${this.max} 則上限，另外 ${overflow} 則沒有加入。`);
    }
    this.message = { tone: "status", text: parts.join("") };
    this.refresh();
    if (invalid.length) {
      this.focusRow(invalid[0]);
    } else if (placed.length) {
      this.focusAfter(placed.at(-1));
    } else {
      row.input.focus();
    }
  }

  /**
   * 把焦點移到 `row` 之後第一個空白的格子（沒有時找前面的）；清單已滿時
   * 呼叫 `onFull`。
   * @param {TweetUrlList["rows"][number]} row 目前的格子。
   */
  focusAfter(row) {
    const index = this.rows.indexOf(row);
    const empty = (item) => !item.input.value.trim();
    const next =
      this.rows.slice(index + 1).find(empty) ?? this.rows.find(empty);
    if (next) {
      next.input.focus();
    } else {
      this.onFull();
    }
  }

  /**
   * 把焦點移到指定的格子並選取內容，貼上時會直接取代。
   * @param {TweetUrlList["rows"][number]} row 要移過去的格子。
   */
  focusRow(row) {
    row.input.focus();
    row.input.select();
  }

  /**
   * 依目前的內容更新每一格的錯誤：無法辨識的網址，或與前面的格子是同一則
   * 推文。只檢查使用者已經完成（離開、貼上、按 Enter）的格子。
   * @param {{onlyClear?: boolean}} [options] `onlyClear` 為 true 時只清除
   *   已經修正的錯誤，不新增錯誤（打字途中使用）。
   */
  validate(options = {}) {
    /** @type {Map<string, number>} 推文 ID 第一次出現在第幾格。 */
    const seen = new Map();
    this.rows.forEach((row, index) => {
      const value = row.input.value.trim();
      const id = value ? parseTweetId(value) : null;
      let error = "";
      if (row.touched && value) {
        if (id === null) {
          error = INVALID_URL_MESSAGE;
        } else if (seen.has(id)) {
          error = `與第 ${seen.get(id) + 1} 則是同一則推文，請移除其中一則。`;
        }
      }
      if (id !== null && !seen.has(id)) {
        seen.set(id, index);
      }
      if (!options.onlyClear || !error) {
        row.error = error;
      }
    });
  }

  /**
   * 整理格子並更新畫面：未滿且最後一格有效時，在最後保留一格空白；超過
   * 上限時移除空白的格子。再更新編號、錯誤、計數與說明。
   * @param {{grow?: boolean}} [options] `grow` 為 false 時不在最後新增空白
   *   的格子（打字途中使用）。
   */
  refresh(options = {}) {
    const isEmpty = (row) => !row.input.value.trim();
    while (this.rows.length > this.max) {
      const index = this.rows.findLastIndex(isEmpty);
      if (index < 0) {
        break;
      }
      this.rows.splice(index, 1)[0].item.remove();
    }
    while (
      this.rows.length > 1 &&
      isEmpty(this.rows.at(-1)) &&
      isEmpty(this.rows.at(-2))
    ) {
      // 最後有兩格空白時移除一格；保留焦點所在的那一格。
      const last = this.rows.at(-1);
      const drop =
        document.activeElement === last.input ? this.rows.at(-2) : last;
      this.rows.splice(this.rows.indexOf(drop), 1);
      drop.item.remove();
    }
    // 最後一格有內容且沒有錯誤時，才在後面新增空白的格子。
    const last = this.rows.at(-1);
    const grow = options.grow ?? true;
    if (grow && this.rows.length < this.max && !isEmpty(last) && !last.error) {
      this.insertRow(this.rows.length);
    }

    this.rows.forEach((row, index) => this.renderRow(row, index));

    const filled = this.values().length;
    this.count.textContent = `${filled}／${this.max} 則`;
    this.count.classList.toggle("url-list__count--over", filled > this.max);
    this.renderNote(filled);
  }

  /**
   * 更新一格的編號、提示文字、移除按鈕與錯誤訊息。
   * @param {TweetUrlList["rows"][number]} row 要更新的格子。
   * @param {number} index 格子的位置（從 0 起算）。
   */
  renderRow(row, index) {
    const number = index + 1;
    row.input.setAttribute("aria-label", `第 ${number} 則推文網址`);
    row.input.placeholder =
      index === 0 ? FIRST_URL_PLACEHOLDER : NEXT_URL_PLACEHOLDER;
    row.remove.setAttribute("aria-label", `移除第 ${number} 則推文網址`);
    // 最後一格空白時沒有東西可以移除；中間的空白格子可以移除。
    const removable =
      Boolean(row.input.value.trim()) || index < this.rows.length - 1;
    row.remove.classList.toggle("url-row__remove--hidden", !removable);
    row.remove.tabIndex = removable ? 0 : -1;

    const hasError = Boolean(row.error);
    row.field.classList.toggle("lk-field--error", hasError);
    if (!hasError) {
      row.errorNode?.remove();
      row.errorNode = null;
      row.input.removeAttribute("aria-invalid");
      row.input.removeAttribute("aria-describedby");
      return;
    }
    if (row.errorNode?.dataset.message !== row.error) {
      const node = LK.h(
        "div",
        { id: LK.uid("url-error"), class: "lk-field__error footnote" },
        [LK.icon("alert"), row.error],
      );
      node.dataset.message = row.error;
      if (row.errorNode) {
        row.errorNode.replaceWith(node);
      } else {
        row.field.append(node);
      }
      row.errorNode = node;
    }
    row.input.setAttribute("aria-invalid", "true");
    row.input.setAttribute("aria-describedby", row.errorNode.id);
  }

  /**
   * 更新清單下方的訊息：錯誤、上一次貼上的結果，或預設的說明。
   * @param {number} filled 已填入的格數。
   */
  renderNote(filled) {
    let tone = "help";
    let text =
      `貼上推文網址或 ID 後會自動新增下一格，也可以一次貼上多則；` +
      `最多 ${this.max} 則。`;
    if (this.message) {
      ({ tone, text } = this.message);
    } else if (filled >= this.max) {
      text = `已達 ${this.max} 則上限。`;
    }
    const className =
      tone === "error"
        ? "lk-field__error footnote"
        : "lk-field__help footnote";
    const current = this.note.firstElementChild;
    if (current?.className === className && current.textContent === text) {
      return;
    }
    this.note.replaceChildren(
      LK.h(
        "div",
        { class: className },
        tone === "error" ? [LK.icon("alert"), text] : [text],
      ),
    );
  }
}
