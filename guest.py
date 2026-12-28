import re
from datetime import date
from decimal import Decimal

import mysql.connector
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from mysql.connector import errorcode
from mysql.connector.errors import IntegrityError

from auth import roles_required
from db import get_db_connection, get_dict_cursor, rollback_db_connection

guest = Blueprint("guest", __name__, url_prefix="/guest")


class ReservationUnavailable(Exception):
    pass


def _parse_stay(
    check_in_raw: str,
    check_out_raw: str,
    guest_count_raw: str,
) -> tuple[date | None, date | None, int | None, list[str]]:
    errors: list[str] = []
    try:
        check_in = date.fromisoformat(check_in_raw)
    except ValueError:
        check_in = None
        errors.append("Enter a valid check-in date.")
    try:
        check_out = date.fromisoformat(check_out_raw)
    except ValueError:
        check_out = None
        errors.append("Enter a valid check-out date.")

    guest_count: int | None
    try:
        guest_count = int(guest_count_raw)
    except ValueError:
        guest_count = None
        errors.append("Guest count must be a whole number from 1 to 20.")
    else:
        if not 1 <= guest_count <= 20:
            errors.append("Guest count must be a whole number from 1 to 20.")

    if check_in is not None and check_in < date.today():
        errors.append("Check-in cannot be in the past.")
    if check_in is not None and check_out is not None and check_out <= check_in:
        errors.append("Check-out must be later than check-in.")
    return check_in, check_out, guest_count, errors


def _available_rooms(check_in: date, check_out: date, guest_count: int) -> list[dict]:
    with get_dict_cursor() as cursor:
        try:
            cursor.execute(
                "CALL sp_search_available_rooms(%s, %s, %s)",
                (check_in, check_out, guest_count),
            )
        except mysql.connector.Error as error:
            if error.errno != errorcode.ER_SP_DOES_NOT_EXIST:
                raise
            cursor.execute(
                """
                SELECT rm.room_id, rm.room_number, rt.type_name, rt.base_tariff,
                       rt.max_occupancy,
                       DATEDIFF(%s, %s) AS number_of_nights,
                       CAST(rt.base_tariff * DATEDIFF(%s, %s) AS DECIMAL(12, 2))
                         AS estimated_total_price
                FROM rooms AS rm
                INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
                WHERE rm.status <> 'Maintenance'
                  AND rt.max_occupancy >= %s
                  AND NOT EXISTS (
                    SELECT 1
                    FROM reservations AS rs
                    WHERE rs.room_id = rm.room_id
                      AND rs.booking_status IN ('Pending', 'Confirmed', 'Checked-In')
                      AND rs.check_in_date < %s
                      AND rs.check_out_date > %s
                  )
                ORDER BY rt.base_tariff, rm.room_number
                """,
                (
                    check_out,
                    check_in,
                    check_out,
                    check_in,
                    guest_count,
                    check_out,
                    check_in,
                ),
            )
            return cursor.fetchall()
        rooms = cursor.fetchall()
        while cursor.nextset():
            cursor.fetchall()
    return rooms


def _profile() -> dict | None:
    with get_dict_cursor() as cursor:
        cursor.execute(
            """
            SELECT u.full_name, u.email, u.phone, u.city, g.guest_id,
                   g.id_proof_type, g.id_proof_number, g.age, g.nationality, g.address
            FROM guests AS g
            INNER JOIN users AS u ON u.user_id = g.user_id
            WHERE g.user_id = %s
            """,
            (session["user_id"],),
        )
        return cursor.fetchone()


@guest.get("/dashboard")
@roles_required("Guest")
def dashboard():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT COUNT(*) AS reservation_count,
                       COALESCE(SUM(total_amount), 0) AS booked_total
                FROM reservations AS rs
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                WHERE g.user_id = %s
                """,
                (session["user_id"],),
            )
            reservation_summary = cursor.fetchone()
            cursor.execute(
                """
                SELECT COUNT(*) AS payment_count,
                       COALESCE(SUM(p.amount_paid), 0) AS completed_payments
                FROM payments AS p
                INNER JOIN reservations AS rs ON rs.reservation_id = p.reservation_id
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                WHERE g.user_id = %s
                  AND p.payment_status = 'Completed'
                """,
                (session["user_id"],),
            )
            payment_summary = cursor.fetchone()
            cursor.execute(
                """
                SELECT rs.reservation_id, rm.room_number, rt.type_name,
                       rs.check_in_date, rs.check_out_date, rs.total_amount, rs.booking_status
                FROM reservations AS rs
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
                INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
                WHERE g.user_id = %s
                ORDER BY rs.created_at DESC
                LIMIT 5
                """,
                (session["user_id"],),
            )
            recent_reservations = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load the guest dashboard.")
        flash("Dashboard data is temporarily unavailable.", "danger")
        return render_template("guest_dashboard.html"), 503
    return render_template(
        "guest_dashboard.html",
        reservation_summary=reservation_summary,
        payment_summary=payment_summary,
        reservations=recent_reservations,
    )


@guest.get("/rooms/search")
def search_rooms():
    check_in_raw = request.args.get("check_in_date", "")
    check_out_raw = request.args.get("check_out_date", "")
    guest_count_raw = request.args.get("num_guests", "1")
    if not check_in_raw and not check_out_raw:
        return render_template(
            "rooms.html",
            rooms=[],
            check_in_date="",
            check_out_date="",
            num_guests=guest_count_raw,
        )

    check_in, check_out, guest_count, errors = _parse_stay(
        check_in_raw,
        check_out_raw,
        guest_count_raw,
    )
    if errors or check_in is None or check_out is None or guest_count is None:
        if not errors:
            errors.append("Enter valid stay details.")
        for error in errors:
            flash(error, "danger")
        return render_template(
            "rooms.html",
            rooms=[],
            check_in_date=check_in_raw,
            check_out_date=check_out_raw,
            num_guests=guest_count_raw,
        ), 400

    try:
        rooms = _available_rooms(check_in, check_out, guest_count)
    except mysql.connector.Error:
        current_app.logger.exception("Could not search available rooms.")
        flash("Room search is temporarily unavailable.", "danger")
        return render_template(
            "rooms.html",
            rooms=[],
            check_in_date=check_in_raw,
            check_out_date=check_out_raw,
            num_guests=guest_count_raw,
        ), 503
    return render_template(
        "rooms.html",
        rooms=rooms,
        check_in_date=check_in_raw,
        check_out_date=check_out_raw,
        num_guests=guest_count_raw,
    )


@guest.get("/book/<int:room_id>")
@roles_required("Guest")
def booking_confirmation(room_id: int):
    check_in_raw = request.args.get("check_in_date", "")
    check_out_raw = request.args.get("check_out_date", "")
    guest_count_raw = request.args.get("num_guests", "")
    check_in, check_out, guest_count, errors = _parse_stay(
        check_in_raw,
        check_out_raw,
        guest_count_raw,
    )
    if errors or check_in is None or check_out is None or guest_count is None:
        if not errors:
            errors.append("Enter valid stay details.")
        for error in errors:
            flash(error, "danger")
        return redirect(url_for("guest.search_rooms"))
    try:
        available_rooms = _available_rooms(check_in, check_out, guest_count)
    except mysql.connector.Error:
        current_app.logger.exception("Could not confirm room availability.")
        flash("Availability could not be confirmed. Please search again.", "danger")
        return redirect(url_for("guest.search_rooms"))
    selected_room = next((room for room in available_rooms if room["room_id"] == room_id), None)
    if selected_room is None:
        flash("That room is no longer available for the selected dates.", "warning")
        return redirect(
            url_for(
                "guest.search_rooms",
                check_in_date=check_in_raw,
                check_out_date=check_out_raw,
                num_guests=guest_count_raw,
            )
        )
    return render_template(
        "booking.html",
        room=selected_room,
        check_in_date=check_in,
        check_out_date=check_out,
        num_guests=guest_count,
    )


@guest.post("/reservations")
@roles_required("Guest")
def create_reservation():
    check_in_raw = request.form.get("check_in_date", "")
    check_out_raw = request.form.get("check_out_date", "")
    guest_count_raw = request.form.get("num_guests", "")
    check_in, check_out, guest_count, errors = _parse_stay(
        check_in_raw,
        check_out_raw,
        guest_count_raw,
    )
    try:
        room_id = int(request.form.get("room_id", ""))
        if room_id < 1:
            raise ValueError
    except ValueError:
        room_id = None
        errors.append("Choose a valid room.")
    if errors or check_in is None or check_out is None or guest_count is None or room_id is None:
        if not errors:
            errors.append("Enter valid booking details.")
        for error in errors:
            flash(error, "danger")
        return redirect(
            url_for(
                "guest.search_rooms",
                check_in_date=check_in_raw,
                check_out_date=check_out_raw,
                num_guests=guest_count_raw,
            )
        )

    connection = None
    try:
        connection = get_db_connection()
        connection.start_transaction()
        with get_dict_cursor() as cursor:
            cursor.execute(
                "SELECT guest_id FROM guests WHERE user_id = %s",
                (session["user_id"],),
            )
            guest_record = cursor.fetchone()
            if guest_record is None:
                raise ReservationUnavailable("Guest profile was not found.")

            # Serializing on the physical room row prevents concurrent overlapping bookings.
            cursor.execute(
                """
                SELECT room_id, room_number, type_id, status
                FROM rooms
                WHERE room_id = %s
                FOR UPDATE
                """,
                (room_id,),
            )
            room_record = cursor.fetchone()
            if room_record is None or room_record["status"] == "Maintenance":
                raise ReservationUnavailable("That room is not available for booking.")

            cursor.execute(
                """
                SELECT type_name, base_tariff, max_occupancy
                FROM room_types
                WHERE type_id = %s
                FOR SHARE
                """,
                (room_record["type_id"],),
            )
            room_type = cursor.fetchone()
            if room_type is None or room_type["max_occupancy"] < guest_count:
                raise ReservationUnavailable("The selected room does not have enough guest capacity.")

            cursor.execute("SELECT CURRENT_DATE AS today")
            today = cursor.fetchone()["today"]
            if check_in < today:
                raise ReservationUnavailable("Check-in cannot be in the past.")

            cursor.execute(
                """
                SELECT reservation_id
                FROM reservations
                WHERE room_id = %s
                  AND booking_status IN ('Pending', 'Confirmed', 'Checked-In')
                  AND check_in_date < %s
                  AND check_out_date > %s
                LIMIT 1
                FOR UPDATE
                """,
                (room_id, check_out, check_in),
            )
            if cursor.fetchone() is not None:
                raise ReservationUnavailable("That room has an overlapping reservation.")

            number_of_nights = (check_out - check_in).days
            total_amount = (room_type["base_tariff"] * number_of_nights).quantize(Decimal("0.01"))
            if total_amount > Decimal("9999999999.99"):
                raise ReservationUnavailable("The calculated total exceeds the supported reservation amount.")
            cursor.execute(
                """
                INSERT INTO reservations
                  (guest_id, room_id, check_in_date, check_out_date, num_guests,
                   total_amount, booking_status)
                VALUES (%s, %s, %s, %s, %s, %s, 'Pending')
                """,
                (
                    guest_record["guest_id"],
                    room_id,
                    check_in,
                    check_out,
                    guest_count,
                    total_amount,
                ),
            )
            reservation_id = cursor.lastrowid
            cursor.execute(
                "UPDATE reservations SET booking_status = 'Confirmed' WHERE reservation_id = %s",
                (reservation_id,),
            )
            booking = {
                "reservation_id": reservation_id,
                "room_id": room_id,
                "room_number": room_record["room_number"],
                "type_name": room_type["type_name"],
                "check_in_date": check_in,
                "check_out_date": check_out,
                "num_guests": guest_count,
                "total_amount": total_amount,
            }
        connection.commit()
    except ReservationUnavailable as error:
        if connection is not None:
            connection.rollback()
        flash(str(error), "warning")
        return redirect(
            url_for(
                "guest.search_rooms",
                check_in_date=check_in_raw,
                check_out_date=check_out_raw,
                num_guests=guest_count_raw,
            )
        )
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        current_app.logger.exception("Could not create the reservation.")
        flash("Reservation could not be completed. Please try again.", "danger")
        return redirect(
            url_for(
                "guest.search_rooms",
                check_in_date=check_in_raw,
                check_out_date=check_out_raw,
                num_guests=guest_count_raw,
            )
        )
    flash("Reservation confirmed.", "success")
    return render_template("booking_confirmation.html", reservation=booking)


@guest.route("/profile", methods=("GET", "POST"))
@roles_required("Guest")
def profile():
    if request.method == "GET":
        try:
            profile_data = _profile()
        except mysql.connector.Error:
            current_app.logger.exception("Could not load the guest profile.")
            flash("Profile data is temporarily unavailable.", "danger")
            return redirect(url_for("guest.dashboard"))
        if profile_data is None:
            return "Guest profile not found.", 404
        return render_template("guest_profile.html", profile=profile_data)

    fields = ("full_name", "email", "phone", "city", "age", "nationality", "address")
    values = {field: request.form.get(field, "").strip() for field in fields}
    values["email"] = values["email"].lower()
    errors: list[str] = []
    for field, limit in (
        ("full_name", 120),
        ("phone", 20),
        ("city", 100),
        ("nationality", 80),
        ("address", 500),
    ):
        if not values[field] or len(values[field]) > limit:
            errors.append(f"Enter {field.replace('_', ' ')} (maximum {limit} characters).")
    if len(values["email"]) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["email"]):
        errors.append("Enter a valid email address.")
    try:
        age = int(values["age"])
        if not 0 <= age <= 120:
            raise ValueError
    except ValueError:
        age = -1
        errors.append("Enter an age between 0 and 120.")
    if errors:
        for error in errors:
            flash(error, "danger")
        return redirect(url_for("guest.profile"))

    connection = None
    try:
        connection = get_db_connection()
        connection.start_transaction()
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                UPDATE users
                SET full_name = %s, email = %s, phone = %s, city = %s
                WHERE user_id = %s
                """,
                (values["full_name"], values["email"], values["phone"], values["city"], session["user_id"]),
            )
            cursor.execute(
                """
                UPDATE guests
                SET age = %s, nationality = %s, address = %s
                WHERE user_id = %s
                """,
                (age, values["nationality"], values["address"], session["user_id"]),
            )
        connection.commit()
    except IntegrityError as error:
        if connection is not None:
            connection.rollback()
        if error.errno == errorcode.ER_DUP_ENTRY:
            flash("That email address is already registered.", "danger")
        else:
            current_app.logger.exception("Guest profile update violated a database constraint.")
            flash("The profile could not be updated.", "danger")
        return redirect(url_for("guest.profile"))
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        current_app.logger.exception("Could not update the guest profile.")
        flash("The profile could not be updated.", "danger")
        return redirect(url_for("guest.profile"))

    session["full_name"] = values["full_name"]
    flash("Profile updated.", "success")
    return redirect(url_for("guest.profile"))


@guest.get("/reservations")
@roles_required("Guest")
def reservations():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT rs.reservation_id, rm.room_number, rt.type_name,
                       rs.check_in_date, rs.check_out_date, rs.num_guests,
                       rs.total_amount, rs.booking_status
                FROM reservations AS rs
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
                INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
                WHERE g.user_id = %s
                ORDER BY rs.created_at DESC
                """,
                (session["user_id"],),
            )
            reservation_list = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load guest reservations.")
        flash("Reservation history is temporarily unavailable.", "danger")
        return render_template("guest_reservations.html", reservations=[]), 503
    return render_template("guest_reservations.html", reservations=reservation_list)


@guest.get("/payments")
@roles_required("Guest")
def payments():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT p.payment_id, p.amount_paid, p.payment_method, p.payment_status,
                       p.transaction_ref, p.payment_date, rs.reservation_id, rm.room_number
                FROM payments AS p
                INNER JOIN reservations AS rs ON rs.reservation_id = p.reservation_id
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
                WHERE g.user_id = %s
                ORDER BY p.payment_date DESC
                """,
                (session["user_id"],),
            )
            payment_list = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load guest payments.")
        flash("Payment history is temporarily unavailable.", "danger")
        return render_template("guest_payments.html", payments=[]), 503
    return render_template("guest_payments.html", payments=payment_list)


@guest.post("/reservations/<int:reservation_id>/cancel")
@roles_required("Guest")
def cancel_reservation(reservation_id: int):
    connection = None
    try:
        connection = get_db_connection()
        connection.start_transaction()
        with get_dict_cursor() as cursor:
            cursor.execute(
                "SELECT guest_id FROM guests WHERE user_id = %s",
                (session["user_id"],),
            )
            guest_record = cursor.fetchone()
            if guest_record is None:
                raise ReservationUnavailable("Guest profile was not found.")

            cursor.execute(
                """
                SELECT room_id
                FROM reservations
                WHERE reservation_id = %s
                """,
                (reservation_id,),
            )
            initial_reservation = cursor.fetchone()
            if initial_reservation is None:
                raise ReservationUnavailable("Reservation was not found.")
            cursor.execute(
                "SELECT room_id FROM rooms WHERE room_id = %s FOR UPDATE",
                (initial_reservation["room_id"],),
            )
            if cursor.fetchone() is None:
                raise ReservationUnavailable("The reservation room was not found.")
            cursor.execute(
                """
                SELECT guest_id, room_id, booking_status, check_in_date
                FROM reservations
                WHERE reservation_id = %s
                FOR UPDATE
                """,
                (reservation_id,),
            )
            reservation = cursor.fetchone()
            if (
                reservation is None
                or reservation["room_id"] != initial_reservation["room_id"]
                or reservation["guest_id"] != guest_record["guest_id"]
            ):
                raise ReservationUnavailable("Reservation was not found.")
            cursor.execute("SELECT CURRENT_DATE AS today")
            today = cursor.fetchone()["today"]
            if (
                reservation["booking_status"] not in ("Pending", "Confirmed")
                or reservation["check_in_date"] < today
            ):
                raise ReservationUnavailable("This reservation can no longer be cancelled.")
            cursor.execute(
                "UPDATE reservations SET booking_status = 'Cancelled' WHERE reservation_id = %s",
                (reservation_id,),
            )
        connection.commit()
    except ReservationUnavailable as error:
        if connection is not None:
            connection.rollback()
        flash(str(error), "warning")
        return redirect(url_for("guest.reservations"))
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        current_app.logger.exception("Could not cancel the reservation.")
        flash("Cancellation could not be completed.", "danger")
        return redirect(url_for("guest.reservations"))
    flash("Reservation cancelled. Payment refunds are not processed automatically.", "success")
    return redirect(url_for("guest.reservations"))
