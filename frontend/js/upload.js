document.addEventListener("DOMContentLoaded", () => {
    const consumptionFile = document.getElementById("consumptionFile");
    const fileName = document.getElementById("consumptionFileName");
    const uploadButton = document.getElementById("uploadButton");
    const message = document.getElementById("uploadMessage");
    const billFile = document.getElementById("billFile");
    const billFileName = document.getElementById("billFileName");
    const billUploadButton = document.getElementById("uploadBillButton");
    const billMessage = document.getElementById("billUploadMessage");
    const billProgress = document.getElementById("billUploadProgress");
    const billProgressBar = document.getElementById("billUploadProgressBar");
    const billProgressText = document.getElementById("billUploadProgressText");
    const billSummary = document.getElementById("billSummary");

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

    billFile.addEventListener("change", () => {
        billFileName.textContent = billFile.files.length
            ? `Selected: ${billFile.files[0].name}`
            : "";
        billMessage.className = "alert d-none mt-3";
        billMessage.textContent = "";
        billSummary.classList.add("d-none");
    });

    billUploadButton.addEventListener("click", () => {
        const file = billFile.files[0];
        if (!file) {
            showBillMessage("Choose an electricity bill image first.", "danger");
            return;
        }

        const extension = file.name.split(".").pop().toLowerCase();
        if (!["jpg", "jpeg", "png"].includes(extension)) {
            showBillMessage("Choose a JPG, JPEG, or PNG image.", "danger");
            return;
        }
        if (file.size > 10 * 1024 * 1024) {
            showBillMessage("The electricity bill image must be 10 MB or smaller.", "danger");
            return;
        }

        const body = new FormData();
        body.append("file", file);
        const xhr = new XMLHttpRequest();
        billUploadButton.disabled = true;
        billUploadButton.textContent = "Uploading and extracting...";
        billMessage.className = "alert d-none mt-3";
        billSummary.classList.add("d-none");
        billProgress.classList.remove("d-none");
        updateBillProgress(0, "Uploading bill image...");

        xhr.open("POST", "/api/electricity-bills");
        xhr.withCredentials = true;
        xhr.upload.addEventListener("progress", (event) => {
            if (event.lengthComputable) {
                const percent = Math.round((event.loaded / event.total) * 100);
                updateBillProgress(percent, `Uploading bill image... ${percent}%`);
            }
        });
        xhr.upload.addEventListener("load", () => {
            updateBillProgress(100, "Image uploaded. Extracting bill details...");
        });
        xhr.addEventListener("load", () => {
            let data = {};
            try {
                data = JSON.parse(xhr.responseText);
            } catch (_error) {
                showBillMessage("The server returned an invalid response.", "danger");
                return;
            }

            if (xhr.status === 401) {
                window.location.href = "/";
                return;
            }
            if (xhr.status < 200 || xhr.status >= 300) {
                showBillMessage(
                    data.message || "Could not extract bill details.",
                    "danger"
                );
                return;
            }

            renderBillSummary(data.bill.fields || {});
            billProgress.classList.add("d-none");
            showBillMessage("Bill details extracted successfully.", "success");
        });
        xhr.addEventListener("error", () => {
            showBillMessage(
                "Could not connect to the server. Please try again.",
                "danger"
            );
        });
        xhr.addEventListener("loadend", () => {
            billProgress.classList.add("d-none");
            billUploadButton.disabled = false;
            billUploadButton.innerHTML =
                '<i class="bi bi-file-earmark-text me-2"></i>Extract Bill Details';
        });
        xhr.send(body);
    });

    function showMessage(text, type) {
        message.textContent = text;
        message.className = `alert alert-${type} mt-4`;
    }

    function showBillMessage(text, type) {
        billMessage.textContent = text;
        billMessage.className = `alert alert-${type} mt-3`;
    }

    function updateBillProgress(percent, text) {
        billProgressBar.style.width = `${percent}%`;
        billProgressBar.setAttribute("aria-valuenow", String(percent));
        billProgressText.textContent = text;
    }

    function renderBillSummary(fields) {
        const summaryFields = [
            ["billDate", "bill_date"],
            ["billBillingPeriod", "billing_period"],
            ["billUnits", "units_consumed_kwh"],
            ["billTotalAmount", "total_amount_payable"],
            ["billDueDate", "due_date"],
            ["billAccountNumber", "consumer_account_number"],
            ["billMeterNumber", "meter_number"]
        ];
        summaryFields.forEach(([elementId, fieldName]) => {
            document.getElementById(elementId).textContent =
                fields[fieldName] || "Not detected";
        });
        billSummary.classList.remove("d-none");
    }
});
