# SPDX-License-Identifier: AGPL-3.0-only

"""Network safety policy shared by every outbound path (S-11).

This package opens no connection itself; the connector base, the git path and the OAuth/CIMD fetcher
call it before they connect, pass their own resolver in, and connect only to the addresses it returns.
"""
