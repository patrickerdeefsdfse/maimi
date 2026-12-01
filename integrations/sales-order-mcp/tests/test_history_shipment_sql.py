"""Execute the scoped single-line and batch history queries on synthetic shipment data."""
import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

from order_mcp.sales_reference import SalesReference


@pytest.fixture
def history():
    db = sqlite3.connect(":memory:")
    db.create_function("nvl", 2, lambda value, default: default if value is None else value)
    db.executescript("""
        create table hz_parties(party_id,party_name);
        create table hz_cust_accounts(cust_account_id,party_id,account_number);
        create table hr_operating_units(organization_id,set_of_books_id);
        create table gl_ledgers(ledger_id,description);
        create table mtl_system_items_b(inventory_item_id,organization_id,segment1);
        create table oe_order_headers_all(header_id,sold_to_org_id,org_id,booked_date,
            transactional_curr_code,cancelled_flag,flow_status_code,cust_po_number);
        create table oe_order_lines_all(line_id,header_id,org_id,inventory_item_id,unit_selling_price,
            order_quantity_uom,ordered_quantity,cancelled_flag,line_category_code,flow_status_code);
        create table wsh_delivery_details(delivery_detail_id,source_line_id,source_code,released_status,latest_pickup_date);
        insert into hz_parties values(1,'Buyer');
        insert into hz_cust_accounts values(1,1,'A'),(2,1,'OTHER');
        insert into hr_operating_units values(1,11),(2,22);
        insert into gl_ledgers values(11,'Seller'),(22,'Other seller');
        insert into mtl_system_items_b values(1,82,'R-A'),(2,82,'R-B');
    """)

    def sale(i, price, pickup="2026-11-29", *, org=1, account=1, material=1, status="C",
             currency="CNY", uom="PCS", po="OLD", cancelled="N"):
        db.execute("insert into oe_order_headers_all values(?,?,?,?,?,?,?,?)",
                   (i,account,org,"2026-12-01",currency,cancelled,"BOOKED",po))
        db.execute("insert into oe_order_lines_all values(?,?,?,?,?,?,?,?,?,?)",
                   (i,i,org,material,price,uom,1,"N","ORDER","CLOSED"))
        if status is not None:
            db.execute("insert into wsh_delivery_details values(?,?,?,?,?)",(i,i,"OE",status,pickup))

    class History(SalesReference):
        def _read(self, sql, binds):
            sql = sql.replace("where rownum=1", "limit 1")
            return db.execute(sql,binds).fetchall()

        @staticmethod
        def _quote(row,basis,currency):
            value,booked,pickup,unit,price_date=row
            return SalesReference._quote((value,date.fromisoformat(booked),date.fromisoformat(pickup),
                                          unit,date.fromisoformat(price_date)),basis,currency)

    try:
        yield sale, History(SimpleNamespace(settings=SimpleNamespace(history_price_basis="inclusive")))
    finally:
        db.close()


def test_single_and_batch_return_latest_eligible_shipment(history):
    sale, ref = history
    sale(1,101,"2026-11-01")
    sale(2,102)
    sale(3,103)  # Same pickup date, later header and line.
    sale(4,104,status="R")
    sale(5,105,status="D")
    sale(6,106,pickup=None)
    sale(7,107,status=None)
    sale(8,108,org=2)
    sale(9,109,account=2)
    sale(10,110,currency="USD")
    sale(11,111,uom="BOX")
    sale(12,112,po="CURRENT")
    sale(13,113,cancelled="Y")
    sale(14,214,material=2)
    context = ("Seller","CNY","inclusive")
    scope = dict(unit="PCS",exclude_po="CURRENT")
    single = ref.price("A","Buyer","R-A",*context,**scope)
    batch = ref.prices("A","Buyer",["R-A","R-B","R-ABSENT"],*context,**scope)
    assert single["price"] == "103" and single["price_date"] == "2026-11-29"
    assert batch == {"R-A":single,"R-B":dict(single,price="214")}
    assert ref.price("A","Buyer","R-ABSENT",*context,**scope) is None
