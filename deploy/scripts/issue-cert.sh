#!/usr/bin/env bash
# Issue the first Let's Encrypt certificate for $DOMAIN and switch nginx over to it.
#
# Usage: deploy/scripts/issue-cert.sh <contact-email> [--staging]
#
# Preconditions: the stack is running (nginx serves /.well-known/acme-challenge/ on port 80)
# and the domain's A record points at this host. Renewal afterwards is automatic (certbot service).
set -euo pipefail

cd "$(dirname "$0")/../.."

email="${1:?usage: $0 <contact-email> [--staging]}"
staging_flag=""
[[ "${2:-}" == "--staging" ]] && staging_flag="--staging"

domain="$(grep -E '^DOMAIN=' .env 2>/dev/null | cut -d= -f2- || true)"
domain="${domain:-ebuilder.uz}"

public_ip="$(curl -fsS -4 --max-time 5 https://api.ipify.org || true)"
dns_ip="$(getent ahostsv4 "$domain" | awk 'NR==1 {print $1}' || true)"
if [[ -n "$public_ip" && "$dns_ip" != "$public_ip" ]]; then
    echo "error: $domain resolves to '${dns_ip:-nothing}', but this host is $public_ip." >&2
    echo "       Update the DNS A record and wait for it to propagate, then retry." >&2
    exit 1
fi

docker compose run --rm --entrypoint certbot certbot certonly \
    --webroot -w /var/www/certbot \
    -d "$domain" \
    --email "$email" --agree-tos --no-eff-email \
    --non-interactive $staging_flag

# Re-run the nginx entrypoint hook so it links the real certificate.
docker compose restart nginx
echo "certificate issued for $domain; nginx restarted"
