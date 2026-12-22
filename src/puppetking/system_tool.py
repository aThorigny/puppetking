"""Full paths of the Windows tools that Puppet King starts."""

from __future__ import annotations

import os
from pathlib import PureWindowsPath


def system_tool(name: str) -> str:
    """Return the full path of a tool of the Windows system folder, such as ``taskkill``.

    The full path always gives the tool of Windows, whatever the current folder is.
    """
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return str(PureWindowsPath(root, "System32", f"{name}.exe"))
