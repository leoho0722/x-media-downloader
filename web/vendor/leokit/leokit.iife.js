"use strict";
var LeoKit = (() => {
  var __defProp = Object.defineProperty;
  var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
  var __getOwnPropNames = Object.getOwnPropertyNames;
  var __hasOwnProp = Object.prototype.hasOwnProperty;
  var __export = (target, all) => {
    for (var name in all)
      __defProp(target, name, { get: all[name], enumerable: true });
  };
  var __copyProps = (to, from, except, desc) => {
    if (from && typeof from === "object" || typeof from === "function") {
      for (let key of __getOwnPropNames(from))
        if (!__hasOwnProp.call(to, key) && key !== except)
          __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
    }
    return to;
  };
  var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);

  // src/iife.ts
  var iife_exports = {};
  __export(iife_exports, {
    AppBar: () => AppBar,
    Avatar: () => Avatar,
    Badge: () => Badge,
    Banner: () => Banner,
    Button: () => Button,
    Card: () => Card,
    Checkbox: () => Checkbox,
    Chip: () => Chip,
    ChoiceGroup: () => ChoiceGroup,
    Combobox: () => Combobox,
    Dialog: () => Dialog,
    EmptyState: () => EmptyState,
    List: () => List,
    ListRow: () => ListRow,
    Menu: () => Menu,
    PickerField: () => PickerField,
    Progress: () => Progress,
    Radio: () => Radio,
    SegmentedControl: () => SegmentedControl,
    Sheet: () => Sheet,
    Skeleton: () => Skeleton,
    Slider: () => Slider,
    Spinner: () => Spinner,
    Stepper: () => Stepper,
    TabBar: () => TabBar,
    Table: () => Table,
    Tabs: () => Tabs,
    TextField: () => TextField,
    Tip: () => Tip,
    Toast: () => Toast,
    Toggle: () => Toggle,
    cx: () => cx,
    glyphs: () => glyphs,
    h: () => h,
    icon: () => icon,
    lkTokens: () => lkTokens,
    setTheme: () => setTheme,
    tipDismiss: () => tipDismiss,
    tipReset: () => tipReset,
    tipShouldShow: () => tipShouldShow,
    tipShown: () => tipShown,
    uid: () => uid
  });

  // src/dom.ts
  function h(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === void 0 || value === false) continue;
        if (key === "class") node.className = String(value);
        else if (key === "text") node.textContent = String(value);
        else if (key === "onClick") node.addEventListener("click", value);
        else node.setAttribute(key, value === true ? "" : String(value));
      }
    }
    for (const child of children != null ? children : []) {
      if (child === null || child === void 0 || child === false) continue;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    return node;
  }
  function cx(...values) {
    return values.filter(Boolean).join(" ");
  }
  var SVG_NS = "http://www.w3.org/2000/svg";
  var glyphs = {
    chevron: "M9 6l6 6-6 6",
    check: "M20 6L9 17l-5-5",
    plus: "M12 5v14M5 12h14",
    close: "M18 6L6 18M6 6l12 12",
    search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14M20 20l-4-4",
    alert: "M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0",
    clock: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v5l3 2",
    bell: "M18 8a6 6 0 1 0-12 0c0 7-3 8-3 8h18s-3-1-3-8M13.7 21a2 2 0 0 1-3.4 0",
    info: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 11v6M12 7.5h.01",
    lightbulb: "M9.5 18h5M10.5 21h3M12 3a6 6 0 0 0-3.6 10.8c.4.3.6.8.6 1.2v1h6v-1c0-.4.2-.9.6-1.2A6 6 0 0 0 12 3",
    inbox: "M3 12h4l2 3h6l2-3h4M5 12l2-7h10l2 7v5a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2z",
    chevronDown: "M6 9l6 6 6-6",
    calendar: "M7 3v4M17 3v4M4 9.5h16M5.5 5h13a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18.5v-12A1.5 1.5 0 0 1 5.5 5z",
    minus: "M5 12h14",
    more: "M12 5h.01M12 12h.01M12 19h.01",
    user: "M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M4.5 21a7.5 7.5 0 0 1 15 0",
    sort: "M8 9l4-4 4 4M8 15l4 4 4-4"
  };
  function icon(name, className) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.8");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    if (className) svg.setAttribute("class", className);
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", glyphs[name]);
    svg.appendChild(path);
    return svg;
  }
  var idCounter = 0;
  function uid(prefix) {
    idCounter += 1;
    return `${prefix}-${idCounter}`;
  }
  function setTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
  }

  // src/components.ts
  var TYPE_CLASS = { sm: "label-sm", md: "label", lg: "label-lg" };
  function Button(options) {
    var _a, _b, _c;
    const size = (_a = options.size) != null ? _a : "md";
    return h(
      "button",
      {
        type: (_b = options.type) != null ? _b : "button",
        class: cx(
          "lk-btn",
          `lk-btn--${(_c = options.variant) != null ? _c : "primary"}`,
          size !== "md" && `lk-btn--${size}`,
          options.fullWidth && "lk-btn--full",
          TYPE_CLASS[size],
          options.class
        ),
        disabled: options.disabled,
        "aria-label": options.ariaLabel,
        onClick: options.onClick
      },
      [options.icon ? icon(options.icon, "lk-btn__icon") : null, options.label]
    );
  }
  function TextField(options) {
    var _a, _b;
    const id = (_a = options.id) != null ? _a : uid("lk-field");
    const describedBy = options.error || options.help ? `${id}-desc` : void 0;
    const input = h(
      options.multiline ? "textarea" : "input",
      {
        id,
        class: cx("lk-input", options.multiline && "lk-textarea", "body"),
        type: options.multiline ? null : (_b = options.type) != null ? _b : "text",
        placeholder: options.placeholder,
        value: options.multiline ? null : options.value,
        disabled: options.disabled,
        "aria-label": options.label ? null : options.ariaLabel,
        "aria-invalid": options.error ? "true" : null,
        "aria-describedby": describedBy
      },
      options.multiline && options.value ? [options.value] : []
    );
    const report = (handler) => () => {
      handler(input.value);
    };
    if (options.onInput) input.addEventListener("input", report(options.onInput));
    if (options.onChange) input.addEventListener("change", report(options.onChange));
    let below = null;
    if (options.error) {
      below = h("div", { id: describedBy, class: "lk-field__error footnote" }, [icon("alert"), options.error]);
    } else if (options.help) {
      below = h("div", { id: describedBy, class: "lk-field__help footnote", text: options.help });
    }
    return h("div", { class: cx("lk-field", options.error && "lk-field--error", options.class) }, [
      options.label ? h("label", { class: "lk-field__label subhead", for: id, text: options.label }) : null,
      h("div", { class: cx("lk-field__wrap", options.icon && "lk-field__wrap--lead") }, [
        options.icon ? icon(options.icon, "lk-field__lead") : null,
        input
      ]),
      below
    ]);
  }
  function Card(options = {}) {
    var _a;
    const modifier = options.elevation === "flat" ? "lk-card--flat" : options.elevation === "raised" ? "lk-card--raised" : null;
    return h(
      "div",
      { class: cx("lk-card", modifier, options.flush && "lk-card--flush", options.selected && "lk-card--selected", options.class) },
      (_a = options.children) != null ? _a : []
    );
  }
  function List(options = {}) {
    var _a;
    return h("ul", { class: cx("lk-list", options.class), role: "list" }, (_a = options.children) != null ? _a : []);
  }
  function ListRow(options) {
    const tappable = Boolean(options.onClick || options.href);
    if (options.chevron && !tappable) {
      throw new Error("ListRow\uFF1Achevron \u4EE3\u8868\u9EDE\u4E0B\u53BB\u6703\u63DB\u9801\uFF0C\u5FC5\u9808\u540C\u6642\u7D66 onClick \u6216 href");
    }
    const body = [h("span", { class: "lk-row__title headline", text: options.title })];
    if (options.subtitle) body.push(h("span", { class: "lk-row__sub footnote", text: options.subtitle }));
    const trail = [];
    if (options.value) trail.push(h("span", { class: "callout", text: options.value }));
    if (options.trailing) trail.push(options.trailing);
    if (options.chevron) trail.push(icon("chevron", "lk-row__chevron"));
    const tag = options.href ? "a" : options.onClick ? "button" : "div";
    const inner = h(
      tag,
      {
        class: cx("lk-row", tappable && "lk-row--tappable", options.selected && "lk-row--selected", options.class),
        href: options.href,
        type: tag === "button" ? "button" : null,
        "aria-current": options.selected ? "true" : null,
        onClick: options.onClick
      },
      [
        options.icon ? h("span", { class: "lk-row__lead" }, [icon(options.icon)]) : null,
        h("span", { class: "lk-row__body" }, body),
        trail.length ? h("span", { class: "lk-row__trail" }, trail) : null
      ]
    );
    return h("li", { class: "lk-row-item" }, [inner]);
  }
  function Badge(options) {
    var _a;
    const tone = (_a = options.tone) != null ? _a : "neutral";
    const lead = options.dot ? [h("span", { class: "lk-badge__dot" })] : options.icon ? [icon(options.icon)] : [];
    return h("span", { class: cx("lk-badge", tone !== "neutral" && `lk-badge--${tone}`, "label-sm", options.class) }, [
      ...lead,
      options.label
    ]);
  }
  function Banner(options) {
    var _a, _b, _c;
    const tone = (_a = options.tone) != null ? _a : "neutral";
    const body = [];
    if (options.title) body.push(h("p", { class: "lk-banner__title headline", text: options.title }));
    body.push(h("p", { class: "lk-banner__text callout", text: options.message }));
    if ((_b = options.actions) == null ? void 0 : _b.length) body.push(h("div", { class: "lk-banner__actions" }, options.actions));
    return h(
      "div",
      {
        class: cx("lk-banner", tone !== "neutral" && `lk-banner--${tone}`, options.class),
        role: tone === "danger" ? "alert" : "status"
      },
      [
        options.icon ? icon(options.icon) : null,
        h("div", { class: "lk-banner__body" }, body),
        options.onDismiss ? h("button", {
          type: "button",
          class: "lk-banner__close",
          "aria-label": (_c = options.dismissLabel) != null ? _c : "\u95DC\u9589\u63D0\u793A",
          onClick: options.onDismiss
        }, [icon("close")]) : null
      ]
    );
  }
  function choice(options, kind) {
    var _a;
    const mark = kind === "radio" ? h("span", { class: "lk-choice__dot" }) : options.checked === "mixed" ? h("span", { class: "lk-choice__dash" }) : icon("check");
    const body = [h("span", { class: "body", text: (_a = options.label) != null ? _a : "" })];
    if (options.description) {
      body.push(h("span", { class: "lk-choice__desc footnote", text: options.description }));
    }
    const button = h(
      "button",
      {
        type: "button",
        role: kind,
        class: cx("lk-choice", kind === "radio" && "lk-choice--radio", options.class),
        "aria-checked": options.checked === "mixed" ? "mixed" : String(options.checked === true),
        "aria-label": options.label ? void 0 : options.ariaLabel,
        "data-value": options.value,
        disabled: options.disabled
      },
      [h("span", { class: "lk-choice__box" }, [mark]), h("span", { class: "lk-choice__body" }, body)]
    );
    button.addEventListener("click", () => {
      var _a2, _b, _c;
      if (kind === "radio") {
        const group = button.closest(".lk-choice-group");
        group == null ? void 0 : group.querySelectorAll(".lk-choice--radio").forEach((peer) => peer.setAttribute("aria-checked", "false"));
        button.setAttribute("aria-checked", "true");
        (_b = options.onChange) == null ? void 0 : _b.call(options, (_a2 = options.value) != null ? _a2 : true);
        return;
      }
      const next = button.getAttribute("aria-checked") !== "true";
      button.setAttribute("aria-checked", String(next));
      (_c = options.onChange) == null ? void 0 : _c.call(options, next);
    });
    return button;
  }
  function Checkbox(options) {
    return choice(options, "checkbox");
  }
  function Radio(options) {
    return choice(options, "radio");
  }
  function ChoiceGroup(options) {
    return h(
      "div",
      {
        class: cx("lk-choice-group", options.class),
        role: options.radio ? "radiogroup" : "group",
        "aria-label": options.ariaLabel
      },
      options.children
    );
  }
  function Toggle(options) {
    const button = h(
      "button",
      {
        type: "button",
        role: "switch",
        class: cx("lk-toggle", options.fullWidth && "lk-toggle--full", options.class),
        "aria-checked": String(options.checked === true),
        "aria-label": options.label ? void 0 : options.ariaLabel,
        disabled: options.disabled
      },
      [
        options.label ? h("span", { class: "body", text: options.label }) : null,
        h("span", { class: "lk-toggle__track" }, [h("span", { class: "lk-toggle__knob" })])
      ]
    );
    button.addEventListener("click", () => {
      var _a;
      const next = button.getAttribute("aria-checked") !== "true";
      button.setAttribute("aria-checked", String(next));
      (_a = options.onChange) == null ? void 0 : _a.call(options, next);
    });
    return button;
  }
  function SegmentedControl(options) {
    var _a, _b;
    const selected = (_b = options.value) != null ? _b : (_a = options.items[0]) == null ? void 0 : _a.value;
    const root = h("div", {
      class: cx("lk-seg", options.fullWidth && "lk-seg--full", options.class),
      role: "tablist",
      "aria-label": options.ariaLabel
    });
    for (const item of options.items) {
      const tab = h("button", {
        type: "button",
        role: "tab",
        class: "lk-seg__item label",
        "aria-selected": String(item.value === selected),
        "data-value": item.value,
        text: item.label
      });
      tab.addEventListener("click", () => {
        var _a2;
        for (const peer of root.children) peer.setAttribute("aria-selected", "false");
        tab.setAttribute("aria-selected", "true");
        (_a2 = options.onChange) == null ? void 0 : _a2.call(options, item.value);
      });
      root.appendChild(tab);
    }
    return root;
  }
  function Chip(options) {
    const children = [];
    if (options.icon) children.push(icon(options.icon));
    children.push(options.label);
    if (options.removable) children.push(icon("close", "lk-chip__remove"));
    const button = h(
      "button",
      {
        type: "button",
        class: cx("lk-chip", "label", options.class),
        "aria-pressed": String(options.selected === true),
        "aria-label": options.ariaLabel,
        disabled: options.disabled
      },
      children
    );
    button.addEventListener("click", () => {
      var _a, _b;
      if (options.removable) {
        (_a = options.onRemove) == null ? void 0 : _a.call(options);
        return;
      }
      const next = button.getAttribute("aria-pressed") !== "true";
      button.setAttribute("aria-pressed", String(next));
      (_b = options.onChange) == null ? void 0 : _b.call(options, next);
    });
    return button;
  }
  function AppBar(options) {
    var _a, _b;
    return h(
      "header",
      {
        class: cx(
          "lk-appbar",
          options.centered && "lk-appbar--centered",
          options.scrolled && "lk-appbar--scrolled",
          options.class
        )
      },
      [
        (_a = options.leading) != null ? _a : null,
        h("h1", { class: "lk-appbar__title headline", text: options.title }),
        ((_b = options.actions) == null ? void 0 : _b.length) ? h("div", { class: "lk-appbar__actions" }, options.actions) : null
      ]
    );
  }
  function TabBar(options) {
    var _a, _b, _c;
    const items = options.items.slice(0, 5);
    const current = (_b = options.value) != null ? _b : (_a = items[0]) == null ? void 0 : _a.value;
    const root = h("nav", {
      class: cx("lk-tabbar", options.class),
      "aria-label": (_c = options.ariaLabel) != null ? _c : "\u4E3B\u5C0E\u89BD"
    });
    for (const item of items) {
      const button = h(
        "button",
        {
          type: "button",
          class: "lk-tabbar__item caption",
          "aria-current": item.value === current ? "page" : void 0,
          "data-value": item.value
        },
        [
          h("span", { class: "lk-tabbar__icon" }, [
            icon(item.icon),
            item.badge ? h("span", { class: "lk-tabbar__badge label-sm", text: item.badge }) : null
          ]),
          h("span", { text: item.label })
        ]
      );
      button.addEventListener("click", () => {
        var _a2;
        for (const peer of root.children) peer.removeAttribute("aria-current");
        button.setAttribute("aria-current", "page");
        (_a2 = options.onChange) == null ? void 0 : _a2.call(options, item.value);
      });
      root.appendChild(button);
    }
    return root;
  }
  function Tabs(options) {
    var _a, _b;
    const current = (_b = options.value) != null ? _b : (_a = options.items[0]) == null ? void 0 : _a.value;
    const root = h("div", {
      class: cx("lk-tabs", options.fill && "lk-tabs--fill", options.class),
      role: "tablist",
      "aria-label": options.ariaLabel
    });
    for (const item of options.items) {
      const children = [];
      if (item.icon) children.push(icon(item.icon, "lk-btn__icon"));
      children.push(item.label);
      if (item.badge) children.push(Badge({ label: item.badge, tone: item.badgeTone }));
      const tab = h(
        "button",
        {
          type: "button",
          role: "tab",
          class: "lk-tabs__item label",
          "aria-selected": String(item.value === current),
          "data-value": item.value
        },
        children
      );
      tab.addEventListener("click", () => {
        var _a2;
        for (const peer of root.children) peer.setAttribute("aria-selected", "false");
        tab.setAttribute("aria-selected", "true");
        (_a2 = options.onChange) == null ? void 0 : _a2.call(options, item.value);
      });
      root.appendChild(tab);
    }
    return root;
  }
  function Sheet(options) {
    var _a;
    return h(
      "section",
      {
        class: cx("lk-sheet", options.class),
        role: "dialog",
        "aria-modal": "true",
        "aria-label": options.title
      },
      [
        options.grabber === false ? null : h("div", { class: "lk-sheet__grabber" }),
        options.title ? h("h2", { class: "lk-sheet__title title-2", text: options.title }) : null,
        options.subtitle ? h("p", { class: "lk-sheet__sub callout", text: options.subtitle }) : null,
        h("div", { class: "lk-sheet__actions" }, (_a = options.children) != null ? _a : [])
      ]
    );
  }
  function Dialog(options) {
    var _a;
    return h(
      "div",
      {
        class: cx("lk-dialog", options.class),
        role: "alertdialog",
        "aria-modal": "true",
        "aria-label": options.title
      },
      [
        h("h2", { class: "lk-dialog__title title-3", text: options.title }),
        options.body ? h("p", { class: "lk-dialog__body callout", text: options.body }) : null,
        h(
          "div",
          { class: cx("lk-dialog__actions", options.stacked && "lk-dialog__actions--stacked") },
          (_a = options.actions) != null ? _a : []
        )
      ]
    );
  }
  function Menu(options) {
    const root = h("div", {
      class: cx("lk-menu", options.class),
      role: "menu",
      "aria-label": options.ariaLabel
    });
    for (const item of options.items) {
      if ("separator" in item) {
        root.appendChild(h("hr", { class: "lk-menu__sep" }));
        continue;
      }
      if ("group" in item) {
        root.appendChild(h("div", { class: "lk-menu__group label-sm", text: item.group }));
        continue;
      }
      const children = [];
      if (item.icon) children.push(icon(item.icon));
      children.push(h("span", { class: "lk-menu__label body", text: item.label }));
      if (item.hint) children.push(h("span", { class: "lk-menu__hint footnote", text: item.hint }));
      if (item.checked) children.push(icon("check"));
      root.appendChild(
        h(
          "button",
          {
            type: "button",
            role: item.checked === void 0 ? "menuitem" : "menuitemradio",
            class: cx("lk-menu__item", item.danger && "lk-menu__item--danger"),
            "aria-checked": item.checked === void 0 ? void 0 : String(item.checked),
            disabled: item.disabled,
            onClick: item.onSelect
          },
          children
        )
      );
    }
    return root;
  }
  function Toast(options) {
    const isDanger = options.tone === "danger";
    return h(
      "div",
      {
        class: cx("lk-toast", isDanger && "lk-toast--danger", options.class),
        role: isDanger ? "alert" : "status",
        "aria-live": isDanger ? "assertive" : "polite"
      },
      [
        options.icon ? icon(options.icon) : null,
        h("span", { class: "lk-toast__msg callout", text: options.message }),
        options.action ? h("button", {
          type: "button",
          class: "lk-toast__action label",
          text: options.action,
          onClick: options.onAction
        }) : null
      ]
    );
  }
  function Tip(options) {
    var _a, _b, _c, _d;
    const anchored = options.form === "anchored";
    const body = [h("p", { class: "lk-tip__title headline", text: options.title })];
    if (options.message) body.push(h("p", { class: "lk-tip__text callout", text: options.message }));
    if ((_a = options.actions) == null ? void 0 : _a.length) body.push(h("div", { class: "lk-tip__actions" }, options.actions));
    return h(
      "div",
      {
        class: cx("lk-tip", anchored ? "lk-tip--anchored" : "lk-tip--inline", options.class),
        role: "note",
        "data-arrow": anchored ? (_b = options.arrow) != null ? _b : "top" : void 0
      },
      [
        anchored ? h("span", { class: "lk-tip__arrow", "aria-hidden": "true" }) : null,
        icon((_c = options.icon) != null ? _c : "lightbulb"),
        h("div", { class: "lk-tip__body" }, body),
        options.onDismiss ? h("button", {
          type: "button",
          class: "lk-tip__close",
          "aria-label": (_d = options.dismissLabel) != null ? _d : "\u4E0D\u518D\u986F\u793A\u9019\u500B\u63D0\u793A",
          onClick: options.onDismiss
        }, [icon("close")]) : null
      ]
    );
  }
  var TIP_KEY = "leokit.tips";
  function tipState() {
    var _a;
    try {
      return JSON.parse((_a = window.localStorage.getItem(TIP_KEY)) != null ? _a : "{}");
    } catch {
      return {};
    }
  }
  function tipWrite(next) {
    try {
      window.localStorage.setItem(TIP_KEY, JSON.stringify(next));
    } catch {
    }
  }
  function tipRecord(id) {
    var _a;
    return (_a = tipState()[id]) != null ? _a : { shown: 0, done: false };
  }
  function tipShouldShow(rule) {
    var _a;
    if (!rule.id) return true;
    if (rule.when && !rule.when()) return false;
    const record = tipRecord(rule.id);
    if (record.done) return false;
    return record.shown < ((_a = rule.maxDisplays) != null ? _a : 1);
  }
  function tipShown(id) {
    if (!id) return;
    const all = tipState();
    const record = tipRecord(id);
    all[id] = { shown: record.shown + 1, done: record.done };
    tipWrite(all);
  }
  function tipDismiss(id) {
    if (!id) return;
    const all = tipState();
    all[id] = { shown: tipRecord(id).shown, done: true };
    tipWrite(all);
  }
  function tipReset(id) {
    if (id === void 0) {
      tipWrite({});
      return;
    }
    const all = tipState();
    delete all[id];
    tipWrite(all);
  }
  function initials(name) {
    const trimmed = name.trim();
    if (!trimmed) return "";
    const first = trimmed.charAt(0);
    if (/[　-鿿가-힯]/.test(first)) return first;
    return trimmed.split(/\s+/).slice(0, 2).map((part) => {
      var _a, _b;
      return (_b = (_a = part[0]) == null ? void 0 : _a.toUpperCase()) != null ? _b : "";
    }).join("");
  }
  function Avatar(options) {
    var _a, _b;
    const label = (_a = options.name) != null ? _a : options.ariaLabel;
    let children;
    if (options.src) {
      children = [h("img", { src: options.src, alt: (_b = options.name) != null ? _b : "", loading: "lazy" })];
    } else if (options.name) {
      children = [
        h("span", {
          class: options.size === "lg" ? "title-3" : "label",
          text: initials(options.name)
        })
      ];
    } else {
      children = [icon("user")];
    }
    return h(
      "span",
      {
        class: cx(
          "lk-avatar",
          options.size && options.size !== "md" && `lk-avatar--${options.size}`,
          options.tone === "brand" && "lk-avatar--brand",
          options.square && "lk-avatar--square",
          options.class
        ),
        role: "img",
        "aria-label": label,
        "aria-hidden": label ? void 0 : "true"
      },
      children
    );
  }
  function EmptyState(options) {
    var _a;
    return h("div", { class: cx("lk-empty", options.compact && "lk-empty--compact", options.class) }, [
      options.icon ? h("div", { class: "lk-empty__icon" }, [icon(options.icon)]) : null,
      h("h2", { class: "lk-empty__title title-3", text: options.title }),
      options.body ? h("p", { class: "lk-empty__body callout", text: options.body }) : null,
      ((_a = options.actions) == null ? void 0 : _a.length) ? h("div", { class: "lk-empty__actions" }, options.actions) : null
    ]);
  }
  function Progress(options) {
    const isIndeterminate = options.value === void 0 || options.value === null;
    const bar = h("div", { class: "lk-progress__bar" });
    if (!isIndeterminate) {
      const clamped = Math.max(0, Math.min(100, options.value));
      bar.style.width = `${clamped}%`;
    }
    return h(
      "div",
      {
        class: cx(
          "lk-progress",
          isIndeterminate && "lk-progress--indeterminate",
          options.tone === "success" && "lk-progress--success",
          options.class
        ),
        role: "progressbar",
        "aria-label": options.ariaLabel,
        "aria-valuenow": isIndeterminate ? void 0 : String(Math.round(options.value)),
        "aria-valuemin": isIndeterminate ? void 0 : "0",
        "aria-valuemax": isIndeterminate ? void 0 : "100"
      },
      [bar]
    );
  }
  function Spinner(options = {}) {
    var _a;
    return h("div", {
      class: cx("lk-spinner", options.class),
      role: "status",
      "aria-label": (_a = options.ariaLabel) != null ? _a : "\u8F09\u5165\u4E2D"
    });
  }
  function Skeleton(options = {}) {
    var _a;
    const node = h("div", {
      class: cx("lk-skeleton", `lk-skeleton--${(_a = options.variant) != null ? _a : "line"}`, options.class),
      "aria-hidden": "true"
    });
    if (options.width) node.style.width = options.width;
    return node;
  }
  function Table(options) {
    const head = h(
      "tr",
      null,
      options.columns.map(
        (column) => h(
          "th",
          {
            scope: "col",
            class: cx("subhead", column.numeric && "lk-table__num"),
            "aria-sort": column.sort
          },
          [
            column.sortable ? h("button", { type: "button", class: "lk-table__sort", onClick: column.onSort }, [
              column.label,
              icon("sort")
            ]) : column.label
          ]
        )
      )
    );
    const body = options.rows.map(
      (row) => h(
        "tr",
        null,
        options.columns.map((column) => {
          const cell = row[column.key];
          const isNode = typeof cell === "object" && cell !== null;
          return h("td", { class: cx("callout", column.numeric && "lk-table__num") }, [
            isNode ? cell : cell === void 0 ? "" : String(cell)
          ]);
        })
      )
    );
    return h("div", { class: cx("lk-table-wrap", options.class) }, [
      h("table", { class: cx("lk-table", options.sticky && "lk-table--sticky") }, [
        options.caption ? h("caption", { class: "footnote", text: options.caption }) : null,
        h("thead", null, [head]),
        h("tbody", null, body)
      ])
    ]);
  }
  function Slider(options) {
    var _a, _b, _c, _d, _e;
    const id = uid("lk-slider");
    const min = (_a = options.min) != null ? _a : 0;
    const max = (_b = options.max) != null ? _b : 100;
    const value = (_c = options.value) != null ? _c : min;
    const format = (_d = options.format) != null ? _d : ((raw) => String(raw));
    const output = h("span", {
      class: "lk-slider-out body-strong",
      text: format(value),
      "aria-hidden": "true"
    });
    const input = h("input", {
      id,
      type: "range",
      class: cx("lk-slider", options.tone === "success" && "lk-slider--success"),
      min: String(min),
      max: String(max),
      step: String((_e = options.step) != null ? _e : 1),
      value: String(value),
      "aria-label": options.label ? void 0 : options.ariaLabel,
      "aria-valuetext": format(value),
      disabled: options.disabled
    });
    const paint = (next) => {
      const percent = max === min ? 0 : (next - min) / (max - min) * 100;
      input.style.setProperty("--lk-pct", `${percent}%`);
      output.textContent = format(next);
      input.setAttribute("aria-valuetext", format(next));
    };
    input.addEventListener("input", () => {
      var _a2;
      const next = Number(input.value);
      paint(next);
      (_a2 = options.onChange) == null ? void 0 : _a2.call(options, next);
    });
    paint(value);
    return h("div", { class: cx("lk-slider-field", options.class) }, [
      options.label ? h("label", { class: "lk-field__label subhead", for: id, text: options.label }) : null,
      h("div", { class: "lk-slider-row" }, [input, output]),
      options.help ? h("div", { class: "lk-field__help footnote", text: options.help }) : null
    ]);
  }
  function Stepper(options) {
    var _a, _b, _c, _d, _e, _f;
    const min = (_a = options.min) != null ? _a : 0;
    const max = (_b = options.max) != null ? _b : 99;
    const step = (_c = options.step) != null ? _c : 1;
    let value = (_d = options.value) != null ? _d : min;
    const output = h("span", { class: "lk-stepper__value body-strong", text: String(value) });
    const decrease = h(
      "button",
      { type: "button", class: "lk-stepper__btn", "aria-label": (_e = options.decreaseLabel) != null ? _e : "\u6E1B\u5C11" },
      [icon("minus")]
    );
    const increase = h(
      "button",
      { type: "button", class: "lk-stepper__btn", "aria-label": (_f = options.increaseLabel) != null ? _f : "\u589E\u52A0" },
      [icon("plus")]
    );
    const set = (next) => {
      var _a2;
      value = Math.max(min, Math.min(max, next));
      output.textContent = String(value);
      decrease.disabled = value <= min;
      increase.disabled = value >= max;
      (_a2 = options.onChange) == null ? void 0 : _a2.call(options, value);
    };
    decrease.addEventListener("click", () => set(value - step));
    increase.addEventListener("click", () => set(value + step));
    decrease.disabled = value <= min;
    increase.disabled = value >= max;
    return h(
      "span",
      { class: cx("lk-stepper", options.class), role: "group", "aria-label": options.ariaLabel },
      [decrease, output, increase]
    );
  }
  function PickerField(options) {
    var _a, _b;
    const id = uid("lk-picker");
    const leading = options.kind === "date" ? "calendar" : options.kind === "time" ? "clock" : null;
    const describedBy = options.error || options.help ? `${id}-d` : void 0;
    const trigger = h(
      "button",
      {
        type: "button",
        id,
        class: cx("lk-picker", "body", !options.value && "lk-picker--placeholder"),
        "aria-haspopup": "dialog",
        "aria-invalid": options.error ? "true" : void 0,
        "aria-describedby": describedBy,
        disabled: options.disabled,
        onClick: options.onOpen
      },
      [
        leading ? icon(leading, "lk-picker__lead") : null,
        h("span", {
          class: "lk-picker__value",
          text: (_b = (_a = options.value) != null ? _a : options.placeholder) != null ? _b : "\u8ACB\u9078\u64C7"
        }),
        icon("chevronDown", "lk-picker__chevron")
      ]
    );
    return h("div", { class: cx("lk-field", options.error && "lk-field--error", options.class) }, [
      options.label ? h("label", { class: "lk-field__label subhead", for: id, text: options.label }) : null,
      trigger,
      fieldFooter(id, options.error, options.help)
    ]);
  }
  function fieldFooter(id, error, help) {
    if (error) {
      return h("div", { id: `${id}-d`, class: "lk-field__error footnote" }, [icon("alert"), error]);
    }
    if (help) {
      return h("div", { id: `${id}-d`, class: "lk-field__help footnote", text: help });
    }
    return null;
  }
  function Combobox(options) {
    const id = uid("lk-combobox");
    const listId = `${id}-list`;
    const describedBy = options.error || options.help ? `${id}-d` : void 0;
    let active = -1;
    const input = h("input", {
      id,
      class: "lk-input body",
      type: "text",
      role: "combobox",
      autocomplete: "off",
      placeholder: options.placeholder,
      value: options.value,
      "aria-expanded": "false",
      "aria-controls": listId,
      "aria-autocomplete": "list",
      "aria-invalid": options.error ? "true" : void 0,
      "aria-describedby": describedBy,
      disabled: options.disabled
    });
    const panel = h("div", { class: "lk-menu lk-combobox__panel", id: listId, role: "listbox" });
    panel.hidden = true;
    const close = () => {
      panel.hidden = true;
      input.setAttribute("aria-expanded", "false");
      active = -1;
    };
    const render = (query) => {
      var _a;
      panel.textContent = "";
      const needle = query.toLowerCase();
      const matches = options.options.filter(
        (option) => !needle || option.label.toLowerCase().includes(needle)
      );
      if (matches.length === 0) {
        panel.appendChild(
          h("div", {
            class: "lk-combobox__empty footnote",
            text: (_a = options.emptyText) != null ? _a : "\u6C92\u6709\u7B26\u5408\u7684\u9078\u9805"
          })
        );
        return;
      }
      matches.forEach((option, index) => {
        const row = h(
          "button",
          {
            type: "button",
            role: "option",
            class: "lk-menu__item",
            "aria-selected": String(index === active),
            "data-value": option.value
          },
          [h("span", { class: "lk-menu__label body", text: option.label })]
        );
        row.addEventListener("click", () => {
          var _a2;
          input.value = option.label;
          close();
          (_a2 = options.onChange) == null ? void 0 : _a2.call(options, option.value);
        });
        panel.appendChild(row);
      });
    };
    const open = () => {
      render(input.value);
      panel.hidden = false;
      input.setAttribute("aria-expanded", "true");
    };
    input.addEventListener("focus", open);
    input.addEventListener("input", () => {
      active = -1;
      open();
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        close();
        return;
      }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (panel.hidden) open();
        const rows = panel.querySelectorAll('[role="option"]');
        if (rows.length === 0) return;
        active = event.key === "ArrowDown" ? (active + 1) % rows.length : active <= 0 ? rows.length - 1 : active - 1;
        rows.forEach((row, index) => row.setAttribute("aria-selected", String(index === active)));
        return;
      }
      if (event.key === "Enter" && active >= 0) {
        const rows = panel.querySelectorAll('[role="option"]');
        const row = rows[active];
        if (row) {
          event.preventDefault();
          row.click();
        }
      }
    });
    return h("div", { class: cx("lk-field", options.error && "lk-field--error", options.class) }, [
      options.label ? h("label", { class: "lk-field__label subhead", for: id, text: options.label }) : null,
      h("div", { class: "lk-combobox" }, [h("div", { class: "lk-field__wrap" }, [input]), panel]),
      fieldFooter(id, options.error, options.help)
    ]);
  }

  // src/tokens.generated.ts
  var lkTokens = {
    color: {
      light: {
        "bg-canvas": "#f5f6f8",
        "bg-surface": "#ffffff",
        "bg-elevated": "#ffffff",
        "bg-subtle": "#eceef2",
        "bg-inset": "#e3e6eb",
        "bg-scrim": "rgba(0, 0, 0, 0.4)",
        "bg-inverse": "#22262c",
        "text-primary": "#14171a",
        "text-secondary": "#4e555e",
        "text-tertiary": "#646c76",
        "text-disabled": "#a0a6ae",
        "text-on-brand": "#ffffff",
        "text-on-danger": "#ffffff",
        "text-on-inverse": "#f4f6f8",
        "brand": "#1e5fcc",
        "brand-hover": "#1a54b5",
        "brand-pressed": "#16489c",
        "brand-subtle": "#e8effc",
        "brand-ink": "#134391",
        "brand-on-inverse": "#8fb8ff",
        "success": "#1c7c4a",
        "success-subtle": "#e3f3e9",
        "success-ink": "#145f39",
        "warning": "#8a5a00",
        "warning-subtle": "#fbf0da",
        "warning-ink": "#6d4700",
        "danger": "#c22b2b",
        "danger-subtle": "#fce9e9",
        "danger-ink": "#9f1f1f",
        "text-link": "#1e5fcc",
        "border-subtle": "#e4e7ec",
        "border-default": "#d3d8df",
        "border-strong": "#aeb5bf",
        "border-control": "#7e858f",
        "border-focus": "#1e5fcc"
      },
      dark: {
        "bg-canvas": "#0e1116",
        "bg-surface": "#161a20",
        "bg-elevated": "#1d222a",
        "bg-subtle": "#232935",
        "bg-inset": "#0a0d11",
        "bg-scrim": "rgba(0, 0, 0, 0.6)",
        "bg-inverse": "#e9ecf1",
        "text-primary": "#ebeef2",
        "text-secondary": "#a6aeb9",
        "text-tertiary": "#8a929e",
        "text-disabled": "#5c636d",
        "text-on-brand": "#08172e",
        "text-on-danger": "#2a0c0c",
        "text-on-inverse": "#14171a",
        "brand": "#5b9bff",
        "brand-hover": "#7aaeff",
        "brand-pressed": "#4a8aee",
        "brand-subtle": "#16243b",
        "brand-ink": "#a8c8ff",
        "brand-on-inverse": "#1e5fcc",
        "success": "#3fbf78",
        "success-subtle": "#112619",
        "success-ink": "#74d69d",
        "warning": "#e0a63c",
        "warning-subtle": "#2a2112",
        "warning-ink": "#f0c374",
        "danger": "#ff6b6b",
        "danger-subtle": "#2e1618",
        "danger-ink": "#ff9f9f",
        "text-link": "#5b9bff",
        "border-subtle": "#262c36",
        "border-default": "#333a45",
        "border-strong": "#4a525e",
        "border-control": "#737c88",
        "border-focus": "#5b9bff"
      }
    },
    spacing: {
      "spacing-0": "0",
      "spacing-2": "2px",
      "spacing-4": "4px",
      "spacing-8": "8px",
      "spacing-12": "12px",
      "spacing-16": "16px",
      "spacing-20": "20px",
      "spacing-24": "24px",
      "spacing-32": "32px",
      "spacing-40": "40px",
      "spacing-48": "48px",
      "spacing-64": "64px"
    },
    radius: {
      "radius-none": "0",
      "radius-xs": "4px",
      "radius-sm": "6px",
      "radius-md": "10px",
      "radius-lg": "14px",
      "radius-xl": "20px",
      "radius-2xl": "28px",
      "radius-pill": "999px"
    },
    size: {
      "control-h-sm": "32px",
      "control-h-md": "44px",
      "control-h-lg": "52px",
      "tap-min-ios": "44px",
      "tap-min-android": "48px",
      "icon-sm": "16px",
      "icon-md": "20px",
      "icon-lg": "24px",
      "icon-xl": "28px",
      "choice-size": "20px",
      "avatar-sm": "28px",
      "avatar-md": "36px",
      "avatar-lg": "48px",
      "track-h": "6px",
      "slider-thumb": "24px",
      "tabbar-h": "56px",
      "hairline": "1px",
      "border-w-strong": "1.5px",
      "focus-ring-w": "2px",
      "focus-ring-offset": "2px",
      "content-max": "720px",
      "layout-max": "1120px"
    },
    opacity: {
      "opacity-disabled": "0.4",
      "opacity-pressed": "0.72",
      "opacity-hover-layer": "0.06",
      "opacity-selected-layer": "0.12"
    },
    type: {
      "display": { fontSize: "34px", lineHeight: "40px", fontWeight: 700, family: "display" },
      "title-1": { fontSize: "28px", lineHeight: "34px", fontWeight: 700, family: "display" },
      "title-2": { fontSize: "22px", lineHeight: "28px", fontWeight: 600, family: "display" },
      "title-3": { fontSize: "18px", lineHeight: "24px", fontWeight: 600, family: "sans" },
      "headline": { fontSize: "16px", lineHeight: "22px", fontWeight: 600, family: "sans" },
      "body": { fontSize: "16px", lineHeight: "24px", fontWeight: 400, family: "sans" },
      "body-strong": { fontSize: "16px", lineHeight: "24px", fontWeight: 600, family: "sans" },
      "callout": { fontSize: "15px", lineHeight: "22px", fontWeight: 400, family: "sans" },
      "subhead": { fontSize: "14px", lineHeight: "20px", fontWeight: 500, family: "sans" },
      "footnote": { fontSize: "13px", lineHeight: "18px", fontWeight: 400, family: "sans" },
      "caption": { fontSize: "12px", lineHeight: "16px", fontWeight: 400, family: "sans" },
      "label-lg": { fontSize: "16px", lineHeight: "20px", fontWeight: 600, family: "sans" },
      "label": { fontSize: "14px", lineHeight: "16px", fontWeight: 600, family: "sans" },
      "label-sm": { fontSize: "12px", lineHeight: "16px", fontWeight: 600, family: "sans" },
      "code": { fontSize: "13px", lineHeight: "20px", fontWeight: 400, family: "mono" }
    }
  };
  return __toCommonJS(iife_exports);
})();
