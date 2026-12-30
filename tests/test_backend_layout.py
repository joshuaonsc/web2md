"""The browser backend is laid out over several modules (DESIGN.md 5.22). Its
settings have one home, and every module reads them there at the moment it
needs them."""

import ast
from pathlib import Path

import reddit2md_playwright as backend
import reddit2md_settings as settings

REPO = Path(__file__).resolve().parent.parent
MODULES = sorted(REPO.glob("reddit2md_*.py"))


def _settings():
    tree = ast.parse((REPO / "reddit2md_settings.py").read_text())
    return [
        target.id
        for node in tree.body if isinstance(node, ast.Assign)
        for target in node.targets
    ]


def test_the_backend_is_the_eight_modules_the_design_notes_name():
    names = sorted(path.name for path in MODULES)
    assert names == [
        "reddit2md_continuation.py", "reddit2md_coverage.py", "reddit2md_expand.py",
        "reddit2md_listing.py", "reddit2md_page_js.py", "reddit2md_playwright.py",
        "reddit2md_settings.py", "reddit2md_time.py",
    ]
    design = (REPO / "DESIGN.md").read_text()
    for name in names:
        assert f"| `{name}` |" in design, name


def test_a_setting_is_offered_by_the_settings_module_alone():
    # A test that set one on the module that used to hold them would change
    # nothing and still pass. Without the name there, it stops with an error.
    names = _settings()
    assert len(names) > 20
    for name in names:
        assert hasattr(settings, name)
        assert not hasattr(backend, name), name


def test_no_module_copies_a_setting_when_it_is_imported():
    # `from reddit2md_settings import NAME` would keep the value NAME had at
    # import, and a later change to the setting would not reach that module.
    for path in MODULES:
        for node in ast.walk(ast.parse(path.read_text())):
            copied = isinstance(node, ast.ImportFrom) and node.module == "reddit2md_settings"
            assert not copied, path.name


def test_every_read_of_a_setting_goes_through_the_settings_module():
    names = set(_settings())
    for path in MODULES:
        if path.name == "reddit2md_settings.py":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            bare = isinstance(node, ast.Name) and node.id in names
            assert not bare, (path.name, getattr(node, "id", None))


def test_the_scraper_class_still_has_the_methods_that_moved():
    for name in ("_load_comments", "_follow_deeplinks", "_open_and_scrape", "fetch"):
        assert callable(getattr(backend.PlaywrightFetcher, name))
