"""Offline regression tests. Fixtures are synthetic and contain no member data."""
import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from project_query import QueryMixin,QueryFailure,flatten,resolve,phone_values

def spec(**kw):
 s=dict(keyword='test',regions=[],industries=[],stages=[],investment_bands=[],topics=[],key_projects=[],
        exclude_reference=False,start_date='2026-01-01',end_date='2026-12-01',start_page=1,start_offset=0,
        max_pages=3,limit=100,title_include=[],title_exclude=[])
 s.update(kw);return s

def row(i,title='test'):return {'id':str(i),'title':title,'content':'synthetic'}
class Fake(QueryMixin):
 def __init__(self,pages,total=100):self.pages=pages;self.total=total;self._candidates={}
 def api(self,path,data=None,method='POST'):
  from urllib.parse import parse_qs,urlsplit
  index=int(parse_qs(urlsplit(path).query)['pageNo'][0])-1
  batch=self.pages[index] if index<len(self.pages) else []
  if isinstance(batch,Exception):raise batch
  return {'list':batch,'total':self.total}

class Tests(unittest.TestCase):
 def test_original_is_list_only_without_opening_page(self):
  original = dict(row(1), projectType=1)
  service = Fake([[original]], 1)
  candidate = service.search_native(spec())['projects'][0]
  self.assertFalse(candidate['detail_available'])
  result = service.detail_native([candidate['id']], True, 1)
  self.assertEqual(result['projects'][0]['status'], 'detail_unavailable')
  self.assertEqual(result['contact_views_used'], 0)
 def test_resume_does_not_skip_tail(self):
  f=Fake([[row(i) for i in range(50)],[row(50)]],51)
  first=f.search_native(spec(limit=3))
  self.assertEqual((first['next_page'],first['next_offset']),(1,3))
  rest=f.search_native(spec(start_page=1,start_offset=3))
  self.assertEqual(rest['returned'],48)
  self.assertEqual(len({x['id'] for x in first['projects']+rest['projects']}),51)
 def test_short_page_does_not_end_early(self):
  r=Fake([[row(1)],[row(2)]],51).search_native(spec())
  self.assertEqual(r['pages_fetched'],[1,2]);self.assertTrue(r['complete'])
 def test_repeated_page_stops_without_false_complete(self):
  r=Fake([[row(1)],[row(1)]],200).search_native(spec())
  self.assertEqual(r['stop_reason'],'repeated_page');self.assertFalse(r['complete'])
 def test_partial_preserves_results(self):
  r=Fake([[row(1)],QueryFailure('verification_required','manual')],200).search_native(spec())
  self.assertEqual(r['status'],'partial');self.assertEqual(r['returned'],1)
 def test_title_hint_does_not_silently_drop(self):
  r=Fake([[row(1,'回收中心'),row(2,'产业园'),row(3,'住宅')]],3).search_native(spec(title_include=['回收'],title_exclude=['住宅']))
  self.assertEqual([x['screening'] for x in r['projects']],['title_match','needs_review'])
  self.assertEqual(len(r['excluded']),1)
 def test_ambiguous_and_unavailable_filters(self):
  options=flatten([{'name':'同名','code':'1'},{'name':'同名','code':'2'},{'name':'受限','code':'3','user':False}])
  for value in ['同名','受限']:
   with self.assertRaises(QueryFailure):resolve([value],options)
 def test_phones_ignore_masked_values(self):
  self.assertEqual(phone_values('138****0000'),[])
  self.assertEqual(phone_values('010-12345678 010-12345678'),['010-12345678'])

if __name__=='__main__':
 with patch('project_query.time.sleep'):
  unittest.main()
