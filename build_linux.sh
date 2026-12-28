#!/usr/bin/env bash
# Build and test in separate containers on x86-64 Linux.
set -euo pipefail
cd "$(dirname "$0")"
target=${1:?Использование: bash build_linux.sh ubuntu|fedora|arch}
version=${APP_VERSION:-0.0.0}
version=${version#v}
if [[ ! $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "APP_VERSION должна иметь вид X.Y.Z" >&2
    exit 2
fi
source packaging/linux/dependencies.sh
engine=${CONTAINER_ENGINE:-docker}
mkdir -p dist
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
# Keep host files private while allowing the container's test user to traverse /project.
work="$scratch/project"
mkdir -m 755 "$work"
# Only export build inputs and bundled templates, never local profiles or user workbooks.
mkdir "$work/Таблицы" "$work/dist"
cp ./*.py requirements.txt "$work/"
cp -r assets docs packaging tests "$work/"
bash packaging/monitoring-workbooks.sh copy "$work/Таблицы"
"$engine" run --rm --platform linux/amd64 \
    -v "$work:/project:ro,Z" -v "$work/dist:/output:Z" \
    "$image" bash /project/packaging/linux/container.sh build "$target" "$version"
"$engine" run --rm --platform linux/amd64 \
    -v "$work:/project:ro,Z" \
    "$image" bash /project/packaging/linux/container.sh test "$target" "$version"
cp "$work/dist/$asset" "dist/$asset"
