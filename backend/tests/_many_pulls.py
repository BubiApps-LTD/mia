# SPDX-License-Identifier: AGPL-3.0-only

"""A lake of many one-row Google Play ``stats_installs`` pulls (P11.29), written directly.

The pilot lake held about 13,000 never-compacted Play bucket pull files, and DuckDB's parallel scan of one
raw view then ran out of file handles at a soft ``nofile`` of 1,024. This helper writes ``n`` pull files and
their manifest records the way ``LakeWriter.write_pull`` lays them out, without ``n`` ``LakeWriter`` calls
(each reads the whole manifest first, so ``n`` calls are quadratic until P11.53).

``python -m tests._many_pulls <step>`` runs one step of the open-file tests in a fresh process whose soft
``nofile`` limit the caller set (``run_limited``): ``build <lake> <target> <threads> [raise]`` rebuilds the
warehouse and prints the tables it built, or the error; ``serve <lake> <tmp>`` runs the query worker's loop
without the ``raise_nofile()`` of its ``main()``.
"""

import hashlib
import json
import resource
import subprocess
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq

import tests
from mia.connectors.google_play.bucket import BUCKET_SCHEMA
from mia.lake.manifest import MANIFEST_DIR, LakeFile, PullRecord
from mia.lake.writer import COMPRESSION, LakeWriter

SOURCE: Final = "google_play"
STREAM: Final = "stats_installs"
ACCOUNT: Final = "play-many-files"
MONTH: Final = date(2026, 1, 1)
START: Final = datetime(2026, 2, 1, tzinfo=UTC)
RAW_VIEW: Final = f"raw.{SOURCE}__{STREAM}"
BACKEND: Final = Path(tests.__file__).resolve().parents[1]


def soft_nofile(soft: int) -> Callable[[], None]:
    """A ``preexec_fn`` that starts the child with soft ``nofile`` = ``soft`` (the hard limit is kept)."""

    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))

    return apply


def run_limited(soft: int, *args: str, timeout: float = 300) -> dict[str, object]:
    """Run ``python -m tests._many_pulls *args`` at soft ``nofile`` = ``soft``; its one JSON line."""
    done = subprocess.run(  # noqa: S603 - our own interpreter and module
        [sys.executable, "-m", "tests._many_pulls", *args],
        preexec_fn=soft_nofile(soft),
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    reply: dict[str, object] = json.loads(done.stdout.strip().splitlines()[-1])
    return reply


def write_many_pulls(lake: Path, n: int) -> list[PullRecord]:
    """``n`` complete one-row pulls of ``google_play/stats_installs``, one object each, all in 2026-01."""
    return write_pulls(lake, [(f"com.example.app{i:05d}", i + 1, 1) for i in range(n)])


def write_generations(
    lake: Path,
    generations: int,
    *,
    month: date,
    start: datetime,
    objects: int = 1,
    first_generation: int = 1,
    account: str = ACCOUNT,
) -> list[PullRecord]:
    """``generations`` daily-churn pulls of ``objects`` Play report files of ``month`` (P11.31).

    Google rewrites the current and the previous month's files daily and the connector writes one pull per
    new object generation; pull ``g`` of an object holds ``g % 3 + 1`` lines, so every generation differs.
    """
    specs = [
        (f"com.example.churn{o:03d}", first_generation + g, (first_generation + g) % 3 + 1)
        for g in range(generations)
        for o in range(objects)
    ]
    return write_pulls(lake, specs, month=month, start=start, account=account)


def write_pulls(
    lake: Path,
    specs: list[tuple[str, int, int]],
    *,
    month: date = MONTH,
    start: datetime = START,
    account: str = ACCOUNT,
) -> list[PullRecord]:
    """One complete pull per ``(package, generation, lines)``: the package's ``month`` country file at that
    generation, laid out as ``LakeWriter.write_pull`` writes it (one Parquet file and one pull record)."""
    schema = LakeWriter.output_schema(BUCKET_SCHEMA)
    partition = Path(f"source={SOURCE}", f"stream={STREAM}", f"account={account}")
    data = lake / partition / f"month={month:%Y-%m}"
    manifest = lake / MANIFEST_DIR / partition
    data.mkdir(parents=True, exist_ok=True)
    manifest.mkdir(parents=True, exist_ok=True)
    last_day = (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    records = []
    for i, (package, generation, lines) in enumerate(specs):
        pulled_at = start + timedelta(seconds=i)
        pull_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{account}/{package}/{month:%Y-%m}/{generation}"))
        obj = f"stats/installs/installs_{package}_{month:%Y%m}_country.csv"
        revision = f"{obj}@{generation:020d}"
        rows = []
        for line in range(lines):
            day = month + timedelta(days=4 + line)  # from the 5th, as the first helper wrote them
            fields = {
                "Date": day.isoformat(),
                "Package Name": package,
                "Country": "US",
                "Daily User Installs": str(generation + line),
            }
            rows.append(
                {
                    "source_date": day,
                    "source_tz": "America/Los_Angeles",
                    "object_name": obj,
                    "report_month": f"{month:%Y-%m}",
                    "package_name": package,
                    "dimension": "country",
                    "line_number": line + 2,
                    "fields_json": json.dumps(fields, separators=(",", ":")),
                    "source": SOURCE,
                    "stream": STREAM,
                    "account_id": account,
                    "pulled_at": pulled_at,
                    "pull_id": pull_id,
                    "source_revision": revision,
                }
            )
        name = f"pull={pulled_at.strftime('%Y%m%dT%H%M%S%fZ')}-{pull_id}"
        path = data / f"{name}.parquet"
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), path, compression=COMPRESSION)
        content = path.read_bytes()
        record = PullRecord(
            pull_id=pull_id,
            source=SOURCE,
            stream=STREAM,
            account_id=account,
            pulled_at=pulled_at,
            window_start=month,
            window_end=last_day,
            source_revision=revision,
            complete=True,
            api_version="v1",
            content_hash=hashlib.sha256(content).hexdigest(),
            rows=lines,
            status="written",
            same_as=None,
            files=(
                LakeFile(
                    path=path.relative_to(lake).as_posix(),
                    month=f"{month:%Y-%m}",
                    rows=lines,
                    bytes=len(content),
                    sha256=hashlib.sha256(content).hexdigest(),
                ),
            ),
        )
        (manifest / f"{name}.json").write_text(json.dumps(record.to_json(), sort_keys=True), encoding="utf-8")
        records.append(record)
    return records


def _build(lake: Path, target: Path, threads: int, raise_limit: bool) -> None:
    import duckdb

    from mia.runtime import raise_nofile
    from mia.state.projects import ProjectSnapshot
    from mia.warehouse import catalog_dir, load_catalog, load_models, rebuild_warehouse
    from mia.warehouse.graph import models_dir
    from mia.warehouse.worker import BuildLimits

    if raise_limit:
        raise_nofile()
    try:
        result = rebuild_warehouse(
            lake,
            target,
            load_models(models_dir()),
            load_catalog(catalog_dir()),
            ProjectSnapshot(),
            limits=BuildLimits(memory_limit="1GB", threads=threads),
        )
    except duckdb.Error as exc:
        print(json.dumps({"error": str(exc)}))
        return
    with duckdb.connect(str(target), read_only=True) as con:
        names = con.execute("SELECT schema_name, table_name FROM duckdb_tables()").fetchall()
        tables = sorted(f"{schema}.{table}" for schema, table in names)
        raw = con.execute(f"SELECT count(*) FROM {RAW_VIEW}").fetchone()  # noqa: S608 - a constant name
    out = {"tables": tables, "raw_rows": raw[0] if raw else None, "waiting": list(result.report.waiting)}
    print(json.dumps(out))


def _serve(lake: Path, tmp: Path) -> None:
    from mia.warehouse.worker import WorkerLimits, serve

    serve(lake, tmp, WorkerLimits(memory_limit="512MB", threads=2))


if __name__ == "__main__":
    if sys.argv[1] == "build":
        _build(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]), sys.argv[5:] == ["raise"])
    elif sys.argv[1] == "serve":
        _serve(Path(sys.argv[2]), Path(sys.argv[3]))
