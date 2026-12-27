"""Build both sides of the demo in a fresh, isolated regression database only."""

from datetime import UTC, datetime, timedelta
from os import environ
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text

from aix.db import engine
from tests.aix02_authorization import request, upload
from tests.aix03_trade import mock_provider
from tests.aix04_gateway import chat
from tests.aix06_after_sales import delivery
from tests.aix_buyer_browser import plan_data, upload_cover
from tests.aix_buyer_fulfillment import schedule
from tests.aix_buyer_workbench import buyer_data, check_reads
from tests.aix_commercial_browser import prepare
from tests.aix_market_browser import seed_market
from tests.aix_pool_evidence import expire
from tests.aix_wallet import wallet_edges, wallet_fixture
from tests.scratch import verify_scratch


def sample(client):
    target = verify_scratch("DATABASE_URL", "aix", "aix_regression")
    if not __debug__ or engine().url != target or client.base_url.host != "127.0.0.1":
        raise RuntimeError("Only a local regression server can create demo data")
    with engine().connect() as db:
        if db.scalar(text("SELECT EXISTS (SELECT FROM users)")):
            raise RuntimeError("The demo requires a fresh database")

    with patch.dict(environ, AIX_TOKEN_PROVIDER_COUNTRY="CN"), patch("aix.token.call_provider", side_effect=mock_provider):
        data = seed_market(client)
        schedule(client, data)
        plan_data(client, data)
        api_product = data.completed["snapshot"]
        offers = [*data.gpus, {"id": api_product["product_id"], "supplier_id": api_product["supplier_id"]}]
        for offer in offers:
            request(
                client, "PUT", f"/admin/products/{offer['id']}/region-scope", data.operator,
                json={"deployment_country": "CN", "service_countries": ["CN"]},
            )
            upload_cover(client, offer, data.seller, "quote.jpg" if offer["id"] == api_product["product_id"] else "list.jpg")
        upload_cover(client, data.models[0], data.model_seller, "product.jpg")
        wallet_fixture(client, data)
        wallet_edges(client, data)
        # Keep the new quotes and orders in the same workspace as the monthly bill.
        buyer_data(client, data)
        model = request(client, "GET", f"/orders/{data.model_order}", data.buyer).json()
        chat(client, model, data.buyer, str(uuid4()))
        path = f"/orders/{data.opened['id']}"
        delivery(client, path, data.seller, upload(client, path, "DELIVERY", data.seller))
        schedule(client, data, start=datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=15))
        thread = f"/rfqs/{data.multi['id']}/messages"
        request(client, "POST", thread, data.buyer, status=201, json={"body": "演示询价 · 4 张卡连续使用 12 小时，请确认开通费用。"})
        request(client, "POST", thread, data.seller, status=201, json={"body": "演示报价已更新，开通费 6 元已计入总价。"})
        cases = check_reads(client, data)
        ops, finance, seller, buyer, vendor, sku, api, pool, order = prepare(client)
        expire(pool)

    accounts = {
        "buyer": data.buyer_account,
        "supplier": data.seller_account,
        "operations": ops,
        "finance": finance,
        "renewal": seller,
        "empty": data.empty,
    }
    return accounts, {
        "buyer": buyer, "vendor": vendor, "gpu": sku["id"], "model": api["id"],
        "supplier": sku["supplier_id"], "pool": pool, "handover": order,
        "quotes": cases.multi, "waiting": cases.ask, "expired": cases.expired,
        "verifying": cases.pending, "unpaid": cases.held, "running": data.running, "delivery": data.opened["id"],
        "api": cases.model, "completed": cases.completed, "orders": len(cases.orders),
    }
