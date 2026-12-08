#!/bin/sh
# One-time preparation of the demo server: secrets, configuration and the site address.
# Existing files are kept, so running it again changes nothing.
set -eu
cd "$(dirname "$0")"

umask 077
mkdir -p secrets
[ -f secrets/db_password.txt ] || openssl rand -base64 48 | tr -d '\n' > secrets/db_password.txt
[ -f secrets/auth_signing_key.txt ] || openssl rand -base64 48 | tr -d '\n' > secrets/auth_signing_key.txt
[ -f secrets/credential_encryption_key.txt ] ||
  openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n' > secrets/credential_encryption_key.txt

umask 022
[ -f config.toml ] || cp config.toml.example config.toml

if [ ! -f .env ]; then
  address=${1:-}
  if [ -z "$address" ]; then
    ip=$(curl -fsS https://checkip.amazonaws.com)
    address="$(echo "$ip" | tr . -).sslip.io"
  fi
  printf 'SITE_ADDRESS=%s\n' "$address" > .env
fi

printf 'Ready. Site address: %s\n' "$(sed -n 's/^SITE_ADDRESS=//p' .env)"
