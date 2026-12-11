# Energy Consumption Analysis & Optimization System

A Flask web application that helps small businesses understand their electricity consumption, identify unusual usage patterns, and discover potential energy-saving opportunities.

The system allows authenticated users to upload interval-consumption datasets, analyze usage patterns, and view insights and rule-based recommendations through a dashboard.

The project combines a Flask web application with Python-based analysis. Its initial development implementation stores uploaded files locally and keeps analysis results in SQLite behind replaceable storage contracts.

---

## Overview

Electricity costs are an important operating expense for small businesses. However, many businesses do not regularly analyze their electricity consumption or identify periods when usage is unusually high.

The Energy Consumption Analysis & Optimization System aims to address this problem by providing a simple platform for analyzing electricity consumption data.

Users can upload consumption datasets. The system processes the uploaded information, calculates consumption statistics, identifies potential inefficiencies, and presents the results through a visual dashboard.

The application is intended for small offices, retail stores, workshops, and other small businesses that want a clearer understanding of their electricity usage.

## Problem Statement

Small businesses may receive electricity bills and meter readings without having an easy way to understand their consumption patterns.

Manually reviewing electricity data can make it difficult to identify:

- Periods of unusually high electricity consumption.
- Consumption occurring outside normal working hours.
- Differences between working-day and weekend consumption.
- High consumption during low-occupancy periods.
- Potential opportunities to reduce unnecessary electricity usage.

This project aims to simplify the process by combining authenticated file uploads, automated data processing, persistence, and visual reporting.

## Objectives

- Develop a web application for uploading consumption datasets.
- Keep uploaded-file storage and analysis-result persistence behind separate service contracts.
- Provide local development implementations for uploaded files and saved results.
- Process CSV and Excel consumption data using Python, Pandas, and NumPy.
- Calculate daily averages, peak consumption, and other useful statistics.
- Identify potential after-hours and low-occupancy consumption patterns.
- Generate basic rule-based energy-saving recommendations.
- Present results through an interactive dashboard.
- Deploy the application on AWS infrastructure.
- Apply containerization, automated testing, and CI/CD practices.

## Key Features

### 1. User Registration and Login

Users can create an account and access the application.

The backend will validate registration details and handle passwords securely. Authentication and user data storage will be implemented using appropriate server-side security practices.

### 2. Business Profile Management

Users can provide basic information about their business, including:

- Business name.
- Business type.
- Opening and closing hours.
- Lunch or low-occupancy periods.
- Main electrical equipment.

This information helps the analysis component interpret consumption patterns in the context of normal business operations.

### 3. Consumption Dataset Upload

Authenticated users can upload CSV or XLSX interval-consumption datasets. Uploads are limited to 16 MB and validated on the server. PDF/image bills and legacy XLS files are not currently supported.

The required columns are `timestamp` and `consumption_kwh`. A timestamp marks the **start** of a measurement interval, and `consumption_kwh` is the energy consumed **during that interval**, in kWh. Do not upload cumulative meter readings or instantaneous power in kW as interval kWh values. See [Dataset format and interpretation](#dataset-format-and-interpretation) below.

The example dataset is in `backend/sample_data/sample_consumption.csv`. It is only an example and is never loaded automatically or shown as dashboard data.

### 4. Electricity Consumption Analysis

The analysis component calculates useful consumption statistics, including:

- Total electricity consumption.
- Average daily consumption.
- Peak recorded consumption.
- Consumption trends over time.
- Consumption during working and non-working hours, where the dataset supports the calculation.
- Weekend versus weekday consumption, where applicable.
- Potentially unusual or elevated consumption patterns.

Average daily consumption is the arithmetic mean of daily kWh totals for calendar dates that contain at least one valid record. Dates with no records are excluded; absent intervals are never imputed as zero. Sampling gaps and irregular intervals are surfaced as warnings. Business-period classification uses each interval's start timestamp; where intervals vary in duration, period comparisons may be affected and are warned about.

### 5. Energy-Saving Recommendations

The application generates simple, rule-based recommendations from each user's analyzed consumption data and business profile.

Examples include:

- Reviewing electricity consumption outside normal working hours.
- Investigating elevated usage during low-occupancy periods.
- Comparing weekend consumption with normal working-day consumption.
- Reviewing operating schedules for non-essential equipment.

Recommendations will identify potential areas for investigation rather than claim to prove that a particular appliance is wasting electricity.

### 6. Interactive Dashboard

The dashboard retrieves the authenticated user's persisted analysis results and presents charts, summary statistics, warnings, and recommendations.

The interface will use Chart.js to display supported metrics and consumption trends.

Dashboard values are generated from uploaded user data; no sample data is loaded automatically.

### 7. Storage and Processing

The analysis engine is independent of AWS. `UploadedFileStorage` and `AnalysisResultRepository` are separate contracts; the initial local implementations store original uploads under `backend/uploads/` and analysis metadata/results in `backend/instance/analyses.sqlite3`. Future adapters could target S3 for original files and DynamoDB for analysis metadata/results without changing the engine. Those AWS adapters are not implemented or used by the analysis flow.

Authentication and business profiles continue to use the project's existing DynamoDB user table.

### 8. Monitoring and Deployment

The application is intended to run on Amazon EC2.

Docker will package the application and its dependencies. GitHub Actions will be used for automated testing and deployment workflows.

CloudWatch monitoring and IAM deployment configuration are future deployment considerations, not part of local analysis processing.

---

## Technology Stack

### Frontend

- HTML5
- CSS3
- Bootstrap
- JavaScript
- Chart.js

### Backend

- Python
- Flask

Flask will handle server-side requests, authentication workflows, file uploads, and communication between the frontend and analysis components. The current AWS integration is limited to the existing user/profile DynamoDB table.

### Data Processing

- Pandas
- NumPy

### AWS Cloud Services

| Service | Purpose |
|---|---|
| Amazon EC2 | Hosting the web application |
| Amazon DynamoDB | Existing user/profile records; possible future analysis-result storage |
| Amazon S3 | Future option for original uploaded files; not integrated |
| Amazon Textract | Not integrated; bill extraction is not currently supported |
| AWS Lambda / Amazon SNS | Not integrated |
| Amazon CloudWatch | Application logging and monitoring |
| AWS IAM | Managing permissions and access to AWS resources |

Only the existing DynamoDB user/profile integration is used by the current application. Users must upload their own dataset; the sample is not configured as live data.

### Development and DevOps

- Git
- GitHub
- Docker
- GitHub Actions
- Automated testing
- CI/CD

---

## System Architecture

```text
                  Authenticated user
                         |
                         v
                Flask API / frontend
                  /             \
                 v               v
        Local uploaded-file   SQLite analysis
             storage            repository
                 \               /
                  v             v
                  Python analysis engine
                    (Pandas / NumPy)
                           |
                           v
               Metrics, charts, warnings
                 and recommendations
                           |
                           v
                  Dashboard / Chart.js
```

`UploadedFileStorage` and `AnalysisResultRepository` isolate the engine from local files and SQLite. A future adapter may implement S3 file storage and DynamoDB analysis persistence without changing the engine; those adapters are not included here.

## Dataset format and interpretation

Use CSV or XLSX with a header row and these columns:

| Column | Meaning |
|---|---|
| `timestamp` | Start time of the measurement interval, in local business time. Use an ISO-style date/time, for example `2025-01-13 09:00:00`. |
| `consumption_kwh` | Energy consumed during that interval, expressed in kWh. Values must be numeric and non-negative. |

Extra columns are ignored. Duplicate timestamps and invalid timestamps/values are rejected. Rows missing either required value are excluded with a warning; missing records are not treated as zero. The reported average daily consumption is the mean of daily kWh sums grouped by the local dates of interval-start timestamps, considering only dates with valid records. Business periods are assigned using each row's timestamp as its interval start. Sampling gaps and irregular intervals are reported because they can affect comparisons.

`backend/sample_data/sample_consumption.csv` contains realistic half-hour interval values for demonstration and testing. It is not automatically used as dashboard data. Upload it explicitly to see an example analysis.

## Run locally

In PowerShell, from the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
python backend\app.py
```

Open `http://127.0.0.1:5000` in your browser. The backend loads settings from the repository-root `.env` or `backend/.env`; backend-local values take precedence, and environment variables already set in the process take precedence over both. Configure `SECRET_KEY`, `AWS_REGION`, `USERS_TABLE`, and AWS credentials in one of those ignored `.env` files. Never commit credentials.

Registration, login, and business profiles use the existing DynamoDB user table, so those actions require valid AWS credentials and access to that table. Local uploaded-file storage and SQLite analysis persistence do not require AWS. You can run the automated tests without AWS access:

```powershell
python -m unittest discover -s backend\tests -v
```

Once logged in, upload CSV/XLSX data from the Upload Data page. To try the example, choose `backend\sample_data\sample_consumption.csv` yourself; it is not loaded automatically.

Analysis results persist across refreshes in the local SQLite database. Original uploads are kept in local development storage. Do not put these local files in version control or expose the development server publicly.

## Production security work

Before public deployment, use HTTPS and secure session cookies; add CSRF protection and rate limiting for authentication and uploads; use a production-grade secret manager and rotatable secrets; enforce authorization and least-privilege IAM; encrypt uploaded files and result storage; add retention/deletion policies, backups, audit logging, dependency scanning, and operational monitoring; and review privacy, consent, and incident-response requirements. The local storage adapters are for development only.
