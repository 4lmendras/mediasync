"""Separate worker process skeleton. It intentionally does not process media yet."""
import logging
import os
import time

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main():
    # Fail closed: this scaffold must never claim or alter jobs.
    if os.getenv("MEDIASYNC_WORKER_ENABLED", "false").lower() == "true":
        logging.error("Worker processing is not implemented; refusing to consume jobs.")
    else:
        logging.info("Worker scaffold is idle; job processing is disabled.")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
