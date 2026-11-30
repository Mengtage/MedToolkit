import io,json,tempfile,unittest,zipfile
import numpy as np
from scipy import stats
from workbench.medstat_ui import create_app

class Pairwise(unittest.TestCase):
 def test_three_group_numeric_reference_and_export(self):
  with tempfile.TemporaryDirectory() as tmp:
   app=create_app(tmp,'pair');c=app.test_client();c.post('/login',data={'token':'pair'})
   c.post('/api/upload',data={'file':(io.BytesIO(b'age,group\n1,a\n2,a\n4,a\n2,b\n5,b\n6,b\n5,c\n8,c\n10,c\n'),'p.csv')})
   spec={'continuous_var':'age','group_var':'group','method':'welch_holm'}
   r=c.post('/api/stats/pairwise',json=spec).get_json();self.assertTrue(r['success'],r)
   rows=r['results']['comparisons'];self.assertEqual(len(rows),3)
   groups=[np.array(x) for x in [[1,2,4],[2,5,6],[5,8,10]]]
   raw=[]
   for row,(i,j) in zip(rows,[(0,1),(0,2),(1,2)]):
    a,b=groups[i],groups[j];v1=a.var(ddof=1)/3;v2=b.var(ddof=1)/3
    t=(b.mean()-a.mean())/np.sqrt(v1+v2);df=(v1+v2)**2/(v1*v1/2+v2*v2/2)
    expected=2*stats.t.sf(abs(t),df);raw.append(expected)
    self.assertAlmostEqual(row['p_raw'],expected)
    self.assertAlmostEqual(row['mean_difference'],b.mean()-a.mean())
   order=np.argsort(raw);adjusted=np.empty(3);previous=0
   for rank,index in enumerate(order):previous=max(previous,(3-rank)*raw[index]);adjusted[index]=min(previous,1)
   np.testing.assert_allclose([r['p_adjusted'] for r in rows],adjusted)
   for method in ['welch_bonferroni','welch_fdr_bh','tukey']:
    r=c.post('/api/stats/pairwise',json={**spec,'method':method}).get_json();self.assertTrue(r['success'],r)
    self.assertEqual(r['results']['n_comparisons'],3)
   export=c.post('/api/export/all',json={'format':'zip'});self.assertEqual(export.status_code,200)
   with zipfile.ZipFile(io.BytesIO(export.data)) as z:self.assertEqual(json.loads(z.read('manifest.json'))['runs'][0]['table_count'],1)
   self.assertEqual(c.post('/api/stats/pairwise',json={**spec,'alpha':2}).status_code,400)
if __name__=='__main__':unittest.main()
