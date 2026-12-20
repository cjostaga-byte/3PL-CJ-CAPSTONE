"""
Integrated Workforce Staffing & Hub Coverage Risk Model
3PL Workforce Management System

Uses ONLY verified scikit-learn algorithms:
  1. Linear Regression (Ordinary Least Squares)
     https://scikit-learn.org/stable/modules/linear_model.html#ordinary-least-squares
     https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html
  2. Random Forest Regressor (Breiman, 2001)
     https://scikit-learn.org/stable/modules/ensemble.html#forests-of-randomized-trees
     https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestRegressor.html
     https://link.springer.com/article/10.1023/A:1010933404324

Combines hub-level ML turnover prediction + ML Leave Demand forecast + 90% shift coverage target.
Does NOT run individual employee predictions behind the scenes.
"""

import math
from typing import Dict, Any, List
import numpy as np
from django.utils import timezone
from sklearn.linear_model import LinearRegression
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

from employees.models import Hub, Employee, Attendance, ManualAttendance, Payroll
from employees.ml.leave_demand_model import forecast_future_leave_demand

WORKFORCE_MODEL_REFERENCES = [
    {
        'model': 'Linear Regression (Ordinary Least Squares)',
        'formula': 'r_hat_h = w_0 + sum(w_j * z_hj), minimizing ||Z*w - r||_2^2',
        'description': 'Predicts hub turnover rate from hub-level historical attendance, overtime, tenure, and role mix.',
        'url': 'https://scikit-learn.org/stable/modules/linear_model.html#ordinary-least-squares',
        'api_url': 'https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html',
    },
    {
        'model': 'Random Forest Regressor',
        'formula': 'r_hat_h = (1/T) * sum_{k=1..T} h_k(z_h)',
        'description': 'Bootstrap-aggregated ensemble of regression trees predicting hub turnover rate (Breiman, 2001).',
        'url': 'https://scikit-learn.org/stable/modules/ensemble.html#forests-of-randomized-trees',
        'api_url': 'https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestRegressor.html',
        'paper_url': 'https://link.springer.com/article/10.1023/A:1010933404324',
    },
]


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


def _predict_hub_turnover_rates(hubs: List[Hub]) -> tuple[Dict[int, float], str, List[Dict[str, Any]]]:
    """
    Train Linear Regression and Random Forest Regressor on hub-level aggregate
    historical records to estimate each hub's turnover rate without predicting
    individual employees.
    """
    today = timezone.now().date()
    employees = list(
        Employee.objects.only('id', 'hub_id', 'status', 'position', 'hired_date').all()
    )

    att_by_emp: Dict[int, List[str]] = {}
    for emp_id, st in ManualAttendance.objects.values_list('employee_id', 'status'):
        att_by_emp.setdefault(emp_id, []).append((st or '').strip().lower())
    for emp_id, st in Attendance.objects.values_list('employee_id', 'status'):
        att_by_emp.setdefault(emp_id, []).append((st or '').strip().lower())

    ot_by_emp: Dict[int, List[float]] = {}
    for emp_id, ot in Payroll.objects.values_list('employee_id', 'overtime_hours'):
        ot_by_emp.setdefault(emp_id, []).append(float(ot or 0.0))

    emps_by_hub: Dict[int, List[Employee]] = {}
    for emp in employees:
        if emp.hub_id:
            emps_by_hub.setdefault(emp.hub_id, []).append(emp)

    hub_rows = []
    hub_ids_with_data = []

    for hub in hubs:
        h_emps = emps_by_hub.get(hub.id, [])
        total_staff = len(h_emps)
        if total_staff == 0:
            continue

        active_count = sum(1 for e in h_emps if e.status == 'Active')
        resigned_count = sum(1 for e in h_emps if e.status in ('Resign', 'AWOL', 'Blacklist'))
        rider_count = sum(
            1 for e in h_emps
            if any(k in (e.position or '').lower() for k in ('rider', 'driver', 'courier'))
        )

        tenures = []
        att_rates = []
        ot_vals = []
        for e in h_emps:
            if e.hired_date:
                tenures.append(max(0.1, (today - e.hired_date).days / 365.25))
            else:
                tenures.append(1.0)
            statuses = att_by_emp.get(e.id, [])
            if statuses:
                attended = sum(1 for s in statuses if 'absent' not in s)
                att_rates.append(attended / len(statuses))
            else:
                att_rates.append(1.0)
            emp_ots = ot_by_emp.get(e.id, [])
            ot_vals.append(sum(emp_ots) / len(emp_ots) if emp_ots else 0.0)

        hub_rows.append([
            float(total_staff),
            float(rider_count / total_staff),
            float(sum(att_rates) / len(att_rates)),
            float(sum(ot_vals) / len(ot_vals)),
            float(sum(tenures) / len(tenures)),
        ])
        hub_ids_with_data.append((hub.id, float(resigned_count / total_staff)))

    if len(hub_rows) < 2:
        return {h.id: 0.0 for h in hubs}, 'Random Forest Regressor', []

    X = np.array(hub_rows, dtype=float)
    y = np.array([rate for _, rate in hub_ids_with_data], dtype=float)

    if len(hub_rows) >= 8:
        X_tr, X_val, y_tr, y_val = train_test_split(X, y, test_size=0.25, random_state=42)
    else:
        X_tr, X_val, y_tr, y_val = X, X, y, y

    scaler_val = StandardScaler()
    X_tr_s = scaler_val.fit_transform(X_tr)
    X_val_s = scaler_val.transform(X_val)

    lr_val = LinearRegression()
    rf_val = RandomForestRegressor(n_estimators=100, max_depth=4, random_state=42, n_jobs=-1)
    lr_val.fit(X_tr_s, y_tr)
    rf_val.fit(X_tr_s, y_tr)

    lr_preds_val = np.clip(lr_val.predict(X_val_s), 0.0, 1.0)
    rf_preds_val = np.clip(rf_val.predict(X_val_s), 0.0, 1.0)

    def _metrics(name: str, yt: np.ndarray, yp: np.ndarray) -> Dict[str, Any]:
        return {
            'model_name': name,
            'mae': round(float(mean_absolute_error(yt, yp)), 4),
            'rmse': round(float(np.sqrt(mean_squared_error(yt, yp))), 4),
            'r2_score': round(float(r2_score(yt, yp)) if len(yt) >= 2 else 0.0, 4),
        }

    lr_ev = _metrics('Linear Regression', y_val, lr_preds_val)
    rf_ev = _metrics('Random Forest Regressor', y_val, rf_preds_val)
    evaluations = [lr_ev, rf_ev]

    selected_name = 'Random Forest Regressor' if rf_ev['rmse'] <= lr_ev['rmse'] else 'Linear Regression'

    full_scaler = StandardScaler()
    X_full_s = full_scaler.fit_transform(X)
    lr_full = LinearRegression()
    rf_full = RandomForestRegressor(n_estimators=100, max_depth=4, random_state=42, n_jobs=-1)
    lr_full.fit(X_full_s, y)
    rf_full.fit(X_full_s, y)

    selected = rf_full if selected_name == 'Random Forest Regressor' else lr_full
    predicted_rates = np.clip(selected.predict(X_full_s), 0.0, 1.0)

    rate_map: Dict[int, float] = {h.id: 0.0 for h in hubs}
    for (hub_id, _), pred_rate in zip(hub_ids_with_data, predicted_rates):
        rate_map[hub_id] = float(pred_rate)

    return rate_map, selected_name, evaluations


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
    Synthesize hub-level Linear Regression & Random Forest turnover estimates
    and Leave Demand ML forecasts against the 90% hub shift coverage target.

    Exact Equations:
      Estimated Available = max(0, Active - Predicted Leaves - Projected Attrition)
      Net Gap             = Estimated Available - Required Workers
    """
    horizon_days = max(1, min(90, int(horizon_days or 14)))

    if leave_data is None:
        leave_data = forecast_future_leave_demand(days_ahead=horizon_days)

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
    active_by_hub: Dict[int, int] = {}
    for emp in Employee.objects.filter(status='Active').only('id', 'hub_id'):
        if emp.hub_id:
            active_by_hub[emp.hub_id] = active_by_hub.get(emp.hub_id, 0) + 1

    hub_turnover_rates, selected_model_name, model_evaluations = _predict_hub_turnover_rates(hubs)

    # Pro-rata horizon conversion from hub annual turnover rate (horizon_days / 365)
    hub_raw_attr_weights: List[float] = []
    for hub in hubs:
        current_active = active_by_hub.get(hub.id, 0)
        rate = hub_turnover_rates.get(hub.id, 0.0)
        hub_raw_attr_weights.append(current_active * rate * (horizon_days / 365.0))

    total_attrition_target = int(round(sum(hub_raw_attr_weights)))
    allocated_hub_attrition = _allocate_float_counts(total_attrition_target, hub_raw_attr_weights)

    hub_records: List[Dict[str, Any]] = []
    total_active_all = 0
    total_leave_all = 0
    total_attrition_all = 0
    total_available_all = 0
    total_required_all = 0

    for idx, hub in enumerate(hubs):
        current_active = active_by_hub.get(hub.id, 0)

        predicted_leave = hub_leaves_by_id.get(
            hub.id,
            hub_leaves_by_name.get(hub.name, 0),
        )
        predicted_leave = min(current_active, max(0, int(predicted_leave)))

        predicted_attrition = min(
            max(0, current_active - predicted_leave),
            allocated_hub_attrition[idx],
        )

        estimated_available = max(0, current_active - predicted_leave - predicted_attrition)
        required_workers = max(1, int(round(current_active * 0.90))) if current_active > 0 else 0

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
        'model_name': selected_model_name,
        'models_used': ['Linear Regression', 'Random Forest Regressor'],
        'model_evaluations': model_evaluations,
        'model_references': WORKFORCE_MODEL_REFERENCES,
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
