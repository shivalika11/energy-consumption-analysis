document.addEventListener("DOMContentLoaded", () => {
    const registerForm = document.getElementById("registerForm");
    if (!registerForm) {
        return;
    }

    const message = document.getElementById("registerMessage");
    const submitButton = registerForm.querySelector('button[type="submit"]');

    registerForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        message.className = "alert d-none";
        message.textContent = "";

        const password = document.getElementById("registerPassword").value;
        const confirmPassword = document.getElementById("confirmPassword").value;
        if (password !== confirmPassword) {
            showMessage("Passwords do not match.", "danger");
            document.getElementById("confirmPassword").focus();
            return;
        }

        submitButton.disabled = true;
        submitButton.innerHTML =
            '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Creating account';

        try {
            const response = await fetch("/api/register", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify({
                    full_name: document.getElementById("fullName").value.trim(),
                    email: document.getElementById("registerEmail").value
                        .trim().toLowerCase(),
                    password
                })
            });
            const data = await response.json();

            if (!response.ok) {
                showMessage(data.message || "Could not create your account.", "danger");
                return;
            }

            showMessage(
                "Your account is ready. Sign in to set up your business profile.",
                "success"
            );
            registerForm.reset();
        } catch (error) {
            console.error("Registration error:", error);
            showMessage(
                "Could not connect to EnergyAnalytics. Please try again.",
                "danger"
            );
        } finally {
            submitButton.disabled = false;
            submitButton.innerHTML =
                'Create account <i class="bi bi-arrow-right ms-2" aria-hidden="true"></i>';
        }
    });

    function showMessage(text, type) {
        message.textContent = text;
        message.className = `alert alert-${type} mb-3`;
    }
});
