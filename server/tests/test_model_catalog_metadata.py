import unittest

from app.host_catalog import manager_catalog
from app.personal_model_proxy import _catalog, _tokenkey_catalog


class ModelCatalogTest(unittest.TestCase):
    def test_capabilities_survive_session_storage_without_forwarding_provider_settings(self):
        row = {"model_code": "second", "model_name": "Second", "context_window": 96000,
               "max_tokens": 8192, "inputModalities": ["text","image"], "reasoning": True,
               "thinking_format": "deepseek", "headers": {"fixture":"local"}}
        model, = _tokenkey_catalog([row])
        saved = model.stored()
        self.assertNotIn("headers", saved)
        self.assertEqual(saved["contextWindow"], 96000)
        self.assertEqual(saved["thinkingFormat"], "deepseek")
        self.assertEqual(_catalog([saved]), (model,))
        response = {"object":"list", "default_model":"second", "data":[
            {"object":"model", "owned_by":"megmeet", "id":"second", "name":"Second",
             "inputModalities":["text","image"], **dict(model.metadata)}]}
        self.assertEqual(manager_catalog(response)["data"],
                         [{"id":"second", "name":"Second", "inputModalities":["text","image"]}])

    def test_previous_session_and_malformed_optional_capabilities(self):
        legacy = {"model_code":"old", "model_name":"Old"}
        self.assertEqual(_catalog([legacy])[0].stored(), legacy)
        self.assertEqual(dict(_tokenkey_catalog([{**legacy, "max_tokens":-1,"thinking_format":[]}])[0].metadata), {})
