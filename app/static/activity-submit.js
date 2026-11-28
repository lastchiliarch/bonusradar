const activitySubmitState = {
  account: null,
  activityMetadata: null,
  userCardMetadata: null,
};

document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("activity-submit-form").addEventListener("submit", handleSubmitActivity);
  document.getElementById("submit-network-select").addEventListener("change", handleNetworkChange);
  document.getElementById("submit-quick-fill-image-input").addEventListener("change", handleQuickFillImageSelect);
  document.getElementById("submit-quick-fill-btn").addEventListener("click", handleQuickFill);
  document.getElementById("submit-image-file-input").addEventListener("change", handleSubmissionImageSelect);
  await loadSubmissionMetadata();
  await hydrateSubmissionAccount();
});

async function loadSubmissionMetadata() {
  const [activityResponse, userCardResponse] = await Promise.all([
    fetchJson("/api/meta/activity-options"),
    loadUserCardMetadata(true),
  ]);
  if (!activityResponse.ok) {
    setMessage("activity-submit-message", activityResponse.error || "活动元数据加载失败", true);
    return;
  }
  activitySubmitState.activityMetadata = activityResponse.data;
  activitySubmitState.userCardMetadata = userCardResponse;
  fillSelect("submit-event-type-select", activityResponse.data.event_types, "请选择事件类型");
  fillSelect("submit-card-type-select", activityResponse.data.card_types, "不限卡种", "");
  fillSelect("submit-network-select", userCardResponse.networks, "请选择卡组织", "", false);
  fillLevelOptions("");
}

async function hydrateSubmissionAccount() {
  const response = await fetchJson("/api/account/profile");
  if (!response.ok || response.data?.status_label !== "active" || !response.data?.user_uid) {
    renderLoggedOutSubmissionState();
    return;
  }
  activitySubmitState.account = response.data;
  renderLoggedInSubmissionState(response.data);
  await loadMySubmissions();
}

function renderLoggedOutSubmissionState() {
  document.getElementById("activity-submit-auth-empty").classList.remove("hidden");
  document.getElementById("activity-submit-auth-ready").classList.add("hidden");
  document.getElementById("activity-submit-user-badge").textContent = "等待登录";
  document.getElementById("activity-submit-user-badge").className = "badge badge-pending";
  document.getElementById("activity-submit-btn").disabled = true;
}

function renderLoggedInSubmissionState(account) {
  document.getElementById("activity-submit-auth-empty").classList.add("hidden");
  document.getElementById("activity-submit-auth-ready").classList.remove("hidden");
  document.getElementById("activity-submit-user-email").textContent = account.email || "-";
  document.getElementById("activity-submit-user-copy").textContent = `提交后会绑定到 ${account.user_uid}，审核通过后自动转正式活动。`;
  document.getElementById("activity-submit-user-badge").textContent = "已登录";
  document.getElementById("activity-submit-user-badge").className = "badge badge-online";
  document.getElementById("activity-submit-btn").disabled = false;
}

function formatEstimatedValue(amount) {
  if (amount == null || Number.isNaN(Number(amount))) return "-";
  return `预估 ¥${Number(amount).toFixed(amount % 1 === 0 ? 0 : 2)}`;
}

async function handleSubmitActivity(event) {
  event.preventDefault();
  if (!activitySubmitState.account?.user_uid) {
    setMessage("activity-submit-message", "请先登录后再投稿", true);
    return;
  }
  const payload = normalizeActivityPayload(new FormData(event.currentTarget));
  const imageInput = document.getElementById("submit-image-file-input");
  const quickFillImageInput = document.getElementById("submit-quick-fill-image-input");
  const selectedImage = imageInput.files[0] || quickFillImageInput.files[0];
  if (selectedImage) {
    const uploadResult = await uploadSubmissionImage(selectedImage);
    if (!uploadResult.ok) {
      setMessage("activity-submit-message", uploadResult.error || "图片上传失败", true);
      return;
    }
    payload.image_url = uploadResult.data.image_url;
    payload.image_asset_id = uploadResult.data.image_asset_id;
    document.getElementById("submit-image-url-input").value = uploadResult.data.image_url;
    document.getElementById("submit-image-asset-id-input").value = String(uploadResult.data.image_asset_id || "");
  }
  payload.user_id = activitySubmitState.account.user_uid;
  const response = await fetchJson("/api/user/activities", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    setMessage("activity-submit-message", response.error || "投稿失败", true);
    return;
  }
  setMessage("activity-submit-message", `投稿成功，活动 ID: ${response.data.id}`);
  document.getElementById("activity-submit-success").classList.remove("hidden");
  document.getElementById("activity-submit-success-copy").textContent =
    `活动 ${response.data.id} 已进入待审核，当前不会公开展示，也不会立即推送。`;
  event.currentTarget.reset();
  document.getElementById("submit-image-url-input").value = "";
  document.getElementById("submit-image-asset-id-input").value = "";
  document.getElementById("submit-image-preview").classList.add("hidden");
  document.getElementById("submit-quick-fill-image-preview").classList.add("hidden");
  fillSelect("submit-network-select", activitySubmitState.userCardMetadata.networks, "请选择卡组织", "", false);
  fillLevelOptions("");
  await loadMySubmissions();
}

async function loadMySubmissions() {
  const response = await fetchJson("/api/user/activities?page=1&page_size=10");
  const empty = document.getElementById("activity-submit-list-empty");
  const list = document.getElementById("activity-submit-list");
  if (!response.ok || !(response.data.items || []).length) {
    empty.classList.remove("hidden");
    list.innerHTML = "";
    return;
  }
  empty.classList.add("hidden");
  list.innerHTML = (response.data.items || []).map((item) => `
    <article class="activity-card">
      <div class="activity-card-header">
        <div>
          <h4>${escapeHtml(item.title || "未命名投稿")}</h4>
          <p class="muted">${escapeHtml(item.summary || item.reward_detail || item.event_type_label || "-")}</p>
        </div>
        <span class="badge ${badgeClassForLifecycle(item.lifecycle_status_label)}">${escapeHtml(item.lifecycle_status_label || "-")}</span>
      </div>
      <div class="activity-card-meta">
        <span>${escapeHtml(item.issuer_bank_name || item.issuer_bank_code || "-")}</span>
        <span>${escapeHtml(formatBeijingDate(item.start_at))} 起</span>
        <span>${escapeHtml(formatEstimatedValue(item.estimated_value_amount))}</span>
        <span>更新于 ${escapeHtml(formatBeijingDateTime(item.updated_at))}</span>
      </div>
    </article>
  `).join("");
}

function handleNetworkChange() {
  fillLevelOptions(document.getElementById("submit-network-select").value);
}

function fillLevelOptions(networkCode) {
  fillSelect(
    "submit-card-level-select",
    levelOptionsForNetwork(activitySubmitState.userCardMetadata, networkCode),
    "不限卡等级",
    "",
    false,
  );
}

function badgeClassForLifecycle(label) {
  if (label === "online") return "badge-online";
  if (label === "ready") return "badge-ready";
  if (label === "pending_review") return "badge-pending";
  if (label === "offline" || label === "deleted" || label === "invalid") return "badge-offline";
  return "badge-pending";
}

function handleQuickFillImageSelect() {
  const file = document.getElementById("submit-quick-fill-image-input").files[0];
  if (!file) return;
  const previewUrl = URL.createObjectURL(file);
  const imagePreview = document.getElementById("submit-quick-fill-image-preview");
  imagePreview.src = previewUrl;
  imagePreview.classList.remove("hidden");
  setMessage("submit-quick-fill-message", `已选择截图：${file.name}`);
}

function handleSubmissionImageSelect() {
  const file = document.getElementById("submit-image-file-input").files[0];
  if (!file) return;
  const previewUrl = URL.createObjectURL(file);
  const imagePreview = document.getElementById("submit-image-preview");
  imagePreview.src = previewUrl;
  imagePreview.classList.remove("hidden");
  setMessage("submit-upload-message", `已选择活动图：${file.name}`);
}

async function handleQuickFill() {
  if (!activitySubmitState.account?.user_uid) {
    setMessage("submit-quick-fill-message", "请先登录后再使用智能预填。", true);
    return;
  }
  const note = document.getElementById("submit-quick-fill-note").value.trim();
  const file = document.getElementById("submit-quick-fill-image-input").files[0];
  if (!note && !file) {
    setMessage("submit-quick-fill-message", "先输入一句话或上传截图，再执行智能预填。", true);
    return;
  }
  setMessage("submit-quick-fill-message", "正在解析截图并预填表单...");
  const body = new FormData();
  if (note) body.append("note", note);
  if (file) body.append("file", file);
  const response = await fetchJson("/api/activity-drafts/parse", { method: "POST", body });
  if (!response.ok) {
    setMessage("submit-quick-fill-message", response.error || "智能预填失败", true);
    return;
  }
  applyActivityDraft(document.getElementById("activity-submit-form"), response.data.parsed_fields || {});
  if (response.data.parsed_fields?.card_network_code) {
    handleNetworkChange();
  }
  const warnings = response.data.warnings || [];
  const message = warnings.length
    ? `已预填，可重点检查：${warnings.slice(0, 3).join("；")}`
    : "已根据一句话和截图完成预填，请直接校对后提交。";
  setMessage("submit-quick-fill-message", message);
}

function uploadSubmissionImage(file) {
  const body = new FormData();
  body.append("file", file);
  return fetchJson("/api/user/uploads/images", { method: "POST", body });
}
