from dataclasses import replace
import json

from brewrescue.connector_routes.service import assess, validate
from brewrescue.technician_load.contracts import Cohort
from brewrescue.model import Candidate, Request, record
from tests.fixture import Base, DATA, QUERY


CONDITIONS = json.loads((DATA/'operator_checks.json').read_text())


class TestOperations(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        self.snapshot = self.desk.catalog.read()
        row = self.snapshot.rows['first']
        self.first = Candidate('first', row, 1)

    def operation(self, options='accept', entries=None):
        query = Request.parse(QUERY)
        query = replace(query, facets=query.facets | CONDITIONS[options])
        return assess(self.snapshot, query, [self.first] if entries is None else entries, Cohort())

    def test_published_reference_check_yields_witness(self):
        accepted, filtered = self.operation()
        self.assertEqual(filtered,{})
        self.assertEqual(len(accepted),1)
        evidence = [line for line in accepted[0].evidence if line['type']=='operator_check']
        self.assertEqual(len(evidence),1)
        self.assertIn(CONDITIONS['evidence'], evidence[0])

    def test_structured_conflict_excludes_candidate(self):
        accepted, filtered = self.operation('deny')
        self.assertEqual(accepted,[])
        self.assertEqual(filtered,{CONDITIONS['reason']:1})

    def test_repeat_after_process_restart_keeps_business_result(self):
        direct = self.operation()
        self.snapshot = self.restart().catalog.read()
        self.assertEqual(self.operation(), direct)

    def test_empty_operator_batch_is_neutral(self):
        self.assertEqual(self.operation(entries=[]),([],{}))

    def test_operator_check_does_not_mutate_original(self):
        evaluation, _ = self.operation()
        self.assertEqual(self.first.evidence, ())
        self.assertTrue(evaluation[0].evidence)
        self.assertEqual(evaluation[0].row,self.first.row)

    def test_declared_operation_coexists_with_empty_policy(self):
        self.assertIsNotNone(validate({}))
        self.assertIsNotNone(validate(self.snapshot.policy))


class TestScheduleGate(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        snapshot = self.desk.catalog.read()
        policy = dict(snapshot.policy)
        policy['operation'] = dict(policy.get('operation', {}), max_travel=720)
        self.snapshot = replace(snapshot, policy=policy)

    def row(self, **attributes):
        base = {'capacity':1,'busy':[],'arrival_minutes':0}
        base.update(attributes)
        return record({'key':'k','title':'t','starts':0,'ends':20000,'attributes':base})

    def operate(self, row, **facets):
        query = Request.parse({'query':'q','at':12000,'facets':facets})
        return assess(self.snapshot, query, [Candidate('k', row, 1.0)], Cohort())

    def test_construction_window_collision_refuses_dispatch(self):
        accepted, filtered = self.operate(self.row(arrival_minutes=100, busy=[[12100,12200]]))
        self.assertEqual(accepted, [])
        self.assertEqual(filtered, {'SLOT_IN_USE':1})

    def test_travel_gap_busy_still_dispatchable(self):
        accepted, filtered = self.operate(self.row(arrival_minutes=100, busy=[[12010,12050]]))
        self.assertEqual(len(accepted), 1)
        self.assertEqual(filtered, {})

    def test_preassembly_window_collision_refuses_dispatch(self):
        row = self.row(arrival_minutes=26, connectors=['r12'], spare_adapters=['coupler12'],
                       busy=[[12000,12005]])
        accepted, filtered = self.operate(row, connector='r14')
        self.assertEqual(accepted, [])
        self.assertEqual(filtered, {'SLOT_IN_USE':1})

    def test_accepted_plan_carries_lead_evidence(self):
        row = self.row(arrival_minutes=26, connectors=['r12'], spare_adapters=['coupler12'])
        accepted, _ = self.operate(row, connector='r14')
        evidence = [line for line in accepted[0].evidence if line['type']=='operator_check']
        self.assertEqual(evidence[0]['lead_minutes'], 34)
        self.assertEqual(evidence[0]['preassembly_minutes'], 8)
