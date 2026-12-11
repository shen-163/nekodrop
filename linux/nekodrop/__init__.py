# SPDX-License-Identifier: GPL-2.0-only
"""nekodrop on Linux: the same AirDrop engine and device radar, packaged so it
runs from a git checkout, a virtualenv, a pip/pipx install, a distribution
package, a self-contained bundle or an AppImage — with no install step at all
for the first of those.

Nothing here re-implements the Windows code: the AirDrop half is winawdl's
engine (MIT), patched at stage time exactly as the Windows build patches it,
and the AWDL half is OWL (GPL-3.0) run as its own process.
"""

__version__ = "2.9.8"

#: The command a distribution may call; every path is resolved from this.
PROGRAM = "nekodrop"
