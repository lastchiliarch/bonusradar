const ACCOUNT_STORAGE_KEY = "bonusraders_account_context";
function readStoredAccountContext() {
  const raw = localStorage.getItem(ACCOUNT_STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (_error) {
    return null;
  }
}

async function fetchJson(url, options) {
  try {
    const response = await fetch(url, options);
    const contentType = response.headers.get("Content-Type", "");
    const data = contentType.includes("application/json") ? await response.json() : await response.text();
    return {
      ok: response.ok,
      data: typeof data === "string" ? { raw: data } : data,
      error: typeof data === "string" ? data : data.error,
    };
  } catch (error) {
    return { ok: false, error: error.message || "请求失败" };
  }
}

const userCardMetadataState = { value: null, promise: null };

function setMessage(elementId, message, isError = false) {
  const element = document.getElementById(elementId);
  if (!element) return;
  element.textContent = message;
  element.style.color = isError ? "var(--danger)" : "var(--muted)";
}

function fillSelect(elementId, options, placeholder, defaultValue = "", includeCode = true) {
  const select = document.getElementById(elementId);
  if (!select) return;
  select.innerHTML = "";
  if (placeholder) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = placeholder;
    select.appendChild(option);
  }
  options.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.code;
    option.textContent = includeCode ? `${item.label} (${item.code})` : item.label;
    if (item.code === defaultValue) {
      option.selected = true;
    }
    select.appendChild(option);
  });
}

async function loadUserCardMetadata(force = false) {
  if (!force && userCardMetadataState.value) return userCardMetadataState.value;
  if (!force && userCardMetadataState.promise) return userCardMetadataState.promise;
  userCardMetadataState.promise = fetchJson("/api/meta/user-card-options").then((response) => {
    if (!response.ok) {
      throw new Error(response.error || "加载用户卡元数据失败");
    }
    userCardMetadataState.value = response.data;
    userCardMetadataState.promise = null;
    return response.data;
  }).catch((error) => {
    userCardMetadataState.promise = null;
    throw error;
  });
  return userCardMetadataState.promise;
}

function findOptionLabel(options, code, fallback = "-") {
  if (!code) return fallback;
  const matched = (options || []).find((item) => item.code === code);
  return matched ? matched.label : code;
}

function findUserCardLevelLabel(metadata, networkCode, levelCode, fallback = "-") {
  if (!levelCode) return fallback;
  const options = metadata?.levels_by_network?.[networkCode] || [];
  const matched = options.find((item) => item.code === levelCode);
  return matched ? matched.label : levelCode;
}

function userCardTypeOptions() {
  return [
    { code: "credit", label: "信用卡" },
    { code: "debit", label: "借记卡" },
  ];
}

function productOptionsForBank(metadata, issuerBankCode) {
  const products = metadata?.products || [];
  if (!issuerBankCode) return products;
  return products.filter((item) => item.issuer_bank_code === issuerBankCode);
}

function levelOptionsForNetwork(metadata, networkCode) {
  return metadata?.levels_by_network?.[networkCode] || [];
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatEstimatedValue(amount) {
  if (amount == null || amount === "") return "-";
  const numeric = Number(amount);
  if (Number.isNaN(numeric)) return "-";
  return `预估 ¥${numeric.toFixed(numeric % 1 === 0 ? 0 : 2)}`;
}

function normalizeBasicPayload(formData) {
  const raw = Object.fromEntries(formData.entries());
  return Object.fromEntries(
    Object.entries(raw)
      .filter(([, value]) => value !== "")
      .map(([key, value]) => [key, value.trim()]),
  );
}

function normalizeActivityPayload(formData) {
  const raw = Object.fromEntries(formData.entries());
  const normalized = {};
  Object.entries(raw).forEach(([key, value]) => {
    if (value === "" || key === "image_file") return;
    if (key === "start_at" || key === "end_at") {
      normalized[key] = new Date(value).toISOString();
      return;
    }
    if (key === "value_score") {
      normalized[key] = Number(value);
      return;
    }
    if (key === "estimated_value_amount") {
      normalized[key] = Number(value);
      return;
    }
    if (key === "claim_delay_days") {
      normalized[key] = Number(value);
      return;
    }
    if (key === "claim_reminder_enabled") {
      normalized[key] = value === "on" || value === "true";
      return;
    }
    normalized[key] = value.trim();
  });
  return normalized;
}

function toDatetimeLocalValue(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (part) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function applyActivityDraft(formElement, parsedFields) {
  if (!formElement || !parsedFields) return;
  Object.entries(parsedFields).forEach(([key, value]) => {
    if (value == null || value === "") return;
    const field = formElement.elements.namedItem(key);
    if (!field) return;
    if (field instanceof RadioNodeList) return;
    if (field.type === "checkbox") {
      field.checked = Boolean(value);
      return;
    }
    if (field.type === "datetime-local") {
      field.value = toDatetimeLocalValue(value);
      return;
    }
    field.value = String(value);
  });
}

function getQueryParam(name) {
  return new URLSearchParams(window.location.search).get(name) || "";
}

document.addEventListener("DOMContentLoaded", () => {
  const btn = document.getElementById("nav-login-btn");
  if (!btn) return;
  if (window.location.pathname === "/register") return;
  // Optimistic hide from localStorage to avoid flash
  const stored = readStoredAccountContext();
  if (stored?.status_label === "active") btn.style.display = "none";
  // Confirm with server
  fetchJson("/api/auth/me").then((response) => {
    btn.style.display = response.ok ? "none" : "";
  });
});
