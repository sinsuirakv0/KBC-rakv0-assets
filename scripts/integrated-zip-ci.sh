resolve_integrated_zip_base() {
  local repository="$1" current="$2" base_release="$3" skip_published="$4"
  local current_build tags previous_tag previous first=true
  current_build="$(jq -er '.buildId' "$current")"
  printf 'null\n' > "$base_release"
  previous="${base_release%.json}-previous.json"
  tags="$(gh release list --repo "$repository" --exclude-drafts --exclude-pre-releases --limit 100 \
    --json tagName,isLatest,publishedAt \
    --jq '[.[] | select(.tagName | startswith("integrated-jp-"))] | sort_by(.isLatest, .publishedAt) | reverse | .[].tagName')"
  while IFS= read -r previous_tag && [[ -n "$previous_tag" ]]; do
    gh release download "$previous_tag" --repo "$repository" --pattern manifest.json --output "$previous" --clobber >/dev/null
    jq -e --arg tag "$previous_tag" '.tag == $tag and (.header.buildId | type == "string")' "$previous" >/dev/null
    if [[ "$(jq -r '.header.buildId' "$previous")" != "$current_build" ]]; then
      jq '{tag, revision, header}' "$previous" > "$base_release"
      break
    fi
    if jq -e 'has("delta")' "$previous" >/dev/null; then
      if [[ "$first" == true && "$skip_published" == true ]] &&
        jq -e '.delta == null or ((.delta.archives | keys) == (.archives | keys))' "$previous" >/dev/null; then
        echo ready=false
        return
      fi
      jq '.delta.base' "$previous" > "$base_release"
      break
    fi
    first=false
  done <<< "$tags"
  echo ready=true
}

package_integrated_zips() {
  local root="$1" output="$2" revision="$3" repository="$4" tag="$5" base_release="$6"
  local base_revision base_inventory
  local -a base_args=()
  if jq -e '. != null' "$base_release" >/dev/null; then
    base_revision="$(jq -er '.revision | select(test("^[0-9a-f]{40}$"))' "$base_release")"
    git -C "$root" fetch --no-tags --depth=1 --filter=blob:none origin "$base_revision"
    base_inventory="${base_release%.json}-inventory.json"
    git -C "$root" show "$base_revision:metadata/jp/integrated.json" > "$base_inventory"
    base_args=(--base "$base_release" "$base_inventory")
  fi
  python3 "$root/scripts/package-integrated.py" "$root" "$output" "$revision" "$repository" "$tag" "${base_args[@]}"
}
