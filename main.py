# FORK-NOTE: Review comments tagged [Rn] refer to docs/CODE_REVIEW.md.
# APRS BBS for EMS - fork of TheCommsChannel/TC2-APRS-BBS. Code below is unchanged from upstream.

import database
import aprs_comm
import threading
import time


# FORK-NOTE [R7]: delete_expired_bulletins() mixes UTC and local time, and
# BULLETIN_EXPIRATION_DAYS=0 deletes nearly everything instead of disabling expiry.
def scheduled_cleanup():
    """Periodically run cleanup of expired bulletins."""
    while True:
        try:
            print("Running periodic cleanup of expired bulletins...")
            database.delete_expired_bulletins()
        except Exception as e:
            print(f"Error during cleanup: {e}")
        time.sleep(24 * 60 * 60)  # Run cleanup every 24 hours

# FORK-NOTE [R11]: add argparse --config so two instances can run side by side
# (federation testing) and systemd doesn't depend on the working directory.
# FORK-NOTE [R12]: configure the logging module here instead of print().
# FORK-NOTE (Phase 1): rename banner below to 'APRS BBS for EMS' (credit TC2-BBS in README).
# FORK-NOTE (Phase 3): start store.py (MQTT client to the local broker). It never touches the radio (D4).
def main():
    banner = """
\033[96m
████████╗ ██████╗██████╗       ██████╗ ██████╗ ███████╗
╚══██╔══╝██╔════╝╚════██╗      ██╔══██╗██╔══██╗██╔════╝
   ██║   ██║      █████╔╝█████╗██████╔╝██████╔╝███████╗
   ██║   ██║     ██╔═══╝ ╚════╝██╔══██╗██╔══██╗╚════██║
   ██║   ╚██████╗███████╗      ██████╔╝██████╔╝███████║
   ╚═╝    ╚═════╝╚══════╝      ╚═════╝ ╚═════╝ ╚══════╝
\033[93mAPRS Version\033[0m
    """
    print(banner)

    print("Initializing database...")
    database.init_db()

    # Start periodic bulletin cleanup in a separate thread
    cleanup_thread = threading.Thread(target=scheduled_cleanup, daemon=True)
    cleanup_thread.start()

    print("Starting APRS communications...")
    # FORK-NOTE [R10]: if the TNC drops, start() raises and the program exits.
    # Wrap in a reconnect loop and run under systemd Restart=always (deploy/tc2-bbs.service).
    aprs_comm.start()

if __name__ == "__main__":
    main()
