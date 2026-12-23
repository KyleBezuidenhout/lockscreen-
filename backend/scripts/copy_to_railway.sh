#!/bin/bash
# Copy the local database and uploaded images to Railway, REPLACING what is there. Railway must be running this code.
#   scripts/copy_to_railway.sh <new-copy-id> <folder linked with `railway link`>
set -euo pipefail
# Railway has held the live data since 24 Dec 2026. Running this would replace it with the old copy on this computer.
[ "${REPLACE_LIVE_DATA:-}" = yes ] || { echo "Refused: this REPLACES the live data. Set REPLACE_LIVE_DATA=yes only if you mean it."; exit 1; }
ID=$1; LINKED=$2; HERE=$(cd "$(dirname "$0")/.." && pwd); cd "$LINKED"
keep=(--service wallet --skip-deploys --json)
status() { railway service list --json | python3 -c "import json,sys;print([s['deploymentId']+' '+s['status'] for s in json.load(sys.stdin) if s['name']=='wallet'][0])"; }
cleanup() { for k in LOAD_COPY_SQL $(seq -f 'LOAD_COPY_FILES_%g' "${n:-0}") LOAD_COPY_ID; do railway variable delete "$k" --service wallet --json >/dev/null 2>&1 || true; done; echo "temporary variables removed"; }
trap cleanup EXIT
docker exec wallet-slice-pg pg_dump -U wallet --no-owner --no-privileges --inserts wallet | gzip -9 | base64 | tr -d '\n' | railway variable set LOAD_COPY_SQL --stdin "${keep[@]}" >/dev/null
n=0; packed=$(COPYFILE_DISABLE=1 tar -czf - -C "$HERE/storage/assets" . | base64 | tr -d '\n')
while [ -n "$packed" ]; do n=$((n+1)); printf %s "${packed:0:30000}" | railway variable set "LOAD_COPY_FILES_$n" --stdin "${keep[@]}" >/dev/null; packed=${packed:30000}; done
before=$(status)
railway variable set "LOAD_COPY_ID=$ID" "${keep[@]}" >/dev/null
railway service redeploy --service wallet --yes --json >/dev/null
for _ in $(seq 30); do sleep 4; now=$(status); [ "${now% *}" != "${before% *}" ] && [[ $now =~ (SUCCESS|FAILED|CRASHED)$ ]] && break; done
echo "deploy: $now"
railway service logs --service wallet --lines 40 | grep "wallet.load_copy" | tail -1
