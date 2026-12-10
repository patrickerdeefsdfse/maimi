-- Run as the schema owner after migrating and verifying the frozen ledger.
-- The app role is created separately, and its password stays in the deployment secret.
BEGIN;
GRANT USAGE ON SCHEMA maimi_orders TO maimi_sales_orders;
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA maimi_orders FROM maimi_sales_orders;
GRANT SELECT ON ALL TABLES IN SCHEMA maimi_orders TO maimi_sales_orders;
GRANT INSERT, UPDATE ON maimi_orders.records, maimi_orders.scopes,
    maimi_orders.order_batch_inputs TO maimi_sales_orders;
GRANT INSERT ON maimi_orders.audit, maimi_orders.sales_po_reservations,
    maimi_orders.order_batch_receipts TO maimi_sales_orders;
GRANT INSERT, UPDATE, DELETE ON maimi_orders.submissions TO maimi_sales_orders;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA maimi_orders FROM maimi_sales_orders;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA maimi_orders TO maimi_sales_orders;
COMMIT;
