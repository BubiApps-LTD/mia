# SPDX-License-Identifier: AGPL-3.0-only

"""Write actions and the approval engine (U-02, S-05).

This package must not re-export ``executor``: only ``mia.actions.approval`` may import it (writes:guard).
"""
