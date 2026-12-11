#!/usr/bin/env python3
"""One-off subscriber note: today's gold rate, the trend, the levels to watch and
what the Fed's rate rise means (afternoon, 11 Dec 2026).

Modelled on promo_email.py so it reuses the proven send path: the finished HTML
(email_notes/afternoon-note-2026-12-11.html, with a {{unsub}} placeholder) goes to
every MAILABLE subscriber through Brevo, each with a one-click unsubscribe, and
every send is recorded in email_campaigns so a re-run never emails anyone twice.

Modes (run by the send-afternoon-note workflow):
  --count        count recipients, send nothing
  --to EMAIL     one test copy to EMAIL only (not recorded)
  --send         send to all mailable subscribers not yet sent this campaign
"""
import argparse
import os
import sys

import send_alerts as SA

CAMPAIGN = "afternoon-note-2026-12-11"
SUBJECT = ("Gold today ₹12,846/g — the trend, the levels to watch, "
           "and what the Fed hike means")
HTML_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "email_notes", "afternoon-note-2026-12-11.html")


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--count", action="store_true", help="count recipients, send nothing")
    g.add_argument("--to", help="send one test copy to this address only")
    g.add_argument("--send", action="store_true", help="send to all mailable subscribers")
    args = ap.parse_args()

    tmpl = open(HTML_FILE, encoding="utf-8").read()
    if "{{unsub}}" not in tmpl:
        sys.exit("note: HTML is missing the {{unsub}} placeholder")

    from supabase import create_client
    sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])
    subs = [s for s in SA.subscribers(sb, "name, email, unsub_token") if SA.mailable(s)]

    if args.count:
        print(f"note: {len(subs)} mailable subscribers would receive '{CAMPAIGN}'")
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
