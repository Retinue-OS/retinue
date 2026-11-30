#!/bin/sh
# One-shot bootstrap of the shipped Forgejo (the `forgejo-init` service of the
# `forge` compose profile). Idempotent: runs on every `up`, changes nothing
# once done.
#
#   1. The owner: FORGEJO_OWNER_USER, an administrator. It never uses a
#      password; the dashboard's sign-in sets it through the X-WEBAUTH-USER
#      header (see deploy/traefik/edge/forgejo.yml). Its random password is
#      discarded.
#   2. `retinue`: the account the agents push as. Not an administrator, so its
#      token cannot act as anyone else (no Sudo header) nor change Forgejo's
#      settings. Chamber repositories are created under it; the owner, as
#      administrator, sees and manages all of them.
#   3. The `retinue` account's access token, written to /token/token for the
#      retinue container (mounted read-only there). Issued once; delete the
#      file and rerun to issue a new one.
#
# Runs as root only to write /token; every forgejo command runs as `git`, the
# user the image's server runs as (it refuses to run as root).
set -eu

OWNER="${FORGEJO_OWNER_USER:-owner}"
BOT=retinue
CONFIG=/data/gitea/conf/app.ini
TOKEN_FILE=/token/token

case "$OWNER" in
  ""|*[!a-zA-Z0-9_.-]*)
    echo "[forgejo-init] FORGEJO_OWNER_USER '$OWNER' is not a valid user name." >&2
    exit 1
    ;;
esac
if [ "$OWNER" = "$BOT" ]; then
  echo "[forgejo-init] FORGEJO_OWNER_USER must not be '$BOT'; that is the agents' account." >&2
  exit 1
fi

# Every argument here is fixed or validated above, so joining them is safe.
fj() {
  su git -s /bin/sh -c "forgejo --config $CONFIG $*"
}

user_exists() {
  fj admin user list | awk 'NR > 1 { print $2 }' | grep -qx "$1"
}

if user_exists "$OWNER"; then
  echo "[forgejo-init] Owner '$OWNER' exists."
else
  fj admin user create --username "$OWNER" --email "$OWNER@retinue.local" \
    --random-password --admin --must-change-password=false > /dev/null
  echo "[forgejo-init] Created owner '$OWNER'."
fi

if user_exists "$BOT"; then
  echo "[forgejo-init] Account '$BOT' exists."
else
  fj admin user create --username "$BOT" --email "$BOT@retinue.local" \
    --random-password --must-change-password=false > /dev/null
  echo "[forgejo-init] Created account '$BOT'."
fi

if [ -s "$TOKEN_FILE" ]; then
  echo "[forgejo-init] Token present."
else
  token="$(fj admin user generate-access-token --username "$BOT" \
    --token-name "chambers-$(date +%Y%m%d%H%M%S)" \
    --scopes write:repository,write:user --raw)"
  umask 077
  printf '%s' "$token" > "$TOKEN_FILE.tmp"
  mv "$TOKEN_FILE.tmp" "$TOKEN_FILE"
  echo "[forgejo-init] Issued the '$BOT' token."
fi
