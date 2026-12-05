#!/bin/sh
# Install the backup cron job and run the given command (crond by default)
set -eu
mkdir -p /etc/crontabs
echo "${BACKUP_SCHEDULE:-0 3 * * *} /usr/local/bin/backup.sh > /proc/1/fd/1 2>&1" \
    > /etc/crontabs/root
exec "$@"
