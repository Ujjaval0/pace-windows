"""Cross-platform private IPv4 discovery and free TCP port selection."""
from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import sys

PRIVATE_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)

_VIRTUAL_RE = re.compile(
    r"(?:wsl|hyper-v|vethernet|docker|vmware|vmnet|virtualbox|vbox|"
    r"\btap\b|\btun\b|vpn|tailscale|wireguard|zerotier|hamachi|"
    r"npcap|loopback|bluetooth|teredo|isatap)",
    re.IGNORECASE,
)

_IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_IPCONFIG_ADDR_RE = re.compile(r"ipv4[^:\r\n]*:\s*(\d{1,3}(?:\.\d{1,3}){3})", re.IGNORECASE)
_IFCONFIG_IFACE_RE = re.compile(r"^([A-Za-z0-9_.-]+):")
_IFCONFIG_INET_RE = re.compile(r"\binet\s+(?:addr:)?(\d{1,3}(?:\.\d{1,3}){3})\b")


def is_private_ipv4(ip: str) -> bool:
    """Return True if *ip* is an RFC 1918 private IPv4 address (not loopback/APIPA)."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_link_local:
        return False
    return any(addr in net for net in PRIVATE_NETS)


def is_virtual_adapter(label: str) -> bool:
    """Return True if the adapter label looks like a virtual, container, or VPN interface."""
    return bool(_VIRTUAL_RE.search(label or ""))


def get_default_route_ip() -> str | None:
    """Determine the local IPv4 used for the default route via a non-sending UDP probe."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            # TEST-NET-1 (RFC 5737): connect() on UDP never sends packets.
            sock.connect(("192.0.2.1", 80))
            ip = sock.getsockname()[0]
            return ip if is_private_ipv4(ip) else None
    except OSError:
        return None


def _clean_windows_label(header: str) -> str:
    label = header.strip().rstrip(":").strip()
    for prefix in (
        "Wireless LAN adapter ",
        "Ethernet adapter ",
        "PPP adapter ",
        "Unknown adapter ",
    ):
        if label.startswith(prefix):
            return label[len(prefix):].strip()
    return label


def _parse_ipconfig(text: str) -> list[tuple[str, str]]:
    """Parse Windows `ipconfig` output into (adapter_label, ipv4) tuples."""
    results: list[tuple[str, str]] = []
    current_label = ""
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace() and line.rstrip().endswith(":"):
            current_label = _clean_windows_label(line)
            continue
        match = _IPCONFIG_ADDR_RE.search(line)
        if match and current_label:
            results.append((current_label, match.group(1)))
    return results


def _parse_ip_addr(text: str) -> list[tuple[str, str]]:
    """Parse POSIX `ip -4 addr` output into (interface, ipv4) tuples."""
    results: list[tuple[str, str]] = []
    current_iface = ""
    for line in text.splitlines():
        hdr = re.match(r"^\d+:\s+([^:@\s]+)", line)
        if hdr:
            current_iface = hdr.group(1)
            continue
        match = _IFCONFIG_INET_RE.search(line)
        if match and current_iface:
            results.append((current_iface, match.group(1)))
    return results


def _parse_ifconfig(text: str) -> list[tuple[str, str]]:
    """Parse POSIX `ifconfig` output into (interface, ipv4) tuples."""
    results: list[tuple[str, str]] = []
    current_iface = ""
    for line in text.splitlines():
        if line and not line[0].isspace():
            hdr = _IFCONFIG_IFACE_RE.match(line)
            current_iface = hdr.group(1) if hdr else ""
        match = _IFCONFIG_INET_RE.search(line)
        if match and current_iface:
            results.append((current_iface, match.group(1)))
    return results


def _discover_adapters() -> list[tuple[str, str]]:
    """Gather (label, ipv4) candidates from the OS and socket hostname resolution."""
    adapters: list[tuple[str, str]] = []
    if sys.platform == "win32":
        try:
            kwargs: dict = {
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "timeout": 5,
            }
            if hasattr(subprocess, "CREATE_NO_WINDOW"):
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            out = subprocess.check_output(["ipconfig"], **kwargs)
            adapters.extend(_parse_ipconfig(out))
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        for cmd, parser in (
            (["ip", "-4", "addr"], _parse_ip_addr),
            (["ifconfig"], _parse_ifconfig),
        ):
            try:
                out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=5)
                parsed = parser(out)
                if parsed:
                    adapters.extend(parsed)
                    break
            except (OSError, subprocess.SubprocessError):
                continue

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if _IPV4_RE.fullmatch(ip):
                adapters.append(("Network", ip))
    except OSError:
        pass

    return adapters


def _adapter_priority(entry: dict) -> tuple[int, int, str]:
    label = entry["label"].lower()
    is_pref = 0 if entry["preferred"] else 1
    if any(tok in label for tok in ("wi-fi", "wifi", "wireless", "wlan", "en0")):
        kind = 0
    elif "ethernet" in label or label.startswith("eth") or label.startswith("en"):
        kind = 1
    else:
        kind = 2
    return (is_pref, kind, label)


def list_private_ipv4() -> list[dict]:
    """Return usable private IPv4 addresses sorted with the preferred default-route IP first.

    Each item is ``{'ip': str, 'label': str, 'preferred': bool}``.
    Filters loopback (127.*), APIPA (169.254.*), non-private addresses, and virtual/VPN NICs.
    """
    raw = _discover_adapters()
    virtual_ips = {ip for label, ip in raw if is_virtual_adapter(label)}
    default_ip = get_default_route_ip()

    seen: dict[str, dict] = {}
    for label, ip in raw:
        if not is_private_ipv4(ip) or is_virtual_adapter(label):
            continue
        if ip in seen:
            # Prefer a specific adapter name over the generic hostname fallback.
            if seen[ip]["label"] == "Network" and label != "Network":
                seen[ip]["label"] = label
            continue
        seen[ip] = {
            "ip": ip,
            "label": label or "Network",
            "preferred": False,
        }

    if default_ip and is_private_ipv4(default_ip):
        if default_ip in seen:
            seen[default_ip]["preferred"] = True
        elif default_ip not in virtual_ips:
            seen[default_ip] = {
                "ip": default_ip,
                "label": "Default route",
                "preferred": True,
            }

    entries = list(seen.values())
    entries.sort(key=_adapter_priority)
    if entries and not any(e["preferred"] for e in entries):
        entries[0]["preferred"] = True
    return entries


def find_free_port(host: str, preferred: int = 8770, attempts: int = 10) -> int:
    """Find an available TCP port on *host*, trying *preferred* through *preferred + attempts - 1*.

    Falls back to an OS-assigned ephemeral port (``0``) if all preferred ports are busy.
    """
    for offset in range(max(1, attempts)):
        port = preferred + offset
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind((host, port))
                return int(sock.getsockname()[1])
        except OSError:
            continue

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])
