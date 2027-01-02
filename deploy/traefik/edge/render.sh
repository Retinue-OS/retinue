#!/bin/sh
# Entry point of the shipped Traefik (the `edge` compose profile).
#
# Renders the dynamic configuration for this deployment's domain from the
# templates next to this script, then starts Traefik with the static flags
# docker-compose.yml passes as the command. Traefik reads its routes from these
# files only (the file provider): it has no Docker provider and no access to the
# Docker socket, and labels on other services are ignored.
#
# Which files are rendered follows what the deployment runs:
#   routers.yml   always: the dashboard and the letterbox host
#   ara.yml       when ARA_MCP_ENABLED is set (the Ask-Ara connector)
#   forgejo.yml   when RETINUE_PROFILES contains `forge`
#   sms.yml       when RETINUE_PROFILES contains `sms`
#   public.yml    when RETINUE_PROFILES contains `public` (chamber public
#                 folders, at RETINUE_PUBLIC_HOST, default public.<domain>)
# (RETINUE_PROFILES defaults to COMPOSE_PROFILES in docker-compose.yml; set it
# in .env when profiles are enabled with `--profile` flags instead.)
# The client-certificate option is used when deploy/traefik/dynamic holds
# retinue-client-ca.crt; without it the routers use Traefik's default TLS
# options and the dashboard asks for the password only.
set -eu

# Paths inside the container; overridable only for tests/test_edge_forge.py.
TEMPLATES="${EDGE_TEMPLATES:-/edge}"
TLS_SOURCE="${EDGE_TLS_SOURCE:-/edge-tls}"
OUT="${EDGE_OUT:-/etc/traefik/dynamic}"

domain="${RETINUE_DOMAIN:-}"
if [ -z "$domain" ]; then
  echo "[edge] RETINUE_DOMAIN is not set (e.g. 203-0-113-7.nip.io); refusing to start." >&2
  exit 1
fi
# The domain (and the public host) is substituted into the templates with sed
# and becomes Host() rules and certificate names: accept a plain DNS name only.
# Each label 1-63 letters, digits or hyphens, not starting or ending with a
# hyphen; at least two labels; 253 characters at most.
check_host() {
  # $1: the variable's name, $2: its value
  refuse() {
    echo "[edge] $1 '$2' is not a plain host name ($3); refusing to start." >&2
    exit 1
  }
  case "$2" in
    *[!a-zA-Z0-9.-]*) refuse "$1" "$2" "invalid character" ;;
    .*|*.) refuse "$1" "$2" "leading or trailing dot" ;;
  esac
  [ "${#2}" -le 253 ] || refuse "$1" "$2" "longer than 253 characters"
  labels=0
  old_ifs=$IFS
  IFS=.
  set -f
  for label in $2; do
    labels=$((labels + 1))
    [ -n "$label" ] || refuse "$1" "$2" "empty label"
    [ "${#label}" -le 63 ] || refuse "$1" "$2" "label longer than 63 characters"
    case "$label" in
      -*|*-) refuse "$1" "$2" "label starts or ends with a hyphen" ;;
    esac
  done
  set +f
  IFS=$old_ifs
  [ "$labels" -ge 2 ] || refuse "$1" "$2" "a single label"
}
check_host RETINUE_DOMAIN "$domain"

# The chamber public folders' host (the `public` profile).
public_host="${RETINUE_PUBLIC_HOST:-public.$domain}"
check_host RETINUE_PUBLIC_HOST "$public_host"

tls_options=default
mkdir -p "$OUT"
rm -f "$OUT"/*.yml "$OUT"/*.crt
if [ -f "$TLS_SOURCE/retinue-client-ca.crt" ]; then
  cp "$TLS_SOURCE/retinue-client-ca.crt" "$OUT/retinue-client-ca.crt"
  cp "$TLS_SOURCE/retinue-mtls.yml" "$OUT/retinue-mtls.yml"
  tls_options=retinue-mtls
  echo "[edge] Client certificates enabled (retinue-mtls)."
else
  echo "[edge] No retinue-client-ca.crt: password sign-in only."
fi

render() {
  sed -e "s/@RETINUE_DOMAIN@/$domain/g" -e "s/@TLS_OPTIONS@/$tls_options/g" \
    -e "s/@PUBLIC_HOST@/$public_host/g" \
    "$TEMPLATES/$1" > "$OUT/$1"
  echo "[edge] Rendered $1."
}

has_profile() {
  case ",${RETINUE_PROFILES:-}," in
    *",$1,"*) return 0 ;;
  esac
  return 1
}

render routers.yml
if [ -n "${ARA_MCP_ENABLED:-}" ] && [ "${ARA_MCP_ENABLED}" != "0" ]; then
  render ara.yml
fi
if has_profile forge; then
  render forgejo.yml
fi
if has_profile sms; then
  render sms.yml
fi
if has_profile public; then
  render public.yml
fi

exec traefik "$@"
