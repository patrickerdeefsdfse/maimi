import unittest
from uuid import uuid4
from app.observability.desktop_outcomes import validate


class OutcomesTest(unittest.TestCase):
    def test_metadata_schema(self):
        v = {'id':str(uuid4()),'at':1000000,'version':'1.2.3','reason':'none','kind':'installed'}
        validate(v,1000000)
        validate({**v, 'kind':'update_install','reason':'integrity'},1000000)
        for change in ({'kind':'file'}, {'path':'x'}, {'at':0}, {'reason':'disk'}, {'version':'secret'},
                       {'id':'123'}, {'kind':'runtime_main'}, {'at':True}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate({**v, **change},1000000)
