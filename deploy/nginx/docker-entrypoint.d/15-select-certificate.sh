#!/bin/sh
# Point /etc/nginx/certs/current at the Let's Encrypt certificate if one exists, otherwise at a
# temporary self-signed certificate. This lets nginx start (and serve ACME challenges) before the
# first real certificate is issued. Also starts a periodic reload so renewed certificates are
# picked up without restarting the container.
set -eu

: "${DOMAIN:?DOMAIN must be set}"
LE_DIR="/etc/letsencrypt/live/${DOMAIN}"
SELF_DIR="/etc/nginx/certs/selfsigned"
CURRENT="/etc/nginx/certs/current"

mkdir -p /etc/nginx/certs /var/www/certbot

if [ -s "${LE_DIR}/fullchain.pem" ] && [ -s "${LE_DIR}/privkey.pem" ]; then
    ln -sfn "${LE_DIR}" "${CURRENT}"
    echo "certificate: using Let's Encrypt certificate for ${DOMAIN}"
else
    if [ ! -s "${SELF_DIR}/fullchain.pem" ]; then
        mkdir -p "${SELF_DIR}"
        openssl req -x509 -nodes -newkey rsa:2048 -days 7 \
            -subj "/CN=${DOMAIN}" \
            -keyout "${SELF_DIR}/privkey.pem" -out "${SELF_DIR}/fullchain.pem" 2>/dev/null
    fi
    ln -sfn "${SELF_DIR}" "${CURRENT}"
    echo "certificate: WARNING using temporary self-signed certificate for ${DOMAIN}"
fi

# Pick up renewed certificates (certbot renews in its own container).
( while sleep "${NGINX_RELOAD_INTERVAL:-12h}"; do nginx -s reload; done ) &
