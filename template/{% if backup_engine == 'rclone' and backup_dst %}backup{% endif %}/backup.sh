#!/bin/sh
# Back up every selected database and its filestore to $DST with rclone.
#
# For each database:
#   1. Stream `pg_dump -Fc` to $DST/db/<db>/, under a hidden `.partial` name that
#      is renamed only when the whole pipe succeeded.
#   2. Sync the filestore to $DST/filestore/<db>/, keeping deleted or replaced
#      files in $DST/filestore-deleted/<db>/<timestamp>/. Skipped with
#      --no-filestore, to make a manual dump-only backup:
#
#        docker compose exec backup backup.sh --no-filestore
#      Only one run at a time syncs each filestore: while another run is still
#      syncing it (like a first upload, which can take days), this run backs up
#      the database and skips the filestore.
#   3. Apply retention, only when the dump of this run succeeded, so the last
#      good dump is never deleted.
# Interrupted runs are resumable: rclone skips files already uploaded.
set -eu
# shellcheck disable=SC3040
set -o pipefail

: "${DST:?DST must be set to an rclone destination}"
DBS_TO_INCLUDE=${DBS_TO_INCLUDE:-.*}
DBS_TO_EXCLUDE=${DBS_TO_EXCLUDE:-^(template0|template1|postgres)$}
DB_RETENTION_DAYS=${DB_RETENTION_DAYS:-30}
DELETED_RETENTION_DAYS=${DELETED_RETENTION_DAYS:-30}
FILESTORE_DIR=${FILESTORE_DIR:-/mnt/filestore/filestore}
SMTP_REPORT_SUCCESS=${SMTP_REPORT_SUCCESS:-false}

# UTC timestamps sort the same way as dates, which retention and restore rely on
timestamp() {
    date -u "$@" +%Y%m%dT%H%M%SZ
}

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') $*"
}

list_databases() {
    psql -d postgres -AtXc \
        "SELECT datname FROM pg_database WHERE datallowconn ORDER BY datname" |
        grep -E -- "$DBS_TO_INCLUDE" | grep -vE -- "$DBS_TO_EXCLUDE" || true
}

backup_database() {
    db=$1
    ts=$2
    partial="$DST/db/$db/.${db}_$ts.dump.partial"
    final="$DST/db/$db/${db}_$ts.dump"
    log "Dumping database $db to $final"
    if ! pg_dump -Fc --no-owner --no-privileges -d "$db" |
        rclone rcat "$partial" --stats-one-line --stats 5m \
            --stats-log-level NOTICE; then
        log "ERROR: dump of $db failed"
        rclone deletefile "$partial" 2>/dev/null || true
        return 1
    fi
    if ! rclone moveto "$partial" "$final"; then
        log "ERROR: could not rename the dump of $db"
        rclone deletefile "$partial" 2>/dev/null || true
        return 1
    fi
    if ! $backup_filestore; then
        log "Skipping the filestore of $db (--no-filestore)"
    elif [ -d "$FILESTORE_DIR/$db" ]; then
        # The lock is released when descriptor 9 is closed, or when the
        # process ends, whatever the reason
        exec 9>"/tmp/filestore-$db.lock"
        if ! flock -n 9; then
            log "Another run is still syncing the filestore of $db, skipping it"
        else
            log "Syncing filestore of $db"
            if ! rclone sync "$FILESTORE_DIR/$db" "$DST/filestore/$db" \
                --backup-dir "$DST/filestore-deleted/$db/$ts" --stats-one-line \
                --stats 10m --stats-log-level NOTICE; then
                exec 9>&-
                log "ERROR: filestore sync of $db failed"
                return 1
            fi
        fi
        exec 9>&-
    else
        log "No filestore found for $db, skipping it"
    fi
    apply_retention "$db"
}

apply_retention() {
    db=$1
    log "Deleting dumps of $db older than $DB_RETENTION_DAYS days"
    rclone delete --min-age "${DB_RETENTION_DAYS}d" "$DST/db/$db" || return 1
    # Files moved to --backup-dir keep their original modification time, so
    # their age is taken from the timestamp in the directory name instead
    cutoff=$(timestamp -d "@$(($(date +%s) - DELETED_RETENTION_DAYS * 86400))")
    log "Deleting filestore files of $db deleted before $cutoff"
    dirs=$(rclone lsf --dirs-only "$DST/filestore-deleted/$db" 2>/dev/null) || return 0
    for dir in $dirs; do
        dir=${dir%/}
        # shellcheck disable=SC3012 # supported by busybox
        if [ "$dir" \< "$cutoff" ]; then
            rclone purge "$DST/filestore-deleted/$db/$dir" || return 1
        fi
    done
}

# Append a titled list of databases to the report summary, if any
write_summary() {
    # shellcheck disable=SC2086 # split the space-separated list
    set -- "$1" $2
    title=$1
    shift
    [ "$#" -gt 0 ] || return 0
    echo "$title ($#):" >>"$summary"
    for db in "$@"; do
        echo "  - $db" >>"$summary"
    done
}

run() {
    ts=$(timestamp)
    failed=0
    failed_dbs=""
    databases=$(list_databases)
    if [ -z "$databases" ]; then
        log "ERROR: no database matches the backup filters"
        return 1
    fi
    backed_up=""
    for db in $databases; do
        if backup_database "$db" "$ts"; then
            backed_up="$backed_up $db"
        else
            failed=1
            failed_dbs="$failed_dbs $db"
        fi
    done
    write_summary "Databases backed up" "$backed_up"
    write_summary "Databases failed" "$failed_dbs"
    if [ "$failed" -eq 0 ]; then
        log "Backup finished successfully"
    else
        log "Backup finished with errors"
    fi
    return "$failed"
}

send_report() {
    status=$1
    logfile=$2
    if [ -z "${SMTP_HOST:-}" ] || [ -z "${EMAIL_TO:-}" ]; then
        return 0
    fi
    if [ "$status" -eq 0 ] && [ "$SMTP_REPORT_SUCCESS" != "true" ]; then
        return 0
    fi
    result=SUCCESS
    [ "$status" -eq 0 ] || result=FAILURE
    from=${EMAIL_FROM:-backup@$(hostname)}
    # The hostname is backup.<project domain>; the subject names the project
    project=$(hostname)
    project=${project#backup.}
    recipients=$(echo "$EMAIL_TO" | tr ',' ' ')
    # shellcheck disable=SC2086
    {
        echo "Date: $(date -R)"
        echo "Message-ID: <$(date +%s).$$@$(hostname)>"
        echo "From: $from"
        echo "To: $EMAIL_TO"
        echo "Subject: $result: backup of $project"
        echo
        if [ -s "$summary" ]; then
            cat "$summary"
            echo
        fi
        echo "Log:"
        cat "$logfile"
    } | sendmail -S "$SMTP_HOST" -f "$from" $recipients ||
        log "ERROR: could not send the backup report"
}

backup_filestore=true
case "${1:-}" in
"") ;;
--no-filestore) backup_filestore=false ;;
*)
    echo "Usage: $0 [--no-filestore]" >&2
    exit 2
    ;;
esac

logfile=$(mktemp)
summary=$(mktemp)
trap 'rm -f "$logfile" "$summary"' EXIT
status=0
run 2>&1 | tee "$logfile" || status=$?
send_report "$status" "$logfile"
exit "$status"
