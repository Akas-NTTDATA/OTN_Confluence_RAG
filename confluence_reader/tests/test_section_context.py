from __future__ import annotations

import unittest

from utils.confluence_section_context import build_markdown_section_index


class SectionContextTests(unittest.TestCase):
    def test_preview_and_keywords_use_enriched_section_text(self) -> None:
        markdown = """# User Manual

Intro text.

```text
IMAGE PLACEHOLDER
[IMAGE_REF id=page-001-image-01]
title=dashboard.png
```

## Detailed Summary
The dashboard image summary explains alarm totals, affected nodes, severity filters, and export actions.

## User Action or Workflow Step Implied
Use the severity filter before exporting the alarm report.
"""

        section_index = build_markdown_section_index(
            markdown,
            content_file="content/page-001.md",
            page_id="page-001",
            page_title="User Manual",
            preview_markdown=markdown,
        )

        indexed_section = section_index["indexed_sections"][0]
        self.assertIn("alarm totals", indexed_section["preview"])
        self.assertIn("severity", indexed_section["keywords"])
        self.assertEqual(indexed_section["image_count"], 1)

    def test_llm_metadata_replaces_preview_and_keywords(self) -> None:
        markdown = """# User Manual

The screen shows alarms and filters.
"""

        def fake_provider(page_title: str, sections: list[dict]) -> dict[str, dict]:
            return {
                "section-001": {
                    "summary": "Explains how alarm filters narrow operational events for review.",
                    "keywords": ["alarms", "filters", "events"],
                }
            }

        section_index = build_markdown_section_index(
            markdown,
            content_file="content/page-001.md",
            page_id="page-001",
            page_title="User Manual",
            preview_markdown=markdown,
            use_llm_metadata=True,
            section_metadata_provider=fake_provider,
        )

        indexed_section = section_index["indexed_sections"][0]
        self.assertEqual(
            indexed_section["summary"],
            "Explains how alarm filters narrow operational events for review.",
        )
        self.assertEqual(indexed_section["preview"], indexed_section["summary"])
        self.assertEqual(indexed_section["keywords"], ["alarms", "filters", "events"])


if __name__ == "__main__":
    unittest.main()
