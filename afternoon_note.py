#!/usr/bin/env python3
"""One-off subscriber note: today's gold rate, the trend, the levels to watch and
what the Fed's rate rise means (afternoon, 11 Dec 2026).

Modelled on promo_email.py so it reuses the proven send path: the finished HTML
(email_notes/afternoon-note-2026-12-11.html, with a {{unsub}} placeholder) goes to
every MAILABLE subscriber through Brevo, each with a one-click unsubscribe, and
every send is recorded in email_campaigns so a re-run never emails anyone twice.

Modes (run by the send-afternoon-note workflow):
  --count        count recipients, send nothing
  --breakdown    print confirmed / unconfirmed / other counts, send nothing
  --to EMAIL     one test copy to EMAIL only (not recorded)
  --send         send to all mailable subscribers not yet sent this campaign
  --unconfirmed  send the note to unconfirmed subscribers AND fire the Worker's
                 real confirmation email to each of them (one run, two mails)
"""
import argparse
import os
import sys

import send_alerts as SA

CAMPAIGN = "afternoon-note-2026-12-11"
CAMPAIGN_UNCONF = "afternoon-note-2026-12-11-unconfirmed"
SUBJECT = ("Gold today ₹12,846/g — the trend, the levels to watch, "
           "and what the Fed hike means")
HTML_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "email_notes", "afternoon-note-2026-12-11.html")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--count", action="store_true", help="count recipients, send nothing")
    g.add_argument("--breakdown", action="store_true", help="count confirmed/unconfirmed/other")
    g.add_argument("--to", help="send one test copy to this address only")
    g.add_argument("--send", action="store_true", help="send to all mailable subscribers")
    g.add_argument("--unconfirmed", action="store_true",
                   help="send the note to unconfirmed subscribers + fire confirm email")
    args = ap.parse_args()

    tmpl = open(HTML_FILE, encoding="utf-8").read()
    if "{{unsub}}" not in tmpl:
        sys.exit("note: HTML is missing the {{unsub}} placeholder")

    from supabase import create_client
    sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    allrows = SA.subscribers(sb, "name, email, unsub_token")
    subs = [s for s in allrows if SA.mailable(s)]

    def is_unconfirmed(s):
        # has a usable address + token but confirmed_at is present-and-empty
        return bool(s and s.get("email") and s.get("unsub_token")
                    and "confirmed_at" in s and not s.get("confirmed_at"))

    unconf = [s for s in allrows if is_unconfirmed(s)]

    if args.count:
        print(f"note: {len(subs)} mailable subscribers would receive '{CAMPAIGN}'")
        return

    if args.breakdown:
        total = len(allrows)
        with_email = [s for s in allrows if s.get("email")]
        no_token = [s for s in with_email if not s.get("unsub_token")]
        print(f"breakdown: {total} rows total")
        print(f"breakdown: {len([s for s in allrows if not s.get('email')])} no email")
        print(f"breakdown: {len(subs)} confirmed/mailable (got the blast)")
        print(f"breakdown: {len(unconf)} unconfirmed (email+token, confirmed_at empty)")
        print(f"breakdown: {len(no_token)} have email but no token (unsubscribed/other)")
        return

    key = os.environ.get("BREVO_API_KEY", "").strip()
    if not key:
        sys.exit("note: BREVO_API_KEY not set")
    from_name, from_email = SA.parse_sender(
        os.environ.get("ALERTS_FROM", "GoldRates <alerts@mygoldrates.com>"))

    def body_for(s):
        unsub = f"{SA.SITE_URL}/unsubscribe.html?t={s['unsub_token']}"
        return tmpl.replace("{{unsub}}", unsub), unsub

    def send(to_email, body, unsub):
        msg = {"sender": {"name": from_name, "email": from_email},
               "to": [{"email": to_email}], "subject": SUBJECT, "htmlContent": body,
               "headers": {"List-Unsubscribe": f"<{unsub}>",
                           "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}}
        r = SA.requests.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={"api-key": key, "accept": "application/json",
                     "content-type": "application/json"},
            json=msg, timeout=30)
        if r.status_code >= 300:
            print(f"note: {to_email[:2]}… not sent: HTTP {r.status_code} {r.text[:200]}")
        return r.status_code < 300

    if args.to:
        sample = next((s for s in subs if s["email"].lower() == args.to.lower()), None) or \
            {"name": "", "email": args.to, "unsub_token": "00000000-0000-0000-0000-000000000000"}
        body, unsub = body_for(sample)
        ok = send(args.to, body, unsub)
        print("note: test copy", "sent" if ok else "FAILED")
        sys.exit(0 if ok else 1)

    if args.unconfirmed:
        # Two mails to each unconfirmed address, both via proven paths:
        #  1) the afternoon note (recorded under the -unconfirmed campaign), and
        #  2) the Worker's own confirmation email (POST /sub/confirm), which mints
        #     a per-subscriber token and is throttled server-side ("sent today").
        done = {r["email"].lower() for r in sb.table("email_campaigns").select("email")
                .eq("campaign", CAMPAIGN_UNCONF).execute().data}
        todo = [s for s in unconf if s["email"].lower() not in done]
        sent = nudged = 0
        for s in todo:
            body, unsub = body_for(s)
            if send(s["email"], body, unsub):
                sb.table("email_campaigns").insert(
                    {"campaign": CAMPAIGN_UNCONF, "email": s["email"].lower()}).execute()
                sent += 1
            try:
                r = SA.requests.post(f"{SA.JD_API}/sub/confirm",
                                     json={"email": s["email"]}, timeout=15)
                if r.status_code < 300:
                    nudged += 1
            except Exception:
                pass
        print(f"note: unconfirmed — note sent {sent}/{len(todo)}, "
              f"confirm nudge fired {nudged}/{len(todo)} ({len(done)} already had the note)")
        if sent < len(todo):
            sys.exit(1)
        return

    # --send: skip anyone already recorded for this campaign
    done = {r["email"].lower() for r in sb.table("email_campaigns").select("email")
            .eq("campaign", CAMPAIGN).execute().data}
    todo = [s for s in subs if s["email"].lower() not in done]
    sent = 0
    for s in todo:
        body, unsub = body_for(s)
        if send(s["email"], body, unsub):
            sb.table("email_campaigns").insert(
                {"campaign": CAMPAIGN, "email": s["email"].lower()}).execute()
            sent += 1
    print(f"note: sent {sent} of {len(todo)} ({len(done)} already had it)")
    if sent < len(todo):
        sys.exit(1)   # some failed -> red run; a re-run sends only those left


if __name__ == "__main__":
    main()
