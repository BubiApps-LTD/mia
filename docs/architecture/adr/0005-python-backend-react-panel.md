# ADR-0005: Python backend + React panel in one image

> Last updated: 2026-10-30 — P0.01 · Status: Accepted · Blueprint decision D-05 ([frozen copy](../../blueprint/mia-blueprint-v1.md))

## Context
blueprint §18.1. See [stack](../../development/stack.md).

## Decision
Python backend + React panel, single image.

## Alternatives
Rejected: Fully TypeScript (no official libraries for Google Ads and BigQuery Storage), Go (weak data ecosystem).

## Consequences
Backend in Python 3.13 with uv, FastAPI and the official MCP SDK; panel in React 19 + Vite + TypeScript strict, served as static files.

## Enforcement
Toolchain checks in `verify:batch` (ruff, mypy strict, eslint, tsc); `image:size` keeps the single image < 600 MB (raised from 400 MB by [ADR-0028](0028-pyarrow-and-600-mb-image-limit.md)).
