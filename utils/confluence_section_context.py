from __future__ import annotations

import json
import logging
import re
from collections import Counter
from pathlib import Path
from typing import Callable


logger = logging.getLogger(__name__)


_HEADING_RE = re.compile(r"^\s*(#{1,6})\s+(.*)$")
_IMAGE_REF_RE = re.compile(r"\[IMAGE_REF\s+id=[^\]]+\]")
_IMAGE_ENRICHMENT_HEADINGS = {
    "detailed summary",
    "user action or workflow step implied",
}
_IMAGE_PLACEHOLDER_BLOCK_RE = re.compile(
    r"```(?:text|markdown)?\s*"
    r"IMAGE PLACEHOLDER\s*"
    r"\[IMAGE_REF\s+id=[^\]]+\]"
    r".*?```",
    flags=re.DOTALL,
)

SectionMetadataProvider = Callable[[str, list[dict]], dict[str, dict]]


def canonical_section_ref(content_file: str, section_id: str) -> str:
    return f"{Path(content_file).stem}::{section_id}"


def preview_text(text: str, *, limit: int = 360) -> str:
    collapsed = re.sub(r"\s+", " ", (text or "")).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 3].rstrip() + "..."


def summarize_section_text(text: str, *, limit: int = 360) -> str:
    """Build a compact preview summary from section text and image summaries."""
    cleaned = strip_image_placeholders(text)
    cleaned = re.sub(r"```(?:text|markdown)?", " ", cleaned)
    cleaned = cleaned.replace("```", " ")
    cleaned = re.sub(r"#+\s*", " ", cleaned)
    cleaned = re.sub(r"\bDetailed Summary\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bUser Action or Workflow Step Implied\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    if len(cleaned) <= limit:
        return cleaned

    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    selected: list[str] = []
    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        candidate = " ".join([*selected, sentence]).strip()
        if len(candidate) > limit:
            break
        selected.append(sentence)
        if len(selected) >= 3:
            break

    if selected:
        return " ".join(selected)
    return preview_text(cleaned, limit=limit)


def _section_text_for_metadata(text: str, *, limit: int = 6000) -> str:
    cleaned = strip_image_placeholders(text)
    cleaned = re.sub(r"```(?:text|markdown)?", " ", cleaned)
    cleaned = cleaned.replace("```", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3].rstrip() + "..."


def _strip_json_fence(text: str) -> str:
    text = text.strip()
    if not text.startswith("```"):
        return text
    lines = text.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _iter_section_batches(sections: list[dict], *, max_sections: int = 8, max_chars: int = 18000):
    batch: list[dict] = []
    batch_chars = 0
    for section in sections:
        text_chars = len(section.get("metadata_text", ""))
        if batch and (len(batch) >= max_sections or batch_chars + text_chars > max_chars):
            yield batch
            batch = []
            batch_chars = 0
        batch.append(section)
        batch_chars += text_chars
    if batch:
        yield batch


def generate_llm_section_metadata(page_title: str, sections: list[dict]) -> dict[str, dict]:
    """Generate section summaries and keywords with Azure OpenAI."""
    from utils.azure_openai_client import call_azure_openai

    metadata: dict[str, dict] = {}
    for batch in _iter_section_batches(sections):
        payload = {
            "page_title": page_title,
            "sections": [
                {
                    "section_id": item["section_id"],
                    "heading": item["heading"],
                    "content": item["metadata_text"],
                }
                for item in batch
            ],
        }
        response = call_azure_openai(
            [
                {
                    "role": "system",
                    "content": (
                        "You summarize technical documentation sections for a QA retrieval index. "
                        "Use both normal text and embedded image-summary text. Return only valid JSON."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        "For each section, write a concise 1-2 sentence summary and 5-8 relevant keywords. "
                        "Do not include generic words such as page, section, manual, image, detailed, summary, or workflow. "
                        "Return JSON exactly in this shape: "
                        "{\"sections\":[{\"section_id\":\"...\",\"summary\":\"...\",\"keywords\":[\"...\"]}]}.\n\n"
                        + json.dumps(payload, ensure_ascii=False)
                    ),
                },
            ],
            temperature=0,
            max_tokens=3000,
        )
        parsed = json.loads(_strip_json_fence(response))
        for item in parsed.get("sections", []):
            section_id = str(item.get("section_id", "")).strip()
            summary = str(item.get("summary", "")).strip()
            keywords = [
                str(keyword).strip().lower()
                for keyword in item.get("keywords", [])
                if str(keyword).strip()
            ][:8]
            if section_id and summary:
                metadata[section_id] = {
                    "summary": summary,
                    "keywords": keywords,
                }
    return metadata


def extract_keywords(text: str, *, limit: int = 6) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9_-]{2,}", text.lower())
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "into", "page",
        "pages", "section", "sections", "using", "used", "more", "have", "will",
        "about", "than", "their", "there", "they", "here", "when", "where",
        "confluence", "user", "manual", "detailed", "summary", "workflow",
        "step", "implied", "image", "placeholder", "text", "intro",
    }
    first_seen: dict[str, int] = {}
    counts: Counter[str] = Counter()
    for index, word in enumerate(words):
        if word in stop:
            continue
        counts[word] += 1
        first_seen.setdefault(word, index)
    ranked = sorted(counts, key=lambda word: (-counts[word], first_seen[word], word))
    keywords = ranked[:limit]
    return keywords


def _normalize_heading(heading: str) -> str:
    return re.sub(r"\s+", " ", heading.strip()).lower()


def _is_fence_boundary(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("```") or stripped.startswith("~~~")


def _is_image_enrichment_heading(heading: str) -> bool:
    return _normalize_heading(heading) in _IMAGE_ENRICHMENT_HEADINGS


def strip_image_placeholders(text: str) -> str:
    without_blocks = _IMAGE_PLACEHOLDER_BLOCK_RE.sub("", text or "")
    without_refs = _IMAGE_REF_RE.sub("", without_blocks)
    return re.sub(r"\n{3,}", "\n\n", without_refs).strip()


def _chunk_to_section(chunk: str, *, page_title: str, section_id: str) -> dict | None:
    chunk = chunk.strip()
    if not chunk:
        return None

    lines = chunk.splitlines()
    heading_match = _HEADING_RE.match(lines[0])
    if heading_match:
        heading = heading_match.group(2).strip()
        heading_level = len(heading_match.group(1))
        body = "\n".join(lines[1:]).strip()
        markdown_chunk = chunk
    else:
        heading = page_title
        heading_level = 1
        body = chunk
        markdown_chunk = f"# {page_title}\n\n{body}" if body else f"# {page_title}"

    if not heading:
        return None

    return {
        "section_id": section_id,
        "heading": heading,
        "heading_level": heading_level,
        "body": body,
        "markdown": markdown_chunk,
    }


def split_markdown_sections(markdown: str, *, page_title: str) -> list[dict]:
    sections: list[dict] = []
    section_counter = 0
    current_lines: list[str] = []
    current_has_image_ref = False
    in_fence = False

    def flush_current() -> None:
        nonlocal current_lines, current_has_image_ref, section_counter
        chunk = "\n".join(current_lines)
        if chunk.strip():
            section_counter += 1
            section = _chunk_to_section(
                chunk,
                page_title=page_title,
                section_id=f"section-{section_counter:03d}",
            )
            if section is not None:
                sections.append(section)
            else:
                section_counter -= 1
        current_lines = []
        current_has_image_ref = False

    for line in (markdown or "").splitlines():
        heading_match = None if in_fence else _HEADING_RE.match(line)
        if heading_match:
            heading = heading_match.group(2).strip()
            if current_lines and current_has_image_ref and _is_image_enrichment_heading(heading):
                current_lines.append(line)
            else:
                flush_current()
                current_lines.append(line)
        else:
            current_lines.append(line)

        if _IMAGE_REF_RE.search(line):
            current_has_image_ref = True
        if _is_fence_boundary(line):
            in_fence = not in_fence

    flush_current()

    return sections


def filter_markdown_to_section_refs(
    markdown: str,
    *,
    content_file: str,
    page_title: str,
    selected_section_refs: list[str],
) -> str:
    if not selected_section_refs:
        return markdown

    selected = set(selected_section_refs)
    kept_sections: list[str] = []

    for section in split_markdown_sections(markdown, page_title=page_title):
        section_ref = canonical_section_ref(content_file, section["section_id"])
        if section_ref in selected:
            kept_sections.append(section["markdown"].strip())

    return "\n\n".join(part for part in kept_sections if part).strip()


def build_markdown_section_index(
    markdown: str,
    *,
    content_file: str,
    page_id: str,
    page_title: str,
    preview_markdown: str | None = None,
    use_llm_metadata: bool = False,
    section_metadata_provider: SectionMetadataProvider | None = None,
) -> dict:
    headings: list[str] = []
    highlighted_sections: list[dict] = []
    indexed_sections: list[dict] = []
    preview_sections = split_markdown_sections(preview_markdown, page_title=page_title) if preview_markdown is not None else []
    split_sections = split_markdown_sections(markdown, page_title=page_title)
    prepared_sections: list[dict] = []

    for section_index, section in enumerate(split_sections):
        heading = section["heading"]
        heading_level = section["heading_level"]
        body = section["body"]
        section_id = section["section_id"]
        preview_body = body
        if section_index < len(preview_sections):
            preview_body = preview_sections[section_index]["body"]
        preview_body = strip_image_placeholders(preview_body)
        prepared_sections.append(
            {
                **section,
                "heading": heading,
                "heading_level": heading_level,
                "body": body,
                "preview_body": preview_body,
                "metadata_text": _section_text_for_metadata(preview_body),
            }
        )

    llm_metadata: dict[str, dict] = {}
    if use_llm_metadata and prepared_sections:
        provider = section_metadata_provider or generate_llm_section_metadata
        try:
            llm_metadata = provider(page_title, prepared_sections)
        except Exception:
            logger.warning("Falling back to local section summaries for %s", page_title, exc_info=True)

    for section in prepared_sections:
        heading = section["heading"]
        heading_level = section["heading_level"]
        body = section["body"]
        section_id = section["section_id"]
        preview_body = section["preview_body"]

        if heading not in headings:
            headings.append(heading)

        fallback_summary = summarize_section_text(preview_body)
        fallback_keywords = extract_keywords(f"{heading} {preview_body}")
        metadata = llm_metadata.get(section_id, {})
        summary = str(metadata.get("summary", "")).strip() or fallback_summary
        keywords = list(metadata.get("keywords", [])) or fallback_keywords

        indexed_sections.append(
            {
                "page_id": page_id,
                "content_file": content_file,
                "section_id": section_id,
                "section_ref": canonical_section_ref(content_file, section_id),
                "heading": heading,
                "heading_path": [page_title, heading] if heading != page_title else [page_title],
                "summary": summary,
                "preview": summary,
                "keywords": keywords,
                "heading_level": heading_level,
                "image_count": len(_IMAGE_REF_RE.findall(body)),
            }
        )

        if preview_body:
            highlighted_sections.append(
                {
                    "heading": heading,
                    "summary": summary,
                    "preview": summary,
                    "keywords": keywords,
                    "section_ref": canonical_section_ref(content_file, section_id),
                }
            )

    return {
        "headings": headings,
        "highlighted_sections": highlighted_sections[:5],
        "indexed_sections": indexed_sections,
    }
