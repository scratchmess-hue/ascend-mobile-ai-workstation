#!/data/user/0/com.vscodroid/files/usr/bin/python3
"""HiDevLab Ascend NPU CLI and OpenSSH ProxyCommand helper for VSCodroid."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import pty
import re
import select
import subprocess
import sys
import termios
import time
from pathlib import Path
from typing import Any

GATEWAY_PREFIX = (
    "https://hidevlab.huawei.com/hidevlabgatewayservice/"
    "com.huawei.ipd.hicomputing.lab:hidevlabservice"
)
SESSION_PATH = Path.home() / ".vscodroid" / "hidevlab_session.json"
SSH_DIR = Path.home() / ".ssh"
KNOWN_HOSTS_PATH = SSH_DIR / "known_hosts"
SSH_CONFIG_PATH = SSH_DIR / "config"
PUBKEY_PATH = SSH_DIR / "id_ed25519.pub"

ENV_ALIASES = {
    "ascend-pytorch": "2133529676024963072",
    "Ascend_PyTorch": "2133529676024963072",
    "pytorch": "2133529676024963072",
    "ascend-a2-agent": "2130718121310867456",
    "Agent_A2_torch": "2130718121310867456",
}
DEFAULT_ENV_ID = "2133529676024963072"


def load_session() -> dict[str, Any]:
    """Load saved HiDevLab cookies and metadata."""
    if not SESSION_PATH.exists():
        raise RuntimeError(
            f"Session file missing at {SESSION_PATH}. Sign in via HiDevLab PC Browser first."
        )
    return json.loads(SESSION_PATH.read_text(encoding="utf-8"))


def save_session(data: dict[str, Any]) -> None:
    """Persist HiDevLab session data with owner-only permissions."""
    SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    SESSION_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(SESSION_PATH, 0o600)


class HiDevLabClient:
    """Thin curl-backed client for authenticated HiDevLab WebIDE endpoints."""

    def __init__(self) -> None:
        self.session = load_session()
        cookies = self.session.get("cookies", [])
        self.cookie_hdr = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        self.csrf_token = ""

    def _curl(
        self,
        path: str,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        include_headers: bool = False,
    ) -> tuple[str, str]:
        cmd = [
            "curl",
            "-sS",
            "--http1.1",
            "--compressed",
            "--retry",
            "2",
            "-m",
            "60",
            "-H",
            f"Cookie: {self.cookie_hdr}",
            "-H",
            "Accept: application/json, text/plain, */*",
            "-H",
            "Referer: https://hidevlab.huawei.com/online-develop",
            "-H",
            "Origin: https://hidevlab.huawei.com",
            "-A",
            "Mozilla/5.0",
        ]
        if include_headers:
            cmd.append("-i")
        if self.csrf_token:
            cmd += ["-H", f"x-csrf-token: {self.csrf_token}"]
        if payload is not None:
            cmd += [
                "-X",
                method,
                "-H",
                "Content-Type: application/json",
                "-d",
                json.dumps(payload),
            ]
        elif method != "GET":
            cmd += ["-X", method]
        cmd.append(GATEWAY_PREFIX + path)
        last_res: subprocess.CompletedProcess[str] | None = None
        for attempt in range(3):
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            last_res = res
            if res.returncode == 0:
                return res.stdout, res.stderr
            if res.returncode in (28, 35, 56) and attempt < 2:
                time.sleep(2 * (attempt + 1))
                continue
            break
        assert last_res is not None
        raise RuntimeError(f"curl failed ({last_res.returncode}): {last_res.stderr.strip()}")

    def refresh_csrf(self) -> str:
        """Fetch a fresh x-csrf-token header and verify login session."""
        raw, _ = self._curl("/hidevlabservice/hwaccount/getUserInfo", include_headers=True)
        m = re.search(r"^x-csrf-token:\s*(\S+)", raw, re.I | re.M)
        if not m:
            raise RuntimeError(
                "Missing x-csrf-token; HiDevLab session may have expired. Re-login via PC Browser."
            )
        self.csrf_token = m.group(1)
        body_idx = raw.rfind("\r\n\r\n")
        if body_idx == -1:
            body_idx = raw.rfind("\n\n")
        if body_idx != -1:
            body = raw[body_idx:].strip()
            if body.startswith("{"):
                info = json.loads(body)
                if info.get("code") != 200 or not info.get("data"):
                    raise RuntimeError("HiDevLab session is not authenticated; re-login required.")
        return self.csrf_token

    def api(
        self, path: str, method: str = "GET", payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Execute an authenticated HiDevLab API call."""
        if not self.csrf_token:
            self.refresh_csrf()
        out, _ = self._curl(path, method=method, payload=payload)
        data = json.loads(out)
        if data.get("httpCode") == 412:
            self.refresh_csrf()
            out, _ = self._curl(path, method=method, payload=payload)
            data = json.loads(out)
        return data

    def list_envs(self) -> list[dict[str, Any]]:
        """Return all environments for the signed-in account."""
        res = self.api("/hidevlabservice/webIde/listDevEnv")
        return res.get("data") or []

    def resolve_env_id(self, name_or_id: str | None) -> str:
        """Resolve an alias, devEnvName, or numeric ID to an environment ID."""
        if not name_or_id:
            return DEFAULT_ENV_ID
        if name_or_id in ENV_ALIASES:
            return ENV_ALIASES[name_or_id]
        if name_or_id.isdigit():
            return name_or_id
        for env in self.list_envs():
            if env.get("devEnvName") == name_or_id or env.get("id") == name_or_id:
                return str(env["id"])
        raise RuntimeError(f"Unknown HiDevLab environment: {name_or_id}")

    def query_status(self, env_id: str) -> dict[str, Any]:
        """Query live status of a single environment."""
        res = self.api(
            "/hidevlabservice/multipleIde/batchQueryStatus",
            method="POST",
            payload={"devEnvIds": [env_id]},
        )
        items = res.get("data") or []
        if not items:
            raise RuntimeError(f"No status returned for environment {env_id}")
        return items[0]

    def ensure_running(self, env_id: str, wait: bool = True) -> dict[str, Any]:
        """Start an environment if stopped and optionally wait until running."""
        info = self.query_status(env_id)
        if info.get("status") == "running":
            return info
        if info.get("status") == "stopped":
            print(f"[hidevlab] Starting environment {env_id}...", file=sys.stderr, flush=True)
            self.api(f"/hidevlabservice/webIde/connect/{env_id}", method="POST", payload={})
        if not wait:
            return self.query_status(env_id)
        deadline = time.time() + 240
        while time.time() < deadline:
            info = self.query_status(env_id)
            st = info.get("status")
            if st == "running":
                return info
            if st in ("exception", "start_exception"):
                raise RuntimeError(
                    f"Environment {env_id} failed to start: {info.get('exceptionDesc') or st}"
                )
            time.sleep(3)
        raise RuntimeError(f"Timed out waiting for environment {env_id} to start")

    def get_ssh_details(self, env_id: str) -> tuple[str, str, str, str]:
        """Return (jump_user_token, jump_host, jump_port, target_host) for an active env."""
        res = self.api(f"/hidevlabservice/webIde/querySshConnection/{env_id}")
        cmd_str = res.get("data") or ""
        parts = cmd_str.split()
        if len(parts) < 4 or parts[0] != "ssh" or parts[1] != "-J":
            raise RuntimeError(f"Unexpected SSH connection format: {cmd_str!r}")
        jump, target = parts[2], parts[3]
        j_user_token, j_host_port = jump.rsplit("@", 1)
        j_host, j_port = j_host_port.rsplit(":", 1)
        target_host = target.split("@", 1)[-1]
        return j_user_token, j_host, j_port, target_host

    def get_ssh_password(self, env_id: str) -> str:
        """Fetch the container's current SSH root password."""
        res = self.api(f"/hidevlabservice/webIde/querySshPassword/{env_id}")
        return str(res.get("data") or "")


def _proxy_cmd_str(j_user_token: str, j_host: str, j_port: str) -> str:
    return (
        f"ssh -o StrictHostKeyChecking=accept-new "
        f"-o UserKnownHostsFile={KNOWN_HOSTS_PATH} "
        f"-p {j_port} -l {j_user_token} -W %h:%p {j_host}"
    )


def ensure_key_authorized(
    client: HiDevLabClient, env_id: str, j_user_token: str, j_host: str, j_port: str, target_host: str
) -> None:
    """Install local id_ed25519.pub on the remote container if key auth is rejected."""
    if not PUBKEY_PATH.exists():
        return
    proxy = _proxy_cmd_str(j_user_token, j_host, j_port)
    probe = subprocess.run(
        [
            "ssh",
            "-F",
            str(SSH_CONFIG_PATH),
            "-o",
            "BatchMode=yes",
            "-o",
            f"UserKnownHostsFile={KNOWN_HOSTS_PATH}",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=15",
            "-o",
            f"ProxyCommand={proxy}",
            f"root@{target_host}",
            "true",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode == 0:
        return

    print("[hidevlab] Authorizing device SSH key on container...", file=sys.stderr, flush=True)
    pwd = client.get_ssh_password(env_id)
    pubkey = PUBKEY_PATH.read_text(encoding="utf-8").strip()
    install_cmd = (
        f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
        f"(grep -qxF '{pubkey}' ~/.ssh/authorized_keys 2>/dev/null || echo '{pubkey}' >> ~/.ssh/authorized_keys) && "
        f"chmod 600 ~/.ssh/authorized_keys && "
        f"echo '{pubkey}' > /workspace/.device_ssh_pubkey"
    )
    master, slave = pty.openpty()

    def _ctty() -> None:
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

    proc = subprocess.Popen(
        [
            "ssh",
            "-F",
            str(SSH_CONFIG_PATH),
            "-o",
            f"UserKnownHostsFile={KNOWN_HOSTS_PATH}",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=15",
            "-o",
            f"ProxyCommand={proxy}",
            f"root@{target_host}",
            install_cmd,
        ],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        preexec_fn=_ctty,
        close_fds=True,
    )
    os.close(slave)
    buf = b""
    sent = False
    deadline = time.time() + 30
    while time.time() < deadline:
        r, _, _ = select.select([master], [], [], 0.5)
        if master in r:
            try:
                chunk = os.read(master, 4096)
                if not chunk:
                    break
                buf += chunk
                if not sent and b"password:" in buf.lower():
                    os.write(master, (pwd + "\n").encode())
                    sent = True
            except OSError:
                break
        if proc.poll() is not None:
            break
    os.close(master)
    rc = proc.wait(timeout=5)
    if rc != 0:
        raise RuntimeError(f"Failed to install SSH key (rc={rc}): {buf.decode(errors='replace')}")


def cmd_status(client: HiDevLabClient) -> None:
    envs = client.list_envs()
    if not envs:
        print("No environments found.")
        return
    first = envs[0]
    print(
        f"Card-Hours: {first.get('usableTime')} / {first.get('totalUsableTime')} available "
        f"({first.get('usedTime')} used)"
    )
    for e in envs:
        print(
            f"- {e['devEnvName']} (id={e['id']}): status={e['status']} | {e.get('devEnvDesc')}"
        )


def cmd_proxy(client: HiDevLabClient, env_id: str) -> None:
    """OpenSSH ProxyCommand entrypoint: execs jump ssh -W <live_ip>:22."""
    cache = client.session.setdefault("jump_cache", {}).get(env_id)
    now = time.time()
    if cache and (now - cache.get("ts", 0)) < 180:
        j_user_token = cache["j_user_token"]
        j_host = cache["j_host"]
        j_port = cache["j_port"]
        target_host = cache["target_host"]
    else:
        if client.session.get("csrf_token"):
            client.csrf_token = client.session["csrf_token"]
        try:
            j_user_token, j_host, j_port, target_host = client.get_ssh_details(env_id)
        except Exception:
            client.ensure_running(env_id, wait=True)
            j_user_token, j_host, j_port, target_host = client.get_ssh_details(env_id)
        client.session["csrf_token"] = client.csrf_token
        client.session.setdefault("jump_cache", {})[env_id] = {
            "ts": now,
            "j_user_token": j_user_token,
            "j_host": j_host,
            "j_port": j_port,
            "target_host": target_host,
        }
        save_session(client.session)

    os.execvp(
        "ssh",
        [
            "ssh",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"UserKnownHostsFile={KNOWN_HOSTS_PATH}",
            "-o",
            "ConnectTimeout=30",
            "-p",
            j_port,
            "-l",
            j_user_token,
            "-W",
            f"{target_host}:22",
            j_host,
        ],
    )


def cmd_ssh(client: HiDevLabClient, env_id: str, remote_args: list[str]) -> int:
    client.ensure_running(env_id, wait=True)
    j_user_token, j_host, j_port, target_host = client.get_ssh_details(env_id)
    proxy = _proxy_cmd_str(j_user_token, j_host, j_port)
    cmd = [
        "ssh",
        "-F",
        str(SSH_CONFIG_PATH),
        "-o",
        f"UserKnownHostsFile={KNOWN_HOSTS_PATH}",
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=30",
        "-o",
        f"ProxyCommand={proxy}",
        f"root@{target_host}",
        *remote_args,
    ]
    rc = subprocess.run(cmd, check=False).returncode
    if rc == 255:
        ensure_key_authorized(client, env_id, j_user_token, j_host, j_port, target_host)
        rc = subprocess.run(cmd, check=False).returncode
    return rc


def main() -> int:
    parser = argparse.ArgumentParser(description="HiDevLab Ascend NPU controller & SSH helper")
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("status", help="Show HiDevLab environments and card-hour quota")

    p_start = sub.add_parser("start", help="Boot an environment")
    p_start.add_argument("env", nargs="?", default=DEFAULT_ENV_ID)

    p_stop = sub.add_parser("stop", help="Stop an environment to save card-hours")
    p_stop.add_argument("env", nargs="?", default=DEFAULT_ENV_ID)

    p_proxy = sub.add_parser("proxy", help="OpenSSH ProxyCommand bridge")
    p_proxy.add_argument("env", nargs="?", default=DEFAULT_ENV_ID)

    p_ssh = sub.add_parser("ssh", help="Connect or run command over SSH")
    p_ssh.add_argument("-e", "--env", default=DEFAULT_ENV_ID, help="Environment alias, name, or ID")
    p_ssh.add_argument("cmd", nargs=argparse.REMAINDER)

    p_check = sub.add_parser("check", help="Verify NPU, CANN, and torch_npu on remote env")
    p_check.add_argument("env", nargs="?", default=DEFAULT_ENV_ID)

    args = parser.parse_args()
    client = HiDevLabClient()

    if args.action == "status":
        cmd_status(client)
        return 0
    if args.action == "start":
        info = client.ensure_running(client.resolve_env_id(args.env), wait=True)
        print(f"Running: {info.get('devEnvName')} ({info.get('osIp')})")
        return 0
    if args.action == "stop":
        eid = client.resolve_env_id(args.env)
        res = client.api(f"/hidevlabservice/webIde/stop/{eid}", method="POST", payload={})
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if args.action == "proxy":
        cmd_proxy(client, client.resolve_env_id(args.env))
        return 0
    if args.action == "ssh":
        eid = client.resolve_env_id(args.env)
        remote_cmd = args.cmd
        if remote_cmd and remote_cmd[0] == "--":
            remote_cmd = remote_cmd[1:]
        return cmd_ssh(client, eid, remote_cmd)
    if args.action == "check":
        eid = client.resolve_env_id(args.env)
        script = (
            "bash -lc '"
            "export PATH=/usr/local/python3.12.15/bin:$PATH; "
            "npu-smi info -l && "
            "python3 -c \"import sys, torch, torch_npu; "
            "print(\\\"Python:\\\", sys.version.split()[0], \\\"(\\\" + sys.executable + \\\")\\\"); "
            "print(\\\"torch:\\\", torch.__version__, \\\"torch_npu:\\\", torch_npu.__version__); "
            "print(\\\"npu_available:\\\", torch_npu.npu.is_available(), \\\"count:\\\", torch_npu.npu.device_count()); "
            "print(\\\"device:\\\", torch_npu.npu.get_device_name(0)); "
            "x = torch.randn(4, 4, device=\\\"npu:0\\\"); "
            "print(\\\"matmul_sum:\\\", float((x @ x.T).sum().cpu()))\"'"
        )
        return cmd_ssh(client, eid, [script])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
