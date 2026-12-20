from csv import DictReader
from decimal import Decimal
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
from scratch import verify_scratch


def request(client, method, path, headers=None, *, expected=200, **kwargs):
    response = client.request(method, f"/api/v1{path}", headers=headers, **kwargs)
    assert response.status_code == expected, (method, path, response.status_code, response.text[:350])
    return response


def login(client, account):
    body = request(client, "POST", "/auth/login", json=account).json()
    return {"Authorization": f"Bearer {body['access_token']}"}


def check_settlement(client, order_id, market, roles, buyer_org):
    operator = roles["operator"]
    buyer = roles["buyer"]
    path = f"/orders/{order_id}"
    order = request(client, "GET", path, operator).json()
    assert order["state"] == "COMPLETED" and order["market"] == market, order
    assert order["contract"]["buyer_confirmed_at"] and order["contract"]["supplier_confirmed_at"], order
    payment = order["payment"]
    assert payment["bank_credited_at"] and payment["evidence_ref"], order
    receipt, = request(client, "GET", f"{path}/payment-receipts", operator).json()
    assert receipt["state"] == "APPROVED" and receipt["evidence_ref"] != payment["evidence_ref"], (receipt, payment)
    assert receipt["amount"] == payment["amount"] == order["amount"], (receipt, payment)
    assert receipt["currency"] == payment["currency"] == order["currency"], (receipt, payment)
    assert receipt["external_reference"] == payment["external_reference"], (receipt, payment)
    events = [row["action"] for row in request(client, "GET", f"{path}/timeline", buyer).json()]
    expected_events = ["fulfillment.started", "order.delivered", "delivery.accepted", "order.completed"]
    assert all(e in events for e in expected_events), events
    assert sorted(events.index(e) for e in expected_events) == [events.index(e) for e in expected_events], events
    records = request(client, "GET", "/billing/statements", buyer, params={"organization_id": buyer_org}).json()
    bill = next(row for row in records if row["order_id"] == order_id)
    assert order["statement"] == bill, (order["statement"], bill)
    csv, = DictReader(StringIO(request(client, "GET", f"{path}/statement.csv", buyer).text))
    assert csv == bill, (csv, bill)
    assert bill["order_state"] == "COMPLETED" and bill["payment_status"] == "PAID", bill
    assert Decimal(bill["amount"]) == Decimal(bill["verified_paid"]) > 0, bill
    assert Decimal(bill["verified_refunded"]) == 0, bill
    print(f"{market} complete: {order['currency']} {bill['amount']}; receipt approved, accept/complete events, detail/list/CSV agree")


@patch("httpx.stream", side_effect=AssertionError("Sandbox must never connect to an upstream"))
def run(_blocked_http):
    from scripts.mvp_sandbox import prepare_app
    from scripts.mvp_seed import SAMPLE_LABELS, sample_pdf
    from scripts.mvp_model import MODEL_ALIAS

    verify_scratch("AIX_SANDBOX_DATABASE_URL", "aix_mvp_sandbox", "aix_mvp_sandbox", empty=True)
    directory = Path(os.environ["AIX_REGRESSION_OUTPUT"]) / "sandbox-dataset"
    if directory.exists():
        raise SystemExit("Use a new output directory for the sandbox fixture")
    print(f"Sandbox dataset: {directory}")
    app = prepare_app(directory)
    state = json.loads((directory / "sandbox.json").read_text(encoding="utf-8"))
    fixtures = state["fixtures"]
    buyer_org = fixtures["organizations"]["buyer"]
    gpu_order_id = fixtures["orders"]["gpu_completed"]
    token_order_id = fixtures["orders"]["token_active"]
    with TestClient(app, base_url="http://127.0.0.1:8767", client=("127.0.0.1", 50000)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        response = client.get("/sandbox/evidence.zip")
        assert response.status_code == 200
        with ZipFile(BytesIO(response.content)) as sample_zip:
            assert set(sample_zip.namelist()) == set(SAMPLE_LABELS)
        roles = {role: login(client, account) for role, account in state["accounts"].items()}
        provision = request(client, "GET", f"/compute/orders/{gpu_order_id}/provisioning", roles["operator"]).json()
        assert provision["opened_at"] and provision["opening_attachment_id"] and provision["delivery_owner"], provision
        reservation = request(client, "GET", f"/compute/orders/{gpu_order_id}/reservation", roles["operator"]).json()
        assert reservation["status"] == "PROVISIONED", reservation
        assert (reservation["resource_id"], reservation["starts_at"], reservation["ends_at"]) == (
            provision["resource_id"], provision["starts_at"], provision["ends_at"]
        )
        check_settlement(client, gpu_order_id, "COMPUTE", roles, buyer_org)
        operator = roles["operator"]
        buyer = roles["buyer"]
        supplier = roles["supplier"]
        assert request(client, "GET", f"/orders/{token_order_id}", operator).json()["state"] == "FULFILLING"
        model = f"/model-gateway/{MODEL_ALIAS}/chat/completions"
        chat_input = dict(order_id=token_order_id, messages=[{"role": "user", "content": "Test Token usage"}], max_output_tokens=32)
        chat_headers = {**buyer, "Idempotency-Key": str(uuid4())}
        usage_before = request(client, "GET", "/usage/records", buyer, params={"order_id": token_order_id}).json()
        chat = request(client, "POST", model, chat_headers, json=chat_input).json()
        repeated = request(client, "POST", model, chat_headers, json=chat_input, expected=409).json()
        assert "already recorded" in repeated["detail"], repeated
        assert chat["usage"]["provider_request_id"].startswith("sandbox-"), chat["usage"]
        assert chat["usage"]["unit"] == "REQUEST" and chat["usage"]["billable_units"] == 1, chat["usage"]
        usage_after = request(client, "GET", "/usage/records", buyer, params={"order_id": token_order_id}).json()
        assert len(usage_after) == len(usage_before) + 1, usage_after
        assert all(row["status"] == "RECORDED" for row in usage_after), usage_after
        summary = request(client, "GET", "/usage/summary", buyer, params={"order_id": token_order_id}).json()
        assert summary["billable_units"] == sum(row["billable_units"] for row in usage_after), summary
        assert Decimal(summary["usage_amount"]) == sum(Decimal(row["amount"]) for row in usage_after), summary
        path = f"/orders/{token_order_id}"
        uploaded = request(
            client, "POST", f"{path}/attachments?kind=DELIVERY",
            {**supplier, "Content-Type": "application/pdf", "X-Filename": "delivery.pdf"}, expected=201,
            content=sample_pdf(SAMPLE_LABELS["delivery.pdf"]),
        ).json()
        request(client, "POST", f"{path}/delivery-evidences", supplier,
                json={"evidence_ref": uploaded["reference"], "summary": "Synthetic Token usage settled"})
        request(client, "POST", f"{path}/acceptance", buyer, json={"note": "Synthetic Token delivery accepted"})
        request(client, "POST", f"{path}/complete", operator)
        check_settlement(client, token_order_id, "TOKEN_API", roles, buyer_org)
        print(f"Sandbox model: {len(usage_after)} recorded requests, {summary['billable_units']} billed requests, idempotent retry")
    return directory


if __name__ == "__main__":
    print(f"Sandbox run files: {run()}")
