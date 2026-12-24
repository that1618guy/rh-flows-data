#!/usr/bin/env bash
# The private store (that1618guy/rh-flows-store) for this public repo's output and caches. Everything the workflows
# make lives there; this repo keeps only the code, so its logs and files show no numbers.
#   store.sh open                  clone the store's main into $STORE and copy docs/ and the token list state in here
#   store.sh cache-restore         data/flows_cache from the store's cache branch (exit 1 if there is none)
#   store.sh seed NAME DEST        the starting archive NAME (e.g. cache_seed.tar.gz) from the seeds branch, to DEST
#   store.sh publish LOGNAME MSG   docs/, the token list state and $LOGS back to the store's main, and push
#   store.sh cache-save [keep]     data/flows_cache to the cache branch (one commit, replaced). With keep (tonight's
#                                  cache came from the store, so the branch holds a good night), the branch as it
#                                  stood is kept first as cache-prev: a night to go back to if tonight's is bad
#   store.sh site-get DIR          the site-data set into DIR, and stocks-cache.tar.gz into $RUNNER_TEMP (exit 1 if none)
#   store.sh site-put DIR [STOCKS] DIR (and the stock cache archive) to the site-data branch (one commit, replaced)
#   store.sh capital-through       print the date capital reached, from the store's docs/status.json
#   store.sh close                 remove the key
# Needs STORE_KEY (the deploy key "rh-flows-data Actions write"). Git prints nothing but errors.
set -euo pipefail
REMOTE=${STORE_REMOTE:-git@github.com:that1618guy/rh-flows-store.git}     # STORE_REMOTE: a local path, for tests
T=${RUNNER_TEMP:-/tmp}
STORE=${STORE:-$T/store}
LOGS=${LOGS:-$T/logs}
KEY=$T/.store_key

key() {
  [ -n "${STORE_REMOTE:-}" ] && return 0
  if [ ! -s "$KEY" ]; then
    [ -n "${STORE_KEY:-}" ] || { echo "::error title=Store::STORE_KEY is not set"; exit 2; }
    umask 077; printf '%s\n' "$STORE_KEY" > "$KEY"
    # GitHub's published host key (api.github.com/meta), pinned, so the key is never offered to anyone else
    echo "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" > "$T/.store_known_hosts"
  fi
  export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o UserKnownHostsFile=$T/.store_known_hosts -o StrictHostKeyChecking=yes"
}
bot() { git -C "$1" config user.name "github-actions[bot]"; git -C "$1" config user.email "41898282+github-actions[bot]@users.noreply.github.com"; }
branch() {  # clone one branch of the store, shallow, into $2; exit 1 if the branch does not exist
  rm -rf "$2"; git clone -q --depth 1 --branch "$1" "$REMOTE" "$2" 2>/dev/null
}
orphan_push() {  # replace branch $1 with one commit holding the contents of directory $2
  local d=$T/orphan-$1; rm -rf "$d"; mkdir -p "$d"; git -C "$d" init -q -b "$1"; bot "$d"
  cp -a "$2"/. "$d"/; git -C "$d" add -A; git -C "$d" commit -q -m "$1 $(date -u +%FT%TZ)"
  git -C "$d" push -q -f "$REMOTE" "$1:$1"; rm -rf "$d"
}

[ "${1:-}" = close ] && { rm -f "$KEY" "$T/.store_known_hosts"; exit 0; }
key
case "${1:-}" in
  open)
    branch main "$STORE"; bot "$STORE"
    mkdir -p docs data "$LOGS"; cp -a "$STORE/docs/." docs/
    cp "$STORE/state/flows_universe.json" "$STORE/state/universe_state.json" data/ ;;
  cache-restore)
    branch cache "$T/cache" || exit 1
    ls "$T"/cache/flows_cache.tar.gz.part-* >/dev/null 2>&1 || exit 1
    mkdir -p data/flows_cache; cat "$T"/cache/flows_cache.tar.gz.part-* | tar -xzf - -C data/flows_cache; rm -rf "$T/cache" ;;
  seed)
    branch seeds "$T/seeds" || exit 1
    if ls "$T/seeds/$2".part-* >/dev/null 2>&1; then cat "$T/seeds/$2".part-* > "$3"; else cp "$T/seeds/$2" "$3"; fi ;;
  publish)
    [ -d "$STORE/.git" ] || { echo "::error title=Store::open was not run"; exit 2; }
    mkdir -p "$STORE/docs" "$STORE/state" "$STORE/logs/$2" "$LOGS"
    rsync -a --delete --exclude .nojekyll docs/ "$STORE/docs/"
    cp data/flows_universe.json data/universe_state.json "$STORE/state/" 2>/dev/null || true
    rsync -a --delete "$LOGS/" "$STORE/logs/$2/"
    old=$(ls -1d "$STORE"/logs/*/ 2>/dev/null | sort | awk -v n="$(ls -1d "$STORE"/logs/*/ 2>/dev/null | wc -l)" 'NR <= n - 60' || true)
    [ -n "$old" ] && echo "$old" | while read -r d; do rm -rf "$d"; done      # keep the last 60 runs' logs
    git -C "$STORE" add -A
    git -C "$STORE" diff --cached --quiet && exit 0
    git -C "$STORE" commit -q -m "$3"
    for i in 1 2 3; do git -C "$STORE" pull -q --rebase origin main && git -C "$STORE" push -q origin HEAD:main && exit 0; sleep 5; done
    echo "::error title=Store::could not push to the store"; exit 1 ;;
  cache-save)
    if [ "${2:-}" = keep ]; then             # cache -> cache-prev on the store itself, before cache is replaced
      d=$T/cache-prev; rm -rf "$d"
      if branch cache "$d" && git -C "$d" push -q -f "$REMOTE" HEAD:refs/heads/cache-prev; then echo "cache: last night's kept as cache-prev"
      else echo "::warning title=Cache::couldn't keep last night's cache as cache-prev"; fi
      rm -rf "$d"
    fi
    local_dir=$T/cache-out; rm -rf "$local_dir"; mkdir -p "$local_dir"
    tar -czf - -C data/flows_cache . | split -b 45m - "$local_dir/flows_cache.tar.gz.part-"
    orphan_push cache "$local_dir"; rm -rf "$local_dir" ;;
  site-get)
    branch site-data "$T/sd" || exit 1
    mkdir -p "$2"; cp -a "$T/sd/site-data/." "$2"/
    [ -f "$T/sd/stocks-cache.tar.gz" ] && cp "$T/sd/stocks-cache.tar.gz" "$T/stocks-cache.tar.gz"
    rm -rf "$T/sd" ;;
  site-put)
    d=$T/sd-out; rm -rf "$d"; mkdir -p "$d/site-data"; cp -a "$2"/. "$d/site-data"/
    [ -d "$LOGS" ] && { mkdir -p "$d/logs"; cp -a "$LOGS"/. "$d/logs"/; }
    if [ -n "${3:-}" ]; then cp "$3" "$d/stocks-cache.tar.gz"
    elif branch site-data "$T/sd-old" && [ -f "$T/sd-old/stocks-cache.tar.gz" ]; then cp "$T/sd-old/stocks-cache.tar.gz" "$d/"; fi
    rm -rf "$T/sd-old"; orphan_push site-data "$d"; rm -rf "$d" ;;
  capital-through)
    branch main "$T/cap" >/dev/null 2>&1 || exit 0
    python3 -c "import json;print((json.load(open('$T/cap/docs/status.json')).get('capital') or {}).get('through') or '')" 2>/dev/null || true
    rm -rf "$T/cap" ;;
  *) echo "usage: store.sh open|cache-restore|seed|publish|cache-save|site-get|site-put|capital-through|close"; exit 2 ;;
esac
