import random
from django.core.management.base import BaseCommand
from django.db import transaction

from employees.models import Employee, PaymentAccount


BANK_NAMES = [
    "BDO Unibank",
    "BPI",
    "UnionBank",
    "Metrobank",
    "Security Bank",
    "LandBank",
    "PNB",
    "RCBC",
]

CARD_PROVIDERS = [
    "BDO Debit Visa",
    "BPI Mastercard",
    "UnionBank Debit Visa",
    "Metrobank Debit",
    "RCBC Debit Card",
    "GoTyme Bank Visa",
]

ACCOUNT_TYPE_POOL = [
    "GCash",
    "GCash",
    "GCash",
    "GCash",
    "Maya",
    "Maya",
    "Maya",
    "Bank Card",
    "Bank Card",
    "Credit Card/Debit Card",
]

MOBILE_PREFIXES = ["0917", "0918", "0919", "0927", "0928", "0939", "0945", "0956", "0966", "0977", "0995"]


def build_payment_account_for_employee(emp: Employee, rng: random.Random, index: int = 0) -> PaymentAccount:
    """Build an unsaved realistic PaymentAccount instance for an employee."""
    account_type = ACCOUNT_TYPE_POOL[index % len(ACCOUNT_TYPE_POOL)]
    account_name = (emp.full_name or f"{emp.firstname} {emp.lastname}".strip() or f"Employee {emp.id}").strip()

    if account_type in ("GCash", "Maya"):
        phone = (emp.phone_number or "").strip()
        if len(phone) == 11 and phone.startswith("09") and phone.isdigit():
            account_number = phone
        else:
            account_number = f"{rng.choice(MOBILE_PREFIXES)}{rng.randint(1000000, 9999999)}"
        bank_name = None
    elif account_type == "Bank Card":
        bank_name = rng.choice(BANK_NAMES)
        account_number = f"00{rng.randint(10, 99)}-{rng.randint(1000, 9999)}-{rng.randint(1000, 9999)}"
    else:
        bank_name = rng.choice(CARD_PROVIDERS)
        card_prefix = rng.choice(["4532", "4111", "5421", "5210"])
        account_number = (
            f"{card_prefix}-{rng.randint(1000, 9999)}-"
            f"{rng.randint(1000, 9999)}-{rng.randint(1000, 9999)}"
        )

    return PaymentAccount(
        employee=emp,
        account_name=account_name,
        account_number=account_number,
        account_type=account_type,
        bank_name=bank_name,
        is_active=True,
    )


class Command(BaseCommand):
    help = "Create a payment account for every employee that does not already have one."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete existing payment accounts before creating fresh ones for all employees.",
        )
        parser.add_argument(
            "--include-admin",
            action="store_true",
            help="Also create a payment account for superuser/admin profiles.",
        )
        parser.add_argument("--seed", type=int, default=20261207, help="Random seed.")

    def handle(self, *args, **options):
        rng = random.Random(options["seed"])
        reset = options["reset"]
        include_admin = options["include_admin"]

        qs = Employee.objects.select_related("user").order_by("id")
        if not include_admin:
            qs = qs.exclude(user__is_superuser=True)

        employees = list(qs)

        with transaction.atomic():
            if reset:
                PaymentAccount.objects.all().delete()
                existing_emp_ids = set()
            else:
                existing_emp_ids = set(
                    PaymentAccount.objects.values_list("employee_id", flat=True).distinct()
                )

            to_create = []
            for idx, emp in enumerate(employees):
                if emp.id in existing_emp_ids:
                    continue
                to_create.append(build_payment_account_for_employee(emp, rng, index=idx))

            if to_create:
                PaymentAccount.objects.bulk_create(to_create, batch_size=200)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done! Created {len(to_create)} payment accounts "
                f"(checked {len(employees)} employees; total payment accounts: {PaymentAccount.objects.count()})."
            )
        )
