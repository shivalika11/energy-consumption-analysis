document.addEventListener("DOMContentLoaded", () => {
    const form = document.getElementById("profileForm");
    if (!form) {
        return;
    }

    const message = document.getElementById("profileMessage");
    const continueButton = document.getElementById("continueToUpload");
    const fieldIds = [
        "businessName",
        "businessType",
        "openingTime",
        "closingTime",
        "lowOccupancy",
        "equipment"
    ];

    function showMessage(text, type) {
        message.textContent = text;
        message.className = `alert alert-${type}`;
    }

    async function loadProfile() {
        try {
            const response = await fetch("/api/profile", {
                credentials: "same-origin"
            });
            const data = await response.json();

            if (response.status === 401) {
                window.location.href = "/";
                return;
            }
            if (!response.ok) {
                showMessage(data.message || "Could not load your saved business profile.", "danger");
                return;
            }

            const profile = data.profile || {};
            fieldIds.forEach((id) => {
                const field = document.getElementById(id);
                if (field) {
                    field.value = profile[id] || "";
                }
            });
        } catch (error) {
            console.error("Profile loading error:", error);
            showMessage("Could not connect to EnergyAnalytics. Please try again.", "danger");
        }
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        message.className = "alert d-none";
        message.textContent = "";

        const profile = {};
        fieldIds.forEach((id) => {
            profile[id] = document.getElementById(id).value.trim();
        });

        if (!profile.businessName || !profile.businessType) {
            form.reportValidity();
            return;
        }

        continueButton.disabled = true;
        continueButton.innerHTML =
            '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Saving profile';

        try {
            const response = await fetch("/api/profile", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify(profile)
            });
            const data = await response.json();

            if (response.status === 401) {
                window.location.href = "/";
                return;
            }
            if (!response.ok) {
                showMessage(data.message || "Could not save your profile. Please try again.", "danger");
                return;
            }

            showMessage("Profile saved. Opening your data upload…", "success");
            window.location.assign("/pages/upload.html");
        } catch (error) {
            console.error("Profile saving error:", error);
            showMessage("Could not connect to EnergyAnalytics. Your changes were not saved.", "danger");
        } finally {
            continueButton.disabled = false;
            continueButton.innerHTML =
                'Continue to upload <i class="bi bi-arrow-right" aria-hidden="true"></i>';
        }
    });

    loadProfile();
});
