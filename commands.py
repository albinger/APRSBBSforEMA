# FORK-NOTE: Review comments tagged [Rn] refer to docs/CODE_REVIEW.md.
# APRS BBS for EMS - fork of TheCommsChannel/TC2-APRS-BBS. Code below is unchanged from upstream.

import database
import aprs_comm

# FORK-NOTE [R19]: commands <-> aprs_comm is a circular import. In Phase 2 this
# module becomes parse-only: text in -> core.py call -> reply lines out.
# FORK-NOTE [R13]: SSID is stripped, so all SSIDs of a call share one mailbox.
# Open system by design (D6): no access control; rate limits [R21] contain abuse.
def handle_command(callsign, command):
    normalized_callsign = callsign.split('-')[0].upper()
    parts = command.split(' ', 1)
    cmd = parts[0].upper()
    arg = parts[1] if len(parts) > 1 else ''

    # FORK-NOTE [R5]: returns EVERY bulletin, each likely > 67 chars (APRS limit).
    # Cap to newest N with short IDs; add R <id> to read one; tag [ST]/[NE] for federation.
    if cmd in ['LIST', 'L']:
        bulletins = database.get_bulletins()
        return [
            f"{b[2]} {b[1]}: {b[0]}" for b in bulletins
        ] or ["No bulletins available."]

    # FORK-NOTE [R5]/[R13]: messages are never marked read or deleted - list grows forever.
    elif cmd in ['MSG', 'M']:
        messages = database.get_messages_for_user(normalized_callsign)
        return [
            f"From {m[0]} ({m[2]}): {m[1]}" for m in messages
        ] or ["No messages for you."]

    # FORK-NOTE (Phase 3): add 'PS' (statewide) and 'PSU' (statewide urgent) - open to all (D6),
    # rate-limited [R21]. Same author + same text within 30 min -> 'Already posted' [R2].
    elif cmd in ['POST', 'P']:
        if arg:
            database.add_bulletin(normalized_callsign, arg)
            return ["Bulletin posted."]
        return ["Usage: POST <text>"]

    elif cmd in ['SEND', 'S']:
        args = arg.split(' ', 1)
        if len(args) == 2:
            # FORK-NOTE [R14]: recipient is not upper-cased or validated before use as an addressee.
            # FORK-NOTE (Phase 5): if recipient isn't a local user, route via the MQTT directory
            # or explicit CALL@NODE syntax.
            recipient, message = args
            database.add_message(normalized_callsign, recipient, message)

            notification = f"You have a new message from {normalized_callsign}."
            # FORK-NOTE [R1] (D4): REMOVE. The BBS never initiates transmissions; the recipient sees
            # a '1 msg for you' hint in their next reply from the BBS.
            aprs_comm.send_direct_message(recipient, notification)

            return [f"Message sent to {recipient}."]
        return ["Usage: SEND <callsign> <text>"]

    elif cmd in ['PU']:
        if arg:
            # FORK-NOTE [R8]: pass urgent=True so the row's type is 'urgent'.
            database.add_bulletin(normalized_callsign, f"URGENT: {arg}")

            urgent_bulletin = f"URGENT: {arg}"
            # FORK-NOTE [R6] (D9): REMOVE the BLN transmission. Urgent = listed first in L, not broadcast.
            bulletin_id = "BLN1"
            aprs_comm.send_bulletin(bulletin_id, urgent_bulletin)

            return ["Urgent bulletin posted and transmitted."]
        return ["Usage: PU <text>"]


    else:
        return [
            "Hello and Welcome to the TC2-BBS!",
            "Please send a message with one of the commands below.",
            # FORK-NOTE [R18]: typo '(S)SEND' -> '(S)END'. Line is also > 67 chars [R5].
            # FORK-NOTE (Phase 1): rename to 'APRS BBS for EMS'; add status hint and 'not private' notice.
            "Commands: (L)IST, (M)SG, (P)OST <text>, (S)SEND <callsign> <text>",
            "(P)OST (U)RGENT <text>"
        ]