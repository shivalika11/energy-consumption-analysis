# Energy Consumption Analysis & Optimization System

A Flask web application that helps small businesses understand their electricity consumption, identify unusual usage patterns, and discover potential energy-saving opportunities.

The system allows authenticated users to upload interval-consumption datasets, analyze usage patterns, and view insights and rule-based recommendations through a dashboard.

The project combines a Flask web application with Python-based analysis. Uploaded files can be stored locally for development or in a private S3 bucket; analysis results continue to be stored in SQLite.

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
- Provide local and S3 implementations for uploaded files, and a local SQLite implementation for saved results.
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

The analysis engine is independent of file-storage details. `UploadedFileStorage` stores original uploads either locally under `backend/uploads/` or in S3, selected with `STORAGE_BACKEND`. S3 keys use the authenticated user's ID and generated analysis ID, never the email address or original filename. S3 objects are uploaded with AES256 server-side encryption and no public ACL.

`AnalysisResultRepository` continues to persist analysis metadata/results in SQLite at `backend/instance/analyses.sqlite3`, including when uploaded files are stored in S3. Authentication and business profiles continue to use the existing DynamoDB user table.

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

Flask handles server-side requests, authentication workflows, file uploads, and communication between the frontend and analysis components. AWS integrations use the existing user/profile DynamoDB table and optional S3 storage; Textract and SNS email alerts are optional.

### Data Processing

- Pandas
- NumPy

### AWS Cloud Services

| Service | Purpose |
|---|---|
| Amazon EC2 | Hosting the web application |
| Amazon DynamoDB | Existing user/profile records; possible future analysis-result storage |
| Amazon S3 | Optional private storage for original uploaded files |
| Amazon Textract | Optional electricity-bill OCR backend |
| AWS Lambda | Not integrated |
| Amazon SNS | Optional email notifications for energy analysis alerts |
| Amazon CloudWatch | Application logging and monitoring |
| AWS IAM | Managing permissions and access to AWS resources |

The application reuses its existing DynamoDB user/profile table and configured S3 bucket. Users must upload their own dataset; the sample is not configured as live data.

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
      Local or S3 uploaded-   SQLite analysis
         file storage          repository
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

`UploadedFileStorage` and `AnalysisResultRepository` isolate the engine from file storage and SQLite persistence. Configure `STORAGE_BACKEND=s3` to store original uploads in S3; SQLite analysis persistence and DynamoDB authentication/profile storage are unchanged.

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

After signing in, configure or review the Business Profile, continue to Upload Data, and then review the saved analysis on the Dashboard. The navigation remains available so you can revisit your profile and previous analyses. To try the example, choose `backend\sample_data\sample_consumption.csv` yourself; it is not loaded automatically.

Analysis results persist across refreshes in the local SQLite database. Original uploads are kept in local storage by default. Do not put these local files in version control or expose the development server publicly.

## Run with Docker Compose

Install Docker Desktop on Windows or Docker Engine with the Docker Compose v2 plugin on Linux/macOS. From the repository root, make sure the existing root `.env` contains a `SECRET_KEY`, `AWS_REGION`, and `USERS_TABLE`; configure AWS credentials using the standard AWS environment variables when using a local AWS identity. Do not commit `.env`. Compose passes this file into the container at runtime; it is excluded from the image.

Build and start the application:

```powershell
docker compose build
docker compose up -d
```

Open [http://localhost:5000](http://localhost:5000). The container runs Flask through Gunicorn and reports its health through the existing `/health` endpoint. Tesseract and its English language data are installed in the image; the container uses `/usr/bin/tesseract`, while local Windows configuration remains unchanged.

The app reads AWS settings from its environment. Set `AWS_REGION`, `USERS_TABLE`, and, as needed, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `AWS_SESSION_TOKEN` in the root `.env`; use an IAM role in deployed environments where available. To use the existing S3 bucket, set `STORAGE_BACKEND=s3` and `S3_BUCKET_NAME`. Optional Textract and SNS settings remain `BILL_OCR_BACKEND=textract`, `SNS_ENABLED=true`, and `SNS_TOPIC_ARN`. Docker Compose does not create AWS buckets, tables, or topics.

SQLite data is stored in the `energyanalytics-sqlite` named volume mounted at the actual database directory, `/app/backend/instance`. Local-mode uploads are kept in the separate `energyanalytics-uploads` volume. Both survive container recreation and `docker compose down`; avoid `docker compose down -v`, which deletes these volumes and their data.

View application logs and stop the containers with:

```powershell
docker compose logs -f app
docker compose down
```

## Configure private S3 upload storage

The default `STORAGE_BACKEND=local` keeps development and test uploads on disk. To use the private bucket, set the following values in the repository-root `.env`, `backend/.env`, or process environment:

```dotenv
STORAGE_BACKEND=s3
S3_BUCKET_NAME=your-private-bucket-name
AWS_REGION=ap-south-1
```

The S3 adapter uses boto3's standard AWS credential chain: prefer an EC2 instance profile or another IAM role in deployed environments, and use an AWS CLI profile or environment-provided credentials for local testing. The application does not need or log credentials directly. Give its IAM identity only the required `s3:PutObject`, `s3:GetObject`, and `s3:DeleteObject` permissions for `arn:aws:s3:::your-private-bucket-name/users/*`; bill comparison reads the saved dataset from this prefix. Keep S3 Block Public Access enabled and do not grant public access or configure public ACLs. Uploads are sent with S3 server-side encryption (`AES256`).

For a real upload test, start the application with valid AWS credentials, permission to access the configured bucket, and the settings above. Log in using the existing DynamoDB-backed account, upload a valid CSV or XLSX file, and confirm the resulting object exists under `users/{user_id}/analyses/{analysis_id}.{extension}` in the private bucket. The API response and SQLite analysis persistence should remain unchanged. Set `STORAGE_BACKEND=local` to return to local uploads.

## Electricity bill OCR

The Upload Data page accepts JPG, JPEG, and PNG electricity bill images up to 10 MB. The authenticated `/api/electricity-bills` endpoint stores each image privately in the existing S3 bucket under `users/{user_id}/bills/{bill_id}.{extension}`. By default, Tesseract OCR uses Pillow to open the image and extracts raw text and labeled bill details. Results are saved in the existing `electricity_bills` table in SQLite at `backend/instance/analyses.sqlite3`; missing values are saved as `null` rather than inferred. The CSV/XLSX analysis table and flow are unchanged.

Set these values in the repository-root `.env` (already ignored by Git) to use the installed Tesseract executable:

```dotenv
BILL_OCR_BACKEND=tesseract
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
AWS_REGION=ap-south-1
S3_BUCKET_NAME=your-private-bucket-name
```

Install Python dependencies with `python -m pip install -r backend\requirements.txt`. Tesseract itself is a separate system executable and must be installed on the host. To use AWS Textract instead, set `BILL_OCR_BACKEND=textract`, configure credentials through boto3's standard credential chain, and grant `textract:AnalyzeDocument` plus `s3:PutObject`/`s3:GetObject`/`s3:DeleteObject` access for the existing bucket's `users/*` prefix. Both OCR options use the same private S3 bucket and SQLite persistence. Keep S3 Block Public Access enabled and do not add public ACLs. No new bucket, database, or DynamoDB table is required. Unit tests mock OCR and AWS clients and make no live AWS calls.

## Electricity bill vs consumption comparison

The dashboard's **Electricity Bill vs Consumption** section lets a logged-in user select one of their saved electricity bills and one of their saved CSV/XLSX consumption analyses. The comparison API loads both records using the authenticated user's identity; it does not accept a user ID from the browser. Bill extraction results stay in the existing SQLite database, and the original analysis upload is read through the configured local/S3 storage adapter.

The comparison uses the extracted bill's explicit billing period and consumption value. It sums `consumption_kwh` for interval-start timestamps from midnight on the billing start date up to, but not including, midnight after the billing end date. Thus, the bill end date is inclusive. It reports the bill amount, measured dataset total, difference, percentage difference, and coverage when the data supports a reliable comparison.

Coverage is considered complete only when an expected interval can be inferred from at least three dataset records, that interval is no longer than one day and aligns with the full billing-period duration, every expected interval start is represented (within one minute), every billing-period date has records, and no unmatched timestamps remain. Gaps larger than 1.5 times the inferred interval are reported. When the cadence is unknown, dates or intervals are missing, or timestamps do not align, the comparison status is `Insufficient data for a reliable billing-period comparison.` The dashboard may show the observed partial total and coverage details, but it does not extrapolate or fill missing consumption and withholds the difference and percentage.

Interval energy is summed as provided; the feature does not resample or normalize irregular intervals. A difference is descriptive only and does not establish electricity theft, billing fraud, or a meter malfunction. Incomplete or irregular data can limit the comparison's reliability.

## Optional SNS email alerts

EnergyAnalytics can send single-owner email alerts through a dedicated Amazon SNS Standard topic. Notifications are disabled unless `SNS_ENABLED=true` and `SNS_TOPIC_ARN` is configured. The application does not create SNS topics at startup and does not send SMS.

### Set up the owner subscription

Set the owner address and AWS region in the ignored backend or project `.env` file, then run the setup script manually:

```dotenv
AWS_REGION=ap-south-1
SNS_OWNER_EMAIL=owner@example.com
```

```powershell
python backend\setup_sns.py
```

The script creates or reuses the `EnergyAnalytics-Alerts` Standard topic, subscribes the configured email address, and prints the topic ARN. Confirm the subscription from the email before enabling alerts. Add the printed ARN and alert settings to `.env`:

```dotenv
SNS_ENABLED=true
SNS_TOPIC_ARN=arn:aws:sns:ap-south-1:123456789012:EnergyAnalytics-Alerts
AFTER_HOURS_ALERT_THRESHOLD_PERCENT=50
PEAK_ALERT_MULTIPLIER=1.5
BILL_VARIANCE_ALERT_PERCENT=5
```

`SNS_OWNER_EMAIL` is used only by the manual setup script. The application uses the existing boto3 credential chain and needs only `sns:Publish` on the configured topic ARN. The setup identity separately needs `sns:CreateTopic` and `sns:Subscribe` permissions to configure the topic and owner subscription. Keep the topic dedicated to the single project owner; do not add multiple recipients for user-specific metrics or grant the application role permission to manage subscriptions.

Example application-role policy (replace the account ID with the AWS account that owns the topic):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "sns:Publish",
      "Resource": "arn:aws:sns:ap-south-1:123456789012:EnergyAnalytics-Alerts"
    }
  ]
}
```

An alert is sent after a saved analysis when after-hours consumption is strictly greater than its percentage threshold or peak interval consumption is strictly greater than the configured multiple of the mean interval. A bill-variance alert is sent only for a complete comparison whose absolute percentage difference is strictly greater than its threshold. Defaults are 50%, 1.5x, and 5%. Each alert is deduplicated by saved analysis/category or bill/analysis pair, so dashboard reloads and repeated comparisons do not resend it. Failed SNS publishes are recorded and logged without failing analysis or comparisons; they are not automatically retried.

SNS has no upfront fees or minimum commitment; Standard-topic charges depend on API requests, payload size, notification deliveries, and AWS region. Check current [Amazon SNS pricing](https://aws.amazon.com/sns/pricing/) for your account and region. No SMS functionality is configured.

## Production security work

Before public deployment, use HTTPS and secure session cookies; add CSRF protection and rate limiting for authentication and uploads; use a production-grade secret manager and rotatable secrets; enforce authorization and least-privilege IAM; encrypt uploaded files and result storage; add retention/deletion policies, backups, audit logging, dependency scanning, and operational monitoring; and review privacy, consent, and incident-response requirements. The local storage adapters are for development only.
