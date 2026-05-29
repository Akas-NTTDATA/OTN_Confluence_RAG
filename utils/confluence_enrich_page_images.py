"""Generate enriched page markdown by adding Azure vision summaries below image placeholders.

Example:
    python -m utils.confluence_enrich_page_images --repo .\\local_confluence_repo --overwrite --verbose
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import mimetypes
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "You are an expert technical documentation writer. "
    "You are given a page from a product manual and one screenshot from that page. "
    "Write concise markdown that can be added below the screenshot placeholder so the page can be read without seeing the image. "
    "Focus on concrete product instructions, visible UI labels, workflow state, and exact text visible in the screenshot."
)


def _guess_media_type(image_path: Path, manifest_media_type: str) -> str:
    if manifest_media_type:
        return manifest_media_type
    guessed, _ = mimetypes.guess_type(str(image_path))
    return guessed or "image/png"


def _image_to_data_url(image_path: Path, media_type: str) -> str:
    raw = image_path.read_bytes()
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:{media_type};base64,{encoded}"


def _strip_markdown_fence(text: str) -> str:
    text = text.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _load_page_artifacts(repo_root: Path) -> dict[str, dict[str, Any]]:
    artifacts: dict[str, dict[str, Any]] = {}
    artifacts_dir = repo_root / "page_artifacts"
    if not artifacts_dir.is_dir():
        raise FileNotFoundError(f"Page artifacts directory not found: {artifacts_dir}")
    for manifest_path in sorted(artifacts_dir.glob("*.json")):
        artifacts[manifest_path.stem] = json.loads(manifest_path.read_text(encoding="utf-8"))
    return artifacts


def _placeholder_pattern(placeholder_id: str) -> re.Pattern[str]:
    escaped_id = re.escape(placeholder_id)
    return re.compile(
        rf"```(?:text|markdown)?\s*"
        rf"IMAGE PLACEHOLDER\s*"
        rf"\[IMAGE_REF id={escaped_id}\]"
        rf".*?```",
        flags=re.DOTALL,
    )


def _placeholder_with_summary_pattern(placeholder_id: str) -> re.Pattern[str]:
    escaped_id = re.escape(placeholder_id)
    return re.compile(
        rf"IMAGE PLACEHOLDER\s*"
        rf"\[IMAGE_REF id={escaped_id}\]"
        rf".*?```\s*"
        rf"## Detailed Summary\s+"
        rf".*?"
        rf"## User Action or Workflow Step Implied",
        flags=re.DOTALL,
    )


def _page_context_near_placeholder(page_markdown: str, placeholder_id: str, window_chars: int = 6000) -> str:
    idx = page_markdown.find(f"[IMAGE_REF id={placeholder_id}]")
    if idx == -1:
        return page_markdown[: window_chars * 2]
    start = max(0, idx - window_chars)
    end = min(len(page_markdown), idx + window_chars)
    return page_markdown[start:end].strip()


def _build_user_content(
    *,
    page_context: str,
    page_payload: dict[str, Any],
    image_payload: dict[str, Any],
    data_url: str,
) -> list[dict[str, Any]]:
    placeholder_id = str(image_payload.get("placeholder_id", "")).strip()
    page_title = str(page_payload.get("source_page_title", "")).strip()
    page_url = str(page_payload.get("source_page_url", "")).strip()
    image_title = str(image_payload.get("title", "")).strip()
    caption = str(image_payload.get("caption", "")).strip()
    alt_text = str(image_payload.get("alt_text", "")).strip()

    lines = [
        "Generate markdown to add below one IMAGE PLACEHOLDER in the provided page.",
        "",
        "Return ONLY the replacement markdown fragment. Do not wrap it in a code fence.",
        "",
        "The replacement must have exactly these sections:",
        "## Detailed Summary",
        "## User Action or Workflow Step Implied",
        "",
        "Writing rules:",
        "- Use the nearby page markdown for context, but summarize only the attached image.",
        "- Write useful reader-facing content that complements the existing placeholder, not commentary about analysis.",
        "- Do not say 'the image shows', 'visual evidence', or 'screenshot'. Write as documentation content.",
        "- Include exact UI labels, button names, dialog titles, field names, visible status messages, and table headers when visible.",
        "- Do not invent details not supported by the page or image.",
        "- Keep the fragment concise but detailed enough to replace the placeholder.",
        "",
        f"Placeholder to replace: {placeholder_id}",
    ]
    if page_title:
        lines.append(f"Source page title: {page_title}")
    if page_url:
        lines.append(f"Source page URL: {page_url}")
    if image_title:
        lines.append(f"Image title: {image_title}")
    if caption:
        lines.append(f"Image caption: {caption}")
    if alt_text:
        lines.append(f"Image alt text: {alt_text}")
    lines.extend(["", "Nearby page markdown context:", page_context])

    return [
        {"type": "text", "text": "\n".join(lines)},
        {"type": "image_url", "image_url": {"url": data_url}},
    ]


def _summarize_placeholder(
    *,
    repo_root: Path,
    page_context: str,
    page_payload: dict[str, Any],
    image_payload: dict[str, Any],
    max_tokens: int,
) -> str:
    from utils.azure_openai_client import call_azure_openai

    image_rel_path = str(image_payload.get("image_path", "")).strip()
    if not image_rel_path:
        raise ValueError("Image artifact is missing image_path")
    image_path = repo_root / image_rel_path
    if not image_path.is_file():
        raise FileNotFoundError(f"Image file not found: {image_path}")

    data_url = _image_to_data_url(
        image_path,
        _guess_media_type(image_path, str(image_payload.get("media_type", "")).strip()),
    )
    response = call_azure_openai(
        [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": _build_user_content(
                    page_context=page_context,
                    page_payload=page_payload,
                    image_payload=image_payload,
                    data_url=data_url,
                ),
            },
        ],
        temperature=0,
        max_tokens=max_tokens,
    )
    return _strip_markdown_fence(response)


def _enrich_single_page(
    *,
    repo_root: Path,
    artifacts_by_page: dict[str, dict[str, Any]],
    content_path: Path,
    output_root: Path,
    overwrite: bool,
    max_tokens: int,
) -> str | None:
    current_page_id = content_path.stem
    page_payload = artifacts_by_page.get(current_page_id)
    if not page_payload:
        logger.info("Skipping %s because no page artifact manifest exists", current_page_id)
        return None

    output_path = output_root / content_path.name
    if output_path.exists() and not overwrite:
        logger.info("Skipping existing enriched page %s", output_path)
        return str(output_path)

    original_markdown = content_path.read_text(encoding="utf-8")
    if output_path.exists():
        logger.info("Resuming from existing enriched page %s", output_path)
        enriched_markdown = output_path.read_text(encoding="utf-8")
    else:
        enriched_markdown = original_markdown

    for image_payload in page_payload.get("images", []):
        placeholder_id = str(image_payload.get("placeholder_id", "")).strip()
        if not placeholder_id:
            continue
        pattern = _placeholder_pattern(placeholder_id)
        if _placeholder_with_summary_pattern(placeholder_id).search(enriched_markdown):
            logger.info("Skipping already enriched placeholder %s", placeholder_id)
            continue
        if not pattern.search(enriched_markdown):
            logger.warning("Placeholder %s was not found in %s", placeholder_id, content_path)
            continue

        logger.info("Generating summary for %s in %s", placeholder_id, current_page_id)
        replacement = _summarize_placeholder(
            repo_root=repo_root,
            page_context=_page_context_near_placeholder(original_markdown, placeholder_id),
            page_payload=page_payload,
            image_payload=image_payload,
            max_tokens=max_tokens,
        )
        match = pattern.search(enriched_markdown)
        if not match:
            logger.warning("Placeholder %s was not found in %s", placeholder_id, content_path)
            continue
        placeholder_block = match.group(0).rstrip()
        enriched_block = f"{placeholder_block}\n\n{replacement.strip()}"
        enriched_markdown = pattern.sub(enriched_block, enriched_markdown, count=1)
        output_path.write_text(enriched_markdown, encoding="utf-8")
        logger.info("Checkpointed %s after %s", output_path, placeholder_id)

    output_path.write_text(enriched_markdown, encoding="utf-8")
    logger.info("Wrote enriched page %s", output_path)
    return str(output_path)


def enrich_page(
    *,
    repo_path: str,
    page_id: str,
    output_dir: str | None = None,
    overwrite: bool = False,
    max_tokens: int = 1500,
) -> str | None:
    repo_root = Path(repo_path).resolve()
    artifacts_by_page = _load_page_artifacts(repo_root)
    output_root = Path(output_dir).resolve() if output_dir else repo_root / "enriched_content"
    output_root.mkdir(parents=True, exist_ok=True)
    content_path = repo_root / "content" / f"{page_id}.md"
    if not content_path.is_file():
        raise FileNotFoundError(f"Content file not found for page_id={page_id}: {content_path}")
    return _enrich_single_page(
        repo_root=repo_root,
        artifacts_by_page=artifacts_by_page,
        content_path=content_path,
        output_root=output_root,
        overwrite=overwrite,
        max_tokens=max_tokens,
    )


def enrich_repo_pages(
    *,
    repo_path: str,
    output_dir: str | None = None,
    page_id: str | None = None,
    overwrite: bool = False,
    max_tokens: int = 1500,
) -> list[str]:
    repo_root = Path(repo_path).resolve()
    artifacts_by_page = _load_page_artifacts(repo_root)
    output_root = Path(output_dir).resolve() if output_dir else repo_root / "enriched_content"
    output_root.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    content_paths = sorted((repo_root / "content").glob("*.md"))
    for content_path in content_paths:
        current_page_id = content_path.stem
        if page_id and current_page_id != page_id:
            continue
        enriched_path = _enrich_single_page(
            repo_root=repo_root,
            artifacts_by_page=artifacts_by_page,
            content_path=content_path,
            output_root=output_root,
            overwrite=overwrite,
            max_tokens=max_tokens,
        )
        if enriched_path:
            written.append(enriched_path)

    return written


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Add Azure-generated markdown summaries below Confluence image placeholders.")
    parser.add_argument("--repo", required=True, help="Repository root containing content, page_artifacts, and assets.")
    parser.add_argument("--output-dir", default="", help="Output folder. Defaults to <repo>/enriched_content.")
    parser.add_argument("--page-id", default="", help="Optional page id such as page-001.")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing enriched markdown files.")
    parser.add_argument("--max-tokens", type=int, default=1500, help="Max tokens per image replacement call.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging.")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )
    written = enrich_repo_pages(
        repo_path=args.repo,
        output_dir=args.output_dir or None,
        page_id=args.page_id or None,
        overwrite=args.overwrite,
        max_tokens=args.max_tokens,
    )
    print(f"Generated {len(written)} enriched page file(s)")
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
