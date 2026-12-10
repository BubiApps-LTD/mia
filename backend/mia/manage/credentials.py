# SPDX-License-Identifier: AGPL-3.0-only

"""The credential form fields of a connector, from its ``auth.credential_schema`` (P2.05, moved P16.04).

Every property is a text field (``connector.yaml`` validation allows strings only): ``title`` and
``description`` label it, ``required`` marks it, ``enum`` makes it a choice, ``format: textarea`` (or
``multiline: true``) a multi-line field for a pasted key file, and ``writeOnly: true`` or
``format: password`` a masked one. ``mia.panel_api.forms`` re-exports these for the panel's forms.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict

from mia.connectors.base.spec import ConnectorSpec

__all__ = ["CredentialField", "credential_fields", "credential_properties"]


class CredentialField(BaseModel):
    """One field of the credential form, from the connector's ``credential_schema``."""

    model_config = ConfigDict(extra="forbid")

    name: str
    title: str
    description: str | None
    required: bool
    multiline: bool
    secret: bool
    """Masked while typed (``writeOnly`` or ``format: password``); never shown again either way."""
    options: list[str] | None
    """The allowed values (``enum``): the form shows a choice instead of a text field."""


def credential_properties(spec: ConnectorSpec) -> Mapping[str, Mapping[str, Any]]:
    properties = spec.auth.credential_schema.get("properties") or {}
    return {str(k): v if isinstance(v, Mapping) else {} for k, v in properties.items()}


def credential_fields(spec: ConnectorSpec | None) -> list[CredentialField]:
    if spec is None:
        return []
    required = set(spec.auth.credential_schema.get("required") or ())
    fields = []
    for name, prop in credential_properties(spec).items():
        description = prop.get("description")
        enum = prop.get("enum")
        fields.append(
            CredentialField(
                name=name,
                title=str(prop.get("title") or name),
                description=str(description) if description else None,
                required=name in required,
                multiline=prop.get("format") == "textarea" or bool(prop.get("multiline")),
                secret=prop.get("writeOnly") is True or prop.get("format") == "password",
                options=[str(v) for v in enum] if isinstance(enum, list) else None,
            )
        )
    return fields
