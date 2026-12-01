from contextlib import nullcontext

import pytest

from order_mcp.config import Settings
from order_mcp.fastapi_rows import mapped_orders
from order_mcp.service import OrderService


class Catalog:
    def __init__(self, names):
        self.names = names

    def session(self):
        return nullcontext(self)

    def customers(self, name, *, account_number=None):
        return [{"name": legal, "account_number": str(index)} for index, legal in enumerate(self.names, 1)
                if (not account_number or account_number == str(index)) and name in legal]

    def items(self, account, item, entity):
        return [{"item_code": "R-VERIFIED"}]

    def price(self, *args, **kwargs):
        return {"price": "8.75", "price_basis": "inclusive"}

    def used_po_sequences(self, *_):
        raise AssertionError("an existing reservation for the same account must be reused")


@pytest.mark.parametrize("ambiguous", [False, True])
def test_review_again_rechecks_old_suggestions_and_reuses_reservation(tmp_path, ambiguous):
    service = OrderService(Settings(data_dir=tmp_path), oracle=object())
    names = ["远帆合成一厂有限公司", "远帆合成二厂有限公司"] if ambiguous else ["远帆合成一厂有限公司"]
    service.reference = Catalog(names)
    source = {"业务实体": "示例制造乙有限公司", "客户名称": "远帆", "客户料号": "CP-900",
              "币种": "CNY", "订单数量": 2}
    extracted, provenance, _ = mapped_orders([source])[0]
    order = extracted.model_dump(mode="json")
    old_values = {"customer_name": names[0], "account_number": "1", "customer_po": "2026100803",
                  "lines.0.item_code": "R-OLD", "lines.0.unit_price": "17.3"}
    defaults = {}
    for path, suggestion in old_values.items():
        field = path.split(".")[-1]
        target = order["lines"][0] if path.startswith("lines.") else order
        defaults[path] = {"value": suggestion, "previous": target.get(field),
                          "previous_source": provenance.get(path), "reference": True, "reason": "旧版建议"}
        target[field] = suggestion
        provenance[path] = "旧版建议"
    entry = service.store.create({"kind": "order", "status": "prepared", "order": order, "warnings": [],
                                  "reference_reviewed": True, "reference_rules": 3, "provenance": provenance,
                                  "business_defaults": defaults, "confirmation": {"old": True}})
    view = service.review(entry["id"])
    line = view["order"]["lines"][0]
    assert view["status"] == "review" and view["revision"] > entry["revision"]
    assert service.review(entry["id"])["revision"] == view["revision"]
    if ambiguous:
        assert len(view["customer_candidates"]) == 2
        assert view["order"]["account_number"] is None and view["order"]["customer_po"] is None
        assert line["item_code"] is None and line["unit_price"] is None
    else:
        assert view["order"]["customer_po"] == "2026100803"
        assert line["item_code"] == "R-VERIFIED" and line["unit_price"] == "8.75"

def test_pending_purchase_number_does_not_block_item_and_price(tmp_path, monkeypatch):
    from time import time
    from order_mcp import service as service_module
    from unittest.mock import Mock

    service = OrderService(Settings(data_dir=tmp_path), oracle=object())
    service.reference = Catalog(["远帆合成一厂有限公司"])
    service.reference.used_po_sequences = Mock(side_effect=[TimeoutError(), set()])
    source = {"业务实体": "示例制造乙有限公司", "客户名称": "远帆", "客户料号": "CP-900",
              "币种": "CNY", "订单数量": 2}
    extracted, provenance, _ = mapped_orders([source])[0]
    entry = service.store.create({"kind": "order", "status": "review", "order": extracted.model_dump(mode="json"),
                                  "provenance": provenance, "warnings": []})
    first = service.review(entry["id"])
    assert first["order"]["customer_po"] is None
    assert first["order"]["lines"][0]["item_code"] == "R-VERIFIED"
    assert first["order"]["lines"][0]["unit_price"] == "8.75"
    assert service.review(entry["id"])["revision"] == first["revision"]
    monkeypatch.setattr(service_module, "time", lambda: time() + 60)
    retried = service.review(entry["id"])
    assert retried["order"]["customer_po"] and service.reference.used_po_sequences.call_count == 2
    assert retried["order"]["lines"][0]["unit_price"] == "8.75"
    assert service.review(entry["id"])["revision"] == retried["revision"]
