from decimal import Decimal

from django.core.management.base import BaseCommand

from apps.hostels.models import Hostel, Room


class Command(BaseCommand):
    help = "Seed the 3 initial hostels (1 multi-floor, 2 single-level) and sample rooms."

    def handle(self, *args, **options):
        specs = [
            {
                "name": "Hostel A",
                "has_multiple_floors": True,
                "enable_deposits": True,
                "rooms": [
                    ("GROUND", "G1", 2, Decimal("2400.00")),
                    ("GROUND", "G2", 4, Decimal("1800.00")),
                    ("FIRST", "F1", 2, Decimal("2400.00")),
                    ("FIRST", "F2", 4, Decimal("1800.00")),
                ],
            },
            {
                "name": "Hostel B",
                "has_multiple_floors": False,
                "enable_deposits": True,
                "rooms": [
                    (None, "B1", 2, Decimal("2200.00")),
                    (None, "B2", 4, Decimal("1600.00")),
                ],
            },
            {
                "name": "Hostel C",
                "has_multiple_floors": False,
                "enable_deposits": True,
                "rooms": [
                    (None, "C1", 2, Decimal("2200.00")),
                    (None, "C2", 4, Decimal("1600.00")),
                ],
            },
        ]

        for spec in specs:
            hostel, created = Hostel.objects.get_or_create(
                name=spec["name"],
                defaults={
                    "has_multiple_floors": spec["has_multiple_floors"],
                    "enable_deposits": spec["enable_deposits"],
                },
            )
            status = "Created" if created else "Exists"
            self.stdout.write(f"{status}: {hostel.name}")

            for floor, room_no, cap, rent in spec["rooms"]:
                Room.objects.get_or_create(
                    hostel=hostel,
                    room_number=room_no,
                    defaults={
                        "floor": floor,
                        "capacity": cap,
                        "rent_per_person": rent,
                    },
                )

        self.stdout.write(self.style.SUCCESS("Seeded 3 hostels and sample rooms successfully."))
