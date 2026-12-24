#!/usr/bin/env python3
"""Install a WishForge Docker release using host-owned settings and a streamed archive."""

import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from deploy_release import backup_database, deployment_lock, live_path, stage_release


MAX_ARCHIVE_SIZE = 128 * 1024 * 1024
OPEN_URL = build_opener(ProxyHandler({})).open


class ReleaseError(Exception):
    pass


def docker(*arguments, timeout=30):
    completed = subprocess.run(
        ["docker", "--host", "unix:///var/run/docker.sock", *arguments],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=timeout,
    )
    return completed.stdout.decode("utf-8").strip()


def inspect_container(target):
    rows = json.loads(docker("container", "inspect", target))
    if len(rows) != 1:
        raise ReleaseError("Expected exactly one container")
    return rows[0]


def settings(config_path):
    info = config_path.stat()
    if config_path.is_symlink() or not config_path.is_file() or info.st_uid != 0 or info.st_mode & 0o022:
        raise ReleaseError("Deployment configuration must be a root-owned file")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    required = {"container", "data_dir", "public_url"}
    if not isinstance(config, dict) or not required.issubset(config) or config.keys() - required - {"port"}:
        raise ReleaseError("Invalid configuration keys")
    container = config["container"]
    if not isinstance(container, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,49}", container):
        raise ReleaseError("Invalid container name")
    port = config.get("port", 8775)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ReleaseError("Invalid port")
    data_dir = Path(config["data_dir"])
    if not data_dir.is_absolute():
        raise ReleaseError("Data directory must be absolute")
    data_dir = data_dir.resolve(strict=True)
    if any(ord(char) < 32 or char in ',"' for char in str(data_dir)):
        raise ReleaseError("Data directory contains unsupported characters")
    database = live_path(data_dir, Path("wish-pool.sqlite3"))
    if not database.is_file():
        raise ReleaseError("Existing SQLite database is required")
    url = urlsplit(config["public_url"])
    authority = url.netloc.lower()
    if (url.scheme != "https" or url.query or url.fragment or url.port == 0
            or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]+)?", authority)
            or not re.fullmatch(r"/(?:[A-Za-z0-9_-]+/)*", url.path)):
        raise ReleaseError("Expected an HTTPS site URL ending in a slash")
    if url.port == 443:
        authority = url.hostname
    origin = "https://" + authority
    base_path = url.path.rstrip("/")
    return container, database, origin, base_path, port


def read_archive(source, target):
    digest = hashlib.sha256()
    size = 0
    with target.open("xb") as output:
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_ARCHIVE_SIZE:
                raise ReleaseError("Release archive exceeds the upload limit")
            output.write(chunk)
            digest.update(chunk)
    return digest.hexdigest()


def preflight(container, database, port):
    previous = inspect_container(container)
    mount_list = previous["Mounts"]
    mode = previous["HostConfig"]["NetworkMode"]
    if not previous["State"]["Running"] or previous["State"]["Paused"] or len(mount_list) != 1:
        raise ReleaseError("Existing container is not running with one data mount")
    mount = mount_list[0]
    if mount["Type"] != "bind" or not mount["RW"] or Path(mount["Source"]).resolve() != database.parent:
        raise ReleaseError("Container data mount does not match the deployment configuration")
    if mode in {"bridge", "default"}:
        ports = previous["NetworkSettings"].get("Ports") or {}
        bindings = ports.get(f"{port}/tcp") or []
        if mount["Destination"] != "/app/database" or not any(row.get("HostPort") == str(port) for row in bindings):
            raise ReleaseError("Unsupported legacy container data or port mapping")
    elif mode == "host":
        if mount["Destination"] != "/data" or (previous["Config"].get("Labels") or {}).get("io.wishforge.deployment") != "managed":
            raise ReleaseError("Unsupported host-network container")
    else:
        raise ReleaseError("Unsupported Docker network mode")
    policy = previous["HostConfig"]["RestartPolicy"]["Name"] or "no"
    if policy not in {"no", "unless-stopped"}:
        raise ReleaseError("Unsupported container restart policy")
    return previous["Id"], policy


def probe(url, content_type, host=None):
    headers = {"Cache-Control": "no-cache"}
    if host:
        headers["Host"] = host
    request = Request(url + f"?deploy-probe={time.time_ns()}", headers=headers)
    with OPEN_URL(request, timeout=5) as response:
        if response.geturl() != request.full_url or response.status != 200 or response.headers.get_content_type() != content_type:
            raise ReleaseError("Unexpected health-check response")
        return response.read(256 * 1024)


def check_health(container, candidate, origin, base_path, port, marker):
    for attempt in range(5):
        try:
            current = inspect_container(container)
            if current["Id"] != candidate or not current["State"]["Running"]:
                raise ReleaseError("Replacement container is not active")
            local = f"http://127.0.0.1:{port}{base_path}/"
            public = f"{origin}{base_path}/"
            host = urlsplit(origin).netloc
            for endpoint, peer in ((local, host), (public, None)):
                if probe(endpoint + "wishforge-release.txt", "text/plain", peer).strip() != marker.encode("ascii"):
                    raise ReleaseError("Active release does not match the deployment")
                if b'id="view-home"' not in probe(endpoint, "text/html", peer):
                    raise ReleaseError("Homepage is unavailable")
                if b'id="activity-form"' not in probe(endpoint + "admin/", "text/html", peer):
                    raise ReleaseError("Administrator page is unavailable")
                activity = json.loads(probe(endpoint + "api/activity", "application/json", peer))
                if not isinstance(activity, dict) or type(activity.get("number")) is not int or "drawAt" not in activity:
                    raise ReleaseError("Activity endpoint is unavailable")
            return
        except (ReleaseError, OSError, ValueError, subprocess.SubprocessError):
            if attempt == 4:
                raise ReleaseError("Replacement did not pass health checks") from None
            time.sleep(2)


def rollback(previous, candidate, container):
    if inspect_container(candidate)["State"]["Running"]:
        docker("stop", candidate)
    docker("rm", candidate)
    original = inspect_container(previous)
    if original["Name"] != f"/{container}":
        docker("rename", previous, container)
    if not original["State"]["Running"]:
        docker("start", previous)
    if not inspect_container(previous)["State"]["Running"]:
        raise ReleaseError("Previous container did not restart")


def create_candidate(name, database, image, policy, origin, base_path, port):
    try:
        candidate = docker(
            "create", "--name", name, "--network", "host", "--restart", policy, "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--label", "io.wishforge.deployment=managed",
            "--mount", f"type=bind,src={database.parent},dst=/data", image,
            "--port", str(port), "--data-dir", "/data", "--public-origin", origin, "--base-path", base_path or "/",
        )
        if not re.fullmatch(r"[0-9a-f]{64}", candidate):
            raise ReleaseError("Docker did not return the replacement container ID")
        return candidate
    except BaseException:
        try:
            docker("rm", name)
        except (OSError, subprocess.SubprocessError):
            pass
        raise


def deploy(container, database, origin, base_path, port, source):
    with deployment_lock(database.parent), tempfile.TemporaryDirectory(prefix="wishforge-deploy-") as temporary:
        work = Path(temporary)
        archive = work / "release.tar.gz"
        revision = read_archive(source, archive)
        staging = work / "app"
        stage_release(archive, staging)
        dockerfile = staging / "backend" / "Dockerfile"
        if not dockerfile.is_file():
            raise ReleaseError("Missing Dockerfile in deployment archive")
        (staging / "frontend" / "wishforge-release.txt").write_text(revision + "\n", encoding="ascii")
        previous, policy = preflight(container, database, port)
        print("Building the release image.", flush=True)
        image = "wishforge-release:" + revision[:32]
        docker("build", "--network", "none", "-f", str(dockerfile), "-t", image, str(staging), timeout=240)
        current, _ = preflight(container, database, port)
        if current != previous:
            raise ReleaseError("Existing container changed before rollout")
        candidate = create_candidate(work.name, database, image, policy, origin, base_path, port)
        print("Replacing the container and checking the release.", flush=True)
        try:
            docker("stop", previous)
            with redirect_stdout(io.StringIO()):
                backup_database(database)
            docker("rename", previous, f"{container}-previous-{previous[:12]}")
            docker("rename", candidate, container)
            docker("start", candidate)
            check_health(container, candidate, origin, base_path, port, revision)
        except BaseException:
            try:
                rollback(previous, candidate, container)
            except Exception:
                raise ReleaseError("Deployment and rollback failed. Check the containers on the server.") from None
            raise ReleaseError("Deployment failed. The previous container was restored.") from None
    print("Deployment passed local and public health checks.", flush=True)


def abort_deployment(_signum, _frame):
    raise ReleaseError("Deployment was interrupted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    for sig in (signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)):
        signal.signal(sig, abort_deployment)
    try:
        deploy(*settings(args.config), sys.stdin.buffer)
    except ReleaseError as error:
        print(error, file=sys.stderr)
        return 1
    except Exception:
        print("Deployment aborted before rollout. Check the configuration, archive and Docker on the server.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
