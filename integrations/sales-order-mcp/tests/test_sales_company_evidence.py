import asyncio
from unittest.mock import AsyncMock

from order_mcp.config import Settings
from order_mcp.service import OrderService, apply_business_defaults


SHENZHEN = "示例制造乙有限公司"
HUNAN = "示例制造甲有限公司"


def recognized(tmp_path, rows, text=""):
    svc = OrderService(Settings(data_dir=tmp_path), provider=AsyncMock(), oracle=object())
    svc.provider.extract.return_value = {"rows": rows}
    fixture = tmp_path / "test.png"
    fixture.write_bytes(b"synthetic")
    result = asyncio.run(svc.recognize(fixture, fixture.name, "TEST", "测试", source_text=text))
    return svc, result["orders"]


def test_seller_label_resolves_entity_and_defaults_without_oracle(tmp_path):
    svc, (draft,) = recognized(tmp_path, [{"业务实体": "甲乙商务"}],
                               f"买方：{HUNAN}\n供应商：{SHENZHEN}")
    assert draft["customer_keywords"] == ["甲乙"]
    assert draft["order"]["business_entity"] == SHENZHEN
    assert draft["order"]["order_type"] == "8001_内销-出货订单"
    assert draft["order"]["currency"] == "CNY"
    assert svc.review(draft["id"])["revision"] == draft["revision"]


def test_sender_is_not_seller_and_employee_selection_updates_header(tmp_path):
    svc, (draft,) = recognized(tmp_path, [{"业务实体": "甲乙商务"}], f"买方：{SHENZHEN}")
    assert draft["order"]["business_entity"] is None
    assert draft["order"]["order_type"] is None
    assert draft["customer_keywords"] == ["甲乙"]
    changed = svc.revise(draft["id"], draft["revision"], {"business_entity": HUNAN}, "员工选择", human=True)
    assert changed["order"]["business_entity"] == HUNAN
    assert changed["order"]["order_type"] == "8000_内销-出货订单"
    assert changed["order"]["currency"] == "CNY"
    assert changed["normalized"]["ship_org_code"] == "381"
    foreign = svc.revise(draft["id"], changed["revision"], {"currency": "USD"}, "按原件核对", human=True)
    assert foreign["order"]["order_type"] is None
    assert foreign["order"]["currency"] == "USD"


def test_contradictory_sellers_and_multiple_order_pages_keep_their_own_context(tmp_path):
    _, orders = recognized(tmp_path, [{"业务实体": SHENZHEN, "客户PO号": "ONE", "供方": HUNAN},
                                      {"客户PO号": "TWO", "卖方": SHENZHEN}],
                           f"供应商：{HUNAN}")
    first, second = orders
    assert set(first["header_conflicts"]["business_entity"]) == {SHENZHEN, HUNAN}
    assert first["order"]["business_entity"] is None and not first["can_prepare"]
    assert second["order"]["business_entity"] == SHENZHEN


def test_legacy_sender_is_reclassified_but_manual_and_foreign_values_survive():
    draft = {"order": {"business_entity": "甲乙商务", "lines": []},
             "provenance": {"business_entity": "FastAPI 结果第 1 行「业务实体」"}}
    assert apply_business_defaults(draft)
    assert draft["order"]["business_entity"] is None and draft["customer_keywords"] == ["甲乙"]
    assert not apply_business_defaults(draft)
    draft["order"].update(business_entity=HUNAN, currency="USD", order_type="外销订单")
    draft["provenance"]["business_entity"] = "人工复核"
    assert not apply_business_defaults(draft)
    assert draft["order"]["currency"] == "USD" and draft["order"]["order_type"] == "外销订单"


def test_displaying_an_existing_implicit_type_keeps_the_signed_revision(tmp_path):
    from test_orders import record, service
    from order_mcp.store import digest

    svc = service(tmp_path)
    draft = record(svc)
    rid = draft["id"]
    assert draft["order"]["order_type"] is None
    reviewed = svc.review(rid)
    assert reviewed["revision"] == draft["revision"]
    assert reviewed["order"]["order_type"] == reviewed["normalized"]["order_type"]
    prepared = svc.prepare_submission(rid, draft["revision"])
    assert prepared["order"]["order_type"] == reviewed["order"]["order_type"]
    signed = svc.store.get(rid)
    assert signed["order"]["order_type"] is None
    assert signed["confirmation"]["order_digest"] == digest(signed["order"])
    assert svc.review(rid)["revision"] == prepared["revision"]
    assert svc.store.get(rid)["confirmation"] == signed["confirmation"]


def test_sender_order_chat_hints_currency_without_assigning_a_seller(tmp_path):
    source = "甲乙商务\n@销售 早上好！帮忙订一台MV100-J6"
    _, (draft,) = recognized(tmp_path, [{"业务实体": "甲乙商务"}], source)
    assert draft["order"]["business_entity"] is None
    assert draft["order"]["order_type"] is None
    assert draft["order"]["currency"] == "CNY"
    assert "文件语言" in draft["business_defaults"]["currency"]["reason"]
    _, (foreign,) = recognized(tmp_path, [{"业务实体": "甲乙商务", "币种": "港币"}], source)
    assert foreign["order"]["currency"] == "HKD"


def test_printed_seller_table_and_signature_cells_accept_verified_entity(tmp_path):
    for label in ("供方（盖章）：", "供方（乙方） ", "供应商名称\t", "Seller Name | "):
        _, (draft,) = recognized(tmp_path, [{"业务实体": "甲乙商务"}],
                                 f"买方：{HUNAN}\n{label}{SHENZHEN}")
        assert draft["order"]["business_entity"] == SHENZHEN
        assert draft["order"]["currency"] == "CNY"
        assert draft["normalized"]["ship_org_code"] == "101"
