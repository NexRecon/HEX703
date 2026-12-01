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
make "$certs" hex703.example.org 192.0.2.7 || fail "no certificates"
grep -q ENCRYPTED "$certs/ca.key" || fail "the authority's key is not encrypted"
[ "$(stat -c %a "$certs/ca.key" "$certs/tls.key" | xargs)" = "600 600" ] || fail "a key others may read"
[ "$(cd "$certs" && echo *)" = "ca.crt ca.key tls.crt tls.key" ] || fail "left behind: $(ls "$certs")"
openssl x509 -in "$certs/ca.crt" -noout -text | grep -q 'Name Constraints: critical' || fail "the authority may sign for every name"
sums() { (cd "$certs" && sha256sum ca.crt ca.key tls.crt tls.key); }
first=$(sums)
for other in mail.example.org 192.0.2.8 example.org; do
  ! make "$certs" "$other" || fail "the authority signed for $other"
  ! make "$certs" hex703.example.org "$other" || fail "the authority signed for $other beside its own name"
done
[ "$(sums)" = "$first" ] || fail "a refused name changed the certificates"
make "$certs" hex703.example.org 192.0.2.7 || fail "no renewal"
[ "$(sums | head -2)" = "$(head -2 <<<"$first")" ] && [ "$(sums)" != "$first" ] || fail "a renewal changed the authority, or nothing"
for bad in 'a b' 'x;y' '*.example.org' 'A.example.org' '-x' ''; do
  ! make "$t/none" "$bad" || fail "accepted the name '$bad'"
done

# off by default; on, it publishes on 127.0.0.1 unless told otherwise, and reaches no data store
[[ " $(dc config --services | xargs) " != *" tls-proxy "* ]] || fail "the proxy is on by default"
model=$(dc --profile tls config --format json)
service() { jq -e ".services[\"tls-proxy\"] | $1" <<<"$model" >/dev/null || fail "$2"; }
service '.ports | length == 2 and all(.host_ip == "127.0.0.1")' "published elsewhere than 127.0.0.1"
service '.networks | keys == ["default"]' "the proxy is on other networks"
service '.cap_drop == ["ALL"] and .read_only == true and .user != null' "the proxy has more rights than it needs"

# the proxy itself: our Caddyfile and service, stand-ins behind it
cp "$certs/tls.crt" "$t/deploy/secrets/tls_cert"
cp "$certs/tls.key" "$t/deploy/secrets/tls_key"
for s in opencti settings; do mkdir "$t/$s" && echo "this is $s" >"$t/$s/index.html"; done
chmod 755 "$t" "$t/opencti" "$t/settings"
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
  curl -sS --max-time 10 --noproxy '*' --resolve "hex703.example.org:$p:127.0.0.1" "$@" "https://hex703.example.org:$p/"
}
for _ in $(seq 1 30); do ask 8443 --cacert "$certs/ca.crt" >/dev/null 2>&1 && break; sleep 1; done
[ "$(ask 8443 --cacert "$certs/ca.crt")" = "this is opencti" ] || fail "OpenCTI not reached: $(tc logs tls-proxy | tail -5)"
[ "$(ask 8444 --cacert "$certs/ca.crt")" = "this is settings" ] || fail "the settings page not reached"
! ask 8443 >/dev/null 2>&1 || fail "a PC without our authority trusts the certificate"
! ask 8443 --cacert "$certs/ca.crt" --tls-max 1.1 >/dev/null 2>&1 || fail "TLS 1.1 is accepted"
p=$(tc port tls-proxy 8443 | cut -d: -f2)
! curl -s --max-time 10 --noproxy '*' "http://127.0.0.1:$p/" | grep -q 'this is' || fail "answers without TLS"
echo "tls: ok"
