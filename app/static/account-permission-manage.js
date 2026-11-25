const accountPermissionState = { keyword: "" };

document.addEventListener("DOMContentLoaded", async () => {
  document.getElementById("account-permission-search-form").addEventListener("submit", handleSearchAccounts);
  document.getElementById("clear-account-permission-search-btn").addEventListener("click", clearAccountSearch);
  document.getElementById("refresh-account-permission-btn").addEventListener("click", () => loadAccounts());
  const keyword = getQueryParam("keyword");
  if (keyword) {
    document.querySelector('#account-permission-search-form [name="keyword"]').value = keyword;
    accountPermissionState.keyword = keyword;
    await loadAccounts();
  }
});

async function handleSearchAccounts(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  if (!payload.keyword) return setMessage("account-permission-message", "请先填写用户 ID 或邮箱", true);
  accountPermissionState.keyword = payload.keyword;
  await loadAccounts();
}

function clearAccountSearch() {
  document.getElementById("account-permission-search-form").reset();
  accountPermissionState.keyword = "";
  document.getElementById("account-permission-list").innerHTML = "";
  document.getElementById("account-permission-summary").textContent = "输入用户 ID 或邮箱后查询";
  setMessage("account-permission-message", "");
}

async function loadAccounts() {
  const listRoot = document.getElementById("account-permission-list");
  if (!accountPermissionState.keyword) {
    listRoot.innerHTML = `<div class="empty-state">输入用户 ID 或邮箱后即可查看该用户的投稿权限</div>`;
    return;
  }
  const response = await fetchJson(`/api/admin/accounts?keyword=${encodeURIComponent(accountPermissionState.keyword)}`);
  if (!response.ok) {
    listRoot.innerHTML = `<div class="empty-state">${escapeHtml(response.error || "加载失败")}</div>`;
    return setMessage("account-permission-message", response.error || "加载失败", true);
  }
  const { items, total } = response.data;
  document.getElementById("account-permission-summary").textContent = `共匹配 ${total} 个用户`;
  if (!items.length) {
    listRoot.innerHTML = `<div class="empty-state">没有匹配到用户</div>`;
    return;
  }
  listRoot.innerHTML = items.map((item) => `
    <article class="activity-card user-card-item">
      <div class="activity-card-header">
        <div>
          <h4>${escapeHtml(item.email)}</h4>
          <p class="muted">${escapeHtml(item.user_uid)} / ${escapeHtml(item.status_label)}</p>
        </div>
        <span class="badge badge-ready">${escapeHtml(item.activity_submission_permission)}</span>
      </div>
      <div class="activity-card-meta">
        <span>推送：${item.push_email_enabled ? "已开启" : "已关闭"}</span>
        <span>创建时间：${escapeHtml(item.created_at)}</span>
      </div>
      <div class="activity-card-actions">
        <label class="inline-form-control">
          <span class="muted">投稿权限</span>
          <select class="account-permission-select" data-user-id="${escapeHtml(item.user_uid)}">
            <option value="submit_only" ${item.activity_submission_permission === "submit_only" ? "selected" : ""}>submit_only</option>
            <option value="direct_publish" ${item.activity_submission_permission === "direct_publish" ? "selected" : ""}>direct_publish</option>
          </select>
        </label>
        <div class="inline-actions">
          <button class="primary-button account-permission-save-btn" type="button" data-user-id="${escapeHtml(item.user_uid)}">保存权限</button>
        </div>
      </div>
    </article>
  `).join("");
  listRoot.querySelectorAll(".account-permission-save-btn").forEach((button) => {
    button.addEventListener("click", () => updatePermission(button.dataset.userId));
  });
}

async function updatePermission(userId) {
  const select = document.querySelector(`.account-permission-select[data-user-id="${CSS.escape(userId)}"]`);
  const activity_submission_permission = select?.value || "submit_only";
  const response = await fetchJson(`/api/admin/accounts/${encodeURIComponent(userId)}/activity-submission-permission`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ activity_submission_permission }),
  });
  if (!response.ok) return setMessage("account-permission-message", response.error || "保存失败", true);
  setMessage("account-permission-message", `已更新 ${userId} 的投稿权限为 ${activity_submission_permission}`);
  await loadAccounts();
}
