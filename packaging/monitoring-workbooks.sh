#!/usr/bin/env bash
set -euo pipefail

mode=${1:?Укажите copy или check}
destination=${2:?Укажите папку назначения}
source_dir="$(cd "$(dirname "$0")/.." && pwd)/Таблицы"
books=(
    Мониторинг_ТВ_и_акустики_2025_все_магазины.xlsx
    Мониторинг_ТВ_и_акустики_samsungstore_СПБ.xlsx
    Мониторинг_смартфоны_планшеты_09_2025_003.xlsx
)

case "$mode" in
    copy)
        mkdir -p "$destination"
        for book in "${books[@]}"; do
            install -m 644 "$source_dir/$book" "$destination/$book"
        done
        ;;
    check)
        for book in "${books[@]}"; do
            cmp "$source_dir/$book" "$destination/$book"
        done
        ;;
    *) exit 2 ;;
esac
