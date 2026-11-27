# Nginx edge proxy: TLS termination, rate limiting, Telegram IP allow-list.
FROM nginx:1.27-alpine

# openssl is only used to create a temporary self-signed certificate on first boot.
RUN apk add --no-cache openssl

COPY nginx.conf /etc/nginx/nginx.conf
COPY snippets/ /etc/nginx/snippets/
COPY templates/ /etc/nginx/templates/
COPY docker-entrypoint.d/ /docker-entrypoint.d/
RUN chmod +x /docker-entrypoint.d/*.sh && rm -f /etc/nginx/conf.d/default.conf
