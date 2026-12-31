"""Application entry point."""

import asyncio
import sys

from app.bootstrap import ApplicationNotReadyError, run
from app.config import Settings
from app.logging_setup import configure_logging


def main() -> int:
    """Validate settings, run the application, and close logging."""
    settings = Settings()
    logging_runtime = configure_logging(settings.logging)
    not_ready = False
    try:
        try:
            asyncio.run(run(settings))
        except* ApplicationNotReadyError:
            not_ready = True
    finally:
        logging_runtime.close()
    if not_ready:
        sys.stderr.write("Application services are not assembled yet.\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
