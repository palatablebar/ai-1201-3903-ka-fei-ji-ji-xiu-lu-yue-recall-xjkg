import json
import subprocess
import sys
import threading
from urllib.error import HTTPError
from urllib.request import Request as Call, urlopen

from brewrescue.http_api import Server
from tests.fixture import Base, DEGRADED, QUERY, REGISTRY


def timing_registry(adapter_minutes):
    registry = json.loads(json.dumps(REGISTRY))
    registry['policy']['operation'] = {
        'max_travel': 720,
        'adapter_routes': [
            {'source':'r12','target':'r14','adapter':'coupler12','minutes':adapter_minutes}],
    }
    return registry


class TestEntryPoint(Base):
    def test_cli_demo_applies_correction_with_quarantine(self):
        output = subprocess.check_output([sys.executable,'-m','brewrescue','demo','--degraded'], text=True)
        result = json.loads(output)
        self.assertEqual(result['previous']['version'], 1)
        self.assertEqual(result['decision']['version'], 2)
        self.assertGreater(len(result['update']['rejected']), 0)
        self.assertNotIn('private', [item['key'] for item in result['decision']['items']])
        self.assertTrue(result['previous']['items'])

    def test_http_same_state_then_reopen(self):
        with Server(('127.0.0.1', 0), self.home) as server:
            runner = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
            runner.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                def request(path, payload=None):
                    body = json.dumps(payload).encode() if payload is not None else None
                    req = Call(base+path, data=body, headers={'Content-Type':'application/json'})
                    with urlopen(req, timeout=3) as res:
                        self.assertEqual(res.status, 200)
                        return json.load(res)

                self.assertIn('/recall-repair', request('/routes')['POST'])
                self.assertEqual(request('/healthz')['epoch'], 0)
                one = request('/releases', REGISTRY)
                first = request('/recall-repair', QUERY)
                self.assertEqual((one['version'], first['version']), (1,1))
                self.assertTrue(first['items'])
                self.assertEqual(request('/recall-repair', QUERY), first)
                two = request('/releases', DEGRADED)
                self.assertEqual(len(two['rejected']), 1)
                with self.assertRaises(HTTPError) as error:
                    request('/releases', DEGRADED)
                self.assertEqual(error.exception.code, 409)
                error.exception.close()
                self.assertEqual(request('/activity')['generation']['version'], 2)
            finally:
                server.shutdown()
                runner.join(timeout=3)
        self.assertEqual(self.restart().status()['version'], 2)

    def test_timing_rule_update_invalidates_cached_ranking(self):
        query = dict(QUERY, facets={**QUERY['facets'], 'connector':'r14'})
        self.desk.catalog.promote(timing_registry(8))
        before = self.desk.find(query)
        self.assertEqual(before['epoch'], 1)
        lead_before = [e for item in before['items'] for e in item['evidence']
                       if e['type']=='operator_check'][0]['lead_minutes']
        # 上游耗时规则更新：adapter assembly 8 -> 100 minutes
        self.desk.catalog.promote(dict(timing_registry(100), expected_epoch=1))
        after = self.desk.find(query)
        lead_after = [e for item in after['items'] for e in item['evidence']
                      if e['type']=='operator_check'][0]['lead_minutes']
        self.assertEqual(after['epoch'], 2)
        self.assertEqual((lead_before, lead_after), (34, 126))
        self.assertNotEqual(before['items'][0]['score'], after['items'][0]['score'])
