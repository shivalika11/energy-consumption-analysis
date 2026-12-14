import hashlib
import hmac
import os
import re
import uuid
from pathlib import Path
from datetime import datetime, timezone, timedelta

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from flask import (
    Flask,
    jsonify,
    request,
    send_from_directory,
    session,
    redirect,
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from analysis import DatasetError, analyze_bytes
from bill_comparison import compare_bill_and_dataset
from electricity_bill import (
    BillExtractionError,
    BillOCRProcessingError,
    create_bill_extractor,
)
from notifications import EnergyNotificationService
from storage import (
    LocalBillExtractionRepository,
    LocalAnalysisResultRepository,
    LocalNotificationEventRepository,
    LocalUploadedFileStorage,
    S3UploadedFileStorage,
)


# ==================================================
# 1. PROJECT PATHS
# ==================================================
BASE_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "frontend"
INSTANCE_DIR = BACKEND_DIR / "instance"
UPLOADS_DIR = BACKEND_DIR / "uploads"
BILL_UPLOAD_MAX_BYTES = 10 * 1024 * 1024


# ==================================================
# 2. LOAD ENVIRONMENT VARIABLES
# ==================================================
# Prefer backend-local settings, while allowing the repository-root .env used
# by this project. Existing process environment variables retain precedence.
load_dotenv(BACKEND_DIR / ".env")
load_dotenv(BASE_DIR / ".env")

AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
USERS_TABLE_NAME = os.getenv("USERS_TABLE", "EnergyUsers")
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local").strip().lower()
BILL_OCR_BACKEND = os.getenv("BILL_OCR_BACKEND", "tesseract").strip().lower()
SECRET_KEY = os.getenv("SECRET_KEY")

if not SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY is missing. Configure it in the repository .env "
        "or backend/.env file."
    )


# ==================================================
# 3. FLASK CONFIGURATION
# ==================================================
app = Flask(__name__)

app.config.update(
    SECRET_KEY=SECRET_KEY,
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",

    # Local development only.
    # Enable secure cookies when deployed over HTTPS.
    SESSION_COOKIE_SECURE=False,

    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)


# ==================================================
# 4. AWS DYNAMODB CONNECTION
# ==================================================
dynamodb = boto3.resource(
    "dynamodb",
    region_name=AWS_REGION,
)

users_table = dynamodb.Table(USERS_TABLE_NAME)
if STORAGE_BACKEND == "local":
    uploaded_file_storage = LocalUploadedFileStorage(UPLOADS_DIR)
elif STORAGE_BACKEND == "s3":
    uploaded_file_storage = S3UploadedFileStorage(region_name=AWS_REGION)
else:
    raise RuntimeError(
        "STORAGE_BACKEND must be set to 'local' or 's3'."
    )
analysis_result_repository = LocalAnalysisResultRepository(
    INSTANCE_DIR / "analyses.sqlite3"
)
bill_extraction_repository = LocalBillExtractionRepository(
    INSTANCE_DIR / "analyses.sqlite3"
)
notification_event_repository = LocalNotificationEventRepository(
    INSTANCE_DIR / "analyses.sqlite3"
)
if isinstance(uploaded_file_storage, S3UploadedFileStorage):
    bill_file_storage = uploaded_file_storage
elif os.getenv("S3_BUCKET_NAME"):
    bill_file_storage = S3UploadedFileStorage(region_name=AWS_REGION)
else:
    bill_file_storage = None
bill_extractor = create_bill_extractor(
    BILL_OCR_BACKEND,
    region_name=AWS_REGION,
)
notification_service = EnergyNotificationService(
    notification_event_repository,
    region_name=AWS_REGION,
    logger=app.logger,
)


def _notify_analysis_safely(analysis):
    try:
        notification_service.notify_analysis(analysis)
    except Exception as error:
        app.logger.error(
            "Energy analysis notifications failed (%s).",
            error.__class__.__name__,
        )


def _notify_bill_comparison_safely(
    bill_id,
    analysis_id,
    comparison,
    analysis_date,
):
    try:
        notification_service.notify_bill_comparison(
            bill_id,
            analysis_id,
            comparison,
            analysis_date,
        )
    except Exception as error:
        app.logger.error(
            "Bill comparison notifications failed (%s).",
            error.__class__.__name__,
        )


def _user_id_from_email(email):
    normalized_email = email.strip().lower().encode("utf-8")
    return hmac.new(
        SECRET_KEY.encode("utf-8"),
        normalized_email,
        hashlib.sha256,
    ).hexdigest()


def _authenticated_user_id():
    email = session.get("user_email")
    if not isinstance(email, str) or not email.strip():
        return None
    return _user_id_from_email(email)


def _business_profile_for_user(email):
    response = users_table.get_item(
        Key={"email": email},
        ConsistentRead=True,
    )
    user = response.get("Item", {})
    return {
        "opening_time": user.get("opening_time", ""),
        "closing_time": user.get("closing_time", ""),
        "low_occupancy": user.get("low_occupancy", ""),
    }


@app.errorhandler(413)
def request_entity_too_large(_error):
    if request.endpoint == "upload_electricity_bill":
        message = "The electricity bill image exceeds the 10 MB limit."
    else:
        message = "The uploaded file exceeds the 16 MB limit."
    return jsonify({
        "success": False,
        "message": message,
    }), 413


# ==================================================
# 5. HOME PAGE
# ==================================================
@app.route("/")
def home():
    return send_from_directory(
        FRONTEND_DIR,
        "index.html",
    )


# ==================================================
# 6. HEALTH CHECK
# ==================================================
@app.route("/health")
def health():
    return jsonify({
        "status": "healthy",
        "message": "Flask backend is working correctly",
    }), 200


# ==================================================
# 7. SERVE CSS FILES
# ==================================================
@app.route("/css/<path:filename>")
def serve_css(filename):
    return send_from_directory(
        FRONTEND_DIR / "css",
        filename,
    )


# ==================================================
# 8. SERVE JAVASCRIPT FILES
# ==================================================
@app.route("/js/<path:filename>")
def serve_js(filename):
    return send_from_directory(
        FRONTEND_DIR / "js",
        filename,
    )


# ==================================================
# 9. SERVE FRONTEND PAGES
# ==================================================
@app.route("/pages/<path:filename>")
def serve_pages(filename):

    protected_pages = {
        "dashboard.html",
        "profile.html",
        "upload.html",
    }

    page_name = Path(filename).name

    # Require login before serving protected pages.
    if page_name in protected_pages and "user_email" not in session:
        return redirect("/")

    return send_from_directory(
        FRONTEND_DIR / "pages",
        filename,
    )


# ==================================================
# 10. USER REGISTRATION
# ==================================================
@app.route("/api/register", methods=["POST"])
def register():

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "message": "Invalid registration data.",
        }), 400

    full_name = str(
        data.get("full_name") or ""
    ).strip()

    email = str(
        data.get("email") or ""
    ).strip().lower()

    password = data.get("password")

    if not isinstance(password, str):
        password = ""

    # Validate name.
    if not full_name:
        return jsonify({
            "success": False,
            "message": "Full name is required.",
        }), 400

    # Validate email.
    if not email or not re.fullmatch(
        r"[^@\s]+@[^@\s]+\.[^@\s]+",
        email,
    ):
        return jsonify({
            "success": False,
            "message": "Please enter a valid email address.",
        }), 400

    # Validate password.
    if len(password) < 8:
        return jsonify({
            "success": False,
            "message": "Password must contain at least 8 characters.",
        }), 400

    # Store only a password hash, never the plain-text password.
    password_hash = generate_password_hash(password)

    user_item = {
        "email": email,
        "full_name": full_name,
        "password_hash": password_hash,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    try:
        users_table.put_item(
            Item=user_item,

            # Prevent overwriting an existing account.
            ConditionExpression="attribute_not_exists(email)",
        )

        return jsonify({
            "success": True,
            "message": "Registration successful.",
        }), 201

    except ClientError as error:

        error_code = error.response.get(
            "Error", {}
        ).get("Code")

        if error_code == "ConditionalCheckFailedException":
            return jsonify({
                "success": False,
                "message": "An account with this email already exists.",
            }), 409

        app.logger.exception("DynamoDB registration error")

        return jsonify({
            "success": False,
            "message": "Could not register your account. Please try again.",
        }), 500

    except Exception:
        app.logger.exception("Unexpected registration error")

        return jsonify({
            "success": False,
            "message": "An unexpected error occurred.",
        }), 500


# ==================================================
# 11. USER LOGIN
# ==================================================
@app.route("/api/login", methods=["POST"])
def login():

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "message": "Invalid login data.",
        }), 400

    email = str(
        data.get("email") or ""
    ).strip().lower()

    password = data.get("password")

    if not isinstance(password, str):
        password = ""

    if not email or not password:
        return jsonify({
            "success": False,
            "message": "Email and password are required.",
        }), 400

    try:
        # Find the registered user in DynamoDB.
        response = users_table.get_item(
            Key={"email": email},
            ConsistentRead=True,
        )

        user = response.get("Item")

        # Verify the supplied password against its stored hash.
        if not user or not check_password_hash(
            user.get("password_hash", ""),
            password,
        ):
            return jsonify({
                "success": False,
                "message": "Invalid email or password.",
            }), 401

        # Start a fresh authenticated session.
        session.clear()

        session["user_email"] = email
        session["user_id"] = _user_id_from_email(email)
        session["full_name"] = user.get("full_name", "")
        session.permanent = True

        return jsonify({
            "success": True,
            "message": "Login successful.",
            "redirect_url": "/pages/dashboard.html",
        }), 200

    except Exception:
        app.logger.exception("Login error")

        return jsonify({
            "success": False,
            "message": "A server error occurred during login.",
        }), 500


# ==================================================
# 12. CURRENT USER
# ==================================================
@app.route("/api/me", methods=["GET"])
def current_user():

    if "user_email" not in session:
        return jsonify({
            "authenticated": False,
        }), 401

    return jsonify({
        "authenticated": True,
        "email": session["user_email"],
        "full_name": session.get("full_name", ""),
    }), 200


# ==================================================
# 13. BUSINESS PROFILE
# ==================================================
@app.route("/api/profile", methods=["GET", "POST"])
def business_profile():

    if "user_email" not in session:
        return jsonify({
            "message": "Please log in first.",
        }), 401

    email = session["user_email"]

    # ----------------------------------------------
    # GET: Load the saved business profile.
    # ----------------------------------------------
    if request.method == "GET":

        try:
            response = users_table.get_item(
                Key={"email": email},
                ConsistentRead=True,
            )

            user = response.get("Item", {})

            return jsonify({
                "profile": {
                    "businessName": user.get(
                        "business_name", ""
                    ),
                    "businessType": user.get(
                        "business_type", ""
                    ),
                    "openingTime": user.get(
                        "opening_time", ""
                    ),
                    "closingTime": user.get(
                        "closing_time", ""
                    ),
                    "lowOccupancy": user.get(
                        "low_occupancy", ""
                    ),
                    "equipment": user.get(
                        "equipment", ""
                    ),
                }
            }), 200

        except Exception:
            app.logger.exception(
                "Could not load business profile"
            )

            return jsonify({
                "message": "Could not load the profile.",
            }), 500

    # ----------------------------------------------
    # POST: Save the business profile.
    # ----------------------------------------------
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "message": "Invalid profile data.",
        }), 400

    # These keys must match the existing profile.js.
    business_name = str(
        data.get("businessName") or ""
    ).strip()

    business_type = str(
        data.get("businessType") or ""
    ).strip()

    opening_time = str(
        data.get("openingTime") or ""
    ).strip()

    closing_time = str(
        data.get("closingTime") or ""
    ).strip()

    low_occupancy = str(
        data.get("lowOccupancy") or ""
    ).strip()

    equipment = str(
        data.get("equipment") or ""
    ).strip()

    # Validate required fields.
    if not business_name or not business_type:
        return jsonify({
            "message": "Business name and type are required.",
        }), 400

    if len(business_name) > 150 or len(equipment) > 3000:
        return jsonify({
            "message": "Business name or equipment information is too long.",
        }), 400

    try:
        # Save the profile to the existing user's DynamoDB record.
        users_table.update_item(
            Key={"email": email},

            UpdateExpression="""
                SET business_name = :bn,
                    business_type = :bt,
                    opening_time = :ot,
                    closing_time = :ct,
                    low_occupancy = :lo,
                    equipment = :eq,
                    profile_updated_at = :updated
            """,

            ExpressionAttributeValues={
                ":bn": business_name,
                ":bt": business_type,
                ":ot": opening_time,
                ":ct": closing_time,
                ":lo": low_occupancy,
                ":eq": equipment,
                ":updated": datetime.now(
                    timezone.utc
                ).isoformat(),
            },

            # Only update an existing registered user's record.
            ConditionExpression="attribute_exists(email)",
        )
        
        return jsonify({
            "success": True,
            "message": "Business profile saved successfully.",
        }), 200

    except Exception:
        app.logger.exception(
            "Could not save business profile"
        )

        return jsonify({
            "message": "Could not save the profile. Please try again.",
        }), 500


# ==================================================
# 14. CONSUMPTION ANALYSIS
# ==================================================
@app.route("/api/analyses", methods=["GET", "POST"])
def analyses():
    user_id = _authenticated_user_id()
    if user_id is None:
        return jsonify({
            "success": False,
            "message": "Please log in first.",
        }), 401

    if request.method == "GET":
        try:
            return jsonify({
                "analyses": analysis_result_repository.list_for_user(user_id),
            }), 200
        except Exception:
            app.logger.exception("Could not retrieve analysis results")
            return jsonify({
                "success": False,
                "message": "Could not load your analyses.",
            }), 500

    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify({
            "success": False,
            "message": "Choose a CSV or XLSX consumption dataset to upload.",
        }), 400

    original_filename = secure_filename(upload.filename)
    if not original_filename:
        return jsonify({
            "success": False,
            "message": "The uploaded file must have a valid filename.",
        }), 400

    extension = Path(original_filename).suffix.lower()
    if extension not in {".csv", ".xlsx"}:
        return jsonify({
            "success": False,
            "message": "Only CSV and XLSX consumption datasets are supported.",
        }), 400

    file_type = extension[1:]
    content = upload.read(app.config["MAX_CONTENT_LENGTH"] + 1)
    if len(content) > app.config["MAX_CONTENT_LENGTH"]:
        return jsonify({
            "success": False,
            "message": "The uploaded file exceeds the 16 MB limit.",
        }), 413

    uploaded_at = datetime.now(timezone.utc).isoformat()
    try:
        profile = _business_profile_for_user(session["user_email"])
        analysis = analyze_bytes(content, file_type, profile)
    except DatasetError as error:
        return jsonify({
            "success": False,
            "message": str(error),
        }), 400
    except Exception:
        app.logger.exception("Could not analyze uploaded consumption data")
        return jsonify({
            "success": False,
            "message": "Could not analyze this dataset. Please try again.",
        }), 500

    result = {
        "analysis_id": str(uuid.uuid4()),
        "user_id": user_id,
        "original_filename": original_filename,
        "file_type": file_type,
        "uploaded_at": uploaded_at,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        **analysis,
    }
    storage_key = (
        f"users/{user_id}/analyses/"
        f"{result['analysis_id']}.{file_type}"
    )

    try:
        uploaded_file_storage.save(storage_key, content)
        analysis_result_repository.save(result, storage_key)
    except Exception:
        try:
            uploaded_file_storage.delete(storage_key)
        except Exception:
            app.logger.error("Could not clean up an incomplete upload")
        app.logger.error("Could not persist analysis result")
        return jsonify({
            "success": False,
            "message": "Could not save this analysis. Please try again.",
        }), 500

    _notify_analysis_safely(result)
    return jsonify({
        "success": True,
        "analysis": result,
    }), 201


@app.route("/api/electricity-bills", methods=["GET", "POST"])
def upload_electricity_bill():
    user_id = _authenticated_user_id()
    if user_id is None:
        return jsonify({
            "success": False,
            "message": "Please log in first.",
        }), 401

    if request.method == "GET":
        try:
            return jsonify({
                "bills": bill_extraction_repository.list_for_user(user_id),
            }), 200
        except Exception:
            app.logger.exception("Could not retrieve electricity bills")
            return jsonify({
                "success": False,
                "message": "Could not load your saved bills.",
            }), 500

    if bill_file_storage is None:
        app.logger.error("Electricity bill S3 storage is not configured")
        return jsonify({
            "success": False,
            "message": "Electricity bill uploads are not configured.",
        }), 503

    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify({
            "success": False,
            "message": "Choose an electricity bill image to upload.",
        }), 400

    original_filename = secure_filename(upload.filename)
    if not original_filename:
        return jsonify({
            "success": False,
            "message": "The uploaded file must have a valid filename.",
        }), 400

    extension = Path(original_filename).suffix.lower()
    if extension not in {".jpg", ".jpeg", ".png"}:
        return jsonify({
            "success": False,
            "message": "Only JPG, JPEG, and PNG bill images are supported.",
        }), 400

    content = upload.read(BILL_UPLOAD_MAX_BYTES + 1)
    if len(content) > BILL_UPLOAD_MAX_BYTES:
        return jsonify({
            "success": False,
            "message": "The electricity bill image exceeds the 10 MB limit.",
        }), 413

    valid_signature = (
        content.startswith(b"\x89PNG\r\n\x1a\n")
        if extension == ".png"
        else content.startswith(b"\xff\xd8\xff")
    )
    if not valid_signature:
        return jsonify({
            "success": False,
            "message": "The file contents do not match a supported image type.",
        }), 400

    bill_id = str(uuid.uuid4())
    uploaded_at = datetime.now(timezone.utc).isoformat()
    storage_key = f"users/{user_id}/bills/{bill_id}{extension}"

    try:
        bill_file_storage.save(storage_key, content)
    except Exception:
        app.logger.exception("Could not store uploaded electricity bill")
        return jsonify({
            "success": False,
            "message": "Could not store this bill image. Please try again.",
        }), 503

    try:
        extraction = bill_extractor.extract(content)
    except BillExtractionError:
        _delete_bill_object(storage_key)
        return jsonify({
            "success": False,
            "message": (
                "Could not detect useful bill details. "
                "Try a clearer, well-lit image."
            ),
        }), 422
    except BillOCRProcessingError:
        _delete_bill_object(storage_key)
        app.logger.exception("Configured OCR engine could not process bill")
        return jsonify({
            "success": False,
            "message": "Could not process this bill right now. Please try again.",
        }), 502
    except (BotoCoreError, ClientError):
        _delete_bill_object(storage_key)
        app.logger.exception("AWS Textract could not process electricity bill")
        return jsonify({
            "success": False,
            "message": "Could not process this bill right now. Please try again.",
        }), 502
    except Exception:
        _delete_bill_object(storage_key)
        app.logger.exception("Could not extract electricity bill details")
        return jsonify({
            "success": False,
            "message": "Could not process this bill right now. Please try again.",
        }), 502

    bill = {
        "bill_id": bill_id,
        "user_id": user_id,
        "original_filename": original_filename,
        "file_type": extension[1:],
        "uploaded_at": uploaded_at,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "fields": extraction["fields"],
        "raw_text": extraction["raw_text"],
    }

    try:
        bill_extraction_repository.save(bill, storage_key)
    except Exception:
        _delete_bill_object(storage_key)
        app.logger.exception("Could not persist electricity bill extraction")
        return jsonify({
            "success": False,
            "message": "Could not save the extracted bill. Please try again.",
        }), 500

    return jsonify({
        "success": True,
        "bill": {
            "bill_id": bill_id,
            "fields": extraction["fields"],
        },
    }), 201


def _delete_bill_object(storage_key):
    try:
        bill_file_storage.delete(storage_key)
    except Exception:
        app.logger.exception("Could not clean up an incomplete bill upload")


@app.route("/api/bill-comparisons", methods=["POST"])
def compare_bill_with_analysis():
    user_id = _authenticated_user_id()
    if user_id is None:
        return jsonify({
            "success": False,
            "message": "Please log in first.",
        }), 401

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({
            "success": False,
            "message": "Select a saved bill and consumption analysis.",
        }), 400
    bill_id = payload.get("bill_id")
    analysis_id = payload.get("analysis_id")
    try:
        uuid.UUID(bill_id)
        uuid.UUID(analysis_id)
    except (ValueError, TypeError, AttributeError):
        return jsonify({
            "success": False,
            "message": "Select a saved bill and consumption analysis.",
        }), 400

    try:
        bill = bill_extraction_repository.get_for_user(bill_id, user_id)
        analysis = analysis_result_repository.get_for_user(
            analysis_id,
            user_id,
        )
        upload = analysis_result_repository.get_upload_for_user(
            analysis_id,
            user_id,
        )
        if bill is None or analysis is None or upload is None:
            return jsonify({
                "success": False,
                "message": "The selected bill or analysis was not found.",
            }), 404

        dataset_bytes = uploaded_file_storage.read(upload["storage_key"])
        comparison = compare_bill_and_dataset(
            bill,
            upload["file_type"],
            dataset_bytes,
        )
        _notify_bill_comparison_safely(
            bill_id,
            analysis_id,
            comparison,
            analysis.get("analyzed_at"),
        )
        return jsonify({
            "comparison": comparison,
        }), 200
    except Exception:
        app.logger.exception("Could not compare bill and consumption analysis")
        return jsonify({
            "success": False,
            "message": "Could not compare these records. Please try again.",
        }), 500


@app.route("/api/analyses/latest", methods=["GET"])
def latest_analysis():
    user_id = _authenticated_user_id()
    if user_id is None:
        return jsonify({
            "success": False,
            "message": "Please log in first.",
        }), 401

    try:
        results = analysis_result_repository.list_for_user(user_id, limit=1)
        if not results:
            return jsonify({
                "analysis": None,
            }), 200
        return jsonify({
            "analysis": results[0],
        }), 200
    except Exception:
        app.logger.exception("Could not retrieve latest analysis")
        return jsonify({
            "success": False,
            "message": "Could not load your latest analysis.",
        }), 500


@app.route("/api/analyses/<analysis_id>", methods=["GET"])
def get_analysis(analysis_id):
    user_id = _authenticated_user_id()
    if user_id is None:
        return jsonify({
            "success": False,
            "message": "Please log in first.",
        }), 401

    try:
        uuid.UUID(analysis_id)
    except (ValueError, TypeError, AttributeError):
        return jsonify({
            "success": False,
            "message": "Analysis not found.",
        }), 404

    try:
        result = analysis_result_repository.get_for_user(analysis_id, user_id)
        if result is None:
            return jsonify({
                "success": False,
                "message": "Analysis not found.",
            }), 404
        return jsonify({
            "analysis": result,
        }), 200
    except Exception:
        app.logger.exception("Could not retrieve requested analysis")
        return jsonify({
            "success": False,
            "message": "Could not load this analysis.",
        }), 500


# ==================================================
# 15. USER LOGOUT
# ==================================================
@app.route("/logout", methods=["POST"])
def logout():

    session.clear()

    return redirect("/")


# ==================================================
# 16. RUN FLASK APPLICATION
# ==================================================
if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True,
    )