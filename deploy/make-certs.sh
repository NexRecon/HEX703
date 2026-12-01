#!/usr/bin/env bash
# A private certificate authority and a server certificate for the HTTPS proxy (#20). Run on the
# owner's PC, not on the server: whoever holds ca.key can make certificates the company's browsers
# trust. The authority may only sign for the server name given when it is made (and names below it),
# for no IP address, and only for servers. docs/setup.md, HTTPS.
# usage: deploy/make-certs.sh <folder> <server name>
# The first run makes ca.key (asks for a passphrase) and ca.crt; each run makes tls.key and tls.crt
# (825 days): run it again before they end.
set -euo pipefail
umask 077
dir=${1:-} name=${2:-}
[ -n "$dir" ] && [ $# -eq 2 ] || { echo "usage: $0 <folder> <server name>" >&2; exit 2; }
label='[a-z0-9]([a-z0-9-]*[a-z0-9])?'
[[ $name =~ ^$label(\.$label)+$ && ! $name =~ ^[0-9.]+$ && ${#name} -le 64 ]] ||
  { echo "'$name' is not a lower-case host name with a dot, of at most 64 characters" >&2; exit 2; }
mkdir -p "$dir"
cd "$dir"
work=$(mktemp -d ./work.XXXXXX) # nothing in the folder changes until all of it is right
trap 'find "$work" -delete' EXIT
pass=() # the test's passphrase; else openssl asks
[ -z "${HEX_CA_PASS:-}" ] || pass=(-passin env:HEX_CA_PASS)
if [ -e ca.key ] || [ -e ca.crt ]; then
  [ -e ca.key ] && [ -e ca.crt ] || { echo "$dir holds only one of ca.key and ca.crt: bring back the other one; a new authority would have to be trusted on every PC again" >&2; exit 1; }
  cp ca.key ca.crt "$work/"
else
  openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -aes256 ${HEX_CA_PASS:+-pass env:HEX_CA_PASS} -out "$work/ca.key"
  openssl req -x509 -new -key "$work/ca.key" "${pass[@]}" -sha256 -days 3650 -subj "/CN=HEX703 private CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "extendedKeyUsage=serverAuth" \
    -addext "nameConstraints=critical,permitted;DNS:$name,excluded;IP:0.0.0.0/0.0.0.0,excluded;IP:0:0:0:0:0:0:0:0/0:0:0:0:0:0:0:0" \
    -out "$work/ca.crt"
fi
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$work/tls.key" -subj "/CN=$name" -out "$work/tls.csr" 2>/dev/null
printf 'subjectAltName=%s\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n' "DNS:$name" >"$work/ext"
openssl x509 -req -in "$work/tls.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" "${pass[@]}" -days 825 -sha256 \
  -extfile "$work/ext" -out "$work/tls.crt"
# what a browser will say; a name the authority was not made for is refused here
openssl verify -x509_strict -purpose sslserver -CAfile "$work/ca.crt" -verify_hostname "$name" "$work/tls.crt" >/dev/null 2>&1 || {
  echo "this authority was not made for '$name': use another folder for a new one" >&2
  exit 1
}
mv "$work/ca.key" "$work/ca.crt" "$work/tls.key" "$work/tls.crt" .
echo "$dir: tls.crt and tls.key go to the server (deploy/secrets/tls_cert, tls_key), ca.crt to every PC; then delete tls.key here. ca.key stays off the server"
