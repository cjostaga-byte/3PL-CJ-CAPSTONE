from rest_framework import viewsets, status, serializers as drf_serializers
from .media_urls import absolute_media_url
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework_simplejwt.tokens import RefreshToken
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.utils import timezone
from django.conf import settings
from django.db import models
from django.db.models import Count, Prefetch, Q
from django.http import HttpResponse, Http404
import os
import json
import gzip
from .models import Hub, Employee, EditRequest, LeaveRequest, Attendance, ManualAttendance, LiveLocation, Payroll, EmployeeDocument, ActivityLog, SecurityAlert, HRPermission, SavedImage, PaymentAccount
from .permissions import (
    ALLOWED_EDIT_REQUEST_FIELDS,
    IsAdminOrHR,
    IsAdminRole,
    get_employee_for_user,
    is_admin_or_hr,
    is_admin_user,
    is_hr_user,
    is_regular_employee,
    resolve_activity_location,
)


# ── Custom Pagination Classes (max 10 records per page by default) ────────────

class StandardResultsSetPagination(PageNumberPagination):
    """10 items per page — consistent default across mid-size datasets."""
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


class LargeResultsSetPagination(PageNumberPagination):
    """10 items per page — paginated Activity Logs and Security Alerts."""
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


class FlexibleEmployeePagination(PageNumberPagination):
    """
    Flexible pagination for EmployeeViewSet:
    - If `page` or `page_size` query param is provided: returns paginated { count, total_pages, results } (default 10/page).
    - If `page` is NOT provided (legacy unpaginated callers): returns unpaginated list for backward compatibility.
    - If `paginate=false` or `page_size=all`: explicitly disables pagination for exports.
    """
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100

    def paginate_queryset(self, queryset, request, view=None):
        if request.query_params.get('paginate') == 'false' or request.query_params.get('page_size') == 'all':
            return None
        if 'page' in request.query_params or 'page_size' in request.query_params:
            return super().paginate_queryset(queryset, request, view=view)
        return None

    def get_paginated_response(self, data):
        total_pages = self.page.paginator.num_pages if hasattr(self, 'page') and self.page else 1
        try:
            next_link = self.get_next_link()
            prev_link = self.get_previous_link()
        except Exception:
            next_link = None
            prev_link = None
        return Response({
            'count': self.page.paginator.count,
            'total_pages': total_pages,
            'current_page': self.page.number if hasattr(self, 'page') and self.page else 1,
            'next': next_link,
            'previous': prev_link,
            'results': data
        })



def apply_hr_hub_filter(queryset, user, hub_field='hub'):
    """Filter queryset by managed hubs if user is HR."""
    if not user.is_authenticated:
        return queryset
    emp = getattr(user, 'employee', None)
    if emp and emp.role == 'HR':
        try:
            hr_perms = emp.hr_permissions
            managed_hubs = hr_perms.managed_hubs.all()
            if hr_perms.access_type == 'Single' and not managed_hubs.exists() and emp.hub:
                return queryset.filter(**{f"{hub_field}": emp.hub})
            elif managed_hubs.exists():
                return queryset.filter(**{f"{hub_field}__in": managed_hubs})
            else:
                return queryset.none()
        except Exception:
            return queryset.none()
    return queryset


def get_managed_hub_ids(user):
    """Return hub IDs an HR user manages, [] if HR has none, None for non-HR."""
    emp = getattr(user, 'employee', None)
    if not emp or emp.role != 'HR':
        return None
    try:
        hr_perms = emp.hr_permissions
        hub_ids = list(hr_perms.managed_hubs.values_list('id', flat=True))
        if not hub_ids and emp.hub_id:
            hub_ids = [emp.hub_id]
        return hub_ids
    except Exception:
        return [emp.hub_id] if emp.hub_id else []


def _require_hr_permission(request, perm_field, detail=None):
    """Enforce HRPermission flags for HR users; Admins bypass; regular Employees are always denied."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        raise PermissionDenied('Authentication required.')
    if user.is_superuser:
        return
    emp = get_employee_for_user(user)
    if not emp:
        if user.is_staff:
            return
        raise PermissionDenied('Employee profile not found.')
    role = (emp.role or '').strip().lower()
    if role == 'admin':
        return
    if role == 'hr':
        try:
            perms = emp.hr_permissions
        except HRPermission.DoesNotExist:
            raise PermissionDenied(detail or 'HR permissions are not configured.')
        if not getattr(perms, perm_field, False):
            raise PermissionDenied(detail or 'You do not have permission to perform this action.')
        return
    # Any non-Admin, non-HR role (e.g., regular Employee) is denied.
    raise PermissionDenied(detail or 'You do not have permission to perform this action.')

from .serializers import (
    HubSerializer, EmployeeSerializer, EmployeeListSerializer, EmployeeLiteSerializer, EmployeeCreateSerializer, EmployeeDocumentSerializer,
    EditRequestSerializer, LeaveRequestSerializer, LoginSerializer, AttendanceSerializer, ManualAttendanceSerializer, 
    LiveLocationSerializer, PayrollSerializer, ActivityLogSerializer, SecurityAlertSerializer, HRPermissionSerializer, PaymentAccountSerializer
)

from datetime import timedelta
import csv
import io
from datetime import date as date_cls, datetime
try:
    import openpyxl
except Exception:
    openpyxl = None

try:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
except Exception:
    # reportlab optional
    letter = None
    canvas = None

def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def _request_actor_role(request):
    try:
        return Employee.objects.get(user=request.user).role
    except Employee.DoesNotExist:
        if request.user.is_superuser:
            return 'Admin'
        if request.user.is_staff:
            return 'HR'
        return 'Employee'


class HubViewSet(viewsets.ModelViewSet):
    """ViewSet for viewing and editing hubs - J&T Quezon only"""
    queryset = Hub.objects.all().order_by('name')
    serializer_class = HubSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_permissions(self):
        if self.action in ('create', 'update', 'partial_update', 'destroy'):
            return [IsAdminRole()]
        return [IsAuthenticated()]

    def get_queryset(self):
        qs = Hub.objects.annotate(_employee_count=Count('employees')).order_by('name')
        return apply_hr_hub_filter(qs, self.request.user, hub_field='id')

    def list(self, request, *args, **kwargs):
        from django.core.cache import cache
        managed_hub_ids = get_managed_hub_ids(request.user)
        scope_key = 'all' if managed_hub_ids is None else ','.join(str(i) for i in sorted(managed_hub_ids))
        cache_key = f'hubs_list_{scope_key}'
        if request.query_params.get('refresh', '').lower() != 'true':
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached)
        queryset = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(queryset, many=True)
        cache.set(cache_key, serializer.data, timeout=300)
        return Response(serializer.data)

    def _invalidate_hub_cache(self):
        from django.core.cache import cache
        cache.delete('hubs_list_all')

    def perform_create(self, serializer):
        serializer.save()
        self._invalidate_hub_cache()

    def perform_update(self, serializer):
        serializer.save()
        self._invalidate_hub_cache()

    def perform_destroy(self, instance):
        instance.delete()
        self._invalidate_hub_cache()


class AwolEmployeesView(APIView):
    """
    Dedicated paginated endpoint returning only AWOL employee records (10 per page).
    GET /api/awol/?page=1&page_size=10&hub_id=&search=
    """
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        qs = (
            Employee.objects.filter(status='AWOL')
            .select_related('hub')
            .order_by('-updated_at', '-id')
        )
        qs = apply_hr_hub_filter(qs, request.user, hub_field='hub')
        hub_id = request.query_params.get('hub_id')
        if hub_id:
            try:
                qs = qs.filter(hub_id=int(hub_id))
            except (ValueError, TypeError):
                pass
        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(firstname__icontains=search)
                | Q(lastname__icontains=search)
                | Q(employee_id__icontains=search)
                | Q(jtp_code__icontains=search)
            )
        paginator = StandardResultsSetPagination()
        page = paginator.paginate_queryset(qs, request)
        serializer = EmployeeLiteSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

# Module-level cache for philippine_locations.json — loaded once per process, never reloaded.
# This avoids reading + JSON-parsing a large file on every MetaView request.
_PHILIPPINE_LOCATIONS_CACHE = None

def _load_philippine_locations():
    """Load philippine_locations (preferring gzipped .json.gz) once and cache it in memory."""
    global _PHILIPPINE_LOCATIONS_CACHE
    if _PHILIPPINE_LOCATIONS_CACHE is not None:
        return _PHILIPPINE_LOCATIONS_CACHE
    try:
        gz_path = os.path.join(settings.BASE_DIR, 'philippine_locations.json.gz')
        locations_path = os.path.join(settings.BASE_DIR, 'philippine_locations.json')
        if os.path.exists(gz_path):
            with gzip.open(gz_path, 'rt', encoding='utf-8') as f:
                _PHILIPPINE_LOCATIONS_CACHE = json.load(f)
        elif os.path.exists(locations_path):
            with open(locations_path, 'r', encoding='utf-8') as f:
                _PHILIPPINE_LOCATIONS_CACHE = json.load(f)
        else:
            _PHILIPPINE_LOCATIONS_CACHE = {}
    except Exception:
        _PHILIPPINE_LOCATIONS_CACHE = {}
    return _PHILIPPINE_LOCATIONS_CACHE


class MetaView(APIView):
    """Meta endpoint for frontend form option data."""
    permission_classes = [IsAuthenticated]

    def get(self, request, key=None):
        lite_mode = request.query_params.get('lite', '').lower() in ('1', 'true', 'yes')
        meta_data = {
            'roles': [choice[0] for choice in Employee.ROLE_CHOICES],
            'statuses': [choice[0] for choice in Employee.STATUS_CHOICES],
            'employmentTypes': [choice[0] for choice in Employee.EMPLOYMENT_TYPE_CHOICES],
            'positions': list(Employee.objects.order_by('position').values_list('position', flat=True).distinct()),
            'hubs': HubSerializer(
                apply_hr_hub_filter(
                    Hub.objects.annotate(_employee_count=Count('employees')).order_by('name'),
                    request.user,
                    hub_field='id',
                ),
                many=True,
                context={'request': request}
            ).data,
            'locations': {} if lite_mode else _load_philippine_locations(),
        }

        if key:
            if key not in meta_data:
                return Response({'detail': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
            if key == 'positions' and not meta_data['positions']:
                meta_data['positions'] = ['Rider', 'Courier', 'HR', 'Admin']
            resp = Response(meta_data[key])
            resp['Cache-Control'] = 'private, max-age=3600'
            return resp

        if not meta_data['positions']:
            meta_data['positions'] = ['Rider', 'Courier', 'HR', 'Admin']
        resp = Response(meta_data)
        resp['Cache-Control'] = 'private, max-age=3600'
        return resp

class EmployeeViewSet(viewsets.ModelViewSet):
    """ViewSet for viewing and editing employees"""
    queryset = Employee.objects.all()
    permission_classes = [IsAuthenticated]  # Require login for updates
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    pagination_class = FlexibleEmployeePagination
    
    def get_serializer_class(self):
        if self.action == 'create':
            return EmployeeCreateSerializer
        if self.action == 'list':
            if self.request.query_params.get('lite', '').lower() in ('1', 'true', 'yes'):
                return EmployeeLiteSerializer
            return EmployeeListSerializer
        return EmployeeSerializer

    def list(self, request, *args, **kwargs):
        is_lite = request.query_params.get('lite', '').lower() in ('1', 'true', 'yes')
        is_access_ctrl = request.query_params.get('for_access_control', '').lower() in ('1', 'true', 'yes')
        if not is_lite:
            if is_access_ctrl:
                # Access control needs employee list if HR has either view or reset password permission
                user = request.user
                emp = getattr(user, 'employee', None)
                if not user.is_superuser and emp and (emp.role or '').strip().lower() == 'hr':
                    try:
                        perms = emp.hr_permissions
                        if not (perms.can_view_employees or perms.can_reset_password):
                            raise PermissionDenied('You do not have permission to view employee records.')
                    except HRPermission.DoesNotExist:
                        raise PermissionDenied('HR permissions are not configured.')
            else:
                _require_hr_permission(request, 'can_view_employees', 'You do not have permission to view employee records.')
        return super().list(request, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        requester_emp = getattr(request.user, 'employee', None)
        if not (requester_emp and str(kwargs.get('pk')) == str(requester_emp.id)):
            _require_hr_permission(request, 'can_view_employees', 'You do not have permission to view employee records.')
        return super().retrieve(request, *args, **kwargs)
    
    @staticmethod
    def _snapshot_important_fields(emp: Employee) -> dict:
        return {
            'status': emp.status,
            'role': emp.role,
            'can_login': emp.can_login,
            'can_edit_info': emp.can_edit_info,
            'is_active': emp.is_active,
            'position': emp.position,
            'employment_type': emp.employment_type,
            'email_address': emp.email_address,
            'hub': emp.hub_id,
        }

    def update(self, request, *args, **kwargs):
        """Handle full update with activity logging.

        Uses EmployeeCreateSerializer for input normalization (handles multipart
        QueryDicts and camelCase -> snake_case mappings) then returns the
        canonical EmployeeSerializer representation.
        """
        _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to modify employee info.')
        employee = self.get_object()
        old_data = self._snapshot_important_fields(employee)

        # Use create serializer for input normalization (to_internal_value)
        input_serializer = EmployeeCreateSerializer(instance=employee, data=request.data, partial=False, context={'request': request})
        input_serializer.is_valid(raise_exception=True)
        input_serializer.save()

        # Re-serialize with the full EmployeeSerializer for consistent response
        output_serializer = EmployeeSerializer(employee, context={'request': request})
        response_data = output_serializer.data

        # Log the update
        changes = self._get_field_changes(old_data, response_data)
        if changes:
            ActivityLog.objects.create(
                user=request.user,
                employee=employee,
                role=getattr(request.user, 'employee', None).role if hasattr(request.user, 'employee') else 'Admin',
                action='update_employee',
                details=f'Updated {employee.full_name}: {changes}',
                ip_address=self.get_client_ip(request)
            )

        return Response(response_data)
    
    def partial_update(self, request, *args, **kwargs):
        """Handle partial update with activity logging.

        Uses EmployeeCreateSerializer for input normalization (handles multipart
        QueryDicts and camelCase -> snake_case mappings) then returns the
        canonical EmployeeSerializer representation.
        """
        _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to modify employee info.')
        employee = self.get_object()
        old_data = self._snapshot_important_fields(employee)

        input_serializer = EmployeeCreateSerializer(instance=employee, data=request.data, partial=True, context={'request': request})
        input_serializer.is_valid(raise_exception=True)
        input_serializer.save()

        output_serializer = EmployeeSerializer(employee, context={'request': request})
        response_data = output_serializer.data

        # Log the update
        changes = self._get_field_changes(old_data, response_data)
        if changes:
            ActivityLog.objects.create(
                user=request.user,
                employee=employee,
                role=getattr(request.user, 'employee', None).role if hasattr(request.user, 'employee') else 'Admin',
                action='update_employee',
                details=f'Updated {employee.full_name}: {changes}',
                ip_address=self.get_client_ip(request)
            )

        return Response(response_data)
    
    def _get_field_changes(self, old_data: dict, new_data: dict) -> str:
        """Compare old and new data and return formatted changes"""
        changes = []
        important_fields = ['status', 'role', 'can_login', 'can_edit_info', 'is_active', 
                           'position', 'employment_type', 'email_address', 'hub']
        
        for field in important_fields:
            if field in old_data and field in new_data:
                if old_data[field] != new_data[field]:
                    changes.append(f"{field}: {old_data[field]} → {new_data[field]}")
        
        return '; '.join(changes) if changes else 'No significant changes'

    def create(self, request, *args, **kwargs):
        """Handle employee creation with activity logging"""
        _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to create or modify employee info.')
        requester = getattr(request.user, 'employee', None) if hasattr(request.user, 'employee') else None
        request_role = requester.role if requester else ('Admin' if request.user.is_superuser else 'Employee')
        if request_role == 'HR':
            target_role = request.data.get('role', 'Employee')
            if target_role in ['Admin', 'HR']:
                return Response({'error': 'HR cannot create Admin or HR accounts.'}, status=status.HTTP_403_FORBIDDEN)

        response = super().create(request, *args, **kwargs)

        try:
            employee = Employee.objects.get(id=response.data['id'])
            ActivityLog.objects.create(
                user=request.user,
                employee=employee,
                role=_request_actor_role(request),
                action='create_employee',
                details=f'Created new employee: {employee.full_name}',
                ip_address=_client_ip(request),
            )
        except Employee.DoesNotExist:
            pass

        return response

    def destroy(self, request, *args, **kwargs):
        """Override delete to ensure associated User is also deleted"""
        _require_hr_permission(request, 'can_delete_employees', 'You do not have permission to delete employees.')
        instance = self.get_object()
        user = instance.user
        
        # Log the deletion before it's gone
        ActivityLog.objects.create(
            user=request.user,
            employee=None, # Employee will be deleted
            role=_request_actor_role(request),
            action='delete_employee',
            details=f'Deleted employee: {instance.full_name} (ID: {instance.employee_id})',
            ip_address=_client_ip(request),
        )

        # Delete the user if it exists (which cascades to employee)
        # or delete the employee instance directly
        if user:
            user.delete()
        else:
            instance.delete()
            
        return Response(status=status.HTTP_204_NO_CONTENT)

    def get_queryset(self):
        is_lite = (
            getattr(self, 'action', None) == 'list'
            and self.request.query_params.get('lite', '').lower() in ('1', 'true', 'yes')
        )
        if is_lite:
            queryset = Employee.objects.all().select_related('hub').order_by('-id').only(
                'id', 'firstname', 'lastname', 'middle_initial',
                'employee_id', 'jtp_code', 'position', 'role', 'status',
                'employment_type', 'hub_id', 'hub__name', 'is_active', 'can_login',
            )
        else:
            queryset = Employee.objects.all().select_related('hub', 'user').order_by('-id')
            if getattr(self, 'action', None) == 'list':
                queryset = queryset.prefetch_related(
                    Prefetch(
                        'saved_images',
                        queryset=SavedImage.objects.filter(image_type='profile').order_by('-id').only('id', 'employee_id'),
                    )
                )
        queryset = apply_hr_hub_filter(queryset, self.request.user, hub_field='hub')
        # Strict RBAC: regular Employees can only see their own employee record.
        if is_regular_employee(self.request.user):
            return queryset.filter(user=self.request.user)
        hub_id = self.request.query_params.get('hub_id')
        if hub_id:
            try:
                hub_id_int = int(hub_id)
                queryset = queryset.filter(hub_id=hub_id_int)
            except (ValueError, TypeError):
                print(f"⚠️ Invalid hub_id: {hub_id}")
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        # Tab-based filtering (current vs resigned)
        tab = self.request.query_params.get('tab', '').strip().lower()
        if tab == 'resigned':
            queryset = queryset.filter(status__in=['Resign', 'Resigned'])
        elif tab == 'current':
            queryset = queryset.exclude(status__in=['Resign', 'Resigned'])

        # Server-side search across multiple fields
        search = self.request.query_params.get('search', '').strip()
        if search:
            queryset = queryset.filter(
                Q(firstname__icontains=search) |
                Q(lastname__icontains=search) |
                Q(employee_id__icontains=search) |
                Q(position__icontains=search)
            )

        employment_type = self.request.query_params.get('employment_type')
        if employment_type:
            queryset = queryset.filter(employment_type=employment_type)

        can_login = self.request.query_params.get('can_login')
        if can_login is not None:
            if can_login.lower() in ('true', '1'):
                queryset = queryset.filter(can_login=True)
            elif can_login.lower() in ('false', '0'):
                queryset = queryset.filter(can_login=False)

        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            if is_active.lower() in ('true', '1'):
                queryset = queryset.filter(is_active=True)
            elif is_active.lower() in ('false', '0'):
                queryset = queryset.filter(is_active=False)
        # Role inclusion/exclusion filters
        role = self.request.query_params.get('role')
        exclude_role = self.request.query_params.get('exclude_role')
        if role:
            queryset = queryset.filter(role=role)
        if exclude_role:
            # Exclude alerts belonging to certain employee roles (comma-separated)
            roles = [r.strip() for r in exclude_role.split(',') if r.strip()]
            if roles:
                queryset = queryset.exclude(role__in=roles)
        # Server-side: if requesting user is HR, automatically exclude Admin employees
        try:
            user_employee = getattr(self.request.user, 'employee', None)
            if user_employee and getattr(user_employee, 'role', '').lower() == 'hr':
                queryset = queryset.exclude(role__iexact='admin')
        except Exception:
            pass
        return queryset

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Return quick counts for employee tabs without serializing full records"""
        qs = apply_hr_hub_filter(Employee.objects.all(), request.user, hub_field='hub')
        hub_id = request.query_params.get('hub_id')
        if hub_id:
            try:
                qs = qs.filter(hub_id=int(hub_id))
            except (ValueError, TypeError):
                pass
        user_employee = getattr(request.user, 'employee', None)
        if user_employee and getattr(user_employee, 'role', '').lower() == 'hr':
            qs = qs.exclude(role__iexact='admin')

        agg = qs.aggregate(
            total=Count('id'),
            resigned=Count('id', filter=Q(status__in=['Resign', 'Resigned'])),
            active=Count('id', filter=Q(status='Active')),
            awol=Count('id', filter=Q(status='AWOL')),
            blacklist=Count('id', filter=Q(status='Blacklist')),
            locked=Count('id', filter=Q(can_login=False)),
            active_users=Count('id', filter=Q(is_active=True, can_login=True)),
            deactivated=Count('id', filter=Q(is_active=False)),
        )
        total_count = agg['total'] or 0
        resigned_count = agg['resigned'] or 0
        current_count = total_count - resigned_count

        return Response({
            'total': total_count,
            'current': current_count,
            'resigned': resigned_count,
            'active': agg['active'] or 0,
            'awol': agg['awol'] or 0,
            'blacklist': agg['blacklist'] or 0,
            'locked': agg['locked'] or 0,
            'active_users': agg['active_users'] or 0,
            'deactivated': agg['deactivated'] or 0,
        })

    @action(detail=False, methods=['post'])
    def bulk_toggle_login(self, request):
        """Bulk toggle can_login for multiple employee IDs"""
        _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to modify employee login access.')
        employee_ids = request.data.get('employee_ids', [])
        new_status = request.data.get('can_login', False)

        updated_count = 0
        for emp_id in employee_ids:
            try:
                employee = Employee.objects.get(id=emp_id)
                employee.can_login = new_status
                employee.save()
                updated_count += 1
            except Employee.DoesNotExist:
                continue

        ActivityLog.objects.create(
            user=request.user,
            employee=None,
            role=_request_actor_role(request),
            action='bulk_toggle_login',
            details=f'Bulk set can_login={new_status} for {updated_count} account(s); ids={employee_ids}',
            ip_address=_client_ip(request),
        )

        return Response({
            'message': f'Updated {updated_count} accounts',
            'can_login': new_status
        })

    # Removed redundant reset_password action. Standalone reset_password function is used in urls.py.

    @action(detail=True, methods=['post'])
    def blacklist_employee(self, request, pk=None):
        """Blacklist an employee (change status to Blacklist)"""
        _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to modify employee status.')
        try:
            employee = self.get_object()
            reason = request.data.get('reason', 'No reason provided')

            employee.status = 'Blacklist'
            employee.can_login = False
            employee.save()

            SecurityAlert.objects.create(
                employee=employee,
                alert_type='blacklist',
                severity='high',
                message=f'{employee.full_name} has been blacklisted',
                details={'reason': reason}
            )

            ActivityLog.objects.create(
                user=request.user,
                employee=employee,
                role='Admin',
                action='blacklist',
                details=f'Blacklisted {employee.full_name}. Reason: {reason}',
                ip_address=self.get_client_ip(request)
            )

            serializer = self.get_serializer(employee)
            return Response({
                'message': 'Employee blacklisted successfully',
                'employee': serializer.data
            })
        except Employee.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def delete_employee(self, request, pk=None):
        """Permanently delete employee and all associated data"""
        _require_hr_permission(request, 'can_delete_employees', 'You do not have permission to delete employees.')
        try:
            employee = self.get_object()
            employee_name = employee.full_name
            employee_id = employee.id

            # Log before deletion
            ActivityLog.objects.create(
                user=request.user,
                employee=employee,
                role='Admin',
                action='employee_deleted',
                details=f'Employee {employee_name} has been permanently deleted',
                ip_address=self.get_client_ip(request)
            )

            # Delete associated user if exists
            if employee.user:
                employee.user.delete()
            else:
                # Delete employee (cascades to all related records)
                employee.delete()

            return Response({
                'message': 'Employee and associated user account deleted successfully',
                'deleted_employee': {
                    'id': employee_id,
                    'name': employee_name
                }
            })
        except Employee.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def toggle_edit_permission(self, request, pk=None):
        """Toggle whether employee can edit their own information"""
        _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to modify employee edit permissions.')
        try:
            employee = self.get_object()
            can_edit = request.data.get('can_edit', True)

            employee.can_edit_info = can_edit
            employee.save()

            ActivityLog.objects.create(
                user=request.user,
                employee=employee,
                role='Admin',
                action='toggle_edit_permission',
                details=f'Edit permission set to {can_edit} for {employee.full_name}',
                ip_address=self.get_client_ip(request)
            )

            return Response({
                'message': 'Edit permission updated successfully',
                'can_edit_info': employee.can_edit_info
            })
        except Employee.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)

    def get_client_ip(self, request):
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            return x_forwarded_for.split(',')[0]
        return request.META.get('REMOTE_ADDR')


def _get_online_employee_ids(window_minutes=5):
    """Return employee IDs considered online based on recent heartbeat or live location."""
    threshold = timezone.now() - timedelta(minutes=window_minutes)

    recent_location_emp_ids = LiveLocation.objects.filter(
        timestamp__gte=threshold
    ).values_list('employee_id', flat=True).distinct()

    try:
        recent_activity_emp_ids = Employee.objects.filter(
            last_activity__gte=threshold
        ).values_list('id', flat=True).distinct()
    except Exception:
        recent_activity_emp_ids = []

    return set(list(recent_location_emp_ids) + list(recent_activity_emp_ids))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def online_employees(request):
    """Return employees considered online.

    Heuristic: an employee is online if they have a LiveLocation timestamp within
    the last 5 minutes or a recent heartbeat (last_activity).
    """
    try:
        window_minutes = int(request.query_params.get('minutes', 5))
    except (TypeError, ValueError):
        window_minutes = 5

    online_ids = _get_online_employee_ids(window_minutes=window_minutes)

    employees = apply_hr_hub_filter(
        Employee.objects.filter(id__in=online_ids).select_related('hub').prefetch_related(
            Prefetch('saved_images', queryset=SavedImage.objects.filter(image_type='profile').only('id', 'image_type', 'employee_id'))
        ),
        request.user,
        hub_field='hub',
    )
    serializer = EmployeeListSerializer(employees, many=True, context={'request': request})
    data = serializer.data

    return Response({'count': len(data), 'employees': data, 'ids': list(online_ids)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def heartbeat(request):
    """Simple heartbeat endpoint: updates Employee.last_activity for the authenticated user."""
    try:
        emp = Employee.objects.get(user=request.user)
        emp.last_activity = timezone.now()
        emp.save(update_fields=['last_activity'])
        return Response({'status': 'ok', 'updated': True})
    except Employee.DoesNotExist:
        # Admin or root accounts without an employee row: acknowledge heartbeat successfully
        return Response({'status': 'ok', 'updated': False, 'role': 'admin'}, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout_view(request):
    """Clear online presence when the user logs out."""
    client_ip = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')[0] or request.META.get('REMOTE_ADDR')
    try:
        emp = Employee.objects.get(user=request.user)
        emp.last_activity = None
        emp.save(update_fields=['last_activity'])
        LiveLocation.objects.filter(employee=emp).delete()
        location_label = resolve_activity_location(emp, client_ip, allow_network=True)
        ActivityLog.objects.create(
            user=request.user,
            employee=emp,
            role=emp.role,
            action='logout',
            details=f'{request.user.username} logged out from {location_label}',
            ip_address=client_ip,
        )
    except Employee.DoesNotExist:
        pass
    return Response({'status': 'ok'})


# Helper: compute government deductions based on hub-specific rates or defaults
def compute_gov_deductions(employee: Employee, basic_salary):
    """
    Return a tuple of (sss, philhealth, pagibig) deductions (Decimal) computed
    as percentage of basic_salary. Lookup order:
      1. settings.HUB_DEDUCTION_RATES[hub.name] or [hub.location]
      2. settings.DEFAULT_GOV_RATES
      3. fallback defaults in this function
    """
    from decimal import Decimal, ROUND_HALF_UP
    # Fallback default rates (percents)
    FALLBACK = {'sss': 4.5, 'philhealth': 2.75, 'pagibig': 1.0}

    # read rates from settings if available
    rates = None
    try:
        hub = getattr(employee, 'hub', None)
        # Prefer explicit Hub model override fields when set (>0)
        if hub:
            try:
                s = float(getattr(hub, 'sss_rate', 0) or 0)
                ph = float(getattr(hub, 'philhealth_rate', 0) or 0)
                pg = float(getattr(hub, 'pagibig_rate', 0) or 0)
                if s > 0 or ph > 0 or pg > 0:
                    rates = {'sss': s or FALLBACK['sss'], 'philhealth': ph or FALLBACK['philhealth'], 'pagibig': pg or FALLBACK['pagibig']}
            except Exception:
                pass

        hub_key = None
        if hub and not rates:
            hub_key = getattr(hub, 'name', None) or getattr(hub, 'location', None)
        cfg = getattr(settings, 'HUB_DEDUCTION_RATES', None)
        default_cfg = getattr(settings, 'DEFAULT_GOV_RATES', None)
        if not rates:
            if cfg and hub_key and hub_key in cfg:
                rates = cfg.get(hub_key)
            elif default_cfg:
                rates = default_cfg
    except Exception:
        rates = None

    if not rates:
        rates = FALLBACK

    try:
        bs = float(basic_salary or 0)
    except Exception:
        bs = 0.0

    sss = Decimal(str(round(bs * (float(rates.get('sss', FALLBACK['sss'])) / 100.0), 2))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    phil = Decimal(str(round(bs * (float(rates.get('philhealth', FALLBACK['philhealth'])) / 100.0), 2))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    pagibig = Decimal(str(round(bs * (float(rates.get('pagibig', FALLBACK['pagibig'])) / 100.0), 2))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    return sss, phil, pagibig


def compute_payroll_summary(employee: Employee, start_date, end_date,
                            standard_pay=0.0, basic_salary=0.0, overtime_pay=0.0,
                            night_differential=0.0, ndot=0.0,
                            rest_day=0.0, rest_day_ot=0.0, rest_day_nd=0.0, rest_day_ndot=0.0,
                            special_holiday=0.0, special_holiday_ot=0.0, special_holiday_nd=0.0, special_holiday_ndot=0.0,
                            legal_holiday=0.0, legal_holiday_ot=0.0, legal_holiday_nd=0.0, legal_holiday_ndot=0.0,
                            legal_holiday_rd=0.0, legal_holiday_rdot=0.0, legal_holiday_rdnd=0.0, legal_holiday_rdndot=0.0,
                            incentives=0.0, adjustment=0.0, gas=0.0, load=0.0, other_allowance=0.0,
                            rewards_adjustments=0.0, kpi=0.0, allowances=0.0,
                            late=0.0, id_deduction=0.0, uniform=0.0, insurance=0.0, surety_bond=0.0, convenience_fee=0.0, general_deduction=0.0,
                            deduction_details=None):
    """Compute a payroll summary (not persisted) for an employee and period.

    Returns a simple dict suitable for JSON response or for serialization.
    """
    from decimal import Decimal

    # Monthly cumulative logic: calculate from the 1st of the month of period_end
    from datetime import date
    cumulative_start = date(end_date.year, end_date.month, 1)
    
    # attendance aggregation (cumulative from start of month) via lightweight values_list
    qs = Attendance.objects.filter(
        employee=employee, date__gte=cumulative_start, date__lte=end_date
    ).values_list('date', 'clock_in_time', 'clock_out_time')
    total_seconds = 0.0
    overtime_seconds = 0.0
    late_count = 0
    present_days = set()
    STANDARD_DAY_HOURS = 8
    LATE_HOUR = 10

    today_dt = timezone.now()
    today_date = today_dt.date()
    for a_date, ci, co in qs:
        if ci and co:
            diff = (co - ci).total_seconds()
            if diff > 0:
                total_seconds += diff
                hours = diff / 3600.0
                if hours > STANDARD_DAY_HOURS:
                    overtime_seconds += (hours - STANDARD_DAY_HOURS) * 3600.0
        elif ci and not co:
            # If employee clocked in but didn't clock out and the date is today, approximate until now
            if a_date == today_date:
                diff = (today_dt - ci).total_seconds()
                if diff > 0:
                    total_seconds += diff
                    hours = diff / 3600.0
                    if hours > STANDARD_DAY_HOURS:
                        overtime_seconds += (hours - STANDARD_DAY_HOURS) * 3600.0
        if ci and getattr(ci, 'hour', None) is not None:
            if ci.hour >= LATE_HOUR:
                late_count += 1
        if ci:
            present_days.add(a_date)

    total_hours = round(total_seconds / 3600.0, 2)
    overtime_hours = round(overtime_seconds / 3600.0, 2)

    # working weekdays count
    def count_weekdays(s, e):
        days = 0
        cur = s
        while cur <= e:
            if cur.weekday() < 5:
                days += 1
            cur += timedelta(days=1)
        return days
    working_days = count_weekdays(cumulative_start, end_date)

    # approved leave days overlapping (filtered to period)
    leave_days = 0
    approved_leaves = LeaveRequest.objects.filter(
        employee=employee,
        status='approved',
        start_date__lte=end_date,
        end_date__gte=cumulative_start,
    ).values_list('start_date', 'end_date')
    for ls, le in approved_leaves:
        overlap_start = max(ls, cumulative_start)
        overlap_end = min(le, end_date)
        if overlap_start <= overlap_end:
            leave_days += count_weekdays(overlap_start, overlap_end)

    absences = max(0, working_days - len(present_days) - leave_days)

    # Automatically calculate overtime pay as exactly 25% of basic salary
    overtime_pay = float(basic_salary or 0) * 0.25

    # sum all itemized earnings
    total_earnings_val = (
        float(standard_pay or 0) +
        float(basic_salary or 0) +
        float(overtime_pay or 0) +
        float(night_differential or 0) +
        float(ndot or 0) +
        float(rest_day or 0) +
        float(rest_day_ot or 0) +
        float(rest_day_nd or 0) +
        float(rest_day_ndot or 0) +
        float(special_holiday or 0) +
        float(special_holiday_ot or 0) +
        float(special_holiday_nd or 0) +
        float(special_holiday_ndot or 0) +
        float(legal_holiday or 0) +
        float(legal_holiday_ot or 0) +
        float(legal_holiday_nd or 0) +
        float(legal_holiday_ndot or 0) +
        float(legal_holiday_rd or 0) +
        float(legal_holiday_rdot or 0) +
        float(legal_holiday_rdnd or 0) +
        float(legal_holiday_rdndot or 0) +
        float(incentives or 0) +
        float(adjustment or 0) +
        float(gas or 0) +
        float(load or 0) +
        float(other_allowance or 0) +
        float(rewards_adjustments or 0) +
        float(kpi or 0) +
        float(allowances or 0)
    )
    total_earnings = Decimal(str(total_earnings_val))

    # calculate government deductions
    sss_amt, phil_amt, pagibig_amt = compute_gov_deductions(employee, float(total_earnings))
    total_gov = float(sss_amt + phil_amt + pagibig_amt)

    # deduction_details may be JSON/dict/number
    total_deductions_list = [
        float(late or 0),
        float(id_deduction or 0),
        float(uniform or 0),
        float(insurance or 0),
        float(surety_bond or 0),
        float(convenience_fee or 0),
        float(general_deduction or 0),
        total_gov
    ]
    if deduction_details is None:
        deduction_details = {}
    try:
        if isinstance(deduction_details, dict):
            total_deductions_list.append(sum(float(v or 0) for v in deduction_details.values()))
        else:
            total_deductions_list.append(float(deduction_details or 0))
    except Exception:
        pass

    total_deductions = sum(total_deductions_list)
    net_pay = float((total_earnings - Decimal(str(total_deductions))).quantize(Decimal('0.01')))

    return {
        'employee': employee.id,
        'period_start': start_date,
        'period_end': end_date,
        'total_hours': total_hours,
        'overtime_hours': overtime_hours,
        'lates': late_count,
        'jtp_code': getattr(employee, 'jtp_code', 'N/A'),
        'tin': getattr(employee, 'tin', 'N/A'),
        'sss_no': getattr(employee, 'sss', 'N/A'),
        'philhealth_no': getattr(employee, 'philhealth', 'N/A'),
        'pagibig_no': getattr(employee, 'pagibig', 'N/A'),
        'absences': absences,
        'standard_pay': float(standard_pay or 0),
        'basic_salary': float(basic_salary or 0),
        'overtime_pay': float(overtime_pay or 0),
        'night_differential': float(night_differential or 0),
        'ndot': float(ndot or 0),
        'rest_day': float(rest_day or 0),
        'rest_day_ot': float(rest_day_ot or 0),
        'rest_day_nd': float(rest_day_nd or 0),
        'rest_day_ndot': float(rest_day_ndot or 0),
        'special_holiday': float(special_holiday or 0),
        'special_holiday_ot': float(special_holiday_ot or 0),
        'special_holiday_nd': float(special_holiday_nd or 0),
        'special_holiday_ndot': float(special_holiday_ndot or 0),
        'legal_holiday': float(legal_holiday or 0),
        'legal_holiday_ot': float(legal_holiday_ot or 0),
        'legal_holiday_nd': float(legal_holiday_nd or 0),
        'legal_holiday_ndot': float(legal_holiday_ndot or 0),
        'legal_holiday_rd': float(legal_holiday_rd or 0),
        'legal_holiday_rdot': float(legal_holiday_rdot or 0),
        'legal_holiday_rdnd': float(legal_holiday_rdnd or 0),
        'legal_holiday_rdndot': float(legal_holiday_rdndot or 0),
        'incentives': float(incentives or 0),
        'adjustment': float(adjustment or 0),
        'gas': float(gas or 0),
        'load': float(load or 0),
        'other_allowance': float(other_allowance or 0),
        'rewards_adjustments': float(rewards_adjustments or 0),
        'kpi': float(kpi or 0),
        'allowances': float(allowances or 0),
        'late': float(late or 0),
        'id_deduction': float(id_deduction or 0),
        'uniform': float(uniform or 0),
        'insurance': float(insurance or 0),
        'surety_bond': float(surety_bond or 0),
        'convenience_fee': float(convenience_fee or 0),
        'general_deduction': float(general_deduction or 0),
        'total_earnings': float(total_earnings),
        'deduction_details': deduction_details,
        'total_deductions': float(total_deductions),
        'sss_percent': float(getattr(settings, 'DEFAULT_GOV_RATES', {}).get('sss', 4.5)),
        'philhealth_percent': float(getattr(settings, 'DEFAULT_GOV_RATES', {}).get('philhealth', 2.75)),
        'pagibig_percent': float(getattr(settings, 'DEFAULT_GOV_RATES', {}).get('pagibig', 1.0)),
        'sss_deduction': float(sss_amt),
        'philhealth_deduction': float(phil_amt),
        'pagibig_deduction': float(pagibig_amt),
        'total_government_deductions': float(total_gov),
        'net_pay': net_pay,
    }


class AttendanceViewSet(viewsets.ModelViewSet):
    """ViewSet for attendance records - clock in/out with images"""
    serializer_class = AttendanceSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = FlexibleEmployeePagination

    def _serialize_attendance_fast(self, rows, request):
        dt_repr = drf_serializers.DateTimeField().to_representation
        results = []
        for obj in rows:
            emp = obj.employee
            hub = getattr(emp, 'hub', None) if emp else None
            prefetched = getattr(obj, '_prefetched_objects_cache', {}).get('saved_images')
            saved_in = None
            saved_out = None
            if prefetched:
                for img in prefetched:
                    if img.image_type == 'clock_in' and saved_in is None:
                        saved_in = img
                    elif img.image_type == 'clock_out' and saved_out is None:
                        saved_out = img

            perm_in = absolute_media_url(request, f"/api/saved-images/{saved_in.id}/") if saved_in else None
            perm_out = absolute_media_url(request, f"/api/saved-images/{saved_out.id}/") if saved_out else None
            ci_img = perm_in or (absolute_media_url(request, obj.clock_in_image.url) if obj.clock_in_image else None)
            co_img = perm_out or (absolute_media_url(request, obj.clock_out_image.url) if obj.clock_out_image else None)

            ci_time = obj.clock_in_time
            co_time = obj.clock_out_time
            total_hours = round((co_time - ci_time).total_seconds() / 3600, 2) if (ci_time and co_time) else 0

            ci_lat = obj.clock_in_latitude
            ci_lng = obj.clock_in_longitude
            co_lat = obj.clock_out_latitude
            co_lng = obj.clock_out_longitude

            results.append({
                'id': obj.id,
                'employee': obj.employee_id,
                'employee_name': emp.full_name if emp else None,
                'jtp_code': emp.jtp_code if emp else None,
                'hub_name': hub.name if hub else None,
                'city': hub.city if hub else None,
                'date': obj.date.isoformat() if obj.date else None,
                'status': obj.status,
                'clock_in_time': dt_repr(ci_time) if ci_time else None,
                'clock_out_time': dt_repr(co_time) if co_time else None,
                'clock_in_image': ci_img,
                'clock_out_image': co_img,
                'permanent_clock_in_image_url': perm_in,
                'permanent_clock_out_image_url': perm_out,
                'clock_in_latitude': str(ci_lat) if ci_lat is not None else None,
                'clock_in_longitude': str(ci_lng) if ci_lng is not None else None,
                'clock_out_latitude': str(co_lat) if co_lat is not None else None,
                'clock_out_longitude': str(co_lng) if co_lng is not None else None,
                'clock_in_location': {'latitude': float(ci_lat), 'longitude': float(ci_lng)} if (ci_lat and ci_lng) else None,
                'clock_out_location': {'latitude': float(co_lat), 'longitude': float(co_lng)} if (co_lat and co_lng) else None,
                'total_hours': total_hours,
                'is_approved': obj.is_approved,
                'approved_by': obj.approved_by.username if obj.approved_by else None,
                'approved_at': dt_repr(obj.approved_at) if obj.approved_at else None,
            })
        return results

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(self._serialize_attendance_fast(page, request))
        return Response(self._serialize_attendance_fast(queryset, request))
    
    def get_queryset(self):
        queryset = Attendance.objects.exclude(
            employee__role__in=['Admin', 'HR']
        ).select_related('employee', 'employee__hub', 'approved_by').prefetch_related(
            Prefetch('saved_images', queryset=SavedImage.objects.only('id', 'image_type', 'attendance_id'))
        ).order_by('-date', '-clock_in_time')
        queryset = apply_hr_hub_filter(queryset, self.request.user, hub_field='employee__hub')
        # Strict RBAC: regular Employees can only see their own attendance records.
        if is_regular_employee(self.request.user):
            queryset = queryset.filter(employee__user=self.request.user)
        hub_id = self.request.query_params.get('hub_id')
        employee_id = self.request.query_params.get('employee_id')
        date = self.request.query_params.get('date')
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')

        if hub_id:
            queryset = queryset.filter(employee__hub_id=hub_id)
        if employee_id and is_admin_or_hr(self.request.user):
            queryset = queryset.filter(employee_id=employee_id)
        if date:
            queryset = queryset.filter(date=date)
        if start_date:
            queryset = queryset.filter(date__gte=start_date)
        if end_date:
            queryset = queryset.filter(date__lte=end_date)
        return queryset

    @action(detail=False, methods=['post'])
    def clock_in(self, request):
        employee_id = request.data.get('employee')
        image = request.FILES.get('clock_in_image')
        
        if not employee_id:
            return Response({'error': 'Employee ID required'}, status=400)
            
        try:
            today = timezone.now().date()
            attendance, created = Attendance.objects.get_or_create(
                employee_id=employee_id,
                date=today,
                defaults={'clock_in_time': timezone.now()}
            )
            if not created and attendance.clock_in_time:
                return Response({'error': 'Already clocked in today'}, status=400)

            if image:
                # Read raw bytes BEFORE saving to disk so we can persist in PostgreSQL
                image_bytes = None
                try:
                    image.seek(0)
                    image_bytes = image.read()
                    image.seek(0)  # reset so Django can also write to disk
                except Exception as e:
                    print(f"[clock_in] Warning: could not read image bytes: {e}")

                ext = image.name.split('.')[-1] if '.' in image.name else 'jpg'
                filename = f'clock_in_{employee_id}_{today}.{ext}'
                attendance.clock_in_image.save(filename, image, save=True)

                # Persist in SavedImage with binary data in PostgreSQL
                try:
                    saved = SavedImage(
                        employee_id=employee_id,
                        image=attendance.clock_in_image,
                        image_type='clock_in',
                        attendance=attendance,
                        original_filename=filename,
                        content_type=getattr(image, 'content_type', 'image/jpeg'),
                        description=f'Clock in for {today}',
                    )
                    if image_bytes:
                        saved.image_data = image_bytes
                    saved.save()
                except Exception as e:
                    print(f"[clock_in] Error saving to SavedImage: {e}")
            
            attendance.clock_in_time = timezone.now()
            attendance.status = 'Present'
            lat = request.data.get('clock_in_latitude') or request.data.get('latitude')
            lng = request.data.get('clock_in_longitude') or request.data.get('longitude')
            if lat is not None:
                attendance.clock_in_latitude = lat
            if lng is not None:
                attendance.clock_in_longitude = lng
            attendance.save()

            try:
                emp = Employee.objects.get(id=employee_id)
                ActivityLog.objects.create(
                    user=request.user,
                    employee=emp,
                    role=emp.role,
                    action='clock_in',
                    details=f'Clock in at {attendance.clock_in_time}',
                    ip_address=_client_ip(request),
                )
            except Employee.DoesNotExist:
                pass
            
            serializer = AttendanceSerializer(attendance, context={'request': request})
            return Response(serializer.data)
        except Exception as e:
            return Response({'error': str(e)}, status=400)

    @action(detail=False, methods=['post'])
    def clock_out(self, request):
        employee_id = request.data.get('employee')
        image = request.FILES.get('clock_out_image')
        
        if not employee_id:
            return Response({'error': 'Employee ID required'}, status=400)
            
        try:
            today = timezone.now().date()
            attendance = Attendance.objects.get(
                employee_id=employee_id,
                date=today
            )
            if not attendance.clock_in_time:
                return Response({'error': 'No clock in record found'}, status=400)
                
            # Check if already clocked out today
            if attendance.clock_out_time:
                return Response({'error': 'Already clocked out today'}, status=400)
                
            if image:
                # Read raw bytes BEFORE saving to disk so we can persist in PostgreSQL
                image_bytes = None
                try:
                    image.seek(0)
                    image_bytes = image.read()
                    image.seek(0)  # reset so Django can also write to disk
                except Exception as e:
                    print(f"[clock_out] Warning: could not read image bytes: {e}")

                ext = image.name.split('.')[-1] if '.' in image.name else 'jpg'
                filename = f'clock_out_{employee_id}_{today}.{ext}'
                attendance.clock_out_image.save(filename, image, save=True)

                # Persist in SavedImage with binary data in PostgreSQL
                try:
                    saved = SavedImage(
                        employee_id=employee_id,
                        image=attendance.clock_out_image,
                        image_type='clock_out',
                        attendance=attendance,
                        original_filename=filename,
                        content_type=getattr(image, 'content_type', 'image/jpeg'),
                        description=f'Clock out for {today}',
                    )
                    if image_bytes:
                        saved.image_data = image_bytes
                    saved.save()
                except Exception as e:
                    print(f"[clock_out] Error saving to SavedImage: {e}")
            
            attendance.clock_out_time = timezone.now()
            lat = request.data.get('clock_out_latitude') or request.data.get('latitude')
            lng = request.data.get('clock_out_longitude') or request.data.get('longitude')
            if lat is not None:
                attendance.clock_out_latitude = lat
            if lng is not None:
                attendance.clock_out_longitude = lng
            attendance.save()

            try:
                emp = Employee.objects.get(id=employee_id)
                ActivityLog.objects.create(
                    user=request.user,
                    employee=emp,
                    role=emp.role,
                    action='clock_out',
                    details=f'Clock out at {attendance.clock_out_time}',
                    ip_address=_client_ip(request),
                )
            except Employee.DoesNotExist:
                pass
            
            serializer = AttendanceSerializer(attendance, context={'request': request})
            return Response(serializer.data)
        except Attendance.DoesNotExist:
            return Response({'error': 'No attendance record for today'}, status=404)
        except Exception as e:
            return Response({'error': str(e)}, status=400)

    @action(detail=False, methods=['get'])
    def summary(self, request):
        """Attendance summary for today: present = clocked in; absent = active employees with no clock-in."""
        today = timezone.localdate()
        active_employees = Employee.objects.filter(status='Active')
        active_count = active_employees.count()
        present_today = (
            Attendance.objects.filter(date=today, clock_in_time__isnull=False)
            .values('employee_id')
            .distinct()
            .count()
        )
        absent_today = max(0, active_count - present_today)
        late_today = Attendance.objects.filter(
            date=today,
            clock_in_time__isnull=False,
            clock_in_time__hour__gte=10,
        ).count()
        total_records_today = Attendance.objects.filter(date=today).count()

        return Response({
            'total': total_records_today,
            'active_employees': active_count,
            'present': present_today,
            'absent': absent_today,
            'late': late_today,
        })

    @action(detail=False, methods=['get'])
    def hub_summary(self, request):
        """Attendance counts by hub for charting (read-only; does not mutate rows).

        Optimized: uses 2 aggregate GROUP BY queries instead of N+1 per-employee queries.
        With 1000+ employees this reduces DB round-trips from 1000+ to 2.
        """
        date_str = request.query_params.get('date')
        target_date = timezone.localdate()
        if date_str:
            try:
                target_date = date_cls.fromisoformat(date_str)
            except Exception:
                target_date = timezone.localdate()

        # Build hub-name -> employee-count map from active employees
        hub_emp_counts = dict(
            Employee.objects.filter(status='Active', hub__isnull=False)
            .values('hub__name')
            .annotate(cnt=Count('id'))
            .values_list('hub__name', 'cnt')
        )
        # Also count employees with no hub
        no_hub_count = Employee.objects.filter(status='Active', hub__isnull=True).count()
        if no_hub_count:
            hub_emp_counts['Unknown'] = no_hub_count

        # Single query: attendance records for target_date grouped by hub
        att_by_hub = (
            Attendance.objects.filter(
                date=target_date,
                clock_in_time__isnull=False,
                employee__status='Active',
            )
            .values('employee__hub__name')
            .annotate(
                present_count=Count('id', filter=Q(clock_in_time__hour__lt=10)),
                late_count=Count('id', filter=Q(clock_in_time__hour__gte=10)),
            )
        )
        att_dict = {}
        for row in att_by_hub:
            hub_name = row['employee__hub__name'] or 'Unknown'
            att_dict[hub_name] = {
                'present': row['present_count'],
                'late': row['late_count'],
            }

        result = []
        for hub_name, total_emp in hub_emp_counts.items():
            att = att_dict.get(hub_name, {'present': 0, 'late': 0})
            present = att['present']
            late = att['late']
            absent = max(0, total_emp - present - late)
            result.append({
                'hub_name': hub_name,
                'present': present,
                'absent': absent,
                'late': late,
            })

        result.sort(key=lambda x: x['present'] + x['late'], reverse=True)
        return Response(result)

    @action(detail=False, methods=['get'])
    def aggregate(self, request):
        """Aggregate attendance stats for a given period (start_date, end_date).

        Returns counts: present, absent, late, overtime_hours, total_hours and
        breakdowns for last 7 days, last 15 days and last 30 days relative to end_date.
        """
        # Parse dates
        end_date_str = request.query_params.get('end_date')
        start_date_str = request.query_params.get('start_date')
        employee_id = request.query_params.get('employee_id')

        try:
            if end_date_str:
                end_date = date_cls.fromisoformat(end_date_str)
            else:
                end_date = timezone.localdate()
        except Exception:
            end_date = timezone.localdate()

        try:
            if start_date_str:
                start_date = date_cls.fromisoformat(start_date_str)
            else:
                # default to first day of current month
                start_date = date_cls(end_date.year, end_date.month, 1)
        except Exception:
            start_date = date_cls(end_date.year, end_date.month, 1)

        weekly_start = end_date - timedelta(days=6)
        fortnight_start = end_date - timedelta(days=14)
        monthly_start = end_date - timedelta(days=29)
        min_start = min(start_date, weekly_start, fortnight_start, monthly_start)

        att_qs = Attendance.objects.filter(date__gte=min_start, date__lte=end_date)
        leave_qs = LeaveRequest.objects.filter(
            status='approved',
            start_date__lte=end_date,
            end_date__gte=min_start,
        )
        if employee_id:
            try:
                emp_id_int = int(employee_id)
                att_qs = att_qs.filter(employee_id=emp_id_int)
                leave_qs = leave_qs.filter(employee_id=emp_id_int)
            except Exception:
                pass

        att_rows = list(att_qs.values_list('date', 'clock_in_time', 'clock_out_time'))
        leave_rows = list(leave_qs.values_list('start_date', 'end_date'))

        def count_weekdays(s_date, e_date):
            days = 0
            cur = s_date
            while cur <= e_date:
                if cur.weekday() < 5:
                    days += 1
                cur = cur + timedelta(days=1)
            return days

        now_dt = timezone.now()
        today_dt = now_dt.date()

        def compute_range(s: date_cls, e: date_cls):
            total_seconds = 0.0
            overtime_seconds = 0.0
            present_days = set()
            late_days = set()

            STANDARD_DAY_HOURS = 8
            LATE_HOUR = 10

            for a_date, ci, co in att_rows:
                if not (s <= a_date <= e):
                    continue
                if ci:
                    present_days.add(a_date)
                    if getattr(ci, 'hour', None) is not None and ci.hour >= LATE_HOUR:
                        late_days.add(a_date)

                if ci and co:
                    diff = (co - ci).total_seconds()
                    if diff > 0:
                        total_seconds += diff
                        hours = diff / 3600.0
                        if hours > STANDARD_DAY_HOURS:
                            overtime_seconds += (hours - STANDARD_DAY_HOURS) * 3600.0
                elif ci and not co and a_date == today_dt:
                    diff = (now_dt - ci).total_seconds()
                    if diff > 0:
                        total_seconds += diff
                        hours = diff / 3600.0
                        if hours > STANDARD_DAY_HOURS:
                            overtime_seconds += (hours - STANDARD_DAY_HOURS) * 3600.0

            total_hours = round(total_seconds / 3600.0, 2)
            overtime_hours = round(overtime_seconds / 3600.0, 2)
            working_days = count_weekdays(s, e)

            leave_days = 0
            for ls, le in leave_rows:
                overlap_start = max(ls, s)
                overlap_end = min(le, e)
                if overlap_start <= overlap_end:
                    leave_days += count_weekdays(overlap_start, overlap_end)

            present = len(present_days)
            late = len(late_days)
            absences = max(0, working_days - present - leave_days)

            return {
                'present': present,
                'late': late,
                'absent': absences,
                'total_hours': total_hours,
                'overtime_hours': overtime_hours,
                'working_days': working_days,
            }

        overall = compute_range(start_date, end_date)
        weekly = compute_range(weekly_start, end_date)
        fortnight = compute_range(fortnight_start, end_date)
        monthly = compute_range(monthly_start, end_date)

        return Response({
            'requested_start': start_date,
            'requested_end': end_date,
            'overall': overall,
            'weekly': weekly,
            'fortnight': fortnight,
            'monthly': monthly,
        })

    @action(detail=False, methods=['get'])
    def download(self, request):
        """Download attendance records for a period in CSV/XLSX/PDF format.

        Query params: start_date, end_date, employee_id, format (csv|xlsx|pdf)
        """
        fmt = (request.query_params.get('format') or 'csv').lower()
        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        employee_id = request.query_params.get('employee_id')

        try:
            if end_date_str:
                end_date = date_cls.fromisoformat(end_date_str)
            else:
                end_date = timezone.localdate()
        except Exception:
            end_date = timezone.localdate()

        try:
            if start_date_str:
                start_date = date_cls.fromisoformat(start_date_str)
            else:
                start_date = date_cls(end_date.year, end_date.month, 1)
        except Exception:
            start_date = date_cls(end_date.year, end_date.month, 1)

        qs = Attendance.objects.filter(date__gte=start_date, date__lte=end_date).select_related('employee', 'employee__hub').order_by('date')
        if employee_id:
            try:
                qs = qs.filter(employee_id=int(employee_id))
            except Exception:
                pass

        # Build rows
        rows = []
        for a in qs:
            rows.append({
                'id': a.id,
                'employee_name': getattr(a.employee, 'full_name', ''),
                'jtp_code': getattr(a.employee, 'jtp_code', ''),
                'hub_name': getattr(a.employee.hub, 'name', '') if getattr(a.employee, 'hub', None) else '',
                'city': getattr(a.employee.hub, 'city', '') if getattr(a.employee, 'hub', None) else '',
                'date': a.date.isoformat() if a.date else '',
                'clock_in_time': a.clock_in_time.isoformat() if a.clock_in_time else '',
                'clock_out_time': a.clock_out_time.isoformat() if a.clock_out_time else '',
                'clock_in_image': a.clock_in_image.url if a.clock_in_image else '',
                'clock_out_image': a.clock_out_image.url if a.clock_out_image else '',
                'clock_in_latitude': a.clock_in_latitude,
                'clock_in_longitude': a.clock_in_longitude,
                'clock_out_latitude': a.clock_out_latitude,
                'clock_out_longitude': a.clock_out_longitude,
                'status': a.status,
                'total_hours': getattr(a, 'total_hours', ''),
                'overtime_hours': getattr(a, 'overtime_hours', ''),
            })

        filename_base = 'attendance-report-monthly'

        if fmt == 'csv':
            si = io.StringIO()
            writer = csv.writer(si)
            header = list(rows[0].keys()) if rows else ['id','employee_name','jtp_code','hub_name','city','date','clock_in_time','clock_out_time','clock_in_image','clock_out_image','clock_in_latitude','clock_in_longitude','clock_out_latitude','clock_out_longitude','status','total_hours','overtime_hours']
            writer.writerow(header)
            for r in rows:
                writer.writerow([r.get(h, '') for h in header])
            resp = HttpResponse(si.getvalue(), content_type='text/csv')
            resp['Content-Disposition'] = f'attachment; filename="{filename_base}.csv"'
            return resp

        if fmt == 'xlsx' and openpyxl is not None:
            from openpyxl import Workbook
            wb = Workbook()
            ws = wb.active
            header = list(rows[0].keys()) if rows else ['id','employee_name','jtp_code','hub_name','city','date','clock_in_time','clock_out_time','clock_in_image','clock_out_image','clock_in_latitude','clock_in_longitude','clock_out_latitude','clock_out_longitude','status','total_hours','overtime_hours']
            ws.append(header)
            for r in rows:
                ws.append([r.get(h, '') for h in header])
            bio = io.BytesIO()
            wb.save(bio)
            bio.seek(0)
            resp = HttpResponse(bio.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            resp['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
            return resp

        # PDF fallback (simple table) if reportlab available
        if fmt == 'pdf' and canvas is not None and letter is not None:
            bio = io.BytesIO()
            c = canvas.Canvas(bio, pagesize=letter)
            _, height = letter
            y = height - 40
            # Simple header
            c.setFont('Helvetica-Bold', 12)
            c.drawString(40, y, 'Attendance Report')
            y -= 24
            c.setFont('Helvetica', 10)
            for r in rows:
                line = f"{r.get('date','')} - {r.get('employee_name','')} - {r.get('clock_in_time','')} - {r.get('clock_out_time','')} - {r.get('status','')}"
                c.drawString(40, y, line[:1000])
                y -= 14
                if y < 60:
                    c.showPage()
                    y = height - 40
            c.save()
            bio.seek(0)
            resp = HttpResponse(bio.read(), content_type='application/pdf')
            resp['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
            return resp

        # Default: CSV
        si = io.StringIO()
        writer = csv.writer(si)
        header = list(rows[0].keys()) if rows else ['id','employee_name','jtp_code','hub_name','city','date','clock_in_time','clock_out_time','clock_in_image','clock_out_image','clock_in_latitude','clock_in_longitude','clock_out_latitude','clock_out_longitude','status','total_hours','overtime_hours']
        writer.writerow(header)
        for r in rows:
            writer.writerow([r.get(h, '') for h in header])
        resp = HttpResponse(si.getvalue(), content_type='text/csv')
        resp['Content-Disposition'] = f'attachment; filename="{filename_base}.csv"'
        return resp

    @action(detail=False, methods=['post'], url_path='bulk-import')
    def bulk_import(self, request):
        """Bulk import attendance records (routes to ManualAttendance for record separation and high-speed batching)."""
        return ManualAttendanceViewSet().bulk_import(request)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Admin: Approve an attendance entry. Per user request, approving leaves recorded hours unchanged."""
        try:
            # Only allow HR or Admin users to approve attendance
            try:
                actor = Employee.objects.get(user=request.user)
            except Employee.DoesNotExist:
                actor = None
            if not actor or getattr(actor, 'role', '').lower() not in ['hr', 'admin']:
                raise PermissionDenied('Only HR or Admin users may approve attendance')

            attendance = self.get_object()
            # Persist approval state
            attendance.is_approved = True
            attendance.approved_by = request.user
            attendance.approved_at = timezone.now()
            attendance.save()

            ActivityLog.objects.create(
                user=request.user,
                employee=attendance.employee,
                role=_request_actor_role(request),
                action='attendance_approved',
                details=f'Attendance {attendance.id} approved by {getattr(request.user, "username", "")}',
                ip_address=_client_ip(request),
            )

            serializer = AttendanceSerializer(attendance, context={'request': request})
            return Response(serializer.data)
        except Exception as e:
            return Response({'error': str(e)}, status=400)

    @action(detail=True, methods=['post'])
    def disapprove(self, request, pk=None):
        """Admin: Disapprove an attendance entry. This will remove recorded hours for the day (clear clock in/out)."""
        try:
            # Only allow HR or Admin users to disapprove attendance
            try:
                actor = Employee.objects.get(user=request.user)
            except Employee.DoesNotExist:
                actor = None
            if not actor or getattr(actor, 'role', '').lower() not in ['hr', 'admin']:
                raise PermissionDenied('Only HR or Admin users may disapprove attendance')

            attendance = self.get_object()

            # remove recorded times so the day contributes no hours
            attendance.clock_in_time = None
            attendance.clock_out_time = None
            attendance.status = 'Absent'
            # clear approval state as well
            attendance.is_approved = False
            attendance.approved_by = None
            attendance.approved_at = None
            attendance.save()

            ActivityLog.objects.create(
                user=request.user,
                employee=attendance.employee,
                role=_request_actor_role(request),
                action='attendance_disapproved',
                details=f'Attendance {attendance.id} disapproved by {getattr(request.user, "username", "")}; hours removed',
                ip_address=_client_ip(request),
            )

            serializer = AttendanceSerializer(attendance, context={'request': request})
            return Response(serializer.data)
        except Exception as e:
            return Response({'error': str(e)}, status=400)


class ManualAttendanceViewSet(viewsets.ModelViewSet):
    """ViewSet for manual attendance records entered or imported separately from automatic clock-ins."""
    serializer_class = ManualAttendanceSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = FlexibleEmployeePagination

    def _serialize_manual_attendance_fast(self, rows, request):
        dt_repr = drf_serializers.DateTimeField().to_representation
        results = []
        for obj in rows:
            emp = obj.employee
            hub = getattr(emp, 'hub', None) if emp else None
            ci_img = absolute_media_url(request, obj.clock_in_image.url) if obj.clock_in_image else (obj.photo_url or None)
            co_img = absolute_media_url(request, obj.clock_out_image.url) if obj.clock_out_image else None
            results.append({
                'id': obj.id,
                'employee': obj.employee_id,
                'employee_name': emp.full_name if emp else None,
                'employee_id': emp.employee_id if emp else None,
                'jtp_code': emp.jtp_code if emp else None,
                'hub': hub.id if hub else None,
                'hub_name': hub.name if hub else None,
                'date': obj.date.isoformat() if obj.date else None,
                'status': obj.status,
                'clock_in_time': dt_repr(obj.clock_in_time) if obj.clock_in_time else None,
                'clock_out_time': dt_repr(obj.clock_out_time) if obj.clock_out_time else None,
                'clock_in_image': ci_img,
                'clock_out_image': co_img,
                'photo_url': obj.photo_url,
                'is_approved': obj.is_approved,
                'created_at': dt_repr(obj.created_at) if obj.created_at else None,
                'updated_at': dt_repr(obj.updated_at) if obj.updated_at else None,
            })
        return results

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(self._serialize_manual_attendance_fast(page, request))
        return Response(self._serialize_manual_attendance_fast(queryset, request))

    def get_queryset(self):
        queryset = ManualAttendance.objects.exclude(
            employee__role__in=['Admin', 'HR']
        ).select_related('employee', 'employee__hub').order_by('-date', '-clock_in_time')

        queryset = apply_hr_hub_filter(queryset, self.request.user, hub_field='employee__hub')
        # Strict RBAC: regular Employees can only see their own attendance records.
        if is_regular_employee(self.request.user):
            queryset = queryset.filter(employee__user=self.request.user)
        hub_id = self.request.query_params.get('hub_id')
        employee_id = self.request.query_params.get('employee_id')
        date = self.request.query_params.get('date')
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')

        if hub_id:
            queryset = queryset.filter(employee__hub_id=hub_id)
        if employee_id and is_admin_or_hr(self.request.user):
            queryset = queryset.filter(employee_id=employee_id)
        if date:
            queryset = queryset.filter(date=date)
        if start_date:
            queryset = queryset.filter(date__gte=start_date)
        if end_date:
            queryset = queryset.filter(date__lte=end_date)
        return queryset

    @action(detail=False, methods=['post'], url_path='bulk-import')
    def bulk_import(self, request):
        """High-speed bulk import for manual attendance records (Excel / CSV)."""
        if not is_admin_or_hr(request.user):
            raise PermissionDenied('Only Administrators or HR personnel can bulk-import attendance records.')
        payload = request.data
        records = payload.get('records', payload) if isinstance(payload, dict) else payload
        if not isinstance(records, list):
            return Response({'error': 'Expected an array of attendance records'}, status=status.HTTP_400_BAD_REQUEST)

        # 1 single DB query to cache all employees
        all_emps = Employee.objects.all().select_related('hub')
        emp_by_code = {}
        emp_by_name = {}
        emp_by_id = {}
        for emp in all_emps:
            emp_by_id[emp.id] = emp
            if emp.employee_id:
                emp_by_code[str(emp.employee_id).strip().upper()] = emp
            if emp.jtp_code:
                emp_by_code[str(emp.jtp_code).strip().upper()] = emp
            if emp.full_name:
                emp_by_name[str(emp.full_name).strip().lower()] = emp

        from django.utils.dateparse import parse_date, parse_datetime
        from datetime import time
        from django.db import transaction

        import zoneinfo
        try:
            manila_tz = zoneinfo.ZoneInfo('Asia/Manila')
        except Exception:
            manila_tz = timezone.get_current_timezone()

        def _parse_time_val(val, d):
            if not val or str(val).strip() in ('-', '', 'null', 'none', 'None'):
                return None
            val_str = str(val).strip()
            # If already full ISO string with timezone offset
            dt = parse_datetime(val_str)
            if dt:
                if timezone.is_naive(dt):
                    return timezone.make_aware(dt, timezone=manila_tz)
                return dt
            for fmt in ('%I:%M %p', '%I:%M:%S %p', '%I:%M%p', '%I:%M:%S%p', '%H:%M', '%H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %I:%M %p'):
                try:
                    parsed_t = datetime.strptime(val_str, fmt)
                    comb = datetime.combine(d, parsed_t.time())
                    return timezone.make_aware(comb, timezone=manila_tz)
                except Exception:
                    continue
            return None

        parsed_rows = []
        target_dates = set()
        matched_emp_ids = set()
        failed_count = 0

        for item in records:
            code = str(item.get('jtp_code') or item.get('employee_id') or item.get('id_code') or item.get('code') or '').strip().upper()
            name = str(item.get('employee_name') or item.get('name') or item.get('employee') or '').strip().lower()
            emp_id = item.get('employee')

            emp = None
            if code and code in emp_by_code:
                emp = emp_by_code[code]
            elif emp_id and int(emp_id) in emp_by_id:
                emp = emp_by_id[int(emp_id)]
            elif name and name in emp_by_name:
                emp = emp_by_name[name]

            if not emp:
                failed_count += 1
                continue

            raw_date = str(item.get('date') or '').strip()
            att_date = None
            if raw_date:
                try:
                    att_date = parse_date(raw_date)
                except Exception:
                    pass
            if not att_date:
                att_date = timezone.localdate()

            target_dates.add(att_date)
            matched_emp_ids.add(emp.id)

            raw_in = item.get('clock_in_time') or item.get('time_in') or item.get('time_in_time')
            raw_out = item.get('clock_out_time') or item.get('time_out') or item.get('time_out_time')
            clock_in = _parse_time_val(raw_in, att_date)
            clock_out = _parse_time_val(raw_out, att_date)

            raw_photo = str(item.get('photo') or item.get('photo_url') or item.get('image') or item.get('image_url') or '').strip()
            if raw_photo.lower() in ('no photo', '-', 'none', 'null', 'n/a'):
                raw_photo = ''

            raw_status = str(item.get('status') or '').strip()
            if raw_status and raw_status.lower() in ('present', 'late', 'absent'):
                att_status = raw_status.capitalize()
            elif clock_in:
                manila_time = clock_in.astimezone(manila_tz).time()
                if manila_time >= time(9, 0):
                    att_status = 'Late'
                else:
                    att_status = 'Present'
            else:
                att_status = 'Absent'

            parsed_rows.append({
                'employee': emp,
                'date': att_date,
                'clock_in_time': clock_in,
                'clock_out_time': clock_out,
                'photo_url': raw_photo or None,
                'status': att_status,
            })

        # Fetch existing manual attendance records in 1 single query
        existing_recs = ManualAttendance.objects.filter(
            employee_id__in=matched_emp_ids,
            date__in=target_dates
        )
        existing_map = { (r.employee_id, r.date): r for r in existing_recs }

        to_create = []
        to_update = []

        for row in parsed_rows:
            key = (row['employee'].id, row['date'])
            if key in existing_map:
                obj = existing_map[key]
                obj.clock_in_time = row['clock_in_time']
                obj.clock_out_time = row['clock_out_time']
                obj.status = row['status']
                if row.get('photo_url'):
                    obj.photo_url = row['photo_url']
                obj.is_approved = True
                to_update.append(obj)
            else:
                to_create.append(ManualAttendance(
                    employee=row['employee'],
                    date=row['date'],
                    clock_in_time=row['clock_in_time'],
                    clock_out_time=row['clock_out_time'],
                    photo_url=row.get('photo_url'),
                    status=row['status'],
                    is_approved=True
                ))

        created_count = 0
        updated_count = 0

        with transaction.atomic():
            if to_create:
                ManualAttendance.objects.bulk_create(to_create, ignore_conflicts=True)
                created_count = len(to_create)
            if to_update:
                ManualAttendance.objects.bulk_update(
                    to_update,
                    ['clock_in_time', 'clock_out_time', 'status', 'photo_url', 'is_approved'],
                    batch_size=200
                )
                updated_count = len(to_update)

        return Response({
            'success': True,
            'message': f'Manual import completed. {created_count} created, {updated_count} updated.',
            'created_count': created_count,
            'updated_count': updated_count,
            'failed_count': failed_count,
            'total_processed': len(parsed_rows),
        }, status=status.HTTP_200_OK)



    @action(detail=True, methods=['post'], parser_classes=[MultiPartParser, FormParser], url_path='upload-photo')
    def upload_photo(self, request, pk=None):
        """Upload clock-in photo for manual attendance record."""
        try:
            record = self.get_object()
            img_file = request.FILES.get('clock_in_image') or request.FILES.get('image') or request.FILES.get('photo')
            if not img_file:
                return Response({'error': 'No image file provided'}, status=status.HTTP_400_BAD_REQUEST)
            record.clock_in_image = img_file
            record.save()
            serializer = ManualAttendanceSerializer(record, context={'request': request})
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)


class LeaveRequestViewSet(viewsets.ModelViewSet):
    queryset = LeaveRequest.objects.all()
    serializer_class = LeaveRequestSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = (
            LeaveRequest.objects.all()
            .select_related('employee', 'employee__hub', 'reviewed_by')
            .prefetch_related(
                Prefetch(
                    'attachments__saved_images',
                    queryset=SavedImage.objects.filter(image_type='leave_attachment').only(
                        'id', 'image_type', 'original_filename', 'leave_attachment_id'
                    ),
                )
            )
            .order_by('-created_at')
        )
        user = self.request.user
        status = self.request.query_params.get('status')
        employee_id = self.request.query_params.get('employee_id')
        hub_id = self.request.query_params.get('hub_id')

        if status:
            qs = qs.filter(status=status)

        actor = getattr(user, 'employee', None)
        if actor is None and user.is_authenticated:
            actor = Employee.objects.filter(user=user).only('id', 'role', 'hub_id').first()

        is_plain_employee = actor and getattr(actor, 'role', '').lower() == 'employee'

        if is_plain_employee:
            qs = qs.filter(employee=actor)
        else:
            if actor and getattr(actor, 'role', '').lower() == 'hr':
                qs = qs.exclude(employee__role__iexact='admin')
            if employee_id:
                qs = qs.filter(employee_id=employee_id)
            if hub_id:
                qs = qs.filter(employee__hub_id=hub_id)

        return qs

    def perform_create(self, serializer):
        # Employee submits their own leave request; restrict via employee.user mapping
        user = self.request.user
        try:
            emp = Employee.objects.get(user=user)
        except Employee.DoesNotExist:
            emp = None

        # Save leave request, then persist any uploaded files as LeaveAttachment
        if emp:
            instance = serializer.save(employee=emp)
        else:
            instance = serializer.save()

        # Handle uploaded files under key 'attachments' (frontend sends multiple files with this key)
        try:
            files = self.request.FILES.getlist('attachments') if hasattr(self.request.FILES, 'getlist') else []
            from .models import LeaveAttachment
            for f in files:
                # Avoid creating duplicate attachments for the same leave request
                try:
                    basename = os.path.basename(f.name)
                except Exception:
                    basename = getattr(f, 'name', None) or None

                # If an attachment with the same basename already exists for this request, skip it
                if basename:
                    existing = LeaveAttachment.objects.filter(leave_request=instance, file__icontains=basename).first()
                    if existing:
                        continue

                # create LeaveAttachment pointing to this leave request
                att = LeaveAttachment.objects.create(leave_request=instance, file=f)
                try:
                    # persist permanently in SavedImage, but avoid duplicate SavedImage entries
                    existing_saved = SavedImage.objects.filter(employee=instance.employee, image__icontains=att.file.name, leave_attachment__leave_request=instance).first()
                    if existing_saved:
                        continue

                    SavedImage.objects.create(
                        employee=instance.employee,
                        image=att.file,
                        image_type='leave_attachment',
                        leave_attachment=att,
                        description=f'Leave attachment for request {instance.id}'
                    )
                except Exception as e:
                    print('Failed to create SavedImage for leave attachment:', e)
        except Exception as e:
            # don't fail the request if attachments saving has issues; log for debugging
            print('Failed to save leave attachments:', e)

        if emp:
            ActivityLog.objects.create(
                user=user,
                employee=emp,
                role=emp.role,
                action='submit_leave_request',
                details=f'Submitted leave request id={instance.id}',
                ip_address=_client_ip(self.request),
            )

    @action(detail=True, methods=['patch'])
    def approve(self, request, pk=None):
        if not is_admin_or_hr(request.user):
            raise PermissionDenied('Only Administrators or HR personnel can approve leave requests.')
        instance = self.get_object()
        instance.status = 'approved'
        # allow admin to include an optional note when approving
        instance.notes = request.data.get('notes', instance.notes)
        instance.reviewed_by = request.user
        instance.reviewed_at = timezone.now()
        instance.save()
        ActivityLog.objects.create(
            user=request.user,
            employee=instance.employee,
            role=_request_actor_role(request),
            action='approve_request',
            details=f'Approved leave request id={instance.id} for {instance.employee.full_name}',
            ip_address=_client_ip(request),
        )
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=['patch'])
    def reject(self, request, pk=None):
        if not is_admin_or_hr(request.user):
            raise PermissionDenied('Only Administrators or HR personnel can reject leave requests.')
        instance = self.get_object()
        instance.status = 'rejected'
        instance.notes = request.data.get('notes', instance.notes)
        instance.reviewed_by = request.user
        instance.reviewed_at = timezone.now()
        instance.save()
        ActivityLog.objects.create(
            user=request.user,
            employee=instance.employee,
            role=_request_actor_role(request),
            action='reject_request',
            details=f'Rejected leave request id={instance.id} for {instance.employee.full_name}',
            ip_address=_client_ip(request),
        )
        return Response(self.get_serializer(instance).data)

    @action(detail=False, methods=['delete'])
    def clear_all(self, request):
        """Delete all records in the current queryset (Admin only)"""
        if not is_admin_user(request.user):
            raise PermissionDenied('Only Administrators can clear all leave requests.')
        queryset = self.get_queryset()
        count = queryset.count()
        queryset.delete()
        
        # Log this destructive action
        ActivityLog.objects.create(
            user=request.user,
            action='clear_all_leave_requests',
            details=f'Cleared {count} leave requests',
            ip_address=_client_ip(request)
        )
        return Response({'message': f'Successfully cleared {count} leave requests'}, status=status.HTTP_200_OK)


class EditRequestViewSet(viewsets.ModelViewSet):
    """ViewSet for edit requests with approval logic"""
    queryset = EditRequest.objects.all()
    serializer_class = EditRequestSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    
    def get_queryset(self):
        queryset = (
            EditRequest.objects.all()
            .select_related('employee', 'employee__hub', 'reviewed_by')
            .prefetch_related(
                Prefetch(
                    'saved_images',
                    queryset=SavedImage.objects.filter(image_type='edit_request').only('id', 'image_type', 'edit_request_id'),
                )
            )
            .order_by('-created_at')
        )
        status = self.request.query_params.get('status')
        if status:
            queryset = queryset.filter(status=status)
            
        employee_id = self.request.query_params.get('employee_id')
        hub_id = self.request.query_params.get('hub_id')
        user = self.request.user

        # Staff/Superusers see everything
        if user.is_staff or user.is_superuser:
            if employee_id:
                queryset = queryset.filter(employee_id=employee_id)
            if hub_id:
                queryset = queryset.filter(employee__hub_id=hub_id)
            return queryset

        # For regular employees/HR, filter based on their own profile
        actor = getattr(user, 'employee', None)
        if actor is None:
            return EditRequest.objects.none()

        is_hr = getattr(actor, 'role', '').lower() == 'hr'
        is_admin_role = getattr(actor, 'role', '').lower() == 'admin' # Application-level Admin role
        
        if is_admin_role:
            # App-level Admin sees all
            pass 
        elif is_hr:
            # HR sees everyone except Admins
            queryset = queryset.exclude(employee__role__iexact='admin')
        else:
            # Regular employee sees only their own
            queryset = queryset.filter(employee=actor)

        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)
        if hub_id:
            queryset = queryset.filter(employee__hub_id=hub_id)
            
        return queryset
    
    def create(self, request, *args, **kwargs):
        # Accept multipart/form-data: requested_data may be a JSON string
        requested_data = request.data.get('requested_data', '{}')
        try:
            if isinstance(requested_data, str):
                requested_data = json.loads(requested_data)
        except Exception:
            requested_data = {}

        uploaded = request.FILES.get('uploaded_files')
        # Validate uploaded file (if present)
        if uploaded:
            MAX_SIZE = 5 * 1024 * 1024  # 5 MB
            if uploaded.size > MAX_SIZE:
                return Response({'error': 'Uploaded file is too large. Max 5MB.'}, status=status.HTTP_400_BAD_REQUEST)

            is_doc_upload = isinstance(requested_data, dict) and requested_data.get('document_upload')

            if is_doc_upload:
                # For document uploads, allow PDF, text/csv, images, Word, Excel, ZIP files, etc.
                allowed_types = [
                    'image/',
                    'application/pdf',
                    'text/',
                    'application/msword',
                    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                    'application/vnd.ms-excel',
                    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    'application/zip',
                    'application/x-zip-compressed',
                ]
                content_type = uploaded.content_type or ''
                if not any(content_type.startswith(p) for p in allowed_types):
                    return Response({'error': 'Invalid file type for document. Allowed formats: PDF, Images, Word, Excel, CSV, Text, ZIP.'}, status=status.HTTP_400_BAD_REQUEST)
            else:
                # Regular edit requests (profile pictures etc.) only allow images
                allowed_prefix = 'image/'
                if not (uploaded.content_type and uploaded.content_type.startswith(allowed_prefix)):
                    return Response({'error': 'Invalid file type. Only images are allowed.'}, status=status.HTTP_400_BAD_REQUEST)

        # Build serializer data. If we can determine the employee from request.user,
        # include it so the serializer doesn't reject the payload as missing `employee`.
        data = {'requested_data': requested_data}
        emp = None
        if getattr(request, 'user', None) and getattr(request.user, 'is_authenticated', False):
            emp = Employee.objects.filter(user_id=getattr(request.user, 'id', None)).first()

        if emp:
            data['employee'] = emp.id
        else:
            # If caller provided employee in the form/payload, accept it.
            if request.data.get('employee'):
                try:
                    data['employee'] = int(request.data.get('employee'))
                except Exception:
                    data['employee'] = request.data.get('employee')

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer, uploaded=uploaded)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer, uploaded=None):
        # Save using validated data for `employee` (provided in payload or set
        # by create()). Only attach uploaded file here to avoid accidentally
        # passing the wrong object for `employee`.
        if uploaded:
            instance = serializer.save(uploaded_files=uploaded)
        else:
            instance = serializer.save()
        try:
            ActivityLog.objects.create(
                user=self.request.user if self.request.user.is_authenticated else None,
                employee=instance.employee,
                role=instance.employee.role,
                action='submit_edit_request',
                details=f'Submitted edit request id={instance.id}',
                ip_address=_client_ip(self.request),
            )
        except Exception:
            pass

    @action(detail=True, methods=['patch'])
    def approve(self, request, pk=None):
        if not is_admin_or_hr(request.user):
            raise PermissionDenied('Only Administrators or HR personnel can approve leave requests.')
        instance = self.get_object()
        instance.status = 'approved'
        instance.reviewed_by = request.user
        instance.reviewed_at = timezone.now()
        instance.save()
        
        # Mapping for camelCase to snake_case fields (strictly whitelisted — blocks privilege escalation)
        FIELD_MAP = {
            'firstName': 'firstname', 'lastName': 'lastname', 'middleInitial': 'middle_initial',
            'placeOfBirth': 'place_of_birth', 'dateOfBirth': 'date_of_birth', 'maritalStatus': 'marital_status',
            'email': 'email_address', 'phone': 'phone_number',
            'region': 'region', 'province': 'province', 'cityMunicipality': 'city_municipality',
            'barangay': 'barangay', 'zipCode': 'zip_code',
            'emergencyContactName': 'emergency_contact_name', 'emergencyContactPhone': 'emergency_contact_phone',
        }
        
        try:
            requested_data = instance.requested_data or {}

            # Check if this is a document upload request
            if requested_data.get('document_upload') and instance.uploaded_files:
                # Create an EmployeeDocument from the uploaded file
                doc = EmployeeDocument(
                    employee=instance.employee,
                    file=instance.uploaded_files,
                    document_type='other',
                )
                doc.save()
            else:
                # 1. Handle Profile Picture Update
                if instance.uploaded_files:
                    # Read bytes directly from the file to ensure they land in DB
                    image_bytes = None
                    try:
                        instance.uploaded_files.seek(0)
                        image_bytes = instance.uploaded_files.read()
                        instance.uploaded_files.seek(0)
                    except Exception as e:
                        print(f"Warning: Could not read bytes for approved edit request image: {e}")

                    # Save to SavedImage as 'profile' type for permanent storage
                    saved_image = SavedImage(
                        employee=instance.employee,
                        image=instance.uploaded_files,
                        image_type='profile',
                        edit_request=instance,
                        is_approved=True,
                        description=f'Profile picture update from Request #{instance.id}'
                    )
                    if image_bytes:
                        saved_image.image_data = image_bytes
                    saved_image.save()
                    
                    # Update employee's profile image to point to this new file
                    instance.employee.profile_image = instance.uploaded_files
                
                # 2. Apply requested_data fields (handling mapping)
                for field, value in requested_data.items():
                    if field in ('profile_image', 'document_upload', 'file_name'):
                        continue
                    
                    # Map camelCase to snake_case and enforce strict whitelist
                    target_field = FIELD_MAP.get(field, field)
                    if target_field not in ALLOWED_EDIT_REQUEST_FIELDS:
                        continue
                    
                    if hasattr(instance.employee, target_field):
                        # Handle empty strings for dates/emails
                        if value in ('', 'null', None):
                            value = None
                        setattr(instance.employee, target_field, value)
            
            instance.employee.save()
        except Exception as e:
            print(f"Error applying approved edit request: {str(e)}")
            pass
        
        ActivityLog.objects.create(
            user=request.user,
            employee=instance.employee,
            role=_request_actor_role(request),
            action='approve_request',
            details=f'Approved edit request id={instance.id} for {instance.employee.full_name}',
            ip_address=_client_ip(request),
        )
        
        serializer = self.get_serializer(instance)
        return Response(serializer.data)
    
    @action(detail=True, methods=['patch'])
    def reject(self, request, pk=None):
        if not is_admin_or_hr(request.user):
            raise PermissionDenied('Only Administrators or HR personnel can reject edit requests.')
        instance = self.get_object()
        notes = request.data.get('notes', '')
        instance.status = 'rejected'
        instance.notes = notes
        instance.reviewed_by = request.user
        instance.reviewed_at = timezone.now()
        instance.save()
        ActivityLog.objects.create(
            user=request.user,
            employee=instance.employee,
            role=_request_actor_role(request),
            action='reject_request',
            details=f'Rejected edit request id={instance.id} for {instance.employee.full_name}',
            ip_address=_client_ip(request),
        )
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=False, methods=['delete'])
    def clear_all(self, request):
        """Delete all records in the current queryset (Admin only)"""
        if not is_admin_user(request.user):
            raise PermissionDenied('Only Administrators can clear all edit requests.')
        queryset = self.get_queryset()
        count = queryset.count()
        queryset.delete()
        
        # Log this destructive action
        ActivityLog.objects.create(
            user=request.user,
            action='clear_all_edit_requests',
            details=f'Cleared {count} edit requests',
            ip_address=_client_ip(request)
        )
        return Response({'message': f'Successfully cleared {count} edit requests'}, status=status.HTTP_200_OK)

class EmployeeDocumentViewSet(viewsets.ModelViewSet):
    """ViewSet for employee documents/attachments"""
    queryset = EmployeeDocument.objects.all()
    serializer_class = EmployeeDocumentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = EmployeeDocument.objects.select_related('employee', 'employee__user').all()
        user = self.request.user
        employee_id = self.request.query_params.get('employee_id') or self.request.query_params.get('employee')

        emp = getattr(user, 'employee', None)
        role = (emp.role or '').lower() if emp else ''
        is_admin_or_hr = user.is_staff or user.is_superuser or role in ('admin', 'hr')

        if is_admin_or_hr:
            if employee_id:
                qs = qs.filter(employee_id=employee_id)
        else:
            if emp:
                qs = qs.filter(employee=emp)
            else:
                qs = qs.none()

        return qs

    def perform_create(self, serializer):
        user = self.request.user
        emp = getattr(user, 'employee', None)
        role = (emp.role or '').lower() if emp else ''
        is_admin_or_hr = user.is_staff or user.is_superuser or role in ('admin', 'hr')

        target_employee = None
        target_employee_id = self.request.data.get('employee') or self.request.data.get('employee_id')
        if target_employee_id and is_admin_or_hr:
            try:
                target_employee = Employee.objects.get(id=target_employee_id)
            except Employee.DoesNotExist:
                pass

        if not target_employee:
            target_employee = emp

        if not target_employee:
            raise PermissionDenied('Employee not specified or not found.')

        file_obj = self.request.FILES.get('file')
        file_name = self.request.data.get('file_name') or (file_obj.name if file_obj else '')
        document_type = self.request.data.get('document_type') or 'other'

        serializer.save(
            employee=target_employee,
            file_name=file_name,
            document_type=document_type
        )

    def perform_destroy(self, instance):
        user = self.request.user
        emp = getattr(user, 'employee', None)
        role = (emp.role or '').lower() if emp else ''
        is_admin_or_hr = user.is_staff or user.is_superuser or role in ('admin', 'hr')

        if not is_admin_or_hr:
            if not emp or instance.employee_id != emp.id:
                raise PermissionDenied('You can only delete your own documents.')
        super().perform_destroy(instance)

class PayrollViewSet(viewsets.ModelViewSet):
    """ViewSet for payroll

    Harden create/update payloads for JSON NOT NULL constraints.

    This UI uses PATCH for editing, but some clients may accidentally send a POST.
    If a POST happens, we must still guarantee `deduction_details` is non-null.
    """
    """
    We harden create/update payloads so NOT NULL JSON fields don't raise IntegrityError.
    

    Note:
    - Some clients may POST partial payloads.
    - `deduction_details` must never be null for NOT NULL DB constraint.
    - We enforce default values on create to avoid 500 IntegrityError.


    Note: Payslip management UI expects to always list employees for the selected hub,
    even if they don't have a Payroll record yet. So we return a merged queryset:
    - existing Payroll rows
    - missing employees for the hub with net_pay=0 and status='draft'
    """
    queryset = Payroll.objects.all().order_by('-period_end')
    serializer_class = PayrollSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        # Read filters
        hub = self.request.query_params.get('hub')
        status_filter = self.request.query_params.get('status')
        period_start = self.request.query_params.get('period_start')
        period_end = self.request.query_params.get('period_end')
        search = self.request.query_params.get('search')
        employee_id = self.request.query_params.get('employee_id')
        year = self.request.query_params.get('year')

        # Existing payroll rows
        queryset = Payroll.objects.exclude(
            employee__role__in=['Admin', 'HR']
        ).select_related(
            'employee', 'employee__hub'
        ).prefetch_related(
            Prefetch('employee__saved_images', queryset=SavedImage.objects.only('id', 'image_type', 'employee_id', 'description'))
        ).order_by('-period_end')
        queryset = apply_hr_hub_filter(queryset, self.request.user, hub_field='employee__hub')

        # Strict RBAC: regular Employees can only see their own payroll records.
        if is_regular_employee(self.request.user):
            return queryset.filter(employee__user=self.request.user)

        if getattr(self, 'action', None) != 'list':
            return queryset

        if hub:
            queryset = queryset.filter(employee__hub__name=hub)

        if period_start and period_end:
            queryset = queryset.filter(period_start=period_start, period_end=period_end)
        elif period_start:
            queryset = queryset.filter(period_start=period_start)
        elif period_end:
            queryset = queryset.filter(period_end=period_end)
        elif year and year != 'All':
            # Fallback: if only year provided, filter by period_end year
            queryset = queryset.filter(period_end__year=year)

        if status_filter and status_filter != 'All':
            queryset = queryset.filter(status=status_filter)

        if search:
            queryset = queryset.filter(
                models.Q(employee__firstname__icontains=search) |
                models.Q(employee__lastname__icontains=search)
            )

        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)

        # Build list of employees for the hub (or HR-managed hubs)
        employees_qs = Employee.objects.exclude(
            role__in=['Admin', 'HR']
        ).select_related('hub').prefetch_related(
            Prefetch('saved_images', queryset=SavedImage.objects.only('id', 'image_type', 'employee_id', 'description'))
        )
        employees_qs = apply_hr_hub_filter(employees_qs, self.request.user, hub_field='hub')
        if hub:
            employees_qs = employees_qs.filter(hub__name=hub)

        if employee_id:
            # If UI passes employee_id, restrict to it
            try:
                employees_qs = employees_qs.filter(id=int(employee_id))
            except (ValueError, TypeError):
                pass

        if search:
            employees_qs = employees_qs.filter(
                models.Q(firstname__icontains=search) |
                models.Q(lastname__icontains=search)
            )

        employees = list(employees_qs)
        payroll_by_employee_id = {p.employee_id: p for p in queryset}
        
        # Only add missing employees as drafts if the user isn't strictly filtering for another status
        if status_filter and status_filter.lower() not in ['all', 'draft']:
            missing_employees = []
        else:
            missing_employees = [e for e in employees if e.id not in payroll_by_employee_id]

        # Determine date range for placeholders
        from datetime import date as _date
        from decimal import Decimal
        try:
            if period_start and period_end:
                start_date = _date.fromisoformat(period_start)
                end_date = _date.fromisoformat(period_end)
            elif period_start:
                start_date = _date.fromisoformat(period_start)
                end_date = start_date
            elif period_end:
                end_date = _date.fromisoformat(period_end)
                start_date = end_date
            else:
                start_date = _date.today()
                end_date = _date.today()
        except Exception:
            start_date = _date.today()
            end_date = _date.today()

        # --- PERFORMANCE OPTIMIZATION ---
        # Instead of running 1 Attendance query + 1 LeaveRequest query per missing employee (N+1),
        # batch-load ALL attendance and leave records for all missing employees in just 2 queries.
        placeholders = []
        if missing_employees:
            missing_ids = [e.id for e in missing_employees]
            cumulative_start = _date(end_date.year, end_date.month, 1)

            # Single batch query for all attendance records
            all_attendance = Attendance.objects.filter(
                employee_id__in=missing_ids,
                date__gte=cumulative_start,
                date__lte=end_date,
            ).values_list('employee_id', 'clock_in_time', 'clock_out_time', 'date')

            # Group attendance by employee_id
            from collections import defaultdict
            att_by_emp = defaultdict(list)
            for emp_id, ci, co, d in all_attendance:
                att_by_emp[emp_id].append((ci, co, d))

            # Single batch query for all approved leave requests
            all_leaves = LeaveRequest.objects.filter(
                employee_id__in=missing_ids,
                status='approved',
            ).values_list('employee_id', 'start_date', 'end_date')

            leave_by_emp = defaultdict(list)
            for emp_id, ls, le in all_leaves:
                leave_by_emp[emp_id].append((ls, le))

            def count_weekdays(s, e):
                days = 0
                cur = s
                while cur <= e:
                    if cur.weekday() < 5:
                        days += 1
                    cur += timedelta(days=1)
                return days

            working_days = count_weekdays(cumulative_start, end_date)

            LATE_HOUR = 10
            STANDARD_DAY_HOURS = 8

            for emp in missing_employees:
                ph = type('_PayrollPlaceholder', (), {})()
                ph.id = None
                ph.employee = emp
                ph.employee_id = emp.id
                ph.period_start = start_date
                ph.period_end = end_date
                ph.standard_pay = Decimal('0')
                ph.basic_salary = Decimal('0')
                ph.overtime_pay = Decimal('0')
                ph.night_differential = Decimal('0')
                ph.ndot = Decimal('0')
                ph.rest_day = Decimal('0')
                ph.rest_day_ot = Decimal('0')
                ph.rest_day_nd = Decimal('0')
                ph.rest_day_ndot = Decimal('0')
                ph.special_holiday = Decimal('0')
                ph.special_holiday_ot = Decimal('0')
                ph.special_holiday_nd = Decimal('0')
                ph.special_holiday_ndot = Decimal('0')
                ph.legal_holiday = Decimal('0')
                ph.legal_holiday_ot = Decimal('0')
                ph.legal_holiday_nd = Decimal('0')
                ph.legal_holiday_ndot = Decimal('0')
                ph.legal_holiday_rd = Decimal('0')
                ph.legal_holiday_rdot = Decimal('0')
                ph.legal_holiday_rdnd = Decimal('0')
                ph.legal_holiday_rdndot = Decimal('0')
                ph.incentives = Decimal('0')
                ph.adjustment = Decimal('0')
                ph.gas = Decimal('0')
                ph.load = Decimal('0')
                ph.other_allowance = Decimal('0')
                ph.rewards_adjustments = Decimal('0')
                ph.kpi = Decimal('0')
                ph.allowances = Decimal('0')
                ph.late = Decimal('0')
                ph.id_deduction = Decimal('0')
                ph.uniform = Decimal('0')
                ph.insurance = Decimal('0')
                ph.surety_bond = Decimal('0')
                ph.convenience_fee = Decimal('0')
                ph.general_deduction = Decimal('0')
                ph.deduction_details = {}
                ph.sss_deduction = Decimal('0')
                ph.philhealth_deduction = Decimal('0')
                ph.pagibig_deduction = Decimal('0')
                ph.net_pay = Decimal('0')
                ph.status = 'draft'
                ph.payslip_image = None
                ph.created_at = timezone.now()
                ph.updated_at = timezone.now()

                # Compute attendance stats from pre-loaded data (no extra DB queries)
                try:
                    total_seconds = 0.0
                    overtime_seconds = 0.0
                    late_count = 0
                    present_days = set()
                    for ci, co, d in att_by_emp.get(emp.id, []):
                        if ci and co:
                            diff = (co - ci).total_seconds()
                            if diff > 0:
                                total_seconds += diff
                                hours = diff / 3600.0
                                if hours > STANDARD_DAY_HOURS:
                                    overtime_seconds += (hours - STANDARD_DAY_HOURS) * 3600.0
                        if ci and getattr(ci, 'hour', None) is not None:
                            if ci.hour >= LATE_HOUR:
                                late_count += 1
                        if ci:
                            present_days.add(d)

                    ph.total_hours = Decimal(str(round(total_seconds / 3600.0, 2)))
                    ph.overtime_hours = Decimal(str(round(overtime_seconds / 3600.0, 2)))
                    ph.lates = late_count

                    leave_days = 0
                    for ls, le in leave_by_emp.get(emp.id, []):
                        overlap_start = max(ls, cumulative_start)
                        overlap_end = min(le, end_date)
                        if overlap_start <= overlap_end:
                            leave_days += count_weekdays(overlap_start, overlap_end)

                    ph.absences = max(0, working_days - len(present_days) - leave_days)
                except Exception:
                    ph.total_hours = Decimal('0')
                    ph.overtime_hours = Decimal('0')
                    ph.lates = 0
                    ph.absences = 0

                placeholders.append(ph)

        results = list(queryset) + placeholders
        return results

    def perform_create(self, serializer):
        """Compute attendance, government deductions, and net_pay before persisting a new Payroll."""
        _require_hr_permission(self.request, 'can_edit_payslip', 'You do not have permission to process or create payslips.')
        try:
            emp = serializer.validated_data.get('employee')
            period_start = serializer.validated_data.get('period_start')
            period_end = serializer.validated_data.get('period_end')
            
            # List of all numeric fields to extract
            fields_to_extract = [
                'standard_pay', 'basic_salary', 'night_differential', 'ndot',
                'rest_day', 'rest_day_ot', 'rest_day_nd', 'rest_day_ndot',
                'special_holiday', 'special_holiday_ot', 'special_holiday_nd', 'special_holiday_ndot',
                'legal_holiday', 'legal_holiday_ot', 'legal_holiday_nd', 'legal_holiday_ndot',
                'legal_holiday_rd', 'legal_holiday_rdot', 'legal_holiday_rdnd', 'legal_holiday_rdndot',
                'incentives', 'adjustment', 'gas', 'load', 'other_allowance', 'rewards_adjustments', 'kpi', 'allowances',
                'late', 'id_deduction', 'uniform', 'insurance', 'surety_bond', 'convenience_fee', 'general_deduction'
            ]
            summary_kwargs = {}
            for field in fields_to_extract:
                val = serializer.validated_data.get(field, 0)
                summary_kwargs[field] = float(val or 0)
            
            deduction_details = serializer.validated_data.get('deduction_details', {}) or {}

            # Use compute helper to calculate derived fields
            summary = compute_payroll_summary(emp, period_start, period_end, deduction_details=deduction_details, **summary_kwargs)

            # Populate computed fields into validated_data so serializer.save() persists them
            serializer.validated_data['total_hours'] = summary.get('total_hours', 0)
            serializer.validated_data['overtime_hours'] = summary.get('overtime_hours', 0)
            serializer.validated_data['lates'] = summary.get('lates', 0)
            serializer.validated_data['absences'] = summary.get('absences', 0)
            # Allow percent overrides from payload; if provided, compute gov deductions using overrides
            total_earnings = float(summary.get('total_earnings', 0))
            # Allow percent overrides from either validated_data or raw request payload
            sss_pct = serializer.validated_data.get('sss_percent') if 'sss_percent' in serializer.validated_data else (self.request.data.get('sss_percent') or None)
            phil_pct = serializer.validated_data.get('philhealth_percent') if 'philhealth_percent' in serializer.validated_data else (self.request.data.get('philhealth_percent') or None)
            pagibig_pct = serializer.validated_data.get('pagibig_percent') if 'pagibig_percent' in serializer.validated_data else (self.request.data.get('pagibig_percent') or None)

            if sss_pct is not None or phil_pct is not None or pagibig_pct is not None:
                # Use provided percents when present (treat None or 0 as no-override)
                try:
                    sss_amt = float(total_earnings * (float(sss_pct or 0) / 100.0))
                    phil_amt = float(total_earnings * (float(phil_pct or 0) / 100.0))
                    pagibig_amt = float(total_earnings * (float(pagibig_pct or 0) / 100.0))
                except Exception:
                    sss_amt = summary.get('sss_deduction', 0)
                    phil_amt = summary.get('philhealth_deduction', 0)
                    pagibig_amt = summary.get('pagibig_deduction', 0)
            else:
                sss_amt = summary.get('sss_deduction', 0)
                phil_amt = summary.get('philhealth_deduction', 0)
                pagibig_amt = summary.get('pagibig_deduction', 0)

            serializer.validated_data['sss_deduction'] = sss_amt
            serializer.validated_data['philhealth_deduction'] = phil_amt
            serializer.validated_data['pagibig_deduction'] = pagibig_amt

            # Persist any percent overrides (ensure numeric or zero)
            if sss_pct is not None:
                serializer.validated_data['sss_percent'] = float(sss_pct or 0)
            if phil_pct is not None:
                serializer.validated_data['philhealth_percent'] = float(phil_pct or 0)
            if pagibig_pct is not None:
                serializer.validated_data['pagibig_percent'] = float(pagibig_pct or 0)

            # Recompute net_pay using final deduction values
            serializer.validated_data['net_pay'] = summary.get('net_pay', 0)
        except Exception:
            # If computing fails, fall back to serializer defaults and allow model.save() to compute net_pay
            pass

        return serializer.save()

    def perform_update(self, serializer):
        """When updating a Payroll, recompute derived fields from the newest values and persist them."""
        _require_hr_permission(self.request, 'can_edit_payslip', 'You do not have permission to edit or process payslips.')
        old_status = getattr(serializer.instance, 'status', None)

        # Prevent HR users from modifying a payslip that is already approved.
        try:
            actor_role = _request_actor_role(self.request)
            if str(old_status or '').lower() == 'approved' and str(actor_role or '').lower() == 'hr':
                raise PermissionDenied('Approved payslip cannot be modified by HR')
        except PermissionDenied:
            raise
        except Exception:
            # If role determination fails, be conservative and allow superusers only
            if not (self.request.user.is_superuser or self.request.user.is_staff):
                raise PermissionDenied('Not authorized to modify this payslip')
        try:
            # Determine effective values (use existing instance values for missing fields)
            instance = serializer.instance
            emp = serializer.validated_data.get('employee', instance.employee)
            period_start = serializer.validated_data.get('period_start', instance.period_start)
            period_end = serializer.validated_data.get('period_end', instance.period_end)
            
            # List of all numeric fields to extract
            fields_to_extract = [
                'standard_pay', 'basic_salary', 'night_differential', 'ndot',
                'rest_day', 'rest_day_ot', 'rest_day_nd', 'rest_day_ndot',
                'special_holiday', 'special_holiday_ot', 'special_holiday_nd', 'special_holiday_ndot',
                'legal_holiday', 'legal_holiday_ot', 'legal_holiday_nd', 'legal_holiday_ndot',
                'legal_holiday_rd', 'legal_holiday_rdot', 'legal_holiday_rdnd', 'legal_holiday_rdndot',
                'incentives', 'adjustment', 'gas', 'load', 'other_allowance', 'rewards_adjustments', 'kpi', 'allowances',
                'late', 'id_deduction', 'uniform', 'insurance', 'surety_bond', 'convenience_fee', 'general_deduction'
            ]
            summary_kwargs = {}
            for field in fields_to_extract:
                val = serializer.validated_data.get(field)
                if val is None:
                    val = getattr(instance, field, 0)
                summary_kwargs[field] = float(val or 0)

            deduction_details = serializer.validated_data.get('deduction_details', instance.deduction_details) or {}

            summary = compute_payroll_summary(emp, period_start, period_end, deduction_details=deduction_details, **summary_kwargs)

            serializer.validated_data['total_hours'] = summary.get('total_hours', getattr(instance, 'total_hours', 0))
            serializer.validated_data['overtime_hours'] = summary.get('overtime_hours', getattr(instance, 'overtime_hours', 0))
            serializer.validated_data['lates'] = summary.get('lates', getattr(instance, 'lates', 0))
            serializer.validated_data['absences'] = summary.get('absences', getattr(instance, 'absences', 0))

            total_earnings = float(summary.get('total_earnings', 0))
            # For updates allow override via payload or validated_data; fall back to instance values
            sss_pct = serializer.validated_data.get('sss_percent') if 'sss_percent' in serializer.validated_data else (self.request.data.get('sss_percent') or getattr(instance, 'sss_percent', None))
            phil_pct = serializer.validated_data.get('philhealth_percent') if 'philhealth_percent' in serializer.validated_data else (self.request.data.get('philhealth_percent') or getattr(instance, 'philhealth_percent', None))
            pagibig_pct = serializer.validated_data.get('pagibig_percent') if 'pagibig_percent' in serializer.validated_data else (self.request.data.get('pagibig_percent') or getattr(instance, 'pagibig_percent', None))

            if sss_pct is not None or phil_pct is not None or pagibig_pct is not None:
                try:
                    sss_amt = float(total_earnings * (float(sss_pct or 0) / 100.0))
                    phil_amt = float(total_earnings * (float(phil_pct or 0) / 100.0))
                    pagibig_amt = float(total_earnings * (float(pagibig_pct or 0) / 100.0))
                except Exception:
                    sss_amt = summary.get('sss_deduction', getattr(instance, 'sss_deduction', 0))
                    phil_amt = summary.get('philhealth_deduction', getattr(instance, 'philhealth_deduction', 0))
                    pagibig_amt = summary.get('pagibig_deduction', getattr(instance, 'pagibig_deduction', 0))
            else:
                sss_amt = summary.get('sss_deduction', getattr(instance, 'sss_deduction', 0))
                phil_amt = summary.get('philhealth_deduction', getattr(instance, 'philhealth_deduction', 0))
                pagibig_amt = summary.get('pagibig_deduction', getattr(instance, 'pagibig_deduction', 0))

            serializer.validated_data['sss_deduction'] = sss_amt
            serializer.validated_data['philhealth_deduction'] = phil_amt
            serializer.validated_data['pagibig_deduction'] = pagibig_amt

            if 'sss_percent' in serializer.validated_data:
                serializer.validated_data['sss_percent'] = float(serializer.validated_data.get('sss_percent') or 0)
            if 'philhealth_percent' in serializer.validated_data:
                serializer.validated_data['philhealth_percent'] = float(serializer.validated_data.get('philhealth_percent') or 0)
            if 'pagibig_percent' in serializer.validated_data:
                serializer.validated_data['pagibig_percent'] = float(serializer.validated_data.get('pagibig_percent') or 0)

            # net_pay: recompute conservatively
            serializer.validated_data['net_pay'] = summary.get('net_pay', 0)
        except Exception:
            pass

        saved = serializer.save()
        try:
            new_status = getattr(saved, 'status', None)
            emp = getattr(saved, 'employee', None)
            if emp and str(new_status).lower() == 'approved' and str(old_status or '').lower() != 'approved':
                ActivityLog.objects.create(
                    user=self.request.user,
                    employee=emp,
                    role=_request_actor_role(self.request),
                    action='approve_payslip',
                    details=f'Approved payslip payroll id={saved.id} period {saved.period_start}–{saved.period_end}',
                    ip_address=_client_ip(self.request),
                )
            elif emp:
                ActivityLog.objects.create(
                    user=self.request.user,
                    employee=emp,
                    role=_request_actor_role(self.request),
                    action='update_payslip',
                    details=f'Updated payroll id={saved.id} status={new_status}',
                    ip_address=_client_ip(self.request),
                )
        except Exception:
            pass

        return saved
        """Compute a payroll summary for an employee and period without persisting.

        Query params: employee_id, period_start (YYYY-MM-DD), period_end (YYYY-MM-DD)
        Optional: basic_salary, allowances, overtime_pay, incentives, deduction_details (json)
        """
    def perform_destroy(self, instance):
        _require_hr_permission(self.request, 'can_edit_payslip', 'You do not have permission to delete payslips.')
        instance.delete()


class PayrollSummaryView(APIView):
    """Compute a payroll summary for an employee and period without persisting."""
    permission_classes = [IsAuthenticated]

    def get(self, request):

        emp_id = request.query_params.get('employee_id')
        period_start = request.query_params.get('period_start')
        period_end = request.query_params.get('period_end')
        if not emp_id or not period_start or not period_end:
            return Response({'detail': 'employee_id, period_start and period_end are required'}, status=400)

        try:
            emp = Employee.objects.get(id=int(emp_id))
        except Employee.DoesNotExist:
            return Response({'detail': 'Employee not found'}, status=404)

        if is_regular_employee(request.user) and emp.user_id != request.user.id:
            raise PermissionDenied('You can only compute payroll summaries for your own account.')

        try:
            from datetime import date
            start = date.fromisoformat(period_start)
            end = date.fromisoformat(period_end)
        except Exception:
            return Response({'detail': 'Invalid period_start/period_end'}, status=400)

        try:
            standard_pay = float(request.query_params.get('standard_pay', 0))
            basic = float(request.query_params.get('basic_salary', 0))
            overtime_pay = float(request.query_params.get('overtime_pay', 0))
            night_differential = float(request.query_params.get('night_differential', 0))
            ndot = float(request.query_params.get('ndot', 0))
            rest_day = float(request.query_params.get('rest_day', 0))
            rest_day_ot = float(request.query_params.get('rest_day_ot', 0))
            rest_day_nd = float(request.query_params.get('rest_day_nd', 0))
            rest_day_ndot = float(request.query_params.get('rest_day_ndot', 0))
            special_holiday = float(request.query_params.get('special_holiday', 0))
            special_holiday_ot = float(request.query_params.get('special_holiday_ot', 0))
            special_holiday_nd = float(request.query_params.get('special_holiday_nd', 0))
            special_holiday_ndot = float(request.query_params.get('special_holiday_ndot', 0))
            legal_holiday = float(request.query_params.get('legal_holiday', 0))
            legal_holiday_ot = float(request.query_params.get('legal_holiday_ot', 0))
            legal_holiday_nd = float(request.query_params.get('legal_holiday_nd', 0))
            legal_holiday_ndot = float(request.query_params.get('legal_holiday_ndot', 0))
            legal_holiday_rd = float(request.query_params.get('legal_holiday_rd', 0))
            legal_holiday_rdot = float(request.query_params.get('legal_holiday_rdot', 0))
            legal_holiday_rdnd = float(request.query_params.get('legal_holiday_rdnd', 0))
            legal_holiday_rdndot = float(request.query_params.get('legal_holiday_rdndot', 0))
            incentives = float(request.query_params.get('incentives', 0))
            adjustment = float(request.query_params.get('adjustment', 0))
            gas = float(request.query_params.get('gas', 0))
            load = float(request.query_params.get('load', 0))
            other_allowance = float(request.query_params.get('other_allowance', 0))
            rewards_adjustments = float(request.query_params.get('rewards_adjustments', 0))
            kpi = float(request.query_params.get('kpi', 0))
            allowances = float(request.query_params.get('allowances', 0))

            late = float(request.query_params.get('late', 0))
            id_deduction = float(request.query_params.get('id_deduction', 0))
            uniform = float(request.query_params.get('uniform', 0))
            insurance = float(request.query_params.get('insurance', 0))
            surety_bond = float(request.query_params.get('surety_bond', 0))
            convenience_fee = float(request.query_params.get('convenience_fee', 0))
            general_deduction = float(request.query_params.get('general_deduction', 0))
        except Exception:
            standard_pay = basic = overtime_pay = night_differential = ndot = rest_day = rest_day_ot = rest_day_nd = rest_day_ndot = special_holiday = special_holiday_ot = special_holiday_nd = special_holiday_ndot = legal_holiday = legal_holiday_ot = legal_holiday_nd = legal_holiday_ndot = legal_holiday_rd = legal_holiday_rdot = legal_holiday_rdnd = legal_holiday_rdndot = incentives = adjustment = gas = load = other_allowance = rewards_adjustments = kpi = allowances = late = id_deduction = uniform = insurance = surety_bond = convenience_fee = general_deduction = 0.0

        dd = request.query_params.get('deduction_details')
        try:
            if dd:
                import json as _json
                dd_parsed = _json.loads(dd)
            else:
                dd_parsed = {}
        except Exception:
            dd_parsed = {}

        summary = compute_payroll_summary(emp, start, end,
                                          standard_pay=standard_pay, basic_salary=basic, overtime_pay=overtime_pay,
                                          night_differential=night_differential, ndot=ndot,
                                          rest_day=rest_day, rest_day_ot=rest_day_ot, rest_day_nd=rest_day_nd, rest_day_ndot=rest_day_ndot,
                                          special_holiday=special_holiday, special_holiday_ot=special_holiday_ot, special_holiday_nd=special_holiday_nd, special_holiday_ndot=special_holiday_ndot,
                                          legal_holiday=legal_holiday, legal_holiday_ot=legal_holiday_ot, legal_holiday_nd=legal_holiday_nd, legal_holiday_ndot=legal_holiday_ndot,
                                          legal_holiday_rd=legal_holiday_rd, legal_holiday_rdot=legal_holiday_rdot, legal_holiday_rdnd=legal_holiday_rdnd, legal_holiday_rdndot=legal_holiday_rdndot,
                                          incentives=incentives, adjustment=adjustment, gas=gas, load=load, other_allowance=other_allowance,
                                          rewards_adjustments=rewards_adjustments, kpi=kpi, allowances=allowances,
                                          late=late, id_deduction=id_deduction, uniform=uniform, insurance=insurance, surety_bond=surety_bond, convenience_fee=convenience_fee, general_deduction=general_deduction,
                                          deduction_details=dd_parsed)
        return Response(summary)


class LiveLocationViewSet(viewsets.ModelViewSet):
    """Live location tracking for currently online users only."""
    queryset = LiveLocation.objects.all().order_by('-timestamp')
    serializer_class = LiveLocationSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        threshold = timezone.now() - timedelta(minutes=5)
        qs = (
            LiveLocation.objects
            .filter(
                timestamp__gte=threshold,
                employee__is_active=True,
                latitude__gte=4.5,
                latitude__lte=21.5,
                longitude__gte=116.5,
                longitude__lte=127.0,
            )
            .exclude(employee__status__in=['Resign', 'Resigned', 'Blacklist', 'AWOL'])
            .select_related('employee', 'employee__hub', 'employee__user')
            .order_by('-timestamp')
        )
        if is_regular_employee(self.request.user):
            return qs.filter(employee__user=self.request.user)
        return apply_hr_hub_filter(qs, self.request.user, hub_field='employee__hub')

    def create(self, request, *args, **kwargs):
        emp = getattr(request.user, 'employee', None) or getattr(request.user, 'employee_profile', None)
        emp_id = request.data.get('employee')
        if not emp and not emp_id:
            # Admins or non-employee users don't have an employee record; return 200 OK cleanly without erroring
            return Response({'status': 'ignored', 'detail': 'No employee profile associated with account'}, status=status.HTTP_200_OK)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        emp = getattr(self.request.user, 'employee', None) or getattr(self.request.user, 'employee_profile', None)
        emp_target = serializer.validated_data.get('employee') or emp
        if emp_target:
            LiveLocation.objects.filter(employee=emp_target).delete()
            serializer.save(employee=emp_target)
        else:
            return

class LoginView(APIView):
    permission_classes = [AllowAny]
    
    # Track failed login attempts per user
    # Format: { username_key: { 'count': int, 'last_failed_time': datetime, 'cooldown_minutes': int } }
    failed_attempts = {}
    MAX_FAILED_ATTEMPTS = 5
    
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        username = serializer.validated_data.get('username')
        password = serializer.validated_data.get('password')
        
        if not username or not password:
            return Response({'error': 'Username and password are required'}, status=status.HTTP_400_BAD_REQUEST)

        # Single-query lookup for User + Employee + Hub + HRPermission + profile image
        user_qs = User.objects.select_related(
            'employee', 'employee__hub', 'employee__hr_permissions'
        ).prefetch_related(
            Prefetch(
                'employee__saved_images',
                queryset=SavedImage.objects.filter(image_type='profile').order_by('-id').only('id', 'image_type', 'employee_id'),
            )
        )
        account = user_qs.filter(username=username).first()
        if not account:
            account = user_qs.filter(email=username).first()

        if not account:
            return Response({'error': 'Account did not exist'}, status=status.HTTP_400_BAD_REQUEST)
        if not account.is_active:
            return Response({'error': 'Account is disabled. Contact administrator.'}, status=status.HTTP_403_FORBIDDEN)

        # Use canonical username as rate limit identifier
        tracking_key = account.username

        # Determine user role (only apply cooldowns to HR and Employee accounts, not Admin)
        try:
            employee = account.employee
        except Employee.DoesNotExist:
            employee = None

        is_target_role = True
        if employee is not None:
            if employee.role.lower() == 'admin':
                is_target_role = False
        elif account.is_superuser:
            is_target_role = False

        # Retrieve cooldown information if applicable
        attempt_info = self.failed_attempts.get(tracking_key, {
            'count': 0,
            'last_failed_time': None,
            'cooldown_minutes': 0
        })

        # Cooldown check
        if is_target_role and attempt_info['count'] >= self.MAX_FAILED_ATTEMPTS and attempt_info['last_failed_time']:
            now = timezone.now()
            cooldown_duration = timedelta(minutes=attempt_info['cooldown_minutes'])
            cooldown_end = attempt_info['last_failed_time'] + cooldown_duration
            if now < cooldown_end:
                remaining_seconds = int((cooldown_end - now).total_seconds())
                if remaining_seconds >= 60:
                    time_left = f"{remaining_seconds // 60}m {remaining_seconds % 60}s"
                else:
                    time_left = f"{remaining_seconds}s"
                return Response(
                    {'error': f'Too many failed attempts. Cooldown active. Please try again in {time_left}.'},
                    status=status.HTTP_403_FORBIDDEN
                )

        # Verify password directly on preloaded account (upgrades 720k -> 150k hash transparently)
        password_valid = account.check_password(password)
        client_ip = self.get_client_ip(request)

        if password_valid and account.is_active:
            user = account
            if employee is not None:
                role = employee.role
                # Check can_login restriction
                if not employee.can_login:
                    SecurityAlert.objects.create(
                        employee=employee,
                        alert_type='account_disabled',
                        severity='high',
                        message=f'{employee.full_name} attempted login while account is disabled.',
                        details={
                            'username': tracking_key,
                            'ip_address': client_ip,
                            'timestamp': str(timezone.now())
                        }
                    )
                    return Response(
                        {'error': 'Account has been disabled by administrator'},
                        status=status.HTTP_403_FORBIDDEN
                    )
            else:
                role = 'Admin' if user.is_superuser else 'HR' if user.is_staff else 'Employee'

            # Reset attempts on successful login
            if is_target_role:
                self.failed_attempts[tracking_key] = {
                    'count': 0,
                    'last_failed_time': None,
                    'cooldown_minutes': 0
                }

            location_label = resolve_activity_location(employee, client_ip, allow_network=True)
            ActivityLog.objects.create(
                user=user,
                employee=employee,
                role=role,
                action='login',
                details=f'{tracking_key} logged in successfully from {location_label}',
                ip_address=client_ip
            )

            refresh = RefreshToken.for_user(user)

            return Response({
                'role': role,
                'user': {
                    'id': user.id,
                    'username': user.username,
                    'role': role
                },
                'employee': EmployeeSerializer(employee, context={'request': request}).data if employee else None,
                'token': str(refresh.access_token),
                'refresh': str(refresh)
            })

        # Authentication failed (wrong password)
        failed_count = 0
        if is_target_role:
            attempt_info = self.failed_attempts.get(tracking_key, {
                'count': 0,
                'last_failed_time': None,
                'cooldown_minutes': 0
            })
            new_count = attempt_info['count'] + 1
            attempt_info['count'] = new_count
            attempt_info['last_failed_time'] = timezone.now()

            # Calculate cooldown: N=5 is 1 min; N=6 is 5 mins; N>=7 adds 5 mins per failure
            if new_count >= 5:
                if new_count == 5:
                    attempt_info['cooldown_minutes'] = 1
                else:
                    attempt_info['cooldown_minutes'] = 5 * (new_count - 5)

            self.failed_attempts[tracking_key] = attempt_info
            failed_count = new_count

        alert_type = 'failed_login'
        severity = 'low'
        if failed_count >= self.MAX_FAILED_ATTEMPTS:
            alert_type = 'multiple_attempts'
            severity = 'high'
            location_label = resolve_activity_location(employee, client_ip, allow_network=True)
            message = f'Multiple failed login attempts detected for {tracking_key} ({failed_count} attempts from {location_label})'
        else:
            message = f'Failed login attempt for {tracking_key}'

        SecurityAlert.objects.create(
            employee=employee,
            alert_type=alert_type,
            severity=severity,
            message=message,
            details={
                'username': tracking_key,
                'ip_address': client_ip,
                'failed_attempts': failed_count,
                'timestamp': str(timezone.now())
            }
        )

        if employee:
            ActivityLog.objects.create(
                employee=employee,
                role=employee.role,
                action='failed_login',
                details=f'Failed login attempt #{failed_count} for {tracking_key}',
                ip_address=client_ip
            )

        if failed_count >= self.MAX_FAILED_ATTEMPTS:
            cooldown_min = attempt_info['cooldown_minutes']
            error_msg = f'Too many failed login attempts. Cooldown of {cooldown_min}m activated.'
        else:
            error_msg = 'Password is incorrect'

        return Response({'error': error_msg}, status=status.HTTP_401_UNAUTHORIZED)

    def get_client_ip(self, request):
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            return x_forwarded_for.split(',')[0]
        return request.META.get('REMOTE_ADDR')


class CurrentUserView(APIView):
    """Return current authenticated user with employee data"""
    permission_classes = [IsAuthenticated]
    
    def get(self, request):
        user = request.user
        try:
            employee = (
                Employee.objects
                .select_related('hub', 'user', 'hr_permissions')
                .prefetch_related(
                    Prefetch(
                        'saved_images',
                        queryset=SavedImage.objects.filter(image_type='profile').order_by('-id').only('id', 'image_type', 'employee_id'),
                    )
                )
                .get(user=user)
            )
            role = employee.role
            employee_data = EmployeeSerializer(employee, context={'request': request}).data
        except Employee.DoesNotExist:
            employee = None
            role = 'Admin' if user.is_superuser else 'HR' if user.is_staff else 'Employee'
            employee_data = None
        
        return Response({
            'role': role,
            'user': {
                'id': user.id,
                'username': user.username,
                'role': role
            },
            'employee': employee_data,
        })

class EmployeeStatsView(APIView):
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        from django.core.cache import cache
        managed_hub_ids = get_managed_hub_ids(request.user)
        hub_key = 'all' if managed_hub_ids is None else ','.join(str(i) for i in sorted(managed_hub_ids))
        cache_key = f'employee_stats_{hub_key}'
        if request.query_params.get('refresh', '').lower() != 'true':
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached)

        qs = Employee.objects.all()
        if managed_hub_ids is not None:
            qs = qs.filter(hub_id__in=managed_hub_ids)
        agg = qs.aggregate(
            total=Count('id'),
            active=Count('id', filter=Q(status='Active')),
            resign=Count('id', filter=Q(status='Resign')),
            awol=Count('id', filter=Q(status='AWOL')),
            blacklist=Count('id', filter=Q(status='Blacklist')),
            fullTime=Count('id', filter=Q(employment_type='Full-time')),
            ocw=Count('id', filter=Q(employment_type='OCW')),
        )
        payload = {
            'total': agg['total'] or 0,
            'active': agg['active'] or 0,
            'resign': agg['resign'] or 0,
            'awol': agg['awol'] or 0,
            'blacklist': agg['blacklist'] or 0,
            'fullTime': agg['fullTime'] or 0,
            'ocw': agg['ocw'] or 0,
        }
        cache.set(cache_key, payload, timeout=60)
        return Response(payload)

@api_view(['POST'])
@permission_classes([IsAdminOrHR])
def toggle_account_status(request):
    _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to toggle account status.')
    user_id = request.data.get('user_id')
    if not user_id:
        return Response({"error": "user_id required"}, status=status.HTTP_400_BAD_REQUEST)
    
    # Convert user_id to integer if it's a string
    try:
        if isinstance(user_id, str):
            user_id = int(user_id)
    except (ValueError, TypeError):
        return Response({"error": "Invalid user_id format. Must be an integer."}, status=status.HTTP_400_BAD_REQUEST)
    
    try:
        employee = Employee.objects.select_related('user').get(id=user_id)
        user = employee.user
        
        if not user:
            return Response({"error": "User profile not found."}, status=status.HTTP_404_NOT_FOUND)

        if not is_admin_user(request.user) and (user.is_superuser or (employee.role or '').lower() == 'admin'):
            return Response({"error": "You cannot modify an Administrator account."}, status=status.HTTP_403_FORBIDDEN)

        user.is_active = not user.is_active
        user.save()
        return Response({"message": f"User {'enabled' if user.is_active else 'disabled'} successfully.", "is_active": user.is_active})
    except Employee.DoesNotExist:
        return Response({"error": "User not found."}, status=status.HTTP_404_NOT_FOUND)


@api_view(['POST'])
@permission_classes([AllowAny])
def login(request):
    username = request.data.get('username')
    password = request.data.get('password')
    user = authenticate(username=username, password=password)

    if user is None:
        return Response({"error": "Invalid credentials."}, status=status.HTTP_401_UNAUTHORIZED)

    if not user.is_active:
        return Response({"error": "Account is disabled. Contact administrator."}, status=status.HTTP_403_FORBIDDEN)

    # Get the associated employee
    try:
        employee = Employee.objects.get(user=user)
        employee_data = {
            'id': employee.id,
            'firstname': employee.firstname,
            'lastname': employee.lastname,
            'middle_initial': employee.middle_initial,
            'full_name': employee.full_name,
            'position': employee.position,
            'employment_type': employee.employment_type,
            'status': employee.status,
            'role': employee.role,
            'hub': employee.hub_id,
            'hub_name': employee.hub.name if employee.hub else None,
            'employee_id': employee.employee_id,
            'jtp_code': employee.jtp_code,
            'profile_image_url': employee.profile_image.url if employee.profile_image else None,
            'can_login': employee.can_login,
            'can_edit_info': employee.can_edit_info,
        }
    except Employee.DoesNotExist:
        return Response({"error": "Employee profile not found."}, status=status.HTTP_404_NOT_FOUND)

    refresh = RefreshToken.for_user(user)
    
    return Response({
        "token": str(refresh.access_token),
        "refresh": str(refresh),
        "user": {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "role": employee.role,
        },
        "employee": employee_data,
    })

@api_view(['POST'])
@permission_classes([IsAdminOrHR])
def approve_edit_request(request):
    request_id = request.data.get('request_id')
    if not request_id:
        return Response({"error": "request_id required"}, status=400)
    try:
        edit_request = EditRequest.objects.get(id=request_id)
        if edit_request.status != "approved":
            return Response({"error": "Edit request not approved."}, status=status.HTTP_400_BAD_REQUEST)
        
        employee = edit_request.employee
        if not employee:
            return Response({"error": "Employee not found."}, status=status.HTTP_404_NOT_FOUND)
        
        requested_data = edit_request.requested_data or {}
        for field, value in requested_data.items():
            if field in ALLOWED_EDIT_REQUEST_FIELDS and hasattr(employee, field):
                setattr(employee, field, value)
        employee.save()
        return Response({"message": "Employee information updated successfully."})
    except EditRequest.DoesNotExist:
        return Response({"error": "Edit request not found."}, status=status.HTTP_404_NOT_FOUND)


# CSV Download for Payroll
@api_view(['GET'])
@permission_classes([IsAdminOrHR])
def download_hub_payroll_csv(request):
    hub_id = request.GET.get('hub_id') or request.query_params.get('hub_id')
    if not hub_id:
        return Response({"error": "hub_id required"}, status=400)

    managed_hub_ids = get_managed_hub_ids(request.user)
    if managed_hub_ids is not None:
        try:
            if int(hub_id) not in managed_hub_ids:
                return Response({"error": "You do not have access to this hub's payroll."}, status=status.HTTP_403_FORBIDDEN)
        except (ValueError, TypeError):
            return Response({"error": "Invalid hub_id."}, status=status.HTTP_400_BAD_REQUEST)
    
    period_start = request.GET.get('period_start') or request.query_params.get('period_start')
    period_end = request.GET.get('period_end') or request.query_params.get('period_end')
    status_filter = request.GET.get('status') or request.query_params.get('status')

    payrolls = Payroll.objects.select_related('employee', 'employee__hub').filter(
        employee__hub_id=hub_id
    )

    if period_start and period_end:
        payrolls = payrolls.filter(
            period_start=period_start,
            period_end=period_end
        )

    if status_filter:
        payrolls = payrolls.filter(status=status_filter)

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="hub_{hub_id}_payroll.csv"'

    writer = csv.writer(response)

    # HEADER
    writer.writerow([
        'Full Name',
        'JTP Code',
        'Hub',
        'Period Start',
        'Period End',
        'Basic Salary',
        'Allowances',
        'Overtime Pay',
        'Incentives',
        'SSS',
        'PhilHealth',
        'Pag-IBIG',
        'Net Pay',
        'Status'
    ])

    # DATA
    for p in payrolls:
        writer.writerow([
            f"{p.employee.firstname} {p.employee.lastname}",
            p.employee.jtp_code,
            p.employee.hub.name if p.employee.hub else '',
            p.period_start,
            p.period_end,
            p.basic_salary,
            p.allowances,
            p.overtime_pay,
            p.incentives,
            p.sss_deduction,
            p.philhealth_deduction,
            p.pagibig_deduction,
            p.net_pay,
            p.status
        ])

    return response


# ===================== ACTIVITY LOG VIEWSET =====================

class ActivityLogViewSet(viewsets.ModelViewSet):
    """ViewSet for activity logs (Admin / HR only; regular Employees denied)."""
    queryset = ActivityLog.objects.all()
    serializer_class = ActivityLogSerializer
    permission_classes = [IsAdminOrHR]
    pagination_class = LargeResultsSetPagination  # paginate — 10 rows per page by default
    
    def get_queryset(self):
        queryset = ActivityLog.objects.all().select_related('employee', 'employee__hub', 'user').order_by('-created_at')
        # Apply HR hub filter so HR only sees logs for their managed hubs' employees
        queryset = apply_hr_hub_filter(queryset, self.request.user, hub_field='employee__hub')
        
        # Filter by role
        role = self.request.query_params.get('role')
        if role:
            queryset = queryset.filter(role=role)
        exclude_role = self.request.query_params.get('exclude_role')
        if exclude_role:
            roles = [r.strip() for r in exclude_role.split(',') if r.strip()]
            if roles:
                queryset = queryset.exclude(role__in=roles).exclude(employee__role__in=roles)
        
        # Filter by action
        action = self.request.query_params.get('action')
        if action:
            queryset = queryset.filter(action=action)
        
        # Filter by employee
        employee_id = self.request.query_params.get('employee_id')
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)

        # Server-side: if requesting user is HR, automatically exclude activities
        # that are either performed by Admins (`role='Admin'`) or target Admin employees
        try:
            user_employee = getattr(self.request.user, 'employee', None)
            if user_employee and getattr(user_employee, 'role', '').lower() == 'hr':
                queryset = queryset.exclude(
                    models.Q(role__iexact='admin')
                    | models.Q(employee__role__iexact='admin')
                    | models.Q(user__is_superuser=True)
                    | models.Q(user__employee__role__iexact='admin')
                )
        except Exception:
            pass

        return queryset

    def perform_create(self, serializer):
        """Auto-log activity on creation"""
        serializer.save()

    def destroy(self, request, *args, **kwargs):
        if not is_admin_user(request.user):
            raise PermissionDenied('Only Administrators can delete activity logs.')
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=['delete'])
    def clear_all(self, request):
        """Delete all logs visible to the user (Admin only)"""
        if not is_admin_user(request.user):
            raise PermissionDenied('Only Administrators can clear activity logs.')
        queryset = self.get_queryset()
        count = queryset.count()
        queryset.delete()
        return Response({'message': f'Successfully cleared {count} logs'}, status=status.HTTP_200_OK)
    
    def get_client_ip(self, request):
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip


# ===================== SECURITY ALERT VIEWSET =====================

class SecurityAlertViewSet(viewsets.ModelViewSet):
    """ViewSet for security alerts (Admin / HR only; IP addresses stripped from API responses)."""
    queryset = SecurityAlert.objects.all()
    serializer_class = SecurityAlertSerializer
    permission_classes = [IsAdminOrHR]
    pagination_class = LargeResultsSetPagination  # paginate — 10 rows per page by default
    
    def get_queryset(self):
        queryset = SecurityAlert.objects.all().select_related('employee', 'resolved_by').order_by('-created_at')
        
        # Filter by severity
        severity = self.request.query_params.get('severity')
        if severity:
            queryset = queryset.filter(severity=severity)
        
        # Filter by alert_type
        alert_type = self.request.query_params.get('alert_type')
        if alert_type:
            queryset = queryset.filter(alert_type=alert_type)
        
        # Filter resolved/unresolved
        resolved = self.request.query_params.get('resolved')
        if resolved is not None:
            queryset = queryset.filter(is_resolved=resolved.lower() == 'true')
        
        # Filter by employee
        employee_id = self.request.query_params.get('employee_id')
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)
        
        # Server-side: if requesting user is HR, automatically exclude alerts
        # that reference Admin employees
        try:
            user_employee = getattr(self.request.user, 'employee', None)
            if user_employee and getattr(user_employee, 'role', '').lower() == 'hr':
                from django.core.cache import cache
                queryset = queryset.exclude(employee__role__iexact='admin')
                admin_usernames = cache.get('security_alert_admin_usernames')
                if admin_usernames is None:
                    admin_usernames = list(
                        User.objects.filter(
                            models.Q(is_superuser=True) | models.Q(employee__role__iexact='Admin')
                        ).values_list('username', flat=True).distinct()
                    )
                    cache.set('security_alert_admin_usernames', admin_usernames, timeout=300)
                username_q = None
                for un in admin_usernames:
                    if not un:
                        continue
                    part = models.Q(details__username=un)
                    username_q = part if username_q is None else (username_q | part)
                if username_q is not None:
                    queryset = queryset.exclude(username_q)
        except Exception:
            pass

        return queryset

    @action(detail=True, methods=['patch'])
    def resolve(self, request, pk=None):
        """Mark alert as resolved"""
        instance = self.get_object()
        instance.is_resolved = True
        instance.resolved_by = request.user
        instance.resolved_at = timezone.now()
        instance.save()
        
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        if not is_admin_user(request.user):
            raise PermissionDenied('Only Administrators can delete security alerts.')
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=['delete'])
    def clear_all(self, request):
        """Delete all alerts visible to the user (Admin only)"""
        if not is_admin_user(request.user):
            raise PermissionDenied('Only Administrators can clear security alerts.')
        queryset = self.get_queryset()
        count = queryset.count()
        queryset.delete()
        return Response({'message': f'Successfully cleared {count} alerts'}, status=status.HTTP_200_OK)


# ===================== HR PERMISSIONS VIEWSET =====================

class HRPermissionViewSet(viewsets.ModelViewSet):
    """ViewSet for managing HR permissions"""
    queryset = HRPermission.objects.all()
    serializer_class = HRPermissionSerializer
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        user_employee = Employee.objects.filter(user=self.request.user).first()
        queryset = HRPermission.objects.all()
        
        # Filter by hr_employee if provided in query params
        hr_employee_id = self.request.query_params.get('hr_employee')
        if hr_employee_id:
            queryset = queryset.filter(hr_employee_id=hr_employee_id)

        # Restrict visibility if not Admin
        is_admin = self.request.user.is_superuser or (user_employee and user_employee.role == 'Admin') or (not user_employee and self.request.user.is_staff)
        if is_admin:
            return queryset
        
        # HR can only view their own permissions
        return queryset.filter(hr_employee__user=self.request.user)

    def _require_admin_for_hr_perms(self, request):
        user_employee = Employee.objects.filter(user=request.user).first()
        is_admin = request.user.is_superuser or (user_employee and user_employee.role == 'Admin') or (not user_employee and request.user.is_staff)
        if not is_admin:
            raise PermissionDenied('Only Administrators can modify HR Administrative Powers.')

    def create(self, request, *args, **kwargs):
        self._require_admin_for_hr_perms(request)
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self._require_admin_for_hr_perms(request)
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        self._require_admin_for_hr_perms(request)
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        self._require_admin_for_hr_perms(request)
        return super().destroy(request, *args, **kwargs)


# ===================== ACCOUNT MANAGEMENT ENDPOINTS =====================

@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def lock_unlock_account(request, employee_id):
    """Lock or unlock an employee account (controls can_login field)"""
    _require_hr_permission(request, 'can_edit_employee_info', 'You do not have permission to lock or unlock accounts.')
    try:
        employee = Employee.objects.get(id=employee_id)
        action = request.data.get('action')  # 'lock' or 'unlock'
        
        if action == 'lock':
            employee.can_login = False
        elif action == 'unlock':
            employee.can_login = True
        else:
            return Response(
                {"error": "Invalid action. Use 'lock' or 'unlock'."},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        employee.save()
        
        # Get the role of the requesting user
        try:
            admin_employee = Employee.objects.get(user=request.user)
            admin_role = admin_employee.role
        except Employee.DoesNotExist:
            admin_role = 'Admin' if request.user.is_superuser else 'HR' if request.user.is_staff else 'Unknown'
        
        # Log the activity
        ActivityLog.objects.create(
            employee=employee,
            user=request.user,
            role=admin_role,
            action='update_employee',
            details=f"Account {'locked' if action == 'lock' else 'unlocked'} (can_login={employee.can_login})",
            ip_address=_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')
        )
        
        return Response({
            "message": f"Account {'locked' if action == 'lock' else 'unlocked'} successfully.",
            "can_login": employee.can_login
        })
    except Employee.DoesNotExist:
        return Response(
            {"error": "Employee not found."},
            status=status.HTTP_404_NOT_FOUND
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reset_password(request, employee_id):
    """Reset employee password (Admin or authorized HR)"""
    try:
        # Check requester role and permissions
        try:
            requester_employee = Employee.objects.get(user=request.user)
            is_admin = requester_employee.role == 'Admin'
        except Employee.DoesNotExist:
            if request.user.is_superuser or request.user.is_staff:
                is_admin = True
                requester_employee = None
            else:
                return Response({"error": "Unauthorized: Requester profile not found."}, status=status.HTTP_403_FORBIDDEN)
        
        # Check HR permissions if not admin
        if not is_admin:
            if requester_employee is None or requester_employee.role != 'HR':
                return Response({"error": "Unauthorized access."}, status=status.HTTP_403_FORBIDDEN)
            
            # Check if this HR has reset_password permission
            try:
                perms = requester_employee.hr_permissions
                if not perms.can_reset_password:
                    return Response({"error": "You do not have permission to reset passwords."}, status=status.HTTP_403_FORBIDDEN)
            except HRPermission.DoesNotExist:
                return Response({"error": "HR permissions not configured."}, status=status.HTTP_403_FORBIDDEN)
        
        employee = Employee.objects.select_related('user').get(id=employee_id)
        if not is_admin_user(request.user) and (
            (employee.role or '').lower() == 'admin'
            or (employee.user and employee.user.is_superuser)
        ):
            return Response({"error": "HR users cannot reset Administrator passwords."}, status=status.HTTP_403_FORBIDDEN)
        user = employee.user
        if not user:
            # Self-healing: Dynamically create Django User account if it doesn't exist
            username = employee.jtp_code or employee.employee_id or f"emp_{employee.id}"
            username = username.strip().lower()
            
            if User.objects.filter(username=username).exists():
                username = f"{username}_{employee.id}"
                
            user = User.objects.create_user(
                username=username,
                first_name=employee.firstname or '',
                last_name=employee.lastname or ''
            )
            employee.user = user
            employee.save()
        
        # Check if manual password provided
        manual_password = request.data.get('manual_password')
        temp_password = None
        
        if manual_password:
            if len(manual_password) < 8:
                 return Response({"error": "Password must be at least 8 characters."}, status=status.HTTP_400_BAD_REQUEST)
            user.set_password(manual_password)
            temp_password = manual_password
        else:
            # Generate temporary password
            import secrets
            import string
            temp_password = ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(12))
            user.set_password(temp_password)
        
        user.save()
        
        # Log the activity
        ActivityLog.objects.create(
            employee=employee,
            user=request.user,
            role=requester_employee.role if requester_employee else 'Admin',
            action='reset_password',
            details=f"Password {'manually set' if manual_password else 'reset'} by {requester_employee.role if requester_employee else 'Admin'} for {employee.full_name}.",
            ip_address=_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', '')
        )
        
        # Create security alert
        SecurityAlert.objects.create(
            employee=employee,
            alert_type='password_reset',
            severity='medium',
            message='Your password has been updated by an administrator',
            details={'reset_by': request.user.username, 'is_manual': bool(manual_password)}
        )
        
        return Response({
            "message": "Password updated successfully.",
            "temporary_password": temp_password if not manual_password else None,
            "is_manual": bool(manual_password)
        })
    except Employee.DoesNotExist:
        return Response({"error": "Employee not found."}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    except Exception as e:
        return Response(
            {"error": str(e)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def change_password(request):
    """Allow a user to change their own password"""
    old_password = request.data.get('old_password')
    new_password = request.data.get('new_password')
    
    if not old_password or not new_password:
        return Response({'error': 'Both current and new passwords are required.'}, status=400)
    
    user = request.user
    if not user.check_password(old_password):
        return Response({'error': 'Incorrect current password.'}, status=400)
    
    try:
        user.set_password(new_password)
        user.save()
        
        # Log this security action
        try:
            employee = Employee.objects.filter(user=user).first()
            ActivityLog.objects.create(
                user=user,
                employee=employee,
                action='change_password',
                details='User changed their own password',
                ip_address=_client_ip(request)
            )
        except Exception:
            pass
            
        return Response({'message': 'Password changed successfully.'})
    except Exception as e:
        return Response({'error': str(e)}, status=500)

# ===================== SERVE SAVED IMAGE FROM DATABASE =====================

class ServeSavedImageView(APIView):
    """
    Serve a SavedImage record's binary content directly from PostgreSQL.
    Supports gzip-compressed stored bytes, ETag conditional requests (304),
    and filesystem fallback.
    """
    permission_classes = [AllowAny]

    def _build_image_response(self, request, pk, data: bytes, content_type: str, fname: str):
        from .image_utils import gunzip_bytes, is_gzipped

        etag = f'"{pk}-{len(data)}"'
        if request.META.get('HTTP_IF_NONE_MATCH') == etag:
            resp = HttpResponse(status=304)
            resp['ETag'] = etag
            resp['Cache-Control'] = 'public, max-age=86400'
            return resp

        accept_enc = request.META.get('HTTP_ACCEPT_ENCODING', '').lower()
        gz_stored = is_gzipped(data)
        if gz_stored and 'gzip' in accept_enc:
            response = HttpResponse(data, content_type=content_type)
            response['Content-Encoding'] = 'gzip'
            response['Vary'] = 'Accept-Encoding'
        else:
            plain = gunzip_bytes(data) if gz_stored else data
            response = HttpResponse(plain, content_type=content_type)

        response['Content-Disposition'] = f'inline; filename="{fname}"'
        response['Cache-Control'] = 'public, max-age=86400'
        response['ETag'] = etag
        return response

    def get(self, request, pk, filename=None):
        try:
            saved = (
                SavedImage.objects.only(
                    'id', 'image_data', 'content_type', 'original_filename', 'image'
                )
                .filter(pk=pk)
                .first()
            )
            if not saved:
                raise Http404("Image record not found")
        except Http404:
            raise
        except Exception:
            raise Http404("Invalid request")

        content_type = saved.content_type or 'image/jpeg'
        fname = saved.original_filename or f'image_{pk}.jpg'

        if saved.image_data:
            data = saved.image_data
            if hasattr(data, 'tobytes'):
                data = data.tobytes()
            elif not isinstance(data, (bytes, bytearray)):
                data = bytes(data)

            if data:
                return self._build_image_response(request, pk, bytes(data), content_type, fname)

        if saved.image:
            try:
                if os.path.exists(saved.image.path):
                    saved.image.open('rb')
                    fs_data = saved.image.read()
                    saved.image.close()
                    if fs_data:
                        return self._build_image_response(request, pk, fs_data, content_type, fname)
            except Exception as e:
                print(f"[ServeSavedImage] FS Fallback failed for {pk}: {e}")

        raise Http404("Image data not available in DB or on disk")


class DashboardAnalyticsView(APIView):
    """Single endpoint returning all analytics data for the admin dashboard.
    Optimized to use database-level aggregations instead of loop queries.
    """
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        from collections import defaultdict
        from django.core.cache import cache
        from django.db.models import Sum

        today = timezone.localdate()
        thirty_days_ago = today - timedelta(days=29)

        # --- Apply hub filter for HR users ---
        managed_hub_ids = get_managed_hub_ids(request.user)
        is_hr = managed_hub_ids is not None

        hub_scope_key = 'all' if managed_hub_ids is None else ','.join(str(i) for i in sorted(managed_hub_ids))
        cache_key = f'dashboard_analytics_{"hr" if is_hr else "admin"}_{hub_scope_key}_{today}'
        if request.query_params.get('refresh', '').lower() != 'true':
            cached_payload = cache.get(cache_key)
            if cached_payload:
                return Response(cached_payload)

        def filter_employees(qs):
            if managed_hub_ids is not None:
                return qs.filter(hub_id__in=managed_hub_ids)
            return qs

        def filter_hubs(qs):
            if managed_hub_ids is not None:
                return qs.filter(id__in=managed_hub_ids)
            return qs

        # ── 1. Status & Employment Type Counts (Single Aggregate Query) ──
        base_emp_qs = filter_employees(Employee.objects.all())
        hubs_list = list(filter_hubs(Hub.objects.all().order_by('name')))
        hub_ids = [h.id for h in hubs_list]
        hub_by_name = {h.name: h for h in hubs_list}

        status_agg = base_emp_qs.aggregate(
            total=Count('id'),
            active=Count('id', filter=Q(status='Active')),
            resign=Count('id', filter=Q(status__in=['Resign', 'Resigned'])),
            awol=Count('id', filter=Q(status='AWOL')),
            blacklist=Count('id', filter=Q(status='Blacklist')),
            full_time=Count('id', filter=Q(status='Active', employment_type__in=['Full-time', 'Full time'])),
            ocw=Count('id', filter=Q(status='Active', employment_type='OCW')),
        )

        total_employees_count = status_agg['total'] or 0
        active_count = status_agg['active'] or 0
        total_hubs_count = len(hubs_list)

        employee_status_counts = {
            'Active': active_count,
            'Resign': status_agg['resign'] or 0,
            'AWOL': status_agg['awol'] or 0,
            'Blacklist': status_agg['blacklist'] or 0,
        }

        employment_type_counts = {
            'Full-time': status_agg['full_time'] or 0,
            'OCW': status_agg['ocw'] or 0,
        }

        # ── 2. Attendance Trend last 30 days (daily present/late/absent) ──
        att_qs = Attendance.objects.filter(
            date__gte=thirty_days_ago,
            date__lte=today
        )
        if managed_hub_ids is not None:
            att_qs = att_qs.filter(employee__hub_id__in=managed_hub_ids)

        att_by_date = defaultdict(lambda: {'present': 0, 'late': 0})
        # Use values() to avoid instantiating thousands of model objects
        for a in att_qs.values('date', 'clock_in_time'):
            if a['clock_in_time']:
                key = str(a['date'])
                if a['clock_in_time'].hour >= 10:
                    att_by_date[key]['late'] += 1
                else:
                    att_by_date[key]['present'] += 1

        # Get approved leave per day
        leave_qs = LeaveRequest.objects.filter(
            status='approved',
            start_date__lte=today,
            end_date__gte=thirty_days_ago
        )
        if managed_hub_ids is not None:
            leave_qs = leave_qs.filter(employee__hub_id__in=managed_hub_ids)

        leave_by_date = defaultdict(int)
        for lr in leave_qs.values('start_date', 'end_date'):
            cur = lr['start_date']
            end = lr['end_date']
            while cur <= end:
                if thirty_days_ago <= cur <= today:
                    leave_by_date[str(cur)] += 1
                cur += timedelta(days=1)

        attendance_trend = []
        cur_date = thirty_days_ago
        while cur_date <= today:
            key = str(cur_date)
            day_data = att_by_date.get(key, {'present': 0, 'late': 0})
            present = day_data.get('present', 0)
            late = day_data.get('late', 0)
            on_leave = leave_by_date.get(key, 0)
            absent = max(0, active_count - present - late - on_leave)
            attendance_trend.append({
                'date': key,
                'present': present,
                'late': late,
                'absent': absent,
                'on_leave': on_leave,
            })
            cur_date += timedelta(days=1)

        # ── 3. Top Hubs by Active Employee Count (Single GroupBy Query) ──
        active_by_hub = dict(
            base_emp_qs.filter(status='Active', hub__isnull=False)
            .values('hub__name')
            .annotate(active_count=Count('id'))
            .values_list('hub__name', 'active_count')
        )
        hub_active_counts = [
            {'hub_name': h.name, 'active_count': active_by_hub.get(h.name, 0)}
            for h in hubs_list
        ]
        hub_active_counts.sort(key=lambda x: x['active_count'], reverse=True)

        # ── 4. AWOL / Resign / Blacklist by Hub (Single GroupBy Query) ──
        hub_status_rows = (
            base_emp_qs.filter(status__in=['AWOL', 'Resign', 'Resigned', 'Blacklist'], hub__isnull=False)
            .values('hub__name')
            .annotate(
                awol=Count('id', filter=Q(status='AWOL')),
                resign=Count('id', filter=Q(status__in=['Resign', 'Resigned'])),
                blacklist=Count('id', filter=Q(status='Blacklist')),
            )
        )
        awol_resign_blacklist = [
            {
                'hub_name': row['hub__name'],
                'awol': row['awol'],
                'resign': row['resign'],
                'blacklist': row['blacklist'],
            }
            for row in hub_status_rows
            if (row['awol'] + row['resign'] + row['blacklist']) > 0
        ]
        awol_resign_blacklist.sort(key=lambda x: x['awol'] + x['resign'] + x['blacklist'], reverse=True)

        # ── 4b. Full Status Distribution per Hub (for Chart) ──
        hub_all_status_rows = (
            base_emp_qs.filter(hub__isnull=False)
            .values('hub__name')
            .annotate(
                active=Count('id', filter=Q(status='Active')),
                awol=Count('id', filter=Q(status='AWOL')),
                resign=Count('id', filter=Q(status__in=['Resign', 'Resigned'])),
                blacklist=Count('id', filter=Q(status='Blacklist')),
            )
        )
        hub_dist_map = {
            row['hub__name']: {
                'name': row['hub__name'],
                'Active': row['active'],
                'AWOL': row['awol'],
                'Resign': row['resign'],
                'Blacklist': row['blacklist'],
            }
            for row in hub_all_status_rows
        }
        hub_employee_distribution = [
            hub_dist_map.get(h.name, {
                'name': h.name,
                'Active': 0,
                'AWOL': 0,
                'Resign': 0,
                'Blacklist': 0,
            })
            for h in hubs_list
        ]

        # ── 5. Attendance Approval Status (today) (Single Aggregate Query) ──
        att_today_qs = Attendance.objects.filter(date=today)
        if managed_hub_ids is not None:
            att_today_qs = att_today_qs.filter(employee__hub_id__in=managed_hub_ids)
        att_approval_agg = att_today_qs.aggregate(
            approved=Count('id', filter=Q(is_approved=True)),
            pending=Count('id', filter=Q(is_approved=False)),
            total=Count('id'),
        )
        attendance_approval = {
            'approved': att_approval_agg['approved'] or 0,
            'pending': att_approval_agg['pending'] or 0,
            'total': att_approval_agg['total'] or 0,
        }

        # ── 6. Top Employees by Attendance Rate ──
        top_hub = None
        top_hub_name = 'All Hubs'
        if hub_active_counts:
            top_hub_name = hub_active_counts[0]['hub_name']
            top_hub = hub_by_name.get(top_hub_name)

        working_days = 0
        cur = thirty_days_ago
        while cur <= today:
            if cur.weekday() < 5:
                working_days += 1
            cur += timedelta(days=1)
        working_days = max(1, working_days)

        if top_hub:
            hub_employees = list(filter_employees(Employee.objects.filter(hub=top_hub, status='Active').select_related('hub'))[:20])
        else:
            hub_employees = list(filter_employees(Employee.objects.filter(status='Active').select_related('hub'))[:20])

        emp_ids = [e.id for e in hub_employees]
        att_stats_dict = defaultdict(lambda: {'att_count': 0, 'late_count': 0})
        if emp_ids:
            att_records = (
                Attendance.objects.filter(
                    employee_id__in=emp_ids,
                    date__gte=thirty_days_ago,
                    date__lte=today,
                    clock_in_time__isnull=False
                )
                .values('employee_id')
                .annotate(
                    att_count=Count('id'),
                    late_count=Count('id', filter=Q(clock_in_time__hour__gte=10))
                )
            )
            for r in att_records:
                att_stats_dict[r['employee_id']] = r

        top_employees = []
        for emp_obj in hub_employees:
            r = att_stats_dict[emp_obj.id]
            att_count = r['att_count']
            late_count = r['late_count']
            absent_count = max(0, working_days - att_count)
            rate = round((att_count / working_days) * 100, 1)
            top_employees.append({
                'name': emp_obj.full_name,
                'position': emp_obj.position or 'N/A',
                'attendance_rate': f'{rate}%',
                'late_count': late_count,
                'absent_count': absent_count,
                'hub_name': emp_obj.hub.name if emp_obj.hub else 'N/A',
            })
        top_employees.sort(key=lambda x: float(x['attendance_rate'].replace('%', '')), reverse=True)
        top_employees = top_employees[:10]

        # ── 7. Top Hubs by Overtime Hours (Single Attendance Scan) ──
        month_start = date_cls(today.year, today.month, 1)
        hub_overtime_map = defaultdict(float)
        STANDARD_DAY_HOURS = 8
        overtime_records = (
            Attendance.objects.filter(
                employee__hub_id__in=hub_ids,
                date__gte=month_start,
                date__lte=today,
                clock_in_time__isnull=False,
                clock_out_time__isnull=False
            )
            .values('employee__hub__name', 'clock_in_time', 'clock_out_time')
        )
        for a in overtime_records:
            diff = (a['clock_out_time'] - a['clock_in_time']).total_seconds()
            if diff > 0:
                hours = diff / 3600.0
                if hours > STANDARD_DAY_HOURS:
                    hub_overtime_map[a['employee__hub__name']] += (hours - STANDARD_DAY_HOURS)

        hub_overtime = [
            {'hub_name': name, 'overtime_hours': round(hours, 1)}
            for name, hours in hub_overtime_map.items()
            if hours > 0
        ]
        hub_overtime.sort(key=lambda x: x['overtime_hours'], reverse=True)

        # ── 8. Leave Requests Overview (Single Aggregate Query) ──
        leave_all_qs = LeaveRequest.objects.all()
        if managed_hub_ids is not None:
            leave_all_qs = leave_all_qs.filter(employee__hub_id__in=managed_hub_ids)
        leave_agg = leave_all_qs.aggregate(
            approved=Count('id', filter=Q(status='approved')),
            pending=Count('id', filter=Q(status='pending')),
            rejected=Count('id', filter=Q(status='rejected')),
            cancelled=Count('id', filter=Q(status='cancelled')),
            total=Count('id'),
        )
        leave_overview = {
            'approved': leave_agg['approved'] or 0,
            'pending': leave_agg['pending'] or 0,
            'rejected': leave_agg['rejected'] or 0,
            'cancelled': leave_agg['cancelled'] or 0,
            'total': leave_agg['total'] or 0,
        }

        # ── 9. Security Alerts Summary (Single Aggregate Query) ──
        alerts_qs = SecurityAlert.objects.all().order_by('-created_at')
        if is_hr:
            alerts_qs = alerts_qs.exclude(employee__role='Admin')
            if managed_hub_ids is not None:
                alerts_qs = alerts_qs.filter(
                    models.Q(employee__hub_id__in=managed_hub_ids) | models.Q(employee__isnull=True)
                )
        
        recent_alerts = []
        for alert in alerts_qs[:5]:
            recent_alerts.append({
                'id': alert.id,
                'severity': alert.severity,
                'alert_type': alert.alert_type,
                'details': alert.details if isinstance(alert.details, str) else str(alert.details),
                'created_at': alert.created_at.isoformat() if alert.created_at else None,
                'is_resolved': alert.is_resolved,
            })

        alert_agg = alerts_qs.aggregate(
            high=Count('id', filter=Q(severity='high')),
            medium=Count('id', filter=Q(severity='medium')),
            low=Count('id', filter=Q(severity='low')),
            critical=Count('id', filter=Q(severity='critical')),
            total=Count('id'),
            unresolved=Count('id', filter=Q(is_resolved=False)),
        )
        alert_counts = {
            'high': alert_agg['high'] or 0,
            'medium': alert_agg['medium'] or 0,
            'low': alert_agg['low'] or 0,
            'critical': alert_agg['critical'] or 0,
            'total': alert_agg['total'] or 0,
            'unresolved': alert_agg['unresolved'] or 0,
        }

        # ── 10. Online employees ──
        online_ids = _get_online_employee_ids(window_minutes=5)
        online_count = filter_employees(Employee.objects.filter(id__in=online_ids)).count() if online_ids else 0

        # ── 11. Payroll / Payslip Analytics per 15 days ──
        payroll_qs = Payroll.objects.all()
        if managed_hub_ids is not None:
            payroll_qs = payroll_qs.filter(employee__hub_id__in=managed_hub_ids)

        period_totals = payroll_qs.values('period_start', 'period_end').annotate(
            total_net_pay=Sum('net_pay')
        ).order_by('period_start')

        payslip_trend = []
        for pt in list(period_totals)[-12:]:  # last 12 periods
            start_str = pt['period_start'].strftime('%b %d')
            end_str = pt['period_end'].strftime('%b %d, %Y')
            label = f"{start_str} - {end_str}"
            payslip_trend.append({
                'label': label,
                'total_pay': float(pt['total_net_pay'] or 0),
            })

        # ── 12. Highest Paid Employee per Hub (SQL Max + Targeted Lookup) ──
        from django.db.models import Max
        highest_paid_employees = []
        top_payrolls_by_hub = {}
        if hub_ids:
            max_pay_by_hub = dict(
                Payroll.objects.filter(employee__hub_id__in=hub_ids)
                .values('employee__hub_id')
                .annotate(max_pay=Max('net_pay'))
                .values_list('employee__hub_id', 'max_pay')
            )
            if max_pay_by_hub:
                top_q = Q()
                for hid, max_pay in max_pay_by_hub.items():
                    if max_pay is not None:
                        top_q |= Q(employee__hub_id=hid, net_pay=max_pay)
                if top_q:
                    for row in (
                        Payroll.objects.filter(top_q)
                        .values('employee__hub_id', 'employee__firstname', 'employee__lastname', 'net_pay')
                    ):
                        hid = row['employee__hub_id']
                        if hid not in top_payrolls_by_hub:
                            top_payrolls_by_hub[hid] = row

        for hub in hubs_list:
            top_row = top_payrolls_by_hub.get(hub.id)
            if top_row:
                full_name = f"{top_row['employee__firstname'] or ''} {top_row['employee__lastname'] or ''}".strip() or 'N/A'
                highest_paid_employees.append({
                    'hub_name': hub.name,
                    'employee_name': full_name,
                    'amount': float(top_row['net_pay'] or 0),
                })
            else:
                highest_paid_employees.append({
                    'hub_name': hub.name,
                    'employee_name': 'N/A',
                    'amount': 0.0,
                })
        highest_paid_employees.sort(key=lambda x: x['amount'], reverse=True)

        # ── 13. Total Payroll Pay per Hub (Single GroupBy Query) ──
        hub_total_pay_dict = dict(
            Payroll.objects.filter(employee__hub_id__in=hub_ids)
            .values('employee__hub__name')
            .annotate(total=Sum('net_pay'))
            .values_list('employee__hub__name', 'total')
        )
        hub_total_pay = [
            {'hub_name': h.name, 'total_pay': float(hub_total_pay_dict.get(h.name, 0) or 0)}
            for h in hubs_list
        ]
        hub_total_pay.sort(key=lambda x: x['total_pay'], reverse=True)

        response_payload = {
            'attendance_trend': attendance_trend,
            'top_hubs_active': hub_active_counts,
            'awol_resign_blacklist': awol_resign_blacklist,
            'attendance_approval': attendance_approval,
            'top_employees': top_employees,
            'top_hub_name': top_hub_name,
            'top_hubs_overtime': hub_overtime,
            'leave_overview': leave_overview,
            'security_alerts': recent_alerts,
            'security_alert_counts': alert_counts,
            'online_count': online_count,
            'total_employees': total_employees_count,
            'active_employees': active_count,
            'total_hubs': total_hubs_count,
            'employee_status_counts': employee_status_counts,
            'employment_type_counts': employment_type_counts,
            'payslip_trend': payslip_trend,
            'highest_paid_employees': highest_paid_employees,
            'hub_total_pay': hub_total_pay,
            'hub_employee_distribution': hub_employee_distribution,
        }
        cache.set(cache_key, response_payload, timeout=180)
        return Response(response_payload)


class TopEmployeesByHubView(APIView):
    """Return top 10 employees ranked by attendance rate for a specific hub.
    Optimized to aggregate attendance in a single query.
    """
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        from collections import defaultdict

        today = timezone.localdate()
        thirty_days_ago = today - timedelta(days=29)

        hub_id = request.query_params.get('hub_id')
        managed_hub_ids = get_managed_hub_ids(request.user)

        # Count working days (weekdays) in last 30 days
        working_days = 0
        cur = thirty_days_ago
        while cur <= today:
            if cur.weekday() < 5:
                working_days += 1
            cur += timedelta(days=1)
        working_days = max(1, working_days)

        # Filter employees by hub (scoped to HR-managed hubs)
        if hub_id:
            try:
                hub_id_int = int(hub_id)
            except (TypeError, ValueError):
                return Response({'top_employees': [], 'hub_name': 'Invalid Hub', 'working_days': working_days})
            if managed_hub_ids is not None and hub_id_int not in managed_hub_ids:
                return Response({'top_employees': [], 'hub_name': 'Access Denied', 'working_days': working_days})
            hub_employees = list(Employee.objects.filter(hub_id=hub_id_int, status='Active').select_related('hub')[:50])
            hub_name = Hub.objects.filter(id=hub_id_int).values_list('name', flat=True).first() or 'Unknown Hub'
        else:
            hubs_qs = Hub.objects.all()
            if managed_hub_ids is not None:
                hubs_qs = hubs_qs.filter(id__in=managed_hub_ids)
            top_hub = hubs_qs.annotate(
                active_count=models.Count('employees', filter=models.Q(employees__status='Active'))
            ).order_by('-active_count').first()
            if top_hub:
                hub_employees = list(Employee.objects.filter(hub=top_hub, status='Active').select_related('hub')[:50])
                hub_name = top_hub.name
            else:
                return Response({'top_employees': [], 'hub_name': 'N/A', 'working_days': working_days})

        emp_ids = [e.id for e in hub_employees]
        att_stats_dict = defaultdict(lambda: {'att_count': 0, 'late_count': 0})
        if emp_ids:
            att_records = (
                Attendance.objects.filter(
                    employee_id__in=emp_ids,
                    date__gte=thirty_days_ago,
                    date__lte=today,
                    clock_in_time__isnull=False,
                )
                .values('employee_id')
                .annotate(
                    att_count=Count('id'),
                    late_count=Count('id', filter=Q(clock_in_time__hour__gte=10)),
                )
            )
            for r in att_records:
                att_stats_dict[r['employee_id']] = r

        results = []
        for emp_obj in hub_employees:
            r = att_stats_dict[emp_obj.id]
            att_count = r['att_count']
            late_count = r['late_count']
            absent_count = max(0, working_days - att_count)
            rate = round((att_count / working_days) * 100, 1)
            results.append({
                'name': emp_obj.full_name,
                'position': emp_obj.position or 'N/A',
                'attendance_rate': rate,
                'attendance_rate_display': f'{rate}%',
                'late_count': late_count,
                'absent_count': absent_count,
                'hub_name': emp_obj.hub.name if emp_obj.hub else 'N/A',
            })

        results.sort(key=lambda x: x['attendance_rate'], reverse=True)
        top_10 = results[:10]

        return Response({
            'top_employees': top_10,
            'hub_name': hub_name,
            'working_days': working_days,
        })


# =============================================================================
# PAYMENT ACCOUNT VIEWS
# =============================================================================

class PaymentAccountViewSet(viewsets.ModelViewSet):
    """
    CRUD for employee payment accounts (Maya, GCash, Bank Card, Credit/Debit Card).
    - Admins/HR: see all accounts
    - Employees: see & manage only their own accounts
    """
    serializer_class = PaymentAccountSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        return PaymentAccountSerializer

    def get_queryset(self):
        user = self.request.user
        emp = getattr(user, 'employee', None)
        if emp:
            role = (emp.role or '').lower()
            if role in ('admin', 'hr'):
                qs = PaymentAccount.objects.select_related('employee').all()
                # HR filter by hub
                employee_id = self.request.query_params.get('employee')
                if employee_id:
                    qs = qs.filter(employee_id=employee_id)
                account_type = self.request.query_params.get('account_type')
                if account_type:
                    qs = qs.filter(account_type=account_type)
                return qs
            else:
                # Employee: only their own
                return PaymentAccount.objects.filter(employee=emp)
        return PaymentAccount.objects.none()

    def perform_create(self, serializer):
        user = self.request.user
        emp = getattr(user, 'employee', None)
        role = (emp.role or '').lower() if emp else ''

        if role in ('admin', 'hr'):
            # Admin/HR can specify employee
            employee_id = self.request.data.get('employee')
            if employee_id:
                target_emp = Employee.objects.get(pk=employee_id)
                serializer.save(employee=target_emp)
                return
        # Employees save to themselves
        if emp:
            serializer.save(employee=emp)
        else:
            raise PermissionDenied("No employee profile found.")

    def perform_update(self, serializer):
        serializer.save()

    @action(detail=True, methods=['delete'], url_path='delete-qr')
    def delete_qr(self, request, pk=None):
        """Remove just the QR code image from a payment account."""
        obj = self.get_object()
        if obj.qr_code:
            obj.qr_code.delete(save=False)
            obj.qr_code = None
            obj.save()
        return Response({'status': 'QR code removed'})


# =============================================================================
# ADVANCED PREDICTIVE ANALYTICS API VIEWS
# =============================================================================

class AttritionPredictionView(APIView):
    """
    GET /api/predictions/attrition/
    Trains Linear Regression and Random Forest models and returns model evaluations,
    feature importance, formula references, and the active employee roster (unpredicted
    until individual Predict requests are triggered).
    """
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        from django.core.cache import cache
        from .ml.attrition_model import train_and_evaluate_attrition_models
        force_refresh = request.query_params.get('refresh', '').lower() == 'true'
        cache_key = 'prediction_attrition_data_v3'

        if not force_refresh:
            cached = cache.get(cache_key)
            if cached:
                return Response(cached, status=status.HTTP_200_OK)

        data = train_and_evaluate_attrition_models(predict_employees=False)
        cache.set(cache_key, data, timeout=600)
        return Response(data, status=status.HTTP_200_OK)


class SingleEmployeeAttritionPredictView(APIView):
    """
    POST /api/predictions/attrition/predict/  {"employee_id": 123}
    GET  /api/predictions/attrition/predict/?employee_id=123
    Predicts resignation risk ONLY for the requested active employee using
    Linear Regression and Random Forest.
    """
    permission_classes = [IsAdminOrHR]

    def _handle(self, employee_id_raw):
        from .ml.attrition_model import predict_employee_attrition
        if employee_id_raw is None or str(employee_id_raw).strip() == '':
            return Response(
                {'error': 'employee_id is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            emp_id = int(employee_id_raw)
        except (TypeError, ValueError):
            return Response(
                {'error': 'employee_id must be a valid integer.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = predict_employee_attrition(emp_id)
            return Response(result, status=status.HTTP_200_OK)
        except LookupError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    def post(self, request):
        return self._handle(request.data.get('employee_id'))

    def get(self, request):
        return self._handle(request.query_params.get('employee_id'))


class LeaveDemandPredictionView(APIView):
    """
    GET /api/predictions/leave-demand/?days=14
    Returns multi-factor future leave demand forecast with 95% confidence intervals,
    by-hub and by-role breakdowns.
    """
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        from django.core.cache import cache
        from .ml.leave_demand_model import forecast_future_leave_demand
        days = int(request.query_params.get('days', 14))
        force_refresh = request.query_params.get('refresh', '').lower() == 'true'
        cache_key = f'prediction_leave_demand_v3_{days}'

        if not force_refresh:
            cached = cache.get(cache_key)
            if cached:
                return Response(cached, status=status.HTTP_200_OK)

        data = forecast_future_leave_demand(days_ahead=days)
        cache.set(cache_key, data, timeout=600)
        return Response(data, status=status.HTTP_200_OK)


class WorkforceStaffingRiskView(APIView):
    """
    GET /api/predictions/workforce-risk/?days=14
    Synthesizes Hub-level ML Turnover + Leave Demand into Quantitative
    Available Workforce and Staffing Gaps by Hub.
    """
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        from django.core.cache import cache
        from .ml.workforce_risk_model import evaluate_workforce_staffing_risk
        days = int(request.query_params.get('days', 14))
        force_refresh = request.query_params.get('refresh', '').lower() == 'true'
        cache_key = f'prediction_workforce_risk_v3_{days}'

        if not force_refresh:
            cached = cache.get(cache_key)
            if cached:
                return Response(cached, status=status.HTTP_200_OK)

        data = evaluate_workforce_staffing_risk(horizon_days=days)
        cache.set(cache_key, data, timeout=600)
        return Response(data, status=status.HTTP_200_OK)


class PredictionsOverviewView(APIView):
    """
    GET /api/predictions/overview/
    Unified endpoint returning trained Linear Regression & Random Forest models,
    unpredicted employee roster, leave demand forecast, and hub staffing coverage.
    """
    permission_classes = [IsAdminOrHR]

    def get(self, request):
        from django.core.cache import cache
        from .ml.attrition_model import train_and_evaluate_attrition_models
        from .ml.leave_demand_model import forecast_future_leave_demand
        from .ml.workforce_risk_model import evaluate_workforce_staffing_risk

        days = int(request.query_params.get('days', 14))
        force_refresh = request.query_params.get('refresh', '').lower() == 'true'
        cache_key = f'predictions_overview_v3_{days}'

        if not force_refresh:
            cached_result = cache.get(cache_key)
            if cached_result:
                return Response(cached_result, status=status.HTTP_200_OK)

        attrition = train_and_evaluate_attrition_models(predict_employees=False)
        leave = forecast_future_leave_demand(days_ahead=days)
        risk = evaluate_workforce_staffing_risk(horizon_days=days, attrition_data=attrition, leave_data=leave)

        payload = {
            'attrition': attrition,
            'leave_demand': leave,
            'staffing_risk': risk,
            'generated_at': timezone.now().isoformat(),
        }
        cache.set(cache_key, payload, timeout=900)
        cache.set('prediction_attrition_data_v3', attrition, timeout=900)
        cache.set(f'prediction_leave_demand_v3_{days}', leave, timeout=900)
        cache.set(f'prediction_workforce_risk_v3_{days}', risk, timeout=900)

        return Response(payload, status=status.HTTP_200_OK)

