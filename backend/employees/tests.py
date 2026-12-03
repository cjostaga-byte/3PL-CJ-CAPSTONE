from datetime import date, timedelta
from decimal import Decimal
from django.test import TestCase
from django.utils import timezone

from employees.models import Hub, Employee, Attendance, ManualAttendance, Payroll, LeaveRequest
from employees.ml.attrition_model import train_and_evaluate_attrition_models
from employees.ml.leave_demand_model import forecast_future_leave_demand
from employees.ml.workforce_risk_model import evaluate_workforce_staffing_risk


class PredictiveModelsTests(TestCase):
    def setUp(self):
        today = timezone.now().date()
        self.hub_a = Hub.objects.create(
            name='Lucena Delivery Hub',
            location='Lucena',
            city='Lucena City',
            address='Quezon Ave',
            latitude=13.9372,
            longitude=121.6172,
        )
        self.hub_b = Hub.objects.create(
            name='Candelaria Hub',
            location='Candelaria',
            city='Candelaria',
            address='Maharlika Hwy',
            latitude=13.9311,
            longitude=121.4233,
        )

        # Active employees
        self.active_employees = []
        for i in range(10):
            hub = self.hub_a if i < 6 else self.hub_b
            pos = 'Rider' if i % 2 == 0 else 'Sorter'
            emp = Employee.objects.create(
                firstname=f'Active{i}',
                lastname='Worker',
                employee_id=f'EMP-A{i:03d}',
                position=pos,
                status='Active',
                hub=hub,
                hired_date=today - timedelta(days=400 if i < 7 else 60),
                date_of_birth=date(1995, 5, 10),
                employment_type='Full-time',
            )
            self.active_employees.append(emp)

        # Historical resigned/AWOL employees (should train model, NOT appear in Active risk list)
        for j in range(3):
            Employee.objects.create(
                firstname=f'Former{j}',
                lastname='Staff',
                employee_id=f'EMP-R{j:03d}',
                position='Rider',
                status='Resign' if j < 2 else 'AWOL',
                hub=self.hub_a,
                hired_date=today - timedelta(days=200),
                date_of_birth=date(1998, 3, 15),
                employment_type='Full-time',
            )

        # Attendance + ManualAttendance (including 'Late' status)
        emp0 = self.active_employees[0]
        for d in range(1, 5):
            Attendance.objects.create(
                employee=emp0,
                date=today - timedelta(days=d),
                status='Late' if d == 1 else 'Present',
            )
        ManualAttendance.objects.create(
            employee=emp0,
            date=today - timedelta(days=5),
            status='Present',
        )

        # Emp 1 has multiple absences + heavy OT
        emp1 = self.active_employees[1]
        for d in range(1, 5):
            Attendance.objects.create(
                employee=emp1,
                date=today - timedelta(days=d),
                status='Absent' if d <= 3 else 'Present',
            )
        Payroll.objects.create(
            employee=emp1,
            period_start=today - timedelta(days=15),
            period_end=today - timedelta(days=1),
            basic_salary=Decimal('16000.00'),
            overtime_hours=Decimal('32.00'),
        )

        # Leave requests (historical + upcoming)
        LeaveRequest.objects.create(
            employee=emp0,
            leave_type='Vacation',
            start_date=today - timedelta(days=10),
            end_date=today - timedelta(days=9),
            status='approved',
        )
        LeaveRequest.objects.create(
            employee=self.active_employees[2],
            leave_type='Sick',
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=3),
            status='approved',
        )

    def test_attrition_only_evaluates_active_and_handles_late_and_metrics(self):
        res = train_and_evaluate_attrition_models()

        # Only the 10 Active employees should be in employee_predictions
        self.assertEqual(res['total_analyzed'], 10)
        self.assertEqual(len(res['employee_predictions']), 10)
        self.assertTrue(all(e['status'] == 'Active' for e in res['employee_predictions']))
        self.assertEqual(
            res['high_risk_count'] + res['medium_risk_count'] + res['low_risk_count'],
            res['total_analyzed'],
        )

        # Verify metric percentages are bounded [0, 100]
        for ev in res['model_evaluations']:
            for metric in ('accuracy', 'precision', 'recall', 'f1_score', 'roc_auc'):
                self.assertGreaterEqual(ev[metric], 0.0)
                self.assertLessEqual(ev[metric], 100.0)

        # Verify Late + ManualAttendance counts as attended (100% across 5 days)
        emp0_pred = next(e for e in res['employee_predictions'] if e['code'] == 'EMP-A000')
        self.assertEqual(emp0_pred['attendance_rate'], 100.0)

        # Verify emp1 with absences + heavy OT has higher risk than emp0
        emp1_pred = next(e for e in res['employee_predictions'] if e['code'] == 'EMP-A001')
        self.assertGreater(emp1_pred['resignation_probability_pct'], emp0_pred['resignation_probability_pct'])
        self.assertTrue(len(res['insights']) >= 1)

    def test_leave_demand_exact_horizon_and_balanced_sums(self):
        for days in (7, 14, 30):
            res = forecast_future_leave_demand(days_ahead=days)
            self.assertEqual(len(res['daily_forecasts']), days)
            self.assertEqual(res['active_workforce'], 10)
            self.assertEqual(res['scheduled_leave_requests'], 1)
            self.assertGreaterEqual(res['predicted_leave_requests'], 1)
            # Hub and role sums must match total_predicted exactly
            hub_sum = sum(h['predicted_leaves'] for h in res['hub_leave_demand'])
            role_sum = sum(r['predicted_leaves'] for r in res['role_leave_demand'])
            self.assertEqual(hub_sum, res['predicted_leave_requests'])
            self.assertEqual(role_sum, res['predicted_leave_requests'])
            self.assertTrue(len(res['insights']) >= 1)

    def test_workforce_staffing_arithmetic_and_sign_convention(self):
        attr = train_and_evaluate_attrition_models()
        leave = forecast_future_leave_demand(days_ahead=14)
        risk = evaluate_workforce_staffing_risk(horizon_days=14, attrition_data=attr, leave_data=leave)

        self.assertEqual(risk['total_active_workers'], 10)
        # Exact total arithmetic: Active - Leaves - Attrition == Available
        self.assertEqual(
            risk['total_active_workers'] - risk['total_predicted_leave'] - risk['total_predicted_attrition'],
            risk['total_estimated_available'],
        )
        # Exact gap sign convention: Available - Required == Net Gap
        self.assertEqual(
            risk['total_estimated_available'] - risk['total_required_workers'],
            risk['total_staffing_gap'],
        )

        # Per-hub exact arithmetic & sign convention
        for h in risk['hub_records']:
            self.assertEqual(
                max(0, h['current_active'] - h['predicted_leave'] - h['predicted_attrition']),
                h['estimated_available'],
            )
            self.assertEqual(
                h['estimated_available'] - h['required_workers'],
                h['staffing_gap'],
            )
        self.assertTrue(len(risk['insights']) >= 2)
