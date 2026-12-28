import re
from functools import wraps
from typing import Any, Callable

import mysql.connector
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from mysql.connector import errorcode
from mysql.connector.errors import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_db_connection, get_dict_cursor

auth = Blueprint("auth", __name__)

ID_PROOF_TYPES = ("Passport", "National ID", "Driver License", "Other")
DASHBOARD_ENDPOINTS = {
    "Admin": "admin.dashboard",
    "Receptionist": "receptionist.dashboard",
    "Guest": "guest.dashboard",
}


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if session.get("user_id") is None:
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def roles_required(*allowed_roles: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            if session.get("user_id") is None:
                return redirect(url_for("auth.login"))
            if session.get("role") not in allowed_roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _registration_values() -> dict[str, str]:
    fields = (
        "full_name",
        "email",
        "phone",
        "city",
        "id_proof_type",
        "id_proof_number",
        "age",
        "nationality",
        "address",
    )
    values = {field: request.form.get(field, "").strip() for field in fields}
    values["email"] = values["email"].lower()
    return values


def _registration_errors(values: dict[str, str]) -> tuple[list[str], int | None]:
    errors: list[str] = []
    for field, limit in (
        ("full_name", 120),
        ("phone", 20),
        ("city", 100),
        ("id_proof_number", 80),
        ("nationality", 80),
        ("address", 500),
    ):
        if not values[field] or len(values[field]) > limit:
            errors.append(f"Enter a value for {field.replace('_', ' ')} no longer than {limit} characters.")

    email = values["email"]
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        errors.append("Enter a valid email address.")

    if values["id_proof_type"] not in ID_PROOF_TYPES:
        errors.append("Choose a valid ID proof type.")

    age: int | None = None
    try:
        age = int(values["age"])
    except ValueError:
        errors.append("Enter an age between 0 and 120.")
    else:
        if not 0 <= age <= 120:
            errors.append("Enter an age between 0 and 120.")

    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")
    if not 8 <= len(password) <= 128:
        errors.append("Password must be between 8 and 128 characters.")
    if password != confirm_password:
        errors.append("Passwords do not match.")

    return errors, age


@auth.route("/register", methods=("GET", "POST"))
def register():
    if request.method == "GET":
        return render_template("register.html", form_data={}, proof_types=ID_PROOF_TYPES)

    values = _registration_values()
    errors, age = _registration_errors(values)
    if errors:
        for error in errors:
            flash(error, "danger")
        return render_template("register.html", form_data=values, proof_types=ID_PROOF_TYPES), 400

    connection = None
    try:
        connection = get_db_connection()
        connection.start_transaction()
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO users (full_name, email, password_hash, phone, role, city)
                VALUES (%s, %s, %s, %s, 'Guest', %s)
                """,
                (
                    values["full_name"],
                    values["email"],
                    generate_password_hash(request.form["password"]),
                    values["phone"],
                    values["city"],
                ),
            )
            user_id = cursor.lastrowid
            cursor.execute(
                """
                INSERT INTO guests
                  (user_id, id_proof_type, id_proof_number, age, nationality, address)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    user_id,
                    values["id_proof_type"],
                    values["id_proof_number"],
                    age,
                    values["nationality"],
                    values["address"],
                ),
            )
        connection.commit()
    except IntegrityError as error:
        if connection is not None:
            connection.rollback()
        if error.errno == errorcode.ER_DUP_ENTRY:
            flash("That email address or ID proof number is already registered.", "danger")
        else:
            current_app.logger.exception("Guest registration failed due to a database constraint.")
            flash("Registration could not be completed.", "danger")
        return render_template("register.html", form_data=values, proof_types=ID_PROOF_TYPES), 400
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        current_app.logger.exception("MySQL error while registering a guest.")
        flash("Registration is temporarily unavailable. Please try again.", "danger")
        return render_template("register.html", form_data=values, proof_types=ID_PROOF_TYPES), 503

    flash("Your account was created. You can now sign in.", "success")
    return redirect(url_for("auth.login"))


@auth.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not email or not password:
        flash("Enter both your email address and password.", "danger")
        return render_template("login.html"), 400

    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id, full_name, email, password_hash, role
                FROM users
                WHERE email = %s
                """,
                (email,),
            )
            user = cursor.fetchone()
    except mysql.connector.Error:
        current_app.logger.exception("MySQL error while signing in.")
        flash("Sign-in is temporarily unavailable. Please try again.", "danger")
        return render_template("login.html"), 503

    if user is None or not check_password_hash(user["password_hash"], password):
        flash("Email or password is incorrect.", "danger")
        return render_template("login.html"), 401

    session.clear()
    session["user_id"] = user["user_id"]
    session["full_name"] = user["full_name"]
    session["role"] = user["role"]
    return redirect(url_for("auth.dashboard"))


@auth.post("/logout")
def logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("auth.login"))


@auth.get("/dashboard")
@login_required
def dashboard():
    endpoint = DASHBOARD_ENDPOINTS.get(session.get("role"))
    if endpoint is None:
        session.clear()
        abort(403)
    return redirect(url_for(endpoint))


