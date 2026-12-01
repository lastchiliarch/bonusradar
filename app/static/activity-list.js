const activityListState = {
  page: 1,
  pageSize: 10,
  total: 0,
  currentAccount: null,
};

document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("public-activity-filter-form").addEventListener("submit", handleApplyFilters);
  document.getElementById("public-activity-clear-btn").addEventListener("click", clearFilters);
  document.getElementById("public-activity-prev-btn").addEventListener("click", () => changePage(-1));
  document.getElementById("public-activity-next-btn").addEventListener("click", () => changePage(1));
  hydrateFiltersFromQuery();
  activityListState.currentAccount = await loadCurrentAccount();
  await loadActivities();
});

async function handleApplyFilters(event) {
  event.preventDefault();
  // 改筛选条件必须回到第 1 页：否则会带着旧的 page=2/3 去查只有一页的结果，
  // 后端返回空列表，页面显示成「没有符合条件的活动」，看起来像搜不到。
  activityListState.page = 1;
  syncQueryFromForm();
  await loadActivities();
}

function clearFilters() {
  document.getElementById("public-activity-filter-form").reset();
  activityListState.page = 1;
  syncQueryFromForm();
  loadActivities();
}

function hydrateFiltersFromQuery() {
  const params = new URLSearchParams(window.location.search);
  activityListState.page = Number(params.get("page") || "1") || 1;
  ["keyword", "issuer_bank_code", "card_network_code"].forEach((key) => {
    const value = params.get(key);
    if (!value) return;
    const input = document.querySelector(`#public-activity-filter-form [name="${key}"]`);
    if (input) input.value = value;
  });
}

function syncQueryFromForm() {
  const formValues = Object.fromEntries(new FormData(document.getElementById("public-activity-filter-form")).entries());
  const query = new URLSearchParams();
  Object.entries(formValues).forEach(([key, value]) => {
    if (value) query.set(key, value);
  });
  if (activityListState.page > 1) query.set("page", String(activityListState.page));
  const nextUrl = query.toString() ? `/activities?${query.toString()}` : "/activities";
  window.history.replaceState({}, "", nextUrl);
}

async function loadActivities() {
  const params = new URLSearchParams(window.location.search);
  params.set("page", String(activityListState.page));
  params.set("page_size", String(activityListState.pageSize));
  const response = await fetchJson(`/api/activities?${params.toString()}`);
  const listRoot = document.getElementById("public-activity-list");
  const summaryRoot = document.getElementById("public-activity-summary");
  const filterSummaryRoot = document.getElementById("public-activity-filter-summary");
  if (!response.ok) {
    summaryRoot.textContent = "";
    filterSummaryRoot.textContent = "";
    listRoot.innerHTML = `<div class="empty-state">${escapeHtml(response.error || "活动加载失败")}</div>`;
    return;
  }
  const items = response.data.items || [];
  const total = response.data.total || 0;
  // 页码超出范围（比如换了筛选条件、或数据变少）：自动回到第 1 页，不要显示空态
  if (!items.length && total > 0 && activityListState.page > 1) {
    activityListState.page = 1;
    syncQueryFromForm();
    await loadActivities();
    return;
  }
  activityListState.total = total;
  summaryRoot.innerHTML = items.length
    ? `<span class="summary-chip">已上线活动 ${response.data.total} 条</span><span class="summary-chip subtle">当前页 ${response.data.page || activityListState.page}</span>`
    : `<span class="summary-chip subtle">当前没有符合条件的活动</span>`;
  renderFilterSummary();
  renderPagination(response.data.page || activityListState.page, response.data.page_size || activityListState.pageSize, response.data.total || 0);
  if (!items.length) {
    listRoot.innerHTML = `
      <div class="empty-state public-empty-state">
        <strong>这组条件下还没有找到活动</strong>
        <p>可以换个关键词、银行或卡组织试试，也可以先去浏览全部公开活动。</p>
        <div class="form-actions top-gap">
          <a class="ghost-button" href="/activities">查看全部活动</a>
          <a class="primary-button" href="/register">登录后继续看</a>
        </div>
      </div>
    `;
    return;
  }
  listRoot.innerHTML = items.map((activity) => `
    <article class="activity-card public-activity-card">
      <div class="activity-card-header">
        <div class="activity-card-copy">
          <p class="activity-card-kicker">${escapeHtml(activity.event_type_label || "公开活动")}</p>
          <div class="activity-card-title-row">
            <h4>${escapeHtml(activity.title)}</h4>
            ${renderEstimatedValueBadge(activity.estimated_value_amount)}
          </div>
          <p class="muted activity-card-summary">${escapeHtml(activity.summary || activity.event_type_label || "-")}</p>
        </div>
        <span class="badge badge-online">${escapeHtml(activity.lifecycle_status_label || "已上线")}</span>
      </div>
      <div class="activity-card-meta">
        <span class="meta-pill">${escapeHtml(activity.issuer_bank_name || activity.issuer_bank_code || "-")}</span>
        <span class="meta-pill">${escapeHtml(formatBeijingDate(activity.start_at))} 起</span>
        <span class="meta-pill">收录 ${escapeHtml(formatBeijingDateTime(activity.created_at))}</span>
        ${activity.need_location_change ? '<span class="meta-pill">可改定位</span>' : ""}
      </div>
      <div class="activity-card-actions top-gap">
        <a class="primary-button" href="${buildActivityDetailLink(activity.id)}">查看活动详情</a>
        ${buildSecondaryAction(activity)}
      </div>
    </article>
  `).join("");
}

async function loadCurrentAccount() {
  const response = await fetchJson("/api/account/profile");
  if (response.ok && response.data?.status_label === "active" && response.data?.user_uid) {
    return response.data;
  }
  return null;
}

function buildSecondaryAction(activity) {
  if (activityListState.currentAccount?.email) {
    return `<a class="ghost-button" href="${buildActivityDetailLink(activity.id)}">已登录，直接查看详情</a>`;
  }
  return `<a class="ghost-button" href="/register?next=${encodeURIComponent(buildActivityDetailLink(activity.id))}">登录后看完整内容</a>`;
}

function buildActivityDetailLink(activityId) {
  return `/activities/${activityId}`;
}

function renderEstimatedValueBadge(amount) {
  if (amount === null || amount === undefined || amount === "") {
    return "";
  }
  return `<span class="value-badge">${escapeHtml(formatEstimatedValue(amount))}</span>`;
}

function renderFilterSummary() {
  const params = new URLSearchParams(window.location.search);
  const parts = [];
  ["keyword", "issuer_bank_code", "card_network_code"].forEach((key) => {
    const value = params.get(key);
    if (!value) return;
    parts.push(`${labelForFilter(key)}：${value}`);
  });
  document.getElementById("public-activity-filter-summary").textContent = parts.length
    ? `当前筛选 ${parts.join(" / ")}`
    : "当前未设置筛选条件";
}

function renderPagination(page, pageSize, total) {
  activityListState.page = page;
  activityListState.pageSize = pageSize;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  document.getElementById("public-activity-page-indicator").textContent = `第 ${page} 页 / 共 ${totalPages} 页`;
  document.getElementById("public-activity-prev-btn").disabled = page <= 1;
  document.getElementById("public-activity-next-btn").disabled = page >= totalPages;
}

function changePage(delta) {
  const totalPages = Math.max(1, Math.ceil(activityListState.total / activityListState.pageSize));
  const nextPage = activityListState.page + delta;
  if (nextPage < 1 || nextPage > totalPages) return;
  activityListState.page = nextPage;
  syncQueryFromForm();
  loadActivities();
}

function labelForFilter(key) {
  const labels = {
    keyword: "关键词",
    issuer_bank_code: "银行",
    card_network_code: "卡组织",
  };
  return labels[key] || key;
}
