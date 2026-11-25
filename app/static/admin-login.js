document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("admin-login-form").addEventListener("submit", handleAdminLogin);
});

async function handleAdminLogin(event) {
  event.preventDefault();
  const email = document.getElementById("admin-email-input").value.trim();
  const password = document.getElementById("admin-password-input").value;
  const response = await fetchJson("/api/admin/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  const message = document.getElementById("admin-login-message");
  if (!response.ok) {
    message.textContent = response.error || "登录失败";
    return;
  }
  window.location.href = "/admin";
}
