from order_mcp.config import Settings
from order_mcp.schema import Line, Order
from order_mcp.service import OrderService


def test_lookup_reason_precedes_ocr_observation_without_changing_original(tmp_path):
    service = OrderService(Settings(data_dir=tmp_path), provider=object(), oracle=object())
    order = Order(lines=[Line(), Line(), Line(unit_price="42")])
    missing = "lines.0.unit_price"
    untouched = "lines.1.unit_price"
    quantity = "lines.0.quantity"
    priced = "lines.2.unit_price"
    observation = "原识别数值待核：未获取到价格信息"
    note = "请先核对内部物料编码，再查询该行的历史单价。"
    provenance = {missing: observation, untouched: observation, quantity: "原识别数值待核：数量不清",
                  priced: "人工复核：按原件核实"}
    draft = service.store.create({"kind": "order", "status": "review", "order": order.model_dump(mode="json"),
                                  "provenance": provenance, "price_lookup_notes": {missing: note, priced: note}})
    review = service.review(draft["id"])
    issue = next(i for i in review["issues"] if i["code"] == "required" and i["path"] == missing)
    assert issue["message"].startswith(note) and "未获取到价格信息" in issue["message"]
    assert missing not in review["provenance"]
    assert all(review["provenance"][k] == provenance[k] for k in (untouched, quantity, priced))
    assert service.store.get(draft["id"])["provenance"][missing] == observation
    assert review["order"]["lines"][2]["unit_price"] == "42"
