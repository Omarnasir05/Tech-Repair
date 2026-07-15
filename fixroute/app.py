import functools
from types import SimpleNamespace

from flask import Flask, render_template, redirect, url_for, request, flash, abort, session, g
from werkzeug.security import generate_password_hash, check_password_hash

import db

app = Flask(__name__)
app.config["SECRET_KEY"] = "dev-secret-key-change-in-production"
app.config["DB_PATH"] = "fixroute.db"

app.teardown_appcontext(db.close_db)

ANONYMOUS = SimpleNamespace(is_authenticated=False, role=None, name=None, id=None)


# --------------------------------------------------------------- identity --

@app.before_request
def load_logged_in_user():
    user_id = session.get("user_id")
    row = db.get_user_by_id(user_id) if user_id else None
    if row:
        g.user = SimpleNamespace(is_authenticated=True, **dict(row))
    else:
        g.user = ANONYMOUS


@app.context_processor
def inject_user():
    return {"current_user": g.user}


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user.is_authenticated:
            flash("Please sign in to continue.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def role_required(role):
    if not g.user.is_authenticated or g.user.role != role:
        abort(403)


# ------------------------------------------------------------------ auth --

@app.route("/")
def index():
    if g.user.is_authenticated:
        return redirect(url_for("dashboard"))
    stores = db.get_all_stores()
    return render_template("index.html", stores=stores, device_prices=db.DEVICE_PRICES)


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = request.form.get("role", "customer")
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()

        if role not in ("customer", "driver"):
            role = "customer"

        if not name or not email or not password:
            flash("Name, email, and password are required.", "error")
            return render_template("register.html")

        if db.get_user_by_email(email):
            flash("An account with that email already exists.", "error")
            return render_template("register.html")

        user_id = db.create_user(name, email, generate_password_hash(password), role, phone, address)
        session.clear()
        session["user_id"] = user_id
        flash("Welcome to FixRoute!", "success")
        return redirect(url_for("dashboard"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = db.get_user_by_email(email)
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("dashboard"))
        flash("Incorrect email or password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    if g.user.role == "customer":
        return redirect(url_for("customer_dashboard"))
    if g.user.role == "driver":
        return redirect(url_for("driver_dashboard"))
    if g.user.role == "admin":
        return redirect(url_for("admin_dashboard"))
    abort(403)


# -------------------------------------------------------------- customer --

@app.route("/orders/new", methods=["GET", "POST"])
@login_required
def new_order():
    role_required("customer")
    stores = db.get_all_stores()

    if request.method == "POST":
        device_type = request.form.get("device_type", "Other")
        issue = request.form.get("issue_description", "").strip()
        address = request.form.get("address", "").strip()
        try:
            lat = float(request.form.get("lat", "32.8371"))
            lng = float(request.form.get("lng", "-97.0819"))
        except ValueError:
            lat, lng = 32.8371, -97.0819

        if not issue or not address:
            flash("Please describe the issue and provide your address.", "error")
            return render_template("new_request.html", stores=stores, device_prices=db.DEVICE_PRICES)

        store = db.nearest_store(lat, lng)
        if not store:
            flash("No repair stores are available right now.", "error")
            return redirect(url_for("customer_dashboard"))

        amount = db.DEVICE_PRICES.get(device_type, 99.0)
        order_id = db.create_order(g.user.id, store["id"], device_type, issue, address, lat, lng, amount)
        flash(f"Request created. {store['name']} is your nearest repair store.", "success")
        return redirect(url_for("pay_order", order_id=order_id))

    return render_template("new_request.html", stores=stores, device_prices=db.DEVICE_PRICES)


@app.route("/customer")
@login_required
def customer_dashboard():
    role_required("customer")
    orders = db.list_orders_by_customer(g.user.id)
    return render_template("customer_dashboard.html", orders=orders)


@app.route("/orders/<int:order_id>")
@login_required
def order_detail(order_id):
    order = db.get_order(order_id)
    if order is None:
        abort(404)
    allowed_ids = {order.customer_id, order.pickup_driver_id, order.delivery_driver_id}
    if g.user.role != "admin" and g.user.id not in allowed_ids:
        abort(403)
    return render_template("order_detail.html", order=order, stage_names=db.STAGE_NAMES)


@app.route("/orders/<int:order_id>/pay", methods=["GET", "POST"])
@login_required
def pay_order(order_id):
    order = db.get_order(order_id)
    if order is None:
        abort(404)
    if order.customer_id != g.user.id:
        abort(403)
    if order.payment_status == "paid":
        return redirect(url_for("order_detail", order_id=order.id))

    if request.method == "POST":
        card = request.form.get("card_number", "").replace(" ", "")
        if len(card) < 4:
            flash("Enter a valid (simulated) card number.", "error")
            return render_template("payment.html", order=order)
        db.mark_paid(order_id, card[-4:])
        flash("Payment successful \u2014 you're in the pickup queue!", "success")
        return redirect(url_for("order_detail", order_id=order_id))

    return render_template("payment.html", order=order)


# ---------------------------------------------------------------- driver --

@app.route("/driver")
@login_required
def driver_dashboard():
    role_required("driver")
    return render_template(
        "driver_dashboard.html",
        pickup_jobs=db.list_pickup_jobs(),
        delivery_jobs=db.list_delivery_jobs(),
        my_jobs=db.list_my_active_jobs(g.user.id),
    )


@app.route("/driver/orders/<int:order_id>/claim-pickup", methods=["POST"])
@login_required
def claim_pickup(order_id):
    role_required("driver")
    order = db.get_order(order_id)
    if order is None:
        abort(404)
    if order.status != "AWAITING_PICKUP":
        flash("That job was already claimed.", "error")
        return redirect(url_for("driver_dashboard"))
    db.claim_pickup(order_id, g.user.id)
    flash("Pickup job claimed. Head to the customer's address.", "success")
    return redirect(url_for("driver_dashboard"))


@app.route("/driver/orders/<int:order_id>/claim-delivery", methods=["POST"])
@login_required
def claim_delivery(order_id):
    role_required("driver")
    order = db.get_order(order_id)
    if order is None:
        abort(404)
    if order.status != "REPAIR_COMPLETE":
        flash("That job was already claimed.", "error")
        return redirect(url_for("driver_dashboard"))
    db.claim_delivery(order_id, g.user.id)
    flash("Return-delivery job claimed. Head to the repair store.", "success")
    return redirect(url_for("driver_dashboard"))


DRIVER_ADVANCE = {
    "PICKUP_ASSIGNED": "PICKED_UP",
    "PICKED_UP": "AT_STORE",
    "DELIVERY_ASSIGNED": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}


@app.route("/driver/orders/<int:order_id>/advance", methods=["POST"])
@login_required
def driver_advance(order_id):
    role_required("driver")
    order = db.get_order(order_id)
    if order is None:
        abort(404)
    is_pickup_leg = order.status in ("PICKUP_ASSIGNED", "PICKED_UP") and order.pickup_driver_id == g.user.id
    is_delivery_leg = order.status in ("DELIVERY_ASSIGNED", "OUT_FOR_DELIVERY") and order.delivery_driver_id == g.user.id
    if not (is_pickup_leg or is_delivery_leg):
        abort(403)
    next_status = DRIVER_ADVANCE.get(order.status)
    if not next_status:
        flash("This job can't be advanced further by a driver.", "error")
        return redirect(url_for("driver_dashboard"))
    db.set_status(order_id, next_status)
    flash(f"Order #{order_id} updated to: {db.STATUS_LABELS[next_status]}", "success")
    return redirect(url_for("driver_dashboard"))


@app.route("/driver/orders/<int:order_id>/start-repair", methods=["POST"])
@login_required
def driver_start_repair(order_id):
    role_required("driver")
    order = db.get_order(order_id)
    if order is None:
        abort(404)
    if order.pickup_driver_id != g.user.id:
        abort(403)
    if order.status != "AT_STORE":
        flash("Order must be at the store first.", "error")
    else:
        db.set_status(order_id, "IN_REPAIR")
        flash(f"Order #{order_id} marked as in repair.", "success")
    return redirect(url_for("driver_dashboard"))


@app.route("/driver/orders/<int:order_id>/complete-repair", methods=["POST"])
@login_required
def driver_complete_repair(order_id):
    role_required("driver")
    order = db.get_order(order_id)
    if order is None:
        abort(404)
    if order.pickup_driver_id != g.user.id:
        abort(403)
    if order.status != "IN_REPAIR":
        flash("Order must be in repair first.", "error")
    else:
        db.set_status(order_id, "REPAIR_COMPLETE")
        flash(f"Order #{order_id} marked repaired \u2014 it's now open on the job board for return delivery.", "success")
    return redirect(url_for("driver_dashboard"))


# ----------------------------------------------------------------- admin --

@app.route("/admin")
@login_required
def admin_dashboard():
    role_required("admin")
    orders = db.list_orders_all()
    stats = {
        "total": len(orders),
        "in_progress": len([o for o in orders if o.status not in ("DELIVERED", "PENDING_PAYMENT")]),
        "delivered": len([o for o in orders if o.status == "DELIVERED"]),
        "revenue": sum(o.amount for o in orders if o.payment_status == "paid"),
    }
    return render_template("admin_dashboard.html", orders=orders, stats=stats)





@app.route("/admin/stores", methods=["GET", "POST"])
@login_required
def admin_stores():
    role_required("admin")
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        address = request.form.get("address", "").strip()
        phone = request.form.get("phone", "").strip()
        try:
            lat = float(request.form.get("lat"))
            lng = float(request.form.get("lng"))
        except (TypeError, ValueError):
            flash("Latitude/longitude must be numbers.", "error")
            return redirect(url_for("admin_stores"))
        db.create_store(name, address, phone, lat, lng)
        flash(f"Added store: {name}", "success")
        return redirect(url_for("admin_stores"))

    return render_template("admin_stores.html", stores=db.get_all_stores())


# --------------------------------------------------------------- errors --

@app.errorhandler(403)
def forbidden(e):
    return render_template("error.html", code=403, message="You don't have access to that page."), 403


@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", code=404, message="That page doesn't exist."), 404


# -------------------------------------------------------------- bootstrap --

db.init_db(app)

if __name__ == "__main__":
    app.run(debug=True, port=5000)
