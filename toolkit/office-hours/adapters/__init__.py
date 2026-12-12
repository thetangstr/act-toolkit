"""Minimal protocol adapter seam for exporting verified merchant capability profiles."""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class AdapterResult:
    """Outcome of exporting a public capability profile to one protocol draft."""

    adapter_name: str
    protocol_version: str
    output_filename: str
    status: str  # "draft_generated" | "minimal_draft_no_api_or_mcp" | "refused"
    document: dict[str, Any] | None
    reconciliation: dict[str, Any]
    field_mappings: list[dict[str, Any]] = field(default_factory=list)
    omitted_claims: list[dict[str, Any]] = field(default_factory=list)
    refusal_reasons: list[str] = field(default_factory=list)
    auto_published: bool = False


class ProtocolAdapter(Protocol):
    """Single narrow interface for protocol-specific draft exporters."""

    name: str
    protocol_version: str
    output_filename: str

    def export(
        self,
        public_profile: dict[str, Any],
        *,
        desk_poppy: dict[str, Any] | None = None,
        desk_discovery: dict[str, Any] | None = None,
    ) -> AdapterResult:
        """Build a validated protocol draft strictly from a public capability profile."""
        ...

    def validate_output(self, document: dict[str, Any]) -> list[str]:
        """Return validation errors for an exported draft document (empty means valid)."""
        ...
