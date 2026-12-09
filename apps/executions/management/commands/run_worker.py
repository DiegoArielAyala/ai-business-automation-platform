import time

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.executions.services import get_worker_id, process_one_step


class Command(BaseCommand):
    help = "Claim pending workflow steps and execute them."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Process at most one step and exit.",
        )
        parser.add_argument(
            "--sleep",
            type=float,
            default=1.0,
            help="Seconds to wait when no step is available (default: 1).",
        )

    def handle(self, *args, **options):
        if options["once"]:
            step = process_one_step()
            if step is None:
                self.stdout.write("No pending steps.")
            else:
                self.stdout.write(f"Processed step {step.pk} ({step.status}).")
            return

        self.stdout.write(
            f"Worker {get_worker_id()} started "
            f"(lease {settings.WORKER_LEASE_SECONDS}s). Press Ctrl+C to stop."
        )
        try:
            while True:
                step = process_one_step()
                if step is None:
                    time.sleep(options["sleep"])
        except KeyboardInterrupt:
            self.stdout.write("\nWorker stopped.")
