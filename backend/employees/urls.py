from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views
from .views import ServeSavedImageView, PaymentAccountViewSet

router = DefaultRouter()
router.register(r'employees', views.EmployeeViewSet)
router.register(r'hubs', views.HubViewSet)
router.register(r'attendance', views.AttendanceViewSet, basename='attendance')
router.register(r'manual-attendance', views.ManualAttendanceViewSet, basename='manual-attendance')
router.register(r'edit-requests', views.EditRequestViewSet)
router.register(r'leave-requests', views.LeaveRequestViewSet)
router.register(r'employee-documents', views.EmployeeDocumentViewSet)
router.register(r'live-locations', views.LiveLocationViewSet)
router.register(r'payroll', views.PayrollViewSet)
router.register(r'activity-logs', views.ActivityLogViewSet, basename='activity-logs')
router.register(r'security-alerts', views.SecurityAlertViewSet, basename='security-alerts')
router.register(r'hr-permissions', views.HRPermissionViewSet, basename='hr-permissions')
router.register(r'payment-accounts', PaymentAccountViewSet, basename='payment-accounts')

urlpatterns = [
    path('meta/', views.MetaView.as_view(), name='meta'),
    path('meta/<str:key>/', views.MetaView.as_view(), name='meta_item'),
    path('login/', views.LoginView.as_view(), name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('current-user/', views.CurrentUserView.as_view(), name='current_user'),
    path('stats/', views.EmployeeStatsView.as_view(), name='stats'),
    path('awol/', views.AwolEmployeesView.as_view(), name='awol_employees'),
    path('dashboard-analytics/', views.DashboardAnalyticsView.as_view(), name='dashboard_analytics'),
    path('top-employees-by-hub/', views.TopEmployeesByHubView.as_view(), name='top_employees_by_hub'),
    path('employees/online/', views.online_employees, name='employees_online'),
    path('employees/heartbeat/', views.heartbeat, name='employees_heartbeat'),
    path('', include(router.urls)),
    path('toggle-account/<int:user_id>/', views.toggle_account_status, name='toggle_account_status'),
    path('lock-unlock-account/<int:employee_id>/', views.lock_unlock_account, name='lock_unlock_account'),
    path('reset-password/<int:employee_id>/', views.reset_password, name='reset_password'),
    path('change-password/', views.change_password, name='change_password'),
    path('payroll/download/<int:hub_id>/', views.download_hub_payroll_csv, name='download_hub_payroll_csv'),
    path('payroll/compute/', views.PayrollSummaryView.as_view(), name='payroll_compute'),
    # Permanent image serving from DB
    path('saved-images/<int:pk>/', ServeSavedImageView.as_view(), name='serve-saved-image'),
    path('saved-images/<int:pk>/<str:filename>', ServeSavedImageView.as_view(), name='serve-saved-image-with-filename'),
    # Advanced Predictive Analytics Endpoints
    path('predictions/attrition/', views.AttritionPredictionView.as_view(), name='prediction_attrition'),
    path('predictions/attrition/predict/', views.SingleEmployeeAttritionPredictView.as_view(), name='prediction_attrition_single'),
    path('predictions/leave-demand/', views.LeaveDemandPredictionView.as_view(), name='prediction_leave_demand'),
    path('predictions/workforce-risk/', views.WorkforceStaffingRiskView.as_view(), name='prediction_workforce_risk'),
    path('predictions/overview/', views.PredictionsOverviewView.as_view(), name='predictions_overview'),
]
