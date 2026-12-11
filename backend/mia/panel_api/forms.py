# SPDX-License-Identifier: AGPL-3.0-only

"""The credential form, generated from a connector's ``auth.credential_schema`` (P2.05, P2.06).

Every property is a text field (``connector.yaml`` validation allows strings only): ``title`` and
``description`` label it, ``required`` marks it, ``enum`` makes it a choice, ``format: textarea`` (or
``multiline: true``) a multi-line field for a pasted key file, and ``writeOnly: true`` or
``format: password`` a masked one. ``validate_credential`` applies the same schema on the server and names
the field and the rule that failed, never the value (U-08).
"""

import re
from collections.abc import Mapping

from fastapi import HTTPException, status

from mia.connectors.base.spec import ConnectorSpec
from mia.manage.credentials import CredentialField, credential_fields
from mia.manage.credentials import credential_properties as _properties

__all__ = ["CredentialField", "credential_fields", "validate_credential"]


def _refuse(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def validate_credential(spec: ConnectorSpec, values: Mapping[str, str]) -> dict[str, str]:
    """The non-empty values, checked against the schema; a 422 names the fields, never their values."""
    properties = _properties(spec)
    unknown = sorted(set(values) - set(properties))
    if unknown:
        raise _refuse(f"unknown credential fields: {', '.join(unknown)}")
    kept = {k: v for k, v in values.items() if v.strip()}
    required = [str(r) for r in spec.auth.credential_schema.get("required") or ()]
    # An oauth2_user connector that also accepts service_account_json (Google Ads) needs either that key
    # or the OAuth client pair, never neither.
    if (
        "service_account_json" in properties
        and "client_id" in properties
        and "client_secret" in properties
        and "service_account_json" not in kept
    ):
        required = [*required, "client_id", "client_secret"]
    missing = sorted({name for name in required if name not in kept})
    if missing or not kept:
        raise _refuse(f"required credential fields are empty: {', '.join(missing) or 'all'}")
    invalid = []
    for name, value in sorted(kept.items()):
        prop = properties[name]
        title = str(prop.get("title") or name)
        enum = prop.get("enum")
        pattern = prop.get("pattern")
        low, high = prop.get("minLength"), prop.get("maxLength")
        if isinstance(enum, list) and value not in enum:
            invalid.append(f"{title} must be one of {', '.join(map(str, enum))}")
        elif isinstance(pattern, str) and re.search(pattern, value) is None:
            invalid.append(f"{title} does not have the expected form")
        elif isinstance(low, int) and len(value) < low:
            invalid.append(f"{title} must be at least {low} characters")
        elif isinstance(high, int) and len(value) > high:
            invalid.append(f"{title} must be at most {high} characters")
    if invalid:
        raise _refuse("; ".join(invalid))
    return kept
