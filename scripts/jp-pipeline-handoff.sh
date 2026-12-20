#!/usr/bin/env bash
# Public, run-correlated handoff. Only the three dedicated refs receive receipt commits.
set -euo pipefail
readonly HANDOFF_REMOTE=https://github.com/sinsuirakv0/KBC-rakv0-assets.git
readonly HANDOFF_RAW=https://raw.githubusercontent.com/sinsuirakv0/KBC-rakv0-assets

pipeline_identity() {
  [[ "${UPDATE_ID:-}" =~ ^[A-Za-z0-9_-]{1,120}$ && "${EXPECTED_VERSION:-}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
}
pipeline_stage() {
  case "$1" in candidate|zip-verified|zip-published) ;; *) return 1;; esac
}
pipeline_ref() {
  pipeline_stage "$1"
  printf 'refs/heads/jp-pipeline-%s\n' "$1"
}
pipeline_prepare() {
  local repo="$1" stage="$2" revision="$3" current="$4" ref old line blob tree commit build
  local -a parents=(-p "$revision")
  pipeline_identity
  ref="$(pipeline_ref "$stage")"
  [[ "$revision" =~ ^[a-f0-9]{40}$ ]]
  [[ "$(jq -er 'select(.status=="verified" and .sourceRegion=="jp") | .versionName' "$current")" == "$EXPECTED_VERSION" ]]
  build="$(jq -er '.buildId | select(test("^jp-[0-9]+-[a-f0-9]{16}-[a-f0-9]{16}$"))' "$current")"
  # A first-time or failed prefetch uses the original remote lookup.
  # A stale prefetch cannot overwrite a concurrent receipt: pushes are non-force.
  if [[ "$stage" == candidate && "${PIPELINE_USE_PREFETCHED_CANDIDATE:-false}" == true ]] &&
     old="$(git -C "$repo" rev-parse --verify refs/kbc-pipeline/base/candidate 2>/dev/null)"; then
    [[ "$old" =~ ^[a-f0-9]{40}$ ]]
    parents=(-p "$old" -p "$revision")
  elif line="$(timeout 20 git -C "$repo" ls-remote --exit-code --refs origin "$ref")"; then
    old="${line%%$'\t'*}"
    [[ "$old" =~ ^[a-f0-9]{40}$ ]]
    git -C "$repo" fetch --no-tags --depth=1 --filter=blob:none origin "$old" >&2
    parents=(-p "$old" -p "$revision")
  elif [[ "$?" == 2 ]]; then
    old=''
  else
    return 1
  fi
  blob="$(jq -cn --arg stage "$stage" --arg id "$UPDATE_ID" --arg ver "$EXPECTED_VERSION" \
    --arg build "$build" --arg rev "$revision" --arg mode "${TEST_REBUILD:-false}" \
    '{schemaVersion:1,stage:$stage,updateId:$id,versionName:$ver,buildId:$build,revision:$rev,testRebuild:($mode=="true")}' \
    | git -C "$repo" hash-object -w --stdin)"
  tree="$(printf '100644 blob %s\tready.json\n' "$blob" | git -C "$repo" mktree)"
  commit="$(git -C "$repo" -c user.name=github-actions -c user.email=github-actions@users.noreply.github.com \
    commit-tree "$tree" "${parents[@]}" -m "JP pipeline $stage $UPDATE_ID")"
  printf '%s\n' "$commit"
}
pipeline_write() {
  local repo="$1" stage="$2" revision="$3" current="$4" commit ref
  commit="$(pipeline_prepare "$repo" "$stage" "$revision" "$current")"
  ref="$(pipeline_ref "$stage")"
  git -C "$repo" push origin "$commit:$ref"
}
pipeline_match() {
  local stage="$1" file="$2" revision="${3:-}" build="${4:-}"
  jq -e --arg stage "$stage" --arg id "$UPDATE_ID" --arg ver "$EXPECTED_VERSION" \
    --arg mode "${TEST_REBUILD:-false}" --arg rev "$revision" --arg build "$build" '
    .schemaVersion==1 and .stage==$stage and .updateId==$id and .versionName==$ver
    and .testRebuild==($mode=="true")
    and (.revision|test("^[a-f0-9]{40}$"))
    and (.buildId|test("^jp-[0-9]+-[a-f0-9]{16}-[a-f0-9]{16}$"))
    and ($rev=="" or .revision==$rev) and ($build=="" or .buildId==$build)
  ' "$file" >/dev/null
}
pipeline_wait() {
  local stage="$1" output="$2" revision="${3:-}" build="${4:-}" ref line sha previous='' deadline
  pipeline_identity
  ref="$(pipeline_ref "$stage")"
  deadline=$((SECONDS+3600))
  while (( SECONDS < deadline )); do
    if line="$(timeout 15 git ls-remote --exit-code --refs "$HANDOFF_REMOTE" "$ref" 2>/dev/null)"; then
      sha="${line%%$'\t'*}"
      if [[ "$sha" =~ ^[a-f0-9]{40}$ && "$sha" != "$previous" ]] &&
         curl --fail --silent --show-error --max-time 15 "$HANDOFF_RAW/$sha/ready.json" -o "$output.tmp"; then
        if pipeline_match "$stage" "$output.tmp" "$revision" "$build"; then
          mv "$output.tmp" "$output"
          return 0
        fi
        previous="$sha"
      fi
    fi
    sleep 8
  done
  echo "Timed out waiting for $stage ($UPDATE_ID / $EXPECTED_VERSION)" >&2
  return 1
}
pipeline_wait_main() {
  local revision="$1" line deadline=$((SECONDS+1200))
  while (( SECONDS < deadline )); do
    if line="$(timeout 15 git ls-remote --exit-code --refs "$HANDOFF_REMOTE" refs/heads/main 2>/dev/null)" &&
      [[ "${line%%$'\t'*}" == "$revision" ]]; then
      return 0
    fi
    sleep 5
  done
  echo 'Verified candidate was not promoted to main' >&2
  return 1
}

