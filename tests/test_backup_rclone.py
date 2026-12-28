"""Tests for the backup engine selection (duplicity or rclone)."""

import re
import time
from pathlib import Path

import pytest
import yaml
from copier import run_copy
from python_on_whales import DockerClient, DockerException

# Upstream backup questions that only apply to duplicity
DUPLICITY_QUESTIONS = {"backup_image_version", "backup_deletion"}
# Upstream backup questions that rclone only uses with an SMTP relay
REPORT_QUESTIONS = {
    "backup_email_from",
    "backup_email_to",
    "backup_smtp_report_success",
}


def _answers(project: Path) -> set:
    return set(yaml.safe_load((project / ".copier-answers.yml").read_text()))


def _render(src: Path, dst: Path, data: dict):
    run_copy(
        str(src),
        str(dst),
        data=data,
        vcs_ref="test",
        defaults=True,
        overwrite=True,
        unsafe=True,
    )


def test_backup_rclone_config(
    cloned_template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Duplicity stays the default; rclone backs up in prod and restores in devel."""
    duplicity = tmp_path / "duplicity"
    _render(cloned_template, duplicity, {"backup_dst": "sftp://user@host/path"})
    prod = DockerClient(compose_files=[duplicity / "prod.yaml"]).compose.config()
    assert prod.services["backup"].image.startswith(
        "ghcr.io/tecnativa/docker-duplicity-postgres:"
    )
    assert not (duplicity / "odoo" / "custom" / "rclone").exists()
    assert DUPLICITY_QUESTIONS | REPORT_QUESTIONS <= _answers(duplicity)
    assert "PASSPHRASE=" in (duplicity / ".docker" / "backup.env").read_text()
    devel = DockerClient(compose_files=[duplicity / "devel.yaml"]).compose.config()
    assert (
        "oauth2.googleapis.com"
        not in devel.services["gatekeeper"].environment["ALLOWED_HOSTS"]
    )

    rclone = tmp_path / "rclone"
    _render(
        cloned_template,
        rclone,
        {
            "backup_dst": "gdrive:odoo-backups/myproject",
            "backup_engine": "rclone",
            "postgres_version": "16",
        },
    )
    # Duplicity questions are not asked; report ones only with an SMTP relay
    assert not (DUPLICITY_QUESTIONS | REPORT_QUESTIONS) & _answers(rclone)
    # Only rclone backups can be run on demand, databases only by default
    assert not (duplicity / ".github" / "workflows" / "backup.yml").exists()
    workflow = yaml.safe_load(
        (rclone / ".github" / "workflows" / "backup.yml").read_text()
    )
    assert (
        workflow[True]["workflow_dispatch"]["inputs"]["filestore"]["default"] is False
    )
    rclone_smtp = tmp_path / "rclone-smtp"
    _render(
        cloned_template,
        rclone_smtp,
        {
            "backup_dst": "s3:bucket/myproject",
            "backup_engine": "rclone",
            "postgres_version": "",
            "smtp_relay_host": "smtp.example.com",
        },
    )
    answers = _answers(rclone_smtp)
    assert REPORT_QUESTIONS <= answers
    assert not DUPLICITY_QUESTIONS & answers
    # An external database server is backed up too, with the newest pg_dump
    services = DockerClient(compose_files=[rclone_smtp / "prod.yaml"]).compose.config(
        return_json=True
    )["services"]
    assert "db" not in services
    assert set(services["backup"]["depends_on"]) == {"smtp"}
    # Its host comes from .docker/db-access.env, managed outside the template
    assert services["backup"]["environment"]["PGHOST"] == "db"
    dockerfile = (rclone_smtp / "backup" / "Dockerfile").read_text()
    assert re.search(r"^FROM postgres:\d+-alpine$", dockerfile, re.MULTILINE)
    # Prod: own image, read-only filestore and credentials with fixed names
    backup = DockerClient(compose_files=[rclone / "prod.yaml"]).compose.config(
        return_json=True
    )["services"]["backup"]
    assert backup["build"]["context"] == str(rclone / "backup")
    assert backup["volumes"][0]["target"] == "/mnt/filestore"
    assert backup["volumes"][0]["read_only"] is True
    assert backup["environment"]["DST"] == "gdrive:odoo-backups/myproject"
    # The bundled database is reached without .docker/db-access.env, as Odoo does
    odoo = DockerClient(compose_files=[rclone / "prod.yaml"]).compose.config(
        return_json=True
    )["services"]["odoo"]
    assert backup["environment"]["PGHOST"] == odoo["environment"]["PGHOST"]
    assert backup["environment"]["PGHOST"].endswith("-db")
    assert backup["environment"]["RCLONE_CONFIG_GDRIVE_TYPE"] == "drive"
    assert "\nRCLONE_DRIVE_TOKEN=\n" in (rclone / ".docker" / "backup.env").read_text()
    # Devel and test: rclone in the Odoo image, with read-only access; devel can
    # share one credentials file among all the projects
    # Both images get the same restore script, as a copy (the odoo image installs
    # it with `install -m 755`, as copier doesn't make it executable)
    restore_from_backup = rclone / "odoo" / "custom" / "rclone" / "restore-from-backup"
    assert not restore_from_backup.is_symlink()
    restore_sh = (rclone / "backup" / "restore.sh").read_text()
    assert restore_from_backup.read_text() == restore_sh
    shared_env = tmp_path / "shared-rclone.env"
    shared_env.write_text("RCLONE_DRIVE_TOKEN=shared\n")
    monkeypatch.setenv("DOODBA_RCLONE_ENV_FILE", str(shared_env))
    for compose_file, token in (("devel.yaml", "shared"), ("test.yaml", "")):
        services = DockerClient(compose_files=[rclone / compose_file]).compose.config(
            return_json=True
        )["services"]
        env = services["odoo"]["environment"]
        assert env["BACKUP_DST"] == "gdrive:odoo-backups/myproject"
        assert env["RCLONE_DRIVE_SCOPE"] == "drive.readonly"
        assert env["RCLONE_DRIVE_TOKEN"] == token
        assert env["RESTORE_FILESTORE_DIR"] == "/var/lib/odoo/filestore"
        # The isolated network lets rclone reach the Drive API and refresh tokens
        allowed = services["gatekeeper"]["environment"]["ALLOWED_HOSTS"].split()
        assert {"oauth2.googleapis.com", "www.googleapis.com"} <= set(allowed)
        assert len(allowed) == len(set(allowed))


def test_backup_rclone_restore_in_odoo_image(
    cloned_template: Path, single_project_path: Path, supported_odoo_version: float
):
    """The restore script runs in the odoo image, where sh is dash, not busybox."""
    _render(
        cloned_template,
        single_project_path,
        {
            "backup_dst": "bk:odoo/project",
            "backup_engine": "rclone",
            "odoo_version": supported_odoo_version,
        },
    )
    docker = DockerClient(
        compose_project_directory=single_project_path, compose_files=["devel.yaml"]
    )
    try:
        docker.compose.build(["odoo"])
        # The odoo service shares its network
        docker.compose.up(["gatekeeper"], detach=True)
        # Without arguments it shows the usage, before needing the database
        with pytest.raises(DockerException) as error:
            docker.compose.run(
                "odoo",
                entrypoint="restore-from-backup",
                dependencies=False,
                remove=True,
                tty=False,
            )
        assert error.value.return_code == 2
        assert "Usage: restore.sh [-f]" in error.value.stdout
        assert "Illegal option" not in error.value.stderr
    finally:
        docker.compose.down(remove_orphans=True, volumes=True)


def test_backup_rclone_run(cloned_template: Path, single_project_path: Path):
    """Back up a database and its filestore with rclone, and restore them."""
    _render(
        cloned_template,
        single_project_path,
        {
            "backup_dst": "bk:odoo/project",
            "backup_engine": "rclone",
            "odoo_proxy": "",
            "postgres_dbname": "prod",
            "odoo_dbfilter": "^prod",
            "smtp_relay_host": "",
        },
    )
    # Replace Google Drive with a local alias remote stored in a volume
    # (the remote type is set in the service environment, which wins over
    # env files)
    (single_project_path / "docker-compose.override.yml").write_text(
        "services:\n"
        "  backup:\n"
        "    environment:\n"
        "      RCLONE_CONFIG_BK_TYPE: alias\n"
        "      RCLONE_CONFIG_BK_REMOTE: /remote\n"
        "    volumes: [remote:/remote]\n"
        "volumes:\n"
        "  remote:\n"
    )
    docker = DockerClient(
        compose_project_directory=single_project_path,
        compose_files=["prod.yaml", "docker-compose.override.yml"],
    )

    def backup_run(*command: str) -> str:
        return docker.compose.execute("backup", list(command), tty=False)

    def write_filestore(script: str) -> str:
        return docker.compose.run(
            "backup",
            ["sh", "-c", script],
            remove=True,
            tty=False,
            volumes=[("filestore", "/mnt/restore")],
        )

    try:
        docker.compose.build(["backup"])
        docker.compose.up(["db", "backup"], detach=True, wait=True)
        # The db healthcheck can pass while its entrypoint is still initializing
        for _attempt in range(60):
            try:
                backup_run("psql", "-d", "prod", "-c", "SELECT 1")
                break
            except DockerException:
                time.sleep(1)
        backup_run(
            "psql",
            "-d",
            "prod",
            "-c",
            "CREATE TABLE t AS SELECT generate_series(1, 100) AS id",
        )
        # Daily at 23:00 by default
        assert backup_run("cat", "/etc/crontabs/root").startswith("0 23 * * * ")
        backup_run("createdb", "ignored")
        write_filestore(
            "mkdir -p /mnt/restore/filestore/prod/ab"
            " && echo one > /mnt/restore/filestore/prod/ab/abc1"
        )
        backup_run("backup.sh")
        # A replaced file is kept in filestore-deleted, needed by older dumps
        write_filestore("echo two > /mnt/restore/filestore/prod/ab/abc1")
        # Runs are named by their second; a fast runner could reuse the name
        time.sleep(1)
        backup_run("backup.sh")
        listing = backup_run("rclone", "lsf", "-R", "--files-only", "bk:odoo/project")
        dumps = [line for line in listing.splitlines() if line.startswith("db/")]
        assert len(dumps) == 2
        assert all(line.startswith("db/prod/prod_") for line in dumps)
        assert not any(".partial" in line for line in listing.splitlines())
        assert "filestore/prod/ab/abc1" in listing
        assert any(
            line.startswith("filestore-deleted/prod/") for line in listing.splitlines()
        )
        # A manual dump-only run adds a dump but leaves the filestore untouched
        write_filestore("echo three > /mnt/restore/filestore/prod/ab/abc1")
        time.sleep(1)
        output = backup_run("backup.sh", "--no-filestore")
        assert "Skipping the filestore of prod (--no-filestore)" in output
        listing = backup_run("rclone", "lsf", "-R", "--files-only", "bk:odoo/project")
        assert (
            len([line for line in listing.splitlines() if line.startswith("db/")]) == 3
        )
        assert (
            backup_run("rclone", "cat", "bk:odoo/project/filestore/prod/ab/abc1")
            == "two"
        )
        # While another run syncs the filestore, a run still dumps the database
        # and skips the filestore
        docker.compose.execute(
            "backup",
            ["flock", "/tmp/filestore-prod.lock", "sleep", "60"],
            detach=True,
            tty=False,
        )
        # Let it take the lock; this also gives the run a new name
        time.sleep(2)
        output = backup_run("backup.sh")
        assert "Another run is still syncing the filestore of prod" in output
        listing = backup_run("rclone", "lsf", "-R", "--files-only", "bk:odoo/project")
        assert (
            len([line for line in listing.splitlines() if line.startswith("db/")]) == 4
        )
        assert (
            backup_run("rclone", "cat", "bk:odoo/project/filestore/prod/ab/abc1")
            == "two"
        )
        backup_run("pkill", "-f", "sleep 60")
        with pytest.raises(DockerException):
            backup_run("backup.sh", "--bogus")
        docker.compose.run(
            "backup",
            ["restore.sh", "prod", "latest", "restored"],
            remove=True,
            tty=False,
            volumes=[("filestore", "/mnt/restore")],
        )
        assert (
            backup_run("psql", "-d", "restored", "-AtXc", "SELECT count(*) FROM t")
            == "100"
        )
        restored = docker.compose.run(
            "backup",
            [
                "sh",
                "-c",
                "stat -c %u /mnt/restore/filestore/restored/ab/abc1"
                " && cat /mnt/restore/filestore/restored/ab/abc1",
            ],
            remove=True,
            tty=False,
            volumes=[("filestore", "/mnt/restore")],
        )
        assert restored.split() == ["1000", "two"]
        # The email report is a valid message that lists every backed up
        # database; a fake sendmail captures it instead of sending it
        backup_run("createdb", "prod2")
        backup_run(
            "sh",
            "-c",
            "printf '#!/bin/sh\\ncat > /tmp/report\\n'"
            " > /usr/local/bin/sendmail && chmod +x /usr/local/bin/sendmail",
        )
        time.sleep(1)
        docker.compose.execute(
            "backup",
            ["backup.sh"],
            tty=False,
            envs={
                "SMTP_HOST": "smtplocal",
                "EMAIL_TO": "ops@example.com",
                "SMTP_REPORT_SUCCESS": "true",
            },
        )
        headers, body = backup_run("cat", "/tmp/report").split("\n\n", 1)
        header_names = {line.split(":", 1)[0] for line in headers.splitlines()}
        assert {"Date", "Message-ID", "From", "To", "Subject"} <= header_names
        # The subject names the project domain, not the container hostname
        hostname = backup_run("hostname")
        assert hostname.startswith("backup.")
        subject = f"Subject: SUCCESS: backup of {hostname.removeprefix('backup.')}"
        assert subject in headers.splitlines()
        assert body.startswith("Databases backed up (2):\n  - prod\n  - prod2\n")
        assert "Failed" not in body.split("Log:", 1)[0]
        # Both restore scripts restore indexes that use unaccent, which Odoo marks as
        # IMMUTABLE
        backup_run(
            "psql",
            "-d",
            "prod2",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            "CREATE EXTENSION unaccent",
            "-c",
            "ALTER FUNCTION unaccent(text) IMMUTABLE",
            "-c",
            "CREATE TABLE t AS SELECT 'é'::text AS name",
            "-c",
            "CREATE INDEX t_name_index ON t (unaccent(name))",
            "-c",
            "CREATE TABLE ir_attachment AS SELECT 'ir.ui.view' AS res_model,"
            " 1 AS create_uid, unnest(ARRAY['/web/assets/1/a.js', '/logo.png']) AS url",
        )
        write_filestore(
            "mkdir -p /mnt/restore/filestore/prod2/ab"
            " && echo one > /mnt/restore/filestore/prod2/ab/abc1"
        )
        time.sleep(1)
        backup_run("backup.sh")
        docker.compose.run(
            "backup",
            ["restore.sh", "prod2", "latest", "restored1"],
            remove=True,
            tty=False,
            volumes=[("filestore", "/mnt/restore")],
        )
        # restore-from-backup in the odoo image is the same script; it runs here to
        # avoid building that image, streaming the dump as it does there

        def restore_from_backup(*args: str) -> str:
            return docker.compose.run(
                "backup",
                ["restore.sh", *args],
                envs={"RESTORE_JOBS": "1"},
                remove=True,
                tty=False,
                volumes=[("filestore", "/mnt/restore")],
            )

        restore_from_backup("prod2", "latest", "restored2")
        for restored_db in ("restored1", "restored2"):
            assert (
                backup_run(
                    "psql",
                    "-d",
                    restored_db,
                    "-AtXc",
                    "SELECT count(*) FROM pg_indexes WHERE indexname = 't_name_index'",
                )
                == "1"
            )
        restored2_file = "/mnt/restore/filestore/restored2/ab/abc1"
        assert write_filestore(f"cat {restored2_file}") == "one"
        # Without -f, an existing database is not replaced
        with pytest.raises(DockerException):
            restore_from_backup("prod2", "latest", "restored2")
        # With --no-filestore it restores only the dump, without the cached assets,
        # whose files would be missing, and doesn't need the filestore volume
        backup_run("restore.sh", "--no-filestore", "prod2", "latest", "dumponly1")
        # An existing filestore is kept, even when replacing the database
        write_filestore(f"echo mine > {restored2_file}")
        restore_from_backup("-f", "--no-filestore", "prod2", "latest", "restored2")
        assert write_filestore(f"cat {restored2_file}") == "mine"
        query = "SELECT url FROM ir_attachment ORDER BY url"
        for restored_db, urls in (
            ("restored1", "/logo.png\n/web/assets/1/a.js"),
            ("dumponly1", "/logo.png"),
            ("restored2", "/logo.png"),
        ):
            assert backup_run("psql", "-d", restored_db, "-AtXc", query) == urls
        write_filestore("test ! -e /mnt/restore/filestore/dumponly1")
        # With -f, the existing filestore is synced, not deleted: changed files are
        # restored and files that are not in the backup are removed
        write_filestore("echo extra > /mnt/restore/filestore/restored2/ab/extra")
        restore_from_backup("-f", "prod2", "latest", "restored2")
        assert write_filestore(
            f"cat {restored2_file} && ls /mnt/restore/filestore/restored2/ab"
        ).split() == ["one", "abc1"]
        assert (
            backup_run("psql", "-d", "restored2", "-AtXc", query)
            == "/logo.png\n/web/assets/1/a.js"
        )
        with pytest.raises(DockerException):
            backup_run("restore.sh", "--bogus", "prod2")
    finally:
        docker.compose.down(remove_orphans=True, volumes=True)
