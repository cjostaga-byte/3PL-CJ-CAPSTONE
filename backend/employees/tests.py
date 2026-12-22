import gzip
import json
from datetime import date, timedelta
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from employees.models import Hub, Employee, Attendance, ManualAttendance, Payroll, LeaveRequest, HRPermission
from employees.ml.attrition_model import (
    train_and_evaluate_attrition_models,
    predict_employee_attrition,
)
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

        # Historical resigned/AWOL employees (with realistic absence/OT history for ML training)
        for j in range(3):
            former = Employee.objects.create(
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
            for d in range(1, 5):
                Attendance.objects.create(
                    employee=former,
                    date=today - timedelta(days=d),
                    status='Absent' if d <= 3 else 'Present',
                )
            Payroll.objects.create(
                employee=former,
                period_start=today - timedelta(days=15),
                period_end=today - timedelta(days=1),
                basic_salary=Decimal('16000.00'),
                overtime_hours=Decimal('32.00'),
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
        # Default overview/roster must NOT predict employees until Predict is clicked
        overview = train_and_evaluate_attrition_models()
        self.assertEqual(overview['total_active_staff'], 10)
        self.assertEqual(overview['total_analyzed'], 0)
        self.assertEqual(overview['employee_predictions'], [])
        self.assertEqual(len(overview['active_employees']), 10)
        self.assertEqual(overview['models_used'], ['Linear Regression', 'Random Forest'])
        self.assertTrue(len(overview['model_references']) >= 2)

        # Verify ONLY Linear Regression & Random Forest in model_evaluations and bounded [0, 100]
        eval_names = [ev['model_name'] for ev in overview['model_evaluations']]
        self.assertEqual(eval_names, ['Linear Regression', 'Random Forest'])
        for ev in overview['model_evaluations']:
            for metric in ('accuracy', 'precision', 'recall', 'f1_score', 'roc_auc'):
                self.assertGreaterEqual(ev[metric], 0.0)
                self.assertLessEqual(ev[metric], 100.0)

        # Single-employee on-demand prediction (triggered when Predict button is clicked)
        emp0_pred = predict_employee_attrition(self.active_employees[0].id)
        self.assertEqual(emp0_pred['status'], 'Active')
        self.assertEqual(emp0_pred['attendance_rate'], 100.0)
        self.assertIn('linear_regression_pct', emp0_pred)
        self.assertIn('random_forest_pct', emp0_pred)

        # Verify emp1 with absences + heavy OT has higher risk than emp0
        emp1_pred = predict_employee_attrition(self.active_employees[1].id)
        self.assertGreater(emp1_pred['resignation_probability_pct'], emp0_pred['resignation_probability_pct'])
        self.assertTrue(len(overview['insights']) >= 1)

        # Verify single-employee prediction API endpoint
        admin_user = User.objects.create_superuser('predadmin', 'pred@example.com', 'pass12345')
        client = APIClient()
        client.force_authenticate(user=admin_user)
        api_resp = client.post(
            '/api/predictions/attrition/predict/',
            {'employee_id': self.active_employees[0].id},
            format='json',
        )
        self.assertEqual(api_resp.status_code, 200)
        body = api_resp.json()
        self.assertEqual(body['employee_id'], self.active_employees[0].id)
        self.assertIn('linear_regression_pct', body)
        self.assertIn('random_forest_pct', body)
        self.assertIn('model_references', body)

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

    def test_optimized_endpoints_smoke(self):
        admin_user = User.objects.create_superuser('testadmin', 'admin@example.com', 'pass12345')
        client = APIClient()
        client.force_authenticate(user=admin_user)

        for url in (
            '/api/employees/summary/',
            '/api/employees/?lite=true',
            '/api/meta/?lite=1',
            '/api/dashboard-analytics/',
            '/api/attendance/',
            '/api/leave-requests/',
            '/api/edit-requests/',
        ):
            resp = client.get(url)
            self.assertEqual(resp.status_code, 200, f'Failed on {url}: {resp.content}')

        lite_meta = client.get('/api/meta/?lite=1').json()
        self.assertEqual(lite_meta['locations'], {})
        lite_all = client.get('/api/employees/?lite=true').json()
        self.assertEqual(len(lite_all), 13)
        lite_emps = client.get('/api/employees/?lite=true&tab=current').json()
        self.assertEqual(len(lite_emps), 11)
        self.assertNotIn('tin', lite_emps[0])
        self.assertIn('hub_name', lite_emps[0])

    def test_live_locations_only_shows_online_users_and_clears_on_logout(self):
        from .models import LiveLocation

        online_user = User.objects.create_user('rider1', 'rider1@example.com', 'pass12345')
        offline_user = User.objects.create_user('sorter1', 'sorter1@example.com', 'pass12345')

        emp_online = Employee.objects.filter(status='Active').first()
        emp_offline = Employee.objects.filter(status='Active').exclude(id=emp_online.id).first()
        emp_online.user = online_user
        emp_online.position = 'Rider'
        emp_online.save()
        emp_offline.user = offline_user
        emp_offline.position = 'Sorter'
        emp_offline.save()

        loc_online = LiveLocation.objects.create(employee=emp_online, latitude=13.9372, longitude=121.6172)
        loc_offline = LiveLocation.objects.create(employee=emp_offline, latitude=13.9277, longitude=121.4233)
        stale_ts = timezone.now() - timedelta(minutes=12)
        LiveLocation.objects.filter(id=loc_offline.id).update(timestamp=stale_ts)

        admin_user = User.objects.create_superuser('mapadmin', 'mapadmin@example.com', 'pass12345')
        client = APIClient()
        client.force_authenticate(user=admin_user)

        rows = client.get('/api/live-locations/').json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['id'], loc_online.id)
        self.assertEqual(rows[0]['position'], 'Rider')

        # Logging out must immediately clear LiveLocation
        emp_client = APIClient()
        emp_client.force_authenticate(user=online_user)
        self.assertEqual(emp_client.post('/api/logout/').status_code, 200)

        rows_after = client.get('/api/live-locations/').json()
        self.assertEqual(len(rows_after), 0)

    def test_create_employee_duplicate_username_returns_400_not_500(self):
        admin_user = User.objects.create_superuser('addempadmin', 'addemp@example.com', 'pass12345')
        User.objects.create_user('takenuser', 'taken@example.com', 'pass12345')

        client = APIClient()
        client.force_authenticate(user=admin_user)

        resp = client.post(
            '/api/employees/',
            {
                'username': 'takenuser',
                'firstName': 'Juan',
                'lastName': 'Dela Cruz',
                'position': 'Rider',
                'employmentType': 'Full-time',
                'status': 'Active',
                'role': 'Employee',
                'employeeId': 'EMP-DUPTEST-1',
                'password': 'pass12345',
            },
            format='multipart',
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn('username', resp.json())

    def test_hr_administrative_powers_enforced(self):
        hr_user = User.objects.create_user('hrtester', 'hr@example.com', 'pass12345', is_staff=True)
        hr_emp = Employee.objects.create(
            user=hr_user,
            firstname='HR',
            lastname='Tester',
            employee_id='HR-TEST-1',
            position='HR',
            role='HR',
            status='Active',
            employment_type='Full-time',
            hub=self.hub_a,
            can_login=True,
        )
        perms = HRPermission.objects.create(
            hr_employee=hr_emp,
            access_type='Single',
            can_view_employees=False,
            can_edit_employee_info=False,
            can_edit_payslip=False,
            can_delete_employees=False,
            can_reset_password=False,
        )
        perms.managed_hubs.add(self.hub_a)

        target_emp = self.active_employees[0]
        target_user = User.objects.create_user('targetrider', 'target@example.com', 'pass12345')
        target_emp.user = target_user
        target_emp.save()
        payroll = Payroll.objects.create(
            employee=target_emp,
            period_start=date(2026, 11, 1),
            period_end=date(2026, 11, 15),
            basic_salary=Decimal('8000.00'),
            status='draft',
        )

        hr_client = APIClient()
        hr_client.force_authenticate(user=hr_user)

        # All 5 powers OFF -> 403 Forbidden
        self.assertEqual(hr_client.get('/api/employees/').status_code, 403)
        self.assertEqual(hr_client.get(f'/api/employees/{target_emp.id}/').status_code, 403)
        self.assertEqual(hr_client.patch(f'/api/employees/{target_emp.id}/', {'position': 'Courier'}, format='json').status_code, 403)
        self.assertEqual(hr_client.patch(f'/api/payroll/{payroll.id}/', {'basic_salary': 9000}, format='json').status_code, 403)
        self.assertEqual(hr_client.delete(f'/api/employees/{target_emp.id}/').status_code, 403)
        self.assertEqual(hr_client.post(f'/api/reset-password/{target_emp.id}/', {'manual_password': 'NewPassword123'}).status_code, 403)
        # HR cannot modify their own HRPermission
        self.assertEqual(hr_client.patch(f'/api/hr-permissions/{perms.id}/', {'can_view_employees': True}, format='json').status_code, 403)

        # Turn all 5 powers ON -> allowed
        perms.can_view_employees = True
        perms.can_edit_employee_info = True
        perms.can_edit_payslip = True
        perms.can_delete_employees = True
        perms.can_reset_password = True
        perms.save()

        self.assertEqual(hr_client.get('/api/employees/').status_code, 200)
        self.assertEqual(hr_client.get(f'/api/employees/{target_emp.id}/').status_code, 200)
        self.assertEqual(hr_client.patch(f'/api/employees/{target_emp.id}/', {'position': 'Courier'}, format='json').status_code, 200)
        self.assertEqual(hr_client.patch(f'/api/payroll/{payroll.id}/', {'basic_salary': 9000}, format='json').status_code, 200)
        self.assertEqual(hr_client.post(f'/api/reset-password/{target_emp.id}/', {'manual_password': 'NewPassword123'}).status_code, 200)
        self.assertEqual(hr_client.delete(f'/api/employees/{target_emp.id}/').status_code, 204)

    def test_gzip_compression_and_locations_gz(self):
        from employees.views import _load_philippine_locations

        locations = _load_philippine_locations()
        self.assertIsInstance(locations, dict)
        self.assertGreater(len(locations), 0)

        admin_user = User.objects.create_superuser('gzipadmin', 'gzip@example.com', 'pass12345')
        client = APIClient()
        client.force_authenticate(user=admin_user)

        resp = client.get('/api/employees/', HTTP_ACCEPT_ENCODING='gzip')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get('Content-Encoding'), 'gzip')
        payload = json.loads(gzip.decompress(resp.content).decode('utf-8'))
        self.assertIsInstance(payload, list)
        self.assertGreater(len(payload), 0)

    def test_saved_image_compression_gzip_and_etag(self):
        import io
        from PIL import Image
        from employees.models import SavedImage
        from employees.image_utils import is_gzipped

        # Create a large photo-like noisy PNG image in memory (1800x1200)
        buf = io.BytesIO()
        img = Image.effect_noise((1800, 1200), 50).convert('RGB')
        img.save(buf, format='PNG')
        raw_png = buf.getvalue()

        saved_img = SavedImage(
            employee=self.active_employees[0],
            image_type='profile',
            original_filename='big_photo.png',
            content_type='image/png',
            image_data=raw_png,
        )
        saved_img.save()

        # Pillow should shrink it substantially and convert to JPEG
        self.assertLess(len(saved_img.image_data), len(raw_png))
        self.assertEqual(saved_img.content_type, 'image/jpeg')

        # Highly compressible SVG should be stored gzipped and served with Content-Encoding: gzip
        svg_bytes = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">' + (b'<!-- padding -->' * 40) + b'</svg>')
        saved_svg = SavedImage(
            employee=self.active_employees[0],
            image_type='profile',
            original_filename='badge.svg',
            content_type='image/svg+xml',
            image_data=svg_bytes,
        )
        saved_svg.save()
        self.assertTrue(is_gzipped(saved_svg.image_data))
        self.assertLess(len(saved_svg.image_data), len(svg_bytes))

        client = APIClient()
        resp_gz = client.get(f'/api/saved-images/{saved_svg.id}/', HTTP_ACCEPT_ENCODING='gzip')
        self.assertEqual(resp_gz.status_code, 200)
        self.assertEqual(resp_gz.headers.get('Content-Encoding'), 'gzip')
        self.assertEqual(gzip.decompress(resp_gz.content), svg_bytes)

        # Conditional ETag -> 304 Not Modified
        etag = resp_gz.headers.get('ETag')
        self.assertTrue(etag)
        resp_304 = client.get(f'/api/saved-images/{saved_svg.id}/', HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(resp_304.status_code, 304)

    def test_attendance_aggregate_and_online_employees_optimized(self):
        admin_user = User.objects.create_superuser('aggadmin', 'agg@example.com', 'pass12345')
        client = APIClient()
        client.force_authenticate(user=admin_user)

        resp = client.get(f'/api/attendance/aggregate/?employee_id={self.active_employees[0].id}')
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        for key in ('overall', 'weekly', 'fortnight', 'monthly'):
            self.assertIn(key, body)
            self.assertIn('present', body[key])

        online_resp = client.get('/api/employees/online/')
        self.assertEqual(online_resp.status_code, 200)
        self.assertIn('count', online_resp.json())
        self.assertIn('employees', online_resp.json())


class RBACSecurityAndPaginationTests(TestCase):
    def setUp(self):
        self.hub = Hub.objects.create(
            name='RBAC Test Hub',
            location='Lucena',
            city='Lucena',
            address='Test Addr',
            latitude=13.93,
            longitude=121.61,
        )
        self.admin_user = User.objects.create_superuser('secadmin', 'secadmin@example.com', 'AdminPass123!')
        self.admin_emp = Employee.objects.create(
            user=self.admin_user,
            firstname='Sec',
            lastname='Admin',
            employee_id='SEC-ADMIN-1',
            position='Admin',
            role='Admin',
            status='Active',
            employment_type='Full-time',
            hub=self.hub,
            can_login=True,
        )
        self.reg_user = User.objects.create_user('regemp', 'regemp@example.com', 'EmpPass123!')
        self.reg_emp = Employee.objects.create(
            user=self.reg_user,
            firstname='Regular',
            lastname='Employee',
            employee_id='SEC-EMP-1',
            position='Rider',
            role='Employee',
            status='Active',
            employment_type='Full-time',
            hub=self.hub,
            can_login=True,
        )
        self.other_user = User.objects.create_user('otheremp', 'otheremp@example.com', 'EmpPass123!')
        self.other_emp = Employee.objects.create(
            user=self.other_user,
            firstname='Other',
            lastname='Employee',
            employee_id='SEC-EMP-2',
            position='Sorter',
            role='Employee',
            status='AWOL',
            employment_type='Full-time',
            hub=self.hub,
            can_login=True,
        )

    def test_groups_synced_from_employee_role(self):
        self.assertTrue(self.admin_user.groups.filter(name='Super Admin').exists())
        self.assertTrue(self.reg_user.groups.filter(name='Employee').exists())

        # Changing group membership updates Employee.role
        from django.contrib.auth.models import Group
        hr_group, _ = Group.objects.get_or_create(name='HR')
        self.reg_user.groups.set([hr_group])
        self.reg_emp.refresh_from_db()
        self.assertEqual(self.reg_emp.role, 'HR')

    def test_regular_employee_blocked_from_admin_endpoints(self):
        emp_client = APIClient()
        emp_client.force_authenticate(user=self.reg_user)

        for path in (
            '/api/security-alerts/',
            '/api/activity-logs/',
            '/api/dashboard-analytics/',
            '/api/top-employees-by-hub/',
            '/api/stats/',
            '/api/awol/',
            '/api/predictions/overview/',
        ):
            resp = emp_client.get(path)
            self.assertEqual(resp.status_code, 403, f'Expected 403 for {path}, got {resp.status_code}')

        # Full employee list is denied (403); lite list is scoped strictly to self
        self.assertEqual(emp_client.get('/api/employees/').status_code, 403)
        self.assertEqual(emp_client.get(f'/api/employees/{self.other_emp.id}/').status_code, 403)
        self.assertEqual(emp_client.get(f'/api/employees/{self.reg_emp.id}/').status_code, 200)

        lite_resp = emp_client.get('/api/employees/?lite=true')
        self.assertEqual(lite_resp.status_code, 200)
        emp_list = lite_resp.json()
        rows = emp_list['results'] if isinstance(emp_list, dict) and 'results' in emp_list else emp_list
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['id'], self.reg_emp.id)

        # Cannot approve edit requests or toggle accounts
        self.assertEqual(emp_client.post('/api/toggle-account/1/', {'user_id': self.other_emp.id}).status_code, 403)

    def test_security_alert_strips_ip_addresses(self):
        from employees.models import SecurityAlert
        SecurityAlert.objects.create(
            employee=self.reg_emp,
            alert_type='failed_login',
            severity='high',
            message='Multiple failed login attempts',
            details={'ip_address': '203.0.113.10', 'username': 'regemp', 'failed_attempts': 5},
        )
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        resp = admin_client.get('/api/security-alerts/')
        self.assertEqual(resp.status_code, 200)
        results = resp.json()['results']
        self.assertEqual(len(results), 1)
        self.assertNotIn('ip_address', results[0]['details'])
        self.assertEqual(results[0]['details']['username'], 'regemp')
        self.assertEqual(results[0]['details']['failed_attempts'], 5)

    def test_awol_endpoint_and_default_pagination_of_10(self):
        from employees.models import SecurityAlert
        for i in range(15):
            SecurityAlert.objects.create(
                employee=self.reg_emp,
                alert_type='login_attempt',
                severity='low',
                message=f'Alert {i}',
                details={'attempt': i},
            )
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)

        alerts_resp = admin_client.get('/api/security-alerts/')
        self.assertEqual(alerts_resp.status_code, 200)
        self.assertEqual(alerts_resp.json()['count'], 15)
        self.assertEqual(len(alerts_resp.json()['results']), 10)

        awol_resp = admin_client.get('/api/awol/')
        self.assertEqual(awol_resp.status_code, 200)
        self.assertEqual(awol_resp.json()['count'], 1)
        self.assertEqual(awol_resp.json()['results'][0]['id'], self.other_emp.id)

    def test_unauthenticated_blocked_by_default(self):
        anon = APIClient()
        self.assertEqual(anon.get('/api/employees/').status_code, 401)
        self.assertEqual(anon.get('/api/stats/').status_code, 401)
        self.assertEqual(anon.get('/api/security-alerts/').status_code, 401)

    def test_edit_request_blocks_role_escalation(self):
        from employees.models import EditRequest
        er = EditRequest.objects.create(
            employee=self.reg_emp,
            requested_data={'role': 'Admin', 'is_active': True, 'phone_number': '09171234567'},
        )
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        resp = admin_client.patch(f'/api/edit-requests/{er.id}/approve/')
        self.assertEqual(resp.status_code, 200)
        self.reg_emp.refresh_from_db()
        self.assertEqual(self.reg_emp.role, 'Employee')
        self.assertEqual(self.reg_emp.phone_number, '09171234567')

    def test_activity_log_replaces_ip_with_location(self):
        from employees.models import ActivityLog
        ActivityLog.objects.create(
            user=self.admin_user,
            employee=self.admin_emp,
            role='Admin',
            action='login',
            details='secadmin logged in successfully from 127.0.0.1',
            ip_address='127.0.0.1',
        )
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin_user)
        resp = admin_client.get('/api/activity-logs/')
        self.assertEqual(resp.status_code, 200)
        row = resp.json()['results'][0]
        self.assertNotIn('ip_address', row)
        self.assertEqual(row['location'], 'Lucena')
        self.assertNotIn('127.0.0.1', row['details'])
        self.assertIn('Lucena', row['details'])
        self.assertEqual(row['username'], 'secadmin')
