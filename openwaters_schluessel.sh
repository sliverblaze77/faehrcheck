#!/bin/bash
#
# openwaters_schluessel.sh — kostenlosen persönlichen Open-Waters-Token holen
# ---------------------------------------------------------------------------
# Kein Konto nötig: Identität ist ein eigenes Ed25519-Schlüsselpaar.
# Ablauf laut https://openwaters.io/api/ais/ (POST /v1/keys):
#   Nachricht = 6 Zeilen ohne abschließenden Zeilenumbruch:
#     aiscast-key / <pubkey b64url> / <ts> / <bind_ip 0|1> / <name> / <vessel_name>
#   Signatur Ed25519, base64url ohne Padding.
# Ergebnis: $ZIEL/env mit AIS_API_KEY=ak1...  (chmod 600), Schlüssel in $ZIEL.
# Nutzung nur nicht-kommerziell (persönliche Stufe).
#
# Aufruf (als hadag auf dem Server):  ./openwaters_schluessel.sh

set -euo pipefail
ZIEL="${OPENWATERS_DIR:-/opt/hadag/.openwaters}"
UA="faehrcheck/1.0 (+https://faehrcheck.de)"
NAME="faehrcheck"
umask 077
mkdir -p "$ZIEL"

if [ ! -f "$ZIEL/ed25519.pem" ]; then
    openssl genpkey -algorithm ed25519 -out "$ZIEL/ed25519.pem"
fi

b64url() { base64 | tr -d '\n=' | tr '+/' '-_'; }

PUB=$(openssl pkey -in "$ZIEL/ed25519.pem" -pubout -outform DER | tail -c 32 | b64url)
TS=$(date +%s)
printf 'aiscast-key\n%s\n%s\n0\n%s\n' "$PUB" "$TS" "$NAME" > "$ZIEL/nachricht"
openssl pkeyutl -sign -rawin -inkey "$ZIEL/ed25519.pem" -in "$ZIEL/nachricht" -out "$ZIEL/sig.bin"
SIG=$(b64url < "$ZIEL/sig.bin")

ANTWORT=$(curl -sS --fail-with-body -X POST https://ais.openwaters.io/v1/keys \
    -H "Content-Type: application/json" -H "User-Agent: $UA" \
    --data "{\"pubkey\":\"$PUB\",\"ts\":$TS,\"sig\":\"$SIG\",\"name\":\"$NAME\",\"bind_ip\":false}")
TOKEN=$(printf '%s' "$ANTWORT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
case "$TOKEN" in ak1.*) ;; *) echo "Unerwartete Antwort: $ANTWORT" >&2; exit 1;; esac

printf 'AIS_API_KEY=%s\n' "$TOKEN" > "$ZIEL/env"
rm -f "$ZIEL/nachricht" "$ZIEL/sig.bin"
echo "Token gespeichert in $ZIEL/env (Token beginnt mit ${TOKEN:0:8}…)"
