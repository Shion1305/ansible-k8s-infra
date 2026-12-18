"""Remove the retired Pi's exact WireGuard prefix without restarting the tunnel."""

import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

PREFIX = "10.130.5.68/32"


def retired_peer(config):
    sections = re.split(r"(?m)(?=^[ \t]*\[)", config)
    matches = []
    for index, section in enumerate(sections):
        if not re.match(r"^[ \t]*\[Peer\]", section, re.IGNORECASE):
            continue
        allowed = re.findall(r"(?im)^[ \t]*AllowedIPs[ \t]*=[ \t]*([^\n]+)", section)
        prefixes = [part.strip() for line in allowed for part in line.split(",")]
        if PREFIX in prefixes:
            keys = re.findall(r"(?im)^[ \t]*PublicKey[ \t]*=[ \t]*(\S+)", section)
            if prefixes != [PREFIX] or len(keys) != 1:
                raise ValueError("Refusing to remove a peer with ambiguous prefixes or keys")
            matches.append((index, keys[0]))
    if len(matches) > 1:
        raise ValueError("Multiple configured peers claim the retired prefix")
    if not matches:
        return config, None
    index, key = matches[0]
    del sections[index]
    return "".join(sections), key


def replace_config(path, expected, updated):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(updated.encode())
            stream.flush()
            os.fsync(stream.fileno())
            if path.read_bytes() != expected.encode():
                raise ValueError("WireGuard configuration changed during the operation")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("interface", choices=["wg0"])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = Path(f"/etc/wireguard/{args.interface}.conf")
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or (metadata.st_uid, metadata.st_gid, stat.S_IMODE(metadata.st_mode)) != (0, 0, 0o600):
        raise ValueError("Expected a root-owned regular WireGuard configuration with mode 0600")
    original = path.read_bytes().decode()
    updated, configured_key = retired_peer(original)
    allowed_ips = subprocess.check_output(["wg", "show", args.interface, "allowed-ips"], text=True)
    peers = {key: prefixes.replace(",", " ").split() for key, prefixes in (line.split("\t", 1) for line in allowed_ips.splitlines())}
    live_keys = [key for key, prefixes in peers.items() if PREFIX in prefixes]
    if len(live_keys) > 1:
        raise ValueError("Multiple live peers claim the retired prefix")
    live_key = live_keys[0] if live_keys else None
    if live_key and (peers[live_key] != [PREFIX] or (configured_key and configured_key != live_key)):
        raise ValueError("Live WireGuard peer does not match the configured retirement target")
    if configured_key in peers and configured_key != live_key:
        raise ValueError("Configured retirement target has unexpected live prefixes")
    if not configured_key and not live_key:
        print("already absent")
        return
    if args.check:
        print("change needed")
        return
    if configured_key:
        replace_config(path, original, updated)
    if live_key:
        subprocess.run(["wg", "set", args.interface, "peer", live_key, "remove"], check=True, capture_output=True)
    print("removed")


if __name__ == "__main__":
    main()
