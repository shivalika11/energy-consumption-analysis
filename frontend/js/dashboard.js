document.addEventListener("DOMContentLoaded", async () => {
    const status = document.getElementById("analysisStatus");
    const selector = document.getElementById("analysisSelect");
    let trendChart;
    let periodsChart;

    try {
        const [analysesResponse, userResponse] = await Promise.all([
            fetch("/api/analyses", { credentials: "same-origin" }),
            fetch("/api/me", { credentials: "same-origin" })
        ]);

        if (analysesResponse.status === 401 || userResponse.status === 401) {
            window.location.href = "/";
            return;
        }

        const analysesData = await analysesResponse.json();
        const userData = await userResponse.json();
        if (!analysesResponse.ok) {
            throw new Error(analysesData.message || "Could not load analyses.");
        }

        const welcomeName = document.getElementById("welcomeName");
        welcomeName.textContent = userData.full_name
            ? `Welcome, ${userData.full_name}`
            : "Energy analysis";

        const analyses = analysesData.analyses || [];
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
