#!/bin/sh
set -eu
umask 077
cd /state
if [ ! -f ENABLED ]; then
  echo 'BitBlik is disabled. Follow README activation steps; no Nostr or Lightning calls are made.'
  exec sleep infinity
fi
[ -s settings.env ] || { echo 'Missing settings.env' >&2; exit 1; }
# This is operator-owned shell configuration. Never accept it from the browser.
set -a
. ./settings.env
set +a
case "${TERMS_OF_USAGE_NADDR:-}" in naddr1?*) ;; *) echo 'Configure TERMS_OF_USAGE_NADDR before activation' >&2; exit 1;; esac

has_nwc=0
if [ -n "${NWC_URI:-}" ]; then
  has_nwc=1
fi

has_ldk=0
if [ -n "${LDK_SERVER_HOST:-}${LDK_SERVER_PORT:-}${LDK_SERVER_CERT_PATH:-}${LDK_SERVER_MACAROON_PATH:-}${LDK_SERVER_MACAROON:-}${LDK_SERVER_API_KEY:-}" ]; then
  has_ldk=1
fi

has_lnd=0
if [ -n "${LND_HOST:-}${LND_PORT:-}${LND_CERT_PATH:-}${LND_MACAROON_PATH:-}" ]; then
  has_lnd=1
fi

backend_count=$((has_nwc + has_ldk + has_lnd))
if [ "$backend_count" -eq 0 ]; then
  echo 'No payment backend configured in settings.env. Configure Allod/ldk-server (hooks/provision-allod), LND (hooks/provision-lnd), or NWC_URI.' >&2
  exit 1
fi
if [ "$backend_count" -gt 1 ]; then
  echo 'Multiple payment backends configured in settings.env; configure exactly one of LDK_SERVER_*, LND_*, or NWC_URI.' >&2
  exit 1
fi

if [ "$has_ldk" -eq 1 ]; then
  [ -n "${LDK_SERVER_HOST:-}" ] || { echo 'Missing LDK_SERVER_HOST in settings.env' >&2; exit 1; }
  [ -n "${LDK_SERVER_CERT_PATH:-}" ] || { echo 'Missing LDK_SERVER_CERT_PATH in settings.env' >&2; exit 1; }
  [ -s "$LDK_SERVER_CERT_PATH" ] || { echo "Missing ldk-server TLS certificate: $LDK_SERVER_CERT_PATH" >&2; exit 1; }
  ldk_auth_count=0
  [ -n "${LDK_SERVER_MACAROON_PATH:-}" ] && ldk_auth_count=$((ldk_auth_count + 1))
  [ -n "${LDK_SERVER_MACAROON:-}" ] && ldk_auth_count=$((ldk_auth_count + 1))
  [ -n "${LDK_SERVER_API_KEY:-}" ] && ldk_auth_count=$((ldk_auth_count + 1))
  if [ "$ldk_auth_count" -ne 1 ]; then
    echo 'Configure exactly one of LDK_SERVER_MACAROON_PATH, LDK_SERVER_MACAROON, or LDK_SERVER_API_KEY in settings.env' >&2
    exit 1
  fi
  if [ -n "${LDK_SERVER_MACAROON_PATH:-}" ]; then
    [ -s "$LDK_SERVER_MACAROON_PATH" ] || { echo "Missing ldk-server macaroon: $LDK_SERVER_MACAROON_PATH" >&2; exit 1; }
  fi
elif [ "$has_lnd" -eq 1 ]; then
  [ -n "${LND_HOST:-}" ] || { echo 'Missing LND_HOST in settings.env' >&2; exit 1; }
  [ -n "${LND_PORT:-}" ] || { echo 'Missing LND_PORT in settings.env' >&2; exit 1; }
  [ -n "${LND_CERT_PATH:-}" ] || { echo 'Missing LND_CERT_PATH in settings.env' >&2; exit 1; }
  [ -n "${LND_MACAROON_PATH:-}" ] || { echo 'Missing LND_MACAROON_PATH in settings.env' >&2; exit 1; }
  [ -s "$LND_CERT_PATH" ] || { echo "Missing LND TLS certificate: $LND_CERT_PATH" >&2; exit 1; }
  [ -s "$LND_MACAROON_PATH" ] || { echo "Missing restricted LND macaroon: $LND_MACAROON_PATH" >&2; exit 1; }
elif [ "$has_nwc" -eq 1 ]; then
  case "${NWC_URI:-}" in nostr+walletconnect://?*) ;; *) echo 'Invalid NWC_URI in settings.env' >&2; exit 1;; esac
fi

export DB_PASSWORD="$(cat /secrets/db-password)"
# Key generation/loading is upstream-owned; /state preserves the generated file.
exec /app/bin/bundle/bin/server
