#!/bin/bash
# Smoke-test the AI endpoint rate limiter from a non-dev IP (e.g. EC2,
# phone tether, anywhere that isn't your home WAN). The bucket is per-
# client-IP, so running this from your normal dev machine would lock
# yourself out of the browser for the window.
#
# Sends a structurally-valid body with a sentinel non-existent user_id.
# The body passes pydantic validation, the slowapi decorator increments
# the rate-limit bucket, then the handler looks up the user, finds None,
# and returns 404 — all WITHOUT invoking Anthropic. Cost: $0.
#
# (Why not malformed JSON? Pydantic 422s before the slowapi decorator
# fires, so empty-body floods never touch the bucket. We need to pass
# validation to test the limiter.)
#
# Expected pattern: ~20 × 404 followed by ~5 × 429.
#
# Usage:
#   ./test_rate_limit.sh https://your-tenant.example.com
#
# After running, wait ~60s for the per-minute window to reset before
# re-running, and ~60min for the per-hour window if you exhaust that one.

set -u

URL="${1:-}"
if [ -z "$URL" ]; then
  echo "Usage: $0 <tenant-base-url>"
  echo "Example: $0 https://tenant.envisiondata.com"
  exit 1
fi

ENDPOINT="${URL%/}/conjure/generate"

echo "Hammering ${ENDPOINT} with 25 valid-shape POSTs (sentinel user_id)."
echo "Expect ~20 × 404 (no such user), then ~5 × 429 (rate-limited)."
echo

PAYLOAD='{"user_id":"00000000-0000-0000-0000-000000000000","prompt":"rate-limit test"}'

count_404=0
count_429=0
count_other=0
first_429_at=""

for i in $(seq 1 25); do
  status=$(curl -s -o /dev/null -w "%{http_code}" \
    -X POST "${ENDPOINT}" \
    -H "Content-Type: application/json" \
    -d "${PAYLOAD}")
  printf "  %2d: HTTP %s\n" "$i" "$status"
  case "$status" in
    404) count_404=$((count_404 + 1)) ;;
    429)
      count_429=$((count_429 + 1))
      [ -z "$first_429_at" ] && first_429_at="$i"
      ;;
    *)   count_other=$((count_other + 1)) ;;
  esac
done

echo
echo "Summary: ${count_404} × 404, ${count_429} × 429, ${count_other} × other"
[ -n "$first_429_at" ] && echo "First 429 at request #${first_429_at} (limit is 20/min)."

if [ "$count_429" -gt 0 ] && [ "$count_404" -ge 15 ]; then
  echo "✓ Rate limiter is working."
  exit 0
else
  echo "✗ Rate limiter does NOT appear to be working as expected."
  echo "  Expected: ~20 × 404 followed by ~5 × 429"
  echo "  Possible causes: limiter not registered, X-Forwarded-For not"
  echo "  reaching the server (so all requests bucket to the ALB IP),"
  echo "  or the deploy doesn't include the rate-limit branch yet."
  exit 1
fi
