"""Frontend assets: vendored libraries, module layout and static serving.

Tailwind is the single deliberate CDN dependency; everything else the dashboard
needs must be served from /static so the app works offline or behind a proxy.
"""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_module

ROOT = Path(__file__).parent.parent
INDEX = ROOT / "static" / "index.html"

# Tailwind is intentionally NOT vendored: it is loaded from cdn.tailwindcss.com
ALLOWED_EXTERNAL = {"https://cdn.tailwindcss.com"}

REQUIRED_VENDOR = [
    "static/vendor/fontawesome/css/all.min.css",
    "static/vendor/fontawesome/webfonts/fa-solid-900.woff2",
    "static/vendor/fontawesome/webfonts/fa-brands-400.woff2",
    "static/vendor/fontawesome/webfonts/fa-regular-400.woff2",
    "static/vendor/vue.global.prod.js",
    "static/vendor/chart.umd.js",
    "static/vendor/markdown-it.min.js",
    "static/css/style.css",
]

# The dashboard is split into ES modules (no bundler): every import target must
# exist, otherwise the page mounts nothing at all.
REQUIRED_MODULES = [
    "static/js/app.js",
    "static/js/store.js",
    "static/js/api.js",
    "static/js/ui.js",
    "static/js/markdown.js",
    "static/js/components/shell.js",
    "static/js/components/auth.js",
    "static/js/components/alerts.js",
    "static/js/components/dashboard.js",
    "static/js/components/reports.js",
    "static/js/components/history.js",
    "static/js/components/admin.js",
]

JS_DIR = ROOT / "static" / "js"


class TestVendoredAssets:
    def test_index_only_loads_tailwind_externally(self):
        html = INDEX.read_text(encoding="utf-8")
        external = set(re.findall(r'(?:src|href)="(https?://[^"]+)"', html))
        assert external - ALLOWED_EXTERNAL == set(), (
            "index.html must vendor every asset except Tailwind: "
            + ", ".join(sorted(external - ALLOWED_EXTERNAL))
        )
        assert "https://cdn.tailwindcss.com" in external

    def test_tailwind_is_not_vendored(self):
        assert not (ROOT / "static/vendor/tailwind.js").exists()

    def test_all_vendor_files_present_and_nonempty(self):
        for rel in REQUIRED_VENDOR:
            path = ROOT / rel
            assert path.exists(), f"missing vendored asset: {rel}"
            assert path.stat().st_size > 1000, f"suspiciously small asset: {rel}"

    def test_fontawesome_webfonts_resolve_relatively(self):
        css = (ROOT / "static/vendor/fontawesome/css/all.min.css").read_text()
        assert "../webfonts/" in css
        fonts_dir = ROOT / "static/vendor/fontawesome/webfonts"
        for ref in set(re.findall(r"\.\./webfonts/([\w.-]+)", css)):
            assert (fonts_dir / ref).exists(), f"font not vendored: {ref}"


class TestModuleGraph:
    """Relative imports between front-end modules must resolve on disk."""

    def test_index_loads_the_app_as_an_es_module(self):
        html = INDEX.read_text(encoding="utf-8")
        assert re.search(r'<script\s+type="module"\s+src="/static/js/app\.js', html), (
            "app.js must be loaded as a module (it uses import/export)"
        )

    def test_all_required_modules_exist(self):
        for rel in REQUIRED_MODULES:
            assert (ROOT / rel).exists(), f"missing module: {rel}"

    def test_relative_imports_resolve(self):
        for source in JS_DIR.rglob("*.js"):
            text = source.read_text(encoding="utf-8")
            for target in re.findall(r'from\s+"(\./[^"]+|\.\./[^"]+)"', text):
                resolved = (source.parent / target).resolve()
                assert resolved.exists(), f"{source.relative_to(ROOT)} imports {target}, which is missing"

    def test_modules_do_not_use_bare_specifiers(self):
        # Without a bundler, `import x from "vue"` would fail in the browser:
        # Vue comes from the vendored global build.
        for source in JS_DIR.rglob("*.js"):
            for target in re.findall(r'from\s+"([^".][^"]*)"', source.read_text(encoding="utf-8")):
                pytest.fail(f"{source.relative_to(ROOT)} uses bare import '{target}'")

    def test_vue_global_build_is_loaded_before_the_app(self):
        html = INDEX.read_text(encoding="utf-8")
        assert html.index("vue.global.prod.js") < html.index("static/js/app.js"), (
            "the modules read window.Vue at import time"
        )


class TestNoDeadMarkup:
    def test_login_is_still_in_the_app(self):
        # Deliberate: /static and / are not auth-gated, so the sign-in form and
        # the forced password change stay inside the SPA.
        auth = (ROOT / "static/js/components/auth.js").read_text(encoding="utf-8")
        assert "doLogin" in auth and "doForcedChange" in auth

    def test_index_has_no_leftover_legacy_tabs(self):
        html = INDEX.read_text(encoding="utf-8")
        for fragment in ("currentTab", "showMobileMenu", "static/vendor/tailwind.js"):
            assert fragment not in html, f"stale markup reference: {fragment}"


class TestAssetsServed:
    @pytest.fixture
    def client(self):
        # No lifespan: static mount + middleware are enough here
        return TestClient(server_module.app)

    def test_vendor_assets_ok(self, client):
        for rel in REQUIRED_VENDOR:
            resp = client.get("/" + rel)
            assert resp.status_code == 200, f"{rel} -> {resp.status_code}"
            assert len(resp.content) > 1000, f"{rel} served empty"

    def test_js_modules_are_served(self, client):
        for rel in REQUIRED_MODULES:
            resp = client.get("/" + rel)
            assert resp.status_code == 200, f"{rel} -> {resp.status_code}"

    def test_index_served(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert "https://cdn.tailwindcss.com" in resp.text
