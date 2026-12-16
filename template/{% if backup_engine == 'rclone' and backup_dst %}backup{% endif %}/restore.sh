#!/bin/sh
# Restore a database dump and its filestore from $DST.
#
# Usage: restore.sh [--no-filestore] DB [DUMP|latest] [TARGET_DB]
#
#   --no-filestore  Restore only the dump. It doesn't need the filestore volume.
#   DB              Database name used in the backup.
#   DUMP            Dump file name in $DST/db/DB/ (default: the latest one).
#   TARGET_DB       Database to create (default: DB). It must not exist.
#
# The filestore is restored into $RESTORE_FILESTORE_DIR/TARGET_DB, which must be
# a writable mount of the Odoo filestore volume, for example:
#
#   docker compose run --rm -v <volume>:/mnt/restore backup restore.sh DB
set -eu
# shellcheck disable=SC3040
set -o pipefail

: "${DST:?DST must be set to an rclone destination}"
RESTORE_FILESTORE_DIR=${RESTORE_FILESTORE_DIR:-/mnt/restore/filestore}
RESTORE_JOBS=${RESTORE_JOBS:-4}
RESTORE_TMP=${RESTORE_TMP:-/tmp}
ODOO_UID=${ODOO_UID:-1000}
ODOO_GID=${ODOO_GID:-1000}

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') $*"
}

usage() {
    sed -n '2,14s/^# \{0,1\}//p' "$0"
    exit 2
}

restore_filestore=true
while [ $# -gt 0 ]; do
    case $1 in
    --no-filestore) restore_filestore=false ;;
    -*) usage ;;
    *) break ;;
    esac
    shift
done
if [ $# -lt 1 ] || [ $# -gt 3 ]; then
    usage
fi
db=$1
dump=${2:-latest}
target=${3:-$db}

if [ "$dump" = latest ]; then
    dump=$(rclone lsf --files-only --include "${db}_*.dump" "$DST/db/$db" | sort | tail -n 1)
    if [ -z "$dump" ]; then
        log "ERROR: no dump found in $DST/db/$db"
        exit 1
    fi
fi
ts=${dump#"${db}"_}
ts=${ts%.dump}
dest="$RESTORE_FILESTORE_DIR/$target"

if [ -n "$(psql -d postgres -AtXc "SELECT 1 FROM pg_database WHERE datname = '$target'")" ]; then
    log "ERROR: database $target already exists"
    exit 1
fi
if $restore_filestore; then
    # Without a mounted volume (e.g. with `docker compose exec`), the filestore would
    # be restored into the container's own filesystem, where Odoo can't see it
    existing=$RESTORE_FILESTORE_DIR
    while [ ! -d "$existing" ]; do
        existing=$(dirname "$existing")
    done
    if [ "$(stat -c %d "$existing")" = "$(stat -c %d /)" ]; then
        log "ERROR: $RESTORE_FILESTORE_DIR is not in a mounted volume; use" \
            "docker compose run --rm -v filestore:/mnt/restore backup restore.sh ..."
        exit 1
    fi
    mkdir -p "$RESTORE_FILESTORE_DIR"
    if [ ! -w "$RESTORE_FILESTORE_DIR" ]; then
        log "ERROR: $RESTORE_FILESTORE_DIR is not writable; mount the filestore volume there"
        exit 1
    fi
    if [ -d "$dest" ] && [ -n "$(ls -A "$dest")" ]; then
        log "ERROR: $dest is not empty"
        exit 1
    fi
fi

workdir=$(mktemp -d "$RESTORE_TMP/restore.XXXXXX")
trap 'rm -rf "$workdir"' EXIT

log "Downloading $DST/db/$db/$dump"
rclone copyto "$DST/db/$db/$dump" "$workdir/$dump"

log "Restoring $dump into database $target"
createdb "$target"
# pg_dump does not save the IMMUTABLE flag that Odoo sets on unaccent, and the
# indexes that use it need it
psql -d "$target" -qX -v ON_ERROR_STOP=1 \
    -c "CREATE EXTENSION IF NOT EXISTS unaccent WITH SCHEMA public" \
    -c "ALTER FUNCTION public.unaccent(text) IMMUTABLE"
pg_restore --no-owner --no-privileges --exit-on-error -j "$RESTORE_JOBS" \
    -d "$target" "$workdir/$dump"

if ! $restore_filestore; then
    log "Skipping the filestore of $db (--no-filestore)"
    # Odoo fails to serve cached assets whose files are missing, but generates them
    # again if their attachments don't exist
    psql -d "$target" -qX -v ON_ERROR_STOP=1 -c "DELETE FROM ir_attachment
        WHERE res_model = 'ir.ui.view' AND create_uid = 1
        AND (url LIKE '/web/assets/%' OR url LIKE '/web/content/%')"
else
    log "Restoring filestore of $db into $dest"
    mkdir -p "$dest"
    rclone copy "$DST/filestore/$db" "$dest"
    # Files deleted after the dump may still be referenced by it
    deleted_dirs=$(rclone lsf --dirs-only "$DST/filestore-deleted/$db" 2>/dev/null || true)
    for dir in $deleted_dirs; do
        dir=${dir%/}
        # shellcheck disable=SC3012 # supported by busybox
        if ! [ "$dir" \< "$ts" ]; then
            log "Restoring filestore files deleted in $dir"
            rclone copy --ignore-existing "$DST/filestore-deleted/$db/$dir" "$dest"
        fi
    done
    chown -R "$ODOO_UID:$ODOO_GID" "$dest"
fi

log "Database $target restored from $dump"
log "If this is not production, neutralize it: odoo neutralize -d $target"
