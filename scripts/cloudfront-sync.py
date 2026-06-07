"""
Sync CloudFront distribution behaviors from a declarative spec.

Usage:
    python scripts/cloudfront-sync.py --plan       # show diff, don't apply
    python scripts/cloudfront-sync.py --apply      # apply

Edit DISTRIBUTION_ID and BEHAVIORS below to change the desired state, then
re-run with --apply. The script fetches current config, builds the desired
config, prints a diff, and (with --apply) calls update-distribution.

CloudFront managed-policy IDs reference:
    https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-cache-policies.html
"""

import argparse
import copy
import difflib
import json
import subprocess
import sys

DISTRIBUTION_ID = "E3F43ZPYSJYJZU"

# AWS-managed policy IDs (stable, documented).
CACHE_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
CACHE_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"
ORIGIN_ALL_VIEWER = "216adef6-5c7f-47e4-b989-5492eafa07d3"

# Custom policies (created in the AWS console, IDs stable once created).
CACHE_MEDIA_BRANDING = "e865badc-5124-45e1-9197-d8d61345959f"  # Host-keyed
CACHE_PUBLIC_CONTENT = "36089d25-dcfa-48ba-ba19-6b298c920cf0"  # Host + QS, 5min TTL

ALL_METHODS = ["HEAD", "DELETE", "POST", "GET", "OPTIONS", "PUT", "PATCH"]
READ_METHODS = ["HEAD", "GET"]

# Desired behavior list, in precedence order. First match wins.
# Each entry is (path_pattern, cache_policy_id, origin_request_policy_id, methods, compress).
# Default behavior (path "*") comes last.
#
# Compress note: CloudFront with Compress=True buffers the FULL response body
# before forwarding so it can gzip — fatal for streaming endpoints. /conjure/*
# hosts the AI streaming routes (generate, chat, suggest, ai-panel/generate,
# debug-prompt) which all return StreamingResponse(media_type="text/plain"),
# so compression there gives the user a permanent gray "waiting" screen.
BEHAVIORS = [
    ("/static/*",          CACHE_OPTIMIZED,       ORIGIN_ALL_VIEWER, READ_METHODS, True),
    ("/media/*",           CACHE_MEDIA_BRANDING,  ORIGIN_ALL_VIEWER, READ_METHODS, True),
    ("/branding/*",        CACHE_MEDIA_BRANDING,  ORIGIN_ALL_VIEWER, READ_METHODS, True),
    ("/conjure/public-*",  CACHE_PUBLIC_CONTENT,  ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/conjure/*",         CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  False),
    ("/admin/*",           CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/data/*",            CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/sso/*",             CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/uploads/*",         CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/email/*",           CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/webhooks/*",        CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/deploy",            CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/set-password",      CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
    ("/internal*",         CACHE_DISABLED,        ORIGIN_ALL_VIEWER, ALL_METHODS,  True),
]
DEFAULT_BEHAVIOR = ("*", CACHE_PUBLIC_CONTENT, ORIGIN_ALL_VIEWER, ALL_METHODS, True)

# Per-origin overrides, keyed by origin ID. Only origins listed here are
# touched; any other origin (e.g. legacy WPE) passes through unchanged.
# Origin Shield centralizes connection pooling and DNS resolution, eliminating
# stale-connection delays caused by ALB IP rotation. Pick the region nearest
# the origin. ConnectionTimeout dropped from 10s default so failures retry
# fast instead of stalling minutes.
ORIGIN_OVERRIDES = {
    "envisiondata-prod": {
        "ConnectionAttempts": 3,
        "ConnectionTimeout": 2,
        "OriginShield": {"Enabled": True, "OriginShieldRegion": "us-west-2"},
        "CustomOriginConfig": {
            "OriginReadTimeout": 30,
            "OriginKeepaliveTimeout": 5,
        },
    },
}


def build_behavior(target_origin_id, path, cache_policy, origin_policy, methods, compress, is_default):
    b = {
        "TargetOriginId": target_origin_id,
        "TrustedSigners": {"Enabled": False, "Quantity": 0},
        "TrustedKeyGroups": {"Enabled": False, "Quantity": 0},
        "ViewerProtocolPolicy": "redirect-to-https",
        "AllowedMethods": {
            "Quantity": len(methods),
            "Items": methods,
            "CachedMethods": {"Quantity": len(READ_METHODS), "Items": READ_METHODS},
        },
        "SmoothStreaming": False,
        "Compress": compress,
        "LambdaFunctionAssociations": {"Quantity": 0},
        "FieldLevelEncryptionId": "",
        "CachePolicyId": cache_policy,
        "OriginRequestPolicyId": origin_policy,
    }
    if not is_default:
        b["PathPattern"] = path
    return b


def fetch_current():
    r = subprocess.run(
        ["aws", "cloudfront", "get-distribution-config", "--id", DISTRIBUTION_ID],
        check=True, capture_output=True, text=True,
    )
    data = json.loads(r.stdout)
    return data["DistributionConfig"], data["ETag"]


def apply_origin_overrides(origin):
    """Deep-merge per-origin overrides, preserving fields we don't manage
    (DomainName, CustomHeaders, etc.). Origins not in ORIGIN_OVERRIDES are
    returned unchanged."""
    overrides = ORIGIN_OVERRIDES.get(origin["Id"])
    if not overrides:
        return origin
    merged = copy.deepcopy(origin)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def build_desired(current):
    desired = copy.deepcopy(current)
    origin_id = desired["DefaultCacheBehavior"]["TargetOriginId"]

    desired["DefaultCacheBehavior"] = build_behavior(
        origin_id, *DEFAULT_BEHAVIOR, is_default=True
    )

    items = [
        build_behavior(origin_id, path, cp, op, methods, compress, is_default=False)
        for (path, cp, op, methods, compress) in BEHAVIORS
    ]
    desired["CacheBehaviors"] = {"Quantity": len(items), "Items": items}

    desired["Origins"]["Items"] = [
        apply_origin_overrides(o) for o in desired["Origins"]["Items"]
    ]
    return desired


def summarize_origins(cfg):
    lines = []
    for o in cfg["Origins"]["Items"]:
        shield = o.get("OriginShield") or {}
        shield_s = f"on:{shield.get('OriginShieldRegion')}" if shield.get("Enabled") else "off"
        coc = o.get("CustomOriginConfig") or {}
        lines.append(
            f"  origin {o['Id']:24s} shield={shield_s} "
            f"connTimeout={o.get('ConnectionTimeout')}s "
            f"readTimeout={coc.get('OriginReadTimeout')}s "
            f"keepalive={coc.get('OriginKeepaliveTimeout')}s "
            f"attempts={o.get('ConnectionAttempts')}"
        )
    return "\n".join(lines)


def summarize_behaviors(cfg):
    """One-line summary per behavior, for easy diffing."""
    lines = []
    db = cfg["DefaultCacheBehavior"]
    lines.append(f"(default) cache={db.get('CachePolicyId','-')[:8]} origin={db.get('OriginRequestPolicyId','-') and db.get('OriginRequestPolicyId','-')[:8] or 'NONE'} compress={db.get('Compress')}")
    for b in cfg.get("CacheBehaviors", {}).get("Items", []):
        cp = b.get("CachePolicyId", "-")[:8]
        op = b.get("OriginRequestPolicyId")
        op_s = op[:8] if op else "NONE"
        lines.append(f"{b['PathPattern']:24s} cache={cp} origin={op_s} compress={b.get('Compress')}")
    return "\n".join(lines)


def summarize(cfg):
    return summarize_origins(cfg) + "\n" + summarize_behaviors(cfg)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true", help="show diff, don't apply")
    g.add_argument("--apply", action="store_true", help="apply via update-distribution")
    args = ap.parse_args()

    current, etag = fetch_current()
    desired = build_desired(current)

    cur_summary = summarize(current)
    des_summary = summarize(desired)

    print("=== Current ===")
    print(cur_summary)
    print()
    print("=== Desired ===")
    print(des_summary)
    print()
    print("=== Diff ===")
    diff = difflib.unified_diff(
        cur_summary.splitlines(keepends=True),
        des_summary.splitlines(keepends=True),
        fromfile="current", tofile="desired", lineterm="",
    )
    print("".join(diff) or "(no changes)")

    if args.plan:
        return

    if cur_summary == des_summary:
        print("\nNo changes to apply.")
        return

    with open("/tmp/cf-desired.json", "w") as f:
        json.dump(desired, f, indent=2)
    print(f"\nWrote desired config to /tmp/cf-desired.json")
    print(f"Applying with ETag {etag}...")

    r = subprocess.run(
        [
            "aws", "cloudfront", "update-distribution",
            "--id", DISTRIBUTION_ID,
            "--distribution-config", "file:///tmp/cf-desired.json",
            "--if-match", etag,
        ],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        print("update-distribution FAILED:", file=sys.stderr)
        print(r.stderr, file=sys.stderr)
        sys.exit(r.returncode)
    print("Update accepted. CloudFront will be 'InProgress' for ~5-10 minutes.")


if __name__ == "__main__":
    main()
