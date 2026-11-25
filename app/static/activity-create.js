const ACTIVITY_DRAFT_STORAGE_KEY = "bonusraders_admin_activity_defaults";
const activityFormState = { activityMetadata: null, userCardMetadata: null };

document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("activity-form").addEventListener("submit", handleCreateActivity);
  document.getElementById("reset-form-btn").addEventListener("click", resetActivityForm);
  document.getElementById("image-file-input").addEventListener("change", handleImageSelect);
  document.getElementById("quick-fill-image-input").addEventListener("change", handleQuickFillImageSelect);
  document.getElementById("quick-fill-btn").addEventListener("click", handleQuickFill);
  document.getElementById("activity-network-select").addEventListener("change", handleNetworkChange);
  document.getElementById("claim-reminder-enabled-input").addEventListener("change", syncClaimReminderFields);
  await loadMetadata();
  hydrateActivityDefaults();
  syncClaimReminderFields();
});

async function loadMetadata() {
  const [activityResponse, userCardMetadata] = await Promise.all([
    fetchJson("/api/meta/activity-options"),
    loadUserCardMetadata(true),
  ]);
  if (!activityResponse.ok) {
    setMessage("form-message", "活动元数据加载失败", true);
    return;
  }
  activityFormState.activityMetadata = activityResponse.data;
  activityFormState.userCardMetadata = userCardMetadata;
  fillSelect("activity-type-select", activityResponse.data.activity_types, "请选择活动归属类型", "bank");
  fillSelect("event-type-select", activityResponse.data.event_types, "请选择事件类型");
  fillSelect("urgency-level-select", activityResponse.data.urgency_levels, "请选择紧迫程度", "normal");
  fillSelect("card-type-select", activityResponse.data.card_types, "不限卡种", "");
  fillSelect("activity-network-select", userCardMetadata.networks, "请选择卡组织", "", false);
  fillLevelOptions("");
  syncNetworkDerivedFields();
}

async function handleCreateActivity(event) {
  event.preventDefault();
  const payload = normalizeActivityPayload(new FormData(event.target));
  const imageInput = document.getElementById("image-file-input");
  const quickFillImageInput = document.getElementById("quick-fill-image-input");
  const selectedImage = imageInput.files[0] || quickFillImageInput.files[0];
  if (selectedImage) {
    const uploadResult = await uploadImage(selectedImage);
    if (!uploadResult.ok) {
      setMessage("form-message", uploadResult.error || "图片上传失败", true);
      return;
    }
    payload.image_url = uploadResult.data.image_url;
    payload.image_asset_id = uploadResult.data.image_asset_id;
    document.getElementById("image-url-input").value = uploadResult.data.image_url;
    document.getElementById("image-asset-id-input").value = String(uploadResult.data.image_asset_id || "");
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
  persistActivityDefaults(payload);
  setMessage("form-message", `录入成功，活动 ID: ${response.data.id}`);
  const manageLink = document.getElementById("activity-manage-link");
  manageLink.href = `/admin/activities/manage?activity_id=${response.data.id}&created_by=${encodeURIComponent(payload.created_by || "")}`;
  const publicLink = document.getElementById("activity-public-link");
  publicLink.href = `/activities/${response.data.id}`;
  document.getElementById("activity-create-success-copy").textContent =
    `活动 ${response.data.id} 已保存，建议下一步去管理页核验和上线。`;
  document.getElementById("activity-create-success").classList.remove("hidden");
  resetActivityForm(false);
}

function resetActivityForm(clearMessage = true) {
  document.getElementById("activity-form").reset();
  document.getElementById("image-url-input").value = "";
  document.getElementById("image-asset-id-input").value = "";
  const preview = document.getElementById("image-preview");
  preview.classList.add("hidden");
  preview.removeAttribute("src");
  if (clearMessage) {
    setMessage("form-message", "");
    setMessage("upload-message", "支持上传活动截图，活动详情页会通过临时签名地址预览和下载。");
    document.getElementById("activity-create-success").classList.add("hidden");
  }
  void loadMetadata();
  syncClaimReminderFields();
}

function handleImageSelect() {
  const file = document.getElementById("image-file-input").files[0];
  if (!file) return;
  const previewUrl = URL.createObjectURL(file);
  const imagePreview = document.getElementById("image-preview");
  imagePreview.src = previewUrl;
  imagePreview.classList.remove("hidden");
  setMessage("upload-message", `已选择图片：${file.name}`);
}

function handleQuickFillImageSelect() {
  const file = document.getElementById("quick-fill-image-input").files[0];
  if (!file) return;
  const previewUrl = URL.createObjectURL(file);
  const imagePreview = document.getElementById("quick-fill-image-preview");
  imagePreview.src = previewUrl;
  imagePreview.classList.remove("hidden");
  setMessage("quick-fill-message", `已选择截图：${file.name}`);
}

async function handleQuickFill() {
  const note = document.getElementById("quick-fill-note").value.trim();
  const file = document.getElementById("quick-fill-image-input").files[0];
  if (!note && !file) {
    setMessage("quick-fill-message", "先输入一句话或上传截图，再执行智能预填。", true);
    return;
  }
  setMessage("quick-fill-message", "正在解析截图并预填表单...");
  const body = new FormData();
  if (note) body.append("note", note);
  if (file) body.append("file", file);
  const response = await fetchJson("/api/activity-drafts/parse", { method: "POST", body });
  if (!response.ok) {
    setMessage("quick-fill-message", response.error || "智能预填失败", true);
    return;
  }
  applyActivityDraft(document.getElementById("activity-form"), response.data.parsed_fields || {});
  if (response.data.parsed_fields?.card_network_code) {
    handleNetworkChange();
  }
  const warnings = response.data.warnings || [];
  const message = warnings.length
    ? `已预填，可重点检查：${warnings.slice(0, 3).join("；")}`
    : "已根据一句话和截图完成预填，请直接校对后提交。";
  setMessage("quick-fill-message", message);
}

function uploadImage(file) {
  const body = new FormData();
  body.append("file", file);
  return fetchJson("/api/admin/uploads/images", { method: "POST", body });
}

function hydrateActivityDefaults() {
  const raw = localStorage.getItem(ACTIVITY_DRAFT_STORAGE_KEY);
  if (!raw) return;
  try {
    const defaults = JSON.parse(raw);
    if (defaults.created_by) document.getElementById("activity-form").elements.created_by.value = defaults.created_by;
    if (defaults.issuer_bank_code) document.getElementById("activity-form").elements.issuer_bank_code.value = defaults.issuer_bank_code;
    if (defaults.card_network_code) document.getElementById("activity-form").elements.card_network_code.value = defaults.card_network_code;
    handleNetworkChange();
  } catch (_error) {
    // ignore invalid local state
  }
}

function persistActivityDefaults(payload) {
  localStorage.setItem(
    ACTIVITY_DRAFT_STORAGE_KEY,
    JSON.stringify({
      created_by: payload.created_by || "",
      issuer_bank_code: payload.issuer_bank_code || "",
      card_network_code: payload.card_network_code || "",
    }),
  );
}

function handleNetworkChange() {
  syncNetworkDerivedFields();
}

function syncNetworkDerivedFields() {
  const networkCode = document.getElementById("activity-network-select").value;
  document.getElementById("activity-network-name-input").value =
    findOptionLabel(activityFormState.userCardMetadata?.networks, networkCode, "");
}

function fillLevelOptions() {
  fillSelect(
    "card-level-select",
    activityFormState.activityMetadata?.card_levels || [],
    "不限卡等级",
    "",
    false,
  );
}

function syncClaimReminderFields() {
  const enabled = document.getElementById("claim-reminder-enabled-input").checked;
  document.getElementById("claim-reminder-fields").classList.toggle("hidden", !enabled);
}
