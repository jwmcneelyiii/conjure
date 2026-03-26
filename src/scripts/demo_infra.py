"""
Demo script connection — simulates a load balancer inventory
aggregated from multiple sources.

In a real scenario this would hit AWS APIs, query DynamoDB,
join with a site database, etc. For demo purposes it returns
static data, but the pattern is identical.
"""


def list_all():
    """Return unified load balancer inventory."""
    return [
        {
            "id": "lb-001",
            "name": "lb-prod-web-1",
            "site": "acme.com",
            "environment": "production",
            "region": "us-west-2",
            "type": "ALB",
            "status": "healthy",
            "target_count": 4,
            "requests_per_min": 12400,
            "ssl_expiry": "2026-09-15",
            "owner_team": "platform",
        },
        {
            "id": "lb-002",
            "name": "lb-prod-api-1",
            "site": "api.acme.com",
            "environment": "production",
            "region": "us-west-2",
            "type": "NLB",
            "status": "healthy",
            "target_count": 8,
            "requests_per_min": 45200,
            "ssl_expiry": "2026-11-02",
            "owner_team": "backend",
        },
        {
            "id": "lb-003",
            "name": "lb-staging-web-1",
            "site": "staging.acme.com",
            "environment": "staging",
            "region": "us-west-2",
            "type": "ALB",
            "status": "degraded",
            "target_count": 2,
            "requests_per_min": 340,
            "ssl_expiry": "2026-06-20",
            "owner_team": "platform",
        },
        {
            "id": "lb-004",
            "name": "lb-prod-internal-1",
            "site": "internal.acme.com",
            "environment": "production",
            "region": "us-east-1",
            "type": "ALB",
            "status": "healthy",
            "target_count": 3,
            "requests_per_min": 2100,
            "ssl_expiry": "2027-01-10",
            "owner_team": "infra",
        },
        {
            "id": "lb-005",
            "name": "lb-prod-cdn-origin",
            "site": "cdn.acme.com",
            "environment": "production",
            "region": "us-west-2",
            "type": "ALB",
            "status": "healthy",
            "target_count": 6,
            "requests_per_min": 89000,
            "ssl_expiry": "2026-08-01",
            "owner_team": "platform",
        },
        {
            "id": "lb-006",
            "name": "lb-dev-api-1",
            "site": "dev-api.acme.com",
            "environment": "development",
            "region": "us-west-2",
            "type": "ALB",
            "status": "unhealthy",
            "target_count": 1,
            "requests_per_min": 12,
            "ssl_expiry": "2026-04-15",
            "owner_team": "backend",
        },
    ]
