const ACCOUNT_PAGE_STORAGE_KEY = "bonusraders_account_context";
const accountState = {
  profile: null,
  cards: [],
  editingCardId: null,
  userCardMetadata: null,
};

document.addEventListener("DOMContentLoaded", () => {
  void initializeAccountPage();
});

async function initializeAccountPage() {
  bindAccountEvents();
  await ensureUserCardMetadata();
  void hydrateAccountIdentity();
}

function bindAccountEvents() {
  document.getElementById("account-profile-form").addEventListener("submit", handleLoadProfile);
  document.getElementById("use-session-user-btn").addEventListener("click", handleUseSessionUser);
  document.getElementById("logout-account-btn").addEventListener("click", handleLogout);
  document.getElementById("request-email-change-form").addEventListener("submit", handleRequestEmailChange);
  document.getElementById("confirm-email-change-form").addEventListener("submit", handleConfirmEmailChange);
  document.getElementById("push-preference-form").addEventListener("submit", handleUpdatePushPreference);
  document.getElementById("close-account-btn").addEventListener("click", handleCloseAccount);
  document.getElementById("request-reactivate-btn").addEventListener("click", handleRequestReactivate);
  document.getElementById("verify-reactivate-btn").addEventListener("click", handleVerifyReactivate);
  document.getElementById("request-delete-btn").addEventListener("click", handleRequestDelete);
  document.getElementById("delete-account-btn").addEventListener("click", handleDeleteAccount);
}

async function hydrateAccountIdentity() {
  const queryUserId = getQueryParam("user_id");
  const stored = readStoredAccountContext();
  const userId = queryUserId || stored?.user_uid || "";
  if (userId) {
    document.getElementById("account-user-id-input").value = userId;
    await loadProfile(userId);
    return;
  }
  await loadProfileForCurrentSession();
}

async function handleLoadProfile(event) {
  event.preventDefault();
  const userId = document.getElementById("account-user-id-input").value.trim();
  if (!userId) return setMessage("account-profile-message", "请先输入用户 UID", true);
  await loadProfile(userId);
}

function handleUseSessionUser() {
  const stored = readStoredAccountContext();
  if (!stored?.user_uid) return setMessage("account-profile-message", "没有最近注册的用户", true);
  document.getElementById("account-user-id-input").value = stored.user_uid;
  void loadProfile(stored.user_uid);
}

async function loadProfile(userId) {
  const response = await fetchJson(`/api/account/profile?user_id=${encodeURIComponent(userId)}`);
  if (!response.ok) return setMessage("account-profile-message", response.error || "加载资料失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  await loadMyCards();
  await loadMatchedActivities();
  setMessage("account-profile-message", "账户资料已更新");
}

async function loadProfileForCurrentSession() {
  const response = await fetchJson("/api/auth/me");
  if (!response.ok) {
    setMessage("account-profile-message", "当前还没有可用登录态，请输入用户 UID 或重新点击邮件链接", true);
    return;
  }
  document.getElementById("account-user-id-input").value = response.data.user_uid || "";
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  await loadMyCards();
  await loadMatchedActivities();
  setMessage("account-profile-message", "已通过当前登录态恢复账户资料");
}

async function handleRequestEmailChange(event) {
  event.preventDefault();
  const userId = currentUserId();
  if (!userId) return setMessage("request-email-change-message", "请先加载账户资料", true);
  const newEmail = document.getElementById("account-new-email-input").value.trim();
  const response = await fetchJson("/api/account/email/request-change", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, new_email: newEmail }),
  });
  if (!response.ok) {
    const suggestion = response.data?.suggestion ? `，建议：${response.data.suggestion}` : "";
    return setMessage("request-email-change-message", `${response.error || "发送验证码失败"}${suggestion}`, true);
  }
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  document.getElementById("confirm-email-input").value = newEmail;
  setMessage("request-email-change-message", "验证码已发送到新邮箱");
}

async function handleConfirmEmailChange(event) {
  event.preventDefault();
  const userId = currentUserId();
  if (!userId) return setMessage("confirm-email-change-message", "请先加载账户资料", true);
  const newEmail = document.getElementById("confirm-email-input").value.trim();
  const code = document.getElementById("confirm-email-code-input").value.trim();
  const response = await fetchJson("/api/account/email/confirm-change", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, new_email: newEmail, code }),
  });
  if (!response.ok) return setMessage("confirm-email-change-message", response.error || "确认改邮箱失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("confirm-email-change-message", "邮箱修改成功");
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

async function handleCloseAccount() {
  const userId = currentUserId();
  if (!userId) return setMessage("reactivate-message", "请先加载账户资料", true);
  const response = await fetchJson("/api/account/close", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId }),
  });
  if (!response.ok) return setMessage("reactivate-message", response.error || "关闭账户失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("reactivate-message", "账户已关闭");
}

async function handleRequestReactivate() {
  const userId = currentUserId();
  if (!userId) return setMessage("reactivate-message", "请先加载账户资料", true);
  const response = await fetchJson("/api/account/reactivate/request-code", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId }),
  });
  if (!response.ok) return setMessage("reactivate-message", response.error || "发送激活验证码失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("reactivate-message", "激活验证码已发送");
}

async function handleVerifyReactivate() {
  const userId = currentUserId();
  if (!userId) return setMessage("reactivate-message", "请先加载账户资料", true);
  const code = document.getElementById("reactivate-code-input").value.trim();
  const response = await fetchJson("/api/account/reactivate/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, code }),
  });
  if (!response.ok) return setMessage("reactivate-message", response.error || "激活账户失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("reactivate-message", "账户已重新激活");
}

async function handleRequestDelete() {
  const userId = currentUserId();
  if (!userId) return setMessage("delete-account-message", "请先加载账户资料", true);
  const response = await fetchJson("/api/account/delete/request-code", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId }),
  });
  if (!response.ok) return setMessage("delete-account-message", response.error || "发送注销验证码失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("delete-account-message", "注销验证码已发送");
}

async function handleDeleteAccount() {
  const userId = currentUserId();
  if (!userId) return setMessage("delete-account-message", "请先加载账户资料", true);
  const code = document.getElementById("delete-code-input").value.trim();
  const response = await fetchJson("/api/account", {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId, code }),
  });
  if (!response.ok) return setMessage("delete-account-message", response.error || "注销账户失败", true);
  accountState.profile = response.data;
  persistAccountContext(response.data);
  renderAccountProfile(response.data);
  setMessage("delete-account-message", "账户已注销");
}

function renderAccountProfile(account) {
  document.getElementById("account-email-value").textContent = account.email || "-";
  document.getElementById("account-pending-email-value").textContent = account.pending_email || "-";
  document.getElementById("account-email-verified-value").textContent = account.email_verified ? "已验证" : "未验证";
  document.getElementById("account-push-value").textContent = account.push_email_enabled ? "已开启" : "已关闭";
  document.getElementById("push-email-enabled-select").value = String(Boolean(account.push_email_enabled));
  document.getElementById("push-min-value-amount-input").value =
    account.push_min_value_amount == null ? "" : String(account.push_min_value_amount);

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
  document.getElementById("account-user-id-input").value = "";
  document.getElementById("account-status-badge").textContent = "未登录";
  document.getElementById("account-status-badge").className = "badge badge-offline";
  document.getElementById("account-active-card").classList.add("hidden");
  renderCardList([]);
  renderActivitySummary([]);
  renderMatchedActivities([]);
  setMessage("account-profile-message", "已退出登录");
}

async function loadMyCards() {
  const userId = currentUserId();
  const url = userId ? `/api/user/cards?user_id=${encodeURIComponent(userId)}` : "/api/user/cards";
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

async function loadMatchedActivities() {
  const userId = currentUserId();
  const url = userId ? `/api/account/activity-matches?user_id=${encodeURIComponent(userId)}` : "/api/account/activity-matches";
  const response = await fetchJson(url);
  if (!response.ok) {
    renderMatchedActivities([]);
    return;
  }
  renderMatchedActivities(response.data.items || []);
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
          <h4>${escapeHtml(card.alias || card.card_product_label || card.card_product_code || "未命名卡片")}</h4>
          <p class="muted">${escapeHtml(card.issuer_bank_label || card.issuer_bank_code || "-")} / ${escapeHtml(card.card_network_label || card.card_network_code || "-")}</p>
        </div>
        <span class="badge badge-ready">${escapeHtml(card.card_level_label || card.card_type_label || "已录入")}</span>
      </div>
      <div class="activity-card-meta">
        <span>${escapeHtml(card.card_product_label || card.card_product_code || "-")}</span>
        <span>${escapeHtml(card.updated_at || "-")}</span>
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
}

function renderActivitySummary(cards) {
  const copy = document.getElementById("account-activity-summary-copy");
  if (!cards.length) {
    copy.textContent = "你还没有录入卡片，建议先添加第一张卡，再去公开活动列表挑适合自己的活动。";
    return;
  }
  copy.textContent = `你已经录入了 ${cards.length} 张卡，可以直接去公开活动列表继续筛活动，也可以从下面某张卡开始看更相关的活动。`;
}

function renderMatchedActivities(matches) {
  const emptyState = document.getElementById("account-match-empty");
  const listRoot = document.getElementById("account-match-list");
  if (!matches.length) {
    emptyState.classList.remove("hidden");
    listRoot.innerHTML = "";
    return;
  }
  emptyState.classList.add("hidden");
  listRoot.innerHTML = matches.map((match) => {
    const activity = match.activity || {};
    const matchedCards = (match.matched_cards || [])
      .map((card) => escapeHtml(card.alias || card.card_product_label || card.card_product_code || "已录入卡片"))
      .join(" / ");
    const reasons = (match.match_reasons || []).map((reason) => `<span class="meta-pill">${escapeHtml(reason)}</span>`).join("");
    return `
      <article class="activity-card">
        <div class="activity-card-header">
          <div>
            <div class="activity-card-title-row">
              <h4>${escapeHtml(activity.title || "匹配活动")}</h4>
              ${renderEstimatedValueBadge(activity.estimated_value_amount)}
            </div>
            <p class="muted">${escapeHtml(activity.summary || activity.reward_detail || activity.event_type_label || "-")}</p>
          </div>
          <span class="badge badge-online">匹配度 ${escapeHtml(String(match.match_score || 0))}</span>
        </div>
        <div class="activity-card-meta">
          <span>${escapeHtml(activity.issuer_bank_name || activity.issuer_bank_code || "-")}</span>
          <span>${escapeHtml(activity.card_network_name || activity.card_network_code || "-")}</span>
          <span>${escapeHtml(matchedCards || "-")}</span>
        </div>
        <div class="activity-card-actions top-gap">
          <a class="primary-button" href="/activities/${encodeURIComponent(activity.id)}">查看活动详情</a>
          <a class="ghost-button" href="${buildActivityManageLink(activity)}">去公开列表继续筛</a>
        </div>
        <div class="activity-card-meta top-gap">${reasons}</div>
      </article>
    `;
  }).join("");
}

function renderEstimatedValueBadge(amount) {
  if (amount === null || amount === undefined || amount === "") {
    return "";
  }
  return `<span class="value-badge">${escapeHtml(formatEstimatedValue(amount))}</span>`;
}

function buildActivityManageLink(card) {
  const params = new URLSearchParams();
  if (card?.issuer_bank_code) params.set("issuer_bank_code", card.issuer_bank_code);
  if (card?.card_network_code) params.set("card_network_code", card.card_network_code);
  const query = params.toString();
  return query ? `/activities?${query}` : "/activities";
}

function renderCardEditor(card) {
  const metadata = accountState.userCardMetadata;
  const networks = metadata?.networks || [];
  const levels = levelOptionsForNetwork(metadata, card.card_network_code);
  const cardTypes = userCardTypeOptions();
  return `
    <form class="form-grid account-card-edit-form" data-card-id="${card.id}">
      <label>
        <span>别名</span>
        <input name="alias" maxlength="40" value="${escapeHtml(card.alias || "")}" placeholder="例如：主刷卡" />
      </label>
      <label>
        <span>发卡行</span>
        <input name="issuer_bank_code" maxlength="64" value="${escapeHtml(card.issuer_bank_code || "")}" placeholder="例如：hsbc_hk" />
      </label>
      <label>
        <span>国家</span>
        <input name="country_code" maxlength="2" value="${escapeHtml(card.country_code || "")}" placeholder="CN" />
      </label>
      <label>
        <span>地区</span>
        <input name="region_code" maxlength="8" value="${escapeHtml(card.region_code || "")}" placeholder="SH" />
      </label>
      <label>
        <span>卡组织</span>
        <select class="account-card-network-select" name="card_network_code" data-card-id="${card.id}">
          ${renderSelectOptions(networks, card.card_network_code, true, "请选择卡组织")}
        </select>
      </label>
      <label>
        <span>卡等级</span>
        <select class="account-card-level-select" name="card_level_code" data-card-id="${card.id}">
          ${renderSelectOptions(levels, card.card_level_code, true, "不填写")}
        </select>
      </label>
      <label>
        <span>卡种</span>
        <select name="card_type_code">
          ${renderSelectOptions(cardTypes, card.card_type_code, false, "不填写")}
        </select>
      </label>
      <label class="full-width">
        <span>卡产品</span>
        <input name="card_product_code" maxlength="64" value="${escapeHtml(card.card_product_code || "")}" placeholder="例如：hsbc_pulse_hk" />
      </label>
      <div class="full-width form-actions">
        <button class="primary-button" type="submit">保存修改</button>
        <button class="ghost-button account-card-cancel-btn" type="button" data-card-id="${card.id}">取消</button>
        <span id="account-card-message-${card.id}" class="inline-message"></span>
      </div>
    </form>
  `;
}

function renderSelectOptions(options, selectedValue, includeCode, placeholder) {
  const placeholderOption = `<option value="">${escapeHtml(placeholder)}</option>`;
  const items = (options || []).map((item) => {
    const selected = item.code === (selectedValue || "") ? " selected" : "";
    const label = includeCode ? `${item.label} (${item.code})` : item.label;
    return `<option value="${escapeHtml(item.code)}"${selected}>${escapeHtml(label)}</option>`;
  });
  return [placeholderOption, ...items].join("");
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
  document.querySelectorAll(".account-card-network-select").forEach((select) => {
    select.addEventListener("change", () => {
      updateCardLevelOptions(Number(select.dataset.cardId), select.value);
    });
  });
}

function updateCardLevelOptions(cardId, networkCode) {
  const levelSelect = document.querySelector(`.account-card-level-select[data-card-id="${cardId}"]`);
  if (!levelSelect) return;
  const currentValue = levelSelect.value;
  levelSelect.innerHTML = renderSelectOptions(
    levelOptionsForNetwork(accountState.userCardMetadata, networkCode),
    currentValue,
    true,
    "不填写",
  );
}

async function handleUpdateCard(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const cardId = Number(form.dataset.cardId);
  const userId = currentUserId();
  if (!userId) return setMessage(`account-card-message-${cardId}`, "请先加载账户资料", true);
  const payload = normalizeBasicPayload(new FormData(form));
  payload.user_id = userId;
  normalizeCardUpdatePayload(payload);
  const response = await fetchJson(`/api/user/cards/${cardId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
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
  const label = card?.alias || card?.card_product_label || card?.card_product_code || `#${cardId}`;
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

function normalizeCardUpdatePayload(payload) {
  [
    "country_code",
    "region_code",
    "card_network_code",
    "card_product_code",
    "card_level_code",
    "card_type_code",
    "issuer_bank_code",
    "alias",
  ].forEach((key) => {
    if (!(key in payload)) return;
    if (payload[key] === "") {
      delete payload[key];
      return;
    }
    if (key === "country_code" || key === "region_code") {
      payload[key] = payload[key].toUpperCase();
    }
  });
}

async function refreshAccountCardsAndMatches() {
  await loadMyCards();
  await loadMatchedActivities();
}

async function ensureUserCardMetadata() {
  if (accountState.userCardMetadata) return accountState.userCardMetadata;
  try {
    accountState.userCardMetadata = await loadUserCardMetadata();
  } catch (_error) {
    accountState.userCardMetadata = { banks: [], networks: [], levels_by_network: {} };
  }
  return accountState.userCardMetadata;
}

function badgeClassForStatus(statusLabel) {
  if (statusLabel === "active") return "badge-online";
  if (statusLabel === "pending_verification") return "badge-pending";
  if (statusLabel === "closed") return "badge-offline";
  if (statusLabel === "deleted") return "badge-invalid";
  return "badge-offline";
}

function currentUserId() {
  return document.getElementById("account-user-id-input").value.trim();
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
