const REGISTER_ACCOUNT_STORAGE_KEY = "bonusraders_account_context";
const registerState = {
  account: null,
  nextPath: "",
};

document.addEventListener("DOMContentLoaded", () => {
  registerState.nextPath = getQueryParam("next");
  hydrateRegisterState();
  bindRegisterEvents();
});

function bindRegisterEvents() {
  document.getElementById("register-request-form").addEventListener("submit", handleRequestRegisterCode);
  document.getElementById("magic-link-request-form").addEventListener("submit", handleMagicLinkRequest);
  document.getElementById("register-verify-form").addEventListener("submit", handleVerifyRegisterCode);
  document.getElementById("resend-register-code-btn").addEventListener("click", handleResendRegisterCode);
  document.getElementById("fill-last-email-btn").addEventListener("click", handleFillLastEmail);
  document.getElementById("back-to-email-btn").addEventListener("click", () => showRegisterStage("email"));
}

function hydrateRegisterState() {
  const stored = readStoredAccountContext();
  if (!stored) {
    showRegisterStage("email");
    return;
  }
  if (stored.email) {
    document.getElementById("register-email-input").value = stored.email;
    document.getElementById("magic-link-email-input").value = stored.email;
    document.getElementById("register-verify-email-input").value = stored.email;
    document.getElementById("register-target-email").textContent = stored.email;
  }
  if (stored.user_uid || stored.status_label) {
    updateRegisterSummary(stored);
    if (stored.status_label === "active") {
      showRegisterStage("success");
    } else if (stored.email) {
      showRegisterStage("code");
    }
  } else {
    showRegisterStage("email");
  }
}

async function handleRequestRegisterCode(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const response = await fetchJson("/api/auth/register/request-code", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const suggestion = response.data?.suggestion ? `，建议：${response.data.suggestion}` : "";
    return setMessage("register-request-message", `${response.error || "发送验证码失败"}${suggestion}`, true);
  }
  registerState.account = response.data;
  persistAccountContext(response.data);
  document.getElementById("register-verify-email-input").value = response.data.email || "";
  document.getElementById("register-target-email").textContent = response.data.email || "-";
  updateRegisterSummary(response.data);
  showRegisterStage("code");
  setMessage("register-request-message", "验证码已发送，请查收邮箱");
  setMessage("register-verify-message", "");
}

async function handleMagicLinkRequest(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const response = await fetchJson("/api/auth/email-link/request", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: payload.email, redirect_to: registerState.nextPath || "/account" }),
  });
  if (!response.ok) return setMessage("magic-link-request-message", response.error || "发送登录链接失败", true);
  const stored = readStoredAccountContext();
  persistAccountContext({ ...(stored || {}), email: payload.email });
  document.getElementById("magic-link-email-input").value = payload.email || "";
  const badge = document.getElementById("magic-link-badge");
  badge.textContent = response.data?.debug_magic_link ? "本地调试" : "已发送";
  badge.className = `badge ${response.data?.debug_magic_link ? "badge-ready" : "badge-online"}`;
  const debugLink = document.getElementById("magic-link-debug-link");
  if (response.data?.debug_magic_link) {
    debugLink.href = response.data.debug_magic_link;
    debugLink.textContent = "当前是本地调试模式，直接点击这个登录链接";
    debugLink.classList.remove("hidden");
    setMessage("magic-link-request-message", "当前环境不会真的发邮件，请直接点击下面的调试登录链接。");
  } else {
    debugLink.href = "#";
    debugLink.textContent = "打开本地调试 magic link";
    debugLink.classList.add("hidden");
    setMessage("magic-link-request-message", "登录链接已发送，请去邮箱点击");
  }
}

async function handleVerifyRegisterCode(event) {
  event.preventDefault();
  const payload = normalizeBasicPayload(new FormData(event.target));
  const response = await fetchJson("/api/auth/register/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) return setMessage("register-verify-message", response.error || "注册确认失败", true);
  registerState.account = response.data;
  persistAccountContext(response.data);
  updateRegisterSummary(response.data);
  showRegisterStage("success");
  setMessage("register-verify-message", "注册成功，已激活账户");
}

async function handleResendRegisterCode() {
  const email = document.getElementById("register-verify-email-input").value.trim() || document.getElementById("register-email-input").value.trim();
  if (!email) return setMessage("register-verify-message", "请先填写邮箱", true);
  const response = await fetchJson("/api/auth/register/request-code", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });
  if (!response.ok) return setMessage("register-verify-message", response.error || "重新发送失败", true);
  registerState.account = response.data;
  persistAccountContext(response.data);
  updateRegisterSummary(response.data);
  document.getElementById("register-target-email").textContent = response.data.email || "-";
  setMessage("register-verify-message", "验证码已重新发送");
}

function handleFillLastEmail() {
  const stored = readStoredAccountContext();
  if (!stored?.email) return setMessage("register-verify-message", "没有最近使用的邮箱", true);
  document.getElementById("magic-link-email-input").value = stored.email;
  document.getElementById("register-verify-email-input").value = stored.email;
  document.getElementById("register-target-email").textContent = stored.email;
  setMessage("register-verify-message", "已填入最近使用的邮箱");
}

function updateRegisterSummary(account) {
  document.getElementById("register-target-email").textContent = account.email || "-";

  const requestBadge = document.getElementById("register-request-badge");
  const verifyBadge = document.getElementById("register-verify-badge");
  requestBadge.textContent = account.email ? "已发送" : "待开始";
  requestBadge.className = `badge ${account.email ? "badge-ready" : "badge-pending"}`;

  if (account.status_label === "active") {
    verifyBadge.textContent = "已激活";
    verifyBadge.className = "badge badge-online";
  } else {
    verifyBadge.textContent = "等待输入";
    verifyBadge.className = "badge badge-ready";
  }

  const nextLink = document.getElementById("go-next-link");
  const accountLink = document.getElementById("go-account-link");
  const query = new URLSearchParams();
  if (account.user_uid) query.set("user_id", account.user_uid);
  if (account.email) query.set("email", account.email);
  const accountSearch = query.toString();
  if (registerState.nextPath) {
    nextLink.href = registerState.nextPath;
    nextLink.textContent = "返回刚才的活动详情";
  } else {
    nextLink.href = "/cards/new";
    nextLink.textContent = "继续添加第一张卡";
  }
  accountLink.href = accountSearch ? `/account?${accountSearch}` : "/account";
}

function showRegisterStage(stage) {
  document.getElementById("register-stage-email").classList.toggle("hidden", stage !== "email");
  document.getElementById("register-stage-code").classList.toggle("hidden", stage !== "code");
  document.getElementById("register-stage-success").classList.toggle("hidden", stage !== "success");
  markStep("step-email", stage === "email" ? "active" : (stage === "code" || stage === "success") ? "done" : "");
  markStep("step-code", stage === "code" ? "active" : stage === "success" ? "done" : "");
  markStep("step-success", stage === "success" ? "active done" : "");
}

function markStep(elementId, state) {
  const element = document.getElementById(elementId);
  element.className = "auth-step";
  if (state.includes("active")) element.classList.add("active");
  if (state.includes("done")) element.classList.add("done");
}

function persistAccountContext(account) {
  localStorage.setItem(
    REGISTER_ACCOUNT_STORAGE_KEY,
    JSON.stringify({
      user_uid: account.user_uid,
      email: account.email,
      status_label: account.status_label,
      push_email_enabled: account.push_email_enabled,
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
