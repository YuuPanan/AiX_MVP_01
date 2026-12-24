\set ON_ERROR_STOP on
BEGIN;

REVOKE CREATE ON SCHEMA public FROM PUBLIC, :"app_role";
REVOKE CONNECT, TEMPORARY ON DATABASE aix FROM PUBLIC;
REVOKE CREATE, TEMPORARY ON DATABASE aix FROM :"app_role";
GRANT CONNECT ON DATABASE aix TO :"app_role";
GRANT USAGE ON SCHEMA public TO :"app_role";

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM :"app_role";
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM :"app_role";

GRANT SELECT, INSERT, UPDATE ON
    users, auth_sessions, organizations, memberships, organization_invitations,
    suppliers, supplier_evidence, products, rfqs, quotes, orders,
    order_contracts, order_payments, order_payment_receipts, order_disputes, order_refunds,
    compute_resources, compute_reservations, token_usage, procurement_budgets
TO :"app_role";
GRANT DELETE ON auth_sessions, memberships TO :"app_role";
GRANT SELECT, INSERT ON attachments, audit_logs, rfq_messages, inbox_reads, compute_provisions, compute_sla_events TO :"app_role";
GRANT SELECT ON alembic_version, pilot_intake, market_intake TO :"app_role";
GRANT SELECT, INSERT ON exception_followups TO :"app_role";
GRANT UPDATE (owner_id, due_at, next_step, updated_at, version) ON exception_followups TO :"app_role";
GRANT UPDATE (paused, reason, updated_at) ON pilot_intake, market_intake TO :"app_role";
GRANT USAGE ON SEQUENCE audit_logs_id_seq, rfq_messages_id_seq TO :"app_role";

COMMIT;
