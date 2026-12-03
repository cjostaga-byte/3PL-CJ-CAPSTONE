"""
Future Leave Demand Forecasting Model
3PL Workforce Management System
"""

import math
from datetime import date, timedelta
from typing import Dict, Any, List
from django.utils import timezone

from employees.models import Employee, LeaveRequest, Hub

# Philippine National Holidays & Peak Logistics periods (month, day)
PH_HOLIDAY_DATES = [
    (1, 1, "New Year's Day"),
    (4, 9, "Araw ng Kagitingan"),
    (5, 1, "Labor Day"),
    (6, 12, "Independence Day"),
    (8, 25, "National Heroes Day"),
    (11, 1, "All Saints' Day"),
    (11, 2, "All Souls' Day"),
    (11, 30, "Bonifacio Day"),
    (12, 8, "Feast of Immaculate Conception"),
    (12, 24, "Christmas Eve"),
    (12, 25, "Christmas Day"),
    (12, 30, "Rizal Day"),
    (12, 31, "New Year's Eve"),
]


def _get_nearby_holidays(start_date: date, end_date: date, window_days: int = 3) -> List[str]:
    """Return holiday names occurring within `window_days` of the forecast window."""
    found: List[str] = []
    years = {start_date.year, end_date.year}
    for yr in sorted(years):
        for m, d, name in PH_HOLIDAY_DATES:
            try:
                h_date = date(yr, m, d)
                if (start_date - timedelta(days=window_days)) <= h_date <= (end_date + timedelta(days=window_days)):
                    if name not in found:
                        found.append(name)
            except ValueError:
                pass
    return found


def _is_holiday_proximate(target_date: date, window_days: int = 3) -> int:
    """Check if the target date is within `window_days` of a known holiday."""
    for m, d, _ in PH_HOLIDAY_DATES:
        try:
            h_date = date(target_date.year, m, d)
            if abs((h_date - target_date).days) <= window_days:
                return 1
        except ValueError:
            pass
    return 0


def _allocate_counts(total: int, weights: List[int]) -> List[int]:
    """
    Distribute an integer `total` proportionally across buckets using
    largest-remainder rounding so the bucket sum matches `total` exactly.
    """
    if total <= 0 or not weights:
        return [0] * len(weights)
    weight_sum = sum(weights)
    if weight_sum <= 0:
        return [0] * len(weights)

    exact_shares = [(total * w) / weight_sum for w in weights]
    floors = [int(math.floor(s)) for s in exact_shares]
    remainder = total - sum(floors)
    remainders = sorted(
        [(exact_shares[i] - floors[i], i) for i in range(len(weights))],
        key=lambda x: x[0],
        reverse=True,
    )
    for k in range(remainder):
        floors[remainders[k][1]] += 1
    return floors


def _classify_role(position: str | None) -> str:
    role_lower = (position or '').lower()
    if any(k in role_lower for k in ('rider', 'driver', 'courier', 'delivery')):
        return 'Riders & Drivers'
    if any(k in role_lower for k in ('sorter', 'checker', 'scanner', 'encoder', 'loader', 'unloader', 'packer', 'picker', 'warehouse', 'dispatcher')):
        return 'Warehouse & Hub Ops'
    return 'Admin, HR & Support'


def _build_leave_insights(
    days_ahead: int,
    total_predicted: int,
    scheduled_overlapping: int,
    daily_forecasts: List[Dict[str, Any]],
    hub_leave_demand: List[Dict[str, Any]],
    role_leave_demand: List[Dict[str, Any]],
    nearby_holidays: List[str],
) -> List[str]:
    insights: List[str] = []
    avg_per_day = round(total_predicted / max(1, days_ahead), 1)

    peak = max(daily_forecasts, key=lambda d: d['expected_leaves']) if daily_forecasts else None
    peak_str = f" Expected peak is on {peak['date']} ({peak['day_name']}) with ~{peak['expected_leaves']} requests." if peak else ''

    sched_str = (
        f' This includes {scheduled_overlapping} pending or approved leave request{"s" if scheduled_overlapping != 1 else ""} already filed for this period.'
        if scheduled_overlapping > 0
        else ''
    )

    insights.append(
        f'Projected {total_predicted} leave request{"s" if total_predicted != 1 else ""} over the next {days_ahead} days '
        f'(about {avg_per_day} per day across all hubs).{peak_str}{sched_str}'
    )

    if hub_leave_demand:
        top_hub = max(hub_leave_demand, key=lambda h: h['predicted_leaves'])
        if top_hub['predicted_leaves'] > 0:
            insights.append(
                f'{top_hub["hub_name"]} ({top_hub["active_staff"]} active staff) is projected to see the most leave activity '
                f'with {top_hub["predicted_leaves"]} expected request{"s" if top_hub["predicted_leaves"] != 1 else ""}.'
            )

    if role_leave_demand:
        top_role = max(role_leave_demand, key=lambda r: r['predicted_leaves'])
        if top_role['predicted_leaves'] > 0:
            insights.append(
                f'{top_role["role"]} ({top_role["count"]} active staff) accounts for the largest share of upcoming leaves '
                f'({top_role["predicted_leaves"]} of {total_predicted} projected requests).'
            )

    if nearby_holidays:
        insights.append(
            f'Holiday period alert: {", ".join(nearby_holidays[:2])} fall{"s" if len(nearby_holidays) == 1 else ""} near this window, '
            f'which typically raises leave requests before and after the holiday.'
        )

    return insights


def forecast_future_leave_demand(days_ahead: int = 14) -> Dict[str, Any]:
    """
    Predict future leave demand over `days_ahead` days using historical leave velocity,
    already-scheduled requests, active headcount, weekday patterns, and Philippine holidays.
    """
    days_ahead = max(1, min(90, int(days_ahead or 14)))
    today = timezone.now().date()
    forecast_start = today
    forecast_end = today + timedelta(days=days_ahead - 1)

    # 1. Fetch active workforce
    active_employees = list(
        Employee.objects.filter(status='Active').only('id', 'position', 'employment_type', 'hub_id')
    )
    total_active = len(active_employees)

    role_counts = {
        'Riders & Drivers': 0,
        'Warehouse & Hub Ops': 0,
        'Admin, HR & Support': 0,
    }
    hub_staff_counts: Dict[int, int] = {}

    for emp in active_employees:
        role_counts[_classify_role(emp.position)] += 1
        if emp.hub_id:
            hub_staff_counts[emp.hub_id] = hub_staff_counts.get(emp.hub_id, 0) + 1

    riders_count = role_counts['Riders & Drivers']

    # 2. Fetch Hubs
    hubs = list(Hub.objects.only('id', 'name').order_by('name'))

    # 3. Historical leave request velocity (company-wide, past 90 days)
    ninety_days_ago = today - timedelta(days=90)
    total_recent_leaves = LeaveRequest.objects.filter(
        start_date__gte=ninety_days_ago,
        start_date__lte=today,
    ).count()

    # Check actual filed requests overlapping the upcoming forecast window
    upcoming_leaves = list(
        LeaveRequest.objects.filter(
            start_date__lte=forecast_end,
            end_date__gte=forecast_start,
            status__in=['approved', 'pending'],
        ).only('id', 'start_date', 'end_date', 'status')
    )
    scheduled_overlapping = len(upcoming_leaves)

    # Daily baseline rate across the WHOLE active workforce (no artificial /20 multiplier)
    baseline_floor = max(0.10, total_active * 0.0005) if total_active > 0 else 0.15
    if total_recent_leaves > 0:
        hist_daily_rate = total_recent_leaves / 90.0
        # Blend empirical 90-day velocity with headcount floor so sparse months remain sensible
        daily_base_leave_rate = max(hist_daily_rate, total_active * 0.0003)
    else:
        daily_base_leave_rate = baseline_floor

    # 4. Daily forecasts for exact `days_ahead` days
    daily_forecasts: List[Dict[str, Any]] = []
    accumulated_expected = 0.0
    variance_sum = 0.0

    # Mild fatigue factor when field riders exceed 50% of active staff
    rider_share_mult = 1.10 if total_active > 0 and (riders_count / total_active) > 0.50 else 1.0

    for offset in range(days_ahead):
        current_d = forecast_start + timedelta(days=offset)
        day_of_week = current_d.weekday()  # 0=Mon, 6=Sun
        is_weekend = day_of_week in (5, 6)
        is_shoulder = day_of_week in (0, 4)  # Mon / Fri
        holiday_near = _is_holiday_proximate(current_d)

        # Normalized day multiplier (average week stays ~1.0x; holiday weeks rise ~1.4x)
        if holiday_near:
            day_mult = 1.40
        elif is_shoulder:
            day_mult = 1.18
        elif is_weekend:
            day_mult = 0.72
        else:
            day_mult = 0.96

        # Count already-scheduled active requests covering this specific day
        scheduled_on_day = sum(
            1 for lv in upcoming_leaves
            if lv.start_date <= current_d <= lv.end_date
        )

        modeled_day = daily_base_leave_rate * day_mult * rider_share_mult
        expected_day_leaves = max(float(scheduled_on_day), modeled_day)
        day_std = max(0.15, expected_day_leaves * 0.28)

        accumulated_expected += expected_day_leaves
        variance_sum += (day_std ** 2)

        daily_forecasts.append({
            'date': current_d.strftime('%Y-%m-%d'),
            'day_name': current_d.strftime('%a'),
            'day_of_week': current_d.strftime('%a'),
            'expected_leaves': round(expected_day_leaves, 2),
            'predicted_leave_count': round(expected_day_leaves, 2),
            'scheduled_leaves': scheduled_on_day,
            'holiday_proximate': bool(holiday_near),
            'high_demand_day': bool(is_shoulder or holiday_near),
        })

    total_predicted = max(scheduled_overlapping, int(round(accumulated_expected)))
    std_total = math.sqrt(variance_sum)

    # 95% Prediction Interval
    lower_bound = max(scheduled_overlapping, int(round(accumulated_expected - 1.96 * std_total)))
    upper_bound = max(total_predicted, int(round(accumulated_expected + 1.96 * std_total)))

    # 5. Distribute total_predicted across Hubs using exact largest-remainder allocation
    hub_leave_demand: List[Dict[str, Any]] = []
    if hubs:
        hub_weights = [hub_staff_counts.get(h.id, 0) for h in hubs]
        # Only distribute if at least one hub has staff; otherwise uniform small weights
        if sum(hub_weights) == 0:
            hub_weights = [1 for _ in hubs]
        allocated_hub_leaves = _allocate_counts(total_predicted, hub_weights)

        for idx, hub in enumerate(hubs):
            hub_staff = hub_staff_counts.get(hub.id, 0)
            hub_pred = allocated_hub_leaves[idx]
            hub_leave_demand.append({
                'hub_id': hub.id,
                'hub': hub.name,
                'hub_name': hub.name,
                'active_staff': hub_staff,
                'expected_leaves': hub_pred,
                'predicted_leaves': hub_pred,
                'expected_range': f"{max(0, hub_pred - 1)}–{hub_pred + 2}",
                'risk_status': 'Elevated' if hub_staff > 0 and (hub_pred / hub_staff) >= 0.05 else 'Normal',
            })

    # 6. Distribute total_predicted across Roles using exact largest-remainder allocation
    role_order = ['Riders & Drivers', 'Warehouse & Hub Ops', 'Admin, HR & Support']
    role_impacts = {
        'Riders & Drivers': 'Direct route delivery coverage',
        'Warehouse & Hub Ops': 'Parcel sorting & dispatch shift balance',
        'Admin, HR & Support': 'Supervisory & office support coverage',
    }
    role_weights = [role_counts[r] for r in role_order]
    allocated_role_leaves = _allocate_counts(total_predicted, role_weights)
    role_leave_demand = [
        {
            'role': role_name,
            'count': role_counts[role_name],
            'expected_leaves': allocated_role_leaves[i],
            'predicted_leaves': allocated_role_leaves[i],
            'operational_impact': role_impacts[role_name],
        }
        for i, role_name in enumerate(role_order)
    ]

    nearby_holidays = _get_nearby_holidays(forecast_start, forecast_end)
    insights = _build_leave_insights(
        days_ahead=days_ahead,
        total_predicted=total_predicted,
        scheduled_overlapping=scheduled_overlapping,
        daily_forecasts=daily_forecasts,
        hub_leave_demand=hub_leave_demand,
        role_leave_demand=role_leave_demand,
        nearby_holidays=nearby_holidays,
    )

    period_label = f"{forecast_start.strftime('%b %d')} – {forecast_end.strftime('%b %d, %Y')}"

    return {
        'period_label': period_label,
        'days_ahead': days_ahead,
        'forecast_start': forecast_start.strftime('%Y-%m-%d'),
        'forecast_end': forecast_end.strftime('%Y-%m-%d'),
        'active_workforce': total_active,
        'predicted_leave_requests': total_predicted,
        'scheduled_leave_requests': scheduled_overlapping,
        'daily_average': round(total_predicted / max(1, days_ahead), 1),
        'expected_range_min': lower_bound,
        'expected_range_max': upper_bound,
        'expected_range_label': f"{lower_bound}–{upper_bound} requests",
        'confidence_interval_pct': 95,
        'daily_forecasts': daily_forecasts,
        'hub_leave_demand': hub_leave_demand,
        'role_leave_demand': role_leave_demand,
        'model_name': 'Historical Velocity & Calendar Regression',
        'insights': insights,
    }
