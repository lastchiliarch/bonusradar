const DETAIL_ACCOUNT_STORAGE_KEY = "bonusraders_account_context";
document.addEventListener("DOMContentLoaded", async () => {
  const activityId = window.location.pathname.split("/").pop();
  const registerLink = document.getElementById("detail-register-link");
  const addCardLink = document.getElementById("detail-add-card-link");
  if (registerLink) {
    registerLink.href = `/register?next=${encodeURIComponent(window.location.pathname)}`;
  }
  if (addCardLink) {
    addCardLink.href = `/cards/new?next=${encodeURIComponent(window.location.pathname)}`;
  }

  const currentAccount = await loadCurrentAccount();
  const response = await fetch(`/api/activities/${activityId}`);
  const errorElement = document.getElementById("public-error");

  if (!response.ok) {
    showDetailPanel();
    errorElement.textContent = "活动详情加载失败";
    errorElement.style.color = "var(--danger)";
    return;
  }

  const activity = await response.json();
  showDetailPanel();
  await renderActivity(activity, currentAccount);

  const previewUrl = activity.image_preview_url || activity.image_url;
  const downloadUrl = activity.image_download_url || activity.image_url;
  if (previewUrl) {
    const image = document.getElementById("public-image");
    image.src = previewUrl;
    image.classList.remove("hidden");
    const actionRow = document.getElementById("public-image-actions");
    document.getElementById("public-image-preview-link").href = previewUrl;
    document.getElementById("public-image-download-link").href = downloadUrl || previewUrl;
    actionRow.classList.remove("hidden");
  }
});

function badgeClass(lifecycleStatus) {
  if (lifecycleStatus === 130) return "badge-online";
  if (lifecycleStatus === 120) return "badge-ready";
  if (lifecycleStatus === 110) return "badge-pending";
  if (lifecycleStatus === 150 || lifecycleStatus === 190) return "badge-invalid";
  return "badge-offline";
}

async function loadCurrentAccount() {
  const response = await fetchJson("/api/auth/me");
  if (response.ok && response.data?.status_label === "active" && response.data?.user_uid) {
    persistAccountContext(response.data);
    return response.data;
  }
  const stored = readStoredAccountContext();
  if (stored?.status_label === "active" && stored?.user_uid) {
    return stored;
  }
  return null;
}

function renderLoginGate() {
  document.getElementById("public-login-gate").classList.remove("hidden");
}

function hideLoginGate() {
  document.getElementById("public-login-gate").classList.add("hidden");
}

function showDetailPanel() {
  document.getElementById("public-detail-panel").classList.remove("hidden");
}

function detailFallback(activity, value, authedFallback = "-") {
  if (value) return value;
  return activity.has_full_access ? authedFallback : "登录后查看";
}

async function renderActivity(activity, currentAccount) {
  document.getElementById("public-title").textContent = activity.title || "活动详情";
  document.getElementById("public-subtitle").textContent =
    `${activity.issuer_bank_name || activity.issuer_bank_code} / ${activity.card_network_name || activity.card_network_code}`;
  document.getElementById("public-hero-summary").classList.remove("hidden");
  document.getElementById("public-event-type").textContent = activity.event_type_label || "-";
  const cardRule =
    [activity.card_type_restriction_label, activity.card_level_requirement_label].filter(Boolean).join(" / ") || "公开信息";
  const timeRange = `${activity.start_at} ~ ${activity.end_at}`;
  const sourceText = detailFallback(
    activity,
    [activity.source_type, activity.source_note, activity.source_url].filter(Boolean).join(" | "),
  );
  const conditionText = detailFallback(activity, activity.participation_condition);
  const rewardText = detailFallback(activity, activity.reward_detail);
  const estimatedValueText = detailFallback(activity, activity.estimated_value_amount ? formatEstimatedValue(activity.estimated_value_amount) : null);
  document.getElementById("public-card-rule").textContent = cardRule;
  document.getElementById("public-time").textContent = timeRange;
  document.getElementById("public-source").textContent = sourceText;
  document.getElementById("public-condition").textContent = conditionText;
  document.getElementById("public-reward").textContent = `${rewardText}${estimatedValueText && estimatedValueText !== "-" ? ` / ${estimatedValueText}` : ""}`;
  document.getElementById("public-steps").textContent = detailFallback(activity, activity.participation_steps);
  document.getElementById("public-risk").textContent = detailFallback(activity, activity.risk_tip);
  document.getElementById("public-content").textContent = activity.content || activity.summary || "-";
  document.getElementById("public-summary-card-rule").textContent = cardRule;
  document.getElementById("public-summary-time").textContent = timeRange;
  document.getElementById("public-summary-reward").textContent =
    `${rewardText}${estimatedValueText && estimatedValueText !== "-" ? ` / ${estimatedValueText}` : ""}`;

  document.getElementById("public-badges").innerHTML = `
    ${renderEstimatedValueBadge(activity.estimated_value_amount)}
    <span class="badge ${badgeClass(activity.lifecycle_status)}">${activity.lifecycle_status_label}</span>
    <span class="badge ${badgeClass(activity.lifecycle_status)}">${activity.urgency_level_label}</span>
    <span class="badge ${activity.has_full_access ? "badge-ready" : "badge-pending"}">${
      activity.has_full_access ? (currentAccount?.email || "已登录用户") : "公开预览"
    }</span>
  `;

  if (activity.has_full_access) {
    hideLoginGate();
    document.getElementById("public-access-copy").textContent =
      "你当前看到的是完整详情，可以直接评估规则、步骤和风险后再决定是否参与。";
    document.getElementById("public-gate-message").textContent = "你已登录，可以查看完整活动详情。";
    await renderCardMatchHint(activity, currentAccount);
    return;
  }
  document.getElementById("public-access-copy").textContent =
    "你当前看到的是公开预览。登录并激活后，页面会自动展开完整规则、参与步骤和风险提示。";
  if (currentAccount?.email) {
    document.getElementById("public-gate-message").textContent = `当前登录账户 ${currentAccount.email} 还没有完整权限，请确认账户已激活。`;
  }
  renderLoginGate();
}

function renderEstimatedValueBadge(amount) {
  if (amount === null || amount === undefined || amount === "") {
    return "";
  }
  return `<span class="value-badge detail-value-badge">${escapeHtml(formatEstimatedValue(amount))}</span>`;
}

async function renderCardMatchHint(activity, currentAccount) {
  const panel = document.getElementById("public-card-match-panel");
  const title = document.getElementById("public-card-match-title");
  const copy = document.getElementById("public-card-match-copy");
  if (!currentAccount?.user_uid) {
    panel.classList.add("hidden");
    return;
  }
  const response = await fetchJson("/api/user/cards");
  if (!response.ok) {
    panel.classList.add("hidden");
    return;
  }
  const cards = response.data.items || [];
  panel.classList.remove("hidden");
  if (!cards.length) {
    title.textContent = "你还没有录入自己的卡";
    copy.textContent = "先去添加一张卡，后面判断这类活动是否适合你会更快。";
    return;
  }
  const exactMatches = cards.filter((card) => (
    card.issuer_bank_code === activity.issuer_bank_code &&
    (!activity.card_network_code || card.card_network_code === activity.card_network_code)
  ));
  if (exactMatches.length) {
    title.textContent = "你已经有可能适配这条活动的卡";
    copy.textContent = `优先关注 ${exactMatches[0].alias || exactMatches[0].card_product_label || exactMatches[0].card_product_code || "这张卡"}，它和当前活动的银行/卡组织条件更接近。`;
    return;
  }
  const partialMatches = cards.filter((card) => (
    card.issuer_bank_code === activity.issuer_bank_code ||
    card.card_network_code === activity.card_network_code
  ));
  if (partialMatches.length) {
    title.textContent = "你有部分接近条件的卡";
    copy.textContent = `像 ${partialMatches[0].alias || partialMatches[0].card_product_label || partialMatches[0].card_product_code || "这张卡"} 这类卡值得重点看看，但最好再确认完整活动限制。`;
    return;
  }
  title.textContent = "暂时没找到明显匹配的卡";
  copy.textContent = "你仍然可以先看完整规则；如果后面添加了更多卡片，再回来会更容易判断。";
}

function persistAccountContext(account) {
  localStorage.setItem(
    DETAIL_ACCOUNT_STORAGE_KEY,
    JSON.stringify({
      user_uid: account.user_uid,
      email: account.email,
      status_label: account.status_label,
      push_email_enabled: account.push_email_enabled,
    }),
  );
}

function readStoredAccountContext() {
  const raw = localStorage.getItem(DETAIL_ACCOUNT_STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (_error) {
    return null;
  }
}
