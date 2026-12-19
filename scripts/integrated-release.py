"""Select one release per JP version and verify its immutable ZIP inventory."""
import argparse
import hashlib
import json
import re
from pathlib import Path


TAG = re.compile(r"integrated-jp-(\d+)-(\d+)-(\d+)")
SHA = re.compile(r"[a-f0-9]{64}")
REVISION = re.compile(r"[a-f0-9]{40}")
FULL = {"Data", "res", "Image", "ImageData", "Unit", "Map", "Number", "assets", "music", "Download"}


def require(condition, description):
    if not condition:
        raise ValueError(description)


def read(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def select_release(current, releases, revision):
    code = current["versionCode"]
    require(type(code) is int and code > 0 and REVISION.fullmatch(revision), "Invalid publication identity")
    matches = []
    for release in releases:
        tag = TAG.fullmatch(release["tag_name"])
        if tag and int(tag[1]) == code:
            require(not release["prerelease"], "Unexpected JP prerelease")
            matches.append(release)
    published = [release for release in matches if not release["draft"]]
    if published:
        # Legacy duplicates remain reachable by their pinned URLs. Reuse the newest
        # published release; never add another tag for this version.
        selected = max(published, key=lambda r: (r["published_at"] or "", tuple(map(int, TAG.fullmatch(r["tag_name"]).groups()[1:]))))
        mode = "published"
    elif matches:
        require(len(matches) == 1, "Multiple drafts for the same JP version; manual review required")
        selected, mode = matches[0], "draft"
    else:
        # Retain the existing numeric tag grammar for older app/Web consumers.
        # Fixed suffix gives a stable identity even after a failed run or rerun.
        return {"mode": "new", "tag": f"integrated-jp-{code}-1-1", "revision": revision}
    require(REVISION.fullmatch(selected["target_commitish"]), "Release target is not a pinned commit")
    return {"mode": mode, "tag": selected["tag_name"], "revision": selected["target_commitish"], "id": selected["id"]}


def verify_release(current, manifest_path, release, repository, output=None):
    manifest = read(manifest_path)
    tag = release["tag_name"]
    require(not release["draft"] and not release["prerelease"], "ZIP release is not published")
    require(manifest["schemaVersion"] == 1 and manifest["repository"] == repository and manifest["tag"] == tag,
            "Manifest release identity mismatch")
    require(REVISION.fullmatch(manifest["revision"]) and manifest["revision"] == release["target_commitish"],
            "Manifest commit mismatch")
    for key in ("sourceRegion", "versionName", "versionCode", "datasetId", "buildId"):
        require(manifest["header"][key] == current[key], f"Same-version publication differs: {key}")
    require(set(manifest["archives"]) == FULL, "Full ZIP groups are incomplete")
    entries = {}
    url = f"https://github.com/{repository}/releases/download/{tag}/"

    def register(descriptor, expected):
        require(descriptor["file"] == expected and descriptor["url"] == url + expected and expected not in entries,
                f"Duplicate or incorrect archive descriptor: {expected}")
        require(type(descriptor["size"]) is int and descriptor["size"] > 0 and SHA.fullmatch(descriptor["sha256"]),
                f"Invalid archive identity: {expected}")
        entries[expected] = descriptor["size"], "sha256:" + descriptor["sha256"]

    def archives(mapping, prefix):
        for group, descriptor in mapping.items():
            require(group in FULL, f"Unknown archive group: {group}")
            register(descriptor, prefix + group + ".zip")

    def delta(document, groups, prefix):
        if document is None:
            return
        require(set(document["archives"]) == set(groups), "Delta ZIP groups are incomplete")
        require(document["base"]["header"]["buildId"] != current["buildId"], "Delta base must differ from current build")
        archives(document["archives"], prefix)

    archives(manifest["archives"], "")
    require("delta" in manifest, "Manifest is missing delta contract")
    delta(manifest["delta"], manifest["archives"], "delta-")
    if "historical" in manifest:
        historical = manifest["historical"]
        register(historical["index"], "historical-index.json")
        archives(historical["archives"], "historical-")
        delta(historical["delta"], historical["archives"], "delta-historical-")
    path = Path(manifest_path)
    entries["manifest.json"] = path.stat().st_size, "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    assets = {a["name"]: a for a in release["assets"]}
    require(len(assets) == len(release["assets"]), "Duplicate release asset names")
    require(set(assets) == set(entries), "Unexpected or missing release assets")
    for name, identity in entries.items():
        asset = assets.get(name, {})
        require(asset.get("state") == "uploaded" and (asset.get("size"), asset.get("digest")) == identity,
                f"Published asset does not match manifest: {name}")
    if output is not None:
        output = Path(output)
        require({p.name for p in output.iterdir()} == set(entries), "Rebuilt archive inventory differs")
        for name, identity in entries.items():
            p = output / name
            with p.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            require((p.stat().st_size, "sha256:" + digest) == identity,
                    f"Rebuilt asset differs; immutable release not changed: {name}")
    return manifest


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("current")
    plan.add_argument("releases")
    plan.add_argument("revision")
    verify = sub.add_parser("verify")
    verify.add_argument("current")
    verify.add_argument("manifest")
    verify.add_argument("release")
    verify.add_argument("repository")
    verify.add_argument("--output")
    args = parser.parse_args()
    if args.command == "plan":
        print(json.dumps(select_release(read(args.current), read(args.releases), args.revision)))
    else:
        verify_release(read(args.current), args.manifest, read(args.release), args.repository, args.output)


if __name__ == "__main__":
    main()
