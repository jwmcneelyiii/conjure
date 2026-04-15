"""Read/write the tenants config document from S3.

Single source of truth across all app instances. No local fallback —
if S3 is unreachable or TENANTS_S3_BUCKET is unset, callers fail loud.
"""

import json
import os

import boto3

_TENANTS_KEY = "tenants.json"


def _bucket() -> str:
    bucket = os.environ.get("TENANTS_S3_BUCKET")
    if not bucket:
        raise RuntimeError("TENANTS_S3_BUCKET environment variable is not set")
    return bucket


def read_tenants() -> dict:
    s3 = boto3.client("s3")
    resp = s3.get_object(Bucket=_bucket(), Key=_TENANTS_KEY)
    return json.loads(resp["Body"].read())


def write_tenants(data: dict) -> None:
    s3 = boto3.client("s3")
    body = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    s3.put_object(
        Bucket=_bucket(),
        Key=_TENANTS_KEY,
        Body=body,
        ContentType="application/json",
    )
