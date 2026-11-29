#!/bin/sh
set -eu

project_dir=$(CDPATH='' cd "$(dirname "$0")" && pwd)
venv_dir="$project_dir/.venv"
python="$venv_dir/bin/python"

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

if [ ! -x "$python" ]; then
    if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
        fail 'Για την εκκίνηση χρειάζεται Python 3.10 ή νεότερη (εντολή python3).'
    fi
    printf '%s\n' 'Δημιουργία του περιβάλλοντος Python στο .venv…' >&2
    python3 -m venv "$venv_dir" || fail 'Η δημιουργία του .venv απέτυχε. Έλεγξε ότι η Python διαθέτει το venv.'
    printf '%s\n' 'Εγκατάσταση των εξαρτήσεων του demo…' >&2
fi

if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10) or sys.prefix == sys.base_prefix)'; then
    fail 'Το .venv δεν λειτουργεί με Python 3.10 ή νεότερη. Μετονόμασε τον φάκελο .venv και ξανατρέξε το script.'
fi

if ! "$python" -m pip --version >/dev/null 2>&1; then
    "$python" -m ensurepip --default-pip || fail 'Η εγκατάσταση του pip στο .venv απέτυχε.'
fi

if ! "$python" -m pip --disable-pip-version-check --require-virtualenv install --quiet -r "$project_dir/requirements.txt"; then
    fail 'Η εγκατάσταση των εξαρτήσεων απέτυχε. Έλεγξε το παραπάνω μήνυμα και ξανατρέξε το script.'
fi

exec "$python" "$project_dir/server.py" "$@"
