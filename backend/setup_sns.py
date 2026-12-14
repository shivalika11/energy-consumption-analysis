import os
import sys
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BACKEND_DIR.parent
TOPIC_NAME = "EnergyAnalytics-Alerts"


def main():
    load_dotenv(BACKEND_DIR / ".env")
    load_dotenv(PROJECT_DIR / ".env")
    owner_email = os.getenv("SNS_OWNER_EMAIL", "").strip()
    if not owner_email:
        print(
            "Set SNS_OWNER_EMAIL in backend/.env or the project .env first.",
            file=sys.stderr,
        )
        return 1

    try:
        sns = boto3.client(
            "sns",
            region_name=os.getenv("AWS_REGION", "ap-south-1"),
        )
        topic = sns.create_topic(Name=TOPIC_NAME)
        topic_arn = topic["TopicArn"]
        sns.subscribe(
            TopicArn=topic_arn,
            Protocol="email",
            Endpoint=owner_email,
        )
    except (BotoCoreError, ClientError) as error:
        print(
            f"SNS setup failed ({error.__class__.__name__}).",
            file=sys.stderr,
        )
        return 1

    print(f"Topic ARN: {topic_arn}")
    print(
        f"A confirmation email was sent to {owner_email}. "
        "The owner must confirm the subscription before email alerts are delivered."
    )
    print(
        "Set SNS_TOPIC_ARN to this ARN and SNS_ENABLED=true to enable alerts."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
