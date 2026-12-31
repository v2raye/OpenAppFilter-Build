#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
source_dir=${1:?Pass the patched SDK package/oaf/src directory}
test_tmp=$(mktemp -d)
trap 'rm -rf "$test_tmp"' EXIT HUP INT TERM

test -f "$source_dir/fwx_accounting_logic.h"

"${CC:-cc}" -std=c99 -O2 -g -Wall -Wextra -Werror -pedantic \
    -fsanitize=undefined -fno-sanitize-recover=all \
    -I "$source_dir" "$script_dir/test_accounting.c" \
    -o "$test_tmp/test_accounting"
"$test_tmp/test_accounting"
