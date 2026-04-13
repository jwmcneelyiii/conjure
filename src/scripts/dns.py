"""
DNS management script — manage Route 53 records for EnvisionData-controlled domains.
Used as a Conjure script data connection in the EnvisionData admin instance.

Only manages records in the envisiondata.com hosted zone.
Client-controlled DNS is always manual.
"""

import boto3

_meta = {
    "description": (
        "DNS record manager for Route 53. Lists, creates, and deletes DNS records "
        "in the envisiondata.com hosted zone. Used to point tenant hostnames at the "
        "Conjure ALB. Also handles ACM certificate requests and ALB listener attachment "
        "automatically when creating records."
    ),
    "hints": [
        "The 'id' field is a composite of name|type — do not display it directly, use the 'name' field",
        "The 'type' field is the DNS record type (A, CNAME, ALIAS, etc.) — display as read-only",
        "The 'value' field shows the target (ALB alias or IP) — display as read-only",
        "The 'ttl' field shows 'alias' for alias records or a number for standard records",
        "When creating, only 'name' is required — the system auto-creates an ALIAS to the ALB",
        "Creating a record also requests an ACM certificate and attaches it to the ALB",
        "There is no update operation — delete and re-create to change a record",
        "Only manages envisiondata.com zone records — client-controlled DNS is always manual",
    ],
}

HOSTED_ZONE_ID = "Z01703832XW9Q9PI3AEJV"
ALB_DNS_NAME = "envisiondata-954194276.us-west-2.elb.amazonaws.com"
ALB_HOSTED_ZONE_ID = "Z1H1FL5HABSF5"  # ALB's canonical hosted zone (for alias records)


def _get_route53():
    return boto3.client("route53")


def _get_acm():
    return boto3.client("acm", region_name="us-west-2")


def _get_elbv2():
    return boto3.client("elbv2", region_name="us-west-2")


def list_all():
    """List all DNS records in the envisiondata.com hosted zone."""
    r53 = _get_route53()
    records = []
    paginator = r53.get_paginator("list_resource_record_sets")
    for page in paginator.paginate(HostedZoneId=HOSTED_ZONE_ID):
        for rr in page["ResourceRecordSets"]:
            record_type = rr["Type"]
            name = rr["Name"].rstrip(".")
            # Show alias target or record values
            if "AliasTarget" in rr:
                value = rr["AliasTarget"]["DNSName"].rstrip(".")
            elif "ResourceRecords" in rr:
                value = ", ".join(r["Value"] for r in rr["ResourceRecords"])
            else:
                value = ""
            records.append({
                "id": f"{name}|{record_type}",
                "name": name,
                "type": record_type,
                "value": value,
                "ttl": rr.get("TTL", "alias"),
            })
    return records


def create_dns(data: dict):
    """Create a DNS record pointing at the ALB.

    For *.envisiondata.com subdomains, uses an alias record (no TTL, instant).
    Also checks if an ACM cert is needed and requests one if so.
    """
    hostname = data.get("name", "").strip().rstrip(".")
    if not hostname:
        raise ValueError("Hostname is required")

    r53 = _get_route53()

    # Create alias record pointing at ALB
    r53.change_resource_record_sets(
        HostedZoneId=HOSTED_ZONE_ID,
        ChangeBatch={
            "Changes": [{
                "Action": "UPSERT",
                "ResourceRecordSet": {
                    "Name": hostname,
                    "Type": "A",
                    "AliasTarget": {
                        "HostedZoneId": ALB_HOSTED_ZONE_ID,
                        "DNSName": ALB_DNS_NAME,
                        "EvaluateTargetHealth": False,
                    },
                },
            }],
        },
    )

    # Check if this hostname is covered by the wildcard cert
    cert_status = "covered by wildcard"
    if not _is_wildcard_covered(hostname):
        cert_arn = _request_cert(hostname)
        cert_status = f"requested: {cert_arn}"

    return {
        "id": f"{hostname}|A",
        "name": hostname,
        "type": "A",
        "value": ALB_DNS_NAME,
        "ttl": "alias",
        "cert_status": cert_status,
    }


def _is_wildcard_covered(hostname: str) -> bool:
    """Check if hostname is a direct subdomain of envisiondata.com (covered by *.envisiondata.com)."""
    parts = hostname.split(".")
    # *.envisiondata.com covers foo.envisiondata.com but NOT foo.bar.envisiondata.com
    return len(parts) == 3 and hostname.endswith(".envisiondata.com")


def _request_cert(hostname: str) -> str:
    """Request an ACM certificate with DNS validation and create the validation record."""
    acm = _get_acm()

    # Request the certificate
    resp = acm.request_certificate(
        DomainName=hostname,
        ValidationMethod="DNS",
    )
    cert_arn = resp["CertificateArn"]

    # Wait briefly for validation details to populate
    import time
    for _ in range(10):
        cert = acm.describe_certificate(CertificateArn=cert_arn)
        options = cert["Certificate"].get("DomainValidationOptions", [])
        if options and "ResourceRecord" in options[0]:
            break
        time.sleep(2)

    # Create the DNS validation record in Route 53
    if options and "ResourceRecord" in options[0]:
        validation = options[0]["ResourceRecord"]
        r53 = _get_route53()
        r53.change_resource_record_sets(
            HostedZoneId=HOSTED_ZONE_ID,
            ChangeBatch={
                "Changes": [{
                    "Action": "UPSERT",
                    "ResourceRecordSet": {
                        "Name": validation["Name"],
                        "Type": validation["Type"],
                        "TTL": 300,
                        "ResourceRecords": [{"Value": validation["Value"]}],
                    },
                }],
            },
        )

    # Attach to ALB listener once validated (async — cert validates in background)
    _attach_cert_to_alb(cert_arn)

    return cert_arn


def _attach_cert_to_alb(cert_arn: str):
    """Add a certificate to the ALB HTTPS listener."""
    elbv2 = _get_elbv2()

    # Find the HTTPS listener
    lbs = elbv2.describe_load_balancers()
    for lb in lbs["LoadBalancers"]:
        listeners = elbv2.describe_listeners(LoadBalancerArn=lb["LoadBalancerArn"])
        for listener in listeners["Listeners"]:
            if listener["Port"] == 443:
                elbv2.add_listener_certificates(
                    ListenerArn=listener["ListenerArn"],
                    Certificates=[{"CertificateArn": cert_arn}],
                )
                return

    raise RuntimeError("No HTTPS listener found on ALB")


def delete_dns(row_id: str):
    """Delete a DNS record from Route 53."""
    parts = row_id.rsplit("|", 1)
    if len(parts) != 2:
        raise ValueError("Invalid record ID")
    name, record_type = parts

    # Don't allow deleting SOA or NS records
    if record_type in ("SOA", "NS"):
        raise ValueError(f"Cannot delete {record_type} records")

    r53 = _get_route53()

    # Get the current record to know its full details
    response = r53.list_resource_record_sets(
        HostedZoneId=HOSTED_ZONE_ID,
        StartRecordName=name,
        StartRecordType=record_type,
        MaxItems="1",
    )
    for rr in response["ResourceRecordSets"]:
        if rr["Name"].rstrip(".") == name and rr["Type"] == record_type:
            r53.change_resource_record_sets(
                HostedZoneId=HOSTED_ZONE_ID,
                ChangeBatch={
                    "Changes": [{
                        "Action": "DELETE",
                        "ResourceRecordSet": rr,
                    }],
                },
            )
            return True

    raise ValueError(f"Record {name} ({record_type}) not found")
