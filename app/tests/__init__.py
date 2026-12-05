"""Tests run with a fake miscellaneous account (1002) and master account (1099)."""

import os

os.environ.setdefault("MISC_ACCOUNT_LAST4", "1002")
os.environ.setdefault("MASTER_ACCOUNT_LAST4", "1099")


def seeded_accounts():
    """A starting account list with a master and a miscellaneous account."""
    import invoices

    return [
        invoices.clean_account({"last4": "1099", "label": "EXAMPLE MASTER ACCOUNT", "gl_only": True}),
        invoices.clean_account({"last4": "1002", "label": "MISCELLANEOUS", "gl_only": True}),
    ]
