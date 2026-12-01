from dataclasses import replace

from brewrescue.dispatch_window.service import available, eligible_revision
from brewrescue.dispatch_window.time_grid import compile_rules, evaluate_schedule, schedule_windows
from brewrescue.model import Request, record
from tests.fixture import Base, QUERY, SAMPLE


class TestVisibility(Base):
    def setUp(self):
        super().setUp()
        self.publish()
        self.request = Request.parse(QUERY)
        self.view = self.desk.catalog.read()

    def test_hidden_sibling_does_not_leave_reason(self):
        allowed, filtered = available(self.view, self.request)
        self.assertIn('first', allowed)
        self.assertNotIn('private', allowed)
        self.assertFalse(any('private' in x.lower() for x in filtered))

    def test_live_hold_denies_visible_item(self):
        self.hold(1)
        allowed, filtered = available(self.desk.catalog.read(), self.request)
        self.assertNotIn('first', allowed)
        self.assertEqual(filtered['LIVE_HOLD'], 1)

    def test_reversed_region_not_enumerable(self):
        wrong = replace(self.request, region='remote')
        self.assertEqual(available(self.view, wrong), ({}, {}))

    def test_explicit_end_is_exclusive(self):  # TRAP-23
        ends = self.view.rows['first']['ends']
        request = replace(self.request, at=ends)
        present, reasons = available(self.view, request)
        self.assertNotIn('first', present)
        self.assertGreater(reasons['OUTSIDE_VALIDITY'], 0)

    def test_revision_check_must_agree_with_current_row(self):
        self.assertIsNone(eligible_revision(self.view, self.request, 'first', 2))
        self.assertEqual(eligible_revision(self.view, self.request, 'first', 1)['key'], 'first')

    def test_intersect_requires_positive_overlap(self):
        rules = {'duration':300,'blackout':{'central':[[11700,12000],[12300,12400]]}}
        view = replace(self.view, policy={'guard':rules})
        self.assertIn('first', available(view, self.request)[0])
        shifted = replace(self.request, at=12001)
        self.assertNotIn('first', available(view, shifted)[0])
        self.assertIn('REGIONAL_BLACKOUT', available(view, shifted)[1])


class TestSchedule(Base):
    def setUp(self):
        super().setUp()
        self.rules = compile_rules({'duration':300,'blackout':{'central':[[13000,13100]]}})
        self.request = Request.parse({'query':'q','at':12000,'facets':{}})

    def row(self, **attributes):
        base = {'capacity':1,'busy':[],'arrival_minutes':0}
        base.update(attributes)
        return record({'key':'k','title':'t','starts':0,'ends':20000,'attributes':base})

    def test_construction_window_starts_after_travel_and_assembly(self):
        segments = schedule_windows(self.request, self.rules, 34, 8)
        self.assertEqual([(s.start,s.end) for s in segments], [(12000,12008),(12034,12334)])

    def test_no_preassembly_window_without_assembly(self):
        segments = schedule_windows(self.request, self.rules, 26, 0)
        self.assertEqual([(s.start,s.end) for s in segments], [(12026,12326)])

    def test_free_at_dispatch_but_busy_at_construction_is_refused(self):
        row = self.row(busy=[[12100,12200]])
        self.assertEqual(evaluate_schedule(row, self.request, self.rules, 100, 0), 'SLOT_IN_USE')

    def test_busy_only_during_travel_gap_is_allowed(self):
        row = self.row(busy=[[12010,12050]])
        self.assertIsNone(evaluate_schedule(row, self.request, self.rules, 100, 0))

    def test_preassembly_window_hitting_busy_is_refused(self):
        row = self.row(busy=[[12000,12005]])
        self.assertEqual(evaluate_schedule(row, self.request, self.rules, 34, 8), 'SLOT_IN_USE')

    def test_construction_overrun_past_end_of_shift_is_refused(self):
        row = self.row()
        row = record({'key':'k','title':'t','starts':0,'ends':12350,
                      'attributes':{'capacity':1,'arrival_minutes':100}})
        self.assertEqual(evaluate_schedule(row, self.request, self.rules, 100, 0),
                         'INSUFFICIENT_SLOT_DURATION')

    def test_full_capacity_in_construction_window_is_refused(self):
        row = self.row(capacity=1, reservations=[{'window':[12100,12400],'used':1}])
        self.assertEqual(evaluate_schedule(row, self.request, self.rules, 100, 0),
                         'CAPACITY_ALREADY_ALLOCATED')

    def test_blackout_in_construction_window_is_refused(self):
        row = self.row()
        self.assertEqual(evaluate_schedule(row, self.request, self.rules, 720, 0),
                         'REGIONAL_BLACKOUT')

    def test_clean_schedule_is_allowed(self):
        row = self.row(arrival_minutes=26)
        self.assertIsNone(evaluate_schedule(row, self.request, self.rules, 26, 0))
