from __future__ import annotations

import unittest

from utils.confluence_page_tree import (
    extract_page_id,
    flatten_page_tree,
    parse_page_links,
    read_page_tree,
)
from utils.confluence_workflow import ConfluencePage


def page(page_id: str, title: str = "") -> ConfluencePage:
    return ConfluencePage(
        page_id=page_id,
        title=title or f"Page {page_id}",
        url=f"https://company.atlassian.net/wiki/spaces/ABC/pages/{page_id}/Page",
        storage_html="",
        version=1,
        updated_at="",
    )


class FakeConfluenceClient:
    def __init__(self) -> None:
        self.pages = {
            "1": page("1", "Root One"),
            "2": page("2", "Child Two"),
            "3": page("3", "Child Three"),
            "4": page("4", "Root Four"),
        }
        self.children = {
            "1": [self.pages["2"], self.pages["3"]],
            "2": [self.pages["3"]],
            "3": [],
            "4": [self.pages["2"]],
        }

    def get_page(self, page_id: str) -> ConfluencePage:
        return self.pages[page_id]

    def iter_child_pages(self, page_id: str, *, limit: int | None = None):
        children = self.children[page_id]
        if limit is not None:
            children = children[:limit]
        yield from children


class PageTreeTests(unittest.TestCase):
    def test_parse_page_links_splits_and_validates_urls(self) -> None:
        raw_links = (
            " https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page ; "
            ";https://company.atlassian.net/wiki/spaces/ABC/pages/456/Page "
        )

        self.assertEqual(
            parse_page_links(raw_links),
            [
                "https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page",
                "https://company.atlassian.net/wiki/spaces/ABC/pages/456/Page",
            ],
        )

    def test_extract_page_id_supports_path_and_query_urls(self) -> None:
        self.assertEqual(
            extract_page_id("https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page"),
            "123",
        )
        self.assertEqual(
            extract_page_id("https://company.atlassian.net/wiki/pages/viewpage.action?pageId=456"),
            "456",
        )

    def test_extract_page_id_rejects_urls_without_page_id(self) -> None:
        with self.assertRaisesRegex(ValueError, "Could not extract"):
            extract_page_id("https://company.atlassian.net/wiki/spaces/ABC/overview")

    def test_read_page_tree_includes_roots_descendants_and_deduplicates(self) -> None:
        roots = read_page_tree(
            FakeConfluenceClient(),
            (
                "https://company.atlassian.net/wiki/spaces/ABC/pages/1/Page;"
                "https://company.atlassian.net/wiki/spaces/ABC/pages/4/Page"
            ),
        )

        self.assertEqual([root.page.page_id for root in roots], ["1", "4"])
        self.assertEqual([item.page_id for item in flatten_page_tree(roots)], ["1", "2", "3", "4"])
        self.assertEqual([child.page.page_id for child in roots[0].children], ["2"])
        self.assertEqual([child.page.page_id for child in roots[0].children[0].children], ["3"])
        self.assertEqual(roots[1].children, [])

    def test_read_page_tree_honors_max_pages(self) -> None:
        roots = read_page_tree(
            FakeConfluenceClient(),
            "https://company.atlassian.net/wiki/spaces/ABC/pages/1/Page",
            max_pages=2,
        )

        self.assertEqual([item.page_id for item in flatten_page_tree(roots)], ["1", "2"])


if __name__ == "__main__":
    unittest.main()
