"use strict";

// 在樣式載入前套用系統主題，避免深色模式先閃出淺色畫面。
if (window.matchMedia("(prefers-color-scheme: dark)").matches) {
  document.documentElement.dataset.theme = "dark";
}
