"""Check the generated documentation with KCI_DOCS_OUTPUT set to its directory."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

SITE = Path(os.environ.get("KCI_DOCS_OUTPUT", "public"))
DOCS = Path(__file__).resolve().parents[1] / "docs"
FORM_ROUTE = "use-cases/report/"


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
        if tag == "a" and "href" in attrs:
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
        cls.routes = ["", "use-cases/"] + [
            path.stem + "/"
            for path in sorted(DOCS.glob("*.md"))
            if path.stem not in ("_index", "search")
        ]
        cls.report_routes = [
            path.parent.relative_to(SITE).as_posix() + "/"
            for path in sorted((SITE / "use-cases").glob("*/index.html"))
            if path != SITE / FORM_ROUTE / "index.html"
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
        for route in self.routes + ["search/", FORM_ROUTE] + self.report_routes:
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
        for route in self.routes + ["search/", FORM_ROUTE] + self.report_routes:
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
        for route in ("", "gate/", "search/", "use-cases/", FORM_ROUTE):
            page = Page(SITE / route / "index.html")
            ids = Counter(attrs["id"] for _, attrs in page.elements if "id" in attrs)
            with self.subTest(route=route):
                self.assertEqual(
                    {key for key, count in ids.items() if count > 1}, set()
                )

    def test_use_case_collection_lists_reports_and_links_to_the_form(self):
        collection = Page(SITE / "use-cases/index.html")
        links = {urljoin(self.base_url, attrs["href"]) for attrs, _ in collection.links}
        form_link = urlparse(urljoin(self.base_url, FORM_ROUTE)).path
        self.assertFalse(any(tag == "form" for tag, _ in collection.elements))
        self.assertFalse(
            any(
                tag == "script" and "use-case-report" in attrs.get("src", "")
                for tag, attrs in collection.elements
            )
        )
        self.assertEqual(
            [
                attrs["href"]
                for attrs, _ in collection.links
                if attrs.get("id") == "report"
            ],
            [form_link],
        )
        self.assertEqual(
            {
                urljoin(self.base_url, attrs["href"])
                for attrs, _ in collection.links
                if attrs.get("class") == "case-summary"
            },
            {urljoin(self.base_url, route) for route in self.report_routes},
        )
        form_page = Page(SITE / FORM_ROUTE / "index.html")
        self.assertIn(
            urlparse(urljoin(self.base_url, "use-cases/")).path,
            [attrs["href"] for attrs in form_page.nav_links("Breadcrumb")],
        )
        self.assertIn(form_link, [attrs["href"] for attrs, _ in self.home.links])
        for route in self.report_routes:
            with self.subTest(route=route):
                self.assertIn(urljoin(self.base_url, route), links)
                report = Page(SITE / route / "index.html")
                self.assertIn(form_link, [attrs["href"] for attrs, _ in report.links])
                self.assertIn(
                    urlparse(urljoin(self.base_url, "use-cases/")).path,
                    [link["href"] for link in report.nav_links("Breadcrumb")],
                )
                for label in ("Documentation", "Mobile documentation"):
                    current = [
                        link["href"]
                        for link in report.nav_links(label)
                        if link.get("aria-current") == "location"
                    ]
                    self.assertEqual(
                        current, [urlparse(urljoin(self.base_url, "use-cases/")).path]
                    )

    def test_existing_report_offers_only_a_change_request(self):
        index = json.loads((SITE / "index.json").read_text(encoding="utf-8"))
        titles = {item["permalink"]: item["title"] for item in index}
        collection = Page(SITE / "use-cases/index.html")
        for route in self.report_routes:
            page = Page(SITE / route / "index.html")
            permalink = urljoin(self.base_url, route)
            title = titles[permalink]
            draft = any(attrs.get("title") == "Draft" for _, attrs in page.elements)
            with self.subTest(report=route):
                label = f"Suggest a change for {title} on GitHub"
                links = [
                    attrs
                    for attrs, _ in page.links
                    if attrs.get("class") == "case-change"
                ]
                if draft:
                    self.assertFalse(links)
                    continue
                self.assertEqual(len(links), 1)
                self.assertEqual(links[0]["aria-label"], label)
                url = urlparse(links[0]["href"])
                self.assertIn(
                    url.geturl(), {attrs["href"] for attrs, _ in collection.links}
                )
                self.assertEqual(
                    (url.scheme, url.netloc, url.path),
                    ("https", "github.com", "/kernelci/kci-dev/issues/new"),
                )
                query = parse_qs(url.query, strict_parsing=True)
                self.assertEqual(query["template"], ["user-case.md"])
                self.assertEqual(query["title"], [f"Change request: {title}"])
                self.assertIn(permalink, query["body"][0])
                self.assertRegex(
                    query["body"][0], r"(?m)^Source: `docs/use-cases/[^\n]+`$"
                )
        for path in ["use-cases/"] + self.report_routes:
            self.assertNotIn(
                "Request removal", (SITE / path / "index.html").read_text()
            )

    def test_review_links_wait_for_the_required_report_fields(self):
        page = Page(SITE / FORM_ROUTE / "index.html")
        links = {attrs.get("id"): attrs for tag, attrs in page.elements if tag == "a"}
        for link_id in ("review-link", "direct-review"):
            with self.subTest(link=link_id):
                self.assertNotIn("href", links[link_id])
                self.assertEqual(links[link_id]["target"], "_top")
        address = next(
            attrs
            for tag, attrs in page.elements
            if tag == "input" and attrs.get("id") == "review-address"
        )
        self.assertIn("readonly", address)
        self.assertFalse(address.get("value"))

    def test_native_review_requires_a_nonblank_title_and_description(self):
        page = Page(SITE / FORM_ROUTE / "index.html")
        form = next(attrs for tag, attrs in page.elements if tag == "form")
        self.assertEqual(form["id"], "report")
        self.assertEqual(form["method"].lower(), "get")
        self.assertEqual(
            form["action"], "https://github.com/kernelci/kci-dev/issues/new"
        )
        self.assertNotIn("hidden", form)
        self.assertNotIn("novalidate", form)
        submit = next(
            attrs
            for tag, attrs in page.elements
            if tag == "button" and attrs.get("id") == "native-review"
        )
        self.assertEqual(submit["type"], "submit")
        self.assertNotIn("formnovalidate", submit)
        inputs = [attrs for tag, attrs in page.elements if tag in ("input", "textarea")]
        self.assertEqual(
            [item["value"] for item in inputs if item.get("name") == "template"],
            ["user-case.md"],
        )
        self.assertEqual(
            [item["name"] for item in inputs if "required" in item], ["title", "body"]
        )
        company = next(item for item in inputs if item.get("id") == "case-company")
        self.assertEqual(company["autocomplete"], "organization")
        self.assertNotIn("required", company)
        self.assertTrue(
            any(
                tag == "label" and attrs.get("for") == company["id"]
                for tag, attrs in page.elements
            )
        )
        for name in ("title", "body"):
            with self.subTest(field=name):
                fields = [item for item in inputs if item.get("name") == name]
                self.assertEqual(len(fields), 1)
                field = fields[0]
                self.assertEqual(field["type"], "text")
                self.assertFalse(field.get("value"))
                self.assertNotRegex("   ", "^(?:" + field["pattern"] + ")$")
                self.assertRegex("CIP arm64", "^(?:" + field["pattern"] + ")$")
                self.assertNotIn("readonly", field)
                self.assertNotIn("disabled", field)
                self.assertIn(("label", {"for": field["id"]}), page.elements)

    def test_examples_are_placeholders_in_empty_report_fields(self):
        page = Page(SITE / FORM_ROUTE / "index.html")
        inputs = {
            attrs.get("id"): attrs for tag, attrs in page.elements if tag == "input"
        }
        for field_id in ("case-title", "case-story", "case-company"):
            with self.subTest(field=field_id):
                field = inputs[field_id]
                self.assertTrue(field["placeholder"].strip())
                self.assertFalse(field.get("value"))
        self.assertIn("memfd_test", inputs["case-story"]["placeholder"])
        self.assertNotIn(
            "case-example", inputs["case-story"]["aria-describedby"].split()
        )
        self.assertFalse(
            any(attrs.get("id") == "case-example" for _, attrs in page.elements)
        )

    def test_search_index_includes_every_guide_and_report(self):
        index = json.loads((SITE / "index.json").read_text(encoding="utf-8"))
        paths = {urlparse(item["permalink"]).path for item in index}
        expected = {
            urlparse(urljoin(self.base_url, route)).path
            for route in self.routes + self.report_routes
            if route not in ("", "use-cases/")
        }
        self.assertEqual(paths, expected)
        self.assertTrue(all(item["content"] for item in index))

    @unittest.skipUnless(shutil.which("hugo"), "Hugo is required for the preview build")
    def test_preview_uses_the_live_label_without_an_unmerged_template(self):
        with tempfile.TemporaryDirectory() as dest:
            subprocess.run(
                [
                    "hugo",
                    "--noBuildLock",
                    "--environment",
                    "development",
                    "--theme",
                    "PaperMod",
                    "--destination",
                    dest,
                ],
                cwd=DOCS.parent,
                check=True,
                capture_output=True,
            )
            page = Page(Path(dest) / FORM_ROUTE / "index.html")
            catalog = Page(Path(dest) / "use-cases/index.html")
        hidden = {
            a["name"]: a["value"]
            for tag, a in page.elements
            if tag == "input" and a.get("type") == "hidden"
        }
        self.assertEqual(hidden, {"labels": "user-case"})
        self.assertIn(
            ("input", "body"), [(tag, a.get("name")) for tag, a in page.elements]
        )
        links = [
            a for a, _ in catalog.links if "/kernelci/kci-dev/issues/new?" in a["href"]
        ]
        self.assertTrue(links)
        for link in links:
            query = parse_qs(urlparse(link["href"]).query)
            self.assertEqual(query["labels"], ["user-case"])
            self.assertNotIn("template", query)
            if link.get("class") == "case-change":
                self.assertIn("What should change?", query["body"][0])


if __name__ == "__main__":
    unittest.main()
