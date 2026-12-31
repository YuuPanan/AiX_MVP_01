"""Serve the workbench and its runtime assets alongside the business API."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

DESIGN_DIR = Path(__file__).resolve().parent.parent / "AIX-UI-SVG-Sources"
APP_ASSETS = dict.fromkeys(
    ("main.js", "network.js", "storage.js", "i18n.js", "trade.js", "orders.js", "purchase-orders.js", "supplier.js", "analytics.js", "monitor.js", "notifications.js",
     "compare.js", "solutions.js", "regions.js", "wallet.js", "operations.js", "region-review.js", "catalog-checks.js",
     "navigation.js", "product-ui.js", "pricing.js", "order-ui.js", "order-resources.js"),
    "text/javascript",
)
APP_ASSETS["source.css"] = "text/css"
APP_ASSETS["buyer.css"] = APP_ASSETS["design.css"] = APP_ASSETS["market.css"] = "text/css"
APP_ASSETS["market.js"] = APP_ASSETS["listing.js"] = "text/javascript"
APP_ASSETS["icons.js"] = APP_ASSETS["market-search.js"] = "text/javascript"
APP_ASSETS["land.json"] = "application/json"
APP_ASSETS["mobile.css"] = "text/css"
APP_ASSETS["supplier-ui.css"] = "text/css"
APP_ASSETS["supplier-ui.js"] = "text/javascript"
APP_ASSETS["mobile-trade.js"] = "text/javascript"
APP_ASSETS["zh-CN.json"] = APP_ASSETS["en.json"] = "application/json"
MOBILE_ARTWORK = {
    "list.jpg",
    "product.jpg",
    "quote.jpg",
    "search.svg",
    "clipboard.svg",
    "home.svg",
    "message.svg",
    "user.svg",
    "back.svg",
    "pin.svg",
    "cpu.svg",
    "memory.svg",
    "server.svg",
    "minus.svg",
    "plus.svg",
}
# Full-screen mockups stay in the design sources, never in the public icon list.
ARTWORK = {
    "aix_favicon.svg",
    "aix_monitor_icon.svg",
    "aix_monitor_icon_active.svg",
    "aix_notifications_icon.svg",
    "aix_notifications_icon_active.svg",
    "aix_supplier_icons.svg",
}
PORTAL_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
ASSET_HEADERS = {**PORTAL_HEADERS, "Cache-Control": "no-cache"}
SVG_HEADERS = {**ASSET_HEADERS, "Content-Security-Policy": "sandbox; default-src 'none'; frame-ancestors 'none'"}


def install_portal(app: FastAPI) -> None:
    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/source/", methods=["GET", "HEAD"], include_in_schema=False)
    def index():
        page = DESIGN_DIR / "app" / "index.html"
        if not page.is_file():
            raise HTTPException(503, "SVG workbench is unavailable")
        headers = {**PORTAL_HEADERS, "Cache-Control": "no-store"}
        return FileResponse(page, media_type="text/html", headers=headers)

    @app.api_route("/mobile/", methods=["GET", "HEAD"], include_in_schema=False)
    def mobile_index():
        page = DESIGN_DIR / "app" / "mobile.html"
        if not page.is_file():
            raise HTTPException(503, "Mobile frontend is unavailable")
        return FileResponse(page, media_type="text/html", headers={**PORTAL_HEADERS, "Cache-Control": "no-store"})

    @app.api_route("/mobile/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    def mobile_artwork(name: str):
        if name not in MOBILE_ARTWORK:
            raise HTTPException(404, "Artwork not found")
        asset = DESIGN_DIR / "app" / "mobile-assets" / name
        if not asset.is_file():
            raise HTTPException(404, "Artwork not found")
        if name.endswith(".svg"):
            return FileResponse(asset, media_type="image/svg+xml", headers=SVG_HEADERS)
        return FileResponse(asset, media_type="image/jpeg", headers=ASSET_HEADERS)

    @app.api_route("/source/app/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    def app_asset(name: str):
        path = DESIGN_DIR / "app" / name
        if name not in APP_ASSETS or not path.is_file():
            raise HTTPException(404, "Asset not found")
        return FileResponse(path, media_type=APP_ASSETS[name], headers=ASSET_HEADERS)

    @app.api_route("/source/design/{name:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def design_asset(name: str):
        path = DESIGN_DIR / name
        if name not in ARTWORK or not path.is_file():
            raise HTTPException(404, "Artwork not found")
        return FileResponse(path, media_type="image/svg+xml", headers=SVG_HEADERS)
