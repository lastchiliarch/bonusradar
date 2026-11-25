const selfCardState = {
  metadata: null,
  currentUser: null,
  nextPath: "",
};

const SELF_CARD_ACCOUNT_STORAGE_KEY = "bonusraders_account_context";
document.addEventListener("DOMContentLoaded", async () => {
  selfCardState.nextPath = getQueryParam("next");
  document.getElementById("self-card-network-select").addEventListener("change", handleNetworkChange);
  document.getElementById("self-card-form").addEventListener("submit", handleSubmit);
  document.getElementById("self-card-reset-btn").addEventListener("click", () => resetForm());

  try {
    selfCardState.metadata = await loadUserCardMetadata();
  } catch (error) {
    setMessage("self-card-form-message", error.message || "加载配置失败", true);
    return;
  }

  fillSelect("self-card-network-select", selfCardState.metadata.networks, "请选择卡组织", "", false);
  fillSelect("self-card-type-select", userCardTypeOptions(), "请选择卡种", "", false);
  fillLevelOptions("");
  hydrateNextActions();
  await loadCurrentUser();
});

async function loadCurrentUser() {
  const response = await fetchJson("/api/auth/me");
  if (!response.ok) {
    const stored = readStoredAccountContext();
    if (stored?.user_uid) {
      selfCardState.currentUser = stored;
      renderStoredUserState(stored);
      return;
    }
    renderLoggedOutState();
    return;
  }
  selfCardState.currentUser = response.data;
  renderLoggedInState(response.data);
}

function renderLoggedInState(account) {
  document.getElementById("self-card-auth-empty").classList.add("hidden");
  document.getElementById("self-card-auth-ready").classList.remove("hidden");
  document.getElementById("self-card-user-email").textContent = account.email || "-";
  document.getElementById("self-card-user-copy").textContent = `会把卡片直接保存到 ${account.user_uid} 名下。`;
  document.getElementById("self-card-user-badge").textContent = "已登录";
  document.getElementById("self-card-user-badge").className = "badge badge-online";
  document.getElementById("self-card-submit-btn").disabled = false;
}

function renderLoggedOutState() {
  document.getElementById("self-card-auth-empty").classList.remove("hidden");
  document.getElementById("self-card-auth-ready").classList.add("hidden");
  document.getElementById("self-card-user-badge").textContent = "等待登录";
  document.getElementById("self-card-user-badge").className = "badge badge-pending";
  document.getElementById("self-card-submit-btn").disabled = true;
}

function renderStoredUserState(account) {
  document.getElementById("self-card-auth-empty").classList.add("hidden");
  document.getElementById("self-card-auth-ready").classList.remove("hidden");
  document.getElementById("self-card-user-email").textContent = account.email || "-";
  document.getElementById("self-card-user-copy").textContent = `将使用最近激活的账户 ${account.user_uid} 保存这张卡。`;
  document.getElementById("self-card-user-badge").textContent = "本地已识别";
  document.getElementById("self-card-user-badge").className = "badge badge-ready";
  document.getElementById("self-card-submit-btn").disabled = false;
}

function handleNetworkChange() {
  fillLevelOptions(document.getElementById("self-card-network-select").value);
}

function fillLevelOptions(networkCode, defaultValue = "") {
  fillSelect(
    "self-card-level-select",
    levelOptionsForNetwork(selfCardState.metadata, networkCode),
    networkCode ? "请选择卡等级" : "请先选择卡组织",
    defaultValue,
    false,
  );
}

async function handleSubmit(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  if (!selfCardState.currentUser?.user_uid) {
    setMessage("self-card-form-message", "请先登录或先完成注册激活", true);
    return;
  }
  payload.user_id = selfCardState.currentUser.user_uid;
  const response = await fetchJson("/api/user/cards", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    setMessage("self-card-form-message", response.error || "保存失败", true);
    return;
  }
  document.getElementById("self-card-success").classList.remove("hidden");
  document.getElementById("self-card-success-copy").textContent = `卡片 ${response.data.id} 已保存到你的账户下。`;
  document.getElementById("self-card-activity-link").href = buildActivityManageLink(response.data);
  syncReturnLink();
  setMessage("self-card-form-message", `保存成功，卡片 ID: ${response.data.id}`);
  resetForm(false);
}

function resetForm(clearMessage = true) {
  document.getElementById("self-card-form").reset();
  fillSelect("self-card-network-select", selfCardState.metadata.networks, "请选择卡组织", "", false);
  fillSelect("self-card-type-select", userCardTypeOptions(), "请选择卡种", "", false);
  fillLevelOptions("");
  if (clearMessage) {
    setMessage("self-card-form-message", "");
    document.getElementById("self-card-success").classList.add("hidden");
  }
}

function buildActivityManageLink(card) {
  const params = new URLSearchParams();
  if (card?.issuer_bank_code) params.set("issuer_bank_code", card.issuer_bank_code);
  if (card?.card_network_code) params.set("card_network_code", card.card_network_code);
  const query = params.toString();
  return query ? `/activities?${query}` : "/activities";
}

function hydrateNextActions() {
  const loginLink = document.getElementById("self-card-login-link");
  if (loginLink) {
    const next = selfCardState.nextPath ? `/cards/new?next=${encodeURIComponent(selfCardState.nextPath)}` : "/cards/new";
    loginLink.href = `/register?next=${encodeURIComponent(next)}`;
  }
  syncReturnLink();
}

function syncReturnLink() {
  const returnLink = document.getElementById("self-card-return-link");
  if (!returnLink) return;
  if (!selfCardState.nextPath) {
    returnLink.classList.add("hidden");
    returnLink.href = "/";
    return;
  }
  returnLink.classList.remove("hidden");
  returnLink.href = selfCardState.nextPath;
}

function readStoredAccountContext() {
  const raw = localStorage.getItem(SELF_CARD_ACCOUNT_STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (_error) {
    return null;
  }
}
