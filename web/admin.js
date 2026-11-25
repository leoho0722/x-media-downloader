"use strict";

/*
 * 管理後台（限 admins 群組）：邀請管理、使用者管理、用量總覽與憑證管理。
 * 網址為 #admin/<功能>，由 app.js 的路由呼叫 showAdmin()。
 * 是否為管理員由 API 依驗證過的 token 判斷，前端只用來決定是否顯示。
 */

/** 管理後台 API 的路徑前綴。 */
const ADMIN_API = "/api/admin";

/** 每次最多邀請的人數，需與後端設定一致。 */
const MAX_INVITES = 10;

/** 後台的功能；`value` 對應網址 `#admin/<value>`。 */
const ADMIN_SECTIONS = [
  {
    value: "invitations",
    label: "邀請管理",
    subtitle:
      "寄出邀請信並追蹤寄送狀態；今天的寄信額度用完時，其餘的邀請會排到隔天自動寄出。",
  },
  {
    value: "users",
    label: "使用者管理",
    subtitle: "停用或啟用帳號，並設定誰是管理員。",
  },
  {
    value: "usage",
    label: "用量總覽",
    subtitle: "今天每位使用者建立的下載工作與寄信額度，台灣時間零點重置。",
  },
  {
    value: "credentials",
    label: "憑證管理",
    subtitle: "更換 X API Bearer Token，或協助使用者重設密碼、登出所有裝置。",
  },
];

/** 各種邀請狀態對應的 Badge。 */
const INVITATION_BADGES = {
  requested: { label: "待核准", tone: "brand", icon: "bell" },
  sent: { label: "已寄出", tone: "success", icon: "check" },
  queued: { label: "排程中", tone: "warning", icon: "clock" },
  exists: { label: "已有帳號", tone: "neutral", icon: "user" },
  failed: { label: "失敗", tone: "danger", icon: "alert" },
  rejected: { label: "已拒絕", tone: "neutral", icon: "close" },
};

/** 邀請清單的篩選條件。 */
const INVITATION_FILTERS = [
  { value: "all", label: "全部" },
  { value: "requested", label: "待核准" },
  { value: "sent", label: "已寄出" },
  { value: "queued", label: "排程中" },
  { value: "exists", label: "已有帳號" },
  { value: "failed", label: "失敗" },
  { value: "rejected", label: "已拒絕" },
];

/** Cognito 帳號狀態的中文說明。 */
const ACCOUNT_STATUS_LABELS = {
  CONFIRMED: "已完成註冊",
  FORCE_CHANGE_PASSWORD: "尚未首次登入",
  RESET_REQUIRED: "需要重設密碼",
  UNCONFIRMED: "尚未驗證",
  EXTERNAL_PROVIDER: "外部登入",
};

/** 後台的元件與狀態。 */
const admin = {
  /** 後台的版面；第一次打開時建立。 */
  view: null,
  /** 桌機的側邊選單。 */
  sidebar: LK.h("nav", { class: "admin-nav", "aria-label": "管理後台選單" }),
  /** 手機的上方選單。 */
  mobileNav: LK.h("div", { class: "admin-mobile-nav" }),
  /** 功能標題與動作。 */
  heading: LK.h("div", { class: "admin-heading" }),
  /** 操作結果提示（Banner）的位置。 */
  banner: LK.h("div", { id: "admin-banner", class: "form-banner" }),
  /** 功能內容。 */
  content: LK.h("div", { id: "admin-content", class: "lk-stack lk-stack--loose" }),
  /** 目前的功能。 */
  section: "invitations",
  /** 載入序號；切換功能後，較早送出的請求結果會被忽略。 */
  loadToken: 0,
  /** 最近的邀請。 */
  invitations: [],
  /** 今天的寄信額度。 */
  emailQuota: null,
  /** 邀請清單的篩選條件。 */
  invitationFilter: "all",
  /** 邀請清單依最後更新時間排序的方向。 */
  invitationSort: "descending",
  /** 所有使用者。 */
  users: [],
  /** 使用者清單的搜尋字串。 */
  userQuery: "",
  /** 用量總覽的資料。 */
  usage: null,
  /** X API Bearer Token 的狀態。 */
  credential: null,
  /** 憑證管理中選取的使用者 ID。 */
  credentialUser: null,
};

/**
 * 顯示管理後台的指定功能。
 * @param {string} section 功能的 `value`；不存在時顯示第一個功能。
 */
function showAdmin(section) {
  const current =
    ADMIN_SECTIONS.find((item) => item.value === section) ?? ADMIN_SECTIONS[0];
  if (admin.view === null) {
    admin.view = LK.h("div", { id: "admin", class: "admin-layout" }, [
      admin.sidebar,
      LK.h("div", { class: "admin-main lk-stack lk-stack--loose" }, [
        admin.mobileNav,
        admin.heading,
        admin.banner,
        admin.content,
      ]),
    ]);
  }
  const back = LK.Button({
    label: "返回下載",
    variant: "plain",
    size: "sm",
    onClick: () => navigate(""),
  });
  back.id = "back-to-download";
  renderAppBar({ title: "管理後台", actions: [back], signedIn: true });
  document.title = `${current.label}｜X 媒體下載器管理後台`;
  shell.main.className = "admin-page";
  shell.main.replaceChildren(admin.view);
  if (admin.section !== current.value) {
    showBanner(admin.banner, null);
  }
  admin.section = current.value;
  renderAdminNav();
  renderAdminHeading();
  loadAdminSection();
}

/** 重建側邊選單與手機的上方選單，標示目前的功能。 */
function renderAdminNav() {
  admin.sidebar.replaceChildren(
    LK.List({
      children: ADMIN_SECTIONS.map((item) =>
        LK.ListRow({
          title: item.label,
          href: `#admin/${item.value}`,
          selected: item.value === admin.section,
        }),
      ),
    }),
  );
  const tabs = LK.Tabs({
    items: ADMIN_SECTIONS.map(({ value, label }) => ({ value, label })),
    value: admin.section,
    ariaLabel: "管理後台選單",
    onChange: (value) => navigate(`#admin/${value}`),
  });
  admin.mobileNav.replaceChildren(tabs);
}

/** 重建功能標題、說明與動作按鈕。 */
function renderAdminHeading() {
  const current = ADMIN_SECTIONS.find((item) => item.value === admin.section);
  const actions = [];
  const refresh = LK.Button({
    label: "重新整理",
    variant: "secondary",
    size: "sm",
    onClick: () => loadAdminSection(),
  });
  refresh.id = "admin-refresh";
  actions.push(refresh);
  if (admin.section === "invitations") {
    const invite = LK.Button({
      label: "新增邀請",
      icon: "plus",
      size: "sm",
      onClick: openInviteDialog,
    });
    invite.id = "open-invite";
    actions.push(invite);
  }
  admin.heading.replaceChildren(
    LK.h("div", { class: "admin-heading__text" }, [
      LK.h("h2", { class: "section-title title-2", text: current.label }),
      LK.h("p", { class: "section-sub callout", text: current.subtitle }),
    ]),
    LK.h("div", { class: "admin-heading__actions" }, actions),
  );
}

/** 各功能的資料載入與畫面。 */
const ADMIN_LOADERS = {
  invitations: async () => {
    const data = await callApi("GET", `${ADMIN_API}/invitations`);
    admin.invitations = Array.isArray(data.invitations) ? data.invitations : [];
    admin.emailQuota = data.email_quota ?? null;
    return renderInvitationsSection;
  },
  users: async () => {
    const data = await callApi("GET", `${ADMIN_API}/users`);
    admin.users = Array.isArray(data.users) ? data.users : [];
    return renderUsersSection;
  },
  usage: async () => {
    admin.usage = await callApi("GET", `${ADMIN_API}/usage`);
    return renderUsageSection;
  },
  credentials: async () => {
    const [credential, users] = await Promise.all([
      callApi("GET", `${ADMIN_API}/credentials/x-api`),
      callApi("GET", `${ADMIN_API}/users`),
    ]);
    admin.credential = credential;
    admin.users = Array.isArray(users.users) ? users.users : [];
    return renderCredentialsSection;
  },
};

/** 載入目前功能的資料並重建內容。 */
async function loadAdminSection() {
  const token = ++admin.loadToken;
  admin.content.replaceChildren(
    LK.h("div", { class: "page-loading" }, [
      LK.Spinner({ ariaLabel: "正在載入" }),
      LK.h("p", { class: "callout", text: "正在載入…" }),
    ]),
  );
  try {
    const render = await ADMIN_LOADERS[admin.section]();
    if (token === admin.loadToken) {
      render();
    }
  } catch (error) {
    if (token === admin.loadToken) {
      showAdminLoadError(error);
    }
  }
  applyTheme();
}

/**
 * 顯示載入失敗；登入失效時回到登入畫面。
 * @param {unknown} error 發生的錯誤。
 */
function showAdminLoadError(error) {
  if (error instanceof AuthError && error.expired) {
    showSignedOut(error.message);
    return;
  }
  const retry = LK.Button({
    label: "重試",
    variant: "secondary",
    size: "sm",
    onClick: () => loadAdminSection(),
  });
  admin.content.replaceChildren(
    LK.Banner({
      tone: "danger",
      icon: "alert",
      title: "無法載入",
      message: describeError(error),
      actions: [retry],
    }),
  );
}

/**
 * 處理操作失敗：登入失效時回到登入畫面，否則顯示在後台的 Banner。
 * @param {unknown} error 發生的錯誤。
 */
function showAdminActionError(error) {
  if (error instanceof AuthError && error.expired) {
    showSignedOut(error.message);
    return;
  }
  const tone =
    error instanceof ApiError && error.status === 429 ? "warning" : "danger";
  showBanner(admin.banner, { tone, message: describeError(error) }, true);
}

/**
 * 顯示操作結果，並播報給螢幕閱讀器。
 * @param {{tone: string, message: string}} banner 提示內容。
 */
function announceAdminResult(banner) {
  showBanner(admin.banner, banner, true);
  shell.announcer.textContent = banner.message;
}

/**
 * 建立一張統計卡。
 * @param {object} options 卡片內容。
 * @param {string} options.id 卡片的 id。
 * @param {string} options.label 名稱。
 * @param {string} options.value 數值。
 * @param {string} [options.note] 補充說明。
 * @param {number} [options.progress] 0–100 的使用比例；有值時顯示進度條。
 * @returns {HTMLElement}
 */
function statCard({ id, label, value, note, progress }) {
  const children = [
    LK.h("p", { class: "stat-label footnote", text: label }),
    LK.h("p", { class: "stat-value title-1 tabular", text: value }),
  ];
  if (progress !== undefined) {
    children.push(LK.Progress({ value: progress, ariaLabel: label }));
  }
  if (note) {
    children.push(LK.h("p", { class: "stat-note footnote", text: note }));
  }
  const card = LK.Card({ class: "stat-card lk-stack", children });
  card.id = id;
  return card;
}

/**
 * 建立寄信額度的統計卡。
 * @param {any} quota API 回傳的寄信額度。
 * @returns {HTMLElement}
 */
function emailQuotaCard(quota) {
  if (!quota || !Number.isFinite(quota.limit)) {
    return statCard({ id: "stat-email-quota", label: "今日寄信額度", value: "—" });
  }
  return statCard({
    id: "stat-email-quota",
    label: "今日寄信額度",
    value: `${quota.used} / ${quota.limit}`,
    progress: quota.limit ? (quota.used / quota.limit) * 100 : 0,
    note:
      quota.remaining > 0
        ? `還可以寄出 ${quota.remaining} 封，${formatTime(quota.resets_at)} 重置`
        : `已用完，${formatTime(quota.resets_at)} 重置`,
  });
}

// ── 邀請管理 ────────────────────────────────────────────────

/**
 * 產生邀請狀態的說明文字。
 * @param {any} invitation API 回傳的邀請。
 * @returns {string}
 */
function invitationDetail(invitation) {
  switch (invitation.status) {
    case "requested":
      return `${formatTime(invitation.created_at)} 在網頁申請`;
    case "rejected":
      return "30 天內再申請不會列出";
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

/** 重建邀請管理的內容。 */
function renderInvitationsSection() {
  const list = admin.invitations;
  const count = (status) => list.filter((item) => item.status === status).length;
  const nextSend = list
    .filter((item) => item.status === "queued")
    .map((item) => item.send_after)
    .filter(Boolean)
    .sort()[0];
  const stats = LK.h("div", { class: "stat-grid" }, [
    emailQuotaCard(admin.emailQuota),
    statCard({
      id: "stat-requested",
      label: "待核准",
      value: String(count("requested")),
      note: count("requested") ? "可在下方核准或拒絕" : "沒有等待核准的申請",
    }),
    statCard({
      id: "stat-sent",
      label: "已寄出",
      value: String(count("sent")),
      note: "最近 30 天",
    }),
    statCard({
      id: "stat-queued",
      label: "排程中",
      value: String(count("queued")),
      note: nextSend ? `最早 ${formatTime(nextSend)} 寄出` : "沒有等待寄出的邀請",
    }),
    statCard({
      id: "stat-failed",
      label: "失敗",
      value: String(count("failed")),
      note: count("failed") ? "可在下方重新寄送" : "沒有寄送失敗的邀請",
    }),
  ]);

  if (!list.length) {
    const invite = LK.Button({ label: "新增邀請", onClick: openInviteDialog });
    admin.content.replaceChildren(
      stats,
      LK.Card({
        children: [
          LK.EmptyState({
            icon: "inbox",
            title: "還沒有邀請",
            body: "寄出的邀請與使用者在登入畫面送出的申請會列在這裡；紀錄保留 30 天。",
            actions: [invite],
          }),
        ],
      }),
    );
    return;
  }

  // 篩選條件放在 <search> 地標中，螢幕閱讀器可以直接跳到這裡。
  const filters = LK.h("search", {}, [
    LK.h(
      "div",
      { class: "filter-row", role: "group", "aria-label": "依狀態篩選" },
      INVITATION_FILTERS.map((filter) =>
        LK.Chip({
          label: filter.label,
          selected: admin.invitationFilter === filter.value,
          onChange: () => {
            admin.invitationFilter = filter.value;
            renderInvitationsSection();
            applyTheme();
          },
        }),
      ),
    ),
  ]);
  const shown = list
    .filter(
      (item) =>
        admin.invitationFilter === "all" ||
        item.status === admin.invitationFilter,
    )
    .sort((a, b) => {
      const order = a.updated_at.localeCompare(b.updated_at);
      return admin.invitationSort === "ascending" ? order : -order;
    });
  const table = shown.length
    ? LK.Table({
        caption: `共 ${shown.length} 筆邀請`,
        columns: [
          { key: "email", label: "電子郵件" },
          { key: "status", label: "狀態" },
          { key: "detail", label: "說明" },
          { key: "invitedBy", label: "處理者" },
          {
            key: "updated",
            label: "最後更新",
            sortable: true,
            sort: admin.invitationSort,
            onSort: () => {
              admin.invitationSort =
                admin.invitationSort === "descending" ? "ascending" : "descending";
              renderInvitationsSection();
              applyTheme();
            },
          },
          { key: "actions", label: "操作" },
        ],
        rows: shown.map((item) => ({
          email: item.email,
          status: LK.Badge(INVITATION_BADGES[item.status] ?? INVITATION_BADGES.failed),
          detail: invitationDetail(item),
          // 使用者自己申請、還沒處理時沒有處理者。
          invitedBy: item.invited_by || "—",
          updated: formatTime(item.updated_at),
          actions: invitationActions(item),
        })),
      })
    : LK.h("p", { class: "section-sub callout", text: "沒有符合條件的邀請。" });
  table.id = "invitations-table";
  if (shown.length) {
    scrollableTable(table);
  }
  admin.content.replaceChildren(stats, filters, table);
}

/**
 * 建立一筆邀請的操作按鈕。
 *
 * 待核准的申請可以核准（寄出邀請）或拒絕；已寄出的可重寄（例如臨時密碼
 * 過期），失敗的可再試一次。
 * @param {any} item API 回傳的邀請。
 * @returns {HTMLElement | string}
 */
function invitationActions(item) {
  if (item.status === "requested") {
    return LK.h("div", { class: "row-actions" }, [
      LK.Button({
        label: "核准",
        variant: "secondary",
        size: "sm",
        ariaLabel: `核准 ${item.email} 的申請並寄出邀請`,
        onClick: () => approveRequest(item.email),
      }),
      LK.Button({
        label: "拒絕",
        variant: "plain",
        size: "sm",
        ariaLabel: `拒絕 ${item.email} 的申請`,
        onClick: () => rejectRequest(item.email),
      }),
    ]);
  }
  if (item.status === "sent" || item.status === "failed") {
    return LK.Button({
      label: "重新寄送",
      variant: "plain",
      size: "sm",
      ariaLabel: `重新寄送邀請給 ${item.email}`,
      onClick: () => resendInvitation(item.email),
    });
  }
  return "";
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
 * 驗證邀請的電子郵件，有錯誤時在欄位上顯示。
 * @param {FieldSlot} field 電子郵件欄位。
 * @returns {null | string[]} 去除重複後的電子郵件（小寫）。
 */
function validateInvites(field) {
  const emails = [
    ...new Set(parseLines(field.value).map((email) => email.toLowerCase())),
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
  field.setError(error);
  if (error) {
    field.input.focus();
    return null;
  }
  return emails;
}

/** 開啟「新增邀請」對話框。 */
function openInviteDialog() {
  const field = new FieldSlot(
    {
      id: "invite-emails",
      label: "電子郵件",
      multiline: true,
      placeholder: "例：friend@example.com",
      help: `每行一個電子郵件，一次最多 ${MAX_INVITES} 位。`,
    },
    {
      // 其他人的電子郵件：不自動填入自己的資料，也不自動更正或大寫。
      name: "emails",
      autocomplete: "off",
      autocapitalize: "none",
      autocorrect: "off",
      spellcheck: "false",
      required: true,
      autofocus: true,
    },
  );
  const submit = LK.Button({ label: "寄出邀請", type: "submit" });
  submit.id = "invite-submit";
  const cancel = LK.Button({
    label: "取消",
    variant: "secondary",
    onClick: () => dialog.close(),
  });
  const { dialog, form, banner } = formDialog({
    id: "invite-form",
    title: "新增邀請",
    body: "邀請信會附上臨時密碼與登入網址。今天的寄信額度用完時，其餘的邀請會排到隔天自動寄出。",
    fields: [field.element],
    actions: [cancel, submit],
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isButtonBusy(submit)) {
      return;
    }
    showBanner(banner, null);
    const emails = validateInvites(field);
    if (emails === null) {
      return;
    }
    setButtonBusy(submit, true, "寄出邀請");
    try {
      const data = await callApi("POST", `${ADMIN_API}/invitations`, { emails });
      dialog.close();
      announceAdminResult(inviteSummary(data.invitations ?? []));
      await loadAdminSection();
    } catch (error) {
      if (error instanceof ApiError && error.status === 400) {
        field.setError(sentence(error.message));
        field.input.focus();
      } else if (error instanceof AuthError && error.expired) {
        dialog.close();
        showSignedOut(error.message);
      } else {
        showBanner(banner, { tone: "danger", message: describeError(error) });
      }
    } finally {
      setButtonBusy(submit, false, "寄出邀請");
    }
  });
}

/**
 * 重新寄送一封邀請。
 * @param {string} email 電子郵件。
 */
async function resendInvitation(email) {
  try {
    const data = await callApi("POST", `${ADMIN_API}/invitations`, {
      emails: [email],
    });
    announceAdminResult(inviteSummary(data.invitations ?? []));
    await loadAdminSection();
  } catch (error) {
    showAdminActionError(error);
  }
}

/**
 * 核准使用者的申請：寄出邀請（今天的寄信額度用完時排到隔天）。
 * @param {string} email 電子郵件。
 */
async function approveRequest(email) {
  await resendInvitation(email);
}

/**
 * 確認後拒絕使用者的申請。
 * @param {string} email 電子郵件。
 */
async function rejectRequest(email) {
  const confirmed = await confirmDialog({
    title: "拒絕這個申請？",
    body: `不會寄信通知 ${email}；30 天內同一個電子郵件再申請不會列出，但你仍然可以直接邀請。`,
    confirmLabel: "拒絕",
    destructive: true,
  });
  if (!confirmed) {
    return;
  }
  try {
    await callApi("POST", `${ADMIN_API}/invitations/reject`, {
      emails: [email],
    });
    announceAdminResult({ tone: "success", message: `已拒絕 ${email} 的申請。` });
    await loadAdminSection();
  } catch (error) {
    showAdminActionError(error);
  }
}

// ── 使用者管理 ──────────────────────────────────────────────

/**
 * 回傳使用者是否為目前登入的管理員本人。
 * @param {any} user API 回傳的使用者。
 * @returns {boolean}
 */
function isSelf(user) {
  return user.sub === auth.sub;
}

/** 重建使用者管理的內容。 */
function renderUsersSection() {
  const users = admin.users;
  const stats = LK.h("div", { class: "stat-grid" }, [
    statCard({ id: "stat-users", label: "使用者", value: String(users.length) }),
    statCard({
      id: "stat-admins",
      label: "管理員",
      value: String(users.filter((user) => user.is_admin).length),
    }),
    statCard({
      id: "stat-pending",
      label: "尚未首次登入",
      value: String(
        users.filter((user) => user.status === "FORCE_CHANGE_PASSWORD").length,
      ),
      note: "可到「邀請管理」重新寄送邀請",
    }),
    statCard({
      id: "stat-disabled",
      label: "已停用",
      value: String(users.filter((user) => !user.enabled).length),
    }),
  ]);
  const field = LK.TextField({
    id: "user-search",
    label: "搜尋",
    type: "search",
    placeholder: "輸入電子郵件",
    value: admin.userQuery,
  });
  const input = field.querySelector(".lk-input");
  setInputAttributes(input, {
    name: "q",
    autocomplete: "off",
    autocapitalize: "none",
    autocorrect: "off",
    spellcheck: "false",
  });
  // 搜尋欄放在 <search> 地標中，螢幕閱讀器可以直接跳到這裡。
  const search = LK.h("search", { class: "user-search" }, [field]);
  const tableSlot = LK.h("div");
  input.addEventListener("input", (event) => {
    admin.userQuery = event.target.value;
    renderUsersTable(tableSlot);
    applyTheme();
  });
  renderUsersTable(tableSlot);
  admin.content.replaceChildren(stats, search, tableSlot);
}

/**
 * 依搜尋字串重建使用者表格。
 * @param {HTMLElement} slot 表格的位置。
 */
function renderUsersTable(slot) {
  const query = admin.userQuery.trim().toLowerCase();
  const users = admin.users.filter((user) =>
    user.email.toLowerCase().includes(query),
  );
  if (!users.length) {
    slot.replaceChildren(
      LK.h("p", { class: "section-sub callout", text: "沒有符合條件的使用者。" }),
    );
    return;
  }
  const table = LK.Table({
    caption: `共 ${users.length} 位使用者`,
    columns: [
      { key: "email", label: "電子郵件" },
      { key: "enabled", label: "狀態" },
      { key: "account", label: "帳號" },
      { key: "role", label: "角色" },
      { key: "created", label: "建立時間" },
      { key: "actions", label: "操作" },
    ],
    rows: users.map((user) => ({
      email: isSelf(user) ? `${user.email}（你）` : user.email,
      enabled: user.enabled
        ? LK.Badge({ label: "已啟用", tone: "success", icon: "check" })
        : LK.Badge({ label: "已停用", tone: "danger", icon: "alert" }),
      account: ACCOUNT_STATUS_LABELS[user.status] ?? user.status,
      role: user.is_admin
        ? LK.Badge({ label: "管理員", tone: "brand", icon: "user" })
        : "使用者",
      created: formatTime(user.created_at),
      actions: LK.h("span", { class: "table-actions" }, userActions(user)),
    })),
  });
  table.id = "users-table";
  slot.replaceChildren(scrollableTable(table));
}

/**
 * 產生使用者的操作按鈕；不能停用自己或取消自己的管理員身分。
 * @param {any} user API 回傳的使用者。
 * @returns {HTMLElement[]}
 */
function userActions(user) {
  const self = isSelf(user);
  const button = (label, action, disabled = false) =>
    LK.Button({
      label,
      variant: "plain",
      size: "sm",
      disabled,
      ariaLabel: `${label}：${user.email}`,
      onClick: () => runUserAction(user, action),
    });
  return [
    user.enabled
      ? button("停用", "disable", self)
      : button("啟用", "enable"),
    user.is_admin
      ? button("取消管理員", "revoke_admin", self)
      : button("設為管理員", "grant_admin"),
  ];
}

/** 需要確認的使用者操作與對話框內容。 */
const USER_ACTION_CONFIRMS = {
  disable: (email) => ({
    title: `停用 ${email}？`,
    body: "停用後無法登入，已登入的裝置最長 1 小時內失效；之後可以再啟用。",
    confirmLabel: "停用",
    destructive: true,
  }),
  grant_admin: (email) => ({
    title: `把 ${email} 設為管理員？`,
    body: "管理員可以邀請使用者、停用帳號、更換 X API Bearer Token。對方重新登入後生效。",
    confirmLabel: "設為管理員",
  }),
  revoke_admin: (email) => ({
    title: `取消 ${email} 的管理員身分？`,
    body: "對方將無法使用管理後台；已登入的裝置最長 1 小時內失效。",
    confirmLabel: "取消管理員",
    destructive: true,
  }),
  reset_password: (email) => ({
    title: `寄送重設密碼驗證碼給 ${email}？`,
    body: "對方會收到驗證碼，需在登入頁選「忘記密碼」輸入驗證碼並設定新密碼；原本的密碼會失效。這會用掉一封今天的寄信額度。",
    confirmLabel: "寄送驗證碼",
  }),
  sign_out: (email) => ({
    title: `讓 ${email} 在所有裝置登出？`,
    body: "會撤銷這位使用者的所有登入，最長 1 小時內在所有裝置失效；之後需要重新登入。",
    confirmLabel: "登出所有裝置",
    destructive: true,
  }),
};

/**
 * 確認後對使用者執行操作，並重新載入目前的功能。
 * @param {any} user API 回傳的使用者。
 * @param {string} action 操作名稱。
 */
async function runUserAction(user, action) {
  const confirm = USER_ACTION_CONFIRMS[action];
  if (confirm && !(await confirmDialog(confirm(user.email)))) {
    return;
  }
  try {
    const data = await callApi(
      "POST",
      `${ADMIN_API}/users/${encodeURIComponent(user.id)}/actions`,
      { action },
    );
    announceAdminResult({ tone: "success", message: sentence(data.message) });
    await loadAdminSection();
  } catch (error) {
    showAdminActionError(error);
  }
}

// ── 用量總覽 ──────────────────────────────────────────────

/** 重建用量總覽的內容。 */
function renderUsageSection() {
  const usage = admin.usage;
  const rows = Array.isArray(usage.users) ? usage.users : [];
  const stats = LK.h("div", { class: "stat-grid" }, [
    statCard({
      id: "stat-jobs",
      label: "今日下載工作",
      value: String(usage.total_jobs),
      note: `每人每日上限 ${usage.daily_job_limit} 個`,
    }),
    statCard({
      id: "stat-active",
      label: "今日活躍使用者",
      value: `${usage.active_users} / ${rows.length}`,
      note: `${formatTime(usage.resets_at)} 重置`,
    }),
    emailQuotaCard(usage.email_quota),
  ]);
  const table = LK.Table({
    caption: `${usage.date} 的用量`,
    columns: [
      { key: "email", label: "使用者" },
      { key: "used", label: "今日下載工作", numeric: true },
      { key: "remaining", label: "剩餘", numeric: true },
      { key: "ratio", label: "使用比例" },
    ],
    rows: rows.map((row) => ({
      email: row.email,
      used: `${row.used} / ${usage.daily_job_limit}`,
      remaining: row.remaining,
      ratio: LK.Progress({
        value: usage.daily_job_limit
          ? (row.used / usage.daily_job_limit) * 100
          : 0,
        ariaLabel: `${row.email} 的使用比例`,
      }),
    })),
  });
  table.id = "usage-table";
  admin.content.replaceChildren(stats, scrollableTable(table));
}

// ── 憑證管理 ──────────────────────────────────────────────

/** 重建憑證管理的內容。 */
function renderCredentialsSection() {
  admin.content.replaceChildren(tokenCard(), loginCredentialCard());
}

/**
 * 建立 X API Bearer Token 的卡片。
 * @returns {HTMLElement}
 */
function tokenCard() {
  const credential = admin.credential ?? {};
  const change = LK.Button({
    label: credential.configured ? "更換 token" : "設定 token",
    variant: "secondary",
    onClick: openTokenDialog,
  });
  change.id = "change-token";
  const version = credential.version ? `（第 ${credential.version} 版）` : "";
  const card = LK.Card({
    class: "lk-stack",
    children: [
      ...sectionHeading(
        "X API Bearer Token",
        "Worker 呼叫 X API 時使用的 Prod App 的 App-only Bearer Token，加密存放在 SSM Parameter Store；這裡只顯示末 4 碼。",
      ),
      LK.List({
        children: [
          LK.ListRow({
            title: "狀態",
            trailing: credential.configured
              ? LK.Badge({ label: "已設定", tone: "success", icon: "check" })
              : LK.Badge({ label: "未設定", tone: "danger", icon: "alert" }),
          }),
          LK.ListRow({
            title: "目前的 token",
            value: credential.last4 ? `••••${credential.last4}` : "—",
            class: "tabular",
          }),
          LK.ListRow({
            title: "最後更新",
            value: credential.updated_at
              ? `${formatTime(credential.updated_at)}${version}`
              : "—",
            class: "tabular",
          }),
        ],
      }),
      LK.h("div", { class: "lk-card__foot" }, [
        LK.h("span", { class: "lk-spacer" }),
        change,
      ]),
    ],
  });
  card.id = "token-card";
  return card;
}

/** 開啟更換 Bearer Token 的對話框。 */
function openTokenDialog() {
  const field = new FieldSlot(
    {
      id: "x-api-token",
      label: "新的 Bearer Token",
      type: "password",
      help: "貼上 X Developer Console 中 Prod App 的 Bearer Token；儲存後，新的下載工作會立即使用新的 token。",
    },
    {
      // 這是 X API 的憑證，不是登入密碼：不讓瀏覽器自動填入或提議儲存。
      name: "token",
      autocomplete: "off",
      enterkeyhint: "done",
      required: true,
      autofocus: true,
    },
  );
  const submit = LK.Button({ label: "儲存", type: "submit" });
  submit.id = "token-submit";
  const cancel = LK.Button({
    label: "取消",
    variant: "secondary",
    onClick: () => dialog.close(),
  });
  const { dialog, form, banner } = formDialog({
    id: "token-form",
    title: "更換 X API Bearer Token",
    fields: [field.element],
    actions: [cancel, submit],
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (isButtonBusy(submit)) {
      return;
    }
    showBanner(banner, null);
    const token = field.value.trim();
    field.setError(token ? "" : "還沒有輸入 token。");
    if (!token) {
      field.input.focus();
      return;
    }
    setButtonBusy(submit, true, "儲存");
    try {
      const status = await callApi("PUT", `${ADMIN_API}/credentials/x-api`, {
        token,
      });
      dialog.close();
      announceAdminResult({
        tone: "success",
        message: `已更換 X API Bearer Token（第 ${status.version} 版，末 4 碼 ${status.last4}）。`,
      });
      await loadAdminSection();
    } catch (error) {
      if (error instanceof ApiError && error.status === 400) {
        field.setError(sentence(error.message));
        field.input.focus();
      } else if (error instanceof AuthError && error.expired) {
        dialog.close();
        showSignedOut(error.message);
      } else {
        showBanner(banner, { tone: "danger", message: describeError(error) });
      }
    } finally {
      setButtonBusy(submit, false, "儲存");
    }
  });
}

/**
 * 建立使用者登入憑證的卡片：重設密碼、登出所有裝置。
 * @returns {HTMLElement}
 */
function loginCredentialCard() {
  const reset = LK.Button({
    label: "寄送重設密碼驗證碼",
    variant: "secondary",
    onClick: () => runCredentialAction("reset_password"),
  });
  reset.id = "reset-password";
  const signOut = LK.Button({
    label: "登出所有裝置",
    variant: "destructive",
    onClick: () => runCredentialAction("sign_out"),
  });
  signOut.id = "sign-out-user";
  const setSelected = (userId) => {
    admin.credentialUser = userId;
    reset.disabled = !userId;
    signOut.disabled = !userId;
  };
  const picker = LK.Combobox({
    label: "使用者",
    placeholder: "輸入電子郵件搜尋",
    help: "Passkey 只能由使用者本人登入後移除。",
    emptyText: "找不到這位使用者",
    options: admin.users.map((user) => ({ label: user.email, value: user.id })),
    onChange: setSelected,
  });
  picker.id = "credential-user";
  const pickerInput = picker.querySelector("input");
  setInputAttributes(pickerInput, {
    autocapitalize: "none",
    autocorrect: "off",
    spellcheck: "false",
  });
  // 改動輸入內容後需要重新選擇，避免對錯誤的人操作。
  pickerInput.addEventListener("input", () => setSelected(null));
  setSelected(null);
  const card = LK.Card({
    class: "lk-stack",
    children: [
      ...sectionHeading(
        "使用者登入憑證",
        "協助忘記密碼或遺失裝置的使用者：寄送重設密碼的驗證碼，或讓對方在所有裝置登出。",
      ),
      picker,
      LK.h("div", { class: "lk-card__foot" }, [
        LK.h("span", { class: "lk-spacer" }),
        signOut,
        reset,
      ]),
    ],
  });
  card.id = "login-credential-card";
  return card;
}

/**
 * 對憑證管理中選取的使用者執行操作。
 * @param {string} action 操作名稱。
 */
async function runCredentialAction(action) {
  const user = admin.users.find((item) => item.id === admin.credentialUser);
  if (user) {
    await runUserAction(user, action);
  }
}
