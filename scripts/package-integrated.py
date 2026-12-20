import argparse
import hashlib
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import os
import json
import pathlib
import zipfile
import time


STORED_EXTENSIONS = {".ogg", ".caf", ".mp3", ".png", ".jpg", ".pack", ".list"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_files(root, entries):
    # Walk each directory once, refusing symlinks and special files before
    # reading ordinary files. No per-file resolve (which repeats ancestor I/O).
    actual = []
    pending = [(root, "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as children:
            for child in children:
                name = prefix + child.name
                if child.is_symlink():
                    raise ValueError(f"Unsafe integrated path: {name}")
                if child.is_dir(follow_symlinks=False):
                    pending.append((child.path, name + "/"))
                elif child.is_file(follow_symlinks=False):
                    actual.append(name)
                else:
                    raise ValueError(f"Unsafe integrated path: {name}")
    actual.sort()
    if actual != sorted(entries):
        raise ValueError("Integrated files differ from manifest")
    for name in actual:
        path = root / name
        entry = entries[name]
        if path.stat().st_size != entry["size"] or file_hash(path) != entry["sha256"]:
            raise ValueError(f"Corrupt integrated file: {name}")
    return actual


def group_files(names):
    groups = {}
    for name in names:
        groups.setdefault(name.split("/", 1)[0], []).append(name)
    return groups


def partition(document, historical):
    return {**document, "files": {
        name: entry for name, entry in document["files"].items()
        if (entry.get("sourceKind") == "historical") == historical
    }}


def package_group(task):
    root, output, group, group_names, uncompressed_size, release_url, prefix = task
    archive_path = output / f"{prefix}{group}.zip"
    with zipfile.ZipFile(archive_path, "w", allowZip64=True) as archive:
        for name in group_names:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            suffix = pathlib.PurePosixPath(name).suffix.lower()
            info.compress_type = zipfile.ZIP_STORED if suffix in STORED_EXTENSIONS else zipfile.ZIP_DEFLATED
            with (root / name).open("rb") as source, archive.open(info, "w", force_zip64=True) as target:
                while chunk := source.read(1024 * 1024):
                    target.write(chunk)
    with zipfile.ZipFile(archive_path) as archive:
        if archive.namelist() != group_names or archive.testzip() is not None:
            raise ValueError(f"ZIP validation failed: {archive_path.name}")
    size = archive_path.stat().st_size
    if size >= 1_900_000_000:
        raise ValueError(f"Release asset exceeds size limit: {archive_path.name}")
    return group, {
        "file": archive_path.name,
        "size": size,
        "sha256": file_hash(archive_path),
        "fileCount": len(group_names),
        "uncompressedSize": uncompressed_size,
        "url": f"{release_url}/{archive_path.name}",
    }


def package_folders(root, output, groups, entries, release_url, prefix=""):
    if not groups:
        return {}
    # Separate processes avoid contention on Python object allocation and the GIL.
    # map preserves group order, and each ZIP has exactly one writer.
    tasks = [(root, output, group, names, sum(entries[name]["size"] for name in names),
              release_url, prefix) for group, names in groups.items()]
    workers = min(4, os.cpu_count() or 1, len(tasks))
    mode = os.environ.get("KBC_ZIP_EXECUTOR", "process")
    if mode not in {"thread", "process"}:
        raise ValueError("Invalid KBC_ZIP_EXECUTOR")
    executor = ProcessPoolExecutor if mode == "process" else ThreadPoolExecutor
    with executor(max_workers=workers) as pool:
        return dict(pool.map(package_group, tasks))


def build_delta(root, output, integrated, groups, release_url, base_release, base_inventory, prefix="delta-"):
    if base_release["header"] != base_inventory["header"]:
        raise ValueError("Delta base does not match published release")
    if base_release["header"]["buildId"] == integrated["header"]["buildId"]:
        raise ValueError("Delta requires a different base build")

    previous = base_inventory["files"]
    current = integrated["files"]
    # 出典だけが変わったファイルは、配布するバイト列が同じなら除外する。
    added = current.keys() - previous.keys()
    changed = {
        name for name in current.keys() & previous.keys()
        if any(current[name][key] != previous[name][key] for key in ("size", "sha256"))
    }
    updates = added | changed
    delta_groups = {
        group: [name for name in names if name in updates]
        for group, names in groups.items()
    }
    return {
        "base": base_release,
        "archives": package_folders(root, output, delta_groups, current, release_url, prefix),
        "removedPaths": sorted(previous.keys() - current.keys()),
        "addedCount": len(added),
        "changedCount": len(changed),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    parser.add_argument("revision")
    parser.add_argument("repository")
    parser.add_argument("tag")
    parser.add_argument("--base", type=pathlib.Path, nargs=2, metavar=("RELEASE", "INVENTORY"))
    args = parser.parse_args()

    current = read_json(args.root / "metadata/jp/current.json")
    integrated = read_json(args.root / "metadata/jp/integrated.json")
    if any(integrated["header"][key] != current[key] for key in ("buildId", "datasetId", "versionCode")):
        raise ValueError("Integrated/current mismatch")

    root = (args.root / "jp/Integrated-data").resolve()
    entries = integrated["files"]
    started = time.monotonic()
    names = verify_files(root, entries)
    print(f"ZIP source verification: {time.monotonic()-started:.3f}s", flush=True)
    active = partition(integrated, False)
    historical = partition(integrated, True)
    groups = group_files(sorted(active["files"]))
    historical_groups = group_files(sorted(historical["files"]))
    for name, entry in historical["files"].items():
        source = entry.get("provenance", {})
        if not source.get("permission") or any(source.get(key) != entry[key] for key in ("size", "sha256")):
            raise ValueError(f"Missing historical provenance: {name}")
    args.output.mkdir(parents=True, exist_ok=True)
    release_url = f"https://github.com/{args.repository}/releases/download/{args.tag}"
    archives = package_folders(root, args.output, groups, entries, release_url)
    delta = history_delta = None
    if args.base:
        base_release, base_inventory = map(read_json, args.base)
        delta = build_delta(root, args.output, active, groups, release_url, base_release, partition(base_inventory, False))
        history_base = partition(base_inventory, True)
        if historical_groups or history_base["files"]:
            history_delta = build_delta(root, args.output, historical, historical_groups, release_url,
                                        base_release, history_base, "delta-historical-")
    manifest = {
        "schemaVersion": 1,
        "header": integrated["header"],
        "revision": args.revision,
        "repository": args.repository,
        "tag": args.tag,
        "archives": archives,
        "delta": delta,
    }
    if historical_groups or history_delta is not None:
        index = args.output / "historical-index.json"
        index.write_text(json.dumps(historical, ensure_ascii=True) + "\n", encoding="utf-8")
        manifest["historical"] = {
            "index": {"file": index.name, "size": index.stat().st_size, "sha256": file_hash(index),
                      "url": f"{release_url}/{index.name}"},
            "archives": package_folders(root, args.output, historical_groups, entries, release_url, "historical-"),
            "delta": history_delta,
        }
    (args.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "versionCode": current["versionCode"],
        "files": len(names),
        "archives": len(archives),
        "musicFiles": archives.get("music", {}).get("fileCount", 0),
        "historicalFiles": len(historical["files"]),
        "deltaArchives": len(delta["archives"]) if delta else 0,
        "added": delta["addedCount"] if delta else 0,
        "changed": delta["changedCount"] if delta else 0,
        "removed": len(delta["removedPaths"]) if delta else 0,
    }))


if __name__ == "__main__":
    main()

