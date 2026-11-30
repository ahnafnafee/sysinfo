"""Publish a SemVer release for a tested commit on main."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


INITIAL_VERSION = (0, 1, 0)
TARGET_RUNNERS = {
    ("linux", "x64"): "ubuntu-22.04",
    ("linux", "arm64"): "ubuntu-22.04-arm",
    ("macos", "x64"): "macos-15-intel",
    ("macos", "arm64"): "macos-15",
    ("windows", "x64"): "windows-2025",
    ("windows", "arm64"): "windows-11-arm",
}
STABLE_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
BREAKING_SUBJECT = re.compile(r"^[\w-]+(?:\([^\n)]+\))?!:")
BREAKING_FOOTER = re.compile(r"^BREAKING[ -]CHANGE:", re.MULTILINE)
FEATURE_SUBJECT = re.compile(r"^feat(?:\([^\n)]+\))?:")


def archive_name(tag, os_name, arch):
    extension = "zip" if os_name == "windows" else "tar.gz"
    return f"sysinfo-{tag}-{os_name}-{arch}.{extension}"


def git(*args):
    return subprocess.check_output(["git", *args], text=True, encoding="utf-8").strip()


def is_ancestor(older, newer):
    result = subprocess.run(["git", "merge-base", "--is-ancestor", older, newer])
    if result.returncode not in (0, 1):
        result.check_returncode()
    return result.returncode == 0


def bump(version, commits):
    major, minor, patch = version
    if any(BREAKING_SUBJECT.match(message) or BREAKING_FOOTER.search(message) for message in commits):
        return major + 1, 0, 0
    if any(FEATURE_SUBJECT.match(message) for message in commits):
        return major, minor + 1, 0
    return major, minor, patch + 1


def stable_tags():
    tags = []
    for name in git("tag", "--list", "--merged", "origin/main", "v*").splitlines():
        match = STABLE_TAG.fullmatch(name)
        if match:
            tags.append((tuple(map(int, match.groups())), name, git("rev-parse", f"{name}^{{commit}}")))
    return sorted(tags, reverse=True)


def release_info(tag):
    result = subprocess.run(["gh", "release", "view", tag, "--json", "isDraft,assets"],
                            capture_output=True, text=True, encoding="utf-8")
    if result.returncode == 0:
        return json.loads(result.stdout)
    if "release not found" in result.stderr.lower():
        return None
    raise SystemExit(result.stderr.strip() or f"Could not check release {tag}")


def plan():
    subprocess.run(["git", "fetch", "--quiet", "origin", "--tags"], check=True)
    target = git("rev-parse", "HEAD")
    if not is_ancestor(target, "origin/main"):
        print("The tested revision is no longer on main.")
        return

    tags = stable_tags()
    previous = tags[0] if tags else None
    if previous and previous[2] == target:
        tag = previous[1]
        existing = release_info(tag)
        if existing is not None and not existing["isDraft"]:
            print(f"{tag} already published.")
            return
        # A retry can finish publishing a tag created by an earlier attempt.
        previous = next((entry for entry in tags[1:] if entry[2] != target and
                         is_ancestor(entry[2], target)), None)
    elif previous and is_ancestor(target, previous[2]):
        print(f"The tested revision is already included in {previous[1]}.")
        return
    else:
        if previous:
            messages = git("log", "--format=%B%x00", f"{previous[2]}..{target}").split("\0")
            version = bump(previous[0], [message.strip() for message in messages])
        else:
            version = INITIAL_VERSION
        tag = "v" + ".".join(map(str, version))
    return tag, target, previous[1] if previous else None


def write_plan():
    planned = plan()
    if planned is None:
        return
    tag, _, _ = planned
    matrix = [{"os": os_name, "arch": arch, "runner": runner}
              for (os_name, arch), runner in TARGET_RUNNERS.items()]
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print(f"tag={tag}", file=output)
        print(f"matrix={json.dumps(matrix, separators=(',', ':'))}", file=output)
    print(f"Planned release {tag} for {len(matrix)} targets")


def package_files(directory, tag):
    files = [directory / archive_name(tag, os_name, arch) for os_name, arch in TARGET_RUNNERS]
    missing = [path.name for path in files if not path.is_file() or not path.stat().st_size]
    if missing:
        raise SystemExit("Missing release archives: " + ", ".join(missing))
    checksums = directory / "SHA256SUMS"
    with checksums.open("w", encoding="utf-8", newline="\n") as output:
        for path in sorted(files):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            print(f"{digest}  {path.name}", file=output)
    return [*files, checksums]


def publish(expected_tag, directory):
    planned = plan()
    if planned is None:
        return
    tag, target, previous_tag = planned
    if expected_tag != tag:
        raise SystemExit(f"Release plan changed from {expected_tag} to {tag}")
    files = package_files(directory, tag)
    tagged = git("tag", "--list", tag)
    if tagged:
        if git("rev-parse", f"{tag}^{{commit}}") != target:
            raise SystemExit(f"{tag} points at a different revision")
    else:
        subprocess.run(["git", "tag", tag, target], check=True)
        subprocess.run(["git", "push", "origin", f"refs/tags/{tag}"], check=True)

    existing = release_info(tag)
    if existing is not None and not existing["isDraft"]:
        print(f"{tag} already published.")
        return
    if existing is None:
        command = ["gh", "release", "create", tag, "--verify-tag", "--draft",
                   "--title", f"sysinfo {tag}", "--generate-notes"]
        if previous_tag:
            command.extend(["--notes-start-tag", previous_tag])
        subprocess.run(command, check=True)

    # Retries can replace generated files on the draft. Public releases are immutable to this workflow.
    subprocess.run(["gh", "release", "upload", tag, "--clobber", *map(str, files)], check=True)
    uploaded = {asset["name"]: asset["size"] for asset in release_info(tag)["assets"]}
    if any(uploaded.get(path.name) != path.stat().st_size for path in files):
        raise SystemExit(f"Uploaded asset sizes did not match the build for {tag}")
    subprocess.run(["gh", "release", "edit", tag, "--draft=false", "--latest"], check=True)


def main():
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("plan")
    publish_parser = subcommands.add_parser("publish")
    publish_parser.add_argument("--tag", required=True)
    publish_parser.add_argument("--assets", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "plan":
        write_plan()
    else:
        publish(args.tag, args.assets)


if __name__ == "__main__":
    main()
