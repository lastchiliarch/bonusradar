const state = { page: 1, pageSize: 20, total: 0, filters: {}, metadata: null };

document.addEventListener("DOMContentLoaded", async () => {
  try {
    state.metadata = await loadUserCardMetadata();
  } catch (error) {
    setMessage("user-card-list-message", error.message || "加载配置失败", true);
    return;
  }
  fillSelect("user-card-filter-type-select", userCardTypeOptions(), "全部卡种", "", false);
  document.getElementById("user-card-filter-form").addEventListener("submit", handleApplyFilters);
  document.getElementById("clear-user-card-filter-btn").addEventListener("click", clearFilters);
  document.getElementById("refresh-user-card-btn").addEventListener("click", () => loadUserCards());
  document.getElementById("user-card-prev-page-btn").addEventListener("click", () => changePage(-1));
  document.getElementById("user-card-next-page-btn").addEventListener("click", () => changePage(1));
  const userId = getQueryParam("user_id");
  if (userId) {
    document.querySelector('#user-card-filter-form [name="user_id"]').value = userId;
    state.filters.user_id = userId;
    await loadUserCards();
  }
});

async function handleApplyFilters(event) {
  event.preventDefault();
  const raw = Object.fromEntries(new FormData(event.target).entries());
  if (!raw.user_id) return setMessage("user-card-list-message", "请先填写用户 ID", true);
  state.page = 1;
  state.pageSize = Number(raw.page_size || 20);
  state.filters = Object.fromEntries(Object.entries(raw).filter(([, value]) => value !== ""));
  await loadUserCards();
}

function clearFilters() {
  document.getElementById("user-card-filter-form").reset();
  fillSelect("user-card-filter-type-select", userCardTypeOptions(), "全部卡种", "", false);
  state.page = 1;
  state.pageSize = 20;
  state.total = 0;
  state.filters = {};
  document.getElementById("user-card-list").innerHTML = "";
  document.getElementById("user-card-summary").textContent = "请输入用户 ID 后查询";
  document.getElementById("user-card-page-indicator").textContent = "";
  setMessage("user-card-list-message", "");
}

function changePage(delta) {
  const nextPage = state.page + delta;
  if (nextPage <= 0) return;
  const maxPage = Math.max(1, Math.ceil(state.total / state.pageSize));
  if (nextPage > maxPage) return;
  state.page = nextPage;
  loadUserCards();
}

async function loadUserCards() {
  const listRoot = document.getElementById("user-card-list");
  if (!state.filters.user_id) {
    listRoot.innerHTML = `<div class="empty-state">输入用户 ID 后即可查看该用户的持卡列表</div>`;
    return;
  }
  const params = new URLSearchParams({ ...state.filters, page: String(state.page), page_size: String(state.pageSize) });
  const response = await fetchJson(`/api/user/cards?${params.toString()}`);
  if (!response.ok) {
    listRoot.innerHTML = `<div class="empty-state">${escapeHtml(response.error || "加载失败")}</div>`;
    return setMessage("user-card-list-message", response.error || "加载失败", true);
  }
  const { items, total, page, page_size } = response.data;
  state.total = total;
  state.page = page;
  state.pageSize = page_size;
  document.getElementById("user-card-summary").textContent = `共 ${total} 张卡`;
  document.getElementById("user-card-page-indicator").textContent = `第 ${page} 页 / 共 ${Math.max(1, Math.ceil(total / page_size))} 页`;
  if (!items.length) {
    listRoot.innerHTML = `<div class="empty-state">当前筛选条件下没有用户卡</div>`;
    return;
  }
  listRoot.innerHTML = items.map((item) => `
    <article class="activity-card user-card-item">
      <div class="activity-card-header">
        <div>
          <h4>${escapeHtml(item.alias || findOptionLabel(state.metadata.products, item.card_product_code, item.card_product_code || "未命名卡片"))}</h4>
          <p class="muted">${escapeHtml(item.user_id)} / ${escapeHtml(findOptionLabel(state.metadata.banks, item.issuer_bank_code, item.issuer_bank_code || "-"))}</p>
        </div>
        <span class="badge badge-ready">${escapeHtml(item.card_type_label || item.card_type_code || "未设置卡种")}</span>
      </div>
      <div class="activity-card-meta">
        <span>${escapeHtml(findOptionLabel(state.metadata.products, item.card_product_code, item.card_product_code || "-"))}</span>
        <span>${escapeHtml(item.country_code || "-")} / ${escapeHtml(item.region_code || "-")}</span>
        <span>${escapeHtml(findOptionLabel(state.metadata.networks, item.card_network_code, item.card_network_code || "-"))} / ${escapeHtml(findUserCardLevelLabel(state.metadata, item.card_network_code, item.card_level_code, item.card_level_code || "-"))}</span>
      </div>
      <div class="activity-card-actions">
        <span class="muted">更新时间：${escapeHtml(item.updated_at)}</span>
        <div class="inline-actions">
          <a class="ghost-button" href="/admin/user-cards/detail?user_id=${encodeURIComponent(item.user_id)}&card_id=${item.id}">查看详情</a>
          <a class="ghost-button" href="/admin/user-cards/new?user_id=${encodeURIComponent(item.user_id)}&card_id=${item.id}">编辑</a>
          <button class="danger-button delete-user-card-btn" type="button" data-id="${item.id}" data-user-id="${escapeHtml(item.user_id)}">删除</button>
        </div>
      </div>
    </article>
  `).join("");
  listRoot.querySelectorAll(".delete-user-card-btn").forEach((button) => {
    button.addEventListener("click", () => deleteUserCard(Number(button.dataset.id), button.dataset.userId));
  });
}

async function deleteUserCard(cardId, userId) {
  const response = await fetchJson(`/api/user/cards/${cardId}`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: userId }),
  });
  if (!response.ok) return setMessage("user-card-list-message", response.error || "删除失败", true);
  setMessage("user-card-list-message", `已删除卡片 ID: ${cardId}`);
  await loadUserCards();
}
