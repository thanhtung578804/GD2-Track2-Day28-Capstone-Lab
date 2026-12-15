#!/usr/bin/env python3
"""Idempotent MinIO bucket initializer using pure Python stdlib (AWS SigV4).

Creates required S3 buckets (default: lake, artifacts, langfuse) without needing
`minio/mc` or external pip packages. Safe to re-run on an existing MinIO instance.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
REGION = "us-east-1"
SERVICE = "s3"


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _sigv4_headers(
    method: str, host: str, canonical_uri: str, access_key: str, secret_key: str
) -> dict[str, str]:
    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    canonical_headers = (
        f"host:{host}\n"
        f"x-amz-content-sha256:{EMPTY_SHA256}\n"
        f"x-amz-date:{amz_date}\n"
    )
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = "\n".join(
        [method, canonical_uri, "", canonical_headers, signed_headers, EMPTY_SHA256]
    )

    credential_scope = f"{date_stamp}/{REGION}/{SERVICE}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    k_date = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _sign(k_date, REGION)
    k_service = _sign(k_region, SERVICE)
    k_signing = _sign(k_service, "aws4_request")
    signature = hmac.new(
        k_signing, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return {
        "Host": host,
        "x-amz-date": amz_date,
        "x-amz-content-sha256": EMPTY_SHA256,
        "Authorization": auth_header,
    }


def _s3_request(
    endpoint: str, method: str, bucket: str, access_key: str, secret_key: str
) -> int:
    parsed = urllib.parse.urlparse(endpoint)
    host = parsed.netloc
    canonical_uri = f"/{bucket}"
    url = f"{endpoint.rstrip('/')}{canonical_uri}"
    headers = _sigv4_headers(method, host, canonical_uri, access_key, secret_key)
    req = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as err:
        return int(err.code)


def ensure_bucket(
    endpoint: str, bucket: str, access_key: str, secret_key: str
) -> None:
    for attempt in range(1, 6):
        try:
            code = _s3_request(endpoint, "PUT", bucket, access_key, secret_key)
            if code in (200, 204):
                print(f"[minio-init] Bucket '{bucket}': created (HTTP {code})")
                break
            if code == 409:
                print(f"[minio-init] Bucket '{bucket}': already exists (HTTP 409, ok)")
                break
            raise RuntimeError(f"Unexpected HTTP {code} creating bucket '{bucket}'")
        except Exception as exc:
            if attempt == 5:
                raise
            print(f"[minio-init] Retry {attempt}/5 for '{bucket}': {exc}", file=sys.stderr)
            time.sleep(2)

    head_code = _s3_request(endpoint, "HEAD", bucket, access_key, secret_key)
    if head_code != 200:
        raise RuntimeError(f"HEAD /{bucket} returned HTTP {head_code}")
    print(f"[minio-init] Verified bucket '{bucket}' via HEAD (HTTP 200)")


def main() -> int:
    endpoint = os.environ.get("MINIO_ENDPOINT", "http://minio:9000")
    access_key = os.environ.get("MINIO_ROOT_USER", "minioadmin")
    secret_key = os.environ.get("MINIO_ROOT_PASSWORD", "")
    buckets_raw = os.environ.get("MINIO_BUCKETS", "lake,artifacts,langfuse")
    buckets = [b.strip() for b in buckets_raw.split(",") if b.strip()]

    if not secret_key:
        print("ERROR: MINIO_ROOT_PASSWORD is not set", file=sys.stderr)
        return 1

    for bucket in buckets:
        ensure_bucket(endpoint, bucket, access_key, secret_key)

    print(f"[minio-init] All {len(buckets)} buckets ready: {', '.join(buckets)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
