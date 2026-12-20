#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/jp-pipeline-handoff.sh"
root="$(mktemp -d)"
trap 'rm -rf "$root"' EXIT
git init --bare -q --initial-branch=main "$root/remote.git"
git -C "$root/remote.git" config uploadpack.allowFilter true
git init -q --initial-branch=main "$root/assets"
git -C "$root/assets" config user.name test
git -C "$root/assets" config user.email test@example.invalid
git -C "$root/assets" remote add origin "$root/remote.git"
export UPDATE_ID=old EXPECTED_VERSION=16.1.1 TEST_REBUILD=true
printf '%s\n' '{"status":"verified","sourceRegion":"jp","versionName":"16.1.1","buildId":"jp-1601010-0123456789abcdef-0123456789abcdef"}' > "$root/assets/current.json"
git -C "$root/assets" add current.json
git -C "$root/assets" commit -qm baseline
before="$(git -C "$root/assets" rev-parse HEAD)"
git -C "$root/assets" push -q origin HEAD:refs/heads/main
pipeline_write "$root/assets" candidate "$before" "$root/assets/current.json"
git -C "$root/assets" fetch -q --no-tags --depth=1 --filter=blob:none origin '+refs/heads/jp-pipeline-candidate:refs/kbc-pipeline/base/candidate'
export PIPELINE_USE_PREFETCHED_CANDIDATE=true UPDATE_ID=new
echo new > "$root/assets/stamp"
git -C "$root/assets" add stamp
git -C "$root/assets" commit -qm update
revision="$(git -C "$root/assets" rev-parse HEAD)"
receipt="$(pipeline_prepare "$root/assets" candidate "$revision" "$root/assets/current.json")"
# Preparing the receipt alone must not publish anything.
[[ "$(git -C "$root/remote.git" rev-parse main)" == "$before" ]]
git -C "$root/assets" show "$receipt:ready.json" > "$root/receipt.json"
pipeline_match candidate "$root/receipt.json" "$revision"
git -C "$root/assets" push -q --atomic origin "$revision:refs/heads/main" "$receipt:refs/heads/jp-pipeline-candidate"
[[ "$(git -C "$root/remote.git" rev-parse main)" == "$revision" ]]
[[ "$(git -C "$root/remote.git" rev-parse jp-pipeline-candidate)" == "$receipt" ]]
# A stale prefetched parent is not allowed to partially update main.
export UPDATE_ID=stale
echo stale > "$root/assets/stamp"
git -C "$root/assets" commit -qam stale
stale_revision="$(git -C "$root/assets" rev-parse HEAD)"
stale_receipt="$(pipeline_prepare "$root/assets" candidate "$stale_revision" "$root/assets/current.json")"
if git -C "$root/assets" push -q --atomic origin "$stale_revision:refs/heads/main" "$stale_receipt:refs/heads/jp-pipeline-candidate"; then
  echo 'Unexpected stale atomic push success' >&2; exit 1
fi
[[ "$(git -C "$root/remote.git" rev-parse main)" == "$revision" ]]
[[ "$(git -C "$root/remote.git" rev-parse jp-pipeline-candidate)" == "$receipt" ]]
echo 'Atomic candidate + main publication and stale receipt rejection passed'
