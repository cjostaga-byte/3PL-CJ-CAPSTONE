"""
Employee Attrition / Resignation Risk Prediction Model
3PL Workforce Management System

Uses ONLY verified scikit-learn algorithms:
  1. Linear Regression (Ordinary Least Squares / Linear Probability Model)
     https://scikit-learn.org/stable/modules/linear_model.html#ordinary-least-squares
     https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html
  2. Random Forest (Breiman, 2001, Ensemble of Decision Trees)
     https://scikit-learn.org/stable/modules/ensemble.html#forests-of-randomized-trees
     https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestClassifier.html
     https://link.springer.com/article/10.1023/A:1010933404324
"""

from datetime import date, timedelta
from typing import Dict, Any, List, Tuple
import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    roc_auc_score,
    confusion_matrix,
    mean_squared_error,
    mean_absolute_error,
    r2_score,
)
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from django.utils import timezone

from employees.models import Employee, Attendance, ManualAttendance, Payroll, LeaveRequest

FEATURE_NAMES = [
    'age',
    'tenure_years',
    'basic_salary',
    'overtime_hours',
    'attendance_rate',
    'late_frequency',
    'absence_frequency',
    'leave_count',
    'recent_leave_days',
    'is_full_time',
    'is_rider',
    'is_sorter',
]

FEATURE_LABELS = {
    'age': 'Employee Age',
    'tenure_years': 'Length of Service (Tenure)',
    'basic_salary': 'Basic Salary Level',
    'overtime_hours': 'Overtime Workload',
    'attendance_rate': 'Attendance Rate',
    'late_frequency': 'Late Arrivals',
    'absence_frequency': 'Recorded Absences',
    'leave_count': 'Total Leave Requests',
    'recent_leave_days': 'Recent Leave Activity (60d)',
    'is_full_time': 'Full-Time Status',
    'is_rider': 'Rider / Driver Role',
    'is_sorter': 'Warehouse / Sorter Role',
}

MODEL_REFERENCES = [
    {
        'model': 'Linear Regression (Ordinary Least Squares)',
        'formula': 'y_hat = w_0 + sum(w_j * z_j), minimizing ||Z*w - y||_2^2; probabilities clipped to [0, 1]',
        'description': 'Standard OLS Linear Probability Model over StandardScaler-normalized employee features.',
        'url': 'https://scikit-learn.org/stable/modules/linear_model.html#ordinary-least-squares',
        'api_url': 'https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LinearRegression.html',
    },
    {
        'model': 'Random Forest Classifier',
        'formula': 'p_hat(y=1|x) = (1/T) * sum_{t=1..T} p_t(y=1|x)',
        'description': 'Bootstrap-aggregated ensemble of decision trees using Gini impurity splits (Breiman, 2001).',
        'url': 'https://scikit-learn.org/stable/modules/ensemble.html#forests-of-randomized-trees',
        'api_url': 'https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestClassifier.html',
        'paper_url': 'https://link.springer.com/article/10.1023/A:1010933404324',
    },
    {
        'model': 'StandardScaler & Model Evaluation Metrics',
        'formula': 'z_j = (x_j - mu_j) / sigma_j; Accuracy, Precision, Recall, F1, ROC-AUC, RMSE, MAE, R^2',
        'description': 'Standard feature z-score normalization and holdout evaluation metrics.',
        'url': 'https://scikit-learn.org/stable/modules/generated/sklearn.preprocessing.StandardScaler.html',
        'api_url': 'https://scikit-learn.org/stable/modules/model_evaluation.html',
    },
]


def _calculate_age(dob: date | None, default_age: int = 28) -> int:
    """Calculate age safely, enforcing 18 as minimum recruitment age."""
    if not dob:
        return default_age
    today = timezone.now().date()
    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    return max(18, age)


def _calculate_tenure(hired_date: date | None) -> float:
    """Calculate tenure in years from hire date."""
    if not hired_date:
        return 1.0
    today = timezone.now().date()
    days = max(0, (today - hired_date).days)
    return max(0.1, round(days / 365.25, 2))


def extract_employee_features() -> pd.DataFrame:
    """
    Extract multi-variable workforce features from the database.
    Combines demographics, Attendance + ManualAttendance, Payroll overtime/absences,
    and LeaveRequest activity.
    """
    employees = Employee.objects.select_related('hub').only(
        'id', 'employee_id', 'firstname', 'lastname', 'position', 'status',
        'date_of_birth', 'hired_date', 'employment_type', 'hub_id', 'hub__name'
    ).all()
    today = timezone.now().date()
    sixty_days_ago = today - timedelta(days=60)

    all_attendance = Attendance.objects.values_list(
        'employee_id', 'date', 'status', 'clock_in_time', 'clock_out_time'
    )
    all_manual_attendance = ManualAttendance.objects.values_list(
        'employee_id', 'date', 'status', 'clock_in_time', 'clock_out_time'
    )
    all_payroll = Payroll.objects.values_list(
        'employee_id', 'period_end', 'basic_salary', 'overtime_hours', 'lates', 'absences'
    )
    all_leaves = LeaveRequest.objects.values_list('employee_id', 'start_date')

    att_map_by_emp: Dict[int, Dict[Any, Any]] = {}
    for emp_id, dt, st, ci, co in all_manual_attendance:
        att_map_by_emp.setdefault(emp_id, {})[dt] = (st, ci, co)
    for emp_id, dt, st, ci, co in all_attendance:
        att_map_by_emp.setdefault(emp_id, {})[dt] = (st, ci, co)

    payroll_by_emp: Dict[int, List[Any]] = {}
    for emp_id, period_end, basic_salary, ot_hrs, lates, absences in all_payroll:
        payroll_by_emp.setdefault(emp_id, []).append((period_end, basic_salary, ot_hrs, lates, absences))

    leaves_by_emp: Dict[int, List[Any]] = {}
    for emp_id, start_dt in all_leaves:
        leaves_by_emp.setdefault(emp_id, []).append(start_dt)

    records = []
    for emp in employees:
        emp_att_records = list(att_map_by_emp.get(emp.id, {}).values())
        emp_pay = payroll_by_emp.get(emp.id, [])
        emp_lvs = leaves_by_emp.get(emp.id, [])

        age = _calculate_age(emp.date_of_birth)
        tenure = _calculate_tenure(emp.hired_date)
        is_full_time = 1 if emp.employment_type == 'Full-time' else 0
        role_lower = (emp.position or '').lower()
        is_rider = 1 if ('rider' in role_lower or 'driver' in role_lower or 'courier' in role_lower) else 0
        is_sorter = 1 if any(k in role_lower for k in ('sorter', 'checker', 'scanner', 'encoder', 'loader', 'packer')) else 0

        if emp_pay:
            sorted_pay = sorted(emp_pay, key=lambda x: x[0] or date.min, reverse=True)
            latest_pay = sorted_pay[0]
            salary = float(latest_pay[1] or 18000.0)
            avg_ot = float(sum(float(p[2] or 0) for p in emp_pay) / len(emp_pay))
            payroll_lates = sum(int(p[3] or 0) for p in emp_pay)
            payroll_absences = sum(int(p[4] or 0) for p in emp_pay)
        else:
            salary = 18500.0 if is_rider else 16500.0
            avg_ot = 0.0
            payroll_lates = 0
            payroll_absences = 0

        total_att = len(emp_att_records)
        if total_att > 0:
            late_count = 0
            absent_count = 0
            attended_count = 0
            computed_ot_hours = 0.0

            for rec_status, rec_ci, rec_co in emp_att_records:
                st = (rec_status or '').strip().lower()
                if 'absent' in st:
                    absent_count += 1
                else:
                    if st == 'late':
                        late_count += 1
                        attended_count += 1
                    elif st == 'present' or rec_ci is not None:
                        attended_count += 1
                    else:
                        absent_count += 1

                    if rec_ci and rec_co:
                        worked_hrs = (rec_co - rec_ci).total_seconds() / 3600.0
                        if worked_hrs > 8.0:
                            computed_ot_hours += min(6.0, worked_hrs - 8.0)

            attendance_rate = round(attended_count / max(1, total_att), 3)
            if not emp_pay and computed_ot_hours > 0:
                avg_ot = round((computed_ot_hours / max(1, total_att)) * min(13, total_att), 1)
        elif emp_pay:
            expected_shifts = max(13, len(emp_pay) * 13)
            late_count = payroll_lates
            absent_count = payroll_absences
            attended_est = max(0, expected_shifts - absent_count)
            attendance_rate = round(attended_est / expected_shifts, 3)
        else:
            attendance_rate = 1.0
            late_count = 0
            absent_count = 0

        total_leaves = len(emp_lvs)
        recent_leaves = sum(
            1 for start_dt in emp_lvs
            if start_dt and start_dt >= sixty_days_ago
        )

        is_resigned = 1 if emp.status in ('Resign', 'AWOL', 'Blacklist') else 0

        records.append({
            'employee_id': emp.id,
            'code': emp.employee_id,
            'name': emp.full_name,
            'hub_id': emp.hub_id,
            'hub': emp.hub.name if emp.hub else 'Headquarters / Unassigned',
            'role': emp.position or 'Logistics Staff',
            'status': emp.status,
            'age': age,
            'tenure_years': tenure,
            'basic_salary': salary,
            'overtime_hours': round(avg_ot, 1),
            'attendance_rate': attendance_rate,
            'late_frequency': late_count,
            'absence_frequency': absent_count,
            'leave_count': total_leaves,
            'recent_leave_days': recent_leaves,
            'is_full_time': is_full_time,
            'is_rider': is_rider,
            'is_sorter': is_sorter,
            'target': is_resigned,
        })

    return pd.DataFrame(records)


def _evaluate_attrition_model(
    name: str,
    y_true: np.ndarray,
    probs: np.ndarray,
    preds: np.ndarray,
) -> Dict[str, Any]:
    """Compute standard scikit-learn classification & regression evaluation metrics."""
    acc = float(accuracy_score(y_true, preds))
    prec = float(precision_score(y_true, preds, zero_division=0))
    rec = float(recall_score(y_true, preds, zero_division=0))
    f1 = float(f1_score(y_true, preds, zero_division=0))
    try:
        auc = float(roc_auc_score(y_true, probs))
    except Exception:
        auc = 0.5
    rmse = float(np.sqrt(mean_squared_error(y_true, probs)))
    mae = float(mean_absolute_error(y_true, probs))
    try:
        r2 = float(r2_score(y_true, probs))
    except Exception:
        r2 = 0.0
    cm = confusion_matrix(y_true, preds).tolist()

    return {
        'model_name': name,
        'accuracy': round(acc * 100, 1),
        'precision': round(prec * 100, 1),
        'recall': round(rec * 100, 1),
        'f1_score': round(f1 * 100, 1),
        'roc_auc': round(auc * 100, 1),
        'rmse': round(rmse, 4),
        'mae': round(mae, 4),
        'r2_score': round(r2, 4),
        'confusion_matrix': cm,
    }


def _fit_models(df: pd.DataFrame) -> Tuple[
    LinearRegression,
    RandomForestClassifier,
    StandardScaler,
    np.ndarray,
    List[Dict[str, Any]],
    str,
    List[Dict[str, Any]],
    bool,
]:
    """
    Fit ONLY LinearRegression (OLS) and RandomForestClassifier on historical workforce records.
    Returns fitted full-dataset models, scaler, scaled feature matrix, evaluations, best model name,
    global feature importances, and holdout indicator.
    """
    X = df[FEATURE_NAMES].values.astype(float)
    y = df['target'].values.astype(int)

    pos_count = int(np.sum(y == 1))
    neg_count = int(np.sum(y == 0))
    used_holdout = pos_count >= 4 and neg_count >= 4

    if used_holdout:
        X_train, X_val, y_train, y_val = train_test_split(
            X, y, test_size=0.25, random_state=42, stratify=y
        )
    else:
        X_train, X_val, y_train, y_val = X, X, y, y

    val_scaler = StandardScaler()
    X_train_scaled = val_scaler.fit_transform(X_train)
    X_val_scaled = val_scaler.transform(X_val)

    lr_val = LinearRegression()
    rf_val = RandomForestClassifier(
        n_estimators=100,
        max_depth=6,
        class_weight='balanced',
        random_state=42,
        n_jobs=-1,
    )

    lr_val.fit(X_train_scaled, y_train)
    rf_val.fit(X_train_scaled, y_train)

    lr_probs_val = np.clip(lr_val.predict(X_val_scaled), 0.0, 1.0)
    lr_preds_val = (lr_probs_val >= 0.5).astype(int)

    rf_probs_val = rf_val.predict_proba(X_val_scaled)[:, 1]
    rf_preds_val = rf_val.predict(X_val_scaled)

    lr_eval = _evaluate_attrition_model('Linear Regression', y_val, lr_probs_val, lr_preds_val)
    rf_eval = _evaluate_attrition_model('Random Forest', y_val, rf_probs_val, rf_preds_val)
    model_evaluations = [lr_eval, rf_eval]

    if (rf_eval['f1_score'], rf_eval['roc_auc']) >= (lr_eval['f1_score'], lr_eval['roc_auc']):
        best_model_name = 'Random Forest'
    else:
        best_model_name = 'Linear Regression'

    # Re-fit both models on full dataset
    full_scaler = StandardScaler()
    X_full_scaled = full_scaler.fit_transform(X)

    lr_full = LinearRegression()
    rf_full = RandomForestClassifier(
        n_estimators=100,
        max_depth=6,
        class_weight='balanced',
        random_state=42,
        n_jobs=-1,
    )
    lr_full.fit(X_full_scaled, y)
    rf_full.fit(X_full_scaled, y)

    rf_imp = rf_full.feature_importances_
    lr_abs = np.abs(lr_full.coef_)
    lr_imp = lr_abs / (np.sum(lr_abs) if np.sum(lr_abs) > 0 else 1.0)
    primary_imp = rf_imp if best_model_name == 'Random Forest' else lr_imp

    global_feature_importance = [
        {
            'feature': FEATURE_LABELS[feat],
            'label': FEATURE_LABELS[feat],
            'key': feat,
            'importance': round(float(imp) * 100, 1),
            'importance_pct': round(float(imp) * 100, 1),
            'random_forest_importance': round(float(rf_w) * 100, 1),
            'linear_regression_weight': round(float(lr_w) * 100, 1),
        }
        for feat, imp, rf_w, lr_w in sorted(
            zip(FEATURE_NAMES, primary_imp, rf_imp, lr_imp),
            key=lambda x: x[1],
            reverse=True,
        )
    ]

    return (
        lr_full,
        rf_full,
        full_scaler,
        X_full_scaled,
        model_evaluations,
        best_model_name,
        global_feature_importance,
        used_holdout,
    )


def _score_employee_row(
    row_idx: int,
    row: Any,
    X_full_scaled: np.ndarray,
    lr_model: LinearRegression,
    rf_model: RandomForestClassifier,
    best_model_name: str,
) -> Dict[str, Any]:
    """
    Score a single employee using ONLY the trained Linear Regression and Random Forest models.
    Contributing factors come directly from the standardized OLS linear equation:
        contribution_j = coef_j * z_j * 100
    """
    x_row = X_full_scaled[row_idx:row_idx + 1]

    lr_prob = float(np.clip(lr_model.predict(x_row)[0], 0.0, 1.0))
    rf_prob = float(rf_model.predict_proba(x_row)[0, 1])

    lr_prob_pct = round(lr_prob * 100.0, 1)
    rf_prob_pct = round(rf_prob * 100.0, 1)

    prob_pct = rf_prob_pct if best_model_name == 'Random Forest' else lr_prob_pct

    if prob_pct >= 60.0:
        risk_level = 'High'
    elif prob_pct >= 30.0:
        risk_level = 'Medium'
    else:
        risk_level = 'Low'

    # Exact standardized OLS linear contributions (coef_j * z_j * 100)
    contributions: List[Dict[str, Any]] = []
    for feat_idx, feat_key in enumerate(FEATURE_NAMES):
        contrib_pts = round(float(lr_model.coef_[feat_idx] * x_row[0, feat_idx]) * 100.0, 1)
        if abs(contrib_pts) < 0.1:
            continue
        contributions.append({
            'factor': FEATURE_LABELS[feat_key],
            'key': feat_key,
            'contribution': contrib_pts,
            'direction': 'Increases Risk' if contrib_pts > 0 else 'Lowers Risk',
        })

    inc_factors = [c for c in contributions if c['direction'] == 'Increases Risk']
    dec_factors = [c for c in contributions if c['direction'] == 'Lowers Risk']

    if risk_level in ('High', 'Medium') and inc_factors:
        inc_factors.sort(key=lambda x: x['contribution'], reverse=True)
        primary_factor = inc_factors[0]['factor']
    elif dec_factors:
        dec_factors.sort(key=lambda x: x['contribution'])
        primary_factor = dec_factors[0]['factor']
    else:
        primary_factor = 'Baseline workforce profile'

    contributions.sort(key=lambda x: abs(x['contribution']), reverse=True)
    top_factors = contributions[:5]

    return {
        'employee_id': int(row.employee_id),
        'code': str(row.code),
        'name': str(row.name),
        'role': str(row.role),
        'hub_id': int(row.hub_id) if pd.notna(row.hub_id) else None,
        'hub': str(row.hub),
        'status': str(row.status),
        'age': int(row.age),
        'tenure_years': round(float(row.tenure_years), 1),
        'salary': float(row.basic_salary),
        'overtime_hours': round(float(row.overtime_hours), 1),
        'attendance_rate': round(float(row.attendance_rate) * 100, 1),
        'linear_regression_pct': lr_prob_pct,
        'random_forest_pct': rf_prob_pct,
        'resignation_probability_pct': prob_pct,
        'selected_model': best_model_name,
        'risk_level': risk_level,
        'top_contributing_factors': top_factors,
        'primary_factor': primary_factor,
        'model_references': MODEL_REFERENCES,
    }


def _build_active_roster(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """Return unpredicted roster entries containing only identity and hub fields."""
    roster = []
    for row in df.itertuples(index=False):
        if row.status != 'Active':
            continue
        roster.append({
            'employee_id': int(row.employee_id),
            'code': str(row.code),
            'name': str(row.name),
            'hub_id': int(row.hub_id) if pd.notna(row.hub_id) else None,
            'hub': str(row.hub),
            'status': str(row.status),
        })
    roster.sort(key=lambda x: (x['name'].lower(), x['hub'].lower()))
    return roster


def train_and_evaluate_attrition_models(predict_employees: bool = False) -> Dict[str, Any]:
    """
    Train Linear Regression and Random Forest on historical workforce records.
    By default (`predict_employees=False`), individual active employees are NOT predicted
    automatically; only the trained model summary and the active employee roster (name & hub)
    are returned so predictions run strictly on-demand when the user clicks Predict.
    """
    df = extract_employee_features()

    if df.empty:
        return _generate_fallback_payload('No employee records found in the database.')

    active_roster = _build_active_roster(df)
    unique_classes = np.unique(df['target'].values)

    if len(df) < 4 or len(unique_classes) < 2:
        payload = _generate_fallback_payload(
            'Both Active and historical Resigned/AWOL/Blacklist records are required to train Linear Regression and Random Forest.'
        )
        payload['active_employees'] = active_roster
        payload['total_active_staff'] = len(active_roster)
        return payload

    (
        lr_full,
        rf_full,
        _scaler,
        X_full_scaled,
        model_evaluations,
        best_model_name,
        global_feature_importance,
        used_holdout,
    ) = _fit_models(df)

    employee_predictions: List[Dict[str, Any]] = []
    if predict_employees:
        for idx, row in enumerate(df.itertuples(index=False)):
            if row.status != 'Active':
                continue
            employee_predictions.append(
                _score_employee_row(idx, row, X_full_scaled, lr_full, rf_full, best_model_name)
            )
        employee_predictions.sort(key=lambda x: x['resignation_probability_pct'], reverse=True)

    total_analyzed = len(employee_predictions)
    high_risk_count = sum(1 for e in employee_predictions if e['risk_level'] == 'High')
    medium_risk_count = sum(1 for e in employee_predictions if e['risk_level'] == 'Medium')
    low_risk_count = sum(1 for e in employee_predictions if e['risk_level'] == 'Low')

    if predict_employees and total_analyzed > 0:
        insights = [
            f'Evaluated {total_analyzed} active employees using {best_model_name} (compared against Linear Regression and Random Forest): '
            f'{high_risk_count} High Risk, {medium_risk_count} Medium Watchlist, {low_risk_count} Low Risk.',
        ]
    else:
        insights = [
            f'{len(active_roster)} active employees loaded. Click Predict next to an employee to run Linear Regression and Random Forest risk prediction for that individual.',
        ]

    if global_feature_importance:
        top_feat = global_feature_importance[0]
        insights.append(
            f'Top trained model driver across {len(df)} historical records: {top_feat["label"]} ({top_feat["importance"]}% weight).'
        )

    return {
        'model_name': best_model_name,
        'models_used': ['Linear Regression', 'Random Forest'],
        'model_type': 'Linear Regression & Random Forest',
        'used_holdout_validation': used_holdout,
        'training_sample_count': int(len(df)),
        'total_active_staff': len(active_roster),
        'total_analyzed': total_analyzed,
        'high_risk_count': high_risk_count,
        'medium_risk_count': medium_risk_count,
        'low_risk_count': low_risk_count,
        'model_evaluations': model_evaluations,
        'global_feature_importance': global_feature_importance,
        'active_employees': active_roster,
        'employee_predictions': employee_predictions,
        'model_references': MODEL_REFERENCES,
        'insights': insights,
    }


def predict_employee_attrition(employee_id: int) -> Dict[str, Any]:
    """
    Predict resignation risk for a SINGLE requested active employee using
    ONLY Linear Regression and Random Forest trained on historical workforce records.
    """
    df = extract_employee_features()

    if df.empty or len(df) < 4 or len(np.unique(df['target'].values)) < 2:
        raise ValueError(
            'Insufficient historical records (need both Active and Resigned/AWOL/Blacklist records) to train Linear Regression and Random Forest.'
        )

    matching_indices = df.index[df['employee_id'] == int(employee_id)].tolist()
    if not matching_indices:
        raise LookupError(f'Employee {employee_id} not found.')

    target_idx = matching_indices[0]
    row = next(
        r for idx, r in enumerate(df.itertuples(index=False)) if idx == target_idx
    )
    if row.status != 'Active':
        raise ValueError('Only Active employees can be predicted.')

    (
        lr_full,
        rf_full,
        _scaler,
        X_full_scaled,
        model_evaluations,
        best_model_name,
        _global_importance,
        _used_holdout,
    ) = _fit_models(df)

    prediction = _score_employee_row(
        target_idx, row, X_full_scaled, lr_full, rf_full, best_model_name
    )
    prediction['model_evaluations'] = model_evaluations
    return prediction


def _generate_fallback_payload(message: str = 'Insufficient employee records to train models yet.') -> Dict[str, Any]:
    return {
        'model_name': 'Random Forest',
        'models_used': ['Linear Regression', 'Random Forest'],
        'model_type': 'Linear Regression & Random Forest',
        'used_holdout_validation': False,
        'training_sample_count': 0,
        'total_active_staff': 0,
        'total_analyzed': 0,
        'high_risk_count': 0,
        'medium_risk_count': 0,
        'low_risk_count': 0,
        'model_evaluations': [],
        'global_feature_importance': [],
        'active_employees': [],
        'employee_predictions': [],
        'model_references': MODEL_REFERENCES,
        'insights': [message],
    }
