"""
Centralized Role-Based Access Control (RBAC) helpers and DRF permission classes.

Roles mapped to Django Groups:
- Super Admin: Full unrestricted access (mapped to is_superuser=True)
- Admin: Administrative access to all employees, hubs, payroll, alerts, logs, and analytics
- HR: Hub-scoped access gated by HRPermission flags; cannot view/modify Admin accounts or alerts
- Employee: Self-service access strictly restricted to own profile, attendance, requests, payroll, docs, and payment accounts
"""

from rest_framework import permissions

GROUP_SUPER_ADMIN = 'Super Admin'
GROUP_ADMIN = 'Admin'
GROUP_HR = 'HR'
GROUP_EMPLOYEE = 'Employee'

ALL_ROLE_GROUPS = (
    GROUP_SUPER_ADMIN,
    GROUP_ADMIN,
    GROUP_HR,
    GROUP_EMPLOYEE,
)

# Strict whitelist of Employee fields that an approved EditRequest may modify.
# Prevents privilege escalation / mass-assignment (never allow role, user,
# is_active, can_login, employee_id, status, etc.).
ALLOWED_EDIT_REQUEST_FIELDS = frozenset({
    'firstname',
    'lastname',
    'middle_initial',
    'place_of_birth',
    'date_of_birth',
    'gender',
    'nationality',
    'marital_status',
    'email_address',
    'phone_number',
    'region',
    'province',
    'city_municipality',
    'barangay',
    'zip_code',
    'emergency_contact_name',
    'emergency_contact_phone',
    'tin',
    'sss',
    'philhealth',
    'pagibig',
})


def get_employee_for_user(user):
    """Safely fetch the linked Employee record for a Django User (or None)."""
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    try:
        emp = getattr(user, 'employee', None)
        if emp is not None:
            return emp
    except Exception:
        pass
    try:
        from .models import Employee
        return Employee.objects.filter(user_id=user.id).select_related('hub').first()
    except Exception:
        return None


def get_user_role(user) -> str:
    """
    Determine normalized application role for a user:
    'Super Admin', 'Admin', 'HR', 'Employee', or '' (unauthenticated / unknown).
    Checks Django superuser/groups first, then Employee.role, then is_staff.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return ''
    if getattr(user, 'is_superuser', False):
        return GROUP_SUPER_ADMIN

    emp = get_employee_for_user(user)
    if emp and emp.role:
        role_lower = emp.role.strip().lower()
        if role_lower in ('super admin', 'superadmin'):
            return GROUP_SUPER_ADMIN
        if role_lower == 'admin':
            return GROUP_ADMIN
        if role_lower == 'hr':
            return GROUP_HR
        if role_lower == 'employee':
            return GROUP_EMPLOYEE

    # Fallback to Django Group membership
    try:
        group_names = set(user.groups.values_list('name', flat=True))
        if GROUP_SUPER_ADMIN in group_names:
            return GROUP_SUPER_ADMIN
        if GROUP_ADMIN in group_names:
            return GROUP_ADMIN
        if GROUP_HR in group_names:
            return GROUP_HR
        if GROUP_EMPLOYEE in group_names:
            return GROUP_EMPLOYEE
    except Exception:
        pass

    if getattr(user, 'is_staff', False):
        return GROUP_ADMIN

    return GROUP_EMPLOYEE if emp else ''


def is_super_admin(user) -> bool:
    return get_user_role(user) == GROUP_SUPER_ADMIN


def is_admin_user(user) -> bool:
    return get_user_role(user) in (GROUP_SUPER_ADMIN, GROUP_ADMIN)


def is_hr_user(user) -> bool:
    return get_user_role(user) == GROUP_HR


def is_admin_or_hr(user) -> bool:
    return get_user_role(user) in (GROUP_SUPER_ADMIN, GROUP_ADMIN, GROUP_HR)


def is_regular_employee(user) -> bool:
    return not is_admin_or_hr(user)


class IsSuperAdmin(permissions.BasePermission):
    """Allows access only to Super Admin users."""
    message = 'Only Super Administrators can perform this action.'

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and is_super_admin(request.user)
        )


class IsAdminRole(permissions.BasePermission):
    """Allows access only to Admin or Super Admin users."""
    message = 'Only Administrators can access this resource.'

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and is_admin_user(request.user)
        )


class IsAdminOrHR(permissions.BasePermission):
    """Allows access only to Super Admin, Admin, or HR users."""
    message = 'Only Administrators or HR personnel can access this resource.'

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and is_admin_or_hr(request.user)
        )


def strip_ip_from_alert_details(details):
    """
    Return a shallow copy of a SecurityAlert.details dict with any network/IP
    keys removed so sensitive network metadata is never exposed via the API.
    """
    if not isinstance(details, dict):
        return {}
    blocked_keys = {
        'ip', 'ip_address', 'client_ip', 'remote_addr',
        'x_forwarded_for', 'forwarded_for', 'source_ip', 'host_ip',
    }
    cleaned = {}
    for key, value in details.items():
        if str(key).strip().lower() in blocked_keys:
            continue
        if isinstance(value, dict):
            cleaned[key] = strip_ip_from_alert_details(value)
        else:
            cleaned[key] = value
    return cleaned


import ipaddress as _ipaddress
import re as _re

_IPV4_RE = _re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
_IPV6_RE = _re.compile(r'\b(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{0,4}\b|::1')


def _format_employee_location(employee) -> str:
    """Build a human-readable location label from an employee's hub or address."""
    if not employee:
        return ''
    hub = getattr(employee, 'hub', None)
    if hub:
        city = (getattr(hub, 'city', '') or '').strip()
        loc = (getattr(hub, 'location', '') or '').strip()
        if loc and city and loc.lower() not in city.lower() and city.lower() not in loc.lower():
            return f'{loc}, {city}'
        if city:
            return city
        if loc:
            return loc
        name = (getattr(hub, 'name', '') or '').strip()
        if name:
            return name
    city_mun = (getattr(employee, 'city_municipality', '') or '').strip()
    province = (getattr(employee, 'province', '') or '').strip()
    if city_mun and province:
        return f'{city_mun}, {province}'
    return city_mun or province


def resolve_ip_location(ip_str, allow_network=False) -> str:
    """
    Resolve an IP address to a city/region name using Django's cache.
    Network lookup is strictly opt-in (allow_network=True) so list APIs stay fast.
    """
    raw = (str(ip_str or '').strip().split(',')[0]).strip()
    if not raw:
        return ''
    try:
        ip_obj = _ipaddress.ip_address(raw)
        if ip_obj.is_loopback or ip_obj.is_private:
            return 'Local Network'
    except ValueError:
        return ''

    from django.core.cache import cache
    cache_key = f'geo_loc_{raw}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    if not allow_network:
        return ''

    try:
        import json as _json
        from urllib.request import urlopen as _urlopen
        with _urlopen(f'http://ip-api.com/json/{raw}?fields=status,city,regionName,country', timeout=1.5) as resp:
            data = _json.loads(resp.read().decode('utf-8'))
            if data.get('status') == 'success':
                parts = [p for p in (data.get('city'), data.get('regionName') or data.get('country')) if p]
                label = ', '.join(dict.fromkeys(parts))
                cache.set(cache_key, label, timeout=86400)
                return label
    except Exception:
        pass
    cache.set(cache_key, '', timeout=3600)
    return ''


def resolve_activity_location(employee=None, ip_address=None, allow_network=False) -> str:
    """
    Return a user-friendly location string (e.g. 'Lucena', 'Local Network')
    without exposing raw IP addresses.
    """
    geo = resolve_ip_location(ip_address, allow_network=allow_network)
    if geo and geo != 'Local Network':
        return geo
    emp_loc = _format_employee_location(employee)
    if emp_loc:
        return emp_loc
    if geo:
        return geo
    return 'Unknown Location'


def replace_ips_with_location(text, location: str = '') -> str:
    """Replace any embedded IPv4/IPv6 addresses in log/alert text with a location name."""
    if not text:
        return ''
    s = str(text)
    has_ip = bool(_IPV4_RE.search(s) or _IPV6_RE.search(s))
    if not has_ip:
        return s
    replacement = location if location else 'unknown location'
    s = _IPV4_RE.sub(replacement, s)
    s = _IPV6_RE.sub(replacement, s)
    return s
