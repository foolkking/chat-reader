"""The signed release may not advertise an older schema than its migrations."""
import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class ReleaseSchemaAlignment(unittest.TestCase):
    def test_signed_compatibility_matches_single_actual_head(self):
        revisions = {}
        for path in (ROOT / 'apps/api/alembic/versions').glob('*.py'):
            fields = {}
            for node in ast.parse(path.read_text(encoding='utf-8-sig')).body:
                names = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
                for name in names:
                    if isinstance(name, ast.Name) and name.id in {'revision', 'down_revision'}:
                        fields[name.id] = ast.literal_eval(node.value)
            if fields.get('revision'):
                self.assertNotIn(fields['revision'], revisions)
                revisions[fields['revision']] = fields.get('down_revision')
        parents = {p for parent in revisions.values() for p in (parent if isinstance(parent, tuple) else (parent,)) if p}
        heads = set(revisions) - parents
        self.assertEqual(len(heads), 1)
        contract = json.loads((ROOT / 'deploy/updater/compatibility.json').read_text())
        self.assertEqual(contract['schema'], next(iter(heads)))
        self.assertTrue(set(contract['from_schemas']) <= set(revisions))
        # 0072 requires separate maintenance from older schemas. The web updater
        # may only continue application releases after that migration is already current.
        self.assertEqual(contract['from_schemas'], [contract['schema']])
