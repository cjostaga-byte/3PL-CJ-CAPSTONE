import json
import re
import time
from django.db import transaction
from django.utils.text import slugify
from rest_framework import serializers
from django.contrib.auth.models import User
from django.conf import settings
from .models import Hub, Employee, EditRequest, LeaveRequest, Attendance, ManualAttendance, LiveLocation, EmployeeDocument, Payroll, ActivityLog, SecurityAlert, HRPermission, SavedImage, PaymentAccount
from django.http import QueryDict

from .media_urls import absolute_media_url


def managed_hub_ids_for_hr(employee):
    """Return hub IDs an HR user is allowed to manage, or None for non-HR (unrestricted)."""
    if not employee or employee.role != 'HR':
        return None
    try:
        perms = employee.hr_permissions
        hub_ids = list(perms.managed_hubs.values_list('id', flat=True))
        if perms.access_type == 'Single' and not hub_ids and employee.hub_id:
            return [employee.hub_id]
        return hub_ids
    except HRPermission.DoesNotExist:
        return [employee.hub_id] if employee.hub_id else []


class HRPermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = HRPermission
        fields = [
            'id', 'hr_employee', 'can_view_employees', 'can_edit_employee_info',
            'can_edit_payslip', 'can_delete_employees', 'can_reset_password',
            'can_enable_employee_edit', 'access_type', 'managed_hubs', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

class HubSerializer(serializers.ModelSerializer):
    employee_count = serializers.SerializerMethodField()

    class Meta:
        model = Hub
        fields = ['id', 'name', 'location', 'address', 'latitude', 'longitude', 'city', 'company', 'employee_count']

    def get_employee_count(self, obj):
        annotated = getattr(obj, '_employee_count', None)
        if annotated is not None:
            return annotated
        return obj.employees.count()

    def validate(self, attrs):
        # Set default values if not sent in payload or empty
        if not attrs.get('company'):
            attrs['company'] = 'J&T Express'
        if not attrs.get('city'):
            attrs['city'] = 'Quezon'
        if not attrs.get('location'):
            attrs['location'] = attrs.get('city') or 'Quezon'
        if not attrs.get('address'):
            attrs['address'] = attrs.get('city') or 'Default Address'
        if attrs.get('latitude') in [None, '']:
            attrs['latitude'] = 14.5995
        if attrs.get('longitude') in [None, '']:
            attrs['longitude'] = 120.9842

        # Hub has required model fields without defaults (latitude/longitude in particular).
        # Frontend payloads may send strings; DRF will raise 400 if types are invalid.
        required = ['name', 'location', 'address', 'latitude', 'longitude', 'city', 'company']
        errors = {}
        for f in required:
            if attrs.get(f, None) in [None, '']:
                errors[f] = 'This field is required.'

        # Coerce lat/lng to float (accept numbers or numeric strings)
        for key in ['latitude', 'longitude']:
            if key in attrs and attrs[key] not in [None, '']:
                try:
                    attrs[key] = float(attrs[key])
                except (TypeError, ValueError):
                    errors[key] = 'Must be a valid number.'

        if errors:
            raise serializers.ValidationError(errors)

        return attrs


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'first_name', 'last_name']

class AttendanceSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    jtp_code = serializers.CharField(source='employee.jtp_code', read_only=True)
    hub_name = serializers.CharField(source='employee.hub.name', read_only=True)
    city = serializers.CharField(source='employee.hub.city', read_only=True)

    clock_in_image = serializers.SerializerMethodField()
    clock_out_image = serializers.SerializerMethodField()

    permanent_clock_in_image_url = serializers.SerializerMethodField()
    permanent_clock_out_image_url = serializers.SerializerMethodField()

    # NEW FIELDS FOR MOBILE DTR
    total_hours = serializers.SerializerMethodField()
    clock_in_location = serializers.SerializerMethodField()
    clock_out_location = serializers.SerializerMethodField()
    is_approved = serializers.BooleanField(read_only=True)
    approved_by = serializers.SerializerMethodField()
    approved_at = serializers.DateTimeField(read_only=True)

    class Meta:
        model = Attendance
        fields = [
            'id',
            'employee',
            'employee_name',
            'jtp_code',
            'hub_name',
            'city',

            'date',
            'status',

            'clock_in_time',
            'clock_out_time',

            'clock_in_image',
            'clock_out_image',

            'permanent_clock_in_image_url',
            'permanent_clock_out_image_url',

            # GPS
            'clock_in_latitude',
            'clock_in_longitude',
            'clock_out_latitude',
            'clock_out_longitude',

            # Calculated
            'clock_in_location',
            'clock_out_location',
            'total_hours',
            'is_approved',
            'approved_by',
            'approved_at',
        ]

    def _get_saved_image(self, obj, image_type):
        prefetched = getattr(obj, '_prefetched_objects_cache', {}).get('saved_images')
        if prefetched is not None:
            for img in prefetched:
                if img.image_type == image_type:
                    return img
            return None
        cache_attr = f'_cached_saved_{image_type}'
        if hasattr(obj, cache_attr):
            return getattr(obj, cache_attr)
        saved = SavedImage.objects.only('id', 'image_type', 'attendance_id').filter(attendance=obj, image_type=image_type).first()
        setattr(obj, cache_attr, saved)
        return saved

    def get_permanent_clock_in_image_url(self, obj):
        saved_image = self._get_saved_image(obj, 'clock_in')
        if saved_image:
            return absolute_media_url(
                self.context.get('request'),
                f"/api/saved-images/{saved_image.id}/"
            )
        return None

    def get_permanent_clock_out_image_url(self, obj):
        saved_image = self._get_saved_image(obj, 'clock_out')
        if saved_image:
            return absolute_media_url(
                self.context.get('request'),
                f"/api/saved-images/{saved_image.id}/"
            )
        return None

    def get_clock_in_image(self, obj):
        saved = self._get_saved_image(obj, 'clock_in')
        if saved:
            return absolute_media_url(
                self.context.get('request'),
                f"/api/saved-images/{saved.id}/"
            )

        if obj.clock_in_image:
            return absolute_media_url(
                self.context.get('request'),
                obj.clock_in_image.url
            )

        return None

    def get_clock_out_image(self, obj):
        saved = self._get_saved_image(obj, 'clock_out')
        if saved:
            return absolute_media_url(
                self.context.get('request'),
                f"/api/saved-images/{saved.id}/"
            )

        if obj.clock_out_image:
            return absolute_media_url(
                self.context.get('request'),
                obj.clock_out_image.url
            )

        return None

    # =====================================
    # NEW METHODS
    # =====================================

    def get_total_hours(self, obj):
        if obj.clock_in_time and obj.clock_out_time:
            diff = obj.clock_out_time - obj.clock_in_time
            return round(diff.total_seconds() / 3600, 2)
        return 0

    def get_approved_by(self, obj):
        if getattr(obj, 'approved_by', None):
            try:
                return obj.approved_by.username
            except Exception:
                return None
        return None

    def get_clock_in_location(self, obj):
        if obj.clock_in_latitude and obj.clock_in_longitude:
            return {
                "latitude": float(obj.clock_in_latitude),
                "longitude": float(obj.clock_in_longitude)
            }
        return None

    def get_clock_out_location(self, obj):
        if obj.clock_out_latitude and obj.clock_out_longitude:
            return {
                "latitude": float(obj.clock_out_latitude),
                "longitude": float(obj.clock_out_longitude)
            }
        return None
# ✅ DEFINE THIS FIRST
class ManualAttendanceSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    jtp_code = serializers.CharField(source='employee.jtp_code', read_only=True)
    hub_name = serializers.CharField(source='employee.hub.name', read_only=True)
    hub = serializers.IntegerField(source='employee.hub.id', read_only=True)
    clock_in_image = serializers.SerializerMethodField()
    clock_out_image = serializers.SerializerMethodField()

    def get_clock_in_image(self, obj):
        if obj.clock_in_image:
            return absolute_media_url(self.context.get('request'), obj.clock_in_image.url)
        return obj.photo_url or None

    def get_clock_out_image(self, obj):
        if obj.clock_out_image:
            return absolute_media_url(self.context.get('request'), obj.clock_out_image.url)
        return None

    class Meta:
        model = ManualAttendance
        fields = [
            'id',
            'employee',
            'employee_name',
            'employee_id',
            'jtp_code',
            'hub',
            'hub_name',
            'date',
            'status',
            'clock_in_time',
            'clock_out_time',
            'clock_in_image',
            'clock_out_image',
            'photo_url',
            'is_approved',
            'created_at',
            'updated_at',
        ]


class EmployeeDocumentSerializer(serializers.ModelSerializer):
    file_url = serializers.SerializerMethodField()

    # Writable fields for POST/PUT/PATCH
    employee = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(),
    )
    file = serializers.FileField(write_only=True, required=True, allow_empty_file=False)
    file_name = serializers.CharField(required=False, allow_blank=True)
    document_type = serializers.CharField(required=False, default='document')

    class Meta:
        model = EmployeeDocument
        fields = [
            'id',
            'employee',
            'file',
            'file_url',
            'file_name',
            'file_size',
            'uploaded_at',
            'document_type',
        ]
        read_only_fields = ['id', 'file_url', 'file_size', 'uploaded_at']

    def get_file_url(self, obj):
        if obj.file:
            return absolute_media_url(self.context.get('request'), obj.file.url)
        return None



class EmployeeLiteSerializer(serializers.ModelSerializer):
    """Ultra-lightweight serializer for lookup tables and dropdowns (no images/PII)."""

    hub_name = serializers.CharField(source='hub.name', read_only=True)
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = [
            'id', 'firstname', 'lastname', 'middle_initial', 'full_name',
            'employee_id', 'jtp_code', 'position', 'role', 'status',
            'employment_type', 'hub', 'hub_name', 'is_active', 'can_login',
        ]

    def get_full_name(self, obj):
        return f"{obj.firstname} {obj.middle_initial} {obj.lastname}".strip()


class EmployeeListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list endpoints — avoids nested attendance/documents."""

    hub_name = serializers.CharField(source='hub.name', read_only=True)
    full_name = serializers.SerializerMethodField()
    profile_image = serializers.SerializerMethodField()
    profile_image_url = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = [
            'id', 'user', 'firstname', 'lastname', 'middle_initial',
            'place_of_birth', 'date_of_birth', 'gender', 'nationality', 'marital_status',
            'email_address', 'phone_number', 'region', 'province',
            'city_municipality', 'barangay', 'zip_code', 'position', 'employment_type',
            'status', 'role', 'hub', 'hub_name', 'hired_date', 'jtp_code', 'employee_id',
            'emergency_contact_name', 'emergency_contact_phone', 'tin', 'sss', 'philhealth',
            'pagibig', 'can_login', 'can_edit_info', 'is_active', 'created_at', 'updated_at',
            'last_activity', 'full_name', 'profile_image', 'profile_image_url',
        ]

    def get_full_name(self, obj):
        return f"{obj.firstname} {obj.middle_initial} {obj.lastname}".strip()

    def _get_profile_saved(self, obj):
        prefetched = getattr(obj, '_prefetched_objects_cache', {}).get('saved_images')
        if prefetched is not None:
            return prefetched[0] if prefetched else None
        return obj.saved_images.filter(image_type='profile').order_by('-id').only('id').first()

    def _profile_url(self, obj):
        saved = self._get_profile_saved(obj)
        if saved:
            return absolute_media_url(self.context.get('request'), f"/api/saved-images/{saved.id}/")
        if obj.profile_image:
            return absolute_media_url(self.context.get('request'), obj.profile_image.url)
        return None

    def get_profile_image_url(self, obj):
        return self._profile_url(obj)

    def get_profile_image(self, obj):
        return self._profile_url(obj)


class EmployeeSerializer(serializers.ModelSerializer):
    hub_name = serializers.CharField(source='hub.name', read_only=True)
    hub_id = serializers.PrimaryKeyRelatedField(
        queryset=Hub.objects.all(),
        source='hub',
        write_only=True,
        required=False,
        allow_null=True,
        label='Hub ID'
    )
    user_info = UserSerializer(source='user', read_only=True)

    attendance_history = serializers.SerializerMethodField()
    documents = serializers.SerializerMethodField()
    hr_permissions = HRPermissionSerializer(read_only=True)

    profile_image_url = serializers.SerializerMethodField()
    permanent_profile_image_url = serializers.SerializerMethodField()
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = Employee
        fields = '__all__'

        extra_kwargs = {
            'employment_type': {'required': False},
            'status': {'required': False},
            'hub': {'required': False},
            'hired_date': {'required': False},
            'can_login': {'required': False}
        }
    
    def get_attendance_history(self, obj):
        if self.context.get('include_attendance', False):
            return AttendanceSerializer(obj.attendance_records.all(), many=True, context=self.context).data
        return []

    def get_documents(self, obj):
        if self.context.get('include_documents', False):
            return EmployeeDocumentSerializer(obj.documents.all(), many=True, context=self.context).data
        return []

    def validate(self, data):
        """Automatically disable login for Blacklist and Resign employees"""
        status = data.get('status')
        if status in ['Blacklist', 'Resign']:
            data['can_login'] = False
        return data
    
    def get_full_name(self, obj):
        return f"{obj.firstname} {obj.middle_initial} {obj.lastname}".strip()

    def _get_profile_saved_image(self, obj):
        if hasattr(obj, '_cached_profile_saved_image'):
            return obj._cached_profile_saved_image
        prefetched = getattr(obj, '_prefetched_objects_cache', {}).get('saved_images')
        if prefetched is not None:
            found = None
            for s in prefetched:
                if s.image_type == 'profile':
                    found = s
                    break
            obj._cached_profile_saved_image = found
            return found
        found = obj.saved_images.only('id', 'image_type', 'employee_id').filter(image_type='profile').order_by('-id').first()
        obj._cached_profile_saved_image = found
        return found

    def get_profile_image_url(self, obj):
        saved = self._get_profile_saved_image(obj)
        if saved:
            return absolute_media_url(self.context.get('request'), f"/api/saved-images/{saved.id}/")
        if obj.profile_image:
            return absolute_media_url(self.context.get('request'), obj.profile_image.url)
        return None

    def get_permanent_profile_image_url(self, obj):
        saved = self._get_profile_saved_image(obj)
        if saved:
            return absolute_media_url(self.context.get('request'), f"/api/saved-images/{saved.id}/")
        return None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        req = self.context.get('request')
        
        saved = self._get_profile_saved_image(instance)
        if saved:
            data['profile_image'] = absolute_media_url(req, f"/api/saved-images/{saved.id}/")
        else:
            pi = data.get('profile_image')
            if isinstance(pi, str) and pi.startswith('/'):
                data['profile_image'] = absolute_media_url(req, pi)
        
        return data

class EmployeeCreateSerializer(serializers.ModelSerializer):
    username = serializers.CharField(write_only=True, required=False)
    password = serializers.CharField(write_only=True, required=False)
    hr_permissions = serializers.JSONField(write_only=True, required=False)
    
    FIELD_NAME_MAP = {
        'firstName': 'firstname',
        'lastName': 'lastname',
        'middleInitial': 'middle_initial',
        'placeOfBirth': 'place_of_birth',
        'dateOfBirth': 'date_of_birth',
        'maritalStatus': 'marital_status',
        'email': 'email_address',
        'phone': 'phone_number',
        'region': 'region',
        'province': 'province',
        'cityMunicipality': 'city_municipality',
        'barangay': 'barangay',
        'zipCode': 'zip_code',
        'employmentType': 'employment_type',
        'hireDate': 'hired_date',
        'jtpCode': 'jtp_code',
        'employeeId': 'employee_id',
        'emergencyContactName': 'emergency_contact_name',
        'emergencyContactPhone': 'emergency_contact_phone',
        'canEditInfo': 'can_edit_info',
        'isActive': 'is_active',
        'profileImage': 'profile_image',
        'philHealth': 'philhealth',
        'pagIbig': 'pagibig',
        'canLogin': 'can_login',
    }
    

    class Meta:
        model = Employee
        fields = '__all__'
    
    def to_internal_value(self, data):
        # Normalize incoming data which may be a QueryDict (multipart/form-data)
        # QueryDict when cast to dict produces lists for each key. Convert
        # single-item lists to plain values so serializer field validators
        # receive scalars instead of lists.
        mutable_data = {}
        if isinstance(data, QueryDict):
            for key in data.keys():
                values = data.getlist(key)
                if len(values) == 1:
                    mutable_data[key] = values[0]
                else:
                    mutable_data[key] = values
        else:
            # Regular dict-like input (could contain lists)
            for key, val in dict(data).items():
                if isinstance(val, (list, tuple)) and len(val) == 1:
                    mutable_data[key] = val[0]
                else:
                    mutable_data[key] = val

        for source_key, target_key in self.FIELD_NAME_MAP.items():
            if source_key in mutable_data:
                mutable_data[target_key] = mutable_data.pop(source_key)

        if mutable_data.get('email_address') in ('', None, 'null'):
            mutable_data['email_address'] = None
        if mutable_data.get('phone_number') in ('', None, 'null'):
            mutable_data['phone_number'] = None

        # Note: 'drivers_license_expiry' was removed from the model; keep only existing date fields
        date_fields = ['date_of_birth', 'hired_date']
        for field in date_fields:
            if mutable_data.get(field) in ('', None, 'null'):
                mutable_data[field] = None

        for boolean_field in ['can_login', 'can_edit_info', 'is_active']:
            if mutable_data.get(boolean_field) in ('true', '1', 1, True):
                mutable_data[boolean_field] = True
            elif mutable_data.get(boolean_field) in ('false', '0', 0, False, ''):
                mutable_data[boolean_field] = False

        if 'hr_permissions' in mutable_data and isinstance(mutable_data['hr_permissions'], str):
            try:
                mutable_data['hr_permissions'] = json.loads(mutable_data['hr_permissions'])
            except (json.JSONDecodeError, TypeError):
                pass

        return super().to_internal_value(mutable_data)

    def validate_username(self, value):
        if value:
            cleaned = value.strip()
            qs = User.objects.filter(username__iexact=cleaned)
            if self.instance and getattr(self.instance, 'user_id', None):
                qs = qs.exclude(pk=self.instance.user_id)
            if qs.exists():
                raise serializers.ValidationError("Username is already taken. Please choose another.")
            return cleaned
        return value

    def validate_phone_number(self, value):
        if value:
            digits = re.sub(r'\D', '', str(value))
            if len(digits) != 11:
                raise serializers.ValidationError("Phone number must be exactly 11 digits.")
            return digits
        return value

    def validate_emergency_contact_phone(self, value):
        if value:
            digits = re.sub(r'\D', '', str(value))
            if len(digits) != 11:
                raise serializers.ValidationError("Emergency contact number must be exactly 11 digits.")
            return digits
        return value

    def validate_email_address(self, value):
        if value:
            value = value.strip()
            if '@' not in value:
                value = f"{value}@gmail.com"
        return value

    def validate(self, data):
        request = self.context.get('request')
        role = data.get('role', 'Employee')
        requester = getattr(getattr(request, 'user', None), 'employee', None) if request else None

        if requester and requester.role == 'HR':
            if role in ['Admin', 'HR']:
                raise serializers.ValidationError({'role': 'HR cannot create Admin or HR accounts.'})
            hub = data.get('hub')
            allowed = managed_hub_ids_for_hr(requester)
            if allowed is not None and hub:
                hub_id = hub.id if hasattr(hub, 'id') else hub
                if hub_id not in allowed:
                    raise serializers.ValidationError({'hub': 'You can only assign employees to hubs you manage.'})

        if role == 'HR':
            # Only require hr_permissions when CREATING a new HR employee (no instance).
            # When updating an existing HR employee the permissions may already exist.
            is_update = self.instance is not None
            hr_perms = self.initial_data.get('hr_permissions')
            if isinstance(hr_perms, str):
                try:
                    hr_perms = json.loads(hr_perms)
                except (json.JSONDecodeError, TypeError):
                    hr_perms = None
            if not is_update and (not hr_perms or not hr_perms.get('managed_hubs')):
                raise serializers.ValidationError({'hr_permissions': 'Select at least one hub for HR staff to manage.'})

        return data
    
    def create(self, validated_data):
        username = validated_data.pop('username', None)
        password = validated_data.pop('password', None)
        hr_perms_data = validated_data.pop('hr_permissions', None)
        role = validated_data.get('role', 'Employee')
        is_staff = role in ['HR', 'Admin']

        # Auto-generate employee_id if missing/empty (respect 20-char column limit)
        raw_emp_id = validated_data.get('employee_id') or validated_data.get('jtp_code') or f'EMP{int(time.time())}'
        validated_data['employee_id'] = str(raw_emp_id)[:20]

        with transaction.atomic():
            employee = Employee.objects.create(**validated_data)

            if password:
                if not username:
                    base_username = validated_data.get('jtp_code') or validated_data.get('employee_id') or slugify(f"{employee.firstname}-{employee.lastname}") or 'user'
                    username = base_username
                    count = 1
                    while User.objects.filter(username__iexact=username).exists():
                        username = f"{base_username}{count}"
                        count += 1

                if User.objects.filter(username__iexact=username).exists():
                    raise serializers.ValidationError({'username': 'Username is already taken. Please choose another.'})

                user = User.objects.create_user(
                    username=username,
                    password=password,
                    first_name=employee.firstname,
                    last_name=employee.lastname,
                    is_staff=is_staff,
                    is_superuser=(role == 'Admin')
                )
                employee.user = user
                employee.save()

            if role == 'HR' and hr_perms_data:
                access_type = hr_perms_data.get('access_type', 'Single')
                managed_hubs_ids = hr_perms_data.get('managed_hubs', [])
                
                hr_perm, _ = HRPermission.objects.get_or_create(hr_employee=employee)
                hr_perm.access_type = access_type
                hr_perm.save()
                
                if managed_hubs_ids:
                    hr_perm.managed_hubs.set(managed_hubs_ids)

        return employee

    def update(self, instance, validated_data):
        """Handle partial/full updates.  Pops non-model fields before saving."""
        # Pop serializer-only fields that are not model attributes
        username = validated_data.pop('username', None)
        password = validated_data.pop('password', None)
        hr_perms_data = validated_data.pop('hr_permissions', None)

        # Apply all validated model fields to the instance
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        # Update the linked User account if it exists
        linked_user = getattr(instance, 'user', None)
        if linked_user:
            changed = False
            if password:
                linked_user.set_password(password)
                changed = True
            if username and linked_user.username != username:
                linked_user.username = username
                changed = True
            # Keep first/last name in sync
            if linked_user.first_name != instance.firstname:
                linked_user.first_name = instance.firstname
                changed = True
            if linked_user.last_name != instance.lastname:
                linked_user.last_name = instance.lastname
                changed = True
            # Sync is_staff / is_superuser based on role
            role = instance.role
            is_staff = role in ['HR', 'Admin']
            is_superuser = role == 'Admin'
            if linked_user.is_staff != is_staff:
                linked_user.is_staff = is_staff
                changed = True
            if linked_user.is_superuser != is_superuser:
                linked_user.is_superuser = is_superuser
                changed = True
            if changed:
                linked_user.save()

        # Update HRPermission if provided
        if instance.role == 'HR' and hr_perms_data:
            access_type = hr_perms_data.get('access_type', 'Single')
            managed_hubs_ids = hr_perms_data.get('managed_hubs', [])
            hr_perm, _ = HRPermission.objects.get_or_create(hr_employee=instance)
            hr_perm.access_type = access_type
            hr_perm.save()
            if managed_hubs_ids:
                hr_perm.managed_hubs.set(managed_hubs_ids)

        return instance


class PayrollSerializer(serializers.ModelSerializer):
    fullname = serializers.SerializerMethodField()
    full_name = serializers.CharField(source='employee.full_name', read_only=True)
    position = serializers.CharField(source='employee.position', read_only=True)
    date_hired = serializers.DateField(source='employee.hired_date', read_only=True)
    jtp_code = serializers.CharField(source='employee.jtp_code', read_only=True)
    hub = serializers.SerializerMethodField()
    hub_name = serializers.CharField(source='employee.hub.name', read_only=True)
    profile_image = serializers.SerializerMethodField()
    profile_image_url = serializers.SerializerMethodField()
    payslip_period = serializers.SerializerMethodField()
    payslip_image_url = serializers.SerializerMethodField()
    total_earnings = serializers.SerializerMethodField()
    total_deductions = serializers.SerializerMethodField()
    total_government_deductions = serializers.SerializerMethodField()

    tin = serializers.CharField(source='employee.tin', read_only=True)
    sss_no = serializers.CharField(source='employee.sss', read_only=True)
    philhealth_no = serializers.CharField(source='employee.philhealth', read_only=True)
    pagibig_no = serializers.CharField(source='employee.pagibig', read_only=True)

    # compute attendance summary live so UI always shows accurate values
    total_hours = serializers.SerializerMethodField()
    overtime_hours = serializers.SerializerMethodField()
    lates = serializers.SerializerMethodField()
    absences = serializers.SerializerMethodField()

    # Government deduction percents (writable overrides) and computed amounts (derived)
    sss_percent = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)
    philhealth_percent = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)
    pagibig_percent = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)

    sss_deduction = serializers.SerializerMethodField()
    philhealth_deduction = serializers.SerializerMethodField()
    pagibig_deduction = serializers.SerializerMethodField()
    
    class Meta:
        model = Payroll
        fields = [
            'id', 'fullname', 'full_name', 'jtp_code', 'position', 'date_hired', 'hub', 'hub_name',
            'tin', 'sss_no', 'philhealth_no', 'pagibig_no',
            'net_pay', 'status',
            'employee', 'period_start', 'period_end', 'payslip_period',
            'total_hours', 'overtime_hours', 'lates', 'absences',
            # Earnings
            'standard_pay', 'basic_salary', 'overtime_pay', 'night_differential', 'ndot',
            'rest_day', 'rest_day_ot', 'rest_day_nd', 'rest_day_ndot',
            'special_holiday', 'special_holiday_ot', 'special_holiday_nd', 'special_holiday_ndot',
            'legal_holiday', 'legal_holiday_ot', 'legal_holiday_nd', 'legal_holiday_ndot',
            'legal_holiday_rd', 'legal_holiday_rdot', 'legal_holiday_rdnd', 'legal_holiday_rdndot',
            'incentives', 'adjustment', 'gas', 'load', 'other_allowance', 'rewards_adjustments', 'kpi',
            'allowances',
            # Deductions
            'late', 'id_deduction', 'uniform', 'insurance', 'surety_bond', 'convenience_fee', 'general_deduction',
            'total_earnings', 'deduction_details', 'total_deductions',
            # derived government deduction fields (percent + amount)
            'sss_percent', 'sss_deduction',
            'philhealth_percent', 'philhealth_deduction',
            'pagibig_percent', 'pagibig_deduction',
            'total_government_deductions',
            'payslip_image', 'payslip_image_url',
            'profile_image', 'profile_image_url',
            'created_at', 'updated_at'
        ]
    
    def get_fullname(self, obj):
        if obj.employee:
            firstname = getattr(obj.employee, 'firstname', '') or ''
            lastname = getattr(obj.employee, 'lastname', '') or ''
            return f"{firstname} {lastname}".strip()
        return ''

    def get_hub(self, obj):
        if obj.employee and getattr(obj.employee, 'hub', None):
            return obj.employee.hub.name or ''
        return ''

    def get_profile_image(self, obj):
        if not getattr(obj, 'employee', None):
            return None
        if hasattr(obj.employee, '_cached_profile_img_url'):
            return obj.employee._cached_profile_img_url
        url = None
        prefetched = getattr(obj.employee, '_prefetched_objects_cache', {}).get('saved_images')
        if prefetched is not None:
            for s in prefetched:
                if s.image_type == 'profile':
                    url = absolute_media_url(self.context.get('request'), f"/api/saved-images/{s.id}/")
                    break
        else:
            saved = obj.employee.saved_images.only('id', 'image_type', 'employee_id').filter(image_type='profile').order_by('-id').first()
            if saved:
                url = absolute_media_url(self.context.get('request'), f"/api/saved-images/{saved.id}/")
        if not url and obj.employee.profile_image:
            url = absolute_media_url(self.context.get('request'), obj.employee.profile_image.url)
        obj.employee._cached_profile_img_url = url
        return url

    def get_profile_image_url(self, obj):
        return self.get_profile_image(obj)

    def get_payslip_period(self, obj):
        if obj.period_start and obj.period_end:
            return f"{obj.period_start} - {obj.period_end}"
        return None

    def get_total_earnings(self, obj):
        return float(
            (obj.standard_pay or 0) +
            (obj.basic_salary or 0) +
            (obj.overtime_pay or 0) +
            (obj.night_differential or 0) +
            (obj.ndot or 0) +
            (obj.rest_day or 0) +
            (obj.rest_day_ot or 0) +
            (obj.rest_day_nd or 0) +
            (obj.rest_day_ndot or 0) +
            (obj.special_holiday or 0) +
            (obj.special_holiday_ot or 0) +
            (obj.special_holiday_nd or 0) +
            (obj.special_holiday_ndot or 0) +
            (obj.legal_holiday or 0) +
            (obj.legal_holiday_ot or 0) +
            (obj.legal_holiday_nd or 0) +
            (obj.legal_holiday_ndot or 0) +
            (obj.legal_holiday_rd or 0) +
            (obj.legal_holiday_rdot or 0) +
            (obj.legal_holiday_rdnd or 0) +
            (obj.legal_holiday_rdndot or 0) +
            (obj.incentives or 0) +
            (obj.adjustment or 0) +
            (obj.gas or 0) +
            (obj.load or 0) +
            (obj.other_allowance or 0) +
            (obj.rewards_adjustments or 0) +
            (obj.kpi or 0) +
            (obj.allowances or 0)
        )

    def get_total_deductions(self, obj):
        deductions = (
            float(obj.late or 0) +
            float(obj.sss_deduction or 0) +
            float(obj.philhealth_deduction or 0) +
            float(obj.pagibig_deduction or 0) +
            float(obj.id_deduction or 0) +
            float(obj.uniform or 0) +
            float(obj.insurance or 0) +
            float(obj.surety_bond or 0) +
            float(obj.convenience_fee or 0) +
            float(obj.general_deduction or 0)
        )
        if isinstance(obj.deduction_details, dict):
            deductions += sum(float(value or 0) for value in obj.deduction_details.values())
        return float(deductions)

    def _get_total_earnings_decimal(self, obj):
        if hasattr(obj, '_cached_total_earnings_dec'):
            return obj._cached_total_earnings_dec
        from decimal import Decimal
        val = Decimal(str(self.get_total_earnings(obj)))
        obj._cached_total_earnings_dec = val
        return val

    def _resolve_gov_rates(self, obj):
        """Return dict of percents for sss/philhealth/pagibig (floats)."""
        if hasattr(obj, '_cached_gov_rates'):
            return obj._cached_gov_rates
        FALLBACK = {'sss': 4.5, 'philhealth': 2.75, 'pagibig': 1.0}
        result = FALLBACK
        try:
            hub = getattr(obj.employee, 'hub', None)
            # Prefer Hub model explicit fields when provided
            if hub:
                s = float(getattr(hub, 'sss_rate', 0) or 0)
                ph = float(getattr(hub, 'philhealth_rate', 0) or 0)
                pg = float(getattr(hub, 'pagibig_rate', 0) or 0)
                if s > 0 or ph > 0 or pg > 0:
                    result = {'sss': s or FALLBACK['sss'], 'philhealth': ph or FALLBACK['philhealth'], 'pagibig': pg or FALLBACK['pagibig']}
                    obj._cached_gov_rates = result
                    return result

            hub_key = getattr(hub, 'name', None) if hub else None
            cfg = getattr(settings, 'HUB_DEDUCTION_RATES', None)
            default_cfg = getattr(settings, 'DEFAULT_GOV_RATES', None)
            if cfg and hub_key and hub_key in cfg:
                result = cfg.get(hub_key)
                obj._cached_gov_rates = result
                return result
            if default_cfg:
                result = default_cfg
        except Exception:
            pass
        obj._cached_gov_rates = result
        return result

    def _get_effective_percent(self, obj, key):
        """Return payroll stored percent when >0, otherwise resolve from hub/settings fallback."""
        try:
            if key == 'sss':
                val = getattr(obj, 'sss_percent', None)
            elif key == 'philhealth':
                val = getattr(obj, 'philhealth_percent', None)
            else:
                val = getattr(obj, 'pagibig_percent', None)

            if val is not None and float(val) > 0:
                return float(val)
        except Exception:
            pass

        rates = self._resolve_gov_rates(obj)
        mapping = {'sss': 'sss', 'philhealth': 'philhealth', 'pagibig': 'pagibig'}
        return float(rates.get(mapping.get(key, key), 4.5 if key == 'sss' else 2.75 if key == 'philhealth' else 1.0))

    def get_sss_deduction(self, obj):
        from decimal import Decimal, ROUND_HALF_UP
        total = self._get_total_earnings_decimal(obj)
        pct = Decimal(str(self._get_effective_percent(obj, 'sss'))) / Decimal('100')
        return float((total * pct).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

    def get_philhealth_deduction(self, obj):
        from decimal import Decimal, ROUND_HALF_UP
        total = self._get_total_earnings_decimal(obj)
        pct = Decimal(str(self._get_effective_percent(obj, 'philhealth'))) / Decimal('100')
        return float((total * pct).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

    def get_pagibig_deduction(self, obj):
        from decimal import Decimal, ROUND_HALF_UP
        total = self._get_total_earnings_decimal(obj)
        pct = Decimal(str(self._get_effective_percent(obj, 'pagibig'))) / Decimal('100')
        return float((total * pct).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

    def to_representation(self, instance):
        data = super().to_representation(instance)

        try:
            data['sss_percent'] = float(self._get_effective_percent(instance, 'sss'))
            data['philhealth_percent'] = float(self._get_effective_percent(instance, 'philhealth'))
            data['pagibig_percent'] = float(self._get_effective_percent(instance, 'pagibig'))
        except Exception:
            pass

        req = self.context.get('request')

        img = data.get('payslip_image')
        if isinstance(img, str) and img.startswith('/'):
            data['payslip_image'] = absolute_media_url(req, img)

        return data

    def validate(self, attrs):
        errors = {}
        for key in ('sss_percent', 'philhealth_percent', 'pagibig_percent'):
            if key in attrs and attrs.get(key) is not None:
                try:
                    v = float(attrs.get(key))
                    if v < 0 or v > 100:
                        errors[key] = 'Must be between 0 and 100'
                except Exception:
                    errors[key] = 'Invalid number'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def get_total_government_deductions(self, obj):
        # legacy model fields should not be used here; government deductions are computed from earnings
        return float(
            (self.get_sss_deduction(obj) or 0) +
            (self.get_philhealth_deduction(obj) or 0) +
            (self.get_pagibig_deduction(obj) or 0)
        )

    def get_payslip_image_url(self, obj):
        if not getattr(obj, 'employee', None):
            return None
        # In-memory placeholders have no saved payslip records
        if getattr(obj, 'id', None) is None:
            return None
        prefetched = getattr(obj.employee, '_prefetched_objects_cache', {}).get('saved_images')
        if prefetched is not None:
            p_str = str(obj.period_start) if obj.period_start else ''
            for s in prefetched:
                if s.image_type == 'payslip' and (not p_str or p_str in (s.description or '')):
                    return absolute_media_url(self.context.get('request'), f"/api/saved-images/{s.id}/")
        else:
            saved = SavedImage.objects.only('id', 'image_type', 'employee_id').filter(
                employee=obj.employee,
                image_type='payslip'
            )
            if obj.period_start:
                saved = saved.filter(description__contains=str(obj.period_start))
            saved = saved.first()
            if saved:
                return absolute_media_url(self.context.get('request'), f"/api/saved-images/{saved.id}/")
            
        if obj.payslip_image:
            return absolute_media_url(self.context.get('request'), obj.payslip_image.url)
        return None

    def _get_cumulative_start(self, obj):
        from datetime import date
        return date(obj.period_end.year, obj.period_end.month, 1)

    def _get_attendance_summary(self, obj):
        if hasattr(obj, '_cached_summary'):
            return obj._cached_summary

        stored_total = getattr(obj, 'total_hours', None)
        stored_ot = getattr(obj, 'overtime_hours', None)
        stored_late = getattr(obj, 'lates', None)
        stored_absent = getattr(obj, 'absences', None)

        # Optimization: use precomputed summary if total_hours is set (including 0.0)
        # or if this is a placeholder without a persisted ID
        if stored_total is not None or getattr(obj, 'id', None) is None or not getattr(obj, 'period_end', None):
            summary = {
                'total_hours': float(stored_total or 0),
                'overtime_hours': float(stored_ot or 0),
                'lates': int(stored_late or 0),
                'absences': int(stored_absent or 0),
            }
            obj._cached_summary = summary
            return summary

        try:
            from datetime import timedelta
            cumulative_start = self._get_cumulative_start(obj)
            qs = obj.employee.attendance_records.filter(
                date__gte=cumulative_start,
                date__lte=obj.period_end
            ).values('clock_in_time', 'clock_out_time', 'date')

            total_seconds = 0.0
            overtime_seconds = 0.0
            lates = 0
            STANDARD_DAY_HOURS = 8
            LATE_HOUR = 10
            from django.utils import timezone as djtz
            today = djtz.now().date()
            present_days = set()

            for a in qs:
                ci = a['clock_in_time']
                co = a['clock_out_time']
                d = a['date']
                if ci:
                    present_days.add(d)
                    if getattr(ci, 'hour', 0) >= LATE_HOUR:
                        lates += 1
                    if co:
                        diff = (co - ci).total_seconds()
                        if diff > 0:
                            total_seconds += diff
                            hours = diff / 3600.0
                            if hours > STANDARD_DAY_HOURS:
                                overtime_seconds += (hours - STANDARD_DAY_HOURS) * 3600.0
                    elif d == today:
                        try:
                            diff = (djtz.now() - ci).total_seconds()
                            if diff > 0:
                                total_seconds += diff
                        except Exception:
                            pass

            def count_weekdays(start, end):
                days = 0
                cur = start
                while cur <= end:
                    if cur.weekday() < 5:
                        days += 1
                    cur += timedelta(days=1)
                return days

            working_days = count_weekdays(cumulative_start, obj.period_end)
            approved_leaves = LeaveRequest.objects.filter(
                employee=obj.employee,
                status='approved',
                start_date__lte=obj.period_end,
                end_date__gte=cumulative_start
            ).values_list('start_date', 'end_date')

            leave_days = 0
            for ls, le in approved_leaves:
                overlap_start = max(ls, cumulative_start)
                overlap_end = min(le, obj.period_end)
                if overlap_start <= overlap_end:
                    leave_days += count_weekdays(overlap_start, overlap_end)

            absences_count = max(0, working_days - len(present_days) - leave_days)

            summary = {
                'total_hours': float(round(total_seconds / 3600.0, 2)),
                'overtime_hours': float(round(overtime_seconds / 3600.0, 2)),
                'lates': int(lates),
                'absences': int(absences_count),
            }
        except Exception:
            summary = {
                'total_hours': float(stored_total or 0),
                'overtime_hours': float(stored_ot or 0),
                'lates': int(stored_late or 0),
                'absences': int(stored_absent or 0),
            }

        obj._cached_summary = summary
        return summary

    def get_total_hours(self, obj):
        return self._get_attendance_summary(obj)['total_hours']

    def get_overtime_hours(self, obj):
        return self._get_attendance_summary(obj)['overtime_hours']

    def get_lates(self, obj):
        return self._get_attendance_summary(obj)['lates']

    def get_absences(self, obj):
        return self._get_attendance_summary(obj)['absences']

    

class LeaveRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    reviewed_by_name = serializers.SerializerMethodField()
    attachments = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequest
        fields = [
            'id',
            'employee',
            'employee_name',
            'leave_type',
            'start_date',
            'end_date',
            'reason',
            'status',
            'reviewed_by',
            'reviewed_by_name',
            'reviewed_at',
            'notes',
            'created_at',
            'attachments',
        ]

    def get_attachments(self, obj):
        try:
            request = self.context.get('request')
            items = []

            # Check prefetched attachments -> saved_images first (0 extra queries, no BLOBs)
            prefetched_atts = getattr(obj, '_prefetched_objects_cache', {}).get('attachments')
            if prefetched_atts is not None:
                prefetched_saved = []
                for att in prefetched_atts:
                    att_saved = getattr(att, '_prefetched_objects_cache', {}).get('saved_images')
                    if att_saved is not None:
                        prefetched_saved.extend([s for s in att_saved if s.image_type == 'leave_attachment'])
                seen = set()
                if prefetched_saved:
                    for si in prefetched_saved:
                        filename = si.original_filename or f"file-{si.id}.jpg"
                        url = absolute_media_url(request, f"/api/saved-images/{si.id}/{filename}")
                        if url not in seen:
                            seen.add(url)
                            items.append(url)
                    return items
                for att in prefetched_atts:
                    try:
                        if att.file:
                            url = absolute_media_url(request, att.file.url)
                            if url not in seen:
                                seen.add(url)
                                items.append(url)
                    except Exception:
                        continue
                return items

            # Fallback DB query (strictly deferring image_data binary BLOBs)
            saved_images = SavedImage.objects.only('id', 'original_filename').filter(
                leave_attachment__leave_request=obj,
                image_type='leave_attachment',
            )
            if saved_images:
                seen = set()
                for si in saved_images:
                    filename = si.original_filename or f"file-{si.id}.jpg"
                    url = absolute_media_url(request, f"/api/saved-images/{si.id}/{filename}")
                    if url in seen:
                        continue
                    seen.add(url)
                    items.append(url)
                return items
            
            # Fallback to filesystem URLs
            seen = set()
            for att in obj.attachments.all():
                try:
                    if att.file:
                        url = absolute_media_url(request, att.file.url)
                        if url in seen:
                            continue
                        seen.add(url)
                        items.append(url)
                except Exception:
                    # Skip problematic attachments but continue
                    continue
            return items
        except Exception as e:
            print(f"[LeaveRequestSerializer] Error: {e}")
            return []

    def get_employee_name(self, obj):
        try:
            return f"{obj.employee.firstname} {obj.employee.lastname}"
        except Exception:
            return 'N/A'

    def get_reviewed_by_name(self, obj):
        try:
            user = obj.reviewed_by
            if not user:
                return None
            # Prefer full name, fallback to username
            full = getattr(user, 'first_name', '') or ''
            last = getattr(user, 'last_name', '') or ''
            name = f"{full} {last}".strip()
            if name:
                return name
            return getattr(user, 'username', None)
        except Exception:
            return None


class EditRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    changes_preview = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = EditRequest
        fields = [
            'id', 'employee', 'employee_name', 'changes_preview',
            'requested_data', 'status', 'reviewed_by', 'reviewed_at',
            'image_url', 'notes', 'created_at'
        ]

    def get_employee_name(self, obj):
        try:
            return f"{obj.employee.firstname} {obj.employee.lastname}"
        except Exception:
            return "N/A"

    def get_changes_preview(self, obj):
        changes = []
        for field, value in (obj.requested_data or {}).items():
            changes.append(f"{field}: {str(value)[:30]}")
        return ", ".join(changes)

    def get_image_url(self, obj):
        try:
            request = self.context.get('request')
            # 1. Check prefetched saved_images first (avoids N+1 queries and image_data BLOB loads)
            prefetched = getattr(obj, '_prefetched_objects_cache', {}).get('saved_images')
            if prefetched is not None:
                for s in prefetched:
                    if s.image_type == 'edit_request':
                        return absolute_media_url(request, f"/api/saved-images/{s.id}/")
            else:
                saved = SavedImage.objects.only('id').filter(edit_request=obj, image_type='edit_request').first()
                if saved:
                    return absolute_media_url(request, f"/api/saved-images/{saved.id}/")

            # 2. Fallback to filesystem URL
            if obj.uploaded_files:
                return absolute_media_url(request, obj.uploaded_files.url)
        except Exception:
            pass
        return None

class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True)

class LoginResponseSerializer(serializers.Serializer):
    user = UserSerializer()
    employee = EmployeeSerializer()
    token = serializers.CharField(required=False)

class LiveLocationSerializer(serializers.ModelSerializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all(), required=False, allow_null=True)
    employee_name = serializers.CharField(source='employee.full_name', read_only=True)
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    role = serializers.CharField(source='employee.role', read_only=True)
    position = serializers.CharField(source='employee.position', read_only=True)
    hub = serializers.IntegerField(source='employee.hub_id', read_only=True)
    hub_name = serializers.CharField(source='employee.hub.name', read_only=True)
    status = serializers.CharField(source='employee.status', read_only=True)
    is_superuser = serializers.SerializerMethodField()
    distance_from_hub = serializers.SerializerMethodField()
    
    class Meta:
        model = LiveLocation
        fields = [
            'id', 'employee', 'employee_name', 'employee_id',
            'role', 'position', 'hub', 'hub_name', 'status',
            'is_superuser', 'latitude', 'longitude',
            'timestamp', 'distance_from_hub'
        ]

    def get_is_superuser(self, obj):
        try:
            return bool(obj.employee and obj.employee.user and obj.employee.user.is_superuser)
        except Exception:
            return False
    
    def get_distance_from_hub(self, obj):
        try:
            hub = obj.employee.hub
            if hub:
                from math import radians, sin, cos, sqrt, atan2
                lat1, lon1 = radians(hub.latitude), radians(hub.longitude)
                lat2, lon2 = radians(obj.latitude), radians(obj.longitude)
                dlat, dlon = lat2 - lat1, lon2 - lon1
                a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
                c = 2 * atan2(sqrt(a), sqrt(1-a))
                distance = 6371 * c
                return round(distance, 1)
        except Exception:
            pass
        return None

class CreateEmployeeSerializer(serializers.ModelSerializer):
    username = serializers.CharField(write_only=True)
    password = serializers.CharField(write_only=True)
    
    class Meta:
        model = Employee
        fields = [
            'firstname', 'lastname', 'middle_initial', 'position',  'employment_type', 'role', 
            'hub', 'employee_id', 'jtp_code', 'phone_number', 'email_address',
            'region', 'province', 'city_municipality', 'barangay', 'zip_code',
            'username', 'password', 'can_login'
        ]
    
    def create(self, validated_data):
        username = validated_data.pop('username')
        password = validated_data.pop('password')
        
        try:
            employee = Employee.objects.create(**validated_data)
        except Exception as e:
            print("EMPLOYEE CREATE ERROR:", str(e))
            raise serializers.ValidationError({
                "error": str(e)
            })
        employee.user = User.objects.create_user(
            username=username, password=password,
            first_name=validated_data.get('firstname', ''),
            last_name=validated_data.get('lastname', '')
        )
        employee.save()
        return employee


# ===================== ACTIVITY LOG SERIALIZER =====================

class ActivityLogSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()
    details = serializers.SerializerMethodField()
    formatted_date = serializers.DateTimeField(source='created_at', read_only=True)
    
    class Meta:
        model = ActivityLog
        fields = [
            'id', 'employee', 'employee_name', 'username', 'role', 'action',
            'details', 'location', 'created_at', 'formatted_date'
        ]
    
    def get_employee_name(self, obj):
        if obj.employee:
            return f"{obj.employee.firstname} {obj.employee.lastname}"
        if obj.user:
            return obj.user.username
        return "System"

    def get_username(self, obj):
        if obj.user and obj.user.username:
            return obj.user.username
        if obj.employee and obj.employee.user_id:
            try:
                return obj.employee.user.username
            except Exception:
                pass
        return None

    def get_location(self, obj):
        from .permissions import resolve_activity_location
        return resolve_activity_location(obj.employee, obj.ip_address, allow_network=False)

    def get_details(self, obj):
        from .permissions import replace_ips_with_location, resolve_activity_location
        loc = resolve_activity_location(obj.employee, obj.ip_address, allow_network=False)
        return replace_ips_with_location(obj.details, loc)


# ===================== SECURITY ALERT SERIALIZER =====================

class SecurityAlertSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    formatted_date = serializers.DateTimeField(source='created_at', read_only=True)
    message = serializers.SerializerMethodField()
    details = serializers.SerializerMethodField()
    
    class Meta:
        model = SecurityAlert
        fields = [
            'id', 'employee', 'employee_name', 'alert_type', 'severity',
            'message', 'details', 'is_resolved', 'resolved_by', 'resolved_at',
            'created_at', 'formatted_date'
        ]
    
    def get_employee_name(self, obj):
        if obj.employee:
            return f"{obj.employee.firstname} {obj.employee.lastname}"
        return "Unknown"

    def get_message(self, obj):
        from .permissions import replace_ips_with_location, resolve_activity_location
        ip = (obj.details or {}).get('ip_address') if isinstance(obj.details, dict) else None
        loc = resolve_activity_location(obj.employee, ip, allow_network=False)
        return replace_ips_with_location(obj.message, loc)

    def get_details(self, obj):
        from .permissions import strip_ip_from_alert_details
        return strip_ip_from_alert_details(obj.details or {})


# ===================== SAVED IMAGE SERIALIZER =====================

class SavedImageSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()
    
    class Meta:
        model = SavedImage
        fields = [
            'id', 'employee', 'employee_name', 'image', 'image_url',
            'image_type', 'is_active', 'is_approved', 'description',
            'edit_request', 'attendance', 'leave_attachment',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_employee_name(self, obj):
        try:
            return f"{obj.employee.firstname} {obj.employee.lastname}"
        except Exception:
            return "Unknown"
    
    def get_image_url(self, obj):
        try:
            if obj.image:
                return absolute_media_url(self.context.get('request'), obj.image.url)
        except Exception:
            pass
        return None


class PaymentAccountSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    jtp_code = serializers.SerializerMethodField()
    qr_code_url = serializers.SerializerMethodField()

    class Meta:
        model = PaymentAccount
        fields = [
            'id', 'employee', 'employee_name', 'jtp_code',
            'account_name', 'account_number', 'account_type',
            'bank_name', 'qr_code', 'qr_code_url', 'is_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_employee_name(self, obj):
        try:
            if obj.employee:
                return obj.employee.full_name
        except Exception:
            pass
        return obj.account_name or "N/A"

    def get_jtp_code(self, obj):
        try:
            if obj.employee:
                return obj.employee.jtp_code or "—"
        except Exception:
            pass
        return "—"

    def get_qr_code_url(self, obj):
        try:
            if obj.qr_code:
                return absolute_media_url(self.context.get('request'), obj.qr_code.url)
        except Exception:
            pass
        return None

