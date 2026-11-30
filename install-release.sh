#!/bin/sh
set -eu

fail() {
    printf 'sysinfo installer: %s\n' "$*" >&2
    exit 1
}

cleanup() {
    if [ -n "$pending" ]; then rm -f -- "$pending"; fi
    if [ -n "$pending_release" ] && [ "$(readlink "$prefix/bin/sysinfo" 2>/dev/null || true)" != "$pending_release/sysinfo" ]; then
        rm -rf -- "$pending_release"
    fi
    rm -rf -- "$stage"
}

verify_binary() {
    if ! installed_version=$("$1" --version) || [ "$installed_version" != "sysinfo $version" ]; then
        if [ "$platform" = linux ]; then
            fail 'the executable failed its version check (Linux builds require glibc 2.35 or later)'
        fi
        fail 'the executable failed its version check'
    fi
}

main() {
    prefix="$HOME/.local"
    version=
    releases=https://github.com/ahnafnafee/sysinfo/releases

    while [ "$#" -gt 0 ]; do
        case "$1" in
            --prefix)
                [ "$#" -ge 2 ] && [ -n "$2" ] || fail '--prefix requires a directory'
                prefix=$2
                shift 2
                ;;
            --version)
                [ "$#" -ge 2 ] && [ -n "$2" ] || fail '--version requires a release tag such as v0.2.0'
                version=$2
                shift 2
                ;;
            -h|--help)
                printf 'Usage: sh install-release.sh [--prefix DIRECTORY] [--version TAG]\n'
                return
                ;;
            *)
                fail "unknown option: $1"
                ;;
        esac
    done

    case "$(uname -s)" in
        Linux) platform=linux ;;
        Darwin) platform=macos ;;
        *) fail 'this installer requires Linux or macOS' ;;
    esac
    machine=$(uname -m)
    case "$machine" in
        x86_64|amd64) arch=x64 ;;
        aarch64|arm64) arch=arm64 ;;
        *) fail "unsupported $platform architecture: $machine" ;;
    esac

    if [ -z "$version" ]; then
        link=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$releases/latest")
        case "$link" in
            "$releases/tag/"*) version=${link#"$releases/tag/"} ;;
            *) fail 'could not resolve the latest GitHub release' ;;
        esac
    fi
    case "$version" in *[!v0-9.]*) fail 'expected a stable version tag such as v0.2.0' ;; esac
    if ! printf '%s\n' "$version" | grep -Eq '^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'; then
        fail 'expected a stable version tag such as v0.2.0'
    fi
    case "$prefix" in /*) ;; *) prefix="$PWD/$prefix" ;; esac

    package="sysinfo-$version-$platform-$arch"
    archive="$package.tar.gz"
    stage=$(mktemp -d "${TMPDIR:-/tmp}/sysinfo-install.XXXXXXXX")
    pending=
    pending_release=
    trap cleanup EXIT
    trap 'exit 1' HUP INT TERM
    curl -fsSL --retry 3 "$releases/download/$version/SHA256SUMS" -o "$stage/SHA256SUMS"
    expected=$(awk -v archive="$archive" '$2 == archive {print $1}' "$stage/SHA256SUMS")
    if ! printf '%s\n' "$expected" | grep -Eq '^[0-9a-f]{64}$' || [ "${#expected}" -ne 64 ]; then
        fail "missing or invalid checksum for $archive"
    fi
    curl -fsSL --retry 3 "$releases/download/$version/$archive" -o "$stage/$archive"
    if ! printf '%s  %s\n' "$expected" "$archive" | (
        cd "$stage"
        if [ "$platform" = macos ]; then shasum -a 256 -c -; else sha256sum -c -; fi
    ); then
        fail "the archive checksum did not match the GitHub release"
    fi

    tar -xzf "$stage/$archive" -C "$stage" --no-same-owner
    extracted="$stage/$package"
    bundled_runtime=false
    if [ "$platform" = macos ] && [ -d "$extracted/sysinfo-runtime-$version" ]; then
        bundled_runtime=true
    else
        verify_binary "$extracted/sysinfo"
    fi

    share="$prefix/share/sysinfo"
    [ ! -d "$prefix/bin/sysinfo" ] || fail "$prefix/bin/sysinfo is a directory"
    install -d "$prefix/bin" "$share/third-party-licenses"
    install -m 0644 "$extracted/LICENSE" "$share/LICENSE"
    cp -R "$extracted/third-party-licenses/." "$share/third-party-licenses/"
    pending=$(mktemp "$prefix/bin/.sysinfo.XXXXXXXX")
    if [ "$bundled_runtime" = true ]; then
        # Keep the bundled interpreter on disk instead of unpacking it on every
        # launch. A new directory preserves runtimes used by running dashboards.
        install -d "$share/releases"
        pending_release=$(mktemp -d "$share/releases/$package.XXXXXXXX")
        cp -R "$extracted/." "$pending_release/"
        chmod -R a+rX "$pending_release"
        # Validate the installed runtime before switching launchers. This also
        # lets macOS verify its libraries once during installation.
        verify_binary "$pending_release/sysinfo"
        ln -sf "$pending_release/sysinfo" "$pending"
    else
        # Also supports older, single-file macOS release archives.
        install -m 0755 "$extracted/sysinfo" "$pending"
    fi
    mv -f -- "$pending" "$prefix/bin/sysinfo"
    pending=
    pending_release=
    printf 'Installed sysinfo %s to %s\n' "$version" "$prefix/bin/sysinfo"
    case ":${PATH:-}:" in
        *":$prefix/bin:"*) ;;
        *) printf 'Run %s or add %s to PATH.\n' "$prefix/bin/sysinfo" "$prefix/bin" ;;
    esac
}

main "$@"
