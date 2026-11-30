"""Publish a SemVer release for a tested commit on main."""

import re
import subprocess


INITIAL_VERSION = (0, 1, 0)
STABLE_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
BREAKING_SUBJECT = re.compile(r"^[\w-]+(?:\([^\n)]+\))?!:")
BREAKING_FOOTER = re.compile(r"^BREAKING[ -]CHANGE:", re.MULTILINE)
FEATURE_SUBJECT = re.compile(r"^feat(?:\([^\n)]+\))?:")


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


def release_exists(tag):
    result = subprocess.run(["gh", "release", "view", tag], capture_output=True, text=True)
    if result.returncode == 0:
        return True
    if "release not found" in result.stderr.lower():
        return False
    raise SystemExit(result.stderr.strip() or f"Could not check release {tag}")


def main():
    subprocess.run(["git", "fetch", "--quiet", "origin", "--tags"], check=True)
    target = git("rev-parse", "HEAD")
    if not is_ancestor(target, "origin/main"):
        print("The tested revision is no longer on main.")
        return

    tags = stable_tags()
    previous = tags[0] if tags else None
    if previous and previous[2] == target:
        tag = previous[1]
        if release_exists(tag):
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
        # Push the tag without force so a collision can never move a release.
        subprocess.run(["git", "tag", tag, target], check=True)
        subprocess.run(["git", "push", "origin", f"refs/tags/{tag}"], check=True)

    command = ["gh", "release", "create", tag, "--verify-tag", "--title", f"sysinfo {tag}", "--generate-notes"]
    if previous:
        command.extend(["--notes-start-tag", previous[1]])
    subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
