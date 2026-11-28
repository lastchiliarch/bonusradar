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
    // fetch 本身挂了（断网 / 服务重启 / 请求被中断），这里连状态码都没有。
    console.error("[fetchJson] 网络请求失败", url, error);
    return { ok: false, error: "网络连接失败，请稍后重试", networkError: true };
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

const regionCatalogState = { value: null, promise: null };

/** 省市码表（GB/T 2260 省 2 位 / 市 4 位）。接口只读，缓存一次即可。 */
async function loadRegionCatalog(force = false) {
  if (!force && regionCatalogState.value) return regionCatalogState.value;
  if (!force && regionCatalogState.promise) return regionCatalogState.promise;
  regionCatalogState.promise = fetchJson("/api/meta/regions")
    .then((response) => {
      if (!response.ok) throw new Error(response.error || "加载地区码表失败");
      regionCatalogState.value = response.data;
      regionCatalogState.promise = null;
      return response.data;
    })
    .catch((error) => {
      regionCatalogState.promise = null;
      throw error;
    });
  return regionCatalogState.promise;
}

/** 省级码 -> 省名；市级码没有省级归属时返回空串。 */
function regionProvinceOf(code) {
  const catalog = regionCatalogState.value;
  if (!code || !catalog) return "";
  if (catalog.cities?.[code]) return code;
  for (const [province, cities] of Object.entries(catalog.cities || {})) {
    if (cities.some((city) => city.code === code)) return province;
  }
  return "";
}

/** 填充省级下拉（DOM 元素版本，卡编辑器是动态插入的，不能按 id 找）。 */
function fillRegionProvinceSelect(select, provinceCode = "") {
  if (!select) return;
  const provinces = regionCatalogState.value?.provinces || [];
  select.innerHTML =
    '<option value="">不限 / 未填</option>' +
    provinces.map((item) => `<option value="${item.code}">${escapeHtml(item.label)}</option>`).join("");
  select.value = provinceCode || "";
}

/** 按当前省填充市级下拉，并恢复选中项。 */
function fillRegionCitySelect(select, provinceCode = "", cityCode = "") {
  if (!select) return;
  const cities = regionCatalogState.value?.cities?.[provinceCode] || [];
  select.innerHTML =
    '<option value="">不限 / 未填</option>' +
    cities.map((item) => `<option value="${item.code}">${escapeHtml(item.label)}</option>`).join("");
  select.value = cityCode || "";
}

/** 省变化时重置城市列表，避免「江苏省 + 郑州市」这种组合被提交。 */
function bindRegionPair(provinceSelect, citySelect) {
  if (!provinceSelect || !citySelect) return;
  provinceSelect.addEventListener("change", () => {
    fillRegionCitySelect(citySelect, provinceSelect.value, "");
  });
}

/** 提交值：优先市，其次省，都没有 = 清空（未填）。 */
function regionValueOf(provinceSelect, citySelect) {
  return (citySelect?.value || provinceSelect?.value || "").trim();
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

function userCardTypeOptions() {
  return [
    { code: "credit", label: "信用卡" },
    { code: "debit", label: "借记卡" },
  ];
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

const BEIJING_TIME_ZONE = "Asia/Shanghai";
const beijingDateFormatter = new Intl.DateTimeFormat("zh-CN", {
  timeZone: BEIJING_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function beijingParts(value) {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  const parts = Object.fromEntries(
    beijingDateFormatter.formatToParts(date).map((part) => [part.type, part.value]),
  );
  return {
    date: `${parts.year}-${parts.month}-${parts.day}`,
    time: `${parts.hour}:${parts.minute}`,
  };
}

// 北京时间，人类可读：2026-01-01 08:00
function formatBeijingDateTime(value) {
  const parts = beijingParts(value);
  return parts ? `${parts.date} ${parts.time}` : "-";
}

// 北京时间，只到天：2026-01-01
function formatBeijingDate(value) {
  const parts = beijingParts(value);
  return parts ? parts.date : "-";
}

function formatBeijingRange(startAt, endAt) {
  const start = beijingParts(startAt);
  const end = beijingParts(endAt);
  if (!start && !end) return "-";
  const left = start ? `${start.date} ${start.time}` : "不限";
  const right = end ? `${end.date} ${end.time}` : "不限";
  return `${left} 至 ${right}（北京时间）`;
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
  fetchJson("/api/account/profile").then((response) => {
    btn.style.display = response.ok ? "none" : "";
  });
});
