document.addEventListener("DOMContentLoaded", () => {
    const appHeader = document.querySelector("[data-app-header]");
    if (appHeader) {
        fetch("/api/me", { credentials: "same-origin" })
            .then(async (response) => {
                if (response.status === 401) {
                    window.location.href = "/";
                    return null;
                }
                const data = await response.json();
                if (response.ok) {
                    const userName = document.getElementById("appUserName");
                    if (userName) {
                        userName.textContent = data.full_name || "Your workspace";
                    }
                }
                return data;
            })
            .catch((error) => {
                console.error("Could not load the signed-in user:", error);
            });
    }

    const loginForm = document.getElementById("loginForm");
    if (!loginForm) {
        return;
    }

    const message = document.getElementById("loginMessage");
    const submitButton = loginForm.querySelector('button[type="submit"]');
    const togglePassword = document.getElementById("togglePassword");
    const passwordInput = document.getElementById("password");

    togglePassword.addEventListener("click", () => {
        const showingPassword = passwordInput.type === "password";
        passwordInput.type = showingPassword ? "text" : "password";
        togglePassword.setAttribute(
            "aria-label",
            showingPassword ? "Hide password" : "Show password"
        );
        togglePassword.innerHTML = showingPassword
            ? '<i class="bi bi-eye-slash" aria-hidden="true"></i>'
            : '<i class="bi bi-eye" aria-hidden="true"></i>';
    });

    loginForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        message.className = "alert d-none";
        message.textContent = "";
        submitButton.disabled = true;
        submitButton.innerHTML =
            '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Signing in';

        try {
            const response = await fetch("/api/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify({
                    email: document.getElementById("email").value
                        .trim().toLowerCase(),
                    password: passwordInput.value
                })
            });
            const data = await response.json();

            if (!response.ok) {
                showMessage(data.message || "Sign-in failed. Check your details.", "danger");
                return;
            }

            window.location.href =
                data.redirect_url || "/pages/profile.html";
        } catch (error) {
            console.error("Login error:", error);
            showMessage(
                "Could not connect to EnergyAnalytics. Please try again.",
                "danger"
            );
        } finally {
            submitButton.disabled = false;
            submitButton.innerHTML =
                'Sign in <i class="bi bi-arrow-right ms-2" aria-hidden="true"></i>';
        }
    });

    function showMessage(text, type) {
        message.textContent = text;
        message.className = `alert alert-${type} mb-3`;
    }
});
