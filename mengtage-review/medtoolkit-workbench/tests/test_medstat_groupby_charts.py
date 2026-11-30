"""Group analysis: charts are capped per request, the rest render on demand; sessions survive a restart."""
import io, tempfile, unittest
import numpy as np, pandas as pd
from workbench.medstat_ui import create_app


def upload(client, numeric=3, rows=30, seed=0):
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame({'group': np.tile([0, 1], rows // 2), 'cat': rng.choice(['a', 'b', 'c'], rows)})
    for i in range(numeric):
        frame[f'v{i:03d}'] = rng.normal(i, 1, rows)
    return client.post('/api/upload', data={'file': (io.BytesIO(frame.to_csv(index=False).encode()), 'g.csv')})


class GroupbyCharts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.client = create_app(tmp.name, 'token').test_client()
        self.client.post('/login', data={'token': 'token'})

    def test_charts_capped_with_total_and_variable(self):
        upload(self.client, numeric=25, rows=60)
        body = self.client.post('/api/group-analysis', json={'group_by': 'group'}).get_json()
        self.assertTrue(body['success'], body)
        self.assertEqual(len(body['methods']), 26); self.assertEqual(len(body['stats_rows']), 26)
        self.assertEqual(body['charts_total'], 26)
        self.assertEqual(len(body['charts']), 20)
        self.assertEqual([c['variable'] for c in body['charts']], [f'v{i:03d}' for i in range(20)])
        self.assertTrue(all(c['chart_kind'] == 'box' for c in body['charts']))

    def test_few_columns_render_all(self):
        upload(self.client, numeric=3)
        body = self.client.post('/api/group-analysis', json={'group_by': 'group'}).get_json()
        self.assertEqual(body['charts_total'], 4); self.assertEqual(len(body['charts']), 4)
        self.assertEqual({c['variable']: c['chart_kind'] for c in body['charts']},
                         {'v000': 'box', 'v001': 'box', 'v002': 'box', 'cat': 'bar'})

    def test_lazy_chart_endpoint(self):
        upload(self.client, numeric=2)
        box = self.client.post('/api/group-chart', json={'group_by': 'group', 'variable': 'v001'}).get_json()
        self.assertTrue(box['success'], box); self.assertEqual(box['chart_kind'], 'box')
        self.assertEqual(len(box['data'][0]['y']), 30); self.assertEqual(set(box['data'][0]['x']), {'0', '1'})
        bar = self.client.post('/api/group-chart', json={'group_by': 'group', 'variable': 'cat'}).get_json()
        self.assertEqual(bar['chart_kind'], 'bar')
        # one trace per level; within each group the level counts add up to the group size
        self.assertEqual(sum(trace['y'][0] for trace in bar['data']), 15)
        self.assertEqual(self.client.post('/api/group-chart', json={'group_by': 'group', 'variable': 'nope'}).status_code, 400)
        self.assertEqual(self.client.post('/api/group-chart', json={'group_by': 'nope', 'variable': 'v001'}).status_code, 400)


class SessionSurvivesRestart(unittest.TestCase):
    def test_same_token_keeps_cookie_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = create_app(tmp, 'same-token').test_client()
            client.post('/login', data={'token': 'same-token'})
            # the upload stores the workspace id in the session cookie
            cookie = upload(client).headers.getlist('Set-Cookie')[-1].split(';')[0]
            name, value = cookie.split('=', 1)
            # New app instance = restarted server (same data dir and token, as the .command launcher does)
            restarted = create_app(tmp, 'same-token').test_client()
            restarted.set_cookie(name, value, domain='localhost')
            self.assertTrue(restarted.get('/api/workspace').get_json()['loaded'])
            other_token = create_app(tmp, 'other-token').test_client()
            other_token.set_cookie(name, value, domain='localhost')
            self.assertEqual(other_token.get('/api/workspace').status_code, 401)


if __name__ == '__main__':
    unittest.main()
