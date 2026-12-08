"""Frontend assets are self-hosted and served correctly.

Tailwind is the one deliberate exception: it is loaded from cdn.tailwindcss.com.
Everything else (Font Awesome, Vue, Chart.js, markdown-it) must stay vendored.
"""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_module

ROOT = Path(__file__).parent.parent
INDEX = ROOT / "static" / "index.html"

# Tailwind is intentionally NOT here: it comes from cdn.tailwindcss.com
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


class TestSelfHostedAssets:
    def test_index_only_loads_tailwind_externally(self):
        html = INDEX.read_text(encoding="utf-8")
        external = set(re.findall(r'(?:src|href)="(https?://[^"]+)"', html))
        assert external - ALLOWED_EXTERNAL == set(), (
            "index.html must vendor every asset except Tailwind "
            "(offline/proxy safety): " + ", ".join(sorted(external - ALLOWED_EXTERNAL))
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
        # The relative target must exist from css/ dir
        fonts_dir = ROOT / "static/vendor/fontawesome/webfonts"
        for ref in set(re.findall(r"\.\./webfonts/([\w.-]+)", css)):
            assert (fonts_dir / ref).exists(), f"font not vendored: {ref}"


class TestAssetsServed:
    @pytest.fixture
    def client(self):
        # No lifespan: static mount + middleware are enough here
        return TestClient(server_module.app)

    def test_vendor_assets_public_and_ok(self, client):
        # /static/** must be reachable WITHOUT authentication
        for rel in REQUIRED_VENDOR:
            url = "/" + rel
            resp = client.get(url)
            assert resp.status_code == 200, f"{url} -> {resp.status_code}"
            assert len(resp.content) > 1000, f"{url} served empty"

    def test_index_served(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert "https://cdn.tailwindcss.com" in resp.text
