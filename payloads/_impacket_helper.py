#!/usr/bin/env python3
"""Resolve impacket tools across installs.

Debian's python3-impacket ships a few tools as /usr/bin/impacket-<name>
(wmiexec, secretsdump, ...) but most example scripts (GetUserSPNs, psexec,
ntlmrelayx, smbserver, GetNPUsers) ONLY under
/usr/share/doc/python3-impacket/examples/<name>.py, which are not executable and
must be run via python3. Upstream pip installs them as <name>.py on PATH.
resolve_impacket() returns a command-list prefix to run a tool, or None.
"""
import os
import shutil

_EXAMPLE_DIRS = (
    "/usr/share/doc/python3-impacket/examples",
    "/usr/share/doc/impacket/examples",
    "/usr/local/share/doc/python3-impacket/examples",
)


def resolve_impacket(name):
    """name is the script stem, e.g. 'GetUserSPNs', 'ntlmrelayx', 'psexec'."""
    stem = name[:-3] if name.endswith(".py") else name
    for binname in (f"impacket-{stem}", f"{stem}.py", stem):
        found = shutil.which(binname)
        if found:
            return [found]
    for d in _EXAMPLE_DIRS:
        cand = os.path.join(d, f"{stem}.py")
        if os.path.isfile(cand):
            return ["python3", cand]
    return None


def impacket_available(name="GetUserSPNs"):
    return resolve_impacket(name) is not None
