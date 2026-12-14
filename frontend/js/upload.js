document.addEventListener("DOMContentLoaded", () => {
    const consumptionFile = document.getElementById("consumptionFile");
    const billFile = document.getElementById("billFile");
    const uploadButton = document.getElementById("uploadButton");
    const billUploadButton = document.getElementById("uploadBillButton");
    const message = document.getElementById("uploadMessage");
    const billMessage = document.getElementById("billUploadMessage");
    const consumptionProgress = document.getElementById("consumptionProgress");
    const consumptionProgressBar = document.getElementById("consumptionProgressBar");
    const consumptionProgressText = document.getElementById("consumptionProgressText");
    const billProgress = document.getElementById("billUploadProgress");
    const billProgressBar = document.getElementById("billUploadProgressBar");
    const billProgressText = document.getElementById("billUploadProgressText");
    const billSummary = document.getElementById("billSummary");

    configureDropZone(
        document.getElementById("consumptionDropZone"),
        consumptionFile
    );
    configureDropZone(document.getElementById("billDropZone"), billFile);

    consumptionFile.addEventListener("change", () => {
        const file = consumptionFile.files[0];
        document.getElementById("consumptionFileName").textContent =
            file ? file.name : "No dataset selected";
        document.getElementById("removeConsumptionFile")
            .classList.toggle("d-none", !file);
        hideMessage(message);
    });

    document.getElementById("removeConsumptionFile").addEventListener(
        "click",
        () => {
            consumptionFile.value = "";
            consumptionFile.dispatchEvent(new Event("change"));
        }
    );

    uploadButton.addEventListener("click", uploadDataset);

    billFile.addEventListener("change", () => {
        const file = billFile.files[0];
        document.getElementById("billFileName").textContent =
            file ? file.name : "No bill selected";
        document.getElementById("removeBillFile")
            .classList.toggle("d-none", !file);
        hideMessage(billMessage);
        billSummary.classList.add("d-none");
    });

    document.getElementById("removeBillFile").addEventListener("click", () => {
        billFile.value = "";
        billFile.dispatchEvent(new Event("change"));
    });
    billUploadButton.addEventListener("click", uploadBill);

    function configureDropZone(zone, input) {
        zone.addEventListener("dragover", (event) => {
            event.preventDefault();
            zone.classList.add("is-dragging");
        });
        zone.addEventListener("dragleave", () => {
            zone.classList.remove("is-dragging");
        });
        zone.addEventListener("drop", (event) => {
            event.preventDefault();
            zone.classList.remove("is-dragging");
            if (event.dataTransfer.files.length) {
                input.files = event.dataTransfer.files;
                input.dispatchEvent(new Event("change", { bubbles: true }));
            }
        });
        zone.addEventListener("keydown", (event) => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                input.click();
            }
        });
    }

    function uploadDataset() {
        const file = consumptionFile.files[0];
        if (!file) {
            showMessage("Choose a CSV or XLSX dataset first.", "danger");
            return;
        }

        const extension = file.name.split(".").pop().toLowerCase();
        if (!["csv", "xlsx"].includes(extension)) {
            showMessage("Choose a CSV or XLSX file.", "danger");
            return;
        }
        if (file.size > 16 * 1024 * 1024) {
            showMessage("The dataset must be 16 MB or smaller.", "danger");
            return;
        }

        hideMessage(message);
        uploadButton.disabled = true;
        uploadButton.innerHTML =
            '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Preparing dataset';
        consumptionProgress.classList.remove("d-none");
        updateProgress(
            consumptionProgressBar,
            consumptionProgressText,
            0,
            "Preparing your dataset..."
        );

        const body = new FormData();
        body.append("file", file);
        const request = new XMLHttpRequest();
        request.open("POST", "/api/analyses");
        request.withCredentials = true;

        request.upload.addEventListener("progress", (event) => {
            if (!event.lengthComputable) {
                return;
            }
            const percent = Math.round((event.loaded / event.total) * 100);
            updateProgress(
                consumptionProgressBar,
                consumptionProgressText,
                percent,
                `Uploading dataset... ${percent}%`
            );
        });
        request.upload.addEventListener("load", () => {
            consumptionProgressBar.classList.add(
                "progress-bar-striped",
                "progress-bar-animated"
            );
            updateProgress(
                consumptionProgressBar,
                consumptionProgressText,
                100,
                "Upload complete. Analyzing your data..."
            );
            uploadButton.innerHTML =
                '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Analyzing data';
        });
        request.addEventListener("load", () => {
            const data = parseResponse(request.responseText);
            if (!data) {
                showMessage("The server returned an invalid response. Please try again.", "danger");
                return;
            }
            if (request.status === 401) {
                window.location.href = "/";
                return;
            }
            if (request.status < 200 || request.status >= 300) {
                showMessage(data.message || "Could not analyze the dataset.", "danger");
                return;
            }

            updateProgress(
                consumptionProgressBar,
                consumptionProgressText,
                100,
                "Analysis complete. Opening your dashboard..."
            );
            window.setTimeout(
                () => window.location.assign("/pages/dashboard.html"),
                450
            );
        });
        request.addEventListener("error", () => {
            showMessage(
                "Could not connect to the server. Check your connection and try again.",
                "danger"
            );
        });
        request.addEventListener("loadend", () => {
            if (request.status < 200 || request.status >= 300) {
                consumptionProgress.classList.add("d-none");
            }
            consumptionProgressBar.classList.remove(
                "progress-bar-striped",
                "progress-bar-animated"
            );
            uploadButton.disabled = false;
            uploadButton.innerHTML =
                'Analyze dataset <i class="bi bi-arrow-right" aria-hidden="true"></i>';
        });
        request.send(body);
    }

    function uploadBill() {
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

        hideMessage(billMessage);
        billUploadButton.disabled = true;
        billUploadButton.innerHTML =
            '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Uploading bill';
        billSummary.classList.add("d-none");
        billProgress.classList.remove("d-none");
        updateProgress(billProgressBar, billProgressText, 0, "Uploading bill image...");

        const body = new FormData();
        body.append("file", file);
        const request = new XMLHttpRequest();
        request.open("POST", "/api/electricity-bills");
        request.withCredentials = true;

        request.upload.addEventListener("progress", (event) => {
            if (!event.lengthComputable) {
                return;
            }
            const percent = Math.round((event.loaded / event.total) * 100);
            updateProgress(
                billProgressBar,
                billProgressText,
                percent,
                `Uploading bill image... ${percent}%`
            );
        });
        request.upload.addEventListener("load", () => {
            billProgressBar.classList.add(
                "progress-bar-striped",
                "progress-bar-animated"
            );
            updateProgress(
                billProgressBar,
                billProgressText,
                100,
                "Image uploaded. Extracting bill details..."
            );
            billUploadButton.innerHTML =
                '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>Extracting details';
        });
        request.addEventListener("load", () => {
            const data = parseResponse(request.responseText);
            if (!data) {
                showBillMessage("The server returned an invalid response.", "danger");
                return;
            }
            if (request.status === 401) {
                window.location.href = "/";
                return;
            }
            if (request.status < 200 || request.status >= 300) {
                showBillMessage(data.message || "Could not extract bill details.", "danger");
                return;
            }

            renderBillSummary(data.bill.fields || {});
            showBillMessage("Bill details extracted and saved.", "success");
        });
        request.addEventListener("error", () => {
            showBillMessage(
                "Could not connect to the server. Please try again.",
                "danger"
            );
        });
        request.addEventListener("loadend", () => {
            billProgress.classList.add("d-none");
            billProgressBar.classList.remove(
                "progress-bar-striped",
                "progress-bar-animated"
            );
            billUploadButton.disabled = false;
            billUploadButton.innerHTML =
                'Extract bill details <i class="bi bi-arrow-right" aria-hidden="true"></i>';
        });
        request.send(body);
    }

    function updateProgress(bar, label, percent, text) {
        bar.style.width = `${percent}%`;
        bar.setAttribute("aria-valuenow", String(percent));
        label.textContent = text;
    }

    function parseResponse(text) {
        try {
            return JSON.parse(text);
        } catch (_error) {
            return null;
        }
    }

    function showMessage(text, type) {
        message.textContent = text;
        message.className = `alert alert-${type}`;
        message.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }

    function showBillMessage(text, type) {
        billMessage.textContent = text;
        billMessage.className = `alert alert-${type} mt-3`;
    }

    function hideMessage(element) {
        element.className = "alert d-none";
        element.textContent = "";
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
