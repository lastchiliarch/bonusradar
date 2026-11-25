const state = {
  page: 1,
  pageSize: 20,
  total: 0,
  selectedActivityId: null,
  filters: {},
  metadata: null,
  userCardPage: 1,
  userCardPageSize: 20,
  userCardTotal: 0,
  userCardFilters: {},
  editingUserCardId: null,
  selectedUserCardId: null,
  selectedUserCardUserId: null,
};

const lifecycleBadgeClassMap = {
  110: "badge-pending",
  120: "badge-ready",
  130: "badge-online",
  140: "badge-offline",
  150: "badge-invalid",
  190: "badge-invalid",
};

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  await loadMetadata();
  await loadActivities();
});

function bindEvents() {
  document.getElementById("activity-form").addEventListener("submit", handleCreateActivity);
  document.getElementById("filter-form").addEventListener("submit", handleApplyFilters);
  document.getElementById("clear-filter-btn").addEventListener("click", clearFilters);
  document.getElementById("refresh-list-btn").addEventListener("click", () => loadActivities());
  document.getElementById("prev-page-btn").addEventListener("click", () => changePage(-1));
  document.getElementById("next-page-btn").addEventListener("click", () => changePage(1));
  document.getElementById("reset-form-btn").addEventListener("click", resetActivityForm);
  document.getElementById("image-file-input").addEventListener("change", handleImageSelect);
  document.getElementById("user-card-form").addEventListener("submit", handleCreateUserCard);
  document.getElementById("reset-user-card-form-btn").addEventListener("click", resetUserCardForm);
  document.getElementById("cancel-user-card-edit-btn").addEventListener("click", () => resetUserCardForm());
  document.getElementById("user-card-filter-form").addEventListener("submit", handleApplyUserCardFilters);
  document.getElementById("clear-user-card-filter-btn").addEventListener("click", clearUserCardFilters);
  document.getElementById("refresh-user-card-btn").addEventListener("click", () => loadUserCards());
  document.getElementById("user-card-prev-page-btn").addEventListener("click", () => changeUserCardPage(-1));
  document.getElementById("user-card-next-page-btn").addEventListener("click", () => changeUserCardPage(1));
  document.getElementById("reload-user-card-detail-btn").addEventListener("click", () => {
    if (state.selectedUserCardId && state.selectedUserCardUserId) {
      loadUserCardDetail(state.selectedUserCardId, state.selectedUserCardUserId);
    }
  });

  document.getElementById("review-form").addEventListener("submit", (event) => handleReview(event, true));
  document.querySelector('[data-action="invalid"]').addEventListener("click", (event) => handleReview(event, false));
  document.getElementById("publish-btn").addEventListener("click", handlePublish);
  document.getElementById("offline-btn").addEventListener("click", handleOffline);
  document.getElementById("reload-detail-btn").addEventListener("click", () => {
    if (state.selectedActivityId) {
      loadActivityDetail(state.selectedActivityId);
    }
  });
}

async function loadMetadata() {
  const response = await fetchJson("/api/meta/activity-options");
  if (!response.ok) {
    setMessage("form-message", "活动元数据加载失败", true);
    return;
  }
  state.metadata = response.data;
  fillSelect("activity-type-select", state.metadata.activity_types, "请选择活动归属类型", "bank");
  fillSelect("event-type-select", state.metadata.event_types, "请选择事件类型");
  fillSelect("urgency-level-select", state.metadata.urgency_levels, "请选择紧迫程度", "normal");
  fillSelect("card-level-select", state.metadata.card_levels, "不限卡等级", "");
  fillSelect("card-type-select", state.metadata.card_types, "不限卡种", "");
  fillSelect("user-card-level-select", userCardLevelOptions(), "请选择卡等级");
  fillSelect("user-card-type-select", userCardTypeOptions(), "请选择卡种");
  fillSelect("user-card-filter-type-select", userCardTypeOptions(), "全部卡种");
}

function fillSelect(elementId, options, placeholder, defaultValue = "") {
  const select = document.getElementById(elementId);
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
    option.textContent = `${item.label} (${item.code})`;
    if (item.code === defaultValue) {
      option.selected = true;
    }
    select.appendChild(option);
  });
}

async function handleCreateActivity(event) {
  event.preventDefault();
  const payload = normalizeFormPayload(new FormData(event.target));
  const imageInput = document.getElementById("image-file-input");
  if (imageInput.files.length) {
    const uploadResult = await uploadImage(imageInput.files[0]);
    if (!uploadResult.ok) {
      setMessage("form-message", uploadResult.error || "图片上传失败", true);
      return;
    }
    payload.image_url = uploadResult.data.image_url;
    payload.image_asset_id = uploadResult.data.image_asset_id;
    document.getElementById("image-url-input").value = uploadResult.data.image_url;
    const imageAssetInput = document.getElementById("image-asset-id-input");
    if (imageAssetInput) imageAssetInput.value = String(uploadResult.data.image_asset_id || "");
  } else if (document.getElementById("image-url-input").value) {
    payload.image_url = document.getElementById("image-url-input").value;
    const imageAssetInput = document.getElementById("image-asset-id-input");
    if (imageAssetInput?.value) payload.image_asset_id = Number(imageAssetInput.value);
  }

  const response = await fetchJson("/api/admin/activities", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    setMessage("form-message", response.error || "录入失败", true);
    return;
  }

  setMessage("form-message", `录入成功，活动 ID: ${response.data.id}`);
  state.selectedActivityId = response.data.id;
  resetActivityForm(false);
  await loadActivities();
  await loadActivityDetail(response.data.id);
}

async function handleCreateUserCard(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const isEditing = Boolean(state.editingUserCardId);
  const response = await fetchJson(isEditing ? `/api/user/cards/${state.editingUserCardId}` : "/api/user/cards", {
    method: isEditing ? "PUT" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    setMessage("user-card-form-message", response.error || (isEditing ? "更新失败" : "保存失败"), true);
    return;
  }

  setMessage("user-card-form-message", isEditing ? `更新成功，卡片 ID: ${response.data.id}` : `保存成功，卡片 ID: ${response.data.id}`);
  syncUserCardFilterUserId(response.data.user_id);
  resetUserCardForm(false);
  await loadUserCards();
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

async function handleApplyUserCardFilters(event) {
  event.preventDefault();
  const raw = Object.fromEntries(new FormData(event.target).entries());
  if (!raw.user_id) {
    setMessage("user-card-list-message", "请先填写用户 ID", true);
    return;
  }
  state.userCardPage = 1;
  state.userCardPageSize = Number(raw.page_size || 20);
  state.userCardFilters = Object.fromEntries(Object.entries(raw).filter(([, value]) => value !== ""));
  await loadUserCards();
}

function clearUserCardFilters() {
  document.getElementById("user-card-filter-form").reset();
  state.userCardPage = 1;
  state.userCardPageSize = 20;
  state.userCardTotal = 0;
  state.userCardFilters = {};
  document.getElementById("user-card-list").innerHTML = "";
  document.getElementById("user-card-summary").textContent = "请输入用户 ID 后查询";
  document.getElementById("user-card-page-indicator").textContent = "";
  setMessage("user-card-list-message", "");
  hideUserCardDetail();
}

function changeUserCardPage(delta) {
  const nextPage = state.userCardPage + delta;
  if (nextPage <= 0) return;
  const maxPage = Math.max(1, Math.ceil(state.userCardTotal / state.userCardPageSize));
  if (nextPage > maxPage) return;
  state.userCardPage = nextPage;
  loadUserCards();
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
  document.getElementById("page-indicator").textContent = `第 ${page} 页 / 共 ${Math.max(1, Math.ceil(total / page_size))} 页`;

  if (!items.length) {
    listRoot.innerHTML = `<div class="empty-state">当前没有符合条件的活动</div>`;
    hideActivityDetail();
    return;
  }

  listRoot.innerHTML = items
    .map(
      (item) => `
        <article class="activity-card ${state.selectedActivityId === item.id ? "active" : ""}" data-id="${item.id}">
          <div class="activity-card-header">
            <div>
              <h4>${escapeHtml(item.title)}</h4>
              <p class="muted">${escapeHtml(item.summary || item.event_type_label || "-")}</p>
            </div>
            <span class="badge ${badgeClass(item.lifecycle_status)}">${escapeHtml(item.lifecycle_status_label)}</span>
          </div>
          <div class="activity-card-meta">
            <span>${escapeHtml(item.issuer_bank_code)} / ${escapeHtml(item.card_network_code)}</span>
            <span>${escapeHtml(item.card_type_restriction_label)} / ${escapeHtml(item.card_level_requirement_label)}</span>
            <span>${escapeHtml(item.updated_at)}</span>
          </div>
          <div class="activity-card-actions">
            <button class="ghost-button select-detail-btn" type="button" data-id="${item.id}">查看后台详情</button>
            <a class="ghost-button" href="/activities/${item.id}" target="_blank" rel="noreferrer">打开详情页</a>
          </div>
        </article>
      `,
    )
    .join("");

  listRoot.querySelectorAll(".activity-card").forEach((card) => {
    card.addEventListener("click", (event) => {
      if (event.target.closest("a") || event.target.closest("button")) return;
      const id = Number(card.dataset.id);
      selectActivity(id);
    });
  });
  listRoot.querySelectorAll(".select-detail-btn").forEach((button) => {
    button.addEventListener("click", () => selectActivity(Number(button.dataset.id)));
  });

  if (!state.selectedActivityId && items[0]) {
    await selectActivity(items[0].id);
  }
}

async function loadUserCards() {
  const listRoot = document.getElementById("user-card-list");
  if (!state.userCardFilters.user_id) {
    listRoot.innerHTML = `<div class="empty-state">输入用户 ID 后即可查看该用户的持卡列表</div>`;
    return;
  }
  const params = new URLSearchParams({
    ...state.userCardFilters,
    page: String(state.userCardPage),
    page_size: String(state.userCardPageSize),
  });
  const response = await fetchJson(`/api/user/cards?${params.toString()}`);
  if (!response.ok) {
    listRoot.innerHTML = `<div class="empty-state">${escapeHtml(response.error || "加载失败")}</div>`;
    setMessage("user-card-list-message", response.error || "加载失败", true);
    return;
  }

  const { items, total, page, page_size } = response.data;
  state.userCardTotal = total;
  state.userCardPage = page;
  state.userCardPageSize = page_size;
  document.getElementById("user-card-summary").textContent = `共 ${total} 张卡`;
  document.getElementById("user-card-page-indicator").textContent =
    `第 ${page} 页 / 共 ${Math.max(1, Math.ceil(total / page_size))} 页`;
  setMessage("user-card-list-message", "");

  if (!items.length) {
    listRoot.innerHTML = `<div class="empty-state">当前筛选条件下没有用户卡</div>`;
    return;
  }

  listRoot.innerHTML = items
    .map(
      (item) => `
        <article class="activity-card user-card-item ${state.selectedUserCardId === item.id ? "active" : ""}" data-id="${item.id}" data-user-id="${escapeHtml(item.user_id)}">
          <div class="activity-card-header">
            <div>
              <h4>${escapeHtml(item.alias || item.card_product_name || item.card_product_code || "未命名卡片")}</h4>
              <p class="muted">${escapeHtml(item.user_id)} / ${escapeHtml(item.issuer_bank_name || item.issuer_bank_code)}</p>
            </div>
            <span class="badge badge-ready">${escapeHtml(item.card_type_label || item.card_type_code || "未设置卡种")}</span>
          </div>
          <div class="activity-card-meta">
            <span>${escapeHtml(item.card_product_name || item.card_product_code || "-")}</span>
            <span>${escapeHtml(item.country_code || "-")} / ${escapeHtml(item.region_code || "-")}</span>
            <span>尾号 ${escapeHtml(item.card_artifact_last4 || "----")}</span>
          </div>
          <div class="activity-card-actions">
            <span class="muted">更新时间：${escapeHtml(item.updated_at)}</span>
            <div class="inline-actions">
              <button class="ghost-button view-user-card-btn" type="button" data-id="${item.id}" data-user-id="${escapeHtml(item.user_id)}">查看详情</button>
              <button class="ghost-button edit-user-card-btn" type="button" data-id="${item.id}" data-user-id="${escapeHtml(item.user_id)}">编辑</button>
              <button class="danger-button delete-user-card-btn" type="button" data-id="${item.id}" data-user-id="${escapeHtml(item.user_id)}">删除</button>
            </div>
          </div>
        </article>
      `,
    )
    .join("");

  listRoot.querySelectorAll(".user-card-item").forEach((card) => {
    card.addEventListener("click", (event) => {
      if (event.target.closest("button")) return;
      selectUserCard(Number(card.dataset.id), card.dataset.userId);
    });
  });
  listRoot.querySelectorAll(".view-user-card-btn").forEach((button) => {
    button.addEventListener("click", () => selectUserCard(Number(button.dataset.id), button.dataset.userId));
  });
  listRoot.querySelectorAll(".delete-user-card-btn").forEach((button) => {
    button.addEventListener("click", () => deleteUserCard(Number(button.dataset.id), button.dataset.userId));
  });
  listRoot.querySelectorAll(".edit-user-card-btn").forEach((button) => {
    button.addEventListener("click", () => beginEditUserCard(Number(button.dataset.id), button.dataset.userId));
  });

  const selectedStillVisible = items.some((item) => item.id === state.selectedUserCardId);
  if (!selectedStillVisible && items[0]) {
    await selectUserCard(items[0].id, items[0].user_id);
  } else if (!items.length) {
    hideUserCardDetail();
  }
}

async function selectUserCard(cardId, userId) {
  state.selectedUserCardId = cardId;
  state.selectedUserCardUserId = userId;
  await loadUserCards();
  await loadUserCardDetail(cardId, userId);
}

async function loadUserCardDetail(cardId, userId) {
  const response = await fetchJson(`/api/user/cards/${cardId}?user_id=${encodeURIComponent(userId)}`);
  if (!response.ok) {
    setMessage("user-card-detail-message", response.error || "加载详情失败", true);
    return;
  }
  const card = response.data;
  document.getElementById("empty-user-card-detail").classList.add("hidden");
  document.getElementById("user-card-detail").classList.remove("hidden");
  document.getElementById("user-card-detail-title").textContent =
    card.alias || card.card_product_name || card.card_product_code || "未命名卡片";
  document.getElementById("user-card-detail-subtitle").textContent =
    `${card.user_id} / ${card.issuer_bank_name || card.issuer_bank_code}`;
  document.getElementById("user-card-detail-bank").textContent =
    `${card.issuer_bank_name || "-"} (${card.issuer_bank_code || "-"})`;
  document.getElementById("user-card-detail-product").textContent =
    `${card.card_product_name || "-"} (${card.card_product_code || "-"})`;
  document.getElementById("user-card-detail-network").textContent =
    `${card.card_network_name || "-"} (${card.card_network_code || "-"})`;
  document.getElementById("user-card-detail-level").textContent =
    `${card.card_level_name || card.card_level_label || "-"} (${card.card_level_code || "-"})`;
  document.getElementById("user-card-detail-type").textContent =
    `${card.card_type_label || "-"} (${card.card_type_code || "-"})`;
  document.getElementById("user-card-detail-region").textContent =
    `${card.country_code || "-"} / ${card.region_code || "-"}`;
  document.getElementById("user-card-detail-last4").textContent = card.card_artifact_last4 || "----";
  document.getElementById("user-card-detail-updated-at").textContent = card.updated_at || "-";
  document.getElementById("user-card-detail-alias").textContent = card.alias || "-";
  document.getElementById("user-card-detail-badges").innerHTML = `
    <span class="badge badge-ready">${escapeHtml(card.card_type_label || card.card_type_code || "未设置卡种")}</span>
    <span class="badge badge-online">${escapeHtml(card.card_level_label || card.card_level_code || "未设置等级")}</span>
  `;
  setMessage("user-card-detail-message", `卡片 ID: ${card.id}`);
}

async function selectActivity(activityId) {
  state.selectedActivityId = activityId;
  await loadActivities();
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
  document.getElementById("detail-subtitle").textContent =
    `${activity.issuer_bank_name || activity.issuer_bank_code} / ${activity.card_network_name || activity.card_network_code} / ${activity.event_type_label}`;
  document.getElementById("detail-source").textContent =
    [activity.source_type, activity.source_note, activity.source_url].filter(Boolean).join(" | ") || "-";
  document.getElementById("detail-card-rule").textContent =
    `${activity.card_type_restriction_label} / ${activity.card_level_requirement_label}`;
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
  if (!state.selectedActivityId) {
    setMessage("detail-message", "请先选择活动", true);
    return;
  }
  const form = document.getElementById("review-form");
  const formData = Object.fromEntries(new FormData(form).entries());
  const response = await fetchJson(`/api/admin/activities/${state.selectedActivityId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      reviewed_by: formData.reviewed_by,
      review_note: formData.review_note,
      is_valid: isValid,
    }),
  });
  if (!response.ok) {
    setMessage("detail-message", response.error || "核验失败", true);
    return;
  }
  setMessage("detail-message", isValid ? "已标记为核验有效" : "已标记为无效活动");
  await loadActivities();
  await loadActivityDetail(state.selectedActivityId);
}

async function handlePublish() {
  if (!state.selectedActivityId) {
    setMessage("detail-message", "请先选择活动", true);
    return;
  }
  const operatorUserId = document.getElementById("operator-user-id").value.trim();
  if (!operatorUserId) {
    setMessage("detail-message", "上线前请填写操作人", true);
    return;
  }
  const response = await fetchJson(`/api/admin/activities/${state.selectedActivityId}/publish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator_user_id: operatorUserId }),
  });
  if (!response.ok) {
    setMessage("detail-message", response.error || "上线失败", true);
    return;
  }
  setMessage("detail-message", "活动已上线");
  await loadActivities();
  await loadActivityDetail(state.selectedActivityId);
}

async function handleOffline() {
  if (!state.selectedActivityId) {
    setMessage("detail-message", "请先选择活动", true);
    return;
  }
  const operatorUserId = document.getElementById("operator-user-id").value.trim();
  const reason = document.getElementById("offline-reason").value.trim();
  if (!operatorUserId) {
    setMessage("detail-message", "下线前请填写操作人", true);
    return;
  }
  const response = await fetchJson(`/api/admin/activities/${state.selectedActivityId}/offline`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operator_user_id: operatorUserId, reason }),
  });
  if (!response.ok) {
    setMessage("detail-message", response.error || "下线失败", true);
    return;
  }
  setMessage("detail-message", "活动已下线");
  await loadActivities();
  await loadActivityDetail(state.selectedActivityId);
}

async function deleteUserCard(cardId, userId) {
  const response = await fetchJson(`/api/user/cards/${cardId}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId }),
  });
  if (!response.ok) {
    setMessage("user-card-list-message", response.error || "删除失败", true);
    return;
  }
  setMessage("user-card-list-message", `已删除卡片 ID: ${cardId}`);
  if (state.selectedUserCardId === cardId) {
    state.selectedUserCardId = null;
    state.selectedUserCardUserId = null;
    hideUserCardDetail();
  }
  await loadUserCards();
}

async function beginEditUserCard(cardId, userId) {
  const response = await fetchJson(`/api/user/cards/${cardId}?user_id=${encodeURIComponent(userId)}`);
  if (!response.ok) {
    setMessage("user-card-list-message", response.error || "加载卡片详情失败", true);
    return;
  }
  const form = document.getElementById("user-card-form");
  const card = response.data;
  state.editingUserCardId = card.id;
  form.elements.editing_user_card_id.value = String(card.id);
  form.elements.user_id.value = card.user_id || "";
  form.elements.issuer_bank_code.value = card.issuer_bank_code || "";
  form.elements.issuer_bank_name.value = card.issuer_bank_name || "";
  form.elements.country_code.value = card.country_code || "";
  form.elements.region_code.value = card.region_code || "";
  form.elements.card_network_code.value = card.card_network_code || "";
  form.elements.card_network_name.value = card.card_network_name || "";
  form.elements.card_product_code.value = card.card_product_code || "";
  form.elements.card_product_name.value = card.card_product_name || "";
  form.elements.card_level_code.value = card.card_level_code || "";
  form.elements.card_level_name.value = card.card_level_name || "";
  form.elements.card_type_code.value = card.card_type_code || "";
  form.elements.card_artifact_last4.value = card.card_artifact_last4 || "";
  form.elements.alias.value = card.alias || "";
  document.getElementById("user-card-submit-btn").textContent = "保存修改";
  document.getElementById("cancel-user-card-edit-btn").classList.remove("hidden");
  setMessage("user-card-form-message", `正在编辑卡片 ID: ${card.id}`);
  form.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function handleImageSelect() {
  const file = document.getElementById("image-file-input").files[0];
  if (!file) {
    return;
  }
  const previewUrl = URL.createObjectURL(file);
  const imagePreview = document.getElementById("image-preview");
  imagePreview.src = previewUrl;
  imagePreview.classList.remove("hidden");
  setMessage("upload-message", `已选择图片：${file.name}`);
}

async function uploadImage(file) {
  const body = new FormData();
  body.append("file", file);
  return fetchJson("/api/admin/uploads/images", {
    method: "POST",
    body,
  });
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

function normalizeFormPayload(formData) {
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
    normalized[key] = value.trim();
  });
  return normalized;
}

function resetActivityForm(clearMessage = true) {
  document.getElementById("activity-form").reset();
  document.getElementById("image-url-input").value = "";
  const preview = document.getElementById("image-preview");
  preview.classList.add("hidden");
  preview.removeAttribute("src");
  if (state.metadata) {
    fillSelect("activity-type-select", state.metadata.activity_types, "请选择活动归属类型", "bank");
    fillSelect("event-type-select", state.metadata.event_types, "请选择事件类型");
    fillSelect("urgency-level-select", state.metadata.urgency_levels, "请选择紧迫程度", "normal");
    fillSelect("card-level-select", state.metadata.card_levels, "不限卡等级", "");
    fillSelect("card-type-select", state.metadata.card_types, "不限卡种", "");
  }
  if (clearMessage) {
    setMessage("form-message", "");
    setMessage("upload-message", "支持上传活动截图，图片会保存在本地。");
  }
}

function resetUserCardForm(clearMessage = true) {
  document.getElementById("user-card-form").reset();
  state.editingUserCardId = null;
  document.getElementById("editing-user-card-id").value = "";
  document.getElementById("user-card-submit-btn").textContent = "保存用户卡";
  document.getElementById("cancel-user-card-edit-btn").classList.add("hidden");
  if (state.metadata) {
    fillSelect("user-card-level-select", userCardLevelOptions(), "请选择卡等级");
    fillSelect("user-card-type-select", userCardTypeOptions(), "请选择卡种");
  }
  if (clearMessage) {
    setMessage("user-card-form-message", "");
  }
}

function hideUserCardDetail() {
  document.getElementById("empty-user-card-detail").classList.remove("hidden");
  document.getElementById("user-card-detail").classList.add("hidden");
  setMessage("user-card-detail-message", "");
}

function normalizeBasicPayload(formData) {
  const raw = Object.fromEntries(formData.entries());
  return Object.fromEntries(
    Object.entries(raw)
      .filter(([, value]) => value !== "")
      .map(([key, value]) => [key, value.trim()]),
  );
}

function syncUserCardFilterUserId(userId) {
  const filterForm = document.getElementById("user-card-filter-form");
  filterForm.elements.user_id.value = userId;
  state.userCardFilters = { ...state.userCardFilters, user_id: userId };
}

function userCardTypeOptions() {
  return [
    { code: "credit", label: "信用卡" },
    { code: "debit", label: "借记卡" },
  ];
}

function userCardLevelOptions() {
  return [
    { code: "standard", label: "普卡" },
    { code: "gold", label: "金卡" },
    { code: "platinum", label: "白金卡" },
    { code: "world", label: "世界卡" },
    { code: "infinite", label: "无限卡" },
  ];
}

function setMessage(elementId, message, isError = false) {
  const element = document.getElementById(elementId);
  element.textContent = message;
  element.style.color = isError ? "var(--danger)" : "var(--muted)";
}

function badgeClass(lifecycleStatus) {
  return lifecycleBadgeClassMap[lifecycleStatus] || "badge-offline";
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}
