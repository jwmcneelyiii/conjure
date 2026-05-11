#!/bin/bash
# Smoke-test the AI endpoint rate limiter from a non-dev IP (e.g. EC2,
# phone tether, anywhere that isn't your home WAN). The bucket is per-
# client-IP, so running this from your normal dev machine would lock
# yourself out of the browser for the window.
#
# Sends malformed JSON bodies so each request consumes a rate-limit slot
# WITHOUT actually invoking the AI handler — pydantic rejects the body
# with 422 before Anthropic is ever called. Cost: $0.
#
# Expected pattern: ~20 × 422 followed by ~5 × 429.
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

echo "Hammering ${ENDPOINT} with 25 malformed POSTs."
echo "Expect ~20 × 422 (handler rejects empty body), then ~5 × 429 (rate-limited)."
echo

count_422=0
count_429=0
count_other=0
first_429_at=""

for i in $(seq 1 25); do
  status=$(curl -s -o /dev/null -w "%{http_code}" \
    -X POST "${ENDPOINT}" \
    -H "Content-Type: application/json" \
    -d '{}')
  printf "  %2d: HTTP %s\n" "$i" "$status"
  case "$status" in
    422) count_422=$((count_422 + 1)) ;;
    429)
      count_429=$((count_429 + 1))
      [ -z "$first_429_at" ] && first_429_at="$i"
      ;;
    *)   count_other=$((count_other + 1)) ;;
  esac
done

echo
echo "Summary: ${count_422} × 422, ${count_429} × 429, ${count_other} × other"
[ -n "$first_429_at" ] && echo "First 429 at request #${first_429_at} (limit is 20/min)."

if [ "$count_429" -gt 0 ] && [ "$count_422" -ge 15 ]; then
  echo "✓ Rate limiter is working."
  exit 0
else
  echo "✗ Rate limiter does NOT appear to be working as expected."
  echo "  Expected: ~20 × 422 followed by ~5 × 429"
  echo "  Possible causes: limiter not registered, X-Forwarded-For not"
  echo "  reaching the server (so all requests bucket to the ALB IP),"
  echo "  or the deploy doesn't include the rate_limit branch yet."
  exit 1
fi
