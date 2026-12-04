#!/usr/bin/env python3
"""Write a first-boot cloud-init configuration to stdout for a fresh microscope Pi."""

import argparse
import base64
import json
from pathlib import Path
import re
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", required=True, help="new administrator account on the Pi")
    parser.add_argument("--public-key", required=True, type=Path, help="your OpenSSH .pub file")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", args.user) or args.user == "root":
        parser.error("choose a regular lowercase account name for the new Pi")

    lines = args.public_key.read_text().strip().splitlines()
    fields = lines[0].split() if len(lines) == 1 else []
    if len(fields) < 2 or not fields[0].startswith(("ssh-", "ecdsa-", "sk-")):
        parser.error("supply one OpenSSH public key")
    key = " ".join(fields[:2])
    check = subprocess.run(["ssh-keygen", "-lf", "-"], input=key + "\n",
                           text=True, capture_output=True)
    if check.returncode:
        parser.error("ssh-keygen could not validate the public key")

    recorder = Path(__file__).resolve().parents[1] / "pi" / "microscope-capture"
    payload = base64.b64encode(recorder.read_bytes()).decode("ascii")
    print("#cloud-config")
    print(f"""hostname: pi-motic
manage_etc_hosts: true
timezone: Europe/Paris
users:
  - name: {json.dumps(args.user)}
    groups: [adm, audio, dialout, gpio, i2c, input, netdev, plugdev, render, spi, sudo, video]
    shell: /bin/bash
    lock_passwd: true
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    ssh_authorized_keys:
      - {json.dumps(key)}
enable_ssh: true
ssh_pwauth: false
write_files:
  - path: /usr/local/bin/microscope-capture
    owner: root:root
    permissions: '0755'
    encoding: b64
    content: {payload}""")


if __name__ == "__main__":
    main()
