import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import requirements_engine as engine

class ReviewedExternalRegistryTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.dir=Path(self.tmp.name);self.source=self.dir/'fixture.html';self.registry=self.dir/'registry.json'
  self.raw=b'<html>synthetic unit fixture only, not official</html>';self.source.write_bytes(self.raw)
  self.real=json.loads((ROOT/'resources/reviewed-external-standards.json').read_text())
  self.policy=copy.deepcopy(self.real);self.policy['snapshots'][0]['sha256']=hashlib.sha256(self.raw).hexdigest();self.policy['snapshots'][0]['bytes']=len(self.raw)
 def save(self,policy=None):
  self.registry.write_text(json.dumps(self.policy if policy is None else policy),encoding='utf-8')
 def checked(self,path=None):
  with patch.object(engine,'_reviewed_external_standard_registry_path',return_value=self.registry,create=True):
   return engine.verified_external_standard_evidence(self.source if path is None else path)
 def test_shipped_registry_only_reviewed_public_snapshot(self):
  self.assertEqual(self.real['schema'],'thesis-reviewed-external-standards/v1')
  self.assertEqual(len(self.real['snapshots']),1);rec=self.real['snapshots'][0]
  self.assertEqual(rec['sha256'],'81d616b77405080f498621aa80497e8dbb3c200a7044e6f3aefea943e5b45fa2')
  self.assertEqual(rec['bytes'],22238);self.assertEqual(rec['edition'],'GB/T 7714-2025');self.assertEqual(rec['effective_date'],'2026-07-01');self.assertIsNone(rec['school_adoption'])
 def test_optional_no_external_does_not_open_registry(self):
  with patch.object(engine,'_reviewed_external_standard_registry_path',side_effect=AssertionError('must not open'),create=True):
   self.assertIsNone(engine.verified_external_standard_evidence(None))
 def test_positive_mock_unit_fixture(self):
  self.save();r=self.checked();self.assertEqual(r['sha256'],hashlib.sha256(self.raw).hexdigest());self.assertEqual(r['bytes'],len(self.raw));self.assertEqual(r['registry_sha256'],hashlib.sha256(self.registry.read_bytes()).hexdigest());self.assertIsNone(r['school_adoption']);self.assertEqual(r['path'],str(self.source.resolve()))
 def test_missing_registry_or_source(self):
  with self.assertRaises(OSError):self.checked()
  self.save();self.source.unlink()
  with self.assertRaises(OSError):self.checked()
 def test_tampered_source_and_wrong_length(self):
  self.save();self.source.write_bytes(self.raw+b'X')
  with self.assertRaises(ValueError):self.checked()
  self.source.write_bytes(self.raw);self.policy['snapshots'][0]['bytes']+=1;self.save()
  with self.assertRaises(ValueError):self.checked()
 def test_registry_shape_and_metadata_rejected(self):
  for raw in [[],{}, {'schema':'wrong','snapshots':[]},{'schema':self.real['schema'],'snapshots':[]},{'schema':self.real['schema'],'snapshots':['bad']}]:
   with self.subTest(raw=raw),self.assertRaises(ValueError):self.save(raw);self.checked()
  for k,v in [('sha256','0'),('bytes',True),('kind','caller_claim'),('url','https://evil.example/x'),('url','https://std.samr.gov.cn@evil.example/gb/search/gbDetailedCNF?id=4507EFE13D37CB6AE06397BE0A0A601F'),('edition','GB/T 7714'),('effective_date','2026-02-30'),('school_adoption','approved')]:
   q=copy.deepcopy(self.policy);q['snapshots'][0][k]=v
   with self.subTest(k=k,v=v),self.assertRaises(ValueError):self.save(q);self.checked()
 def test_duplicate_and_noncanonical_json_rejected(self):
  q=copy.deepcopy(self.policy);q['snapshots'].append(copy.deepcopy(q['snapshots'][0]))
  self.save(q)
  with self.assertRaises(ValueError):self.checked()
  q['snapshots'][1]['sha256']='1'*64;self.save(q)
  with self.assertRaises(ValueError):self.checked()
  self.registry.write_text('{"schema":"wrong","schema":"thesis-reviewed-external-standards/v1","snapshots":[]}')
  with self.assertRaises(ValueError):self.checked()

if __name__=='__main__': unittest.main()
