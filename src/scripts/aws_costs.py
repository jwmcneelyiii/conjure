"""
AWS Cost Explorer script — detailed cost breakdown for the past 12 months.
Used as a Conjure script data connection in the EnvisionData admin instance.

Requires the ce:GetCostAndUsage permission on the AWS credentials/profile
available to the running process.
"""

from datetime import datetime, timedelta

import boto3


def _get_ce():
    return boto3.client("ce", region_name="us-east-1")


def list_all():
    """Return a detailed monthly cost breakdown by service for the past 12 months."""
    ce = _get_ce()

    end = datetime.utcnow().replace(day=1)  # first of current month
    start = (end - timedelta(days=365)).replace(day=1)  # ~12 months back

    result = ce.get_cost_and_usage(
        TimePeriod={
            "Start": start.strftime("%Y-%m-%d"),
            "End": end.strftime("%Y-%m-%d"),
        },
        Granularity="MONTHLY",
        Metrics=["UnblendedCost", "UsageQuantity"],
        GroupBy=[
            {"Type": "DIMENSION", "Key": "SERVICE"},
        ],
    )

    rows = []
    row_id = 0
    for period in result.get("ResultsByTime", []):
        period_start = period["TimePeriod"]["Start"]
        period_end = period["TimePeriod"]["End"]
        # Format as readable month label
        month_label = datetime.strptime(period_start, "%Y-%m-%d").strftime("%b %Y")

        for group in period.get("Groups", []):
            service = group["Keys"][0]
            cost = float(group["Metrics"]["UnblendedCost"]["Amount"])
            usage_qty = float(group["Metrics"]["UsageQuantity"]["Amount"])
            unit = group["Metrics"]["UsageQuantity"].get("Unit", "")

            # Skip zero-cost line items
            if cost == 0 and usage_qty == 0:
                continue

            row_id += 1
            rows.append({
                "id": row_id,
                "month": month_label,
                "period_start": period_start,
                "period_end": period_end,
                "service": service,
                "cost": round(cost, 2),
                "usage_quantity": round(usage_qty, 2),
                "usage_unit": unit,
            })

    # Sort by period descending, then cost descending within each month
    rows.sort(key=lambda r: (-datetime.strptime(r["period_start"], "%Y-%m-%d").timestamp(), -r["cost"]))

    return rows
