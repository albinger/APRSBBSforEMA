# FORK-NOTE: Review comments tagged [Rn] refer to docs/CODE_REVIEW.md.
# APRS BBS for EMS - fork of TheCommsChannel/TC2-APRS-BBS. Code below is unchanged from upstream.

import sqlite3
from datetime import datetime, timedelta
import config


# FORK-NOTE [R11]: 'aprs.db' is a relative path; make DB_PATH configurable.
# FORK-NOTE (Phase 1): enable PRAGMA journal_mode=WAL and busy_timeout - the MQTT
# thread will write concurrently with the RF thread. Add a schema_version table and
# migrations (v2 adds record_id/seq/hash/scope/priority, outbox, node_seq; see
# docs/FEDERATION_DESIGN.md section 10).
def init_db():
    conn = sqlite3.connect('aprs.db')
    cursor = conn.cursor()

    # FORK-NOTE [R7]: CURRENT_TIMESTAMP is UTC; the rest of the code assumes local time.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bulletins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            poster TEXT NOT NULL,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            type TEXT DEFAULT 'normal'
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender TEXT NOT NULL,
            recipient TEXT NOT NULL,
            text TEXT NOT NULL,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conn.commit()
    conn.close()


# FORK-NOTE [R7]: displays UTC time without a 'Z' label.
def format_timestamp(timestamp):
    dt = datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S")
    return dt.strftime("%b%d %H:%M").upper()

def add_bulletin(callsign, text, urgent=False):
    conn = sqlite3.connect('aprs.db')
    cursor = conn.cursor()
    bulletin_type = "urgent" if urgent else "normal"
    cursor.execute("INSERT INTO bulletins (text, poster, type) VALUES (?, ?, ?)", (text, callsign, bulletin_type))
    conn.commit()
    conn.close()


def get_bulletins():
    conn = sqlite3.connect('aprs.db')
    cursor = conn.cursor()
    cursor.execute("SELECT text, poster, timestamp FROM bulletins ORDER BY timestamp DESC")
    results = cursor.fetchall()
    conn.close()
    return [(text, poster, format_timestamp(ts)) for text, poster, ts in results]


def add_message(sender, recipient, text):
    conn = sqlite3.connect('aprs.db')
    cursor = conn.cursor()
    normalized_recipient = normalize_callsign(recipient)
    cursor.execute("INSERT INTO messages (sender, recipient, text) VALUES (?, ?, ?)", (sender, normalized_recipient, text))
    conn.commit()
    conn.close()

def get_messages_for_user(callsign):
    conn = sqlite3.connect('aprs.db')
    cursor = conn.cursor()
    normalized_callsign = normalize_callsign(callsign)
    cursor.execute("""
        SELECT sender, text, timestamp 
        FROM messages 
        WHERE UPPER(recipient) = ? 
        ORDER BY timestamp DESC
    """, (normalized_callsign,))
    results = cursor.fetchall()
    conn.close()
    return [(normalize_callsign(sender), text, format_timestamp(ts)) for sender, text, ts in results]

def normalize_callsign(callsign):
    return callsign.split('-')[0].upper()

# FORK-NOTE [R7]: compares local datetime.now() to UTC timestamps; passing a
# datetime to sqlite3 uses the default adapter deprecated since Python 3.12;
# and BULLETIN_EXPIRATION_DAYS = 0 deletes everything instead of disabling expiry.
def delete_expired_bulletins():
    """Delete bulletins older than the configured expiration time."""
    expiration_threshold = datetime.now() - timedelta(days=config.BULLETIN_EXPIRATION_DAYS)
    conn = sqlite3.connect('aprs.db')
    cursor = conn.cursor()
    cursor.execute("DELETE FROM bulletins WHERE timestamp < ?", (expiration_threshold,))
    conn.commit()
    conn.close()