"use strict";

/*
 * Cognito 登入：以 Authorization Code + PKCE 導向 Cognito managed login，
 * 登入後把 token 存在 localStorage，ID token 過期前以 refresh token 換新。
 * refresh token 最長 30 天有效，到期後需要重新登入。
 *
 * API 以 ID token 驗證身分；access token 只在查詢使用者是否已有 Passkey 時
 * 交給本站 API（Cognito 的 ListWebAuthnCredentials 只接受 access token）。
 */

/** 登入設定檔的路徑，由 scripts/deploy.sh 依 stack 輸出產生。 */
const AUTH_CONFIG_PATH = "config.json";

/** 在 localStorage 保存登入 token 時使用的鍵。 */
const SESSION_STORAGE_KEY = "xmd.session";

/** 登入流程進行中，在 sessionStorage 保存 state 與 PKCE verifier 的鍵。 */
const PKCE_STORAGE_KEY = "xmd.pkce";

/** 向 Cognito 要求的 OAuth scope；最後一個讓使用者能在登入頁新增 Passkey。 */
const OAUTH_SCOPES = "openid email aws.cognito.signin.user.admin";

/** 設定檔中版本號的格式（例如 `0.2.0`）；不符合時不顯示。 */
const VERSION_PATTERN = /^\d+\.\d+\.\d+(?:[-+.][0-9A-Za-z.-]+)?$/;

/** Cognito 登入頁使用的語言。 */
const LOGIN_LANGUAGE = "zh-TW";

/** 管理員所屬的 Cognito 群組；需與 SAM template 的 AdminGroup 一致。 */
const ADMIN_GROUP = "admins";

/** ID token 剩餘有效時間少於這個毫秒數時先換新，避免送出途中過期。 */
const TOKEN_REFRESH_MARGIN_MS = 60 * 1000;

/**
 * 每個網路請求最多等待的毫秒數；連線卡住時放棄，讓畫面顯示錯誤而不是一直
 * 停在載入中。略長於 API Gateway 的 29 秒上限，伺服器端逾時仍會回應 504。
 * common.js 呼叫 API 時也使用這個值。
 */
const REQUEST_TIMEOUT_MS = 35 * 1000;

/**
 * 回傳網路請求逾時要顯示的訊息；其他錯誤回傳 `fallback`。
 * @param {unknown} error `fetch` 拋出的錯誤。
 * @param {string} fallback 不是逾時的時候使用的訊息。
 * @returns {string}
 */
function networkErrorMessage(error, fallback) {
  return error instanceof DOMException && error.name === "TimeoutError"
    ? "伺服器太久沒有回應，請稍後再試。"
    : fallback;
}

/** 登入相關錯誤；訊息可直接顯示給使用者。 */
class AuthError extends Error {
  /**
   * @param {string} message 顯示給使用者的訊息。
   * @param {{expired?: boolean, cause?: unknown}} [options] 其他資訊；
   *   `cause` 為造成這個錯誤的原始錯誤。
   */
  constructor(message, options = {}) {
    super(message, { cause: options.cause });
    /** 登入是否已經失效，需要重新登入。 */
    this.expired = Boolean(options.expired);
  }
}

/**
 * 讀寫瀏覽器儲存空間；瀏覽器封鎖儲存空間時不影響頁面運作。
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
 * 把位元組編碼成 base64url（不含補齊的 `=`）。
 * @param {Uint8Array} bytes 要編碼的位元組。
 * @returns {string}
 */
function base64Url(bytes) {
  let binary = "";
  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

/**
 * 產生密碼學安全的隨機字串。
 * @param {number} byteLength 隨機位元組數。
 * @returns {string}
 */
function randomString(byteLength) {
  return base64Url(crypto.getRandomValues(new Uint8Array(byteLength)));
}

/**
 * 依 PKCE 規範（S256）由 verifier 算出 challenge。
 * @param {string} verifier PKCE code verifier。
 * @returns {Promise<string>}
 */
async function pkceChallenge(verifier) {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(verifier),
  );
  return base64Url(new Uint8Array(digest));
}

/**
 * 解析 JWT 的 payload；只用來讀取顯示用的資訊與到期時間，不做驗證
 * （驗證由 API Gateway 的 Cognito authorizer 負責）。
 * @param {string} token JWT。
 * @returns {any}
 */
function decodeJwtPayload(token) {
  const part = (token.split(".")[1] ?? "")
    .replace(/-/g, "+")
    .replace(/_/g, "/");
  const padded = part + "=".repeat((4 - (part.length % 4)) % 4);
  const bytes = Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
}

/**
 * 解析 JWT 的 payload；格式不正確時回傳 `null`。
 * @param {string} token JWT。
 * @returns {any}
 */
function safeJwtPayload(token) {
  try {
    return decodeJwtPayload(token);
  } catch {
    return null;
  }
}

/**
 * 保存在 localStorage 的登入 token。
 * @typedef {object} Session
 * @property {string} idToken 呼叫本站 API 時使用的 ID token。
 * @property {string | undefined} accessToken 查詢 Passkey 時使用的 access
 *   token；舊版保存的 session 沒有。
 * @property {string} refreshToken 換新 token 時使用的 refresh token。
 * @property {number} expiresAt ID token 與 access token 較早的到期時間（毫秒）。
 */

/** Cognito 登入狀態與 token 管理。 */
class CognitoAuth {
  /**
   * @param {{authDomain: string, clientId: string, version?: string}} config
   *   登入設定與網站版本。
   * @param {string} redirectUri 登入、登出後導回的網址，需與 app client
   *   設定的 callback URL 完全一致。
   */
  constructor(config, redirectUri) {
    /** Cognito managed login 的網址（不含結尾的 `/`）。 */
    this.domain = config.authDomain.replace(/\/+$/, "");
    /** 部署時寫入設定檔的網站版本；沒有或格式不正確時為空字串。 */
    this.version =
      typeof config.version === "string" && VERSION_PATTERN.test(config.version)
        ? config.version
        : "";
    /** Cognito app client ID。 */
    this.clientId = config.clientId;
    /** 登入、登出後導回的網址。 */
    this.redirectUri = redirectUri;
    /**
     * 目前的登入 token；未登入時為 `null`。
     * @type {null | Session}
     */
    this.session = this.loadSession();
    /**
     * 進行中的換新請求；同時有多個請求需要換新時共用同一個。
     * @type {null | Promise<void>}
     */
    this.refreshing = null;
  }

  /**
   * 載入登入設定並建立實例。
   * @param {string} redirectUri 登入、登出後導回的網址。
   * @returns {Promise<CognitoAuth>}
   */
  static async load(redirectUri) {
    let config = null;
    try {
      const response = await fetch(AUTH_CONFIG_PATH, {
        cache: "no-store",
        signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      });
      config = response.ok ? await response.json() : null;
    } catch {
      config = null;
    }
    if (
      typeof config?.authDomain !== "string" ||
      !config.authDomain.startsWith("https://") ||
      typeof config?.clientId !== "string" ||
      !config.clientId
    ) {
      throw new AuthError("無法載入登入設定，請聯絡部署這個服務的人。");
    }
    return new CognitoAuth(config, redirectUri);
  }

  /** 是否已登入。 */
  get signedIn() {
    return this.session !== null;
  }

  /** 登入使用者的電子郵件；未登入或無法解析時為空字串。 */
  get email() {
    if (!this.session) {
      return "";
    }
    try {
      return String(decodeJwtPayload(this.session.idToken).email ?? "");
    } catch {
      return "";
    }
  }

  /** 登入使用者的 ID（ID token 的 `sub`）；未登入或無法解析時為空字串。 */
  get sub() {
    if (!this.session) {
      return "";
    }
    try {
      return String(decodeJwtPayload(this.session.idToken).sub ?? "");
    } catch {
      return "";
    }
  }

  /**
   * 登入使用者是否為管理員；只用來決定是否顯示管理功能，
   * 權限由 API 依驗證過的 token 判斷。
   */
  get isAdmin() {
    if (!this.session) {
      return false;
    }
    try {
      const groups = decodeJwtPayload(this.session.idToken)["cognito:groups"];
      return Array.isArray(groups) && groups.includes(ADMIN_GROUP);
    } catch {
      return false;
    }
  }

  /** 新增 Passkey 的 Cognito 頁面網址；新增完成後導回本站。 */
  get passkeyUrl() {
    const params = new URLSearchParams({
      client_id: this.clientId,
      redirect_uri: this.redirectUri,
    });
    return `${this.domain}/passkeys/add?${params}`;
  }

  /** 導向 Cognito 登入頁。 */
  async signIn() {
    const state = randomString(32);
    const verifier = randomString(48);
    safeStorage(
      () =>
        sessionStorage.setItem(
          PKCE_STORAGE_KEY,
          JSON.stringify({ state, verifier }),
        ),
      undefined,
    );
    const params = new URLSearchParams({
      response_type: "code",
      client_id: this.clientId,
      redirect_uri: this.redirectUri,
      scope: OAUTH_SCOPES,
      state,
      code_challenge: await pkceChallenge(verifier),
      code_challenge_method: "S256",
      lang: LOGIN_LANGUAGE,
    });
    window.location.assign(`${this.domain}/oauth2/authorize?${params}`);
  }

  /**
   * 處理 Cognito 登入頁導回的網址：以授權碼換取 token。
   * @returns {Promise<boolean>} 網址是否為登入結果。
   */
  async handleRedirect() {
    const url = new URL(window.location.href);
    const code = url.searchParams.get("code");
    const error = url.searchParams.get("error");
    if (!code && !error) {
      return false;
    }
    // 清掉網址上的授權碼，避免重新整理或分享網址時外流。
    window.history.replaceState(null, "", url.pathname);
    const saved = safeStorage(
      () => JSON.parse(sessionStorage.getItem(PKCE_STORAGE_KEY) ?? "null"),
      null,
    );
    safeStorage(() => sessionStorage.removeItem(PKCE_STORAGE_KEY), undefined);

    if (error) {
      throw new AuthError("登入沒有完成，請再試一次。");
    }
    if (!saved || saved.state !== url.searchParams.get("state")) {
      throw new AuthError("登入流程已失效，請重新登入。");
    }
    const tokens = await this.requestTokens({
      grant_type: "authorization_code",
      code,
      redirect_uri: this.redirectUri,
      code_verifier: saved.verifier,
    });
    this.saveSession(tokens, tokens.refresh_token);
    return true;
  }

  /**
   * 回傳有效的 ID token，快過期時先換新。
   * @returns {Promise<string>}
   */
  async idToken() {
    if (!this.session) {
      throw new AuthError("請先登入。", { expired: true });
    }
    if (Date.now() >= this.session.expiresAt - TOKEN_REFRESH_MARGIN_MS) {
      await this.refresh();
    }
    return this.session.idToken;
  }

  /**
   * 回傳有效的 access token，快過期或還沒有時先換新。
   *
   * 舊版只保存 ID token 與 refresh token，這類 session 第一次呼叫時換新。
   * @returns {Promise<string>}
   */
  async accessToken() {
    if (!this.session) {
      throw new AuthError("請先登入。", { expired: true });
    }
    if (
      !this.session.accessToken ||
      Date.now() >= this.session.expiresAt - TOKEN_REFRESH_MARGIN_MS
    ) {
      await this.refresh();
    }
    if (!this.session?.accessToken) {
      throw new AuthError("登入服務沒有回傳 access token，請稍後再試。");
    }
    return this.session.accessToken;
  }

  /**
   * 以 refresh token 換新 ID token 與 access token；refresh token 失效時登出。
   * @returns {Promise<void>}
   */
  refresh() {
    this.refreshing ??= this.refreshOnce().finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  /**
   * 實際送出換新請求。
   * @returns {Promise<void>}
   */
  async refreshOnce() {
    const refreshToken = this.session?.refreshToken;
    if (!refreshToken) {
      this.clear();
      throw new AuthError("登入已過期，請重新登入。", { expired: true });
    }
    let tokens;
    try {
      tokens = await this.requestTokens({
        grant_type: "refresh_token",
        refresh_token: refreshToken,
      });
    } catch (error) {
      if (error instanceof AuthError && error.expired) {
        this.clear();
      }
      throw error;
    }
    this.saveSession(tokens, tokens.refresh_token ?? refreshToken);
  }

  /**
   * 呼叫 Cognito 的 token endpoint。
   * @param {Record<string, string>} params 表單參數（不含 client_id）。
   * @returns {Promise<any>} 回應的 JSON 內容。
   */
  async requestTokens(params) {
    let response;
    try {
      response = await fetch(`${this.domain}/oauth2/token`, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({ client_id: this.clientId, ...params }),
        signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      });
    } catch (error) {
      throw new AuthError(
        networkErrorMessage(
          error,
          "無法連線到登入服務，請檢查網路後再試一次。",
        ),
        { cause: error },
      );
    }
    let data = null;
    try {
      data = await response.json();
    } catch {
      // 回應不是 JSON，交由狀態碼判斷。
    }
    if (response.ok && typeof data?.id_token === "string") {
      return data;
    }
    if (data?.error === "invalid_grant") {
      // 授權碼已使用過，或 refresh token 已過期、被撤銷。
      throw new AuthError("登入已過期，請重新登入。", { expired: true });
    }
    throw new AuthError("登入服務發生錯誤，請稍後再試。");
  }

  /**
   * 保存 token。
   * @param {any} tokens token endpoint 回應的內容。
   * @param {string} refreshToken 要保存的 refresh token。
   */
  saveSession(tokens, refreshToken) {
    const accessToken =
      typeof tokens.access_token === "string" ? tokens.access_token : undefined;
    let expiresAt = Number(decodeJwtPayload(tokens.id_token).exp) * 1000;
    // 兩個 token 都要有效，以較早到期的為準；access token 無法解析時只看
    // ID token。
    const accessExpiresAt = accessToken
      ? Number(safeJwtPayload(accessToken)?.exp) * 1000
      : NaN;
    if (Number.isFinite(accessExpiresAt)) {
      expiresAt = Math.min(expiresAt, accessExpiresAt);
    }
    this.session = {
      idToken: tokens.id_token,
      accessToken,
      refreshToken,
      expiresAt,
    };
    safeStorage(
      () =>
        localStorage.setItem(SESSION_STORAGE_KEY, JSON.stringify(this.session)),
      undefined,
    );
  }

  /**
   * 讀取保存的 token；內容不完整時視為未登入。
   *
   * 舊版保存的 session 沒有 access token，仍視為已登入。
   * @returns {null | Session}
   */
  loadSession() {
    const session = safeStorage(
      () => JSON.parse(localStorage.getItem(SESSION_STORAGE_KEY) ?? "null"),
      null,
    );
    if (
      typeof session?.idToken !== "string" ||
      typeof session?.refreshToken !== "string" ||
      !Number.isFinite(session?.expiresAt)
    ) {
      return null;
    }
    if (typeof session.accessToken !== "string") {
      session.accessToken = undefined;
    }
    return session;
  }

  /** 清除本機保存的 token。 */
  clear() {
    this.session = null;
    safeStorage(() => localStorage.removeItem(SESSION_STORAGE_KEY), undefined);
  }

  /** 撤銷 refresh token、清除本機 token，再導向 Cognito 登出。 */
  async signOut() {
    const refreshToken = this.session?.refreshToken;
    this.clear();
    if (refreshToken) {
      try {
        await fetch(`${this.domain}/oauth2/revoke`, {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: new URLSearchParams({
            token: refreshToken,
            client_id: this.clientId,
          }),
          signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
        });
      } catch {
        // 撤銷失敗或逾時仍繼續登出；refresh token 最晚 30 天後失效。
      }
    }
    const params = new URLSearchParams({
      client_id: this.clientId,
      logout_uri: this.redirectUri,
    });
    window.location.assign(`${this.domain}/logout?${params}`);
  }
}
