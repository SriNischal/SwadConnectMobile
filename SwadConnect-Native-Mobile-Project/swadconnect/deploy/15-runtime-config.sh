#!/bin/sh
set -eu
# Reject malformed or shell/JS-active characters. Public config only.
for domain in "$CUSTOMER_HOST" "$PARTNER_HOST" "$RIDER_HOST" "$ADMIN_HOST"; do
  case "$domain" in ""|*[!a-zA-Z0-9.-]*) exit 1;; esac
done
key="${GOOGLE_BROWSER_KEY:-}"
base="${PUBLIC_MEDIA_BASE:-}"
case "$key" in *[!a-zA-Z0-9_-]*) exit 1;; esac
case "$base" in ""|https://*) ;; *) exit 1;; esac
case "$base" in *[!a-zA-Z0-9.:/_-]*) exit 1;; esac
for app in customer partner rider admin; do
  printf 'window.__SWAD_CONFIG__={"googleMapsKey":"%s","publicMediaBase":"%s"};\n' "$key" "$base" > "/usr/share/nginx/html/$app/swad-runtime.js"
done
