from decimal import Decimal, InvalidOperation
from uuid import uuid4

import mysql.connector
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from auth import roles_required
from db import get_db_connection, get_dict_cursor, rollback_db_connection

receptionist = Blueprint("receptionist", __name__, url_prefix="/receptionist")
PAYMENT_METHODS = ("Cash", "Card", "UPI", "Bank Transfer", "Online")


class PaymentNotAllowed(Exception):
    pass


@receptionist.get("/dashboard")
@roles_required("Receptionist")
def dashboard():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT rs.reservation_id, u.full_name AS guest_name, rm.room_number,
                       rs.check_in_date, rs.check_out_date, rs.booking_status
                FROM reservations AS rs
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                INNER JOIN users AS u ON u.user_id = g.user_id
                INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
                WHERE rs.check_in_date = CURRENT_DATE
                  AND rs.booking_status = 'Confirmed'
                ORDER BY rm.room_number
                """
            )
            arrivals = cursor.fetchall()
            cursor.execute(
                """
                SELECT rs.reservation_id, u.full_name AS guest_name, rm.room_number,
                       rs.check_in_date, rs.check_out_date, rs.booking_status
                FROM reservations AS rs
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                INNER JOIN users AS u ON u.user_id = g.user_id
                INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
                WHERE rs.check_out_date = CURRENT_DATE
                  AND rs.booking_status = 'Checked-In'
                ORDER BY rm.room_number
                """
            )
            departures = cursor.fetchall()
            cursor.execute(
                """
                SELECT COUNT(*) AS available_rooms
                FROM rooms
                WHERE status = 'Available'
                """
            )
            room_summary = cursor.fetchone()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load the receptionist dashboard.")
        flash("Dashboard data is temporarily unavailable.", "danger")
        return render_template("receptionist_dashboard.html", arrivals=[], departures=[]), 503

    return render_template(
        "receptionist_dashboard.html",
        arrivals=arrivals,
        departures=departures,
        room_summary=room_summary,
    )


@receptionist.get("/guests")
@roles_required("Receptionist")
def search_guests():
    search_term = request.args.get("q", "").strip()
    guest_list = []
    if search_term:
        if len(search_term) > 100:
            flash("Search text must be no longer than 100 characters.", "danger")
            return render_template("receptionist_guests.html", guests=guest_list, search_term=""), 400
        try:
            pattern = f"%{search_term}%"
            with get_dict_cursor() as cursor:
                cursor.execute(
                    """
                    SELECT g.guest_id, u.full_name, u.email, u.phone, g.id_proof_type,
                           g.id_proof_number, g.nationality, g.loyalty_tier
                    FROM guests AS g
                    INNER JOIN users AS u ON u.user_id = g.user_id
                    WHERE u.full_name LIKE %s
                       OR u.email LIKE %s
                       OR u.phone LIKE %s
                       OR g.id_proof_number LIKE %s
                    ORDER BY u.full_name
                    LIMIT 100
                    """,
                    (pattern, pattern, pattern, pattern),
                )
                guest_list = cursor.fetchall()
        except mysql.connector.Error:
            current_app.logger.exception("Could not search guest information.")
            flash("Guest search is temporarily unavailable.", "danger")
            return render_template(
                "receptionist_guests.html",
                guests=[],
                search_term=search_term,
            ), 503
    return render_template("receptionist_guests.html", guests=guest_list, search_term=search_term)


@receptionist.get("/rooms")
@roles_required("Receptionist")
def available_rooms():
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT rm.room_id, rm.room_number, rt.type_name, rt.max_occupancy,
                       rm.floor_number, rm.status
                FROM rooms AS rm
                INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
                WHERE rm.status = 'Available'
                ORDER BY rm.floor_number, rm.room_number
                """
            )
            rooms = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load current room availability.")
        flash("Room availability is temporarily unavailable.", "danger")
        return render_template("receptionist_rooms.html", rooms=[]), 503
    return render_template("receptionist_rooms.html", rooms=rooms)


@receptionist.get("/reservations/<int:reservation_id>")
@roles_required("Receptionist")
def reservation_details(reservation_id: int):
    try:
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT rs.reservation_id, u.full_name AS guest_name, u.email, u.phone,
                       rm.room_number, rt.type_name, rs.check_in_date, rs.check_out_date,
                       rs.num_guests, rs.total_amount, rs.booking_status, rs.created_at
                FROM reservations AS rs
                INNER JOIN guests AS g ON g.guest_id = rs.guest_id
                INNER JOIN users AS u ON u.user_id = g.user_id
                INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
                INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
                WHERE rs.reservation_id = %s
                """,
                (reservation_id,),
            )
            reservation = cursor.fetchone()
            if reservation is not None:
                cursor.execute(
                    """
                    SELECT payment_id, amount_paid, payment_method, payment_status,
                           transaction_ref, payment_date
                    FROM payments
                    WHERE reservation_id = %s
                    ORDER BY payment_date DESC
                    """,
                    (reservation_id,),
                )
                payments = cursor.fetchall()
    except mysql.connector.Error:
        current_app.logger.exception("Could not load reservation details.")
        flash("Reservation details are temporarily unavailable.", "danger")
        return redirect(url_for("receptionist.dashboard"))
    if reservation is None:
        return "Reservation not found.", 404
    return render_template(
        "receptionist_reservation.html",
        reservation=reservation,
        payments=payments,
        payment_methods=PAYMENT_METHODS,
    )


@receptionist.post("/reservations/<int:reservation_id>/check-in")
@roles_required("Receptionist")
def check_in(reservation_id: int):
    connection = None
    try:
        connection = get_db_connection()
        connection.start_transaction()
        with get_dict_cursor() as cursor:
            cursor.execute(
                "SELECT room_id FROM reservations WHERE reservation_id = %s",
                (reservation_id,),
            )
            reservation = cursor.fetchone()
            changed = 0
            if reservation is not None:
                cursor.execute(
                    "SELECT room_id FROM rooms WHERE room_id = %s FOR UPDATE",
                    (reservation["room_id"],),
                )
                if cursor.fetchone() is not None:
                    cursor.execute(
                        """
                        UPDATE reservations
                        SET booking_status = 'Checked-In'
                        WHERE reservation_id = %s
                          AND room_id = %s
                          AND booking_status = 'Confirmed'
                          AND check_in_date <= CURRENT_DATE
                          AND check_out_date > CURRENT_DATE
                        """,
                        (reservation_id, reservation["room_id"]),
                    )
                    changed = cursor.rowcount
        connection.commit()
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        current_app.logger.exception("Could not check in the reservation.")
        flash("Check-in could not be completed.", "danger")
        return redirect(url_for("receptionist.dashboard"))
    if changed:
        flash("Guest checked in. The room is now marked occupied.", "success")
    else:
        flash("This reservation is not eligible for check-in today.", "warning")
    return redirect(url_for("receptionist.dashboard"))


@receptionist.post("/reservations/<int:reservation_id>/check-out")
@roles_required("Receptionist")
def check_out(reservation_id: int):
    connection = None
    try:
        connection = get_db_connection()
        connection.start_transaction()
        with get_dict_cursor() as cursor:
            cursor.execute(
                "SELECT room_id FROM reservations WHERE reservation_id = %s",
                (reservation_id,),
            )
            reservation = cursor.fetchone()
            changed = 0
            if reservation is not None:
                cursor.execute(
                    "SELECT room_id FROM rooms WHERE room_id = %s FOR UPDATE",
                    (reservation["room_id"],),
                )
                if cursor.fetchone() is not None:
                    cursor.execute(
                        """
                        UPDATE reservations
                        SET booking_status = 'Checked-Out'
                        WHERE reservation_id = %s
                          AND room_id = %s
                          AND booking_status = 'Checked-In'
                          AND check_out_date <= CURRENT_DATE
                        """,
                        (reservation_id, reservation["room_id"]),
                    )
                    changed = cursor.rowcount
        connection.commit()
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        current_app.logger.exception("Could not check out the reservation.")
        flash("Check-out could not be completed.", "danger")
        return redirect(url_for("receptionist.dashboard"))
    if changed:
        flash("Guest checked out. The room is now marked available.", "success")
    else:
        flash("This reservation is not eligible for check-out today.", "warning")
    return redirect(url_for("receptionist.dashboard"))


@receptionist.post("/reservations/<int:reservation_id>/payments")
@roles_required("Receptionist")
def record_payment(reservation_id: int):
    raw_amount = request.form.get("amount_paid", "").strip()
    payment_method = request.form.get("payment_method", "").strip()
    try:
        amount = Decimal(raw_amount)
    except InvalidOperation:
        flash("Enter a valid payment amount.", "danger")
        return redirect(url_for("receptionist.reservation_details", reservation_id=reservation_id))
    try:
        rounded_amount = amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        rounded_amount = None
    if (
        not amount.is_finite()
        or amount <= 0
        or amount > Decimal("9999999999.99")
        or rounded_amount != amount
    ):
        flash("Payment must be positive and have no more than two decimal places.", "danger")
        return redirect(url_for("receptionist.reservation_details", reservation_id=reservation_id))
    if payment_method not in PAYMENT_METHODS:
        flash("Choose a valid payment method.", "danger")
        return redirect(url_for("receptionist.reservation_details", reservation_id=reservation_id))

    connection = None
    try:
        connection = get_db_connection()
        connection.start_transaction()
        with get_dict_cursor() as cursor:
            cursor.execute(
                """
                SELECT total_amount, booking_status
                FROM reservations
                WHERE reservation_id = %s
                FOR UPDATE
                """,
                (reservation_id,),
            )
            reservation = cursor.fetchone()
            if reservation is None or reservation["booking_status"] == "Cancelled":
                raise PaymentNotAllowed("Payment cannot be recorded for this reservation.")
            cursor.execute(
                """
                SELECT COALESCE(SUM(amount_paid), 0) AS paid_total
                FROM payments
                WHERE reservation_id = %s
                  AND payment_status = 'Completed'
                """,
                (reservation_id,),
            )
            paid_total = cursor.fetchone()["paid_total"]
            if amount > reservation["total_amount"] - paid_total:
                raise PaymentNotAllowed("Payment exceeds the remaining reservation balance.")
            transaction_ref = f"LOCAL-{uuid4().hex.upper()}"
            cursor.execute(
                """
                INSERT INTO payments
                  (reservation_id, processed_by, amount_paid, payment_method,
                   payment_status, transaction_ref)
                VALUES (%s, %s, %s, %s, 'Completed', %s)
                """,
                (
                    reservation_id,
                    session["user_id"],
                    amount,
                    payment_method,
                    transaction_ref,
                ),
            )
        connection.commit()
    except PaymentNotAllowed as error:
        if connection is not None:
            connection.rollback()
        flash(str(error), "warning")
        return redirect(url_for("receptionist.reservation_details", reservation_id=reservation_id))
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        current_app.logger.exception("Could not record a reservation payment.")
        flash("Payment could not be recorded.", "danger")
        return redirect(url_for("receptionist.reservation_details", reservation_id=reservation_id))
    flash("Payment recorded as completed in the reservation system.", "success")
    return redirect(url_for("receptionist.reservation_details", reservation_id=reservation_id))
