const cardCatalogState = {
  metadata: null,
  candidates: [],
};

document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("refresh-card-catalog-btn").addEventListener("click", loadCardCatalog);
  document.getElementById("card-issuer-form").addEventListener("submit", handleSaveIssuer);
  document.getElementById("card-product-form").addEventListener("submit", handleSaveProduct);
  document.getElementById("card-alias-form").addEventListener("submit", handleSaveAlias);
  document.getElementById("card-candidate-list").addEventListener("click", handleCandidateAction);
  await loadCardCatalog();
});

async function loadCardCatalog() {
  const [catalogResponse, candidateResponse] = await Promise.all([
    fetchJson("/api/admin/card-catalog"),
    fetchJson("/api/admin/card-catalog/candidates"),
  ]);
  if (!catalogResponse.ok) {
    setMessage("card-catalog-save-message", catalogResponse.error || "加载卡字典失败", true);
    return;
  }
  if (!candidateResponse.ok) {
    setMessage("card-candidate-message", candidateResponse.error || "加载候选失败", true);
    return;
  }
  cardCatalogState.metadata = catalogResponse.data;
  cardCatalogState.candidates = candidateResponse.data.items || [];
  renderCardCatalog(catalogResponse.data);
  renderCandidateList(cardCatalogState.candidates);
}

function renderCardCatalog(metadata) {
  const banks = metadata.banks || [];
  const products = metadata.products || [];
  const aliases = metadata.aliases || [];
  document.getElementById("card-catalog-summary").innerHTML = [
    `<span class="summary-chip">发卡行 ${banks.length}</span>`,
    `<span class="summary-chip">卡产品 ${products.length}</span>`,
    `<span class="summary-chip subtle">别名 ${aliases.length}</span>`,
  ].join("");
  renderIssuerList(banks);
  renderProductList(products);
  renderAliasList(aliases);
}

function renderCandidateList(items) {
  const root = document.getElementById("card-candidate-list");
  document.getElementById("card-candidate-summary").innerHTML = `<span class="summary-chip subtle">待处理 ${items.length}</span>`;
  root.innerHTML = items.length ? items.map((item) => `
    <article class="activity-card user-card-item">
      <div class="activity-card-header">
        <div>
          <p class="activity-card-kicker">${escapeHtml(item.target_type)} / ${escapeHtml(item.last_source || "-")}</p>
          <h4>${escapeHtml(item.input_text)}</h4>
        </div>
        <span class="badge badge-pending">x${escapeHtml(item.occurrence_count)}</span>
      </div>
      <div class="activity-card-meta">
        <span>规范化键：${escapeHtml(item.normalized_input)}</span>
        <span>最近出现：${escapeHtml(item.last_seen_at || "-")}</span>
      </div>
      <div class="form-grid top-gap">
        <label>
          <span>归并到 code</span>
          <input id="candidate-target-${item.id}" placeholder="future_hk / future_signature" />
        </label>
      </div>
      <div class="form-actions top-gap">
        <button class="primary-button" type="button" data-action="resolve" data-id="${item.id}">归并候选</button>
        <button class="ghost-button" type="button" data-action="ignore" data-id="${item.id}">忽略</button>
      </div>
    </article>
  `).join("") : `<div class="empty-state">暂无待处理候选</div>`;
}

function renderIssuerList(items) {
  const root = document.getElementById("card-issuer-list");
  root.innerHTML = items.length ? items.map((item) => `
    <article class="activity-card user-card-item">
      <div class="activity-card-header">
        <div>
          <p class="activity-card-kicker">${escapeHtml(item.code)}</p>
          <h4>${escapeHtml(item.label)}</h4>
        </div>
        <span class="badge badge-ready">issuer</span>
      </div>
    </article>
  `).join("") : `<div class="empty-state">暂无发卡行</div>`;
}

function renderProductList(items) {
  const root = document.getElementById("card-product-list");
  root.innerHTML = items.length ? items.map((item) => `
    <article class="activity-card user-card-item">
      <div class="activity-card-header">
        <div>
          <p class="activity-card-kicker">${escapeHtml(item.code)}</p>
          <h4>${escapeHtml(item.label)}</h4>
        </div>
        <span class="badge badge-online">product</span>
      </div>
      <div class="activity-card-meta">
        <span>发卡行：${escapeHtml(item.issuer_bank_code || "-")}</span>
        <span>卡组织：${escapeHtml(item.card_network_code || "-")}</span>
        <span>发行地：${escapeHtml(item.country_code || "-")} / ${escapeHtml(item.region_code || "-")}</span>
        <span>卡等级：${escapeHtml(item.card_level_code || "-")}</span>
        <span>卡种：${escapeHtml(item.card_type_code || "-")}</span>
      </div>
    </article>
  `).join("") : `<div class="empty-state">暂无卡产品</div>`;
}

function renderAliasList(items) {
  const root = document.getElementById("card-alias-list");
  root.innerHTML = items.length ? items.slice(0, 120).map((item) => `
    <article class="activity-card user-card-item">
      <div class="activity-card-header">
        <div>
          <p class="activity-card-kicker">${escapeHtml(item.target_type)} / ${escapeHtml(item.target_code)}</p>
          <h4>${escapeHtml(item.alias_text)}</h4>
        </div>
        <span class="badge badge-pending">${escapeHtml(item.normalized_alias)}</span>
      </div>
      <div class="activity-card-meta">
        <span>创建人：${escapeHtml(item.created_by || "-")}</span>
        <span>创建时间：${escapeHtml(item.created_at || "-")}</span>
      </div>
    </article>
  `).join("") : `<div class="empty-state">暂无别名</div>`;
}

async function handleSaveIssuer(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const response = await fetchJson("/api/admin/card-catalog/issuers", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) return setMessage("card-catalog-save-message", response.error || "保存发卡行失败", true);
  setMessage("card-catalog-save-message", `已保存发卡行 ${response.data.code}`);
  event.target.reset();
  await loadCardCatalog();
}

async function handleSaveProduct(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const response = await fetchJson("/api/admin/card-catalog/products", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) return setMessage("card-catalog-save-message", response.error || "保存卡产品失败", true);
  setMessage("card-catalog-save-message", `已保存卡产品 ${response.data.code}`);
  event.target.reset();
  await loadCardCatalog();
}

async function handleSaveAlias(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const response = await fetchJson("/api/admin/card-catalog/aliases", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) return setMessage("card-alias-message", response.error || "保存别名失败", true);
  setMessage("card-alias-message", `已保存别名 ${response.data.alias_text} -> ${response.data.target_code}`);
  event.target.reset();
  await loadCardCatalog();
}

async function handleCandidateAction(event) {
  const button = event.target.closest("button[data-action]");
  if (!button) return;
  const candidateId = button.dataset.id;
  const action = button.dataset.action;
  if (!candidateId || !action) return;
  if (action === "resolve") {
    return handleResolveCandidate(candidateId);
  }
  if (action === "ignore") {
    return handleIgnoreCandidate(candidateId);
  }
}

async function handleResolveCandidate(candidateId) {
  const input = document.getElementById(`candidate-target-${candidateId}`);
  const targetCode = input?.value?.trim();
  if (!targetCode) {
    return setMessage("card-candidate-message", "请先输入要归并的目标 code", true);
  }
  const response = await fetchJson(`/api/admin/card-catalog/candidates/${candidateId}/resolve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ target_code: targetCode }),
  });
  if (!response.ok) return setMessage("card-candidate-message", response.error || "归并候选失败", true);
  setMessage("card-candidate-message", `已归并候选 ${response.data.candidate.input_text} -> ${response.data.alias.target_code}`);
  await loadCardCatalog();
}

async function handleIgnoreCandidate(candidateId) {
  const response = await fetchJson(`/api/admin/card-catalog/candidates/${candidateId}/ignore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: "ignored from admin page" }),
  });
  if (!response.ok) return setMessage("card-candidate-message", response.error || "忽略候选失败", true);
  setMessage("card-candidate-message", `已忽略候选 ${response.data.input_text}`);
  await loadCardCatalog();
}
