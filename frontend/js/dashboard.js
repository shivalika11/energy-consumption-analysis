document.addEventListener("DOMContentLoaded", async () => {
    const status = document.getElementById("analysisStatus");
    const selector = document.getElementById("analysisSelect");
    let trendChart;
    let periodsChart;
    let comparisonChart;
    const billComparisonStatus = document.getElementById(
        "billComparisonStatus"
    );
    const comparisonBillSelect = document.getElementById(
        "comparisonBillSelect"
    );
    const comparisonAnalysisSelect = document.getElementById(
        "comparisonAnalysisSelect"
    );
    const compareBillsButton = document.getElementById(
        "compareBillsButton"
    );

    comparisonBillSelect.addEventListener("change", updateCompareButton);
    comparisonAnalysisSelect.addEventListener("change", updateCompareButton);
    compareBillsButton.addEventListener("click", compareSelectedRecords);

    try {
        const [analysesResponse, userResponse, billsResponse] = await Promise.all([
            fetch("/api/analyses", { credentials: "same-origin" }),
            fetch("/api/me", { credentials: "same-origin" }),
            fetch("/api/electricity-bills", { credentials: "same-origin" })
        ]);

        if ([analysesResponse, userResponse, billsResponse]
            .some((response) => response.status === 401)) {
            window.location.href = "/";
            return;
        }

        const analysesData = await analysesResponse.json();
        const userData = await userResponse.json();
        const billsData = await billsResponse.json();
        if (!analysesResponse.ok) {
            throw new Error(analysesData.message || "Could not load analyses.");
        }
        if (!userResponse.ok) {
            throw new Error(userData.message || "Could not load your profile.");
        }
        if (!billsResponse.ok) {
            throw new Error(billsData.message || "Could not load saved bills.");
        }

        const welcomeName = document.getElementById("welcomeName");
        welcomeName.textContent = userData.full_name
            ? `Welcome, ${userData.full_name}`
            : "Energy analysis";

        const analyses = analysesData.analyses || [];
        initializeBillComparison(analyses, billsData.bills || []);
        selector.replaceChildren();
        if (!analyses.length) {
            selector.add(new Option("No analysis yet", ""));
            renderEmptyState();
            status.textContent =
                "No uploaded analyses yet. The sample dataset is not loaded automatically.";
            return;
        }

        analyses.forEach((analysis) => {
            const date = new Date(analysis.analyzed_at).toLocaleString();
            selector.add(new Option(
                `${analysis.original_filename} · ${date}`,
                analysis.analysis_id
            ));
        });
        await loadAnalysis(analyses[0].analysis_id);
    } catch (error) {
        console.error("Dashboard loading error:", error);
        status.textContent = error.message || "Could not load your dashboard.";
    }

    selector.addEventListener("change", async () => {
        if (selector.value) {
            await loadAnalysis(selector.value);
        }
    });

    async function loadAnalysis(analysisId) {
        status.textContent = "Loading saved analysis...";
        try {
            const response = await fetch(
                `/api/analyses/${encodeURIComponent(analysisId)}`,
                { credentials: "same-origin" }
            );
            const data = await response.json();
            if (response.status === 401) {
                window.location.href = "/";
                return;
            }
            if (!response.ok) {
                throw new Error(data.message || "Could not load this analysis.");
            }
            renderAnalysis(data.analysis);
            status.textContent =
                `${data.analysis.original_filename} · analyzed ` +
                `${new Date(data.analysis.analyzed_at).toLocaleString()}`;
        } catch (error) {
            console.error("Analysis retrieval error:", error);
            status.textContent = error.message || "Could not load this analysis.";
        }
    }

    function initializeBillComparison(analyses, bills) {
        comparisonBillSelect.replaceChildren();
        comparisonAnalysisSelect.replaceChildren();
        comparisonBillSelect.add(new Option(
            bills.length ? "Select a saved bill" : "No saved bills",
            ""
        ));
        comparisonAnalysisSelect.add(new Option(
            analyses.length ? "Select an analysis" : "No saved analyses",
            ""
        ));
        bills.forEach((bill) => {
            const extracted = new Date(bill.extracted_at).toLocaleDateString();
            comparisonBillSelect.add(new Option(
                `${bill.original_filename} · ${extracted}`,
                bill.bill_id
            ));
        });
        analyses.forEach((analysis) => {
            const analyzed = new Date(analysis.analyzed_at).toLocaleDateString();
            comparisonAnalysisSelect.add(new Option(
                `${analysis.original_filename} · ${analyzed}`,
                analysis.analysis_id
            ));
        });
        updateCompareButton();
    }

    function updateCompareButton() {
        compareBillsButton.disabled = !(
            comparisonBillSelect.value &&
            comparisonAnalysisSelect.value
        );
    }

    async function compareSelectedRecords() {
        compareBillsButton.disabled = true;
        billComparisonStatus.className = "small text-muted mt-3 mb-0";
        billComparisonStatus.textContent = "Checking billing-period coverage...";
        document.getElementById("billComparisonResults").replaceChildren();
        hideComparisonChart();
        try {
            const response = await fetch("/api/bill-comparisons", {
                method: "POST",
                credentials: "same-origin",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    bill_id: comparisonBillSelect.value,
                    analysis_id: comparisonAnalysisSelect.value
                })
            });
            const data = await response.json();
            if (response.status === 401) {
                window.location.href = "/";
                return;
            }
            if (!response.ok) {
                throw new Error(
                    data.message || "Could not compare these records."
                );
            }
            renderBillComparison(data.comparison);
        } catch (error) {
            console.error("Bill comparison error:", error);
            billComparisonStatus.className =
                "alert alert-danger mt-3 mb-0";
            billComparisonStatus.textContent =
                error.message || "Could not compare these records.";
        } finally {
            updateCompareButton();
        }
    }

    function renderBillComparison(comparison) {
        billComparisonStatus.className = comparison.status === "complete"
            ? "alert alert-success mt-3 mb-0"
            : "alert alert-warning mt-3 mb-0";
        billComparisonStatus.textContent = comparison.status_message;

        const results = document.getElementById("billComparisonResults");
        results.replaceChildren();
        const row = document.createElement("div");
        row.className = "row g-3";
        results.appendChild(row);

        if (comparison.billing_period) {
            addComparisonCard(
                row,
                "Billing period",
                `${comparison.billing_period.start_date} to ` +
                    comparison.billing_period.end_date
            );
        }
        addComparisonCard(
            row,
            "Bill-reported consumption",
            formatConsumption(comparison.bill_consumption_kwh)
        );
        addComparisonCard(
            row,
            comparison.coverage && comparison.coverage.complete
                ? "CSV-calculated consumption"
                : "Observed CSV consumption (partial)",
            formatConsumption(comparison.csv_consumption_kwh)
        );
        addComparisonCard(
            row,
            "Difference",
            comparison.difference_kwh === null
                ? "Unavailable"
                : `${formatNumber(comparison.difference_kwh)} kWh`
        );
        addComparisonCard(
            row,
            "Percentage difference",
            comparison.percentage_difference === null
                ? "Unavailable"
                : `${formatNumber(comparison.percentage_difference)}%`
        );
        addComparisonCard(
            row,
            "Dataset coverage",
            formatCoverage(comparison.coverage)
        );

        if (comparison.direction) {
            const direction = document.createElement("p");
            direction.className = "small text-muted mt-3 mb-0";
            direction.textContent = comparison.direction === "exact"
                ? "CSV consumption matches the bill-reported consumption."
                : `CSV consumption is ${comparison.direction} than ` +
                    "bill-reported consumption.";
            results.appendChild(direction);
        }

        if (comparison.status === "complete") {
            showComparisonChart(comparison);
        }
    }

    function addComparisonCard(row, title, value) {
        const column = document.createElement("div");
        column.className = "col-sm-6 col-lg-4";
        const card = document.createElement("div");
        card.className = "card h-100 border-0 bg-light";
        const body = document.createElement("div");
        body.className = "card-body";
        const heading = document.createElement("p");
        heading.className = "small text-muted mb-1";
        heading.textContent = title;
        const content = document.createElement("p");
        content.className = "fw-semibold mb-0";
        content.textContent = value;
        body.append(heading, content);
        card.appendChild(body);
        column.appendChild(card);
        row.appendChild(column);
    }

    function formatCoverage(coverage) {
        if (!coverage) return "Unavailable";
        const dateCoverage =
            `${coverage.covered_dates} of ${coverage.period_days} dates`;
        const missing = coverage.missing_dates.length
            ? `; missing dates: ${coverage.missing_dates.join(", ")}`
            : "";
        const interval = coverage.expected_interval_minutes === null
            ? "sampling interval unavailable"
            : `expected interval ${formatNumber(
                coverage.expected_interval_minutes
            )} minutes`;
        const gaps = coverage.missing_intervals === null
            ? "interval coverage unavailable"
            : `${coverage.missing_intervals} missing interval(s)`;
        const unmatched = coverage.unmatched_records === null
            ? "timestamp alignment unavailable"
            : `${coverage.unmatched_records} unmatched timestamp(s)`;
        return (
            `${dateCoverage}; ${interval}; ${gaps}; ${unmatched}${missing}`
        );
    }

    function formatConsumption(value) {
        return value === null || value === undefined
            ? "Unavailable"
            : `${formatNumber(value)} kWh`;
    }

    function showComparisonChart(comparison) {
        const container = document.getElementById(
            "billComparisonChartContainer"
        );
        if (typeof Chart === "undefined") return;
        if (comparisonChart) comparisonChart.destroy();
        container.classList.remove("d-none");
        comparisonChart = new Chart(
            document.getElementById("billComparisonChart"),
            {
                type: "bar",
                data: {
                    labels: ["Bill", "Consumption dataset"],
                    datasets: [{
                        label: "Consumption (kWh)",
                        data: [
                            comparison.bill_consumption_kwh,
                            comparison.csv_consumption_kwh
                        ],
                        borderWidth: 1
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend: { display: false } },
                    scales: { y: { beginAtZero: true } }
                }
            }
        );
    }

    function hideComparisonChart() {
        const container = document.getElementById(
            "billComparisonChartContainer"
        );
        container.classList.add("d-none");
        if (comparisonChart) {
            comparisonChart.destroy();
            comparisonChart = null;
        }
    }

    function renderEmptyState() {
        document.getElementById("totalConsumption").textContent = "—";
        document.getElementById("averageDailyConsumption").textContent = "—";
        document.getElementById("peakConsumption").textContent = "—";
        document.getElementById("afterHoursPercent").textContent = "—";
        document.getElementById("analysisInsights").replaceChildren();
        document.getElementById("analysisRecommendations").replaceChildren();
        document.getElementById("analysisWarnings").replaceChildren();
        updateCharts({ daily_consumption: { labels: [], values: [] },
            business_periods: { labels: [], values: [] } });
    }

    function renderAnalysis(analysis) {
        const metrics = analysis.metrics;
        const periods = metrics.business_periods;
        document.getElementById("totalConsumption").textContent =
            formatNumber(metrics.total_consumption_kwh);
        document.getElementById("averageDailyConsumption").textContent =
            formatNumber(metrics.average_daily_consumption_kwh);
        document.getElementById("peakConsumption").textContent =
            formatNumber(metrics.peak_interval_consumption_kwh);
        document.getElementById("afterHoursPercent").textContent =
            periods.after_hours_percent === null
                ? "N/A"
                : `${formatNumber(periods.after_hours_percent)}%`;

        const insights = [
            `${metrics.record_count} valid interval records across ` +
                `${metrics.days_with_valid_records} date(s) with records.`,
            `Expected sampling interval: ${
                metrics.expected_interval_minutes === null
                    ? "not enough records to determine"
                    : `${formatNumber(metrics.expected_interval_minutes)} minutes`
            }.`,
            `Peak interval consumption: ${
                formatNumber(metrics.peak_interval_consumption_kwh)
            } kWh.`
        ];
        if (periods.weekday_average_kwh_per_recorded_day !== null &&
            periods.weekend_average_kwh_per_recorded_day !== null) {
            insights.push(
                `Average per recorded day: ${
                    formatNumber(periods.weekday_average_kwh_per_recorded_day)
                } kWh on weekdays and ${
                    formatNumber(periods.weekend_average_kwh_per_recorded_day)
                } kWh on weekends.`
            );
        }
        replaceTextList("analysisInsights", insights, "insight-item");
        replaceTextList(
            "analysisRecommendations",
            analysis.recommendations,
            "recommendation-box"
        );
        replaceTextList("analysisWarnings", analysis.warnings, "alert alert-warning");
        updateCharts(analysis.charts);
    }

    function replaceTextList(elementId, entries, className) {
        const container = document.getElementById(elementId);
        container.replaceChildren();
        entries.forEach((entry) => {
            const item = document.createElement("div");
            item.className = className;
            item.textContent = entry;
            container.appendChild(item);
        });
    }

    function formatNumber(value) {
        return Number(value).toLocaleString(undefined, {
            maximumFractionDigits: 3
        });
    }

    function updateCharts(charts) {
        if (typeof Chart === "undefined") {
            status.textContent = "Charts could not load; metric data is still available.";
            return;
        }
        if (trendChart) trendChart.destroy();
        if (periodsChart) periodsChart.destroy();

        const trendCanvas = document.getElementById("consumptionChart");
        const periodsCanvas = document.getElementById("usageDistributionChart");
        trendChart = new Chart(trendCanvas, {
            type: "line",
            data: {
                labels: charts.daily_consumption.labels,
                datasets: [{
                    label: "Consumption (kWh)",
                    data: charts.daily_consumption.values,
                    tension: 0.35,
                    fill: true,
                    borderWidth: 2
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: { y: { beginAtZero: true } }
            }
        });
        periodsChart = new Chart(periodsCanvas, {
            type: "doughnut",
            data: {
                labels: charts.business_periods.labels,
                datasets: [{
                    data: charts.business_periods.values,
                    borderWidth: 1
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { position: "bottom" } }
            }
        });
    }
});
