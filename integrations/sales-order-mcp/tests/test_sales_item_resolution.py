from contextlib import nullcontext
from xml.etree import ElementTree

import pytest
from order_mcp.fastapi_rows import mapped_orders
from test_orders import service


class Catalog:
    def session(self):
        return nullcontext(self)

    def customers(self,name,**kwargs):
        return [{"name":"示例员甲买方","account_number":"42"}] if name else []

    def items(self,account,code,_entity):
        assert account=="42"
        return [{"item_code":"R-B"}] if code=="CP-B" else []

    def items_by_model(self,account,model,*,customer_only=False):
        return {"DEMO40002X-A":["R-A","R-B"],"DEMO40003X-A":["R-C"]}.get(model,[])

    def inventory_code(self,code):
        return code if code=="R-B" else None

    def price(self,*args,**kwargs):
        return None


def setup(tmp_path, fields, *, customer=True):
    svc = service(tmp_path)
    svc.reference = Catalog()
    row={"业务实体":"示例制造乙有限公司","客户PO号":"QA-ITEM","币种":"CNY",
         "订单数量":1,"含税单价":3}
    if customer:
        row.update(客户名称="示例员甲买方",客户代号="42")
    order,source,_ = mapped_orders([row|fields])[0]
    rid = svc.store.create({"kind":"order","status":"review","model":"销售订单 FastAPI",
                            "order":order.model_dump(mode="json"),"provenance":source,"warnings":[]})["id"]
    return svc,rid


def test_verified_item_only_reaches_xml(tmp_path):
    svc,rid=setup(tmp_path,{"订购项目":"CP-B","规格型号":"DEMO40002X-A"})
    view=svc.review(rid)
    line=view["order"]["lines"][0]
    assert [line[k] for k in ("customer_item","specification","item_code")]==["CP-B","DEMO40002X-A","R-B"]
    assert ElementTree.fromstring(svc.export(rid)["xml"]).findtext(".//SEGMENT1")=="R-B"


def test_keyword_model_without_customer_can_offer_ambiguous_candidates(tmp_path):
    svc,rid=setup(tmp_path,{"原文":"@ExampleUser 早上好！帮忙订一台DEMO40002X-A"},customer=False)
    view=svc.review(rid)
    line=view["order"]["lines"][0]
    assert line["item_code"] is None and line["customer_item"] is None and line["specification"]=="DEMO40002X-A"
    assert view["item_candidates"]["lines.0.item_code"]==["R-A","R-B"] and not view["can_prepare"]
    assert any(i["code"]=="item_match" for i in view["issues"])


def test_exporter_model_in_ordered_item_survives_human_selection_and_other_edits(tmp_path):
    svc,rid=setup(tmp_path,{"订购项目":"DEMO40002X-A"})
    first=svc.review(rid)
    assert first["order"]["lines"][0]["specification"]=="DEMO40002X-A"
    assert first["order"]["lines"][0]["item_code"] is None
    choice=svc.revise(rid,first["revision"],{"lines.0.item_code":"R-B"},"核对后台规格",human=True)
    edited=svc.revise(rid,choice["revision"],{"lines.0.quantity":2},"核对数量",human=True)
    assert edited["item_candidates"]["lines.0.item_code"]==["R-A","R-B"]
    assert edited["can_prepare"] and svc.review(rid)["order"]["lines"][0]["item_code"]=="R-B"
    xml=ElementTree.fromstring(svc.export(rid)["xml"])
    assert xml.findtext(".//SEGMENT1")=="R-B" and "DEMO40002X-A" not in svc.export(rid)["xml"]


def test_same_looking_internal_code_from_customer_column_needs_cross_reference(tmp_path):
    svc,rid=setup(tmp_path,{"订购项目":"R-B"})
    view=svc.review(rid)
    assert view["order"]["lines"][0]["customer_item"]=="R-B"
    assert view["order"]["lines"][0]["item_code"] is None
    assert not view["can_prepare"]


def test_customer_part_wins_even_if_model_and_explicit_code_disagree(tmp_path):
    svc,rid=setup(tmp_path,{"客户物料号":"CP-B","型号":"DEMO40003X-A"})
    svc.reference.items_by_model=lambda *_:pytest.fail("A customer part must never search by model")
    first=svc.review(rid)
    assert first["order"]["lines"][0]["item_code"]=="R-B"
    assert first["can_prepare"] and not first["item_candidates"]
    changed=svc.revise(rid,first["revision"],{"lines.0.specification":"DEMO40002X-A"},"更正型号",human=True)
    assert changed["order"]["lines"][0]["item_code"]=="R-B"

def test_unmapped_customer_part_never_uses_model_or_other_internal_evidence(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-404","型号":"DEMO40003X-A","麦米编码":"R-B"})
    svc.reference.items_by_model=lambda *a,**kw:pytest.fail("unexpected model lookup")
    svc.reference.inventory_code=lambda *a,**kw:pytest.fail("unexpected internal code lookup")
    view=svc.review(rid)
    assert view["order"]["lines"][0]["item_code"] is None
    issue=view["item_match_issues"]["lines.0.item_code"]
    assert not view["can_prepare"] and "客户料号" in issue
    assert not view["item_candidates"]


@pytest.mark.parametrize("model,expected,choices",[
    ("D404EXAMPLE","R-B",set()),
    ("DEMO40002X-A","R-B",set()),
    ("DEMO40003X-A",None,{"R-B","R-C"}),
])
def test_explicit_code_checked_alongside_model_without_customer_part(tmp_path,model,expected,choices):
    svc,rid=setup(tmp_path,{"型号":model,"麦米编码":"R-B"})
    view=svc.review(rid)
    assert view["order"]["lines"][0]["item_code"]==expected
    assert set(view["item_candidates"].get("lines.0.item_code",[]))==choices


def test_model_timeout_allows_the_next_line_to_resolve_and_price(tmp_path):
    svc,rid=setup(tmp_path,{"型号":"D404EXAMPLE","含税单价":None})
    draft=svc.store.get(rid)
    from copy import deepcopy
    row=deepcopy(draft["order"]["lines"][0])
    row.update(customer_item="CP-B",specification=None)
    draft["order"]["lines"].append(row)
    svc.store.save(draft,"fixture")
    def timeout(*_args):
        raise TimeoutError("synthetic")
    svc.reference.items_by_model=timeout
    svc.reference.price=lambda *_args,**_kwargs:{"price":"18","price_basis":"inclusive"}
    view=svc.review(rid)
    assert "暂未完成" in view["item_match_issues"]["lines.0.item_code"]
    assert view["order"]["lines"][1]["item_code"]=="R-B"
    assert view["order"]["lines"][1]["unit_price"]=="18"


def test_old_review_with_unmapped_part_uses_verified_customer_cross_reference(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-404","型号":"D4015EXAMPLE"})
    old=svc.store.get(rid)
    old.update(reference_reviewed=True,reference_rules=3,item_match_issues={"lines.0.item_code":"旧规则无对应"})
    svc.store.save(old,"legacy")
    class Reviewed(Catalog):
        def reviewed_items_many(self,account,parts):
            assert account=="42" and parts==["CP-404"]
            return {"CP-404":["R-C"]}
        def items_by_model(self,*args,**kwargs):
            pytest.fail("A customer part cannot fall back to a model")
    svc.reference=Reviewed()
    view=svc.review(rid)
    line=view["order"]["lines"][0]
    assert line["item_code"]=="R-C" and line["customer_item"]=="CP-404"
    assert "已核对客户对照表" in view["provenance"]["lines.0.item_code"]
    assert "lines.0.item_code" not in view["item_match_issues"]
    assert svc.review(rid)["revision"]==view["revision"]


def test_unmapped_customer_part_can_be_corrected_manually(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-404","型号":"D4015EXAMPLE"})
    svc.reference.items_by_model=lambda *args,**kwargs:pytest.fail("unscoped model lookup")
    view=svc.review(rid)
    path="lines.0.item_code"
    assert view["order"]["lines"][0]["item_code"] is None and not view["can_prepare"]
    assert path not in view["item_candidates"] and "客户料号" in view["item_match_issues"][path]
    assert svc.revise(rid,view["revision"],{path:"R-GLOBAL"},"核对型号",human=True)["can_prepare"]


def test_unavailable_customer_item_lookup_does_not_guess_from_model(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-404","型号":"D4015EXAMPLE"})
    def timeout(*_args):
        raise TimeoutError("synthetic")
    svc.reference.items=timeout
    svc.reference.items_by_model=lambda *_args,**_kwargs:pytest.fail("must wait for customer lookup")
    view=svc.review(rid)
    assert view["order"]["lines"][0]["item_code"] is None
    assert "未完成" in view["item_match_issues"]["lines.0.item_code"]


@pytest.mark.parametrize("source_price",[None,"77","0"])
def test_scoped_candidate_prices_are_prefetched_only_when_missing(tmp_path,source_price):
    svc,rid=setup(tmp_path,{"客户料号":"CP-MULTI","规格型号":"DEMO40003X-A","含税单价":source_price})
    class Prices(Catalog):
        def items(self,account,code,entity):
            return [{"item_code":v} for v in ("R-A","R-B","R-NONE")]
        def items_by_model(self,*args):
            pytest.fail("unused model lookup")
        def prices(self,account,customer,codes,entity,currency,basis,*,unit,exclude_po):
            assert source_price is None
            assert account=="42" and customer=="示例员甲买方" and currency=="CNY" and exclude_po=="QA-ITEM"
            assert set(codes)=={"R-A","R-B","R-NONE"}
            self.calls+=1
            return {v:{"price":price,"price_basis":"exclusive"} for v,price in (("R-A","11"),("R-B","22"))}
    svc.reference=Prices()
    svc.reference.calls=0
    first=svc.review(rid)
    key="lines.0.item_code"
    assert first["item_candidates"][key]==["R-A","R-B","R-NONE"]
    if source_price:
        assert not first["item_price_options"] and svc.reference.calls==0
        choice=svc.revise(rid,first["revision"],{key:"R-B"},"核对",human=True)
        assert choice["order"]["lines"][0]["unit_price"]==source_price and svc.reference.calls==0
        return
    assert first["item_price_options"][key]=={
        "R-A":{"status":"found","unit_price":"11","price_basis":"exclusive"},
        "R-B":{"status":"found","unit_price":"22","price_basis":"exclusive"},
        "R-NONE":{"status":"not_found"}}
    assert svc.reference.calls==1 and first["order"]["lines"][0]["unit_price"] is None
    choice=svc.revise(rid,first["revision"],{key:"R-B"},"核对",human=True)
    assert choice["order"]["lines"][0]["unit_price"]=="22"
    again=svc.revise(rid,choice["revision"],{key:"R-A"},"更换物料",human=True)
    assert again["order"]["lines"][0]["unit_price"]=="11"

@pytest.mark.parametrize("acknowledged,price_changed,expected",[
    (True,False,"submitted"),(False,False,"needs_input"),(True,True,"needs_input")])
async def test_confirmation_rechecks_prices_seen_by_this_review(tmp_path,acknowledged,price_changed,expected):
    svc,rid=setup(tmp_path,{"客户料号":"CP-B","含税单价":None})
    svc.reference.items=lambda *_:[{"item_code":"R-A"},{"item_code":"R-B"}]
    current="12.34"
    svc.reference.price=lambda *_,**kw:{"price":current,"price_basis":"inclusive"}
    first=svc.review(rid)
    key="lines.0.item_code"
    assert first["item_price_options"][key]["R-A"]["unit_price"]=="12.34"
    if price_changed:
        current="88.12"
    edits={key:"R-A"}
    if acknowledged:
        edits["shown_item_prices"]={key:"R-A"}
    result=await svc.confirm_order(rid,first["revision"],edits)
    assert result["status"]==expected
    assert svc.oracle.calls==(1 if expected=="submitted" else 0)

def test_query_outage_differs_from_absent_price_and_keeps_both_options(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-B","含税单价":None})
    svc.reference.items=lambda *_:[{"item_code":"R-1"},{"item_code":"R-2"}]
    def unavailable(*args,**kwargs):
        raise TimeoutError("synthetic")
    svc.reference.price=unavailable
    view=svc.review(rid)
    assert {v["status"] for v in view["item_price_options"]["lines.0.item_code"].values()}=={"unavailable"}
    assert view["order"]["lines"][0]["unit_price"] is None

def test_manual_selection_keeps_only_current_customer_part_options_on_rules_upgrade(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-B","型号":"DEMO40003X-A"})
    draft=svc.store.get(rid)
    draft.update(reference_rules=2,reference_reviewed=True,item_candidates={"lines.0.item_code":["R-C","R-B"]})
    draft["order"]["lines"][0]["item_code"]="R-B"
    draft["provenance"]["lines.0.item_code"]="人工复核：已核对"
    svc.store.save(draft,"old_version")
    view=svc.review(rid)
    assert "R-C" not in view["item_candidates"].get("lines.0.item_code",[])
    assert view["order"]["lines"][0]["item_code"]=="R-B"

def test_multi_line_part_and_price_requests_are_grouped_and_deduplicated(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-B","含税单价":None})
    from copy import deepcopy
    draft=svc.store.get(rid)
    original=draft["order"]["lines"][0]
    draft["order"]["lines"]=[deepcopy(original)|{"customer_item":value,"unit":unit} for value,unit in
                             [("CP-B","PCS"),("CP-X","PCS"),("CP-B","PCS"),("CP-B","BOX")]]
    svc.store.save(draft,"fixture")
    class Batched(Catalog):
        def items(self,*args):
            pytest.fail("one query per line")
        def items_many(self,account,parts):
            assert account=="42" and parts==["CP-B","CP-X"]
            self.part_calls+=1
            return {"CP-X":["R-X"],"CP-B":["R-A","R-B"]}
        def prices(self,account,name,items,entity,currency,basis,*,unit,exclude_po):
            assert account=="42" and name=="示例员甲买方" and currency=="CNY" and exclude_po=="QA-ITEM"
            self.price_calls.append((unit,sorted(items)))
            return {code:{"price":("1" if unit=="PCS" else "12"),"price_basis":"inclusive"} for code in items}
    svc.reference=Batched()
    svc.reference.part_calls=0
    svc.reference.price_calls=[]
    view=svc.review(rid)
    assert svc.reference.part_calls==1 and svc.reference.price_calls==[("PCS",["R-A","R-B","R-X"]),("BOX",["R-A","R-B"])]
    assert view["item_price_options"]["lines.0.item_code"]["R-A"]["unit_price"]=="1"
    assert view["item_price_options"]["lines.3.item_code"]["R-A"]["unit_price"]=="12"
    assert view["order"]["lines"][1]["item_code"]=="R-X" and view["order"]["lines"][1]["unit_price"]=="1"


@pytest.mark.parametrize("code,wanted",[("R-B","R-B"),("R-UNKNOWN",None)])
def test_explicit_internal_column_requires_directory_verification(tmp_path,code,wanted):
    svc,rid=setup(tmp_path,{"麦米编码":code},customer=False)
    line=svc.review(rid)["order"]["lines"][0]
    assert line["customer_item"] is None and line["item_code"]==wanted


async def test_existing_reviewed_draft_migrates_before_confirmation(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-B"})
    old=svc.store.get(rid)
    old["order"]["lines"][0].update(item_code="CP-B",customer_item=None)
    old["reference_reviewed"]=True
    old["status"]="prepared"
    old["provenance"]={"lines.0.item_code":"FastAPI 结果第 1 行「订购项目」"}
    old=svc.store.save(old,"legacy")
    updated=await svc.confirm_order(rid,old["revision"],{})
    assert updated["status"]=="needs_input" and updated["revision"]>old["revision"]
    line=updated["review"]["order"]["lines"][0]
    assert line["customer_item"]=="CP-B" and line["item_code"]=="R-B" and svc.oracle.calls==0
    assert svc.review(rid)["revision"]==updated["revision"]


def test_submitted_old_record_keeps_original_receipt_and_codes(tmp_path):
    svc,rid=setup(tmp_path,{"客户料号":"CP-B"})
    old=svc.store.get(rid)
    old["order"]["lines"][0].update(item_code="legacy",customer_item=None)
    old.update(reference_reviewed=True,status="submitted",oracle_result={"order_number":"QA-1","batch_number":"QA-2"},
               provenance={"lines.0.item_code":"FastAPI 结果第 1 行「订购项目」"})
    old=svc.store.save(old,"legacy")
    view=svc.review(rid)
    assert view["revision"]==old["revision"] and view["order"]["lines"][0]["item_code"]=="legacy"
    assert view["oracle_result"]==old["oracle_result"]


@pytest.mark.parametrize("price_response,expected",[(None,"未查到"),(TimeoutError(),"暂未完成")])
def test_selected_material_price_absence_has_actionable_review_reason(tmp_path,price_response,expected):
    svc,rid=setup(tmp_path,{"客户料号":"CP-B","含税单价":None})
    def price(*args,**kwargs):
        if isinstance(price_response,Exception):
            raise price_response
        return price_response
    svc.reference.price=price
    view=svc.review(rid)
    assert view["order"]["lines"][0]["item_code"]=="R-B"
    issues=[i for i in view["issues"] if i["path"]=="lines.0.unit_price"]
    assert any(expected in issue["message"] for issue in issues)


def test_missing_lookup_prerequisites_explained_on_price_field(tmp_path):
    svc,rid=setup(tmp_path,{"含税单价":None},customer=False)
    view=svc.review(rid)
    note=view["price_lookup_notes"]["lines.0.unit_price"]
    assert "客户账号" in note and "内部物料编码" in note
    assert any(i["path"]=="lines.0.unit_price" and i["message"]==note for i in view["issues"])


@pytest.mark.parametrize("configured,message",[("unknown","尚未配置"),("exclusive","按未税计价")])
async def test_history_basis_mismatch_is_explained_without_price_query(tmp_path,configured,message):
    from types import SimpleNamespace
    from order_mcp.sales_reference import SalesReference
    svc,rid=setup(tmp_path,{"客户料号":"CP-B","含税单价":None})
    draft=svc.store.get(rid)
    draft["order"]["lines"][0]["price_basis"]="inclusive"
    draft["provenance"]["lines.0.price_basis"]="人工复核：要求含税价"
    svc.store.save(draft,"fixture")
    class ScopedCatalog(Catalog):
        price_basis_issue=SalesReference.price_basis_issue
        def price(self,*args,**kwargs):
            pytest.fail("Incompatible history basis must stop before querying the ERP")
    svc.reference=ScopedCatalog()
    svc.reference.gateway=SimpleNamespace(settings=SimpleNamespace(history_price_basis=configured))
    view=svc.review(rid)
    assert view["order"]["lines"][0]["unit_price"] is None
    note=view["price_lookup_notes"]["lines.0.unit_price"]
    assert message in note and "未查询" in note
    assert any(i["path"]=="lines.0.unit_price" and i["message"]==note for i in view["issues"])
    manual=await svc.lookup_price(rid,0)
    assert manual["candidate"] is None and manual["message"]==note
