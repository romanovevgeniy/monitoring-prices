#!/usr/bin/env bash
# Сборка и установка в отдельных контейнерах. Нужен Docker на Linux x86-64.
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

mkdir -p dist
docker run --rm --platform linux/amd64 \
    --mount "type=bind,source=$PWD,target=/project,readonly" \
    --mount "type=bind,source=$PWD/dist,target=/output" \
    "$image" bash /project/packaging/linux/container.sh build "$target" "$version"
docker run --rm --platform linux/amd64 \
    --mount "type=bind,source=$PWD,target=/project,readonly" \
    "$image" bash /project/packaging/linux/container.sh test "$target" "$version"
