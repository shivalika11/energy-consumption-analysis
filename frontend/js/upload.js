document.addEventListener("DOMContentLoaded", () => {
    const consumptionFile = document.getElementById("consumptionFile");
    const fileName = document.getElementById("consumptionFileName");
    const uploadButton = document.getElementById("uploadButton");
    const message = document.getElementById("uploadMessage");

    consumptionFile.addEventListener("change", () => {
        fileName.textContent = consumptionFile.files.length
            ? `Selected: ${consumptionFile.files[0].name}`
            : "";
        message.className = "alert d-none mt-4";
        message.textContent = "";
    });

    uploadButton.addEventListener("click", async () => {
        const file = consumptionFile.files[0];
        if (!file) {
            showMessage("Choose a CSV or XLSX dataset first.", "danger");
            return;
        }

        const body = new FormData();
        body.append("file", file);
        uploadButton.disabled = true;
        uploadButton.textContent = "Analyzing...";

        try {
            const response = await fetch("/api/analyses", {
                method: "POST",
                credentials: "same-origin",
                body
            });
            const data = await response.json();

            if (response.status === 401) {
                window.location.href = "/";
                return;
            }
            if (!response.ok) {
                showMessage(data.message || "Could not analyze the dataset.", "danger");
                return;
            }

            window.location.href = "/pages/dashboard.html";
        } catch (error) {
            console.error("Dataset upload error:", error);
            showMessage(
                "Could not connect to the server. Please try again.",
                "danger"
            );
        } finally {
            uploadButton.disabled = false;
            uploadButton.innerHTML =
                '<i class="bi bi-cloud-upload me-2"></i>Analyze Dataset';
        }
    });

    function showMessage(text, type) {
        message.textContent = text;
        message.className = `alert alert-${type} mt-4`;
    }
});
