"""S3-backed media storage for Conjure.

All media lives in a single bucket, keyed by tenant slug:
    {tenant_id}/{uuid}.{ext}

Everything is private. Read access is via short-lived presigned GET URLs.
Uploads go direct from the browser via presigned PUT URLs.
"""

import os
import uuid
from pathlib import PurePosixPath

import boto3
from botocore.exceptions import ClientError

_PRESIGNED_GET_TTL = 900  # 15 minutes
_PRESIGNED_PUT_TTL = 300  # 5 minutes
_MAX_UPLOAD_BYTES = 10_000_000  # 10 MB


def _bucket() -> str:
    bucket = os.environ.get("MEDIA_S3_BUCKET")
    if not bucket:
        raise RuntimeError("MEDIA_S3_BUCKET environment variable is not set")
    return bucket


def _s3():
    return boto3.client("s3")


def make_s3_key(tenant_id: str, filename: str) -> str:
    """Build a unique S3 object key: {tenant_id}/{uuid}.{ext}"""
    ext = PurePosixPath(filename).suffix.lower() or ".bin"
    return f"{tenant_id}/{uuid.uuid4()}{ext}"


def presigned_put_url(s3_key: str, mime_type: str) -> str:
    """Generate a presigned PUT URL for direct browser upload."""
    return _s3().generate_presigned_url(
        "put_object",
        Params={
            "Bucket": _bucket(),
            "Key": s3_key,
            "ContentType": mime_type,
        },
        ExpiresIn=_PRESIGNED_PUT_TTL,
    )


def presigned_get_url(s3_key: str) -> str:
    """Generate a presigned GET URL for reading a private object."""
    return _s3().generate_presigned_url(
        "get_object",
        Params={"Bucket": _bucket(), "Key": s3_key},
        ExpiresIn=_PRESIGNED_GET_TTL,
    )


def get_object(s3_key: str):
    """Fetch an object from S3. Returns a dict with Body (StreamingBody),
    ContentType, and ContentLength keys. Used by the proxying /media/{id}
    endpoint so the runtime iframe's strict img-src CSP doesn't have to
    allow cross-origin S3 redirects."""
    return _s3().get_object(Bucket=_bucket(), Key=s3_key)


def upload_object(s3_key: str, content: bytes, mime_type: str) -> None:
    """Upload bytes directly from the backend (used for migration and branding)."""
    _s3().put_object(
        Bucket=_bucket(),
        Key=s3_key,
        Body=content,
        ContentType=mime_type,
    )


def delete_object(s3_key: str) -> None:
    """Delete an object from S3. Idempotent — ignores missing keys."""
    try:
        _s3().delete_object(Bucket=_bucket(), Key=s3_key)
    except ClientError:
        pass
