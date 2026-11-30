"""Publish a SemVer release for a tested commit on main."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory


INITIAL_VERSION = (0, 1, 0)
UNIX_INSTALLER = "install-sysinfo.sh"
WINDOWS_INSTALLER = "install-sysinfo.ps1"
INSTALLER_SOURCES = {UNIX_INSTALLER: "install-release.sh", WINDOWS_INSTALLER: "install-release.ps1"}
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
COMMIT_PREFIX = re.compile(r"^(?P<kind>[\w-]+)(?:\([^\n)]+\))?!?:\s+")
NOTE_TRAILER = re.compile(r"^Release-Note:[ \t]+(.+)$", re.MULTILINE)
NOTE_SECTIONS = ("Breaking changes", "Features", "Fixes", "Documentation", "Build and release", "Other changes")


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


def plan(*, skip_published=True):
    subprocess.run(["git", "fetch", "--quiet", "origin", "--tags"], check=True)
    target = git("rev-parse", "HEAD")
    if not is_ancestor(target, "origin/main"):
        print("The tested revision is no longer on main.")
        return

    tags = stable_tags()
    previous = tags[0] if tags else None
    if previous and previous[2] == target:
        tag = previous[1]
        if skip_published:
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
        # The Actions token cannot tag a revision that introduces workflows relative to main.
        if git("diff", "--name-only", "--no-renames", "--diff-filter=AMT",
               "origin/main", target, "--", ".github/workflows"):
            print("Skipping the superseded revision because its workflows differ from current main.")
            return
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


def package_files(directory, tag, *, verify=False):
    files = [directory / archive_name(tag, os_name, arch) for os_name, arch in TARGET_RUNNERS]
    files.extend(directory / installer for installer in INSTALLER_SOURCES)
    missing = [path.name for path in files if not path.is_file() or not path.stat().st_size]
    if missing:
        raise SystemExit("Missing release assets: " + ", ".join(missing))
    checksums = directory / "SHA256SUMS"
    lines = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(files)]
    manifest = "".join(lines).encode("utf-8")
    if verify:
        if not checksums.is_file() or checksums.read_bytes() != manifest:
            raise SystemExit("Release assets changed after the checksums were prepared.")
    else:
        checksums.write_bytes(manifest)
    return [*files, checksums]


def note_text(value):
    escaped = re.sub(r"([\\`*_\[\]<>])", r"\\\1", value)
    return escaped.replace("@", "&#64;")


def release_notes(tag, previous_tag, repository_url, commits):
    sections = {heading: [] for heading in NOTE_SECTIONS}
    categories = {"feat": "Features", "fix": "Fixes", "perf": "Fixes", "docs": "Documentation",
                  "build": "Build and release", "ci": "Build and release", "test": "Build and release"}
    for sha, message in commits:
        subject = message.splitlines()[0]
        prefix = COMMIT_PREFIX.match(subject)
        if BREAKING_SUBJECT.match(subject) or BREAKING_FOOTER.search(message):
            heading = "Breaking changes"
        else:
            heading = categories.get(prefix["kind"] if prefix else "", "Other changes")
        title = subject[prefix.end():] if prefix else subject
        lines = [f"- {note_text(title)} ([{sha[:7]}]({repository_url}/commit/{sha}))"]
        lines.extend(f"  - {note_text(detail)}" for detail in NOTE_TRAILER.findall(message))
        sections[heading].extend(lines)

    lines = []
    for heading, items in sections.items():
        if items:
            lines.extend((f"## {heading}", "", *items, ""))
    download = f"{repository_url}/releases/download/{tag}"
    lines.extend(("## Downloads", "", "Each archive contains a standalone executable.",
                  "", "| Platform | x64 | ARM64 |", "| --- | --- | --- |"))
    for os_name, platform_name in (("linux", "Linux"), ("macos", "macOS"), ("windows", "Windows")):
        links = [f"[{arch}]({download}/{archive_name(tag, os_name, arch)})" for arch in ("x64", "arm64")]
        lines.append(f"| {platform_name} | {' | '.join(links)} |")
    repo = repository_url.removeprefix(os.environ.get("GITHUB_SERVER_URL", "https://github.com") + "/")
    lines.extend(("", "## Install from the terminal", "", "On Linux and macOS:", "",
                  "```sh", f"curl -fsSL {download}/{UNIX_INSTALLER} | sh", "```",
                  "", "On Windows, run in PowerShell:", "",
                  "```powershell",
                  f"& ([scriptblock]::Create((irm '{download}/{WINDOWS_INSTALLER}')))",
                  "```", "", "On macOS, install the latest version from the Homebrew tap:", "",
                  "```bash", "brew install ahnafnafee/sysinfo/sysinfo", "```",
                  "", "## Verification", "",
                  "GitHub signs the release attestation for the tag, commit, and uploaded files.",
                  "", "```bash", f"gh release verify {tag} --repo {repo}", "```", "",
                  f"[SHA-256 checksums]({download}/SHA256SUMS) · "
                  f"[Signed build provenance]({download}/sysinfo-{tag}-provenance.sigstore.json)", ""))
    if previous_tag:
        lines.append(f"[Full changelog]({repository_url}/compare/{previous_tag}...{tag})")
    return "\n".join(lines) + "\n"


def notes_for_revision(tag, target, previous_tag):
    selection = f"{previous_tag}..{target}" if previous_tag else target
    raw_log = git("log", "--no-merges", "--format=%H%x09%B%x00", selection)
    commits = []
    for record in raw_log.split("\0"):
        sha, _, message = record.lstrip("\r\n").partition("\t")
        if message.strip():
            commits.append((sha, message.strip()))
    repository_url = os.environ["GITHUB_SERVER_URL"] + "/" + os.environ["GITHUB_REPOSITORY"]
    return release_notes(tag, previous_tag, repository_url, commits)


def publish(expected_tag, directory, bundle):
    planned = plan(skip_published=False)
    if planned is None:
        return
    tag, target, previous_tag = planned
    if expected_tag != tag:
        raise SystemExit(f"Release plan changed from {expected_tag} to {tag}")
    files = package_files(directory, tag, verify=True)
    if not bundle.is_file() or not bundle.stat().st_size:
        raise SystemExit("Missing signed build provenance.")
    provenance = directory / f"sysinfo-{tag}-provenance.sigstore.json"
    shutil.copyfile(bundle, provenance)
    files.append(provenance)
    tagged = git("tag", "--list", tag)
    if tagged:
        if git("rev-parse", f"{tag}^{{commit}}") != target:
            raise SystemExit(f"{tag} points at a different revision")
    else:
        push = subprocess.run(["git", "push", "origin", f"{target}:refs/tags/{tag}"])
        if push.returncode:
            # Main may have advanced since planning. Recheck before reporting the push failure.
            if plan() is None:
                return
            push.check_returncode()

    existing = release_info(tag)
    if existing is not None and not existing["isDraft"]:
        print(f"{tag} already published.")
        return tag
    if existing is None:
        with TemporaryDirectory(prefix="sysinfo-release-") as temporary:
            notes = Path(temporary) / "notes.md"
            notes.write_text(notes_for_revision(tag, target, previous_tag), encoding="utf-8")
            subprocess.run(["gh", "release", "create", tag, "--verify-tag", "--draft",
                            "--title", f"sysinfo {tag}", "--notes-file", str(notes)], check=True)

    # Retries can replace generated files on the draft. Public releases are immutable to this workflow.
    subprocess.run(["gh", "release", "upload", tag, "--clobber", *map(str, files)], check=True)
    uploaded = {asset["name"]: asset["size"] for asset in release_info(tag)["assets"]}
    if any(uploaded.get(path.name) != path.stat().st_size for path in files):
        raise SystemExit(f"Uploaded asset sizes did not match the build for {tag}")
    subprocess.run(["gh", "release", "edit", tag, "--draft=false", "--latest"], check=True)
    return tag


def main():
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("plan")
    for command in ("prepare", "publish"):
        subparser = subcommands.add_parser(command)
        subparser.add_argument("--tag", required=True)
        subparser.add_argument("--assets", required=True, type=Path)
        if command == "publish":
            subparser.add_argument("--bundle", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "plan":
        write_plan()
    elif not STABLE_TAG.fullmatch(args.tag):
        parser.error("expected a stable release tag")
    elif args.command == "prepare":
        root = Path(__file__).resolve().parents[2]
        for destination, source in INSTALLER_SOURCES.items():
            shutil.copyfile(root / source, args.assets / destination)
        package_files(args.assets, args.tag)
    else:
        published_tag = publish(args.tag, args.assets, args.bundle)
        if published_tag and "GITHUB_OUTPUT" in os.environ:
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
                print(f"tag={published_tag}", file=output)


if __name__ == "__main__":
    main()
