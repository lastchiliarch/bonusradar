const selfCardState = { catalog: null, currentUser: null };

document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("self-card-form").addEventListener("submit", handleSubmit);
  document
    .getElementById("self-card-request-form")
    .addEventListener("submit", handleCardRequest);

  await loadRegionCatalog().catch(() => null);
  fillRegionProvinceSelect(document.getElementById("self-card-issue-province"), "");
  fillRegionCitySelect(document.getElementById("self-card-issue-city"), "", "");
  bindRegionPair(
    document.getElementById("self-card-issue-province"),
    document.getElementById("self-card-issue-city")
  );

  await loadCatalog();
  await loadCurrentUser();
});

async function loadCatalog() {
  const response = await fetchJson("/api/meta/card-catalog");
  if (!response.ok) {
    setMessage("self-card-form-message", response.error || "加载卡列表失败", true);
    return;
  }
  selfCardState.catalog = response.data;
  fillProductSelect(response.data.card_products.items || []);
}

function fillProductSelect(products) {
  const select = document.getElementById("self-card-product-select");
  if (!select) return;
  select.innerHTML = '<option value="">请选择你的卡</option>';
  const groups = new Map();
  products.forEach((product) => {
    const issuer = product.issuer_name || product.issuer_code || "其他";
    if (!groups.has(issuer)) {
      const group = document.createElement("optgroup");
      group.label = issuer;
      groups.set(issuer, group);
      select.appendChild(group);
    }
    const option = document.createElement("option");
    option.value = product.code;
    const name = product.alias ? `${product.alias}（${product.display_name}）` : product.display_name;
    const network = product.network_label ? ` · ${product.network_label}` : "";
    const level = product.level_label ? ` ${product.level_label}` : "";
    option.textContent = `${name}${network}${level}`;
    groups.get(issuer).appendChild(option);
  });
}

async function loadCurrentUser() {
  const response = await fetchJson("/api/account/profile");
  if (!response.ok) {
    document.getElementById("self-card-auth-empty").classList.remove("hidden");
    document.getElementById("self-card-auth-ready").classList.add("hidden");
    document.getElementById("self-card-user-badge").textContent = "等待登录";
    document.getElementById("self-card-user-badge").className = "badge badge-pending";
    document.getElementById("self-card-submit-btn").disabled = true;
    return;
  }
  selfCardState.currentUser = response.data;
  document.getElementById("self-card-auth-empty").classList.add("hidden");
  document.getElementById("self-card-auth-ready").classList.remove("hidden");
  document.getElementById("self-card-user-email").textContent = response.data.email || "-";
  document.getElementById("self-card-user-copy").textContent = "卡片会记到当前账户下。";
  document.getElementById("self-card-user-badge").textContent = "已登录";
  document.getElementById("self-card-user-badge").className = "badge badge-online";
  document.getElementById("self-card-submit-btn").disabled = false;
}

function readCardPayload(form) {
  const data = new FormData(form);
  const payload = { product_code: (data.get("product_code") || "").trim() };
  const nickname = (data.get("nickname") || "").trim();
  if (nickname) payload.nickname = nickname;
  const issueRegion = (data.get("issue_region_city") || data.get("issue_region_province") || "").trim();
  if (issueRegion) payload.issue_region = issueRegion;
  return payload;
}

async function findSavedCard(productCode) {
  if (!productCode) return null;
  const listed = await fetchJson("/api/user/cards?page=1&page_size=100");
  if (!listed.ok) return null;
  return (listed.data.items || []).find((card) => card.product_code === productCode) || null;
}

async function handleSubmit(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const payload = readCardPayload(form);
  if (!payload.product_code) {
    setMessage("self-card-form-message", "请先选择一张卡", true);
    return;
  }
  let response = await fetchJson("/api/user/cards", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok && response.networkError) {
    // 请求可能已经在服务端落库，只是响应没回来：查一次再决定要不要报错。
    const saved = await findSavedCard(payload.product_code);
    if (saved) {
      response = { ok: true, data: saved };
    }
  }
  if (!response.ok) {
    setMessage("self-card-form-message", response.error || "保存失败", true);
    return;
  }
  setMessage("self-card-form-message", "");
  document.getElementById("self-card-success").classList.remove("hidden");
  const savedLabel = response.data.display_name || response.data.product_name || response.data.product_code;
  document.getElementById("self-card-success-copy").textContent = `已保存：${savedLabel}`;
  form.reset();
}

async function handleCardRequest(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  const payload = {
    input_text: (data.get("input_text") || "").trim(),
    note: (data.get("note") || "").trim() || undefined,
  };
  const nickname = (data.get("nickname") || "").trim();
  if (nickname) payload.nickname = nickname;
  if (!payload.input_text) {
    setMessage("self-card-request-message", "请填写卡名", true);
    return;
  }
  const response = await fetchJson("/api/user/card-requests", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    setMessage("self-card-request-message", response.error || "提交失败", true);
    return;
  }
  setMessage("self-card-request-message", "已提交，运营补齐后会在列表里出现");
  form.reset();
}
