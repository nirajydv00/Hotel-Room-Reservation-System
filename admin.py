import re
from decimal import Decimal, InvalidOperation

import mysql.connector
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from mysql.connector import errorcode
from mysql.connector.errors import IntegrityError
from werkzeug.security import generate_password_hash

from auth import roles_required
from db import get_db_connection, get_dict_cursor, rollback_db_connection

admin = Blueprint("admin", __name__, url_prefix="/admin")

ROOM_STATUSES = ("Available", "Reserved", "Occupied", "Maintenance")


def _decimal_value(raw: str, label: str) -> tuple[Decimal | None, str | None]:
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None, f"Enter a valid {label}."
    if not value.is_finite() or value <= 0 or value > Decimal("99999999.99"):
        return None, f"{label.capitalize()} must be greater than zero and within the supported range."
    try:
        rounded_value = value.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None, f"Enter a valid {label}."
    if rounded_value != value:
        return None, f"{label.capitalize()} can have no more than two decimal places."
    return value, None


def _room_type_form_values() -> tuple[dict[str, str], list[str]]:
    values = {
        "type_name": request.form.get("type_name", "").strip(),
        "description": request.form.get("description", "").strip(),
        "base_tariff": request.form.get("base_tariff", "").strip(),
        "max_occupancy": request.form.get("max_occupancy", "").strip(),
        "amenities": request.form.get("amenities", "").strip(),
    }
    errors: list[str] = []
    for field, limit in (("type_name", 80), ("description", 1000), ("amenities", 1000)):
        if not values[field] or len(values[field]) > limit:
            errors.append(f"Enter {field.replace('_', ' ')} (maximum {limit} characters).")

    tariff, tariff_error = _decimal_value(values["base_tariff"], "tariff")
    if tariff_error:
        errors.append(tariff_error)
    values["base_tariff"] = str(tariff) if tariff is not None else values["base_tariff"]

    try:
        occupancy = int(values["max_occupancy"])
    except ValueError:
        errors.append("Maximum occupancy must be a whole number from 1 to 20.")
    else:
        if not 1 <= occupancy <= 20:
            errors.append("Maximum occupancy must be a whole number from 1 to 20.")
    return values, errors


def _load_room_types() -> list[dict]:
    with get_dict_cursor() as cursor:
        cursor.execute("SELECT type_id, type_name FROM room_types ORDER BY type_name")
        return cursor.fetchall()


@admin.get("/dashboard")
@roles_required("Admin")
def dashboard():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT
                  COUNT(*) AS room_count,
                  SUM(status = 'Occupied') AS occupied_count,
                  SUM(status <> 'Maintenance') AS operational_count,
                  ROUND(
                    100 * SUM(status = 'Occupied') /
                    NULLIF(SUM(status <> 'Maintenance'), 0),
                    2
                  ) AS occupancy_percentage
                FROM rooms
                """
            )
            occupancy = cursor.fetchone()
            cursor.execute(
                """
                SELECT COALESCE(SUM(amount_paid), 0) AS total_revenue
                FROM payments
                WHERE payment_status = 'Completed'
                """
            )
            revenue = cursor.fetchone()
            cursor.execute(
                """
                SELECT
                  rt.type_name,
                  COALESCE(SUM(p.amount_paid), 0) AS category_revenue
                FROM room_types AS rt
                LEFT JOIN rooms AS rm ON rm.type_id = rt.type_id
                LEFT JOIN reservations AS rs ON rs.room_id = rm.room_id
                LEFT JOIN payments AS p
                  ON p.reservation_id = rs.reservation_id
                  AND p.payment_status = 'Completed'
                GROUP BY rt.type_id, rt.type_name
                ORDER BY category_revenue DESC, rt.type_name
                """
            )
            category_revenue = cursor.fetchall()
            cursor.execute(
                """
                SELECT booking_status, COUNT(*) AS reservation_count
                FROM reservations
                GROUP BY booking_status
                ORDER BY booking_status
                """
            )
            reservation_stats = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load the admin dashboard.")
        flash("Dashboard data is temporarily unavailable.", "danger")
        return render_template("admin_dashboard.html"), 503

    return render_template(
        "admin_dashboard.html",
        occupancy=occupancy,
        revenue=revenue,
        category_revenue=category_revenue,
        reservation_stats=reservation_stats,
    )


@admin.route("/room-types", methods=("GET", "POST"))
@roles_required("Admin")
def room_types():
    if request.method == "POST":
        values, errors = _room_type_form_values()
        if errors:
            for error in errors:
                flash(error, "danger")
            return redirect(url_for("admin.room_types"))
        try:
            with get_dict_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO room_types
                      (type_name, description, base_tariff, max_occupancy, amenities)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        values["type_name"],
                        values["description"],
                        values["base_tariff"],
                        int(values["max_occupancy"]),
                        values["amenities"],
                    ),
                )
            get_db_connection().commit()
        except IntegrityError as error:
            rollback_db_connection()
            if error.errno == errorcode.ER_DUP_ENTRY:
                flash("A room category with that name already exists.", "danger")
            else:
                current_app.logger.exception("Room category creation violated a database constraint.")
                flash("The room category could not be created.", "danger")
            return redirect(url_for("admin.room_types"))
        except mysql.connector.Error:
            rollback_db_connection()
            current_app.logger.exception("Could not create a room category.")
            flash("The room category could not be created.", "danger")
            return redirect(url_for("admin.room_types"))
        flash("Room category created.", "success")
        return redirect(url_for("admin.room_types"))

    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT type_id, type_name, description, base_tariff, max_occupancy, amenities
                FROM room_types
                ORDER BY type_name
                """
            )
            categories = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load room categories.")
        flash("Room categories are temporarily unavailable.", "danger")
        return render_template("admin_room_types.html", categories=[]), 503
    return render_template("admin_room_types.html", categories=categories)


@admin.route("/room-types/<int:type_id>/edit", methods=("GET", "POST"))
@roles_required("Admin")
def edit_room_type(type_id: int):
    if request.method == "POST":
        values, errors = _room_type_form_values()
        if errors:
            for error in errors:
                flash(error, "danger")
            return redirect(url_for("admin.edit_room_type", type_id=type_id))
        try:
            with get_dict_cursor() as cursor:
                cursor.execute("SELECT type_id FROM room_types WHERE type_id = %s", (type_id,))
                updated = cursor.fetchone() is not None
                if updated:
                    cursor.execute(
                        """
                        UPDATE room_types
                        SET type_name = %s, description = %s, base_tariff = %s,
                            max_occupancy = %s, amenities = %s
                        WHERE type_id = %s
                        """,
                        (
                            values["type_name"],
                            values["description"],
                            values["base_tariff"],
                            int(values["max_occupancy"]),
                            values["amenities"],
                            type_id,
                        ),
                    )
            get_db_connection().commit()
        except IntegrityError as error:
            rollback_db_connection()
            if error.errno == errorcode.ER_DUP_ENTRY:
                flash("A room category with that name already exists.", "danger")
            else:
                current_app.logger.exception("Room category update violated a database constraint.")
                flash("The room category could not be updated.", "danger")
            return redirect(url_for("admin.edit_room_type", type_id=type_id))
        except mysql.connector.Error:
            rollback_db_connection()
            current_app.logger.exception("Could not update a room category.")
            flash("The room category could not be updated.", "danger")
            return redirect(url_for("admin.edit_room_type", type_id=type_id))
        if not updated:
            flash("Room category not found.", "warning")
        else:
            flash("Room category updated.", "success")
        return redirect(url_for("admin.room_types"))

    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT type_id, type_name, description, base_tariff, max_occupancy, amenities
                FROM room_types
                WHERE type_id = %s
                """,
                (type_id,),
            )
            category = cursor.fetchone()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load the room category for editing.")
        flash("The room category could not be loaded.", "danger")
        return redirect(url_for("admin.room_types"))
    if category is None:
        return "Room category not found.", 404
    return render_template("admin_room_type_form.html", category=category)


@admin.post("/room-types/<int:type_id>/delete")
@roles_required("Admin")
def delete_room_type(type_id: int):
    try:
        with get_dict_cursor() as cursor:
            cursor.execute("DELETE FROM room_types WHERE type_id = %s", (type_id,))
            deleted = cursor.rowcount
        get_db_connection().commit()
    except IntegrityError:
        rollback_db_connection()
        flash("This room category is in use and cannot be deleted.", "danger")
        return redirect(url_for("admin.room_types"))
    except mysql.connector.Error:
        rollback_db_connection()
        current_app.logger.exception("Could not delete the room category.")
        flash("The room category could not be deleted.", "danger")
        return redirect(url_for("admin.room_types"))
    flash("Room category deleted." if deleted else "Room category not found.", "success" if deleted else "warning")
    return redirect(url_for("admin.room_types"))


def _room_form_values() -> tuple[dict[str, str], list[str]]:
    values = {
        "room_number": request.form.get("room_number", "").strip(),
        "type_id": request.form.get("type_id", "").strip(),
        "floor_number": request.form.get("floor_number", "").strip(),
        "status": request.form.get("status", "Available").strip(),
    }
    errors: list[str] = []
    if not values["room_number"] or len(values["room_number"]) > 10:
        errors.append("Room number is required and must be no longer than 10 characters.")
    try:
        type_id = int(values["type_id"])
        if type_id < 1:
            raise ValueError
    except ValueError:
        errors.append("Choose a valid room category.")
    try:
        floor_number = int(values["floor_number"])
        if not 0 <= floor_number <= 200:
            raise ValueError
    except ValueError:
        errors.append("Floor number must be a whole number from 0 to 200.")
    if values["status"] not in ROOM_STATUSES:
        errors.append("Choose a valid room status.")
    return values, errors


@admin.route("/rooms", methods=("GET", "POST"))
@roles_required("Admin")
def rooms():
    if request.method == "POST":
        values, errors = _room_form_values()
        if errors:
            for error in errors:
                flash(error, "danger")
            return redirect(url_for("admin.rooms"))
        try:
            with get_dict_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO rooms (room_number, type_id, floor_number, status)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        values["room_number"],
                        int(values["type_id"]),
                        int(values["floor_number"]),
                        values["status"],
                    ),
                )
            get_db_connection().commit()
        except IntegrityError as error:
            rollback_db_connection()
            message = (
                "That room number already exists."
                if error.errno == errorcode.ER_DUP_ENTRY
                else "Choose an existing room category."
            )
            flash(message, "danger")
            return redirect(url_for("admin.rooms"))
        except mysql.connector.Error:
            rollback_db_connection()
            current_app.logger.exception("Could not create the room.")
            flash("The room could not be created.", "danger")
            return redirect(url_for("admin.rooms"))
        flash("Room added.", "success")
        return redirect(url_for("admin.rooms"))

    try:
        categories = _load_room_types()
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT rm.room_id, rm.room_number, rm.type_id, rt.type_name,
                       rm.floor_number, rm.status, rm.last_updated
                FROM rooms AS rm
                INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
                ORDER BY rm.floor_number, rm.room_number
                """
            )
            room_list = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load rooms.")
        flash("Rooms are temporarily unavailable.", "danger")
        return render_template("admin_rooms.html", categories=[], rooms=[], room_statuses=ROOM_STATUSES), 503
    return render_template(
        "admin_rooms.html",
        categories=categories,
        rooms=room_list,
        room_statuses=ROOM_STATUSES,
    )


@admin.route("/rooms/<int:room_id>/edit", methods=("GET", "POST"))
@roles_required("Admin")
def edit_room(room_id: int):
    try:
        categories = _load_room_types()
        if request.method == "GET":
            with get_dict_cursor() as cursor:
                cursor.execute(
                    """
                    SELECT room_id, room_number, type_id, floor_number, status
                    FROM rooms
                    WHERE room_id = %s
                    """,
                    (room_id,),
                )
                room = cursor.fetchone()
            if room is None:
                return "Room not found.", 404
            return render_template(
                "admin_room_form.html",
                room=room,
                categories=categories,
                room_statuses=ROOM_STATUSES,
            )
    except mysql.connector.Error:
        current_app.logger.exception("Could not load the room for editing.")
        flash("The room could not be loaded.", "danger")
        return redirect(url_for("admin.rooms"))

    values, errors = _room_form_values()
    if errors:
        for error in errors:
            flash(error, "danger")
        return redirect(url_for("admin.edit_room", room_id=room_id))
    try:
        with get_dict_cursor() as cursor:
            cursor.execute("SELECT room_id FROM rooms WHERE room_id = %s", (room_id,))
            updated = cursor.fetchone() is not None
            if updated:
                cursor.execute(
                    """
                    UPDATE rooms
                    SET room_number = %s, type_id = %s, floor_number = %s, status = %s
                    WHERE room_id = %s
                    """,
                    (
                        values["room_number"],
                        int(values["type_id"]),
                        int(values["floor_number"]),
                        values["status"],
                        room_id,
                    ),
                )
        get_db_connection().commit()
    except IntegrityError as error:
        rollback_db_connection()
        message = (
            "That room number already exists."
            if error.errno == errorcode.ER_DUP_ENTRY
            else "Choose an existing room category."
        )
        flash(message, "danger")
        return redirect(url_for("admin.edit_room", room_id=room_id))
    except mysql.connector.Error:
        rollback_db_connection()
        current_app.logger.exception("Could not update the room.")
        flash("The room could not be updated.", "danger")
        return redirect(url_for("admin.edit_room", room_id=room_id))
    flash("Room updated." if updated else "Room not found.", "success" if updated else "warning")
    return redirect(url_for("admin.rooms"))


@admin.post("/rooms/<int:room_id>/delete")
@roles_required("Admin")
def delete_room(room_id: int):
    try:
        with get_dict_cursor() as cursor:
            cursor.execute("DELETE FROM rooms WHERE room_id = %s", (room_id,))
            deleted = cursor.rowcount
        get_db_connection().commit()
    except IntegrityError:
        rollback_db_connection()
        flash("This room has reservation history and cannot be deleted.", "danger")
        return redirect(url_for("admin.rooms"))
    except mysql.connector.Error:
        rollback_db_connection()
        current_app.logger.exception("Could not delete the room.")
        flash("The room could not be deleted.", "danger")
        return redirect(url_for("admin.rooms"))
    flash("Room deleted." if deleted else "Room not found.", "success" if deleted else "warning")
    return redirect(url_for("admin.rooms"))


@admin.get("/guests")
@roles_required("Admin")
def guests():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT g.guest_id, u.full_name, u.email, u.phone, u.city,
                       g.id_proof_type, g.id_proof_number, g.age, g.nationality,
                       g.loyalty_tier
                FROM guests AS g
                INNER JOIN users AS u ON u.user_id = g.user_id
                ORDER BY u.full_name
                """
            )
            guest_list = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load the guest list.")
        flash("Guest information is temporarily unavailable.", "danger")
        return render_template("admin_guests.html", guests=[]), 503
    return render_template("admin_guests.html", guests=guest_list)


@admin.get("/reservations")
@roles_required("Admin")
def reservations():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT rs.reservation_id, u.full_name AS guest_name, rm.room_number,
                       rt.type_name, rs.check_in_date, rs.check_out_date,
                       rs.num_guests, rs.total_amount, rs.booking_status, rs.created_at
                FROM reservations AS rs
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                INNER JOIN users AS u ON u.user_id = g.user_id
                INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
                INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
                ORDER BY rs.created_at DESC
                """
            )
            reservation_list = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load reservations.")
        flash("Reservations are temporarily unavailable.", "danger")
        return render_template("admin_reservations.html", reservations=[]), 503
    return render_template("admin_reservations.html", reservations=reservation_list)


def _receptionist_values() -> tuple[dict[str, str], list[str]]:
    values = {
        "full_name": request.form.get("full_name", "").strip(),
        "email": request.form.get("email", "").strip().lower(),
        "phone": request.form.get("phone", "").strip(),
        "city": request.form.get("city", "").strip(),
        "password": request.form.get("password", ""),
    }
    errors = []
    for field, limit in (("full_name", 120), ("email", 254), ("phone", 20), ("city", 100)):
        if not values[field] or len(values[field]) > limit:
            errors.append(f"Enter {field.replace('_', ' ')} (maximum {limit} characters).")
    if values["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["email"]):
        errors.append("Enter a valid email address.")
    return values, errors


@admin.route("/receptionists", methods=("GET", "POST"))
@roles_required("Admin")
def receptionists():
    if request.method == "POST":
        values, errors = _receptionist_values()
        if not 8 <= len(values["password"]) <= 128:
            errors.append("Password must be between 8 and 128 characters.")
        if errors:
            for error in errors:
                flash(error, "danger")
            return redirect(url_for("admin.receptionists"))
        try:
            with get_dict_cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO users (full_name, email, password_hash, phone, role, city)
                    VALUES (%s, %s, %s, %s, 'Receptionist', %s)
                    """,
                    (
                        values["full_name"],
                        values["email"],
                        generate_password_hash(values["password"]),
                        values["phone"],
                        values["city"],
                    ),
                )
            get_db_connection().commit()
        except IntegrityError as error:
            rollback_db_connection()
            if error.errno == errorcode.ER_DUP_ENTRY:
                flash("That email address is already registered.", "danger")
            else:
                current_app.logger.exception("Receptionist creation violated a database constraint.")
                flash("The receptionist account could not be created.", "danger")
            return redirect(url_for("admin.receptionists"))
        except mysql.connector.Error:
            rollback_db_connection()
            current_app.logger.exception("Could not create a receptionist account.")
            flash("The receptionist account could not be created.", "danger")
            return redirect(url_for("admin.receptionists"))
        flash("Receptionist account created.", "success")
        return redirect(url_for("admin.receptionists"))

    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id, full_name, email, phone, city, created_at
                FROM users
                WHERE role = 'Receptionist'
                ORDER BY full_name
                """
            )
            receptionist_list = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load receptionist accounts.")
        flash("Receptionist accounts are temporarily unavailable.", "danger")
        return render_template("admin_receptionists.html", receptionists=[]), 503
    return render_template("admin_receptionists.html", receptionists=receptionist_list)


@admin.route("/receptionists/<int:user_id>/edit", methods=("GET", "POST"))
@roles_required("Admin")
def edit_receptionist(user_id: int):
    if request.method == "POST":
        values, errors = _receptionist_values()
        password = values.pop("password")
        if password and not 8 <= len(password) <= 128:
            errors.append("Password must be between 8 and 128 characters.")
        if errors:
            for error in errors:
                flash(error, "danger")
            return redirect(url_for("admin.edit_receptionist", user_id=user_id))
        try:
            with get_dict_cursor() as cursor:
                cursor.execute(
                    "SELECT user_id FROM users WHERE user_id = %s AND role = 'Receptionist'",
                    (user_id,),
                )
                updated = cursor.fetchone() is not None
                if updated and password:
                    cursor.execute(
                        """
                        UPDATE users
                        SET full_name = %s, email = %s, phone = %s, city = %s, password_hash = %s
                        WHERE user_id = %s AND role = 'Receptionist'
                        """,
                        (
                            values["full_name"],
                            values["email"],
                            values["phone"],
                            values["city"],
                            generate_password_hash(password),
                            user_id,
                        ),
                    )
                elif updated:
                    cursor.execute(
                        """
                        UPDATE users
                        SET full_name = %s, email = %s, phone = %s, city = %s
                        WHERE user_id = %s AND role = 'Receptionist'
                        """,
                        (values["full_name"], values["email"], values["phone"], values["city"], user_id),
                    )
            get_db_connection().commit()
        except IntegrityError as error:
            rollback_db_connection()
            if error.errno == errorcode.ER_DUP_ENTRY:
                flash("That email address is already registered.", "danger")
            else:
                current_app.logger.exception("Receptionist update violated a database constraint.")
                flash("The receptionist account could not be updated.", "danger")
            return redirect(url_for("admin.edit_receptionist", user_id=user_id))
        except mysql.connector.Error:
            rollback_db_connection()
            current_app.logger.exception("Could not update a receptionist account.")
            flash("The receptionist account could not be updated.", "danger")
            return redirect(url_for("admin.edit_receptionist", user_id=user_id))
        flash("Receptionist account updated." if updated else "Receptionist account not found.", "success" if updated else "warning")
        return redirect(url_for("admin.receptionists"))

    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT user_id, full_name, email, phone, city
                FROM users
                WHERE user_id = %s AND role = 'Receptionist'
                """,
                (user_id,),
            )
            receptionist_account = cursor.fetchone()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load the receptionist account.")
        flash("The receptionist account could not be loaded.", "danger")
        return redirect(url_for("admin.receptionists"))
    if receptionist_account is None:
        return "Receptionist account not found.", 404
    return render_template("admin_receptionist_form.html", account=receptionist_account)


@admin.post("/receptionists/<int:user_id>/delete")
@roles_required("Admin")
def delete_receptionist(user_id: int):
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                "DELETE FROM users WHERE user_id = %s AND role = 'Receptionist'",
                (user_id,),
            )
            deleted = cursor.rowcount
        get_db_connection().commit()
    except IntegrityError:
        rollback_db_connection()
        flash("This account has processed payments and cannot be deleted.", "danger")
        return redirect(url_for("admin.receptionists"))
    except mysql.connector.Error:
        rollback_db_connection()
        current_app.logger.exception("Could not delete the receptionist account.")
        flash("The receptionist account could not be deleted.", "danger")
        return redirect(url_for("admin.receptionists"))
    flash("Receptionist account deleted." if deleted else "Receptionist account not found.", "success" if deleted else "warning")
    return redirect(url_for("admin.receptionists"))
