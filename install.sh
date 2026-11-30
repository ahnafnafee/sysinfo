#!/usr/bin/env bash
set -euo pipefail

source_dir=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
prefix="${HOME}/.local"
platform=$(uname -s)
python=/usr/bin/python3
if [[ "$platform" == Darwin ]]; then
    python=$(command -v python3 || true)
fi
system_install=false

usage() {
    cat <<'EOF'
Usage: install.sh [--system | --prefix DIRECTORY]

Default: install in ~/.local/bin, with private dependencies under ~/.local/share.
--system: install in /usr/bin, with dependencies under /usr/share (requires root).
--prefix DIRECTORY: use DIRECTORY/bin and DIRECTORY/share, for a custom install.

Uses /usr/bin/python3 on Linux and python3 on macOS, with uv or pip. Does not modify system Python packages.
EOF
}

while (($#)); do
    case "$1" in
        --system)
            prefix=/usr
            system_install=true
            shift
            ;;
        --prefix)
            if (($# < 2)) || [[ -z "$2" ]]; then
                printf '%s\n' 'sysinfo installer: --prefix requires a directory' >&2
                exit 2
            fi
            prefix="$2"
            system_install=false
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            printf 'sysinfo installer: unknown option: %s\n' "$1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [[ "$system_install" == true && "$EUID" -ne 0 ]]; then
    printf 'sysinfo installer: /usr/bin requires root. Run: sudo %q --system\n' "$source_dir/install.sh" >&2
    exit 1
fi
if [[ ! -x "$python" ]] || ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))'; then
    printf '%s\n' 'sysinfo installer: Python 3.9 or newer is required' >&2
    exit 1
fi

if [[ "$platform" == Darwin && "$system_install" == true ]]; then
    printf '%s\n' 'sysinfo installer: use --prefix /usr/local for a system-wide macOS install' >&2
    exit 1
fi
if [[ "$prefix" != /* ]]; then
    prefix="$PWD/$prefix"
fi

staging=$(mktemp -d "${TMPDIR:-/tmp}/sysinfo-install.XXXXXXXX")
trap 'rm -rf -- "$staging"' EXIT

# Resolve everything before changing the installation. Targets avoid PEP 668
# restrictions and keep Rich, psutil, and NVML out of system site-packages.
if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$python" --target "$staging/vendor" \
        --requirement "$source_dir/requirements.txt"
elif "$python" -m pip --version >/dev/null 2>&1; then
    "$python" -m pip install --disable-pip-version-check --no-input \
        --target "$staging/vendor" --requirement "$source_dir/requirements.txt"
else
    printf '%s\n' 'sysinfo installer: install uv or python3-pip first' >&2
    exit 1
fi

install -d -m 0755 "$prefix/bin" "$prefix/share/sysinfo/vendor"
cp -R "$staging/vendor/." "$prefix/share/sysinfo/vendor/"
chmod -R a+rX "$prefix/share/sysinfo/vendor"
install -m 0644 "$source_dir/sysinfo_platform.py" "$prefix/share/sysinfo/vendor/sysinfo_platform.py"
if [[ "$platform" == Darwin ]]; then
    install -m 0644 "$source_dir/sysinfo" "$prefix/share/sysinfo/sysinfo"
    "$python" - "$python" "$prefix/share/sysinfo/sysinfo" > "$staging/sysinfo" <<'PYTHON'
from shlex import quote
import sys

python, app = map(quote, sys.argv[1:])
print(f'#!/bin/sh\nexec {python} {app} "$@"')
PYTHON
    install -m 0755 "$staging/sysinfo" "$prefix/bin/sysinfo"
else
    install -m 0755 "$source_dir/sysinfo" "$prefix/bin/sysinfo"
fi
printf 'Installed %s\n' "$prefix/bin/sysinfo"
printf 'Dependencies: %s\n' "$prefix/share/sysinfo/vendor"
if [[ ":$PATH:" != *":$prefix/bin:"* ]]; then
    printf 'Add to your shell profile: export PATH=%q:"$PATH"\n' "$prefix/bin"
fi
