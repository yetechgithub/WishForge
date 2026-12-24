#!/usr/bin/env python3
"""Apply a WishForge release to an existing systemd deployment."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


REQUIRED_FILES = {
    "frontend/index.html", "frontend/customer.js", "frontend/customer.css", "frontend/logo.jpg",
    "frontend/wish-launch.js", "frontend/wish-launch.css",
    "frontend/animations/rocket.png", "frontend/animations/fireworks.png",
    "backend/server.py", "backend/admin/admin.html", "backend/admin/admin.js",
    "backend/admin/admin-logo.jpg", "database/schema.sql",
} | {f"frontend/avatars/{number}.png" for number in range(1, 10)}
BACKEND_FILES = {
    "backend/server.py", "backend/deploy_release.py", "backend/deploy_docker.py",
    "backend/Dockerfile", "backend/Caddyfile.example",
    "backend/nginx.conf.example", "backend/启动许愿池.cmd", "backend/admin/admin.html",
    "backend/admin/admin.js", "backend/admin/admin-logo.jpg", "backend/tests/check-wish-pool.py",
}
RELEASE_DIRS = {
    "frontend", "frontend/animations", "frontend/avatars", "backend",
    "backend/admin", "backend/tests", "database",
}
STATIC_SUFFIXES = {".html", ".css", ".js", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".txt"}
MAX_RELEASE_BYTES = 128 * 1024 * 1024
MAX_RELEASE_ENTRIES = 2048


class DeployError(Exception):
    pass


def release_path(member):
    name = member.name.rstrip("/") if member.isdir() else member.name
    if any(part in {"", ".", ".."} or part.startswith(".") for part in name.split("/")):
        raise DeployError(f"Unsafe release path: {member.name!r}")
    if any(char in "\\:" or ord(char) < 32 for char in name):
        raise DeployError(f"Unsafe release path: {member.name!r}")
    path = PurePosixPath(name)
    if member.isdir() and name in RELEASE_DIRS:
        return path
    if member.type in {tarfile.REGTYPE, tarfile.AREGTYPE}:
        if name == "database/schema.sql" or name in BACKEND_FILES:
            return path
        if str(path.parent) in {"frontend", "frontend/animations", "frontend/avatars"} and path.suffix in STATIC_SUFFIXES:
            return path
    raise DeployError(f"Unexpected release entry: {member.name!r}")


def stage_release(archive, staging):
    entries = set()
    files = set()
    total_bytes = 0
    with tarfile.open(archive, mode="r|gz") as bundle:
        for member in bundle:
            path = release_path(member)
            if path in entries:
                raise DeployError(f"Duplicate release entry: {path}")
            entries.add(path)
            total_bytes += member.size
            if len(entries) > MAX_RELEASE_ENTRIES or total_bytes > MAX_RELEASE_BYTES:
                raise DeployError("Release archive exceeds the size limit")
            if member.isdir():
                continue
            if member.size <= 0:
                raise DeployError(f"Empty release file: {path}")
            target = staging.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.extractfile(member) as contents, target.open("xb") as output:
                shutil.copyfileobj(contents, output)
            files.add(path)
    missing = REQUIRED_FILES.difference(str(path) for path in files)
    if missing:
        raise DeployError("Missing release files: " + ", ".join(sorted(missing)))
    return sorted(files)


def live_path(root, relative):
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise DeployError(f"A live path is a symlink: {current}")
    return current


@contextmanager
def deployment_lock(project):
    import fcntl

    lock = project / ".wishforge-deploy.lock"
    descriptor = os.open(lock, os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeployError("A deployment is already running for this project") from None
        yield


def backup_database(database):
    folder = live_path(database.parent, Path(".wishforge-backups"))
    folder.mkdir(mode=0o700, exist_ok=True)
    if os.name == "posix" and folder.stat().st_mode & 0o077:
        raise DeployError(f"Make the backup directory private (chmod 700): {folder}")
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    descriptor, name = tempfile.mkstemp(prefix=f"wish-pool-{timestamp}-", suffix=".sqlite3", dir=folder)
    os.close(descriptor)
    backup = Path(name)
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source:
            if source.execute("SELECT 1 FROM activity WHERE id = 1").fetchone() is None:
                raise DeployError("The live database has no activity record")
            source.execute("SELECT id FROM users LIMIT 1")
            with closing(sqlite3.connect(backup)) as snapshot:
                source.backup(snapshot)
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    print(f"SQLite backup: {backup}", flush=True)
    return backup


def systemctl(action, service):
    subprocess.run(["sudo", "-n", "systemctl", action, service], check=True, timeout=60)


def health_response(url, content_type):
    request = Request(url + f"?deploy-probe={time.time_ns()}", headers={"Cache-Control": "no-cache"})
    with urlopen(request, timeout=5) as response:
        if response.status != 200 or response.headers.get_content_type() != content_type:
            raise DeployError(f"Unexpected response from {url}")
        if response.geturl() != request.full_url:
            raise DeployError(f"Unexpected redirect from {url}")
        return response.read(256 * 1024)


def check_health(service, base_url):
    for attempt in range(5):
        try:
            subprocess.run(["systemctl", "is-active", "--quiet", service], check=True, timeout=10)
            if b'id="view-home"' not in health_response(base_url, "text/html"):
                raise DeployError("Unexpected homepage contents")
            if b'id="activity-form"' not in health_response(base_url + "admin/", "text/html"):
                raise DeployError("Unexpected admin contents")
            activity = json.loads(health_response(base_url + "api/activity", "application/json"))
            if not isinstance(activity, dict) or type(activity.get("number")) is not int or "drawAt" not in activity:
                raise DeployError("Unexpected activity API response")
            return
        except (DeployError, OSError, ValueError, subprocess.SubprocessError) as error:
            if attempt == 4:
                raise DeployError(f"Health check failed: {error}") from error
            time.sleep(2)


def install_files(project, staging, originals, files, changed, created_dirs):
    for relative in files:
        target = live_path(project, relative)
        missing_dirs = []
        parent = target.parent
        while not parent.exists():
            missing_dirs.append(parent)
            parent = parent.parent
        for directory in reversed(missing_dirs):
            directory.mkdir()
            created_dirs.append(directory)

        original = None
        if target.exists():
            original = originals.joinpath(*relative.parts)
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, original)
        changed.append((target, original))
        os.replace(staging.joinpath(*relative.parts), target)


def rollback_files(changed, created_dirs):
    for target, original in reversed(changed):
        if original is None:
            target.unlink(missing_ok=True)
        else:
            os.replace(original, target)
    for directory in reversed(created_dirs):
        directory.rmdir()


def deploy(archive, project, database, service, base_url):
    workspace = Path(tempfile.mkdtemp(prefix=".wishforge-release-", dir=project))
    staging = workspace / "staged"
    originals = workspace / "original"
    keep_workspace = False
    try:
        files = stage_release(archive, staging)
        for relative in files:
            target = live_path(project, relative)
            if target.exists() and not target.is_file():
                raise DeployError(f"A release target is not a file: {target}")

        changed = []
        created_dirs = []
        systemctl("stop", service)
        start_attempted = False
        try:
            backup_database(database)
            install_files(project, staging, originals, files, changed, created_dirs)
            start_attempted = True
            systemctl("start", service)
            check_health(service, base_url)
        except BaseException as deployment_error:
            try:
                if start_attempted:
                    systemctl("stop", service)
                rollback_files(changed, created_dirs)
                systemctl("start", service)
            except BaseException as rollback_error:
                keep_workspace = True
                raise DeployError(
                    f"Deployment failed: {deployment_error}. Rollback needs attention: {rollback_error}. "
                    f"Recovery files: {workspace}. The SQLite database was not overwritten."
                ) from rollback_error
            raise DeployError(
                f"Deployment failed: {deployment_error}. Previous files were restored and a service start was requested. "
                "The SQLite database was not overwritten."
            ) from deployment_error
        print(f"Deployment is healthy at {base_url}", flush=True)
    finally:
        if not keep_workspace:
            shutil.rmtree(workspace)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--project-dir", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--public-url", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]*\.service", args.service):
        parser.error("--service must be the systemd unit name, including .service")
    url = urlsplit(args.public_url)
    if (url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment
            or not url.path.endswith("/")):
        parser.error("--public-url must be the full HTTPS site URL ending with /")

    try:
        archive = args.archive.resolve(strict=True)
        project = args.project_dir.resolve(strict=True)
        data_dir = args.data_dir.resolve(strict=True)
        database = live_path(data_dir, Path("wish-pool.sqlite3"))
        for name in ("frontend/index.html", "backend/server.py", "backend/admin/admin.html", "database/schema.sql"):
            if not live_path(project, PurePosixPath(name)).is_file():
                raise DeployError(f"The live project is missing {name}")
        if not archive.is_file() or not database.is_file():
            raise DeployError("Expected a release archive and an existing wish-pool.sqlite3")
        if any(database.is_relative_to(project / folder) for folder in ("frontend", "backend/admin")):
            raise DeployError("The live database cannot be kept in a public folder")
        with deployment_lock(project):
            deploy(archive, project, database, args.service, args.public_url)
    except (DeployError, OSError, sqlite3.Error, tarfile.TarError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
