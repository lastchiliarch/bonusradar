const REGISTER_ACCOUNT_STORAGE_KEY = "bonusraders_account_context";

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("login-form").addEventListener("submit", handleLogin);
  document.getElementById("register-form").addEventListener("submit", handleRegister);

  const stored = readStoredAccountContext();
  if (stored?.username) {
    document.getElementById("login-username-input").value = stored.username;
  }
});

async function handleLogin(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  const payload = {
    username: (data.get("username") || "").trim(),
    password: data.get("password") || "",
  };
  const response = await fetchJson("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    setMessage("login-message", response.error || "登录失败", true);
    return;
  }
  onAuthenticated(response.data);
}

async function handleRegister(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = new FormData(form);
  const payload = {
    username: (data.get("username") || "").trim(),
    password: data.get("password") || "",
  };
  const email = (data.get("email") || "").trim();
  if (email) payload.email = email;

  const response = await fetchJson("/api/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const suggestion = response.data?.suggestion ? `，建议：${response.data.suggestion}` : "";
    setMessage("register-message", `${response.error || "注册失败"}${suggestion}`, true);
    return;
  }
  onAuthenticated(response.data, true);
}

function onAuthenticated(account, isNew = false) {
  persistAccountContext(account);
  const badge = document.getElementById("auth-status-badge");
  badge.textContent = isNew ? "注册成功" : "已登录";
  badge.className = "badge badge-online";
  const next = getQueryParam("next") || "/account";
  window.location.href = next;
}

function persistAccountContext(account) {
  localStorage.setItem(
    REGISTER_ACCOUNT_STORAGE_KEY,
    JSON.stringify({
      user_uid: account.user_uid,
      username: account.username,
      email: account.email,
      status_label: account.status_label,
    }),
  );
}

function readStoredAccountContext() {
  const raw = localStorage.getItem(REGISTER_ACCOUNT_STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (_error) {
    return null;
  }
}
