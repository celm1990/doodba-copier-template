<!-- START doctoc generated TOC please keep comment here to allow auto update -->
<!-- DON'T EDIT THIS SECTION, INSTEAD RE-RUN doctoc TO UPDATE -->
<summary>Table of contents</summary>

- [Rclone backups](#rclone-backups)
  - [How it works](#how-it-works)
  - [Setup from scratch](#setup-from-scratch)
    - [1. Choose the Google account and the folder](#1-choose-the-google-account-and-the-folder)
    - [2. Create a Google OAuth client](#2-create-a-google-oauth-client)
    - [3. Get the token](#3-get-the-token)
    - [4. Answer the template questions](#4-answer-the-template-questions)
    - [5. Set the credentials on the server](#5-set-the-credentials-on-the-server)
    - [6. Start and check the service](#6-start-and-check-the-service)
    - [7. Run the first backup](#7-run-the-first-backup)
  - [Restoring](#restoring)
  - [Restoring in devel or test](#restoring-in-devel-or-test)
    - [1. Get a read-only token](#1-get-a-read-only-token)
    - [2. Set the credentials](#2-set-the-credentials)
    - [3. Restore](#3-restore)
  - [Downloading backups to your computer](#downloading-backups-to-your-computer)

<!-- END doctoc generated TOC please keep comment here to allow auto update -->

# Rclone backups

When you answer `rclone` to the backup engine question, the production `backup` service
is built from the generated `backup/` folder instead of using
[docker-duplicity](https://github.com/Tecnativa/docker-duplicity). It is designed for
big filestores and Google Drive:

- Database dumps (`pg_dump -Fc`) are streamed to Drive, without writing them to the
  local disk.
- The filestore is synced incrementally: Odoo never modifies a stored file, so after the
  first run only new files are uploaded.
- Restoring needs one dump and the filestore folder, never a chain of incremental
  archives.

The image is based on `postgres:<postgres_version>-alpine`, so `pg_dump` always matches
the database server, and adds a pinned [rclone](https://rclone.org) binary.

With an external PostgreSQL server, backups work the same, connecting to `pg_host`. As
the server version is unknown, the image uses the newest PostgreSQL this Odoo version
supports: `pg_dump` can dump older servers, but refuses newer ones.

## How it works

The backup runs every day at 23:00 by default (`backup_rclone_schedule`, in the
`backup_tz` timezone). Every run, for each database matching the Odoo DB filter:

1. Dumps the database to a hidden `.partial` file and renames it only when `pg_dump` and
   the upload succeeded, so a truncated dump never gets a valid name.
2. Syncs the filestore after the dump, so every file referenced by the dump is uploaded.
3. Deletes dumps older than `backup_rclone_db_retention_days`, and `filestore-deleted`
   folders older than `backup_rclone_deleted_retention_days`. Retention only runs after
   a successful dump of that database, so the last good dump is never deleted. Dumps of
   databases that no longer exist are kept until you delete them.

Runs never overlap. Logs go to the container output, and if the project has an SMTP
relay, a report is mailed to `backup_email_to` on failure (or always, if
`backup_smtp_report_success` is enabled). The report lists the databases backed up and
the ones that failed, followed by the full log.

Layout of the destination:

```
<backup_dst>/
├── db/
│   └── <db>/
│       └── <db>_<UTC timestamp>.dump
├── filestore/
│   └── <db>/...                       # Mirror of the current filestore
└── filestore-deleted/
    └── <db>/
        └── <UTC timestamp>/...        # Files deleted or replaced in that run
```

## Setup from scratch

### 1. Choose the Google account and the folder

Use a dedicated Google account (or a Google Workspace shared drive) for backups: the
token gives access to the whole Drive of that account, and the upload limit (750 GB per
day) is counted per user.

In Google Drive, create the folder that will hold the backups, for example
`odoo-backups`, and copy its ID from its URL:
`https://drive.google.com/drive/folders/<folder ID>`. For a shared drive, copy the
shared drive ID from its URL instead.

### 2. Create a Google OAuth client

Rclone's shared client works, but it is heavily rate limited, so create your own once
(it can be reused by every project):

1. In the [Google Cloud console](https://console.cloud.google.com/), create or select a
   project.
2. Enable the **Google Drive API** (_APIs & Services_ > _Library_).
3. Configure the **OAuth consent screen** (_Google Auth Platform_ > _Branding_ and
   _Audience_):
   - With Google Workspace, choose the **Internal** audience.
   - Otherwise choose **External** and then **Publish app** (status "In production").
     Refresh tokens of apps in "Testing" status expire after 7 days, which would stop
     the backups. Google does not need to verify the app for your own use: you will see
     an "unverified app" warning once, when authorizing.
4. Create the client (_Clients_ > _Create client_), type **Desktop app**. Copy its
   **client ID** and **client secret**.

More details in the
[rclone documentation](https://rclone.org/drive/#making-your-own-client-id).

### 3. Get the token

On any computer with a web browser, [install rclone](https://rclone.org/install/) and
run:

```sh
rclone authorize "drive" "<client ID>" "<client secret>"
```

Log in with the backup Google account and accept the permissions. Rclone prints a JSON
token like:

```json
{"access_token": "...", "token_type": "Bearer", "refresh_token": "...", "expiry": "..."}
```

Keep the whole JSON, in a single line: the server uses its `refresh_token` to get new
access tokens on every run, in memory, so it never needs to be updated unless you revoke
it or it stays unused for 6 months.

### 4. Answer the template questions

When copying or updating the project with Copier:

- `backup_engine`: `rclone`.
- `backup_rclone_schedule`: cron expression, `0 23 * * *` (daily at 23:00) by default.
- `backup_rclone_db_retention_days` and `backup_rclone_deleted_retention_days`: days to
  keep dumps and deleted filestore files (30 by default). Keep the second one at least
  as long as the first one, or older dumps may miss files when restored.
- `backup_dst`: `:drive:` (the default) stores the backups right in the folder of step
  1; use `:drive:<path>` for a subfolder of it. Each database gets its own subfolders,
  so if several projects share the folder, their database names must be unique.
- `backup_tz` works like with duplicity. `backup_email_from`, `backup_email_to` and
  `backup_smtp_report_success` too, but they are only asked if the project has an SMTP
  relay. The other duplicity questions are not asked.

This generates the `backup/` folder (image and scripts), the `backup` service in
`prod.yaml` and `.docker/backup.env`.

### 5. Set the credentials on the server

`.docker/` is ignored by git, so credentials are never committed. On the production
server, `.docker/backup.env` must define:

| Variable                      | Value                                               |
| ----------------------------- | --------------------------------------------------- |
| `RCLONE_DRIVE_CLIENT_ID`      | Client ID of step 2 (empty: rclone's shared client) |
| `RCLONE_DRIVE_CLIENT_SECRET`  | Client secret of step 2                             |
| `RCLONE_DRIVE_TOKEN`          | JSON token of step 3, in one line, without quotes   |
| `RCLONE_DRIVE_ROOT_FOLDER_ID` | Folder ID of step 1 (empty: root of "My Drive")     |
| `RCLONE_DRIVE_TEAM_DRIVE`     | Shared drive ID of step 1, only if you use one      |

The names don't depend on the project or the remote name, so the deployment tool (for
example Ansible) can write the same variables in every project. The remote type and
scope are already set in `prod.yaml`.

Optional variables in the project `.env` file:

- `BACKUP_RCLONE_TRANSFERS`: parallel uploads (default `4`).
- `BACKUP_RCLONE_BWLIMIT`: bandwidth limit, like `10M` or `08:00,5M 20:00,off` (default
  `off`).

### 6. Start and check the service

The image is built on the server, so build it again whenever `backup/` changes (for
example after a template update):

```sh
docker compose -f prod.yaml build backup
docker compose -f prod.yaml up -d backup
# Check access to Drive; it lists the folders in the backup folder
docker compose -f prod.yaml exec backup rclone lsd :drive:
```

### 7. Run the first backup

```sh
docker compose -f prod.yaml exec backup backup.sh
```

The first run uploads the whole filestore. Google Drive allows uploading 750 GB per day
and user, so a big filestore can take more than a day: when Drive reports the limit, the
run stops with an error, and the next run (manual or scheduled) continues where it
stopped, because rclone skips the files already uploaded. Deleted files skip the Drive
trash, so they don't keep using your quota.

Then check the backup folder in Drive has `db/` and `filestore/`, and do a test restore
(below) into another database.

To make a quick manual backup of the databases only, without syncing the filestore, add
`--no-filestore`:

```sh
docker compose -f prod.yaml exec backup backup.sh --no-filestore
```

Restoring that dump restores the filestore as of the last full backup.

Runs can overlap: while one run is still syncing a filestore (for example, the first
upload), the scheduled or manual runs that start meanwhile back up the databases and
skip that filestore, with a message in their log.

## Restoring

`restore.sh` downloads a dump, restores it into a database, and restores the filestore
of that dump into the filestore volume. It needs the filestore volume mounted with write
access in `/mnt/restore`, so run it with `docker compose run`, not with
`docker compose exec` (the running service mounts the filestore read-only in another
path, and the script refuses to restore it into the container's own filesystem):

```sh
# Latest dump of "prod" into a new database called "prod_copy"
docker compose -f prod.yaml run --rm -v filestore:/mnt/restore backup \
    restore.sh prod latest prod_copy

# List the available dumps
docker compose -f prod.yaml exec backup rclone lsf :drive:db/prod

# A specific dump, keeping the original database name (it must not exist)
docker compose -f prod.yaml run --rm -v filestore:/mnt/restore backup \
    restore.sh prod prod_20250101T230000Z.dump

# Replace an existing database, syncing its filestore
docker compose -f prod.yaml run --rm -v filestore:/mnt/restore backup \
    restore.sh -f prod latest prod_copy

# Only the database; it doesn't need the filestore volume, so `exec` works too
docker compose -f prod.yaml exec backup restore.sh --no-filestore prod latest prod_copy
```

Without `-f`, it refuses to replace an existing database or a non-empty filestore
folder. With `-f`, it drops the database and syncs the existing filestore instead of
deleting it, so only the new or changed files are downloaded. It runs:

1. `rclone copyto` of the dump to a temporary folder (`$RESTORE_TMP`, default `/tmp`),
   so it can be restored in parallel.
2. `dropdb` with `-f`, `createdb`, `psql` to create the `unaccent` extension and mark it
   as `IMMUTABLE` (as Odoo does, but dumps do not save it), and
   `pg_restore --no-owner -j $RESTORE_JOBS` (4 jobs in the backup image). With
   `RESTORE_JOBS=1`, step 1 is skipped and the dump is streamed into `pg_restore`, so it
   needs no disk space for the dump.
3. `rclone sync` of `filestore/<db>`, which also removes the files that are not in the
   backup, plus every `filestore-deleted/<db>/<timestamp>` folder newer than the dump
   with `--ignore-existing`, so files deleted after the dump are also restored.
4. `chown` of the restored filestore to `ODOO_UID:ODOO_GID` (default `1000:1000`, the
   Doodba Odoo user), when it runs as root.

With `--no-filestore`, steps 3 and 4 are skipped. Attachments stored in the filestore
are then missing in Odoo, and the cached CSS and JS assets are deleted from the restored
database, so Odoo generates them again.

If the restored database is not going to be production, neutralize it before starting
Odoo, so it does not send emails or run production integrations (Odoo 16 and later):

```sh
docker compose -f prod.yaml run --rm odoo odoo neutralize -d prod_copy
```

To restore into another server, follow the same steps in a project with the same
`backup_dst` and credentials.

## Restoring in devel or test

The `backup` service only exists in production. In devel and test, the Odoo image
includes rclone and `restore-from-backup`, which is the same script as `restore.sh`
(both are generated from `backup/restore.sh.jinja` in the template) and restores a dump
and its filestore straight from the backups into the filestore of the Odoo volume. Here
`RESTORE_JOBS` defaults to 1, so the dump is streamed, without writing it to disk. It
uses a read-only token, so nothing done from devel or test can delete or change the
backups.

### 1. Get a read-only token

Once, on a computer with a web browser and Docker, with the client ID and secret of
[step 2](#2-create-a-google-oauth-client):

```sh
docker run --rm -it --network host rclone/rclone:1.76 authorize drive "$(
    printf '%s' '{"client_id":"<client ID>","client_secret":"<client secret>","scope":"drive.readonly"}' |
        base64 -w0
)"
```

Open the link it prints, log in with the backup Google account and accept. It prints the
JSON token. The same token can be used by every developer and test server.

### 2. Set the credentials

Create `.docker/rclone.env` in the project folder (it is ignored by git, and optional:
Odoo starts without it):

| Variable                      | Value                                       |
| ----------------------------- | ------------------------------------------- |
| `RCLONE_DRIVE_CLIENT_ID`      | Client ID of step 2                         |
| `RCLONE_DRIVE_CLIENT_SECRET`  | Client secret of step 2                     |
| `RCLONE_DRIVE_TOKEN`          | Read-only JSON token, in one line           |
| `RCLONE_DRIVE_ROOT_FOLDER_ID` | Same value as in production                 |
| `RCLONE_DRIVE_TEAM_DRIVE`     | Same value as in production, if you use one |

In devel, to set the credentials once for all your projects, put that file anywhere
outside the projects and point to it from your shell profile (`~/.bashrc`, `~/.zshrc`):

```sh
export DOODBA_RCLONE_ENV_FILE="$HOME/.config/doodba/rclone.env"
```

Use `$HOME`, not `~`: Docker Compose does not expand `~`. When the variable is set,
devel uses that file instead of the project's `.docker/rclone.env`. This works when all
the projects keep their backups under the same root folder
(`RCLONE_DRIVE_ROOT_FOLDER_ID`). Test does not use this variable: set its
`.docker/rclone.env` on the server.

The `odoo` service already gets the backup destination in `BACKUP_DST`. Optional env
files need Docker Compose 2.24 or later; with `compose_version` `v1`, the file is not
loaded.

### 3. Restore

Build the image after updating the template, so it includes rclone:

```sh
# For test, add -f test.yaml to every docker compose command
docker compose build odoo

# Dumps available of the "prod" database
docker compose run --rm odoo sh -c 'rclone lsf "$BACKUP_DST/db/prod"'

docker compose stop odoo
# Latest dump of "prod" into the database Odoo uses ($PGDATABASE: devel in devel)
docker compose run --rm odoo restore-from-backup -f prod
# Or only the database, without downloading the filestore
docker compose run --rm odoo restore-from-backup -f --no-filestore prod
docker compose up -d odoo
```

`restore-from-backup [-f] [--no-filestore] DB [DUMP|latest] [TARGET_DB]` restores the
latest dump unless you give its file name, into `TARGET_DB` (default `$PGDATABASE`). It
works as `restore.sh`: without `-f`, it refuses to replace an existing database or
filestore, and with `-f` it syncs the existing filestore instead of deleting it. It also
neutralizes the database in Odoo 16 and later.

With `--no-filestore`, it restores only the database. If the target database already had
a filestore, it is kept as is, even with `-f`.

In devel, the `restore-from-backup` invoke task does the same, stopping and starting
Odoo for you:

```sh
# Latest dump of "prod" into the devel database
invoke restore-from-backup prod
# Only the database, without downloading the filestore
invoke restore-from-backup prod --no-filestore
# A specific dump into another database; asks before replacing it, unless --force
invoke restore-from-backup prod --dump prod_20261206T030000Z.dump --dbname prod_copy
```

## Downloading backups to your computer

To get a dump or a filestore outside Docker,
[install rclone](https://rclone.org/install/) and create a read-only remote, which is a
storage destination saved with a name in `~/.config/rclone/rclone.conf`:

```sh
rclone config create backups drive \
    client_id="<client ID>" client_secret="<client secret>" \
    scope=drive.readonly root_folder_id="<folder ID>"
```

It opens a web browser: log in with the backup Google account. Then use the `backup_dst`
path, without `:drive:`, after `backups:`:

```sh
rclone lsf backups:myproject/db/prod
rclone copy backups:myproject/db/prod/prod_20250101T230000Z.dump ~/restore -P
rclone copy backups:myproject/filestore/prod ~/restore/filestore -P --transfers 8
```

If a download stops, run it again: rclone skips the files already downloaded. Google
Drive limits downloads to about 10 TB per day; the 750 GB limit is only for uploads.
