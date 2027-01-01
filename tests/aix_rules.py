"""Deterministic business checks. No database, HTTP application or provider required."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import sys
from types import SimpleNamespace
from unittest import TestCase, main

from aix.domain.compute import free_cards
from aix.domain.regions import eligibility
from aix.domain.trade import QuoteInput, RFQInput, quote_totals, rfq_quantity_and_schedule
from aix.domain.wallet import WalletEvent, build_wallet
from aix.errors import BusinessError

NOW = datetime(2026, 12, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


class RegionTests(TestCase):
    def setUp(self):
        self.product = SimpleNamespace(version=3, market_info=None, region_scope={
            "registration_country": "HK", "product_version": 3, "deployment_country": "SG",
            "service_countries": ["JP"],
        })
        self.policy = {"buyer_country": "JP", "deployment_countries": ["SG"]}

    def test_preference_cannot_override_policy(self):
        for change, expected in (({}, "eligible"), ({"buyer_country": "CN"}, "service"),
                                 ({"deployment_countries": ["JP"]}, "deployment"),
                                 ({"supplier_countries": ["SG"]}, "supplier")):
            with self.subTest(change=change):
                result = eligibility(self.product, "HK", {**self.policy, **change}, ["HK"])
                self.assertEqual(result["code"], expected)
                self.assertEqual(result["can_inquire"], expected == "eligible")

    def test_review_guidance_distinguishes_subject_and_product(self):
        for choices in (None, ["HK"]):
            missing = eligibility(self.product, "HK", {}, choices)
            self.assertEqual(missing["review_target"], "buyer")
            self.assertFalse(missing["can_inquire"])
        self.product.version += 1
        outdated = eligibility(self.product, "HK", self.policy, ["HK"])
        self.assertEqual(outdated["review_target"], "product")
        self.assertFalse(outdated["can_inquire"])

    def test_absent_selection_differs_from_empty_selection(self):
        self.assertTrue(eligibility(self.product, "HK", self.policy, None)["can_inquire"])
        self.assertFalse(eligibility(self.product, "HK", self.policy, [])["can_inquire"])

    def test_unverified_and_outdated_scope(self):
        self.product.version += 1
        self.assertFalse(eligibility(self.product, "HK", self.policy, None)["can_inquire"])
        self.product.region_scope = None
        self.assertEqual(eligibility(self.product, "HK", {}, None)["code"], "pending")
        self.assertFalse(eligibility(self.product, "HK", {}, None, "SG")["can_inquire"])


class TradeTests(TestCase):
    def test_adjacent_and_overlapping_reservations(self):
        periods = [("r", NOW - HOUR, NOW + HOUR, 3), ("r", NOW + HOUR, NOW + 3 * HOUR, 4)]
        self.assertEqual(free_cards(8, NOW, NOW + 2 * HOUR, periods), 4)
        periods.append(("r", NOW, NOW + 2 * HOUR, 2))
        self.assertEqual(free_cards(8, NOW, NOW + 2 * HOUR, reversed(periods)), 2)
        self.assertEqual(free_cards(3, NOW, NOW + 2 * HOUR, periods), 0)

    def test_clipped_windows_match_peak_booked_cards(self):
        # Include coincident end/start events, partial overlaps and reservations spanning the whole query.
        periods = [("resource", NOW + a * HOUR, NOW + b * HOUR, cards)
                   for a, b, cards in ((-3, 1, 4), (1, 4, 3), (0, 3, 1), (-1, 8, 2), (5, 6, 5))]
        for start in range(6):
            for end in range(start + 1, 7):
                peak = max(sum(n for _, a, b, n in periods if a <= NOW + hour * HOUR < b)
                           for hour in range(start, end))
                self.assertEqual(free_cards(12, NOW + start * HOUR, NOW + end * HOUR, periods), 12 - peak)

    def test_schedule_uses_product_unit_and_utc(self):
        payload = RFQInput(organization_id="x", product_id="y", compute_schedule={
            "starts_at": "2026-12-01T09:00:00+08:00", "gpu_count": 2, "duration_hours": 168,
        })
        quantity, schedule = rfq_quantity_and_schedule(payload, "COMPUTE", "GPU_HOUR", NOW)
        self.assertEqual(quantity, Decimal("336"))
        self.assertEqual(datetime.fromisoformat(schedule["starts_at"]), NOW + HOUR)
        self.assertEqual(datetime.fromisoformat(schedule["ends_at"]), NOW + 169 * HOUR)
        with self.assertRaises(BusinessError):
            rfq_quantity_and_schedule(payload, "TOKEN_API", "TOKEN", NOW)
        with self.assertRaises(BusinessError):
            rfq_quantity_and_schedule(payload, "COMPUTE", "GPU_HOUR", NOW + HOUR)
        with self.assertRaises(BusinessError):
            rfq_quantity_and_schedule(payload.model_copy(update={"quantity": Decimal("1")}), "COMPUTE", "GPU_HOUR", NOW)

    def test_quote_rounding_and_conflicting_fees(self):
        fields = dict(unit_price="0.335", terms="QA", expires_at=NOW + HOUR,
                      fee_items=[dict(name="QA", purpose="QA", amount="0.23")])
        self.assertEqual(quote_totals(QuoteInput(**fields), Decimal(3)),
                         (Decimal("1.01"), Decimal("0.23"), Decimal("1.24")))
        with self.assertRaisesRegex(BusinessError, "itemized fees"):
            quote_totals(QuoteInput(**fields, tax_and_fees="0.22"), Decimal(3))


class WalletTests(TestCase):
    def event(self, kind, value, *, fallback=False, at=NOW):
        return WalletEvent("order", at, kind, Decimal(value), fallback, "COMPUTE", "test", None, None, None)

    def test_monthly_totals_are_independent_of_the_page(self):
        entries = [self.event("PAID", "4130.40"), self.event("REFUNDED", "96.00"),
                   self.event("REFUNDED", "7.25", fallback=True),
                   self.event("PENDING", "44.00"), self.event("VERIFYING", "21.00")]
        for offset in (0, 2, 5):
            with self.subTest(offset=offset):
                report = build_wallet("2026-12", "USD", iter(entries), offset=offset, limit=1)
                self.assertEqual(report.total, 5)
                self.assertEqual(len(report.items), int(offset < 5))
                self.assertEqual(report.net, Decimal("4034.40"))
                self.assertEqual(report.refunded, Decimal("96"))
                self.assertEqual(report.by_confirmation, Decimal("7.25"))
                self.assertEqual(report.pending, Decimal("44"))
                self.assertEqual(report.verifying, Decimal("21"))
                self.assertEqual(report.composition["COMPUTE"], report.net)
                self.assertEqual(report.trend[-1].net, report.net)

    def test_undated_only_keeps_proof_without_a_spending_day(self):
        event = self.event("REFUNDED", "1", fallback=True)._replace(
            document_id="doc", filename="proof.png", document_kind="REFUND",
        )
        report = build_wallet("2026-12", "USD", [event], offset=0, limit=1)
        self.assertEqual(report.net, 0)
        self.assertEqual(report.trend, [])
        self.assertEqual(report.items[0].document.id, "doc")

    def test_refund_may_make_net_negative(self):
        refund = self.event("REFUNDED", "9", at=datetime.fromisoformat("2026-11-30T19:00:00-05:00"))
        report = build_wallet("2026-12", "USD", [refund], offset=0, limit=1)
        self.assertEqual(report.net, Decimal("-9"))
        self.assertEqual(report.trend[0].day, NOW.date())


if __name__ == "__main__":
    assert not {"sqlalchemy", "aix.main", "fastapi", "httpx", "aix.db"} & sys.modules.keys()
    main()
