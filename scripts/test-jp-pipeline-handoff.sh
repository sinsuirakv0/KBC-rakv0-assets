#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/jp-pipeline-handoff.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export UPDATE_ID=test-first EXPECTED_VERSION=16.1.1 TEST_REBUILD=true
export TEST_REMOTE="$tmp/remote.git"
export REAL_GIT="$(command -v git)"
git init -q --bare --initial-branch=main "$TEST_REMOTE"
git init -q --initial-branch=main "$tmp/work"
cd "$tmp/work"
git config user.email test@example.invalid
git config user.name test
git remote add origin "$TEST_REMOTE"
mkdir -p metadata/jp
cat > metadata/jp/current.json <<'JSON'
{"status":"verified","sourceRegion":"jp","versionName":"16.1.1","buildId":"jp-1601010-aaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb"}
JSON
git add .
git commit -qm initial
git push -q origin main
base="$(git rev-parse HEAD)"
echo 'candidate' > new-data
git add .
git commit -qm candidate
revision="$(git rev-parse HEAD)"
current=metadata/jp/current.json
build="$(jq -er .buildId "$current")"
pipeline_write . candidate "$revision" "$current"
git --git-dir="$TEST_REMOTE" show refs/heads/jp-pipeline-candidate:ready.json > "$tmp/receipt.json"
pipeline_match candidate "$tmp/receipt.json" "$revision" "$build"
[[ "$(git --git-dir="$TEST_REMOTE" rev-parse refs/heads/main)" == "$base" ]]
git --git-dir="$TEST_REMOTE" cat-file -e "$revision^{commit}"
! pipeline_match zip-verified "$tmp/receipt.json" "$revision" "$build"
! pipeline_match candidate "$tmp/receipt.json" "$base" "$build"
! pipeline_match candidate "$tmp/receipt.json" "$revision" "wrong"
UPDATE_ID=test-next
! pipeline_match candidate "$tmp/receipt.json" "$revision" "$build"
TEST_REBUILD=false
! pipeline_match candidate "$tmp/receipt.json" "$revision" "$build"

# Change the receipt, but do not add a release/tag or change main.
pipeline_write . candidate "$revision" "$current"
mkdir "$tmp/bin"
cat > "$tmp/bin/git" <<'EOF'
#!/usr/bin/env bash
args=()
for arg in "$@"; do
  if [[ "$arg" == https://github.com/sinsuirakv0/KBC-rakv0-assets.git ]]; then
    args+=("$TEST_REMOTE")
  else
    args+=("$arg")
  fi
done
exec "$REAL_GIT" "${args[@]}"
EOF
cat > "$tmp/bin/curl" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
while [[ "$#" -gt 0 ]]; do
  case "$1" in
    https://raw.githubusercontent.com/*) url="$1"; shift ;;
    -o) dest="$2"; shift 2 ;;
    *) shift ;;
  esac
done
sha="${url%/ready.json}"
sha="${sha##*/}"
"$REAL_GIT" --git-dir="$TEST_REMOTE" show "$sha:ready.json" > "$dest"
EOF
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH"
pipeline_wait candidate "$tmp/arrived.json" "$revision" "$build"
pipeline_match candidate "$tmp/arrived.json" "$revision" "$build"
pipeline_write . zip-verified "$revision" "$current"
pipeline_wait zip-verified "$tmp/verified.json" "$revision" "$build"
[[ "$(git --git-dir="$TEST_REMOTE" rev-parse refs/heads/main)" == "$base" ]]
git push -q origin main
pipeline_wait_main "$revision"
pipeline_write . zip-published "$revision" "$current"
pipeline_wait zip-published "$tmp/published.json" "$revision" "$build"
[[ -z "$(git --git-dir="$TEST_REMOTE" tag)" ]]
echo 'Candidate, exact run identity, ZIP preflight, main promotion and ZIP publication handoffs passed.'
