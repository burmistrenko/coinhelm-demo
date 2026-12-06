#!/bin/sh
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
secret_dir="$project_dir/local-secrets"
config_file="$project_dir/deploy/local/config.toml"

mkdir -p "$secret_dir"

create_secret() {
  target=$1
  if [ ! -f "$target" ]; then
    umask 077
    openssl rand -base64 48 | tr -d '\n' > "$target"
  fi
}

create_secret "$secret_dir/db_password.txt"
create_secret "$secret_dir/auth_signing_key.txt"

if [ ! -f "$secret_dir/credential_encryption_key.txt" ]; then
  umask 077
  openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n' > "$secret_dir/credential_encryption_key.txt"
fi

if [ ! -f "$config_file" ]; then
  cp "$project_dir/deploy/local/config.toml.example" "$config_file"
fi

printf '%s\n' "Local configuration and secret files are ready."
