document.addEventListener("DOMContentLoaded", async () => {
  let metadata;
  try {
    metadata = await loadUserCardMetadata();
  } catch (error) {
    setMessage("user-card-detail-message", error.message || "加载配置失败", true);
    return;
  }
  document.getElementById("user-card-detail-form").addEventListener("submit", handleSubmit);
  document.getElementById("reload-user-card-detail-btn").addEventListener("click", () => {
    const userId = document.getElementById("detail-user-id-input").value.trim();
    const cardId = document.getElementById("detail-card-id-input").value.trim();
    if (userId && cardId) loadUserCardDetail(cardId, userId, metadata);
  });
  const userId = getQueryParam("user_id");
  const cardId = getQueryParam("card_id");
  if (userId) document.getElementById("detail-user-id-input").value = userId;
  if (cardId) document.getElementById("detail-card-id-input").value = cardId;
  if (userId && cardId) await loadUserCardDetail(cardId, userId, metadata);
});

async function handleSubmit(event) {
  event.preventDefault();
  const formData = Object.fromEntries(new FormData(event.target).entries());
  if (!formData.user_id || !formData.card_id) {
    return setMessage("user-card-detail-message", "请输入用户 ID 和卡片 ID", true);
  }
  const metadata = await loadUserCardMetadata();
  await loadUserCardDetail(formData.card_id, formData.user_id, metadata);
}

async function loadUserCardDetail(cardId, userId, metadata) {
  const response = await fetchJson(`/api/user/cards/${cardId}?user_id=${encodeURIComponent(userId)}`);
  if (!response.ok) return setMessage("user-card-detail-message", response.error || "加载详情失败", true);
  const card = response.data;
  document.getElementById("empty-user-card-detail").classList.add("hidden");
  document.getElementById("user-card-detail").classList.remove("hidden");
  const bankLabel = findOptionLabel(metadata.banks, card.issuer_bank_code, card.issuer_bank_code || "-");
  const productLabel = findOptionLabel(metadata.products, card.card_product_code, card.card_product_code || "-");
  const networkLabel = findOptionLabel(metadata.networks, card.card_network_code, card.card_network_code || "-");
  const levelLabel = findUserCardLevelLabel(metadata, card.card_network_code, card.card_level_code, card.card_level_code || "-");
  document.getElementById("user-card-detail-title").textContent = card.alias || productLabel || "未命名卡片";
  document.getElementById("user-card-detail-subtitle").textContent = `${card.user_id} / ${bankLabel}`;
  document.getElementById("user-card-detail-bank").textContent = bankLabel;
  document.getElementById("user-card-detail-product").textContent = productLabel;
  document.getElementById("user-card-detail-network").textContent = networkLabel;
  document.getElementById("user-card-detail-level").textContent = levelLabel;
  document.getElementById("user-card-detail-type").textContent = card.card_type_label || card.card_type_code || "-";
  document.getElementById("user-card-detail-region").textContent = `${card.country_code || "-"} / ${card.region_code || "-"}`;
  document.getElementById("user-card-detail-updated-at").textContent = card.updated_at || "-";
  document.getElementById("user-card-detail-alias").textContent = card.alias || "-";
  document.getElementById("user-card-detail-badges").innerHTML = `
    <span class="badge badge-ready">${escapeHtml(card.card_type_label || card.card_type_code || "未设置卡种")}</span>
    <span class="badge badge-online">${escapeHtml(levelLabel || "未设置等级")}</span>
  `;
  setMessage("user-card-detail-message", `卡片 ID: ${card.id}`);
}
