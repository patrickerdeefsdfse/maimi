from unittest.mock import MagicMock
import os

import pytest

from order_mcp.customer_directory import ACTIVE_CUSTOMERS, CustomerDirectory, REFRESH_SECONDS
from order_mcp.sales_reference import SalesReference
from order_mcp.order_suggestions import customer_keywords, customer_reference


def source(directory, batches):
    cursor=directory.gateway.connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchmany.side_effect=batches
    return cursor


def test_full_atomic_snapshot_and_scope(tmp_path):
    gw=MagicMock()
    gw.target_status.return_value={"environment":"test","expected_target":{"service_name":"DEMO"},
                                  "target_matches":True,"missing_configuration":[]}
    gw.settings.db_user="reader"
    catalog=CustomerDirectory.configured(tmp_path,gw)
    gw.settings.db_user="reader2"
    assert catalog.path!=CustomerDirectory.configured(tmp_path,gw).path
    gw.target_status.return_value["target_matches"]=False
    assert CustomerDirectory.configured(tmp_path,gw) is None
    assert catalog.shortlist("云桥",None) is None
    rows=[(str(i),f"合成云桥技术{i}有限公司") for i in range(110)]
    cursor=source(catalog,[rows,[("尾号","云桥海星有限公司"),("副号","云桥海星有限公司")],[]])
    assert catalog.refresh()==REFRESH_SECONDS
    assert cursor.fetchmany.call_count==3
    assert "h.status='A'" in ACTIVE_CUSTOMERS and "s.status='A'" in ACTIVE_CUSTOMERS
    # Another session/process can use the completed snapshot with Oracle offline.
    ref=SalesReference(gw,directory=CustomerDirectory(catalog.path,gw))
    gw.connect.reset_mock()
    with ref.session() as scoped:
        assert {r["account_number"] for r in scoped.customers("云桥海星有限公司")[:2]}=={"尾号","副号"}
        assert scoped.customers("",account_number="109")[0]["name"]==rows[-1][1]
    assert 0<catalog.refresh()<=REFRESH_SECONDS and not gw.connect.called
    os.utime(catalog.path,(1,1))
    source(catalog,[[("新","临时样本有限公司")],RuntimeError("interrupted")])
    with pytest.raises(RuntimeError):
        catalog.refresh()
    assert catalog.shortlist("", "尾号") and not catalog.shortlist("", "新")
    source(catalog,[[("新","合成北舟器材有限公司")],[]])
    catalog.refresh()
    assert not catalog.shortlist("", "尾号") and catalog.shortlist("", "新")


@pytest.mark.parametrize("batches", [[[]], [[(None, "invalid"), ("ignored", "   ")], []]])
def test_empty_refresh_never_publishes_or_replaces_a_directory(tmp_path, batches):
    catalog = CustomerDirectory(tmp_path / "directory" / "names.sqlite3", MagicMock())
    source(catalog, batches)
    with pytest.raises(ValueError, match="no usable accounts"):
        catalog.refresh()
    assert catalog.shortlist("", "01") is None

    source(catalog, [[("01", "合成星舟有限公司")], []])
    catalog.refresh()
    os.utime(catalog.path, (1, 1))
    source(catalog, batches)
    with pytest.raises(ValueError, match="no usable accounts"):
        catalog.refresh()
    assert catalog.shortlist("", "01") == [{"account_number": "01", "name": "合成星舟有限公司"}]
    assert catalog.path.stat().st_mtime == 1


def test_keywords_offer_candidates_without_cross_customer_pricing(tmp_path):
    catalog=CustomerDirectory(tmp_path/"directory"/"names.sqlite3",MagicMock())
    source(catalog,[[("01","合成星舟电气有限公司"),("02","合成星舟机电有限公司"),("03","合成北舟器材有限公司")],[]])
    catalog.refresh()
    ref=SalesReference(catalog.gateway,directory=catalog)
    terms=customer_keywords([], "采购方 合成星舟\n供应商：其它设备有限公司")
    record={"order":{},"customer_keywords":terms,"provenance":{}}
    assert customer_reference(ref,record,set()) is None
    assert {row["account_number"] for row in record["customer_candidates"]}=={"01","02"}
    assert record["customer_reference_issue"]
    record.update(customer_keywords=["北舟器材"])
    assert customer_reference(ref,record,set())["account_number"]=="03"
    record.update(customer_keywords=["北舟器财"])
    assert customer_reference(ref,record,set()) is None
    assert [row["account_number"] for row in record["customer_candidates"]]==["03"]
    assert customer_keywords([], "合成北舟器材有限公司\n供应商其他科技有限公司")==["合成北舟器材有限公司"]
