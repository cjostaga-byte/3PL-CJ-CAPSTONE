"""
Integrated Workforce Staffing & Hub Coverage Risk Model
3PL Workforce Management System
Combines Employee Attrition + Future Leave Demand + Hub Coverage Targets
"""

import math
from typing import Dict, Any, List
from employees.models import Hub
from employees.ml.attrition_model import train_and_evaluate_attrition_models
from employees.ml.leave_demand_model import forecast_future_leave_demand


def _allocate_float_counts(total: int, weights: List[float]) -> List[int]:
    """Allocate integer counts across hubs matching `total` using largest remainder."""
    if total <= 0 or not weights:
        return [0] * len(weights)
    w_sum = sum(weights)
    if w_sum <= 0:
        return [0] * len(weights)

    exact = [(total * w) / w_sum for w in weights]
    floors = [int(math.floor(x)) for x in exact]
    rem = total - sum(floors)
    order = sorted([(exact[i] - floors[i], i) for i in range(len(weights))], key=lambda x: x[0], reverse=True)
    for k in range(rem):
        floors[order[k][1]] += 1
    return floors


def _horizon_attrition_weight(emp: Dict[str, Any], horizon_days: int) -> float:
    """
    Convert an employee's annual/overall resignation probability (%) into an expected
    departure probability within the specific `horizon_days` window.
    High-risk staff carry higher near-term likelihood than low-risk baseline staff.
    """
    prob = float(emp.get('resignation_probability_pct', 0.0)) / 100.0
    if prob >= 0.60:
        window_days = 180.0
    elif prob >= 0.30:
        window_days = 270.0
    else:
        window_days = 365.0
    return min(1.0, prob * (horizon_days / window_days))


def _build_staffing_insights(
    horizon_days: int,
    total_active: int,
    total_leave: int,
    total_attrition: int,
    total_available: int,
    total_required: int,
    total_gap: int,
    hub_records: List[Dict[str, Any]],
) -> List[str]:
    """Generate plain-English operational takeaways for managers."""
    if total_active == 0:
        return ['No active hub workforce data available yet to evaluate staffing coverage.']

    insights: List[str] = []
    coverage_pct = round((total_available / max(1, total_required)) * 100, 1)

    if total_gap >= 0:
        insights.append(
            f'Overall network coverage over the next {horizon_days} days is healthy at {coverage_pct}% of target '
            f'({total_available} available vs. {total_required} required across hubs, leaving a +{total_gap} worker buffer).'
        )
    else:
        insights.append(
            f'Network-wide staffing is projected {abs(total_gap)} workers short over the next {horizon_days} days '
            f'({total_available} estimated available vs. {total_required} required; {coverage_pct}% coverage).'
        )

    insights.append(
        f'Expected reductions from your {total_active} active staff: '
        f'{total_leave} predicted leave{"s" if total_leave != 1 else ""} and '
        f'{total_attrition} projected turnover loss{"es" if total_attrition != 1 else ""}.'
    )

    shortage_hubs = sorted(
        [r for r in hub_records if r['staffing_gap'] < 0],
        key=lambda r: r['staffing_gap'],
    )
    surplus_hubs = sorted(
        [r for r in hub_records if r['staffing_gap'] > 1],
        key=lambda r: r['staffing_gap'],
        reverse=True,
    )

    if shortage_hubs:
        top_names = ', '.join(
            f"{h['hub_name']} ({h['staffing_gap']})" for h in shortage_hubs[:3]
        )
        action_hint = ''
        if surplus_hubs:
            donor = surplus_hubs[0]
            action_hint = f" Consider temporarily shifting standby staff from {donor['hub_name']} (+{donor['staffing_gap']} buffer)."
        insights.append(
            f'{len(shortage_hubs)} hub{"s" if len(shortage_hubs) != 1 else ""} fall below the 90% shift coverage target: '
            f'{top_names}.{action_hint}'
        )
    else:
        insights.append(
            'Every delivery center is projected to meet its 90% minimum shift coverage target for this period.'
        )

    return insights


def evaluate_workforce_staffing_risk(
    horizon_days: int = 14,
    attrition_data: Dict[str, Any] | None = None,
    leave_data: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """
    Synthesize Attrition Probability and Leave Demand forecasts with
    Hub-level shift coverage targets.

    Exact Equations (matching both summary and per-hub table):
      Estimated Available = max(0, Active - Predicted Leaves - Projected Attrition)
      Net Gap             = Estimated Available - Required Workers
                            (Negative = Deficit/Shortage, 0/+ = Balanced/Surplus)
    """
    horizon_days = max(1, min(90, int(horizon_days or 14)))

    if attrition_data is None:
        attrition_data = train_and_evaluate_attrition_models()
    if leave_data is None:
        leave_data = forecast_future_leave_demand(days_ahead=horizon_days)

    emp_predictions = attrition_data.get('employee_predictions', [])
    hub_leaves_by_id = {
        h['hub_id']: int(h['predicted_leaves'])
        for h in leave_data.get('hub_leave_demand', [])
        if h.get('hub_id') is not None
    }
    hub_leaves_by_name = {
        h['hub_name']: int(h['predicted_leaves'])
        for h in leave_data.get('hub_leave_demand', [])
    }

    hubs = list(Hub.objects.only('id', 'name', 'location', 'city').order_by('name'))

    emps_by_hub_id: Dict[int, List[Dict[str, Any]]] = {}
    emps_by_hub_name: Dict[str, List[Dict[str, Any]]] = {}
    for e in emp_predictions:
        if e.get('status') == 'Active':
            if e.get('hub_id') is not None:
                emps_by_hub_id.setdefault(int(e['hub_id']), []).append(e)
            emps_by_hub_name.setdefault(e.get('hub', ''), []).append(e)

    # First pass: collect raw expected attrition per hub so integer totals sum cleanly
    hub_raw_attr_weights: List[float] = []
    hub_active_lists: List[List[Dict[str, Any]]] = []
    for hub in hubs:
        hub_emps = emps_by_hub_id.get(hub.id)
        if hub_emps is None:
            hub_emps = emps_by_hub_name.get(hub.name, [])
        hub_active_lists.append(hub_emps)
        raw_attr = sum(_horizon_attrition_weight(e, horizon_days) for e in hub_emps)
        hub_raw_attr_weights.append(raw_attr)

    total_attrition_target = int(round(sum(hub_raw_attr_weights)))
    allocated_hub_attrition = _allocate_float_counts(total_attrition_target, hub_raw_attr_weights)

    hub_records: List[Dict[str, Any]] = []
    total_active_all = 0
    total_leave_all = 0
    total_attrition_all = 0
    total_available_all = 0
    total_required_all = 0

    for idx, hub in enumerate(hubs):
        hub_emps = hub_active_lists[idx]
        current_active = len(hub_emps)

        predicted_leave = hub_leaves_by_id.get(
            hub.id,
            hub_leaves_by_name.get(hub.name, 0),
        )
        predicted_leave = min(current_active, max(0, int(predicted_leave)))

        predicted_attrition = min(
            max(0, current_active - predicted_leave),
            allocated_hub_attrition[idx],
        )

        # Exact transparent headcount arithmetic
        estimated_available = max(0, current_active - predicted_leave - predicted_attrition)

        # 90% shift coverage target (allows ~10% normal rest-day / schedule rotation)
        required_workers = max(1, int(round(current_active * 0.90))) if current_active > 0 else 0

        # Standardized Sign Convention:
        # Negative = Shortage / Deficit; 0 or Positive = Balanced / Surplus
        staffing_gap = estimated_available - required_workers
        deficit = max(0, required_workers - estimated_available)
        deficit_ratio = deficit / max(1, required_workers)

        if current_active == 0:
            risk_level = 'No Staff'
            action_recommendation = 'No active staff currently assigned to this hub.'
        elif deficit_ratio >= 0.20:
            risk_level = 'Critical'
            action_recommendation = f'Short by {deficit} staff. Reassign standby riders from nearby hubs or approve overtime.'
        elif deficit_ratio >= 0.10:
            risk_level = 'High'
            action_recommendation = f'Short by {deficit} staff. Schedule on-call (OCW) riders and hold non-urgent leaves.'
        elif deficit > 0:
            risk_level = 'Medium'
            action_recommendation = f'Tight by {deficit} staff. Prepare standby shift coverage.'
        else:
            risk_level = 'Balanced'
            action_recommendation = (
                f'Meets shift coverage target (+{staffing_gap} buffer).'
                if staffing_gap > 0
                else 'Meets exact shift coverage target.'
            )

        hub_records.append({
            'hub_id': hub.id,
            'hub': hub.name,
            'hub_name': hub.name,
            'location': hub.location or hub.city or 'Quezon',
            'current_active': current_active,
            'active_workers': current_active,
            'required_workers': required_workers,
            'predicted_leave': predicted_leave,
            'predicted_attrition': predicted_attrition,
            'estimated_available': estimated_available,
            'staffing_gap': staffing_gap,
            'coverage_pct': round((estimated_available / max(1, required_workers)) * 100, 1) if required_workers > 0 else 100.0,
            'status': risk_level,
            'risk_level': risk_level,
            'recommended_action': action_recommendation,
            'action_recommendation': action_recommendation,
        })

        total_active_all += current_active
        total_leave_all += predicted_leave
        total_attrition_all += predicted_attrition
        total_available_all += estimated_available
        total_required_all += required_workers

    # Sort hubs so those needing attention (largest negative gap) appear first
    hub_records.sort(key=lambda r: (r['staffing_gap'], -r['current_active']))

    total_gap_all = total_available_all - total_required_all
    total_deficit = max(0, total_required_all - total_available_all)
    overall_deficit_ratio = total_deficit / max(1, total_required_all)
    critical_or_high_hubs = sum(1 for r in hub_records if r['risk_level'] in ('Critical', 'High'))

    if overall_deficit_ratio >= 0.15 or (hub_records and critical_or_high_hubs >= max(2, len(hub_records) // 2)):
        overall_risk = 'High'
    elif overall_deficit_ratio > 0.02 or critical_or_high_hubs > 0:
        overall_risk = 'Medium'
    else:
        overall_risk = 'Low'

    insights = _build_staffing_insights(
        horizon_days=horizon_days,
        total_active=total_active_all,
        total_leave=total_leave_all,
        total_attrition=total_attrition_all,
        total_available=total_available_all,
        total_required=total_required_all,
        total_gap=total_gap_all,
        hub_records=hub_records,
    )

    return {
        'horizon_days': horizon_days,
        'overall_risk': overall_risk,
        'total_active_workers': total_active_all,
        'total_required_workers': total_required_all,
        'total_predicted_leave': total_leave_all,
        'total_predicted_attrition': total_attrition_all,
        'total_estimated_available': total_available_all,
        'total_staffing_gap': total_gap_all,
        'coverage_pct': round((total_available_all / max(1, total_required_all)) * 100, 1) if total_required_all > 0 else 100.0,
        'hub_records': hub_records,
        'insights': insights,
    }
