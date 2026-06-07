"""
Sync AWS WAFv2 Web ACL rules from a declarative spec.

Usage:
    poetry run python scripts/waf-sync.py --plan      # show diff, don't apply
    poetry run python scripts/waf-sync.py --apply     # apply

Edit MANAGED_RULE_GROUPS and RATE_RULES below to change the desired state.
Rules whose Name does NOT start with `conjure-` are preserved verbatim from
the current Web ACL (so Sentinel rules and any other externally-managed rules
are left alone).

Strategy:
- AWS managed rule groups start in `count` mode. Watch CloudWatch sampled
  requests for a week, then flip individual groups to `none` to enable
  blocking.
- CommonRuleSet has three rule-level overrides baked in (SizeRestrictions_BODY,
  CrossSiteScripting_BODY, GenericRFI_BODY) so page-save POSTs and the rich-
  text editor don't get blocked when the group is promoted to block mode.

CloudFront Web ACLs MUST live in us-east-1 regardless of where your origin is.
"""

import argparse
import copy
import difflib
import json
import subprocess
import sys

SCOPE = "CLOUDFRONT"
REGION = "us-east-1"
WEB_ACL_NAME = "envision_waf"
WEB_ACL_ID = "1bfa848e-ebee-4b1b-9126-0534ebd2f69b"

# Prefix that marks rules managed by this script. Anything else is preserved.
MANAGED_PREFIX = "conjure-"

# ---------------------------------------------------------------------------
# Desired state — edit these to change the Web ACL.
# ---------------------------------------------------------------------------

# AWS-managed rule groups. `override` controls group-level action:
#   "count" = whole group counts only (no blocking)
#   "none"  = use each rule's default action (blocking)
# `rule_overrides` flips individual rules in a group to a different action,
# regardless of the group-level override.
MANAGED_RULE_GROUPS = [
    {
        "name": "conjure-amazon-ip-reputation",
        "priority": 10,
        "vendor": "AWS",
        "rule_group": "AWSManagedRulesAmazonIpReputationList",
        "override": "count", # set to "none" to apply a block to this rule
    },
    {
        "name": "conjure-known-bad-inputs",
        "priority": 20,
        "vendor": "AWS",
        "rule_group": "AWSManagedRulesKnownBadInputsRuleSet",
        "override": "count",
    },
    {
        "name": "conjure-common-rule-set",
        "priority": 30,
        "vendor": "AWS",
        "rule_group": "AWSManagedRulesCommonRuleSet",
        "override": "count",
        # These three would block legitimate Conjure traffic if active.
        # Keep them in count even after the group is promoted to "none".
        "rule_overrides": {
            "SizeRestrictions_BODY": "count",      # page saves > 8KB
            "CrossSiteScripting_BODY": "count",    # Quill editor pastes HTML
            "GenericRFI_BODY": "count",            # URLs in binding fields
        },
    },
    {
        "name": "conjure-linux",
        "priority": 40,
        "vendor": "AWS",
        "rule_group": "AWSManagedRulesLinuxRuleSet",
        "override": "count",
    },
]

# Rate-based rules. WAF aggregates over a 5-minute sliding window per IP.
# Minimum limit is 100 requests / 5 min.
RATE_RULES = [
    {
        "name": "conjure-rate-limit-credentials",
        "priority": 5,
        "limit": 100,
        "action": "count",  # flip to "block" once you've watched the metrics
        # Each entry: (positional_constraint, path).
        # Use EXACTLY for single endpoints, STARTS_WITH for path prefixes.
        "match_paths": [
            ("EXACTLY",     "/conjure/login"),
            ("EXACTLY",     "/conjure/forgot-password"),
            ("STARTS_WITH", "/conjure/password-reset"),
            ("STARTS_WITH", "/conjure/mfa"),
        ],
    },
]

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------

def action(name):
    return {name.title() if name in ("count", "block", "allow") else name: {}}


def visibility(metric_name):
    return {
        "SampledRequestsEnabled": True,
        "CloudWatchMetricsEnabled": True,
        "MetricName": metric_name,
    }


def build_managed_rule(spec):
    stmt = {
        "ManagedRuleGroupStatement": {
            "VendorName": spec["vendor"],
            "Name": spec["rule_group"],
        }
    }
    if spec.get("rule_overrides"):
        stmt["ManagedRuleGroupStatement"]["RuleActionOverrides"] = [
            {"Name": rname, "ActionToUse": {act.title(): {}}}
            for rname, act in spec["rule_overrides"].items()
        ]
    return {
        "Name": spec["name"],
        "Priority": spec["priority"],
        "Statement": stmt,
        "OverrideAction": {spec["override"].title(): {}},
        "VisibilityConfig": visibility(spec["name"].replace("-", "_")),
    }


def build_rate_rule(spec):
    path_statements = []
    for constraint, path in spec["match_paths"]:
        path_statements.append({
            "ByteMatchStatement": {
                "SearchString": path,
                "FieldToMatch": {"UriPath": {}},
                "TextTransformations": [{"Priority": 0, "Type": "NONE"}],
                "PositionalConstraint": constraint,
            }
        })

    if len(path_statements) == 1:
        scope_down = path_statements[0]
    else:
        scope_down = {"OrStatement": {"Statements": path_statements}}

    return {
        "Name": spec["name"],
        "Priority": spec["priority"],
        "Statement": {
            "RateBasedStatement": {
                "Limit": spec["limit"],
                "AggregateKeyType": "IP",
                "ScopeDownStatement": scope_down,
            }
        },
        "Action": {spec["action"].title(): {}},
        "VisibilityConfig": visibility(spec["name"].replace("-", "_")),
    }


def fetch_current():
    r = subprocess.run(
        [
            "aws", "wafv2", "get-web-acl",
            "--scope", SCOPE, "--region", REGION,
            "--name", WEB_ACL_NAME, "--id", WEB_ACL_ID,
        ],
        check=True, capture_output=True, text=True,
    )
    data = json.loads(r.stdout)
    return data["WebACL"], data["LockToken"]


def build_desired(current):
    desired = copy.deepcopy(current)

    # Preserve anything not managed by this script.
    preserved = [r for r in current.get("Rules", []) if not r["Name"].startswith(MANAGED_PREFIX)]

    # New managed rules.
    managed = (
        [build_rate_rule(s) for s in RATE_RULES]
        + [build_managed_rule(s) for s in MANAGED_RULE_GROUPS]
    )

    desired["Rules"] = sorted(preserved + managed, key=lambda r: r["Priority"])
    return desired


def rule_action_summary(r):
    if "OverrideAction" in r:
        return "override=" + next(iter(r["OverrideAction"].keys())).lower()
    if "Action" in r:
        return "action=" + next(iter(r["Action"].keys())).lower()
    return "?"


def rule_kind(r):
    stmt = r.get("Statement", {})
    if "ManagedRuleGroupStatement" in stmt:
        return "managed:" + stmt["ManagedRuleGroupStatement"]["Name"]
    if "RateBasedStatement" in stmt:
        return f"rate:{stmt['RateBasedStatement']['Limit']}/5m"
    if "IPSetReferenceStatement" in stmt or "OrStatement" in stmt:
        return "custom"
    if "RegexPatternSetReferenceStatement" in stmt:
        return "regex"
    return next(iter(stmt.keys()), "?")


def summarize(rules):
    lines = []
    for r in sorted(rules, key=lambda r: r["Priority"]):
        lines.append(
            f"  p{r['Priority']:>3} {r['Name']:<40s} {rule_kind(r):<55s} {rule_action_summary(r)}"
        )
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    current, lock_token = fetch_current()
    desired = build_desired(current)

    cur_summary = summarize(current.get("Rules", []))
    des_summary = summarize(desired["Rules"])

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
    diff_text = "".join(diff)
    print(diff_text or "(no changes)")

    if args.plan:
        return

    if not diff_text:
        print("\nNo changes to apply.")
        return

    update = {
        "Name": WEB_ACL_NAME,
        "Scope": SCOPE,
        "Id": WEB_ACL_ID,
        "LockToken": lock_token,
        "DefaultAction": desired["DefaultAction"],
        "Description": current.get("Description", ""),
        "Rules": desired["Rules"],
        "VisibilityConfig": desired["VisibilityConfig"],
    }
    with open("/tmp/waf-desired.json", "w") as f:
        json.dump(update, f, indent=2)
    print(f"\nWrote update payload to /tmp/waf-desired.json")
    print(f"Applying with LockToken {lock_token}...")

    r = subprocess.run(
        [
            "aws", "wafv2", "update-web-acl",
            "--region", REGION,
            "--cli-input-json", "file:///tmp/waf-desired.json",
        ],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        print("update-web-acl FAILED:", file=sys.stderr)
        print(r.stderr, file=sys.stderr)
        sys.exit(r.returncode)
    print("Update accepted. New LockToken:", json.loads(r.stdout).get("NextLockToken"))


if __name__ == "__main__":
    main()
