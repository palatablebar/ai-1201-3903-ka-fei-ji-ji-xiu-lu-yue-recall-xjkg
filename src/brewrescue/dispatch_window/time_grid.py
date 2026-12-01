from bisect import bisect_right
from dataclasses import dataclass

from ..model import ContractError, integer, mapping, sequence, strings
from .contracts import Window, available_span, span_set


@dataclass(frozen=True)
class DispatchRules:
    blackout: dict
    duration: int
    required: tuple


def compile_rules(settings):
    value = mapping(settings.get('blackout', {}), 'blackout')
    blackout = {region: span_set(windows) for region, windows in value.items()}
    duration = integer(settings.get('duration', 300), 'minimum duration', 1, 86400)
    required = strings(settings.get('required_facets', []), 'required facets')
    return DispatchRules(blackout, duration, required)


def intersect(windows, interval):
    borders = [span.start for span in windows]
    right = bisect_right(borders, interval.start)
    for candidate in windows[max(0, right-1):right+1]:
        if interval.overlaps(candidate):
            return True
    return False


def occupancy(raw, wish):
    active = []
    for value in sequence(raw,'dispatch commitments',85):
        reservation = mapping(value,'dispatch commitment')
        slot = Window.parse(reservation.get('window'))
        if slot.overlaps(wish):
            units = integer(reservation.get('used',1),'occupied slots',1,200)
            active.append((max(wish.start,slot.start),units))
            active.append((min(wish.end,slot.end),-units))
    total = maximum = 0
    for _,delta in sorted(active):
        total += delta
        maximum = max(total,maximum)
    return maximum


def capacity_of(row):
    capacity = row['attributes'].get('capacity', 1)
    if type(capacity) is not int or capacity <= 0:
        return 'NO_CAPACITY', None
    if capacity > 5000:
        return 'INVALID_CAPACITY', None
    return None, capacity


def window_free_of_busy(row, wish):
    holds = span_set(row['attributes'].get('busy', []))
    return any(gap.start == wish.start and gap.end == wish.end
               for gap in available_span(holds, wish.start, wish.end))


def blackout_hit(rules, region, wish):
    local = rules.blackout.get(region, ())
    global_hold = rules.blackout.get('all', ())
    return intersect(local, wish) or intersect(global_hold, wish)


def capacity_denial(row, wish):
    reason, capacity = capacity_of(row)
    if reason:
        return reason
    if occupancy(row['attributes'].get('reservations', []), wish) >= capacity:
        return 'CAPACITY_ALREADY_ALLOCATED'
    return None


def evaluate(row, request, rules):
    end = request.at + rules.duration
    if end > row['ends']:
        return 'INSUFFICIENT_SLOT_DURATION'
    wish = Window(request.at, end)
    for facet in rules.required:
        target = request.facets.get(facet)
        if target and target != row['facets'].get(facet):
            return 'INCOMPATIBLE_FULFILLMENT'
    if blackout_hit(rules, request.region, wish):
        return 'REGIONAL_BLACKOUT'
    return capacity_of(row)[0]


def schedule_windows(request, rules, lead, assembly):
    """预装与施工占窗：adapter assembly occupies [at, at+assembly), the on-site
    construction window starts only after travel and assembly are deducted."""
    segments = []
    if assembly > 0:
        segments.append(Window(request.at, request.at + assembly))
    start = request.at + lead
    segments.append(Window(start, start + rules.duration))
    return segments


def segment_denial(row, request, rules, wish):
    if wish.end > row['ends']:
        return 'INSUFFICIENT_SLOT_DURATION'
    if blackout_hit(rules, request.region, wish):
        return 'REGIONAL_BLACKOUT'
    if not window_free_of_busy(row, wish):
        return 'SLOT_IN_USE'
    return capacity_denial(row, wish)


def evaluate_schedule(row, request, rules, lead, assembly):
    """Verify the pre-assembly and construction occupancy windows separately;
    any segment hitting busy, blackout, full capacity or end-of-shift refuses."""
    for wish in schedule_windows(request, rules, lead, assembly):
        reason = segment_denial(row, request, rules, wish)
        if reason:
            return reason
    return None
