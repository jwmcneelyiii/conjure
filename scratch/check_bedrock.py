"""
Check Bedrock model access.
Run with: poetry run python check_bedrock.py
"""
import boto3

session = boto3.Session(profile_name="conjure")
client = session.client("bedrock", region_name="us-west-2")

print("=== Inference Profiles ===")
response = client.list_inference_profiles()
for p in response.get("inferenceProfileSummaries", []):
    print(f"{p['inferenceProfileId']:<70} {p['status']}")

print("\n=== Foundation Models (Anthropic) ===")
response = client.list_foundation_models(byProvider="Anthropic")
for m in response["modelSummaries"]:
    status = m.get("modelLifecycle", {}).get("status", "unknown")
    print(f"{m['modelId']:<60} {status}")
