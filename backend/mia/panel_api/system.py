# SPDX-License-Identifier: AGPL-3.0-only

"""The System & security page's doctor report (P24.09, docs/panel/panel.md#system--security). Needs a session.

- ``GET /api/system/doctor`` (``getSystemDoctor``): ``mia doctor --json`` of this installation, the body the
  MCP tool ``system_doctor`` returns (``mia.manage.ops.doctor_report``, R-MCP): disk, memory, clock, the
  master key (where it is kept and whether every stored credential opens, never the key), the state
  database, ``mia.duckdb``, the local backups, sources, exchange rates and ports. Every detail is redacted
  (S-01, U-08). It only reads.

The rest of the page reads routes that already exist: ``getSettings`` (backups, master key, two-factor
sign-in), ``listSessions`` and ``getWriteSettings`` (the write master switch and its history).
"""

from pathlib import Path

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, status

from mia.manage.ops import DoctorReport, doctor_report
from mia.panel_api.auth import require_session

__all__ = ["router"]

router = APIRouter(prefix="/system", tags=["system"], dependencies=[Depends(require_session)])


@router.get("/doctor", operation_id="getSystemDoctor")
async def get_system_doctor(request: Request) -> DoctorReport:
    """The installation report of ``mia doctor --json``, secrets redacted (the MCP tool ``system_doctor``)."""
    folder = getattr(request.app.state, "data_dir", None)
    key_path = getattr(request.app.state, "master_key_path", None)
    if not isinstance(folder, Path) or not isinstance(key_path, Path):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "the panel is starting")
    return await anyio.to_thread.run_sync(doctor_report, folder, key_path)
