"""Request and response models for the Confluence Reader / Indexer agent."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from utils.confluence_page_tree import parse_page_links


SUPPORTED_INDEXING_MODES = {"base_page_subtree"}


class ConfluenceIndexerValidationError(ValueError):
    """Raised when an indexer request is missing required input."""


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off"}
    return bool(value)


@dataclass(slots=True)
class ConfluenceIndexerRequest:
    """Input accepted by :class:`ConfluenceIndexerAgent`.

    The current workflow indexes a configured Confluence base page subtree.
    Confluence scope can be supplied either with ``seed_url`` or with
    ``APP_CONFLUENCE_BASE_PAGE`` / ``APP_CONFLUENCE_BASE_URL`` and
    ``APP_CONFLUENCE_SPACE_KEY`` in the selected env file.
    """

    repo_path: str
    seed_url: str = ""
    page_links: str = ""
    env_file: str = ".env"
    indexing_mode: str = "base_page_subtree"
    max_pages: int = 0
    max_attachments_per_page: int = 25
    resume_existing: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ConfluenceIndexerRequest":
        """Build a request from an API payload, accepting common aliases."""
        payload = dict(data)

        repo_path = (
            payload.pop("repo_path", "")
            or payload.pop("repo", "")
            or payload.pop("output_path", "")
            or payload.pop("target_storage_path", "")
        )
        if "root_page_links" in payload and "page_links" not in payload:
            payload["page_links"] = payload.pop("root_page_links")
        if "page_urls" in payload and "page_links" not in payload:
            payload["page_links"] = payload.pop("page_urls")
        if "links" in payload and "page_links" not in payload:
            payload["page_links"] = payload.pop("links")
        if "fresh" in payload and "resume_existing" not in payload:
            payload["resume_existing"] = not _coerce_bool(payload.pop("fresh"))

        supported = {field.name for field in cls.__dataclass_fields__.values()}
        clean_payload = {key: value for key, value in payload.items() if key in supported}
        for key in ("max_pages", "max_attachments_per_page"):
            if key in clean_payload:
                clean_payload[key] = int(clean_payload[key])
        for key in ("resume_existing",):
            if key in clean_payload:
                clean_payload[key] = _coerce_bool(clean_payload[key])
        request = cls(repo_path=str(repo_path), **clean_payload)
        request.validate()
        return request

    def validate(self) -> None:
        """Validate request fields before the workflow is called."""
        errors: list[str] = []
        if not str(self.repo_path).strip():
            errors.append("'repo_path' is required.")
        if self.seed_url and ";" in self.seed_url and not self.page_links:
            errors.append("Use 'page_links' for semicolon-separated Confluence page URLs.")
        if self.page_links:
            try:
                parse_page_links(self.page_links)
            except ValueError as exc:
                errors.append(str(exc))
        if self.indexing_mode not in SUPPORTED_INDEXING_MODES:
            errors.append(
                "'indexing_mode' must be one of: "
                + ", ".join(sorted(SUPPORTED_INDEXING_MODES))
                + "."
            )
        if int(self.max_pages) < 0:
            errors.append("'max_pages' must be greater than or equal to 0.")
        if int(self.max_attachments_per_page) < 0:
            errors.append("'max_attachments_per_page' must be greater than or equal to 0.")
        if not str(self.env_file).strip():
            errors.append("'env_file' is required.")
        if errors:
            raise ConfluenceIndexerValidationError(" ".join(errors))

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary."""
        return asdict(self)


@dataclass(slots=True)
class ConfluenceIndexerResponse:
    """Structured response returned by the indexer agent."""

    status: str
    summary: str
    indexed_page_count: int = 0
    output_location: str = ""
    space_key: str = ""
    log_path: str = ""
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def success(
        cls,
        *,
        repo_path: str,
        result: dict[str, Any],
        warnings: list[str] | None = None,
    ) -> "ConfluenceIndexerResponse":
        """Create a success response from workflow output."""
        page_count = int(result.get("pages_written", 0) or 0)
        space_key = str(result.get("space_key", ""))
        summary = f"Indexed {page_count} Confluence page(s)"
        if space_key:
            summary = f"{summary} from space {space_key}"
        summary = f"{summary} into {repo_path}."
        return cls(
            status="success",
            summary=summary,
            indexed_page_count=page_count,
            output_location=str(result.get("repo_path", repo_path)),
            space_key=space_key,
            log_path=str(result.get("log_path", "")),
            warnings=warnings or [],
            stats=dict(result),
        )

    @classmethod
    def failed(cls, *, error: str, warnings: list[str] | None = None) -> "ConfluenceIndexerResponse":
        """Create a failure response."""
        return cls(
            status="failed",
            summary=f"Confluence indexing failed: {error}",
            warnings=warnings or [],
            errors=[error],
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary."""
        return asdict(self)
