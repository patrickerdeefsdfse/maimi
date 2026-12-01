import hashlib
import json
from types import SimpleNamespace

from order_mcp.oracle_test_validation import TEST_TARGET
from order_mcp.sales_reference import SalesReference


def test_reviewed_pairs_require_target_account_and_unique_current_erp_evidence(tmp_path):
    class Reference(SalesReference):
        def _read(self, sql, binds):
            assert binds["account"] == "ACCOUNT"
            assert "not exists" in sql and ":test_service" in sql and binds["test_service"] == TEST_TARGET["service_name"].upper() and "msi.organization_id=82" in sql
            return self.rows

    target = dict(environment="test", target_matches=True, expected_target=TEST_TARGET)
    ref = Reference(SimpleNamespace(target_status=lambda: target), directory=SimpleNamespace(path=tmp_path/"names.sqlite3"))
    ref.rows = [("PART", "INTERNAL")]
    assert ref.reviewed_items_many("ACCOUNT", ["part"]) == {}
    def fingerprint(account):
        data=json.dumps([account,"PART","INTERNAL"],separators=(",",":")).encode()
        return hashlib.sha256(data).hexdigest()
    pins=tmp_path/"reviewed-test-pairs.json"
    pins.write_text(json.dumps([fingerprint("OTHER")]),encoding="utf-8")
    assert ref.reviewed_items_many("ACCOUNT", ["part"]) == {}
    pins.write_text(json.dumps([fingerprint("ACCOUNT")]),encoding="utf-8")
    assert ref.reviewed_items_many("ACCOUNT", ["part"]) == {"part":["INTERNAL"]}
    ref.rows.append(("PART","CONFLICT"))
    assert ref.reviewed_items_many("ACCOUNT", ["part"]) == {}
    ref.rows.pop()
    target["environment"]="production"
    assert ref.reviewed_items_many("ACCOUNT", ["part"]) == {}
