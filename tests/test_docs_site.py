"""Check the generated documentation with KCI_DOCS_OUTPUT set to its directory."""

import json
import os
import unittest
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

SITE = Path(os.environ.get("KCI_DOCS_OUTPUT", "public"))
DOCS = Path(__file__).resolve().parents[1] / "docs"


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.elements = []
        self.links = []
        self.navs = []
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.elements.append((tag, attrs))
        if tag == "nav":
            self.navs.append(attrs.get("aria-label"))
        if tag == "a":
            self.links.append((attrs, self.navs[-1] if self.navs else None))

    def handle_endtag(self, tag):
        if tag == "nav":
            self.navs.pop()

    def nav_links(self, label):
        return [attrs for attrs, nav in self.links if nav == label]


@unittest.skipUnless(SITE.is_dir(), "Build the documentation and set KCI_DOCS_OUTPUT")
class DocumentationSiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Page(SITE / "index.html")
        cls.base_url = next(
            attrs["href"]
            for tag, attrs in cls.home.elements
            if tag == "link" and attrs.get("rel") == "canonical"
        )
        cls.routes = [""] + [
            path.stem + "/"
            for path in sorted(DOCS.glob("*.md"))
            if path.stem not in ("_index", "search")
        ]

    def test_every_guide_is_in_both_documentation_menus(self):
        expected = {
            urlparse(urljoin(self.base_url, route)).path for route in self.routes
        }
        for route in self.routes:
            page = Page(SITE / route / "index.html")
            for label in ("Documentation", "Mobile documentation"):
                with self.subTest(route=route, menu=label):
                    links = page.nav_links(label)
                    self.assertEqual(len(links), len(expected))
                    self.assertEqual(
                        {urlparse(link["href"]).path for link in links}, expected
                    )
                    current = [
                        link["href"]
                        for link in links
                        if link.get("aria-current") == "page"
                    ]
                    self.assertEqual(
                        current, [urlparse(urljoin(self.base_url, route)).path]
                    )

    def test_compact_header_and_accessible_page_structure(self):
        for route in self.routes + ["search/"]:
            with self.subTest(route=route):
                page = Page(SITE / route / "index.html")
                self.assertEqual(len(page.nav_links("Main")), 3)
                self.assertEqual(sum(tag == "h1" for tag, _ in page.elements), 1)
                self.assertTrue(
                    any(
                        tag == "main"
                        and attrs.get("id") == "main-content"
                        and attrs.get("tabindex") == "-1"
                        for tag, attrs in page.elements
                    )
                )
                self.assertTrue(
                    any(attrs.get("class") == "skip-link" for attrs, _ in page.links)
                )
                self.assertTrue(
                    any(
                        tag == "details"
                        and attrs.get("class") == "mobile-docs-menu"
                        and "open" not in attrs
                        for tag, attrs in page.elements
                    )
                )

    def test_navigation_links_resolve_with_the_configured_base_path(self):
        base = urlparse(self.base_url)
        for route in self.routes + ["search/"]:
            page = Page(SITE / route / "index.html")
            for link, nav in page.links:
                if nav not in ("Main", "Documentation", "Mobile documentation"):
                    continue
                target = urlparse(urljoin(self.base_url, link["href"]))
                if target.netloc != base.netloc:
                    continue
                with self.subTest(route=route, link=link["href"]):
                    self.assertTrue(target.path.startswith(base.path))
                    relative = target.path[len(base.path) :]
                    self.assertTrue((SITE / relative / "index.html").is_file())

    def test_new_template_ids_are_unique(self):
        for route in ("", "gate/", "search/"):
            page = Page(SITE / route / "index.html")
            ids = Counter(attrs["id"] for _, attrs in page.elements if "id" in attrs)
            with self.subTest(route=route):
                self.assertEqual(
                    {key for key, count in ids.items() if count > 1}, set()
                )

    def test_search_index_includes_every_command_guide(self):
        index = json.loads((SITE / "index.json").read_text(encoding="utf-8"))
        paths = {urlparse(item["permalink"]).path for item in index}
        expected = {
            urlparse(urljoin(self.base_url, route)).path
            for route in self.routes
            if route
        }
        self.assertEqual(paths, expected)
        self.assertTrue(all(item["content"] for item in index))


if __name__ == "__main__":
    unittest.main()
