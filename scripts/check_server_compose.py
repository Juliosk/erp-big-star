"""Render Compose in memory; verify private binds and existing volume identities without secrets."""

import json
import subprocess
from typing import Any


def config(files: tuple[str, ...]) -> dict[str, Any]:
    command = ["docker", "compose"]
    for path in files:
        command += ["-f", path]
    result = subprocess.run(
        [*command, "config", "--format", "json"], capture_output=True, check=False, timeout=30
    )
    if result.returncode:
        raise RuntimeError("Compose profile validation failed; check private server configuration.")
    value: dict[str, Any] = json.loads(result.stdout)
    return value


def main() -> None:
    base = config(("docker-compose.yml",))
    profile = config(("docker-compose.yml", "deploy/compose.server.yaml"))
    if base["name"] != profile["name"] or base["volumes"] != profile["volumes"]:
        raise RuntimeError("Server profile must preserve project and volume identities.")
    for name in ("postgres", "rabbitmq", "redis", "minio"):
        before, after = base["services"][name], profile["services"][name]
        if before.get("volumes") != after.get("volumes"):
            raise RuntimeError("Server profile changed a storage attachment.")
        ports = after["ports"]
        if len(ports) != len(before["ports"]) or any(
            p.get("host_ip") != "127.0.0.1" for p in ports
        ):
            raise RuntimeError("Infrastructure ports must be exclusively loopback-bound.")
    print("Server Compose profile validated: private ports and existing volumes preserved.")


if __name__ == "__main__":
    main()
