# ADR-0028: Keep PyArrow, trim its unused native libraries, raise the image limit to 600 MB

> Last updated: 2026-10-31 — P1.04 · Status: Accepted · Amends the size limit of [ADR-0005](0005-python-backend-react-panel.md)

## Context
The lake writer (P1.04) turns Arrow batches into ZSTD Parquet ([stack](../../development/stack.md): "Arrow → Parquet"), and the BigQuery Storage bridge (ADR-0008) needs Arrow later as well. PyArrow 26 grew the image from 371 MB to 598 MB, over the 400 MB `image:size` limit of ADR-0005 and [performance](../../operations/performance.md). The owner decided (2026-10-31): keep PyArrow, trim the native libraries MIA never loads and raise the limit to 600 MB by ADR.

## Decision
- PyArrow stays a runtime dependency of the backend.
- The `Dockerfile` backend stage removes PyArrow's Flight (`libarrow_flight`, `libarrow_python_flight`, `_flight`), S3 (`libarrow_s3`, `_s3fs`), C++ headers (`include`), sources (`src`) and tests (`tests`, `_pyarrow_cpp_tests`), strips every native library including versioned `*.so.N` files, and fails the build unless PyArrow still imports and writes a ZSTD Parquet file. Substrait stays: PyArrow's core extension links `libarrow_substrait`.
- The `image:size` limit is 600 MB unpacked (494 MB at P1.04 after trimming).

## Alternatives
- **Drop PyArrow and write Parquet through DuckDB only:** rejected, connectors deliver Arrow batches and BigQuery Storage needs PyArrow anyway.
- **Keep 400 MB by removing more of PyArrow (dataset, ORC, cloud file systems):** rejected, small gains with breakage risk for the reader side.
- **A second image or an optional extra:** rejected by U-06 (one container).

## Consequences
- The image is ~120 MB larger than at P1.03; the limit still guards against unplanned growth.
- A PyArrow upgrade that adds a hard link to a removed library fails the image build, not the runtime.

## Enforcement
`image:size` (`infra/scripts/image_size.py`, `LIMIT_BYTES` = 600 MB, `gates:test` pins the value) and the import and Parquet check in the `Dockerfile`.
