# FixRoute

A Flask prototype for a device-repair service with door-to-door logistics:
a customer requests a repair, a **driver** picks the device up and drops it
at the nearest **repair store**, staff/admin mark the repair complete, and a
driver returns the device to the customer's residence. Payment is simulated
(no real card processing).

## Requirements

- Python 3.9+
- Flask (that's it — no database server, no other services)

## Setup

```bash
pip install flask
python app.py
```

Then open **http://127.0.0.1:5000**. The database (`fixroute.db`, SQLite)
is created and seeded automatically on first run, with 4 repair stores in
the DFW area and two demo accounts:

| Role   | Email                  | Password  |
|--------|-------------------------|-----------|
| Admin  | admin@fixroute.demo     | admin123  |
| Driver | driver@fixroute.demo    | driver123 |

Create a customer account from the **Get Started** page.

## How the workflow works

1. **Customer** submits a repair request (device type, issue, address).
   The nearest repair store is auto-selected by straight-line distance.
2. **Customer** pays (simulated checkout — any card number works).
3. The paid order enters the **driver job board** as an open pickup job.
   Any driver can claim it, then mark it picked up, then dropped at the store.
4. That same **driver** — who is coordinating with the (third-party) repair
   store, since FixRoute doesn't run its own — marks the order "repair
   started," then "repair complete" once the store finishes.
5. The completed order re-enters the job board as an open **return-delivery**
   job. A driver (same or different one) claims it, marks it picked up from
   the store, then marks it delivered to the customer's residence.
6. **Admin** has a read-only operations view of every order, its status, and
   which driver is handling it — but doesn't manage the repair status itself.
7. The **customer** can track progress at any time on the order page, which
   shows a 6-stage route tracker (Requested → Picked up → At store →
   Repaired → Returning → Delivered).

## Project structure

```
fixroute/
├── app.py              Routes, session-based auth, request handling
├── db.py                SQLite schema, seed data, query helpers
├── templates/           Jinja2 templates
├── static/style.css     Design system (blueprint/waybill styling)
└── fixroute.db           Created automatically on first run
```

## Notes / what's simulated vs. real

- **Payment** is a mock checkout form — no Stripe/PayPal integration, no
  real charge occurs. Swapping in a real processor means adding a payment
  API call inside `pay_order()` in `app.py`.
- **Distance/nearest-store matching** uses straight-line (haversine)
  distance from lat/lng coordinates the customer enters — there's no live
  geocoding of street addresses.
- **Driver dispatch** is a self-serve job board (drivers claim open jobs)
  rather than automatic assignment — this keeps the demo simple but could
  be swapped for auto-assignment logic.
- Auth is a simple session-based login (Flask sessions + password hashing),
  not a full production auth system (no email verification, password reset,
  rate limiting, etc.).
