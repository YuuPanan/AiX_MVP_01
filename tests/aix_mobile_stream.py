"""Exercise mobile text streaming on live loopback Web and marked PostgreSQL."""

from argparse import ArgumentParser
import asyncio
from collections import Counter
from decimal import Decimal
import json
from os import environ
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright
from sqlalchemy.orm import Session

from aix.db import engine
from aix.identity import create_operator
from tests.aix02_authorization import create_company, credentials, login, request
from tests.aix03_trade import mock_provider
from tests.aix07_recovery import ROOT, clean_env
from tests.aix08_browser import browser_login, button, view
from tests.aix10_second_model import ALPHA, BETA, SyntheticResponse, buy, product_for, reject, supplier
from tests.aix10_stream import expect_repeat, ledger, local_web, reconcile, usage_row
from tests.scratch import verify_scratch


class ControlledResponse(SyntheticResponse):
    def __init__(self, model, native_model, *, terminal=True):
        super().__init__(model, native_model, f"qa-mobile-text-{uuid4()}")
        self.terminal = terminal
        self.release = Event()
        self.closed = Event()

    async def __aiter__(self):
        frames = super().__aiter__()
        yield await anext(frames)
        while not self.release.is_set():
            await asyncio.sleep(0.02)
        async for frame in frames:
            if self.terminal or frame != b"data: [DONE]\r\n\r\n":
                yield frame

    async def aclose(self):
        self.closed.set()


def send_from_browser(page, order, prompt, *, status=200, streamed=True):
    page.get_by_label("提示词").fill(prompt)
    path = f"/model-gateway/{order['snapshot']['specification']['model']}/chat/completions"
    with page.expect_response(lambda r: r.url.endswith(path) and r.request.method == "POST") as response:
        button(page, "调用模型").click()
    result = response.value
    body = result.request.post_data_json
    assert result.status == status and body["order_id"] == order["id"], (result.status, body)
    assert body.get("stream", False) is streamed and body["messages"][-1]["content"] == prompt
    usage_id = result.headers["x-aix-usage-id"] if streamed else result.json()["usage"]["id"]
    return result.request.headers["idempotency-key"], usage_id


def check_pending(client, order, buyer, usage_id, billed_before):
    row = usage_row(client, order, buyer, usage_id)
    assert row["status"] == "PENDING" and row["amount"] is None
    assert ledger(client, order, buyer)["billable_units"] == billed_before


def check_disconnect(client, order, buyer, usage_id, upstream, billed_before):
    assert upstream.closed.wait(5), "Browser left the old upstream open"
    deadline = monotonic() + 5
    row = usage_row(client, order, buyer, usage_id)
    while row["status"] == "PENDING" and monotonic() < deadline:
        sleep(0.04)
        row = usage_row(client, order, buyer, usage_id)
    assert row["status"] == "REVIEW_REQUIRED" and row["review_reason"] == "CLIENT_DISCONNECT", row
    assert row["amount"] is None and ledger(client, order, buyer)["billable_units"] == billed_before


def browser_checks(client, page, buyer_account, purchaser, other_company, operator, orders, streams, calls, output_dir):
    company, buyer = purchaser
    alpha, beta = orders
    base = str(client.base_url).rstrip("/")
    browser_login(page, base, buyer_account, "market", mobile=True)

    def switch_company(company_id):
        view(page, "profile")
        page.locator("select[data-workspace]").select_option(company_id + ":buyer")
        expect(page).to_have_url(base + "/mobile/#market")
        expect(page.locator("[data-search]")).to_be_visible()

    switch_company(company)
    view(page, f"orders/{alpha['id']}")
    selector = page.get_by_label("流式接收")
    reply = page.locator("[data-model-output]")
    status = page.locator("[data-model-status]")
    stop = button(page, "停止接收")
    expect(selector).to_be_visible()
    expect(selector).not_to_be_checked()
    _, default_id = send_from_browser(page, alpha, "alpha-default", streamed=False)
    expect(reply).to_have_text("Synthetic response")
    assert usage_row(client, alpha, buyer, default_id)["streamed"] is False
    print(f"PASS mobile default remains non-streaming and is routed to alpha, usage {default_id}")

    for model, order, billed_before in ((ALPHA, alpha, 1), (BETA, beta, 0)):
        view(page, f"orders/{order['id']}")
        selector.check()
        prompt = f"{model.name}-terminal"
        key, usage_id = send_from_browser(page, order, prompt)
        expect(reply).to_have_text(f"合成响应 {model.name}")
        expect(status).to_contain_text("正在接收流式回复")
        check_pending(client, order, buyer, usage_id, billed_before)
        reply.scroll_into_view_if_needed()
        page.screenshot(path=output_dir / f"{model.name}-partial.png")
        streams[prompt].release.set()
        expect(status).to_contain_text("流式回复已完成")
        expect(stop).to_be_hidden()
        row = usage_row(client, order, buyer, usage_id)
        units = 1 if model.unit == "REQUEST" else model.completion_tokens
        assert row["status"] == "RECORDED" and row["streamed"] is True
        assert row["provider_model"] == f"qa-{model.name}-native-text"
        assert Decimal(row["amount"]) == units * Decimal(model.price) and row["currency"] == model.order_currency
        expect_repeat(client, order, buyer, prompt, key, usage_id)
        assert ledger(client, order, buyer)["billable_units"] == billed_before + units and calls[prompt] == 1
        print(f"PASS mobile {model.name} order {order['id']}: partial not charged, terminal {usage_id} "
              f"recorded once at {row['amount']} {row['currency']}, native model {row['provider_model']}")

    view(page, f"orders/{alpha['id']}")
    selector.check()
    stopped = send_from_browser(page, alpha, "alpha-stop")
    expect(reply).to_have_text("合成响应 alpha")
    stop.click()
    expect(status).to_contain_text("已停止接收")
    check_disconnect(client, alpha, buyer, stopped[1], streams["alpha-stop"], 2)
    assert send_from_browser(page, alpha, "alpha-stop", status=409) == stopped
    expect(status).to_have_text("用量待运营复核。")
    assert reconcile(client, operator, stopped[1], outcome="NO_CHARGE")["status"] == "NO_CHARGE"
    assert send_from_browser(page, alpha, "alpha-stop", status=409) == stopped
    expect(status).to_contain_text("未收费")
    assert calls["alpha-stop"] == 1 and ledger(client, alpha, buyer)["billable_units"] == 2
    print(f"PASS mobile stop: {stopped[1]} entered review and retried twice with the original key and one upstream call")

    _, missing_id = send_from_browser(page, alpha, "alpha-missing-terminal")
    expect(reply).to_have_text("合成响应 alpha")
    streams["alpha-missing-terminal"].release.set()
    expect(status).to_contain_text("用量待运营复核")
    missing = usage_row(client, alpha, buyer, missing_id)
    assert missing["status"] == "REVIEW_REQUIRED" and missing["amount"] is None
    assert ledger(client, alpha, buyer)["billable_units"] == 2
    print(f"PASS incomplete upstream terminal {missing_id} displayed review without adding a charge")

    for action in ("order", "organization"):
        view(page, f"orders/{beta['id']}")
        selector.check()
        prompt = f"beta-{action}-switch"
        previous = send_from_browser(page, beta, prompt)
        expect(reply).to_have_text("合成响应 beta")
        if action == "order":
            view(page, f"orders/{alpha['id']}")
            expect(reply).to_have_text("")
        else:
            switch_company(other_company)
            with page.expect_response(f"**/api/v1/orders/{beta['id']}?*") as denied:
                view(page, f"orders/{beta['id']}")
            assert denied.value.status == 404
            expect(page).to_have_url(base + "/mobile/#market")
            expect(reply).to_have_count(0)
            switch_company(company)
        check_disconnect(client, beta, buyer, previous[1], streams[prompt], BETA.completion_tokens)
        view(page, f"orders/{beta['id']}")
        expect(reply).to_have_text("")
        assert reconcile(client, operator, previous[1], outcome="NO_CHARGE")["status"] == "NO_CHARGE"
        if action == "order":
            expect(page.get_by_label("提示词")).to_have_value(prompt)
            expect(selector).to_be_checked()
            assert send_from_browser(page, beta, prompt, status=409) == previous
            expect(status).to_contain_text("未收费")
        else:
            expect(page.get_by_label("提示词")).to_have_value("")
            expect(selector).not_to_be_checked()
            expect_repeat(client, beta, buyer, prompt, *previous)
        assert calls[prompt] == 1 and ledger(client, beta, buyer)["billable_units"] == BETA.completion_tokens
        print(f"PASS {action} switch aborted {previous[1]}, neither view leaked text, and same-key recovery did not bill")
    page.get_by_label("提示词").scroll_into_view_if_needed()
    page.screenshot(path=output_dir / "mobile-stream-recovered.png")


def run(args):
    operator_account, buyer_account = credentials(), credentials()
    with Session(engine()) as db, db.begin():
        create_operator(db, **operator_account)

    calls, streams = Counter(), {}
    models = {model.name: model for model in (ALPHA, BETA)}
    settings = {model.name: model.settings("") for model in models.values()}

    async def send(upstream_request):
        body = json.loads(upstream_request.content)
        prompt = body["messages"][-1]["content"]
        model = models[prompt.split("-", 1)[0]]
        profile = settings[model.name]
        assert str(upstream_request.url) == profile[f"{model.prefix}PROVIDER_URL"]
        assert upstream_request.headers["Authorization"] == f"Bearer {profile[f'{model.prefix}PROVIDER_KEY']}"
        assert body["model"] == profile[f"{model.prefix}PROVIDER_MODEL"]
        assert body["stream"] is True and body["stream_options"] == {"include_usage": True}
        calls[prompt] += 1
        streams[prompt] = ControlledResponse(model, body["model"], terminal=prompt != "alpha-missing-terminal")
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=streams[prompt])

    transport = httpx.MockTransport(send)

    async def mock_request(_transport, req):
        return await transport.handle_async_request(req)

    def call_sync(config, messages, max_tokens):
        assert str(config.endpoint) == settings["alpha"]["AIX_TOKEN_PROVIDER_URL"]
        assert config.model == settings["alpha"]["AIX_TOKEN_PROVIDER_MODEL"] and messages[-1].content == "alpha-default"
        return mock_provider(config, messages, max_tokens)

    with (patch.object(httpx.AsyncHTTPTransport, "handle_async_request", autospec=True, side_effect=mock_request),
          patch("aix.token.call_provider", side_effect=call_sync),
          patch("httpx.stream", side_effect=AssertionError("Live upstream HTTP forbidden")),
          local_web() as client, sync_playwright() as playwright):
        operator = login(client, operator_account)
        request(client, "POST", "/auth/register", status=201, json=buyer_account)
        buyer = login(client, buyer_account)
        company, other_company = [request(client, "POST", "/organizations", operator, status=201, json={
            "name": name, "registration_country": "CN", "owner_email": buyer_account["email"],
        }).json()["id"] for name in ("M03 合成采购企业", "M03 隔离企业")]
        purchaser = company, buyer
        orders = []
        for model in models.values():
            seller = supplier(client, operator, model.name)
            sku = product_for(client, operator, model, seller)
            environ.update(model.settings(sku["id"]))
            orders.append(buy(client, operator, model, sku, purchaser, seller))
        _, outsider = create_company(client, operator, "M03 synthetic outsider")
        for order, model in zip(orders, models.values(), strict=True):
            reject(client, order, outsider, model, 404)
            reject(client, order, buyer, model, 409, alias=f"qa-{model.name}-native-text")
        assert not calls
        print("PASS both text orders reject cross-tenant and wrong-model requests before upstream")

        browser = playwright.chromium.launch(executable_path=args.browser, args=["--disable-background-networking"])
        context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        base = str(client.base_url).rstrip("/")
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            browser_checks(client, page, buyer_account, purchaser, other_company, operator, orders, streams, calls, args.output_dir)
            assert calls == dict.fromkeys(("alpha-terminal", "beta-terminal", "alpha-stop", "alpha-missing-terminal",
                                          "beta-order-switch", "beta-organization-switch"), 1)
            assert not errors, errors
            print(f"M03 mobile text streaming: 8 passed, 0 failed, 0 skipped (Chrome {browser.version})")
        finally:
            for stream in streams.values():
                stream.release.set()
            browser.close()


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ("settings", "browser", "output-dir"):
        parser.add_argument(f"--{option}", type=lambda path: Path(path).resolve(), required=True)
    args = parser.parse_args()
    if args.output_dir.drive.casefold() != ROOT.drive.casefold() or args.output_dir.is_relative_to(ROOT):
        parser.error("Place artifacts outside the release tree on the project drive")
    settings = json.loads(args.settings.read_text(encoding="utf-8-sig"))
    scanner = int(settings["scanner"])
    if not 1024 <= scanner <= 65535:
        parser.error("Provide the dedicated loopback scanner port")
    env = {**clean_env(), **ALPHA.settings(str(uuid4())), "AIX_ENV": "pilot",
           "DATABASE_URL": settings["pilot"], "AIX_CLAMD_PORT": str(scanner)}
    with patch.dict(environ, env, clear=True):
        verify_scratch("DATABASE_URL", "aix", "aix_regression")
        args.output_dir.mkdir()
        run(args)


if __name__ == "__main__":
    main()
