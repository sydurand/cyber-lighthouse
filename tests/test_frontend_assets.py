"""Frontend assets are self-hosted (no public CDN) and served correctly."""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_module

ROOT = Path(__file__).parent.parent
INDEX = ROOT / "static" / "index.html"

REQUIRED_VENDOR = [
    "static/vendor/tailwind.js",
    "static/vendor/fontawesome/css/all.min.css",
    "static/vendor/fontawesome/webfonts/fa-solid-900.woff2",
    "static/vendor/fontawesome/webfonts/fa-brands-400.woff2",
    "static/vendor/fontawesome/webfonts/fa-regular-400.woff2",
    "static/vendor/vue.global.prod.js",
    "static/vendor/chart.umd.js",
    "static/vendor/markdown-it.min.js",
    "static/css/style.css",
]


class TestNoCdnDependency:
    def test_index_has_no_external_asset_urls(self):
        html = INDEX.read_text(encoding="utf-8")
        external = re.findall(r'(?:src|href)="(https?://[^"]+)"', html)
        assert external == [], (
            "index.html must not reference external CDNs (offline/proxy safety): "
            + ", ".join(external)
        )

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
        assert "/static/vendor/tailwind.js" in resp.text
