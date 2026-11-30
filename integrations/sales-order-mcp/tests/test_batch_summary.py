from uuid import uuid4
import pytest
from order_mcp.order_batch import finish, batch_index
from order_mcp.cloud_store import CloudStore
from test_order_batch import fixture, row, stage

async def test_index_includes_merged_sources_and_multiple_pos_in_one_file(tmp_path):
    svc, key = fixture(tmp_path)
    await stage(svc,key,0,2,"one.pdf",[row("PO-A","A"),row("PO-B","B")])
    await stage(svc,key,1,2,"two.pdf",[row("PO-A","C")])
    receipt=finish(svc.store,key,[])
    summary=batch_index(svc.store,receipt["order_ids"])
    assert [r["order_id"] for r in summary]==receipt["order_ids"]
    assert [(r["customer_po"],r["source_names"]) for r in summary]==[("PO-A",["one.pdf","two.pdf"]),("PO-B",["one.pdf"])]
    assert all(r["status"]=="review" for r in summary)
    assert batch_index(svc.store,finish(svc.store,key,[])["order_ids"])==summary
    for employee,session in [(svc.store.scope[0],str(uuid4())),(svc.store.scope[0][:-1]+str((int(svc.store.scope[0][-1])+1)%10),svc.store.scope[1])]:
        with pytest.raises(ValueError):
            batch_index(CloudStore(tmp_path,employee,session),receipt["order_ids"])
