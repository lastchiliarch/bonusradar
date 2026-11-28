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
  const response = await fetchJson("/api/account/profile");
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
    [activity.issuer_bank_name || activity.issuer_bank_code, activity.country_code, activity.region_code]
      .filter(Boolean)
      .join(" / ") || "-";
  document.getElementById("public-hero-summary").classList.remove("hidden");
  document.getElementById("public-event-type").textContent = activity.event_type_label || "-";
  const cardRule = await renderCardRule(activity);
  const timeRange = formatBeijingRange(activity.start_at, activity.end_at);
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
    ${activity.need_location_change ? '<span class="badge badge-pending">可改定位参与</span>' : ""}
    ${
      activity.risk_level && activity.risk_level !== "low"
        ? `<span class="badge badge-invalid">${escapeHtml(activity.risk_level_label || "有风险提示")}</span>`
        : ""
    }
    ${activity.stack_group ? `<span class="badge badge-ready">可叠加 ${escapeHtml(activity.stack_group)}</span>` : ""}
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

let activityCardNameCache = null;

async function loadActivityCardNameMap() {
  if (activityCardNameCache) return activityCardNameCache;
  const map = {};
  const response = await fetchJson("/api/meta/card-catalog");
  if (response.ok) {
    const items = response.data?.card_products?.items || [];
    items.forEach((item) => {
      map[item.code] = item.alias ? `${item.display_name}（${item.alias}）` : item.display_name;
    });
  }
  activityCardNameCache = map;
  return map;
}

// 「适用卡限制」= 真实挂的卡（activity_cards）+ 卡组织 / 卡种 / 等级限制标签
async function renderCardRule(activity) {
  const names = await loadActivityCardNameMap();
  const parts = [];
  const codes = Array.isArray(activity.card_codes) ? activity.card_codes : [];
  if (codes.length) {
    parts.push(codes.map((code) => names[code] || code).join("、"));
  }
  const restriction = [
    activity.card_network_label,
    activity.card_type_restriction_label,
    activity.card_level_requirement_label,
  ]
    .filter(Boolean)
    .join(" / ");
  if (restriction) parts.push(restriction);
  return parts.join(" ｜ ") || "不限卡（全部已收录卡）";
}

function activityDetailCardLabel(card) {
  return card.alias || card.product_name || card.product_code || "这张卡";
}

async function renderCardMatchHint(activity, currentAccount) {
  const panel = document.getElementById("public-card-match-panel");
  const title = document.getElementById("public-card-match-title");
  const copy = document.getElementById("public-card-match-copy");
  if (!currentAccount?.user_uid) {
    panel.classList.add("hidden");
    return;
  }
  panel.classList.remove("hidden");

  // 能不能命中只看匹配接口的结论，不在前端另造一套发卡行/等级判断。
  // 迁移期：新索引里的活动走新接口，旧表活动 / 索引未就绪时回退旧的卡交集匹配。
  const indexed = await loadIndexedMatchResult(activity);
  if (indexed.unavailable) {
    title.textContent = "暂时无法判断是否适配";
    copy.textContent = "匹配服务暂时不可用，可以先看完整规则自行确认。";
    return;
  }
  if (indexed.result) {
    const result = indexed.result;
    if (!result.user_card_count) {
      title.textContent = "你还没有录入自己的卡";
      copy.textContent = "先去添加一张卡，后面判断这类活动是否适合你会更快。";
      return;
    }
    if (result.matched && result.item) {
      const matched = (result.item.matched_cards || [])
        .map((card) => card.card_name || card.card_id)
        .join("、");
      const reasonLabels = {
        region_missing: "未填所在地区",
        issue_region_missing: "未填发卡地",
      };
      const reasons = (result.item.confidence_reasons || []).map((reason) => reasonLabels[reason] || reason);
      const degraded = reasons.length
        ? `注意：${reasons.join("、")}，匹配已放宽，可能包含需要补全资料后才能确认的活动。`
        : "";
      title.textContent = "你的卡命中了这条活动";
      copy.textContent = `命中卡：${matched || "-"}。${degraded}规则与门槛已展开，建议报名前再核对一次官方页面。`;
      return;
    }
    title.textContent = "你当前持有的卡不在适用范围";
    copy.textContent = "这条活动按卡 / 地区 / 名额限制适用人群，你当前的条件都不满足。";
    return;
  }

  const legacy = await fetchJson("/api/account/activity-matches");
  if (!legacy.ok) {
    title.textContent = "暂时无法判断是否适配";
    copy.textContent = "匹配服务暂时不可用，可以先看完整规则自行确认。";
    return;
  }
  const items = legacy.data.items || [];
  if (!items.length) {
    title.textContent = "你还没有录入自己的卡";
    copy.textContent = "先去添加一张卡，后面判断这类活动是否适合你会更快。";
    return;
  }
  const hit = items.find((item) => item.activity?.id === activity.id);
  if (hit) {
    const matched = (hit.matched_cards || []).map(activityDetailCardLabel).join("、");
    title.textContent = "你的卡命中了这条活动";
    copy.textContent = `命中卡：${matched}。规则与门槛已展开，建议报名前再核对一次官方页面。`;
    return;
  }
  const names = await loadActivityCardNameMap();
  const codes = Array.isArray(activity.card_codes) ? activity.card_codes : [];
  const scope = codes.length ? codes.map((code) => names[code] || code).join("、") : "";
  title.textContent = "你当前持有的卡不在适用范围";
  copy.textContent = scope
    ? `这条活动只挂在这些卡上：${scope}。你持有的卡都不在其中。`
    : "这条活动按卡组织 / 卡种 / 等级限制适用人群，你持有的卡都不满足。";
}

/**
 * 返回 { result }（新索引结果）、{ result: null }（该活动不在新索引里，需回退）
 * 或 { unavailable: true }（接口真的坏了）。
 */
async function loadIndexedMatchResult(activity) {
  const response = await fetchJson(`/api/activity-index/matches/${encodeURIComponent(activity.id)}`);
  if (response.ok) {
    const result = response.data || {};
    return { result: result.in_index ? result : null, unavailable: false };
  }
  if (response.data?.error_code === "ACTIVITY_INDEX_NOT_READY") {
    return { result: null, unavailable: false };
  }
  return { result: null, unavailable: true };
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
