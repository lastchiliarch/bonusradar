const fs = require("fs");
const path = require("path");
const vm = require("vm");

class FakeClassList {
  constructor() {
    this.names = new Set();
  }

  add(...names) {
    names.forEach((name) => this.names.add(name));
  }

  remove(...names) {
    names.forEach((name) => this.names.delete(name));
  }

  toggle(name, force) {
    if (force === undefined) {
      if (this.names.has(name)) {
        this.names.delete(name);
        return false;
      }
      this.names.add(name);
      return true;
    }
    if (force) {
      this.names.add(name);
      return true;
    }
    this.names.delete(name);
    return false;
  }
}

class FakeElement {
  constructor(id) {
    this.id = id;
    this.value = "";
    this.textContent = "";
    this.href = "";
    this.className = "";
    this.style = {};
    this.listeners = new Map();
    this.classList = new FakeClassList();
    this._formData = [];
  }

  addEventListener(type, handler) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(handler);
  }

  async dispatch(type, event = {}) {
    const handlers = this.listeners.get(type) || [];
    for (const handler of handlers) {
      await handler(event);
    }
  }
}

class FakeDocument {
  constructor(elements) {
    this.elements = elements;
    this.listeners = new Map();
  }

  addEventListener(type, handler) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(handler);
  }

  getElementById(id) {
    return this.elements[id] || null;
  }

  async dispatch(type) {
    const handlers = this.listeners.get(type) || [];
    for (const handler of handlers) {
      await handler();
    }
  }
}

class FakeHeaders {
  constructor(values) {
    this.values = values;
  }

  get(name) {
    return this.values[name] || this.values[name.toLowerCase()] || null;
  }
}

class FakeResponse {
  constructor(body, { ok = true, status = 200, contentType = "application/json" } = {}) {
    this._body = body;
    this.ok = ok;
    this.status = status;
    this.headers = new FakeHeaders({ "Content-Type": contentType });
  }

  async json() {
    return this._body;
  }

  async text() {
    return typeof this._body === "string" ? this._body : JSON.stringify(this._body);
  }
}

class FakeFormData {
  constructor(form) {
    this.entriesList = form._formData || [];
  }

  entries() {
    return this.entriesList[Symbol.iterator]();
  }
}

function createStorage() {
  const values = new Map();
  return {
    getItem(key) {
      return values.has(key) ? values.get(key) : null;
    },
    setItem(key, value) {
      values.set(key, String(value));
    },
    removeItem(key) {
      values.delete(key);
    },
  };
}

async function main() {
  const registerPageIds = [
    "nav-login-btn",
    "register-request-form",
    "magic-link-request-form",
    "register-verify-form",
    "resend-register-code-btn",
    "fill-last-email-btn",
    "back-to-email-btn",
    "register-email-input",
    "magic-link-email-input",
    "register-verify-email-input",
    "register-target-email",
    "register-request-message",
    "register-verify-message",
    "magic-link-request-message",
    "magic-link-badge",
    "magic-link-debug-link",
    "register-request-badge",
    "register-verify-badge",
    "go-next-link",
    "go-account-link",
    "register-stage-email",
    "register-stage-code",
    "register-stage-success",
    "step-email",
    "step-code",
    "step-success",
  ];

  const elements = Object.fromEntries(registerPageIds.map((id) => [id, new FakeElement(id)]));
  elements["magic-link-request-form"]._formData = [["email", "lastchiliarch@163.com"]];

  const fetchCalls = [];
  const document = new FakeDocument(elements);
  const windowObj = {
    location: {
      pathname: "/register",
      search: "?email=lastchiliarch%40163.com",
    },
  };

  const context = vm.createContext({
    window: windowObj,
    document,
    localStorage: createStorage(),
    console,
    URLSearchParams,
    FormData: FakeFormData,
    fetch: async (url, options = {}) => {
      fetchCalls.push({ url, options });
      if (url === "/api/auth/email-link/request") {
        return new FakeResponse({ ok: true, message: "magic link sent" });
      }
      throw new Error(`Unexpected fetch: ${url}`);
    },
    setTimeout,
    clearTimeout,
  });
  context.globalThis = context;

  const adminCommon = fs.readFileSync(path.join(__dirname, "..", "app", "static", "admin-common.js"), "utf-8");
  const registerJs = fs.readFileSync(path.join(__dirname, "..", "app", "static", "register.js"), "utf-8");

  vm.runInContext(adminCommon, context, { filename: "admin-common.js" });
  vm.runInContext(registerJs, context, { filename: "register.js" });

  await document.dispatch("DOMContentLoaded");

  let prevented = false;
  await elements["magic-link-request-form"].dispatch("submit", {
    target: elements["magic-link-request-form"],
    preventDefault() {
      prevented = true;
    },
  });

  if (!prevented) {
    throw new Error("magic link submit should prevent default browser navigation");
  }

  const meCalls = fetchCalls.filter((call) => call.url === "/api/auth/me");
  if (meCalls.length !== 0) {
    throw new Error(`register page should not probe /api/auth/me, got ${meCalls.length} calls`);
  }

  const magicLinkCalls = fetchCalls.filter((call) => call.url === "/api/auth/email-link/request");
  if (magicLinkCalls.length !== 1) {
    throw new Error(`expected one magic link request, got ${magicLinkCalls.length}`);
  }

  const payload = JSON.parse(magicLinkCalls[0].options.body);
  if (payload.email !== "lastchiliarch@163.com") {
    throw new Error(`unexpected magic link email payload: ${magicLinkCalls[0].options.body}`);
  }

  if (elements["magic-link-request-message"].textContent !== "登录链接已发送，请去邮箱点击") {
    throw new Error(`unexpected success message: ${elements["magic-link-request-message"].textContent}`);
  }

  console.log("register page runtime check passed");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
