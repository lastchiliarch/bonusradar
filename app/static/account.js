const ACCOUNT_PAGE_STORAGE_KEY = "bonusraders_account_context";
const accountState = {
  profile: null,
  cards: [],
  editingCardId: null,
};

const indexMatchState = {
  items: [],
  cursor: null,
  keyword: "",
  loading: false,
  ready: true,
};

document.addEventListener("DOMContentLoaded", () => {
  void initializeAccountPage();
});

async function initializeAccountPage() {
  bindAccountEvents();
  await loadRegionCatalog().catch(() => null);
  void hydrateAccountIdentity();
}

function bindAccountEvents() {
  document.getElementById("logout-account-btn").addEventListener("click", handleLogout);
  document.getElementById("request-email-change-form").addEventListener("submit", handleRequestEmailChange);
  document.getElementById("confirm-email-change-form").addEventListener("submit", handleConfirmEmailChange);
  document.getElementById("push-preference-form").addEventListener("submit", handleUpdatePushPreference);
  document.getElementById("account-region-form").addEventListener("submit", handleUpdateRegion);
  bindRegionPair(
    document.getElementById("account-region-province"),
    document.getElementById("account-region-city")
  );
  document.getElementById("index-match-filter-form").addEventListener("submit", (event) => {
    event.preventDefault();
    indexMatchState.keyword = document.getElementById("index-match-keyword").value.trim();
    void loadIndexMatches({ reset: true });
  });
  document.getElementById("index-match-more").addEventListener("click", () => {
    void loadIndexMatches({ reset: false });
  });
}

async function hydrateAccountIdentity() {
  await loadProfileForCurrentSession();
}

async function loadProfileForCurrentSession() {
  const response = await fetchJson("/api/account/profile");
  if (!response.ok) {
    setMessage("account-profile-message", "当前没有登录态，请先登录", true);
    return;
  }
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  await loadMyCards();
  await loadIndexMatches({ reset: true });
  setMessage("account-profile-message", `已登录：${response.data.username || response.data.user_uid}`);
}

async function handleRequestEmailChange(event) {
  event.preventDefault();
  const userId = currentUserId();
  if (!userId) return setMessage("request-email-change-message", "请先加载账户资料", true);
  const email = document.getElementById("account-new-email-input").value.trim();
  const response = await fetchJson("/api/account/email/request-bind", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, email }),
  });
  if (!response.ok) {
    const suggestion = response.data?.suggestion ? `，建议：${response.data.suggestion}` : "";
    return setMessage("request-email-change-message", `${response.error || "发送验证码失败"}${suggestion}`, true);
  }
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  document.getElementById("confirm-email-input").value = email;
  setMessage("request-email-change-message", "验证码已发送到该邮箱");
}

async function handleConfirmEmailChange(event) {
  event.preventDefault();
  const userId = currentUserId();
  if (!userId) return setMessage("confirm-email-change-message", "请先加载账户资料", true);
  const email = document.getElementById("confirm-email-input").value.trim();
  const code = document.getElementById("confirm-email-code-input").value.trim();
  const response = await fetchJson("/api/account/email/confirm-bind", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, email, code }),
  });
  if (!response.ok) return setMessage("confirm-email-change-message", response.error || "确认绑定失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("confirm-email-change-message", "邮箱绑定成功");
}

async function handleUpdateRegion(event) {
  event.preventDefault();
  const userId = currentUserId();
  if (!userId) return setMessage("account-region-message", "请先加载账户资料", true);
  const provinceCode = document.getElementById("account-region-province").value;
  const cityCode = document.getElementById("account-region-city").value;
  const response = await fetchJson("/api/account/region", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      user_id: userId,
      province_code: provinceCode || null,
      city_code: cityCode || null,
    }),
  });
  if (!response.ok) return setMessage("account-region-message", response.error || "保存地区失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  const label = [response.data.province_code, response.data.city_code].filter(Boolean).join(" / ");
  setMessage("account-region-message", label ? `已保存：${label}` : "已清空地区，匹配会放宽并标注");
  await loadIndexMatches({ reset: true });
}

async function handleUpdatePushPreference(event) {
  event.preventDefault();
  const userId = currentUserId();
  if (!userId) return setMessage("push-preference-message", "请先加载账户资料", true);
  const pushEmailEnabled = document.getElementById("push-email-enabled-select").value === "true";
  const rawMinValue = document.getElementById("push-min-value-amount-input").value.trim();
  const response = await fetchJson("/api/account/push-preferences", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      user_id: userId,
      push_email_enabled: pushEmailEnabled,
      push_min_value_amount: rawMinValue === "" ? null : Number(rawMinValue),
    }),
  });
  if (!response.ok) return setMessage("push-preference-message", response.error || "保存通知设置失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("push-preference-message", "通知设置已保存");
}

function renderAccountProfile(account) {
  document.getElementById("account-email-value").textContent = account.email || "-";
  document.getElementById("account-pending-email-value").textContent = account.pending_email || "-";
  document.getElementById("account-email-verified-value").textContent = account.email_verified ? "已验证" : "未验证";
  document.getElementById("account-push-value").textContent = account.push_email_enabled ? "已开启" : "已关闭";
  document.getElementById("push-email-enabled-select").value = String(Boolean(account.push_email_enabled));
  document.getElementById("push-min-value-amount-input").value =
    account.push_min_value_amount == null ? "" : String(account.push_min_value_amount);

  const regionProvince = document.getElementById("account-region-province");
  const regionCity = document.getElementById("account-region-city");
  fillRegionProvinceSelect(regionProvince, account.province_code || "");
  fillRegionCitySelect(regionCity, account.province_code || "", account.city_code || "");

  const badge = document.getElementById("account-status-badge");
  const activeCard = document.getElementById("account-active-card");
  const addCardLink = document.getElementById("account-add-card-link");
  const filterActivityLink = document.getElementById("account-filter-activity-link");
  badge.textContent = account.status_label || "未知";
  badge.className = `badge ${badgeClassForStatus(account.status_label)}`;
  addCardLink.href = "/cards/new";
  filterActivityLink.href = buildActivityManageLink();
  if (account.status_label === "active") {
    activeCard.classList.remove("hidden");
  } else {
    activeCard.classList.add("hidden");
  }
}

async function handleLogout() {
  const response = await fetchJson("/api/auth/logout", {
    method: "POST",
  });
  if (!response.ok) return setMessage("account-profile-message", response.error || "退出失败", true);
  accountState.profile = null;
  accountState.cards = [];
  accountState.editingCardId = null;
  localStorage.removeItem(ACCOUNT_PAGE_STORAGE_KEY);
  document.getElementById("account-status-badge").textContent = "未登录";
  document.getElementById("account-status-badge").className = "badge badge-offline";
  document.getElementById("account-active-card").classList.add("hidden");
  renderCardList([]);
  renderActivitySummary([]);
  indexMatchState.items = [];
  indexMatchState.cursor = null;
  renderIndexMatches();
  setMessage("account-profile-message", "已退出登录");
}

async function loadMyCards() {
  const url = "/api/user/cards";
  const response = await fetchJson(url);
  if (!response.ok) {
    accountState.cards = [];
    renderCardList([]);
    renderActivitySummary([]);
    return;
  }
  const cards = response.data.items || [];
  accountState.cards = cards;
  renderCardList(cards);
  renderActivitySummary(cards);
}

async function loadIndexMatches({ reset }) {
  const status = document.getElementById("index-match-status");
  const moreButton = document.getElementById("index-match-more");
  if (indexMatchState.loading) return;
  indexMatchState.loading = true;
  if (reset) {
    indexMatchState.items = [];
    indexMatchState.cursor = null;
    status.textContent = "加载中…";
  }
  const params = new URLSearchParams();
  if (indexMatchState.keyword) params.set("keyword", indexMatchState.keyword);
  if (!reset && indexMatchState.cursor) params.set("cursor", indexMatchState.cursor);
  params.set("page_size", "10");
  const response = await fetchJson(`/api/activity-index/matches?${params.toString()}`);
  indexMatchState.loading = false;
  if (!response.ok) {
    // 索引未就绪是 503，不能当成「没有活动」展示
    indexMatchState.ready = false;
    status.textContent = response.data?.error || response.error || "索引未就绪";
    renderIndexMatches();
    moreButton.classList.add("hidden");
    return;
  }
  indexMatchState.ready = true;
  indexMatchState.items = reset
    ? response.data.items || []
    : indexMatchState.items.concat(response.data.items || []);
  indexMatchState.cursor = response.data.next_cursor || null;
  const total = response.data.total || 0;
  status.textContent = total
    ? `共 ${total} 个活动，已展示 ${indexMatchState.items.length} 个（索引构建于 ${formatBeijingDateTime(
        new Date((response.data.index_built_at || 0) * 1000).toISOString()
      )}）`
    : accountState.cards.length
      ? "当前没有匹配到的活动"
      : "还没有录入卡片，先添加一张卡再回来看匹配结果";
  moreButton.classList.toggle("hidden", !indexMatchState.cursor);
  renderIndexMatches();
}

function renderIndexMatches() {
  const listRoot = document.getElementById("index-match-list");
  if (!indexMatchState.ready) {
    listRoot.innerHTML = "";
    return;
  }
  if (!indexMatchState.items.length) {
    listRoot.innerHTML = "";
    return;
  }
  listRoot.innerHTML = indexMatchState.items
    .map((item) => {
      const cards = (item.matched_cards || []).map((card) => escapeHtml(card.card_name)).join("、") || "-";
      const tiers = (item.tiers || [])
        .map(
          (tier) =>
            `<span>满 ${formatAmount(tier.threshold_amount)} 减 ${formatAmount(tier.discount_amount)}</span>`
        )
        .join("");
      const warnings = (item.warnings || [])
        .map((warning) => `<span class="badge badge-pending">${escapeHtml(warning)}</span>`)
        .join(" ");
      const reasonLabels = {
        region_missing: "未填所在地区",
        issue_region_missing: "未填发卡地",
      };
      const reasons = (item.confidence_reasons || []).map((reason) => reasonLabels[reason] || reason);
      const degraded =
        item.confidence === "degraded"
          ? `<span class="badge badge-pending">${escapeHtml(
              (reasons.join("，") || "资料不全") + "，已放宽匹配"
            )}</span>`
          : "";
      return `
        <article class="activity-card">
          <div class="activity-card-header">
            <div>
              <h4>${escapeHtml(item.title)}</h4>
              <p class="muted">命中卡片：${cards}</p>
            </div>
            <span class="badge badge-ready">月约 ${formatAmount(item.monthly_value)} 元</span>
          </div>
          <div class="activity-card-meta">
            <span>年化约 ${formatAmount(item.annual_value)} 元</span>
            <span>${escapeHtml(item.frequency || "")} × ${item.max_times || 1}</span>
            ${item.value_score ? `<span>价值分 ${item.value_score}/9</span>` : ""}
            ${item.discount_max && item.discount_max > item.discount_amount
              ? `<span>最高可减 ${formatAmount(item.discount_max)}</span>`
              : ""}
          </div>
          <div class="activity-card-meta">${tiers}</div>
          <div class="activity-card-meta">${degraded}${warnings}</div>
          ${item.detail ? `<p class="muted">${escapeHtml(item.detail)}</p>` : ""}
          <div class="activity-card-actions top-gap">
            <a class="primary-button" href="/activities/${encodeURIComponent(item.activity_id)}">查看活动详情</a>
          </div>
        </article>
      `;
    })
    .join("");
}

function formatAmount(value) {
  const number = Number(value || 0);
  return Number.isInteger(number) ? String(number) : number.toFixed(2);
}

function renderCardList(cards) {
  const emptyState = document.getElementById("account-card-empty");
  const listRoot = document.getElementById("account-card-list");
  if (!cards.length) {
    emptyState.classList.remove("hidden");
    listRoot.innerHTML = "";
    return;
  }
  emptyState.classList.add("hidden");
  listRoot.innerHTML = cards.map((card) => `
    <article class="activity-card">
      <div class="activity-card-header">
        <div>
          <h4>${escapeHtml(cardTitle(card))}</h4>
          <p class="muted">${escapeHtml(card.issuer_name || card.issuer_code || "-")} / ${escapeHtml(card.network_label || card.network_code || "-")}</p>
        </div>
        <span class="badge badge-ready">${escapeHtml(card.level_label || card.type_label || "已录入")}</span>
      </div>
      <div class="activity-card-meta">
        <span>${escapeHtml(cardPublicLabel(card))}</span>
        <span>更新于 ${escapeHtml(formatBeijingDateTime(card.updated_at))}</span>
      </div>
      <div class="activity-card-actions top-gap">
        <a class="ghost-button" href="${buildActivityManageLink(card)}">按这张卡筛活动</a>
        <button class="ghost-button account-card-edit-btn" type="button" data-card-id="${card.id}">编辑</button>
        <button class="danger-button account-card-delete-btn" type="button" data-card-id="${card.id}">删除</button>
      </div>
      <div id="account-card-editor-${card.id}" class="top-gap ${accountState.editingCardId === card.id ? "" : "hidden"}">
        ${renderCardEditor(card)}
      </div>
    </article>
  `).join("");
  bindCardActionEvents();
  fillCardRegionSelects(cards);
}

/** 卡编辑器的省/市下拉要按这张卡已有的 issue_region 预填。 */
function fillCardRegionSelects(cards) {
  cards.forEach((card) => {
    const provinceSelect = document.querySelector(`[data-region-province="${card.id}"]`);
    const citySelect = document.querySelector(`[data-region-city="${card.id}"]`);
    if (!provinceSelect || !citySelect) return;
    const code = card.issue_region || "";
    const province = regionProvinceOf(code) || (code.length === 2 ? code : "");
    const city = code.length === 4 ? code : "";
    fillRegionProvinceSelect(provinceSelect, province);
    fillRegionCitySelect(citySelect, province, city);
    bindRegionPair(provinceSelect, citySelect);
  });
}

function renderActivitySummary(cards) {
  const copy = document.getElementById("account-activity-summary-copy");
  if (!cards.length) {
    copy.textContent = "你还没有录入卡片，建议先添加第一张卡，再去公开活动列表挑适合自己的活动。";
    return;
  }
  copy.textContent = `你已经录入了 ${cards.length} 张卡，可以直接去公开活动列表继续筛活动，也可以从下面某张卡开始看更相关的活动。`;
}

function buildActivityManageLink(card) {
  const params = new URLSearchParams();
  if (card?.issuer_code) params.set("issuer_bank_code", card.issuer_code);
  if (card?.network_code) params.set("card_network_code", card.network_code);
  const query = params.toString();
  return query ? `/activities?${query}` : "/activities";
}

function cardTitle(card) {
  return card.nickname || card.alias || card.product_name || card.product_code || "未命名卡片";
}

function cardPublicLabel(card) {
  return card.alias || card.product_name || card.product_code || "-";
}

function renderCardEditor(card) {
  const placeholder = card.alias || card.product_name || "例如：主力卡";
  return `
    <form class="form-grid account-card-edit-form" data-card-id="${card.id}">
      <label class="full-width">
        <span>昵称（只有你自己看得到）</span>
        <input name="nickname" maxlength="40" value="${escapeHtml(card.nickname || "")}" placeholder="${escapeHtml(placeholder)}" />
      </label>
      <label>
        <span>发卡地 · 省（选填）</span>
        <select name="issue_region_province" data-region-province="${card.id}"></select>
      </label>
      <label>
        <span>发卡地 · 市（选填）</span>
        <select name="issue_region_city" data-region-city="${card.id}"></select>
      </label>
      <p class="muted full-width">
        卡产品、发卡行、卡组织、卡等级都来自我们的卡目录，不在这里修改。换卡请先删除再重新添加。
        发卡地决定「分行专属活动」是否命中；不填时不限制发卡地，结果会标注为置信度降级。
      </p>
      <div class="full-width form-actions">
        <button class="primary-button" type="submit">保存修改</button>
        <button class="ghost-button account-card-cancel-btn" type="button" data-card-id="${card.id}">取消</button>
        <span id="account-card-message-${card.id}" class="inline-message"></span>
      </div>
    </form>
  `;
}

function bindCardActionEvents() {
  document.querySelectorAll(".account-card-edit-btn").forEach((button) => {
    button.addEventListener("click", () => {
      accountState.editingCardId = Number(button.dataset.cardId);
      renderCardList(accountState.cards);
    });
  });
  document.querySelectorAll(".account-card-delete-btn").forEach((button) => {
    button.addEventListener("click", () => {
      void handleDeleteCard(Number(button.dataset.cardId));
    });
  });
  document.querySelectorAll(".account-card-cancel-btn").forEach((button) => {
    button.addEventListener("click", () => {
      accountState.editingCardId = null;
      renderCardList(accountState.cards);
    });
  });
  document.querySelectorAll(".account-card-edit-form").forEach((form) => {
    form.addEventListener("submit", handleUpdateCard);
  });
}

async function handleUpdateCard(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const cardId = Number(form.dataset.cardId);
  const userId = currentUserId();
  if (!userId) return setMessage(`account-card-message-${cardId}`, "请先加载账户资料", true);
  const data = new FormData(form);
  const nickname = (data.get("nickname") || "").trim();
  const issueRegion = (data.get("issue_region_city") || data.get("issue_region_province") || "").trim();
  const response = await fetchJson(`/api/user/cards/${cardId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, nickname, issue_region: issueRegion }),
  });
  if (!response.ok) return setMessage(`account-card-message-${cardId}`, response.error || "保存卡片失败", true);
  accountState.editingCardId = null;
  setMessage("account-profile-message", `卡片 ${response.data.id} 已更新`);
  await refreshAccountCardsAndMatches();
}

async function handleDeleteCard(cardId) {
  const userId = currentUserId();
  if (!userId) return setMessage("account-profile-message", "请先加载账户资料", true);
  const card = accountState.cards.find((item) => item.id === cardId);
  const label = card ? cardTitle(card) : `#${cardId}`;
  const confirmed = window.confirm(`确定要删除卡片“${label}”吗？删除后这张卡将不会继续参与活动匹配。`);
  if (!confirmed) return;
  const response = await fetchJson(`/api/user/cards/${cardId}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId }),
  });
  if (!response.ok) return setMessage("account-profile-message", response.error || "删除卡片失败", true);
  if (accountState.editingCardId === cardId) accountState.editingCardId = null;
  setMessage("account-profile-message", `卡片 ${response.data.id} 已删除`);
  await refreshAccountCardsAndMatches();
}

async function refreshAccountCardsAndMatches() {
  await loadMyCards();
  await loadIndexMatches({ reset: true });
}

function badgeClassForStatus(statusLabel) {
  if (statusLabel === "active") return "badge-online";
  if (statusLabel === "pending_verification") return "badge-pending";
  if (statusLabel === "closed") return "badge-offline";
  if (statusLabel === "deleted") return "badge-invalid";
  return "badge-offline";
}

function currentUserId() {
  return accountState.profile?.user_uid || "";
}

function persistAccountContext(account) {
  localStorage.setItem(
    ACCOUNT_PAGE_STORAGE_KEY,
    JSON.stringify({
      user_uid: account.user_uid,
      email: account.email,
      status_label: account.status_label,
      push_email_enabled: account.push_email_enabled,
    }),
  );
}

function readStoredAccountContext() {
  const raw = localStorage.getItem(ACCOUNT_PAGE_STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (_error) {
    return null;
  }
}
