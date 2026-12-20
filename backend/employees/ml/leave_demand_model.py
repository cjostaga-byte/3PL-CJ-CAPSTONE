"""
Future Leave Demand Forecasting Model
3PL Workforce Management System

Uses ONLY verified scikit-learn algorithms and statistical intervals:
  1. Linear Regression (Ordinary Least Squares)
     https://scikit-learn.org/stable/modules/linear_model.html#ordinary-least-squares
     https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html
  2. Random Forest Regressor (Breiman, 2001)
     https://scikit-learn.org/stable/modules/ensemble.html#forests-of-randomized-trees
     https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestRegressor.html
     https://link.springer.com/article/10.1023/A:1010933404324
  3. Residual Standard Error & Student-t Prediction Interval (NIST/SEMATECH 4.1.3.2)
     https://en.wikipedia.org/wiki/Prediction_interval
"""

import math
from datetime import date, timedelta
from typing import Dict, Any, List
import numpy as np
from scipy import stats
from sklearn.linear_model import LinearRegression
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from django.utils import timezone

from employees.models import Employee, LeaveRequest, Hub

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

LEAVE_MODEL_REFERENCES = [
    {
        'model': 'Linear Regression (Ordinary Least Squares)',
        'formula': 'y_hat(t) = w_0 + sum(w_j * x_j(t)), minimizing ||X*w - y||_2^2',
        'description': 'Predicts daily leave count from calendar features (weekday, weekend, holiday proximity, trend).',
        'url': 'https://scikit-learn.org/stable/modules/linear_model.html#ordinary-least-squares',
        'api_url': 'https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html',
    },
    {
        'model': 'Random Forest Regressor',
        'formula': 'y_hat(t) = (1/T) * sum_{k=1..T} h_k(x(t))',
        'description': 'Bootstrap-aggregated ensemble of regression trees minimizing squared error (Breiman, 2001).',
        'url': 'https://scikit-learn.org/stable/modules/ensemble.html#forests-of-randomized-trees',
        'api_url': 'https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestRegressor.html',
        'paper_url': 'https://link.springer.com/article/10.1023/A:1010933404324',
    },
    {
        'model': '95% Regression Prediction Interval',
        'formula': 'y_hat +/- t_{0.975, n-p-1} * s_residual * sqrt(H)',
        'description': 'Interval computed from actual model residual standard error and Student-t critical value.',
        'url': 'https://en.wikipedia.org/wiki/Prediction_interval',
    },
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


def _build_date_features(target_date: date, origin_date: date) -> List[float]:
    """Calendar and trend features for daily leave demand modeling."""
    dow = target_date.weekday()
    return [
        float(dow),
        1.0 if dow in (5, 6) else 0.0,
        1.0 if dow == 0 else 0.0,
        1.0 if dow == 4 else 0.0,
        float(_is_holiday_proximate(target_date)),
        float(target_date.day),
        float((target_date - origin_date).days),
    ]


def _allocate_counts(total: int, weights: List[int]) -> List[int]:
    """
    Distribute an integer `total` proportionally across buckets using
    largest-remainder (Hamilton) rounding so bucket sums equal `total`.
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
    selected_model: str,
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
        f'{selected_model} projects {total_predicted} leave request{"s" if total_predicted != 1 else ""} over the next {days_ahead} days '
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
            f'which is captured in the calendar features.'
        )

    return insights


def _eval_regression(name: str, y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, Any]:
    mae = float(mean_absolute_error(y_true, y_pred))
    rmse = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    try:
        r2 = float(r2_score(y_true, y_pred)) if len(y_true) >= 2 else 0.0
    except Exception:
        r2 = 0.0
    return {
        'model_name': name,
        'mae': round(mae, 3),
        'rmse': round(rmse, 3),
        'r2_score': round(r2, 3),
    }


def forecast_future_leave_demand(days_ahead: int = 14) -> Dict[str, Any]:
    """
    Forecast future daily leave demand over `days_ahead` days using ONLY
    Linear Regression (OLS) and Random Forest Regressor trained on historical
    daily leave request counts from the database.
    """
    days_ahead = max(1, min(90, int(days_ahead or 14)))
    today = timezone.now().date()
    forecast_start = today
    forecast_end = today + timedelta(days=days_ahead - 1)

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

    hubs = list(Hub.objects.only('id', 'name').order_by('name'))

    # Historical leave requests (up to 180 days back)
    lookback_floor = today - timedelta(days=180)
    historical_leaves = list(
        LeaveRequest.objects.filter(
            start_date__lte=today,
            end_date__gte=lookback_floor,
            status__in=['approved', 'pending'],
        ).only('id', 'start_date', 'end_date')
    )

    upcoming_leaves = list(
        LeaveRequest.objects.filter(
            start_date__lte=forecast_end,
            end_date__gte=forecast_start,
            status__in=['approved', 'pending'],
        ).only('id', 'start_date', 'end_date', 'status')
    )
    scheduled_overlapping = len(upcoming_leaves)

    # Build daily historical (X, y) dataset from actual LeaveRequest spans
    daily_forecasts: List[Dict[str, Any]] = []
    model_evaluations: List[Dict[str, Any]] = []
    selected_model_name = 'Random Forest Regressor'
    lr_total_pred = 0.0
    rf_total_pred = 0.0

    if historical_leaves:
        min_hist_date = max(lookback_floor, min(lv.start_date for lv in historical_leaves))
        max_hist_date = min(today, max(lv.end_date for lv in historical_leaves))
        if max_hist_date < min_hist_date:
            max_hist_date = min_hist_date
        # Ensure at least 7 days in series when a single recent leave exists
        if (max_hist_date - min_hist_date).days < 6:
            max_hist_date = min(today, min_hist_date + timedelta(days=6))

        num_hist_days = (max_hist_date - min_hist_date).days + 1
        hist_dates = [min_hist_date + timedelta(days=i) for i in range(num_hist_days)]

        X_hist = np.array([_build_date_features(d, min_hist_date) for d in hist_dates], dtype=float)
        y_hist = np.array([
            sum(1 for lv in historical_leaves if lv.start_date <= d <= lv.end_date)
            for d in hist_dates
        ], dtype=float)

        if len(hist_dates) >= 10:
            split_idx = max(7, int(len(hist_dates) * 0.8))
            X_tr, X_val = X_hist[:split_idx], X_hist[split_idx:]
            y_tr, y_val = y_hist[:split_idx], y_hist[split_idx:]
        else:
            X_tr, X_val = X_hist, X_hist
            y_tr, y_val = y_hist, y_hist

        lr_val = LinearRegression()
        rf_val = RandomForestRegressor(n_estimators=100, max_depth=6, random_state=42, n_jobs=-1)
        lr_val.fit(X_tr, y_tr)
        rf_val.fit(X_tr, y_tr)

        lr_val_pred = np.maximum(0.0, lr_val.predict(X_val))
        rf_val_pred = np.maximum(0.0, rf_val.predict(X_val))

        lr_eval = _eval_regression('Linear Regression', y_val, lr_val_pred)
        rf_eval = _eval_regression('Random Forest Regressor', y_val, rf_val_pred)
        model_evaluations = [lr_eval, rf_eval]

        selected_model_name = (
            'Random Forest Regressor'
            if rf_eval['rmse'] <= lr_eval['rmse']
            else 'Linear Regression'
        )

        # Re-fit both models on full historical dataset
        lr_full = LinearRegression()
        rf_full = RandomForestRegressor(n_estimators=100, max_depth=6, random_state=42, n_jobs=-1)
        lr_full.fit(X_hist, y_hist)
        rf_full.fit(X_hist, y_hist)

        selected_model = rf_full if selected_model_name == 'Random Forest Regressor' else lr_full
        hist_fitted = np.maximum(0.0, selected_model.predict(X_hist))
        residuals = y_hist - hist_fitted
        dof = max(1, len(y_hist) - X_hist.shape[1] - 1)
        residual_std = float(np.sqrt(np.sum(residuals ** 2) / dof))
        t_crit = float(stats.t.ppf(0.975, df=dof))

        accumulated_expected = 0.0
        for offset in range(days_ahead):
            current_d = forecast_start + timedelta(days=offset)
            x_fut = np.array([_build_date_features(current_d, min_hist_date)], dtype=float)
            lr_day = max(0.0, float(lr_full.predict(x_fut)[0]))
            rf_day = max(0.0, float(rf_full.predict(x_fut)[0]))

            model_day = rf_day if selected_model_name == 'Random Forest Regressor' else lr_day
            scheduled_on_day = sum(
                1 for lv in upcoming_leaves if lv.start_date <= current_d <= lv.end_date
            )
            expected_day_leaves = max(float(scheduled_on_day), model_day)

            lr_total_pred += lr_day
            rf_total_pred += rf_day
            accumulated_expected += expected_day_leaves

            dow = current_d.weekday()
            holiday_near = _is_holiday_proximate(current_d)
            daily_forecasts.append({
                'date': current_d.strftime('%Y-%m-%d'),
                'day_name': current_d.strftime('%a'),
                'day_of_week': current_d.strftime('%a'),
                'expected_leaves': round(expected_day_leaves, 2),
                'predicted_leave_count': round(expected_day_leaves, 2),
                'linear_regression_pred': round(lr_day, 2),
                'random_forest_pred': round(rf_day, 2),
                'scheduled_leaves': scheduled_on_day,
                'holiday_proximate': bool(holiday_near),
                'high_demand_day': bool(dow in (0, 4) or holiday_near),
            })

        total_predicted = max(scheduled_overlapping, int(round(accumulated_expected)))
        interval_half_width = t_crit * residual_std * math.sqrt(days_ahead)
        lower_bound = max(scheduled_overlapping, int(round(accumulated_expected - interval_half_width)))
        upper_bound = max(total_predicted, int(round(accumulated_expected + interval_half_width)))
    else:
        # No historical leaves yet: only already-filed upcoming leaves exist
        accumulated_expected = 0.0
        for offset in range(days_ahead):
            current_d = forecast_start + timedelta(days=offset)
            scheduled_on_day = sum(
                1 for lv in upcoming_leaves if lv.start_date <= current_d <= lv.end_date
            )
            accumulated_expected += float(scheduled_on_day)
            dow = current_d.weekday()
            holiday_near = _is_holiday_proximate(current_d)
            daily_forecasts.append({
                'date': current_d.strftime('%Y-%m-%d'),
                'day_name': current_d.strftime('%a'),
                'day_of_week': current_d.strftime('%a'),
                'expected_leaves': float(scheduled_on_day),
                'predicted_leave_count': float(scheduled_on_day),
                'linear_regression_pred': 0.0,
                'random_forest_pred': 0.0,
                'scheduled_leaves': scheduled_on_day,
                'holiday_proximate': bool(holiday_near),
                'high_demand_day': bool(dow in (0, 4) or holiday_near),
            })
        total_predicted = scheduled_overlapping
        lower_bound = scheduled_overlapping
        upper_bound = scheduled_overlapping

    # Proportional largest-remainder apportionment across hubs and roles
    hub_leave_demand: List[Dict[str, Any]] = []
    if hubs:
        hub_weights = [hub_staff_counts.get(h.id, 0) for h in hubs]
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
                'expected_range': f"{max(0, hub_pred - 1)}–{hub_pred + 1}",
                'risk_status': 'Elevated' if hub_staff > 0 and (hub_pred / hub_staff) >= 0.05 else 'Normal',
            })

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
        selected_model=selected_model_name,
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
        'linear_regression_total': round(lr_total_pred, 1),
        'random_forest_total': round(rf_total_pred, 1),
        'daily_average': round(total_predicted / max(1, days_ahead), 1),
        'expected_range_min': lower_bound,
        'expected_range_max': upper_bound,
        'expected_range_label': f"{lower_bound}–{upper_bound} requests",
        'confidence_interval_pct': 95,
        'daily_forecasts': daily_forecasts,
        'hub_leave_demand': hub_leave_demand,
        'role_leave_demand': role_leave_demand,
        'model_name': selected_model_name,
        'models_used': ['Linear Regression', 'Random Forest Regressor'],
        'model_evaluations': model_evaluations,
        'model_references': LEAVE_MODEL_REFERENCES,
        'insights': insights,
    }
