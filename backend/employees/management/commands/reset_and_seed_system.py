import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import uuid

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from employees.models import (
    ActivityLog,
    Attendance,
    EditRequest,
    Employee,
    EmployeeDocument,
    HRPermission,
    Hub,
    LeaveAttachment,
    LeaveRequest,
    LiveLocation,
    ManualAttendance,
    PaymentAccount,
    Payroll,
    SavedImage,
    SecurityAlert,
)
from recruitment.models import Applicant, Application, Document as ApplicationDocument
from .seed_payment_accounts import build_payment_account_for_employee


FIRST_NAMES = [
    "Juan", "Jose", "Carlos", "Miguel", "Ramon", "Antonio", "Eduardo", "Roberto",
    "Ricardo", "Fernando", "Manuel", "Francisco", "Victor", "Mario", "Luis",
    "Andres", "Diego", "Rafael", "Marco", "Bryan", "Christian", "Mark",
    "John", "James", "Michael", "Daniel", "David", "Joseph", "Kenneth", "Kevin",
    "Maria", "Ana", "Rosa", "Carmen", "Elena", "Isabel", "Teresa", "Lucia",
    "Patricia", "Sofia", "Angela", "Christine", "Michelle", "Jennifer", "Stephanie",
    "Nicole", "Andrea", "Camille", "Bianca", "Jasmine", "Grace", "Joy",
    "Faith", "Hope", "Angelica", "Maricel", "Rowena", "Evelyn", "Lorna", "Teresita",
]

LAST_NAMES = [
    "Santos", "Reyes", "Cruz", "Bautista", "Ocampo", "Garcia", "Mendoza", "Torres",
    "Tomas", "Andres", "Marquez", "Castillo", "De Leon", "Villanueva", "Ramos",
    "Morales", "Aquino", "Del Rosario", "Castro", "Rivera", "Flores", "Navarro",
    "Salazar", "Manalo", "Soriano", "Perez", "Gonzales", "Dela Cruz", "Tolentino",
    "Pascual", "Alcantara", "Magsaysay", "Santiago", "Mercado", "Vargas", "Enriquez",
    "Velasco", "Hernandez", "Abad", "Pangilinan", "Adriano", "Agustin", "Almazan",
]

MUNICIPALITY_META = {
    "candelaria": ("Region IV-A (CALABARZON)", "Quezon", "Candelaria", ["Poblacion", "Malabanban Norte", "Masin Norte", "Pahinga Norte", "Bukal Sur"], "4323"),
    "lucena": ("Region IV-A (CALABARZON)", "Quezon", "Lucena City", ["Gulang-Gulang", "Ibabang Dupay", "Ilayang Dupay", "Isabang", "Cotta", "Dalahican"], "4301"),
    "sariaya": ("Region IV-A (CALABARZON)", "Quezon", "Sariaya", ["Poblacion 1", "Bignay 1", "Manggalang 1", "Concepcion Banahaw", "Talaan Aplaya"], "4322"),
    "tiaong": ("Region IV-A (CALABARZON)", "Quezon", "Tiaong", ["Poblacion I", "Lumingon", "Lusacan", "Lalig", "Quipot"], "4325"),
    "san antonio": ("Region IV-A (CALABARZON)", "Quezon", "San Antonio", ["Poblacion", "Buliran", "Callejon", "Pury", "Sintorisan"], "4324"),
}


def _hub_address(hub: Hub):
    text = f"{hub.name} {hub.location} {hub.city}".lower()
    for key, val in MUNICIPALITY_META.items():
        if key in text:
            reg, prov, city, brgys, zip_code = val
            return reg, prov, city, random.choice(brgys), zip_code
    return "Region IV-A (CALABARZON)", "Quezon", hub.city or "Lucena City", "Poblacion", "4301"


class Command(BaseCommand):
    help = (
        "Remove all users and employees except admin, seed 10 Rider/Courier users per "
        "Delivery Center with balanced statuses, Oct-Dec 2026 attendance (automatic & manual), "
        "payroll, 1 leave request per user, and fresh alerts/logs/edit/application requests."
    )

    def add_arguments(self, parser):
        parser.add_argument("--password", type=str, default="Password123!", help="Password for created employee accounts")
        parser.add_argument("--per-hub", type=int, default=10, help="Number of users to create per delivery center")
        parser.add_argument("--seed", type=int, default=20261207, help="Random seed for reproducibility")

    def log(self, msg):
        self.stdout.write(msg)
        self.stdout.flush()

    def handle(self, *args, **options):
        rng = random.Random(options["seed"])
        random.seed(options["seed"])
        raw_password = options["password"]
        hashed_password = make_password(raw_password)
        per_hub = int(options["per_hub"])

        admin_user = (
            User.objects.filter(username="admin").first()
            or User.objects.filter(is_superuser=True).order_by("id").first()
        )
        if not admin_user:
            raise RuntimeError("No admin superuser found! Create an admin user first.")

        hubs = list(Hub.objects.order_by("id"))
        if not hubs:
            raise RuntimeError("No Delivery Centers (Hub) found in database.")

        tz = timezone.get_current_timezone()
        today = date(2026, 12, 7)
        start_att = date(2026, 10, 1)

        with transaction.atomic():
            self.log("Clearing existing records (preserving admin and delivery centers)...")
            LiveLocation.objects.all().delete()
            SavedImage.objects.all().delete()
            ActivityLog.objects.all().delete()
            SecurityAlert.objects.all().delete()
            EditRequest.objects.all().delete()
            LeaveAttachment.objects.all().delete()
            LeaveRequest.objects.all().delete()
            Payroll.objects.all().delete()
            Attendance.objects.all().delete()
            ManualAttendance.objects.all().delete()
            EmployeeDocument.objects.all().delete()
            PaymentAccount.objects.all().delete()
            HRPermission.objects.all().delete()

            ApplicationDocument.objects.all().delete()
            Application.objects.all().delete()
            Applicant.objects.all().delete()

            Employee.objects.exclude(user=admin_user).delete()
            User.objects.exclude(id=admin_user.id).delete()

            # Ensure admin employee profile exists cleanly
            admin_emp, _ = Employee.objects.get_or_create(
                user=admin_user,
                defaults={
                    "firstname": "Admin",
                    "lastname": "User",
                    "position": "Admin",
                    "employment_type": "Full-time",
                    "status": "Active",
                    "role": "Admin",
                    "employee_id": "ADMIN-001",
                    "jtp_code": "JTP-ADMIN",
                    "can_login": True,
                    "is_active": True,
                    "can_edit_info": True,
                },
            )
            admin_emp.role = "Admin"
            admin_emp.position = "Admin"
            admin_emp.status = "Active"
            admin_emp.can_login = True
            admin_emp.is_active = True
            admin_emp.save()

            # Build balanced status pool across all employees (25% each of Active, Resign, AWOL, Blacklist)
            total_emps = len(hubs) * per_hub
            statuses = ["Active", "Resign", "AWOL", "Blacklist"]
            status_pool = [statuses[idx % len(statuses)] for idx in range(total_emps)]
            rng.shuffle(status_pool)

            self.log(f"Creating {per_hub} employees per delivery center across {len(hubs)} hubs ({total_emps} total)...")
            used_usernames = {admin_user.username}
            user_specs = []
            emp_specs = []
            emp_counter = 1
            pool_idx = 0

            for hub in hubs:
                hub_positions = ["Rider"] * (per_hub // 2) + ["Courier"] * (per_hub - per_hub // 2)
                rng.shuffle(hub_positions)

                for pos in hub_positions:
                    fn = rng.choice(FIRST_NAMES)
                    ln = rng.choice(LAST_NAMES)
                    mi = rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                    base_uname = f"{fn.lower().replace(' ', '')}.{ln.lower().replace(' ', '')}.{emp_counter:03d}"
                    username = base_uname
                    while username in used_usernames:
                        username = f"{base_uname}_{rng.randint(10, 99)}"
                    used_usernames.add(username)

                    user_specs.append(
                        User(
                            username=username,
                            password=hashed_password,
                            email=f"{username}@3plcj.ph",
                            first_name=fn,
                            last_name=ln,
                            is_active=True,
                            is_staff=False,
                            is_superuser=False,
                        )
                    )

                    reg, prov, city, brgy, zip_code = _hub_address(hub)
                    emp_status = status_pool[pool_idx]
                    pool_idx += 1

                    emp_type = "Full-time" if pos == "Courier" or rng.random() < 0.6 else "OCW"
                    hired = date(2025, rng.randint(1, 12), rng.randint(1, 28))
                    dob = date(rng.randint(1988, 2002), rng.randint(1, 12), rng.randint(1, 28))
                    phone = f"09{rng.randint(10, 99)}{rng.randint(1000000, 9999999)}"
                    emp_code = f"EMP-{emp_counter:04d}"
                    jtp_code = f"JTP-{emp_counter:04d}"

                    emp_specs.append({
                        "username": username,
                        "firstname": fn,
                        "lastname": ln,
                        "middle_initial": mi,
                        "place_of_birth": city,
                        "date_of_birth": dob,
                        "gender": rng.choice(["Male", "Female"]),
                        "nationality": "Filipino",
                        "marital_status": rng.choice(["Single", "Married"]),
                        "email_address": f"{username}@3plcj.ph",
                        "phone_number": phone,
                        "region": reg,
                        "province": prov,
                        "city_municipality": city,
                        "barangay": brgy,
                        "zip_code": zip_code,
                        "position": pos,
                        "employment_type": emp_type,
                        "status": emp_status,
                        "role": "Employee",
                        "hub": hub,
                        "hired_date": hired,
                        "jtp_code": jtp_code,
                        "employee_id": emp_code,
                        "emergency_contact_name": f"{rng.choice(FIRST_NAMES)} {ln}",
                        "emergency_contact_phone": f"09{rng.randint(10, 99)}{rng.randint(1000000, 9999999)}",
                        "tin": f"{rng.randint(100,999)}-{rng.randint(100,999)}-{rng.randint(100,999)}-000",
                        "sss": f"{rng.randint(10,99)}-{rng.randint(1000000,9999999)}-{rng.randint(0,9)}",
                        "philhealth": f"{rng.randint(10,99)}-{rng.randint(100000000,999999999)}-{rng.randint(0,9)}",
                        "pagibig": f"{rng.randint(1000,9999)}-{rng.randint(1000,9999)}-{rng.randint(1000,9999)}",
                        "can_login": True,
                        "can_edit_info": True,
                        "is_active": True,
                    })
                    emp_counter += 1

            User.objects.bulk_create(user_specs, batch_size=200)
            users_by_name = {
                u.username: u
                for u in User.objects.filter(username__in=[s["username"] for s in emp_specs])
            }
            emp_objs = []
            for spec in emp_specs:
                uname = spec.pop("username")
                emp_objs.append(Employee(user=users_by_name[uname], **spec))
            Employee.objects.bulk_create(emp_objs, batch_size=200)
            created_employees = list(
                Employee.objects.exclude(user=admin_user).select_related("hub", "user").order_by("id")
            )

            # 1 Leave Request per user (Oct-Dec 2026)
            self.log("Creating 1 Leave Request per employee...")
            leave_types = ["Sick Leave", "Vacation Leave", "Emergency Leave", "Personal Leave"]
            leave_reasons = [
                "Medical checkup and recovery",
                "Family commitment / personal errands",
                "Scheduled family outing",
                "Urgent household matter",
                "Dental appointment",
            ]
            leave_statuses = ["approved", "pending", "rejected"]
            leave_objs = []
            emp_leave_dates = {}

            for idx, emp in enumerate(created_employees):
                offset_days = rng.randint(5, (today - start_att).days - 2)
                l_start = start_att + timedelta(days=offset_days)
                while l_start.weekday() >= 5:
                    l_start += timedelta(days=1)
                dur = rng.choice([0, 1])
                l_end = min(today, l_start + timedelta(days=dur))
                l_status = leave_statuses[idx % len(leave_statuses)]
                leave_objs.append(
                    LeaveRequest(
                        employee=emp,
                        leave_type=rng.choice(leave_types),
                        start_date=l_start,
                        end_date=l_end,
                        reason=rng.choice(leave_reasons),
                        status=l_status,
                        reviewed_by=admin_user if l_status != "pending" else None,
                        reviewed_at=timezone.now() if l_status != "pending" else None,
                        notes="Reviewed by Admin" if l_status != "pending" else "",
                    )
                )
                if l_status == "approved":
                    cur = l_start
                    s = set()
                    while cur <= l_end:
                        s.add(cur)
                        cur += timedelta(days=1)
                    emp_leave_dates[emp.id] = s
                else:
                    emp_leave_dates[emp.id] = set()

            LeaveRequest.objects.bulk_create(leave_objs, batch_size=200)

            self.log("Creating 1 Payment Account per employee...")
            payment_account_objs = [
                build_payment_account_for_employee(emp, rng, index=idx)
                for idx, emp in enumerate(created_employees)
            ]
            PaymentAccount.objects.bulk_create(payment_account_objs, batch_size=200)

            # Attendance (Automatic + Manual) from Oct 1, 2026 to Dec 7, 2026
            self.log("Generating Automatic and Manual Attendance (Oct 1, 2026 - Dec 7, 2026) with lates & overtimes...")
            work_days = []
            cur_d = start_att
            while cur_d <= today:
                if cur_d.weekday() < 5:
                    work_days.append(cur_d)
                cur_d += timedelta(days=1)

            auto_att_objs = []
            manual_att_objs = []
            emp_daily_stats = {}

            for emp in created_employees:
                hub_lat = float(emp.hub.latitude or 13.9372)
                hub_lng = float(emp.hub.longitude or 121.6172)
                leave_set = emp_leave_dates.get(emp.id, set())
                stats_list = []

                for d in work_days:
                    if d in leave_set:
                        continue

                    absent_prob = 0.05 if emp.status == "Active" else 0.14
                    if rng.random() < absent_prob:
                        continue

                    roll = rng.random()
                    is_late = roll < 0.18
                    is_ot = (not is_late) and (roll < 0.45)

                    if is_late:
                        in_hour = rng.choice([10, 10, 11])
                        in_min = rng.randint(5, 50)
                        out_hour = rng.choice([17, 18])
                        out_min = rng.randint(15, 55)
                        att_status = "Late"
                    elif is_ot:
                        in_hour = 8
                        in_min = rng.randint(0, 25)
                        out_hour = rng.choice([19, 20])
                        out_min = rng.randint(10, 55)
                        att_status = "Present"
                    else:
                        in_hour = 8
                        in_min = rng.randint(0, 35)
                        out_hour = 17
                        out_min = rng.randint(5, 45)
                        att_status = "Present"

                    ci_dt = timezone.make_aware(datetime.combine(d, time(in_hour, in_min)), tz)
                    co_dt = timezone.make_aware(datetime.combine(d, time(out_hour, out_min)), tz)
                    hours = max(0.0, (co_dt - ci_dt).total_seconds() / 3600.0)
                    ot_hours = max(0.0, hours - 8.0)
                    stats_list.append((d, hours, ot_hours, is_late))

                    if rng.random() < 0.65:
                        jitter_lat = Decimal(str(round(hub_lat + rng.uniform(-0.00018, 0.00018), 7)))
                        jitter_lng = Decimal(str(round(hub_lng + rng.uniform(-0.00018, 0.00018), 7)))
                        auto_att_objs.append(
                            Attendance(
                                employee=emp,
                                date=d,
                                clock_in_time=ci_dt,
                                clock_out_time=co_dt,
                                status=att_status,
                                is_approved=True,
                                approved_by=admin_user,
                                approved_at=co_dt,
                                clock_in_latitude=jitter_lat,
                                clock_in_longitude=jitter_lng,
                                clock_out_latitude=jitter_lat,
                                clock_out_longitude=jitter_lng,
                            )
                        )
                    else:
                        manual_att_objs.append(
                            ManualAttendance(
                                employee=emp,
                                date=d,
                                clock_in_time=ci_dt,
                                clock_out_time=co_dt,
                                status=att_status,
                                is_approved=True,
                            )
                        )

                emp_daily_stats[emp.id] = stats_list

            Attendance.objects.bulk_create(auto_att_objs, batch_size=1500)
            ManualAttendance.objects.bulk_create(manual_att_objs, batch_size=1500)

            # Payrolls (Oct 2026 - Dec 2026 bi-monthly periods)
            self.log("Generating Payroll records (Oct 2026 - Dec 2026)...")
            periods = [
                (date(2026, 10, 1), date(2026, 10, 15), "approved"),
                (date(2026, 10, 16), date(2026, 10, 31), "approved"),
                (date(2026, 11, 1), date(2026, 11, 15), "approved"),
                (date(2026, 11, 16), date(2026, 11, 30), "approved"),
                (date(2026, 12, 1), date(2026, 12, 15), "pending"),
            ]

            payroll_objs = []
            for emp in created_employees:
                hub = emp.hub
                sss_pct = float(getattr(hub, "sss_rate", 4.5) or 4.5)
                ph_pct = float(getattr(hub, "philhealth_rate", 2.75) or 2.75)
                pg_pct = float(getattr(hub, "pagibig_rate", 1.0) or 1.0)
                stats_list = emp_daily_stats.get(emp.id, [])
                leave_set = emp_leave_dates.get(emp.id, set())

                for p_start, p_end, default_status in periods:
                    eff_end = min(p_end, today)
                    period_workdays = sum(1 for d in work_days if p_start <= d <= eff_end)
                    period_rows = [r for r in stats_list if p_start <= r[0] <= eff_end]
                    tot_hrs = round(sum(r[1] for r in period_rows), 2)
                    ot_hrs = round(sum(r[2] for r in period_rows), 2)
                    lates = sum(1 for r in period_rows if r[3])
                    leave_days = sum(1 for d in leave_set if p_start <= d <= eff_end and d.weekday() < 5)
                    absences = max(0, period_workdays - len(period_rows) - leave_days)

                    basic = round(len(period_rows) * (720.0 if emp.position == "Courier" else 680.0), 2)
                    std_pay = round(basic * 0.2, 2)
                    ot_pay = round(basic * 0.25, 2)
                    gas = round(rng.uniform(400, 900), 2) if emp.position == "Rider" else 200.0
                    load_amt = 250.0
                    incentives = round(rng.uniform(300, 1200), 2) if absences == 0 else 150.0
                    late_ded = round(lates * 75.0, 2)

                    gross = basic + std_pay + ot_pay + gas + load_amt + incentives
                    sss_ded = round(gross * (sss_pct / 100.0), 2)
                    ph_ded = round(gross * (ph_pct / 100.0), 2)
                    pg_ded = round(gross * (pg_pct / 100.0), 2)
                    total_ded = late_ded + sss_ded + ph_ded + pg_ded
                    net = round(gross - total_ded, 2)

                    p_status = default_status
                    if p_start == date(2026, 12, 1):
                        p_status = rng.choice(["pending", "draft"])

                    payroll_objs.append(
                        Payroll(
                            employee=emp,
                            period_start=p_start,
                            period_end=p_end,
                            total_hours=Decimal(str(tot_hrs)),
                            overtime_hours=Decimal(str(ot_hrs)),
                            lates=lates,
                            absences=absences,
                            standard_pay=Decimal(str(std_pay)),
                            basic_salary=Decimal(str(basic)),
                            overtime_pay=Decimal(str(ot_pay)),
                            gas=Decimal(str(gas)),
                            load=Decimal(str(load_amt)),
                            incentives=Decimal(str(incentives)),
                            allowances=Decimal("0.00"),
                            late=Decimal(str(late_ded)),
                            sss_deduction=Decimal(str(sss_ded)),
                            philhealth_deduction=Decimal(str(ph_ded)),
                            pagibig_deduction=Decimal(str(pg_ded)),
                            sss_percent=Decimal(str(sss_pct)),
                            philhealth_percent=Decimal(str(ph_pct)),
                            pagibig_percent=Decimal(str(pg_pct)),
                            deduction_details={},
                            net_pay=Decimal(str(net)),
                            status=p_status,
                        )
                    )

            Payroll.objects.bulk_create(payroll_objs, batch_size=1000)

            # Security Alerts (fresh)
            self.log("Creating fresh Security Alerts...")
            alert_specs = [
                ("failed_login", "low", "Failed login attempt detected"),
                ("multiple_attempts", "high", "Multiple failed login attempts detected"),
                ("suspicious_login", "medium", "Login from unrecognized IP address"),
                ("login_attempt", "low", "Unusual off-hours login attempt"),
                ("account_locked", "critical", "Repeated unauthorized access triggered alert"),
            ]
            alert_objs = []
            for idx in range(25):
                emp = rng.choice(created_employees)
                a_type, sev, msg_prefix = alert_specs[idx % len(alert_specs)]
                resolved = idx % 3 == 0
                alert_objs.append(
                    SecurityAlert(
                        employee=emp,
                        alert_type=a_type,
                        severity=sev,
                        message=f"{msg_prefix} for {emp.full_name} ({emp.user.username})",
                        details={
                            "username": emp.user.username,
                            "ip_address": f"192.168.1.{rng.randint(10, 240)}",
                            "hub": emp.hub.name if emp.hub else "N/A",
                        },
                        is_resolved=resolved,
                        resolved_by=admin_user if resolved else None,
                        resolved_at=timezone.now() if resolved else None,
                    )
                )
            SecurityAlert.objects.bulk_create(alert_objs)

            # Activity Logs (fresh)
            self.log("Creating fresh Activity Logs...")
            log_objs = [
                ActivityLog(
                    user=admin_user,
                    employee=admin_emp,
                    role="Admin",
                    action="system_reset",
                    details="Reset system users and seeded fresh Delivery Center Rider & Courier workforce data (Oct–Dec 2026)",
                    ip_address="127.0.0.1",
                )
            ]
            sample_actions = [
                ("login", "logged into employee portal"),
                ("clock_in", "clocked in at assigned delivery center"),
                ("clock_out", "clocked out after completing delivery shift"),
                ("submit_leave_request", "submitted a leave request"),
                ("update_payslip", "payroll summary generated for period"),
            ]
            for emp in rng.sample(created_employees, min(40, len(created_employees))):
                act, desc = rng.choice(sample_actions)
                log_objs.append(
                    ActivityLog(
                        user=emp.user,
                        employee=emp,
                        role="Employee",
                        action=act,
                        details=f"{emp.full_name} ({emp.position}) {desc}",
                        ip_address=f"10.0.0.{rng.randint(2, 250)}",
                    )
                )
            ActivityLog.objects.bulk_create(log_objs)

            # Information Edit Requests (fresh)
            self.log("Creating fresh Information Edit Requests...")
            edit_objs = []
            for idx, emp in enumerate(rng.sample(created_employees, min(18, len(created_employees)))):
                st = ["pending", "approved", "rejected"][idx % 3]
                new_phone = f"09{rng.randint(10, 99)}{rng.randint(1000000, 9999999)}"
                edit_objs.append(
                    EditRequest(
                        employee=emp,
                        requested_data={
                            "phone_number": new_phone,
                            "emergency_contact_phone": f"09{rng.randint(10, 99)}{rng.randint(1000000, 9999999)}",
                        },
                        status=st,
                        reviewed_by=admin_user if st != "pending" else None,
                        reviewed_at=timezone.now() if st != "pending" else None,
                        notes="Verified contact update" if st == "approved" else ("Incomplete verification" if st == "rejected" else ""),
                    )
                )
            EditRequest.objects.bulk_create(edit_objs)

            # Application Requests (fresh, Rider & Courier only)
            self.log("Creating fresh Application Requests (Rider & Courier)...")
            app_statuses = ["Pending", "Under Review", "Interview", "Approved", "Rejected"]
            applicant_objs = []
            app_meta = []
            for idx in range(15):
                fn = rng.choice(FIRST_NAMES)
                ln = rng.choice(LAST_NAMES)
                hub = hubs[idx % len(hubs)]
                pos = "Rider" if idx % 2 == 0 else "Courier"
                _, prov, city, brgy, _ = _hub_address(hub)
                ref = f"APP-{uuid.uuid4().hex[:8].upper()}"
                applicant_objs.append(
                    Applicant(
                        first_name=fn,
                        middle_name=rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
                        last_name=ln,
                        dob=date(rng.randint(1992, 2003), rng.randint(1, 12), rng.randint(1, 28)),
                        gender=rng.choice(["Male", "Female"]),
                        nationality="Filipino",
                        marital_status=rng.choice(["Single", "Married"]),
                        place_of_birth=city,
                        email=f"{fn.lower()}.{ln.lower().replace(' ', '')}.{idx}@gmail.com",
                        contact_number=f"09{rng.randint(10, 99)}{rng.randint(1000000, 9999999)}",
                        current_address=f"{brgy}, {city}, {prov}",
                        permanent_address=f"{brgy}, {city}, {prov}",
                        emergency_name=f"{rng.choice(FIRST_NAMES)} {ln}",
                        emergency_number=f"09{rng.randint(10, 99)}{rng.randint(1000000, 9999999)}",
                        emergency_relationship="Sibling",
                    )
                )
                app_meta.append((ref, pos, hub.name, city, app_statuses[idx % len(app_statuses)]))

            Applicant.objects.bulk_create(applicant_objs)
            saved_applicants = list(Applicant.objects.order_by("id"))
            application_objs = []
            for applicant, (ref, pos, hub_name, city, app_status) in zip(saved_applicants, app_meta):
                application_objs.append(
                    Application(
                        reference_number=ref,
                        applicant=applicant,
                        position=pos,
                        employment_type="Full-time" if pos == "Courier" else "OCW",
                        preferred_hub=hub_name,
                        preferred_start_date=date(2026, 12, 15),
                        driver_info={"licenseNo": f"D01-{rng.randint(10,99)}-{rng.randint(100000,999999)}", "vehicleType": "Motorcycle"} if pos == "Rider" else None,
                        education={"level": "High School / Vocational", "school": f"{city} National High School", "yearGraduated": "2018"},
                        skills=["Parcel Sorting", "Route Navigation", "Customer Delivery"] if pos == "Rider" else ["Package Handling", "Dispatch Coordination", "Inventory Checking"],
                        employment_history=[{"company": "Local Logistics Co.", "position": pos, "startDate": "2023-01", "endDate": "2026-08", "type": "Full-time"}],
                        status=app_status,
                        rejection_notes="Does not meet driver license requirement" if app_status == "Rejected" else "",
                        applied_at=timezone.now() - timedelta(days=rng.randint(1, 20)),
                    )
                )
            Application.objects.bulk_create(application_objs)

        self.log(
            self.style.SUCCESS(
                f"Done! Admin preserved ({admin_user.username}). Created {len(created_employees)} employees "
                f"({len(hubs)} hubs x {per_hub}), {len(auto_att_objs)} automatic attendance, "
                f"{len(manual_att_objs)} manual attendance, {len(payroll_objs)} payrolls, "
                f"{len(leave_objs)} leave requests, {len(payment_account_objs)} payment accounts, "
                f"{len(alert_objs)} security alerts, "
                f"{len(log_objs)} activity logs, {len(edit_objs)} edit requests, {len(application_objs)} applications. "
                f"Default employee password: {raw_password}"
            )
        )
