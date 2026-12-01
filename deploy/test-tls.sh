#!/usr/bin/env bash
# The HTTPS proxy (#20): off by default, its certificates, and the proxy itself between throwaway
# stand-ins for OpenCTI and the settings page. Needs docker, openssl and curl; run by CI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fail() { echo "FAIL: $*" >&2; exit 1; }
t=$(mktemp -d)
project="hextlstest$$"
cp -r "$here" "$t/deploy"
cp "$here/.env.example" "$t/deploy/.env"
mkdir -p "$t/deploy/secrets"
for f in $(grep -oE 'secrets/[a-z0-9_.-]+' "$here/docker-compose.yml" | sort -u); do : >>"$t/deploy/$f"; done
dc() { docker compose --progress quiet -f "$t/deploy/docker-compose.yml" "$@"; }
tc() { docker compose --progress quiet -p "$project" -f "$t/proxy.yml" "$@"; }
cleanup() { [ ! -f "$t/proxy.yml" ] || tc down -v >/dev/null 2>&1 || true; find "$t" -delete; }
trap cleanup EXIT

# certificates
export HEX_CA_PASS=a-throwaway-passphrase
certs="$t/certs"
make() { "$here/make-certs.sh" "$@" >/dev/null 2>&1; }
make "$certs" hex703.example.org || fail "no certificates"
grep -q ENCRYPTED "$certs/ca.key" || fail "the authority's key is not encrypted"
[ "$(stat -c %a "$certs/ca.key" "$certs/tls.key" | xargs)" = "600 600" ] || fail "a key others may read"
[ "$(cd "$certs" && echo *)" = "ca.crt ca.key tls.crt tls.key" ] || fail "left behind: $(ls "$certs")"
openssl x509 -in "$certs/ca.crt" -noout -text | grep -q 'Name Constraints: critical' || fail "the authority may sign for every name"
sums() { (cd "$certs" && sha256sum ca.crt ca.key tls.crt tls.key); }
first=$(sums)
for other in mail.example.org example.org hex703.example.org.evil.test; do
  ! make "$certs" "$other" || fail "the authority signed for $other"
done
# what ca.key itself can be used for, without the script
trusted() { # trusted <subject alternative name> <how to verify...>
  openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$t/x.key" -subj /CN=x -out "$t/x.csr" 2>/dev/null
  printf 'subjectAltName=%s\nextendedKeyUsage=%s\n' "$1" "${eku:-serverAuth}" >"$t/x.ext"
  openssl x509 -req -in "$t/x.csr" -CA "$certs/ca.crt" -CAkey "$certs/ca.key" -passin env:HEX_CA_PASS -days 9 -extfile "$t/x.ext" -out "$t/x.crt" 2>/dev/null
  openssl verify -CAfile "$certs/ca.crt" -purpose "${purpose:-sslserver}" "${@:2}" "$t/x.crt" >/dev/null 2>&1
}
trusted DNS:hex703.example.org -verify_hostname hex703.example.org || fail "this test shows nothing: its own name is refused"
! trusted DNS:mail.example.org -verify_hostname mail.example.org || fail "the authority can sign for another name"
! trusted DNS:hex703.example.org,DNS:mail.example.org -verify_hostname mail.example.org || fail "the authority can sign for a second name"
! trusted IP:192.0.2.7 -verify_ip 192.0.2.7 || fail "the authority can sign for an address"
! trusted IP:2001:db8::1 -verify_ip 2001:db8::1 || fail "the authority can sign for an IPv6 address"
! eku=emailProtection purpose=smimesign trusted email:a@mail.example.org || fail "the authority can sign for mail"
[ "$(sums)" = "$first" ] || fail "a refused name changed the certificates"
make "$certs" hex703.example.org || fail "no renewal"
[ "$(sums | grep ' ca\.')" = "$(grep ' ca\.' <<<"$first")" ] && [ "$(sums)" != "$first" ] || fail "a renewal changed the authority, or nothing"
mv "$certs/ca.key" "$t/offline.key"
! make "$certs" hex703.example.org || fail "replaced the trusted authority because ca.key was away"
[ ! -e "$certs/ca.key" ] && mv "$t/offline.key" "$certs/ca.key"
for bad in 'a b' 'x;y' '*.example.org' 'A.example.org' '-x' '' localhost 192.0.2.7 a..b "$(printf 'a%.0s' {1..70}).example.org"; do
  ! make "$t/none" "$bad" || fail "accepted the name '$bad'"
done

# off by default; on, it publishes on 127.0.0.1 unless told otherwise, and reaches no data store
[[ " $(dc config --services | xargs) " != *" tls-proxy "* ]] || fail "the proxy is on by default"
model=$(dc --profile tls --profile settings config --format json)
service() { jq -e ".services[\"tls-proxy\"] | $1" <<<"$model" >/dev/null || fail "$2"; }
service '.ports | length == 2 and all(.host_ip == "127.0.0.1")' "published elsewhere than 127.0.0.1"
service '.networks | keys == ["default"]' "the proxy is on other networks"
service '.cap_drop == ["ALL"] and .read_only == true and .user != null' "the proxy has more rights than it needs"

hosts() { jq -r '.services.settings.environment.SETTINGS_HOSTS' <<<"$1"; }
[ "$(hosts "$model")" = 127.0.0.1,localhost ] || fail "the settings page answers to other names by default"
sed -i 's/^SETTINGS_HOSTS=.*/SETTINGS_HOSTS=127.0.0.1,localhost,hex703.example.org/' "$t/deploy/.env"
[ "$(hosts "$(dc --profile settings config --format json)")" = 127.0.0.1,localhost,hex703.example.org ] || fail "SETTINGS_HOSTS does not reach the settings page"

# the proxy itself: our Caddyfile and service, stand-ins behind it
cp "$certs/tls.crt" "$t/deploy/secrets/tls_cert"
cp "$certs/tls.key" "$t/deploy/secrets/tls_key"
for s in opencti settings; do mkdir "$t/$s" && echo "this is $s" >"$t/$s/index.html"; done
for s in opencti settings; do # says what reached it, and has an HSTS of its own as OpenCTI does
  mkdir "$t/$s/cgi-bin"
  printf '#!/bin/sh\nprintf "Content-Type: text/plain\\r\\nStrict-Transport-Security: max-age=31536000; includeSubDomains\\r\\n\\r\\n"\necho "proto=$HTTP_X_FORWARDED_PROTO host=$HTTP_HOST"\n' >"$t/$s/cgi-bin/h"
  chmod 755 "$t/$s" "$t/$s/cgi-bin" "$t/$s/cgi-bin/h"
done
chmod 755 "$t"
jq --arg t "$t" --arg uid "$(id -u)" 'def page($port; $dir): {image: "busybox:1.37.0", init: true,
      command: ["httpd", "-f", "-p", $port, "-h", "/w"], volumes: ["\($t)/\($dir):/w:ro"]};
  {services: {
    "tls-proxy": (.services["tls-proxy"] | del(.logging, .profiles, .networks, .depends_on)
      | .user = $uid | .environment.TLS_NAME = "hex703.example.org"
      | .ports = [{target: 8443, host_ip: "127.0.0.1"}, {target: 8444, host_ip: "127.0.0.1"}]),
    opencti: page("8080"; "opencti"), settings: page("8090"; "settings")},
  secrets: {tls_cert: {file: .secrets.tls_cert.file}, tls_key: {file: .secrets.tls_key.file}}}' <<<"$model" >"$t/proxy.yml"
tc up -d >/dev/null || fail "the proxy does not start"
ask() { # ask <container port> <curl args...>
  local p
  p=$(tc port tls-proxy "$1" | cut -d: -f2)
  shift
  curl -sS --max-time 10 --noproxy '*' --resolve "hex703.example.org:$p:127.0.0.1" "$@" "https://hex703.example.org:$p/${path:-}"
}
for _ in $(seq 1 30); do ask 8443 --cacert "$certs/ca.crt" >/dev/null 2>&1 && break; sleep 1; done
[ "$(ask 8443 --cacert "$certs/ca.crt")" = "this is opencti" ] || fail "OpenCTI not reached: $(tc logs tls-proxy | tail -5)"
[ "$(ask 8444 --cacert "$certs/ca.crt")" = "this is settings" ] || fail "the settings page not reached"
for port in 8443 8444; do
  path=cgi-bin/h
  got=$(ask "$port" --cacert "$certs/ca.crt" -D - -o /dev/null | tr -d '\r' | grep -i '^strict-transport-security:')
  [ "${got,,}" = "strict-transport-security: max-age=2592000" ] || fail "HSTS on $port: $got"
done
# the page marks its cookies Secure by this header: the proxy sets it, also against a client's own
path=cgi-bin/h
[[ "$(ask 8444 --cacert "$certs/ca.crt" -H 'X-Forwarded-Proto: http')" == "proto=https host=hex703.example.org:"* ]] || fail "the proxy does not say https: $(ask 8444 --cacert "$certs/ca.crt")"
path=""
! ask 8443 >/dev/null 2>&1 || fail "a PC without our authority trusts the certificate"
! ask 8443 --cacert "$certs/ca.crt" -H 'Host: localhost' | grep -q 'this is' || fail "serves another host name"
p=$(tc port tls-proxy 8443 | cut -d: -f2)
! curl -s --max-time 10 --noproxy '*' "http://127.0.0.1:$p/" | grep -q 'this is' || fail "answers without TLS"
echo "tls: ok"
