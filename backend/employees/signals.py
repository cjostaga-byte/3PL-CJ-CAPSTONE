"""
Django signals for Role-Based Access Control (RBAC):
- Creates default Groups and assigns model Permissions after migrations (`post_migrate`).
- Keeps User Group membership synchronized with Employee.role (`post_save`).
- Keeps Employee.role synchronized when Group memberships change (`m2m_changed`).
"""

import logging
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import m2m_changed, post_migrate, post_save
from django.dispatch import receiver

from .permissions import (
    ALL_ROLE_GROUPS,
    GROUP_ADMIN,
    GROUP_EMPLOYEE,
    GROUP_HR,
    GROUP_SUPER_ADMIN,
)

logger = logging.getLogger(__name__)

# Guard against signal recursion when syncing User.groups <-> Employee.role
_SYNCING_ROLE = False


def _assign_group_permissions(group: Group, app_label: str, model_names, actions):
    """Assign view/add/change/delete permissions for given models to a Group."""
    try:
        cts = ContentType.objects.filter(app_label=app_label, model__in=model_names)
        codenames = [f'{act}_{m}' for m in model_names for act in actions]
        perms = Permission.objects.filter(content_type__in=cts, codename__in=codenames)
        if perms.exists():
            group.permissions.add(*perms)
    except Exception as exc:
        logger.debug('Could not assign permissions for %s: %s', group.name, exc)


@receiver(post_migrate)
def setup_default_groups_and_permissions(sender, **kwargs):
    """
    Create default RBAC groups and assign appropriate Django model permissions
    after migrations run.
    """
    if sender and getattr(sender, 'name', '') not in ('employees', 'auth', 'contenttypes'):
        return

    try:
        groups = {}
        for name in ALL_ROLE_GROUPS:
            group, _ = Group.objects.get_or_create(name=name)
            groups[name] = group

        emp_models = [
            'hub', 'employee', 'hrpermission', 'employeedocument',
            'attendance', 'manualattendance', 'livelocation', 'payroll',
            'editrequest', 'leaverequest', 'leaveattachment',
            'activitylog', 'securityalert', 'savedimage', 'paymentaccount',
        ]
        hr_view_models = [
            'hub', 'employee', 'employeedocument', 'attendance',
            'manualattendance', 'livelocation', 'payroll', 'editrequest',
            'leaverequest', 'leaveattachment', 'activitylog', 'securityalert',
            'paymentaccount',
        ]
        hr_manage_models = [
            'employee', 'attendance', 'manualattendance', 'payroll',
            'editrequest', 'leaverequest', 'employeedocument', 'paymentaccount',
        ]
        employee_self_models = [
            'attendance', 'editrequest', 'leaverequest', 'leaveattachment',
            'employeedocument', 'paymentaccount', 'livelocation',
        ]

        # Super Admin: all permissions in employees + auth user/group management
        _assign_group_permissions(
            groups[GROUP_SUPER_ADMIN], 'employees', emp_models,
            ['view', 'add', 'change', 'delete'],
        )
        _assign_group_permissions(
            groups[GROUP_SUPER_ADMIN], 'auth', ['user', 'group'],
            ['view', 'add', 'change', 'delete'],
        )

        # Admin: full management of employees domain + view/change users
        _assign_group_permissions(
            groups[GROUP_ADMIN], 'employees', emp_models,
            ['view', 'add', 'change', 'delete'],
        )
        _assign_group_permissions(
            groups[GROUP_ADMIN], 'auth', ['user'],
            ['view', 'add', 'change'],
        )

        # HR: view hub resources, add/change operational records (no delete on logs/alerts/hrpermission)
        _assign_group_permissions(
            groups[GROUP_HR], 'employees', hr_view_models,
            ['view'],
        )
        _assign_group_permissions(
            groups[GROUP_HR], 'employees', hr_manage_models,
            ['add', 'change'],
        )

        # Employee: view/add own self-service resources only (enforced at object/queryset level too)
        _assign_group_permissions(
            groups[GROUP_EMPLOYEE], 'employees', employee_self_models,
            ['view', 'add'],
        )
        _assign_group_permissions(
            groups[GROUP_EMPLOYEE], 'employees', ['paymentaccount'],
            ['change', 'delete'],
        )

        # Assign recruitment permissions if the app is installed
        rec_models = ['applicant', 'application', 'document']
        _assign_group_permissions(
            groups[GROUP_SUPER_ADMIN], 'recruitment', rec_models,
            ['view', 'add', 'change', 'delete'],
        )
        _assign_group_permissions(
            groups[GROUP_ADMIN], 'recruitment', rec_models,
            ['view', 'add', 'change', 'delete'],
        )
        _assign_group_permissions(
            groups[GROUP_HR], 'recruitment', rec_models,
            ['view', 'change'],
        )
    except Exception as exc:
        logger.warning('RBAC post_migrate setup skipped: %s', exc)


def _role_to_group_name(employee) -> str:
    user = getattr(employee, 'user', None)
    if user and getattr(user, 'is_superuser', False):
        return GROUP_SUPER_ADMIN
    role_lower = (getattr(employee, 'role', '') or 'Employee').strip().lower()
    if role_lower in ('super admin', 'superadmin'):
        return GROUP_SUPER_ADMIN
    if role_lower == 'admin':
        return GROUP_ADMIN
    if role_lower == 'hr':
        return GROUP_HR
    return GROUP_EMPLOYEE


@receiver(post_save, sender='employees.Employee')
def sync_user_group_from_employee(sender, instance, **kwargs):
    """Ensure the linked Django User always belongs to the matching role Group."""
    global _SYNCING_ROLE
    if _SYNCING_ROLE:
        return
    user = getattr(instance, 'user', None)
    if not user:
        return
    try:
        _SYNCING_ROLE = True
        target_name = _role_to_group_name(instance)
        target_group, _ = Group.objects.get_or_create(name=target_name)
        other_role_groups = Group.objects.filter(name__in=ALL_ROLE_GROUPS).exclude(name=target_name)
        if other_role_groups.exists():
            user.groups.remove(*other_role_groups)
        if not user.groups.filter(pk=target_group.pk).exists():
            user.groups.add(target_group)
    except Exception as exc:
        logger.debug('Group sync skipped for employee %s: %s', getattr(instance, 'pk', None), exc)
    finally:
        _SYNCING_ROLE = False


@receiver(post_save, sender=User)
def assign_default_group_on_user_create(sender, instance, created, **kwargs):
    """Assign newly created Django Users to an appropriate default Group."""
    global _SYNCING_ROLE
    if not created or _SYNCING_ROLE:
        return
    try:
        _SYNCING_ROLE = True
        if instance.is_superuser:
            group_name = GROUP_SUPER_ADMIN
        elif instance.is_staff:
            group_name = GROUP_ADMIN
        else:
            group_name = GROUP_EMPLOYEE
        group, _ = Group.objects.get_or_create(name=group_name)
        if not instance.groups.filter(pk=group.pk).exists():
            instance.groups.add(group)
    except Exception as exc:
        logger.debug('Default group assignment skipped for user %s: %s', instance.username, exc)
    finally:
        _SYNCING_ROLE = False


@receiver(m2m_changed, sender=User.groups.through)
def sync_employee_role_from_groups(sender, instance, action, pk_set, **kwargs):
    """
    When a User's Django Group memberships change, synchronize their
    Employee.role so database state and authorization stay consistent.
    """
    global _SYNCING_ROLE
    if _SYNCING_ROLE or action not in ('post_add', 'post_remove', 'post_clear'):
        return
    try:
        from .models import Employee
        emp = Employee.objects.filter(user_id=instance.id).first()
        if not emp:
            return
        group_names = set(instance.groups.values_list('name', flat=True))
        if GROUP_SUPER_ADMIN in group_names or GROUP_ADMIN in group_names:
            new_role = 'Admin'
        elif GROUP_HR in group_names:
            new_role = 'HR'
        elif GROUP_EMPLOYEE in group_names:
            new_role = 'Employee'
        else:
            return

        if emp.role != new_role:
            _SYNCING_ROLE = True
            emp.role = new_role
            emp.save(update_fields=['role', 'updated_at'])
    except Exception as exc:
        logger.debug('Employee role sync skipped for user %s: %s', getattr(instance, 'username', None), exc)
    finally:
        _SYNCING_ROLE = False
