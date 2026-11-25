const state = { editingUserCardId: null, metadata: null };

document.addEventListener("DOMContentLoaded", async () => {
  try {
    state.metadata = await loadUserCardMetadata();
  } catch (error) {
    setMessage("user-card-form-message", error.message || "加载配置失败", true);
    return;
  }

  fillSelect("user-card-network-select", state.metadata.networks, "请选择卡组织", "", false);
  fillSelect("user-card-type-select", userCardTypeOptions(), "请选择卡种", "", false);
  fillLevelOptions("");

  document.getElementById("user-card-network-select").addEventListener("change", handleNetworkChange);
  document.getElementById("user-card-form").addEventListener("submit", handleSubmit);
  document.getElementById("reset-user-card-form-btn").addEventListener("click", () => resetForm());
  document.getElementById("cancel-user-card-edit-btn").addEventListener("click", () => resetForm());

  const cardId = getQueryParam("card_id");
  const userId = getQueryParam("user_id");
  const email = getQueryParam("email");
  if (userId && !cardId) {
    document.getElementById("user-card-form").elements.user_id.value = userId;
    setMessage("user-card-form-message", email ? `已为 ${email} 对应的用户填入 user_id` : "已自动填入 user_id");
  }
  if (cardId && userId) {
    await loadCardForEdit(cardId, userId);
  }
});

function handleNetworkChange() {
  fillLevelOptions(document.getElementById("user-card-network-select").value);
}

function fillLevelOptions(networkCode, defaultValue = "") {
  fillSelect(
    "user-card-level-select",
    levelOptionsForNetwork(state.metadata, networkCode),
    networkCode ? "请选择卡等级" : "请先选择卡组织",
    defaultValue,
    false,
  );
}

async function handleSubmit(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const response = await fetchJson(state.editingUserCardId ? `/api/user/cards/${state.editingUserCardId}` : "/api/user/cards", {
    method: state.editingUserCardId ? "PUT" : "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) return setMessage("user-card-form-message", response.error || "保存失败", true);
  setMessage("user-card-form-message", `${state.editingUserCardId ? "更新" : "保存"}成功，卡片 ID: ${response.data.id}`);
  if (!state.editingUserCardId) resetForm(false);
}

async function loadCardForEdit(cardId, userId) {
  const response = await fetchJson(`/api/user/cards/${cardId}?user_id=${encodeURIComponent(userId)}`);
  if (!response.ok) return setMessage("user-card-form-message", response.error || "加载失败", true);
  const form = document.getElementById("user-card-form");
  const card = response.data;
  state.editingUserCardId = card.id;
  document.getElementById("user-card-page-title").textContent = "编辑用户持卡信息";
  document.getElementById("user-card-submit-btn").textContent = "保存修改";
  document.getElementById("cancel-user-card-edit-btn").classList.remove("hidden");
  form.elements.editing_user_card_id.value = String(card.id);

  form.elements.user_id.value = card.user_id || "";
  form.elements.issuer_bank_code.value = card.issuer_bank_code || "";
  form.elements.card_network_code.value = card.card_network_code || "";
  fillLevelOptions(card.card_network_code || "", card.card_level_code || "");
  form.elements.card_product_code.value = card.card_product_code || "";
  form.elements.card_type_code.value = card.card_type_code || "";
  form.elements.country_code.value = card.country_code || "";
  form.elements.region_code.value = card.region_code || "";
  form.elements.alias.value = card.alias || "";
}

function resetForm(clearMessage = true) {
  document.getElementById("user-card-form").reset();
  state.editingUserCardId = null;
  document.getElementById("user-card-page-title").textContent = "录入用户持卡信息";
  document.getElementById("user-card-submit-btn").textContent = "保存用户卡";
  document.getElementById("cancel-user-card-edit-btn").classList.add("hidden");
  fillSelect("user-card-network-select", state.metadata.networks, "请选择卡组织", "", false);
  fillLevelOptions("");
  fillSelect("user-card-type-select", userCardTypeOptions(), "请选择卡种", "", false);
  if (clearMessage) setMessage("user-card-form-message", "");
}
