const state = {
  page: 1,
  pageSize: 20,
  total: 0,
  selectedActivityId: null,
  filters: {},
  requestedActivityId: null,
};

const ACTIVITY_OPERATOR_STORAGE_KEY = "bonusraders_admin_operator_defaults";
const lifecycleBadgeClassMap = {
  110: "badge-pending",
  120: "badge-ready",
  130: "badge-online",
  140: "badge-offline",
  150: "badge-invalid",
  190: "badge-invalid",
};

document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("filter-form").addEventListener("submit", handleApplyFilters);
  document.getElementById("clear-filter-btn").addEventListener("click", clearFilters);
  document.getElementById("refresh-list-btn").addEventListener("click", () => loadActivities());
  document.getElementById("prev-page-btn").addEventListener("click", () => changePage(-1));
  document.getElementById("next-page-btn").addEventListener("click", () => changePage(1));
  document.getElementById("review-form").addEventListener("submit", (event) => handleReview(event, true));
  document.querySelector('[data-action="invalid"]').addEventListener("click", (event) => handleReview(event, false));
  document.getElementById("publish-btn").addEventListener("click", handlePublish);
  document.getElementById("offline-btn").addEventListener("click", handleOffline);
  document.getElementById("dispatch-push-btn").addEventListener("click", handleDispatchPush);
  document.getElementById("reload-detail-btn").addEventListener("click", () => {
    if (state.selectedActivityId) loadActivityDetail(state.selectedActivityId);
  });
  hydrateManageDefaults();
  await loadActivities();
});

function hydrateManageDefaults() {
  const params = new URLSearchParams(window.location.search);
  state.requestedActivityId = Number(params.get("activity_id") || "") || null;
  ["keyword", "activity_type", "issuer_bank_code", "card_network_code", "event_type_code", "lifecycle_status", "verification_status", "created_by"].forEach((key) => {
    const value = params.get(key);
    if (!value) return;
    const element = document.querySelector(`#filter-form [name="${key}"]`);
    if (element) element.value = value;
  });
  const persisted = readPersistedOperatorDefaults();
  if (persisted.operator_user_id) document.getElementById("operator-user-id").value = persisted.operator_user_id;
  if (persisted.created_by && !document.querySelector('#filter-form [name="created_by"]').value) {
    document.querySelector('#filter-form [name="created_by"]').value = persisted.created_by;
  }
  const raw = Object.fromEntries(new FormData(document.getElementById("filter-form")).entries());
  state.pageSize = Number(raw.page_size || 20);
  state.filters = Object.fromEntries(Object.entries(raw).filter(([, value]) => value !== ""));
}

async function handleApplyFilters(event) {
  event.preventDefault();
  const raw = Object.fromEntries(new FormData(event.target).entries());
  state.page = 1;
  state.pageSize = Number(raw.page_size || 20);
  state.filters = Object.fromEntries(Object.entries(raw).filter(([, value]) => value !== ""));
  await loadActivities();
}

function clearFilters() {
  document.getElementById("filter-form").reset();
  state.page = 1;
  state.pageSize = 20;
  state.filters = {};
  state.requestedActivityId = null;
  loadActivities();
}

function changePage(delta) {
  const nextPage = state.page + delta;
  if (nextPage <= 0) return;
  const maxPage = Math.max(1, Math.ceil(state.total / state.pageSize));
  if (nextPage > maxPage) return;
  state.page = nextPage;
  loadActivities();
}

async function loadActivities() {
  const params = new URLSearchParams({
    ...state.filters,
    page: String(state.page),
    page_size: String(state.pageSize),
  });
  const response = await fetchJson(`/api/admin/activities?${params.toString()}`);
  const listRoot = document.getElementById("activity-list");
  if (!response.ok) {
    listRoot.innerHTML = `<div class="empty-state">${escapeHtml(response.error || "加载失败")}</div>`;
    return;
  }
  const { items, total, page, page_size } = response.data;
  state.total = total;
  state.page = page;
  state.pageSize = page_size;
  document.getElementById("list-summary").textContent = `共 ${total} 条活动`;
  renderFilterSummary();
  document.getElementById("page-indicator").textContent = `第 ${page} 页 / 共 ${Math.max(1, Math.ceil(total / page_size))} 页`;
  if (!items.length) {
    listRoot.innerHTML = `<div class="empty-state">当前没有符合条件的活动</div>`;
    hideActivityDetail();
    return;
  }
  listRoot.innerHTML = items.map((item) => `
    <article class="activity-card ${state.selectedActivityId === item.id ? "active" : ""}" data-id="${item.id}">
      <div class="activity-card-header">
        <div>
          <h4>${escapeHtml(item.title)}</h4>
          <p class="muted">${escapeHtml(item.summary || `${item.activity_type_label || item.activity_type} / ${item.event_type_label || "-"}`)}</p>
        </div>
        <span class="badge ${badgeClass(item.lifecycle_status)}">${escapeHtml(item.lifecycle_status_label)}</span>
      </div>
      <div class="activity-card-meta">
        <span>${escapeHtml(item.activity_type_label || item.activity_type)} / ${escapeHtml(item.issuer_bank_code)} / ${escapeHtml(item.card_network_code)}</span>
        <span>${escapeHtml(item.card_type_restriction_label)} / ${escapeHtml(item.card_level_requirement_label)}</span>
        <span>${escapeHtml(item.updated_at)}</span>
      </div>
    </article>
  `).join("");
  listRoot.querySelectorAll(".activity-card").forEach((card) => {
    card.addEventListener("click", () => selectActivity(Number(card.dataset.id)));
  });
  if (state.requestedActivityId && items.some((item) => item.id === state.requestedActivityId)) {
    const targetId = state.requestedActivityId;
    state.requestedActivityId = null;
    await selectActivity(targetId);
    return;
  }
  if (!state.selectedActivityId && items[0]) await selectActivity(items[0].id);
}

async function selectActivity(activityId) {
  state.selectedActivityId = activityId;
  document.querySelectorAll("#activity-list .activity-card").forEach((card) => {
    card.classList.toggle("active", Number(card.dataset.id) === activityId);
  });
  await loadActivityDetail(activityId);
}

async function loadActivityDetail(activityId) {
  const response = await fetchJson(`/api/admin/activities/${activityId}`);
  if (!response.ok) {
    setMessage("detail-message", response.error || "加载详情失败", true);
    return;
  }
  const activity = response.data;
  document.getElementById("empty-detail").classList.add("hidden");
  document.getElementById("activity-detail").classList.remove("hidden");
  document.getElementById("detail-title").textContent = activity.title;
  document.getElementById("detail-subtitle").textContent = `${activity.activity_type_label || activity.activity_type} / ${activity.issuer_bank_name || activity.issuer_bank_code} / ${activity.card_network_name || activity.card_network_code} / ${activity.event_type_label}`;
  document.getElementById("detail-source").textContent = [activity.source_type, activity.source_note, activity.source_url].filter(Boolean).join(" | ") || "-";
  document.getElementById("detail-card-rule").textContent = `${activity.card_type_restriction_label} / ${activity.card_level_requirement_label}`;
  document.getElementById("detail-time").textContent = `${activity.start_at} ~ ${activity.end_at}`;
  document.getElementById("detail-condition").textContent = activity.participation_condition || "-";
  document.getElementById("detail-reward").textContent = activity.reward_detail || "-";
  document.getElementById("detail-steps").textContent = activity.participation_steps || "-";
  document.getElementById("detail-risk").textContent = activity.risk_tip || "-";
  document.getElementById("detail-badges").innerHTML = `
    <span class="badge ${badgeClass(activity.lifecycle_status)}">${escapeHtml(activity.lifecycle_status_label)}</span>
    <span class="badge ${badgeClass(activity.lifecycle_status)}">${escapeHtml(activity.verification_status_label)}</span>
    <span class="badge ${badgeClass(activity.lifecycle_status)}">${escapeHtml(activity.urgency_level_label)}</span>
  `;
  const detailImage = document.getElementById("detail-image");
  if (activity.image_url) {
    detailImage.src = activity.image_url;
    detailImage.classList.remove("hidden");
  } else {
    detailImage.classList.add("hidden");
    detailImage.removeAttribute("src");
  }
  setMessage("detail-message", `活动 ID: ${activity.id}`);
}

function hideActivityDetail() {
  document.getElementById("empty-detail").classList.remove("hidden");
  document.getElementById("activity-detail").classList.add("hidden");
}

async function handleReview(event, isValid) {
  event.preventDefault();
  if (!state.selectedActivityId) return setMessage("detail-message", "请先选择活动", true);
  const formData = Object.fromEntries(new FormData(document.getElementById("review-form")).entries());
  const response = await fetchJson(`/api/admin/activities/${state.selectedActivityId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reviewed_by: formData.reviewed_by, review_note: formData.review_note, is_valid: isValid }),
  });
  if (!response.ok) return setMessage("detail-message", response.error || "核验失败", true);
  setMessage("detail-message", isValid ? "已标记为核验有效" : "已标记为无效活动");
  await loadActivities();
  await loadActivityDetail(state.selectedActivityId);
}

async function handlePublish() {
  if (!state.selectedActivityId) return setMessage("detail-message", "请先选择活动", true);
  const operatorUserId = document.getElementById("operator-user-id").value.trim();
  if (!operatorUserId) return setMessage("detail-message", "上线前请填写操作人", true);
  const response = await fetchJson(`/api/admin/activities/${state.selectedActivityId}/publish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator_user_id: operatorUserId }),
  });
  if (!response.ok) return setMessage("detail-message", response.error || "上线失败", true);
  persistOperatorDefaults(operatorUserId);
  setMessage("detail-message", "活动已上线");
  await loadActivities();
  await loadActivityDetail(state.selectedActivityId);
}

async function handleOffline() {
  if (!state.selectedActivityId) return setMessage("detail-message", "请先选择活动", true);
  const operatorUserId = document.getElementById("operator-user-id").value.trim();
  const reason = document.getElementById("offline-reason").value.trim();
  if (!operatorUserId) return setMessage("detail-message", "下线前请填写操作人", true);
  const response = await fetchJson(`/api/admin/activities/${state.selectedActivityId}/offline`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator_user_id: operatorUserId, reason }),
  });
  if (!response.ok) return setMessage("detail-message", response.error || "下线失败", true);
  persistOperatorDefaults(operatorUserId);
  setMessage("detail-message", "活动已下线");
  await loadActivities();
  await loadActivityDetail(state.selectedActivityId);
}

async function handleDispatchPush() {
  if (!state.selectedActivityId) return setMessage("detail-message", "请先选择活动", true);
  const response = await fetchJson("/api/admin/push-notifications/dispatch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ activity_id: state.selectedActivityId }),
  });
  if (!response.ok) return setMessage("detail-message", response.error || "推送失败", true);
  const { dispatched, skipped, failed } = response.data;
  setMessage("detail-message", `推送完成：已发送 ${dispatched}，跳过 ${skipped}，失败 ${failed}`);
}

function badgeClass(lifecycleStatus) {
  return lifecycleBadgeClassMap[lifecycleStatus] || "badge-offline";
}

function renderFilterSummary() {
  const summaryRoot = document.getElementById("filter-summary");
  const entries = Object.entries(state.filters).filter(([, value]) => value !== "");
  if (!entries.length && !state.requestedActivityId) {
    summaryRoot.textContent = "当前未设置筛选条件";
    return;
  }
  const chips = entries
    .map(([key, value]) => `${labelForFilterKey(key)}：${value}`)
    .concat(state.requestedActivityId ? [`活动 ID：${state.requestedActivityId}`] : []);
  summaryRoot.textContent = `当前筛选 ${chips.join(" / ")}`;
}

function labelForFilterKey(key) {
  const labels = {
    keyword: "关键词",
    issuer_bank_code: "银行",
    card_network_code: "卡组织",
    event_type_code: "活动类型",
    lifecycle_status: "生命周期",
    verification_status: "核验状态",
    created_by: "录入人",
    page_size: "分页",
  };
  return labels[key] || key;
}

function persistOperatorDefaults(operatorUserId) {
  localStorage.setItem(
    ACTIVITY_OPERATOR_STORAGE_KEY,
    JSON.stringify({
      operator_user_id: operatorUserId,
      created_by: document.querySelector('#filter-form [name="created_by"]').value || "",
    }),
  );
}

function readPersistedOperatorDefaults() {
  const raw = localStorage.getItem(ACTIVITY_OPERATOR_STORAGE_KEY);
  if (!raw) return {};
  try {
    return JSON.parse(raw);
  } catch (_error) {
    return {};
  }
}
