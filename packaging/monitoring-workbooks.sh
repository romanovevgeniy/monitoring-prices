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
packaged_names=("${books[@]}")
if [[ ${3:-} == linux ]]; then
    # FPM's RPM file list cannot mix non-ASCII paths with UTF-8 spec metadata.
    packaged_names=(TV-All-Stores.xlsx TV-Samsungstore-SPB.xlsx Smartphones-and-Tablets.xlsx)
fi

case "$mode" in
    copy)
        mkdir -p "$destination"
        for i in "${!books[@]}"; do
            install -m 644 "$source_dir/${books[i]}" "$destination/${packaged_names[i]}"
        done
        ;;
    check)
        for i in "${!books[@]}"; do
            cmp "$source_dir/${books[i]}" "$destination/${packaged_names[i]}"
        done
        ;;
    *) exit 2 ;;
esac
