import os
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

import mysql.connector

os.environ.update(
    {
        "FLASK_SECRET_KEY": "test-only-secret-key",
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "3306",
        "DB_NAME": "hotel_reservation_db",
        "DB_USER": "test_user",
        "DB_PASSWORD": "test_password",
    }
)

from app import create_app


class BookingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        with self.client.session_transaction() as user_session:
            user_session.update(user_id=10, full_name="Guest Test", role="Guest")
        self.check_in = date.today() + timedelta(days=2)
        self.check_out = self.check_in + timedelta(days=2)

    def test_availability_search_calls_mysql_procedure(self) -> None:
        connection, cursor = Mock(), Mock()
        cursor.fetchall.return_value = [
            {
                "room_id": 101,
                "room_number": "101",
                "type_name": "Standard",
                "base_tariff": Decimal("120.00"),
                "max_occupancy": 2,
                "number_of_nights": 2,
                "estimated_total_price": Decimal("240.00"),
            }
        ]
        cursor.nextset.return_value = None
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.get(
                "/guest/rooms/search",
                query_string={
                    "check_in_date": self.check_in.isoformat(),
                    "check_out_date": self.check_out.isoformat(),
                    "num_guests": "2",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Estimated stay total", response.data)
        self.assertIn(b"240.00", response.data)
        query, parameters = cursor.execute.call_args.args
        self.assertIn("CALL sp_search_available_rooms", query)
        self.assertEqual(parameters, (self.check_in, self.check_out, 2))

    def test_availability_search_falls_back_when_mysql_procedure_is_missing(self) -> None:
        connection, cursor = Mock(), Mock()
        cursor.execute.side_effect = [
            mysql.connector.Error(errno=1305, msg="procedure does not exist", sqlstate="42000"),
            None,
        ]
        cursor.fetchall.return_value = [
            {
                "room_id": 101,
                "room_number": "101",
                "type_name": "Standard",
                "base_tariff": Decimal("120.00"),
                "max_occupancy": 2,
                "number_of_nights": 2,
                "estimated_total_price": Decimal("240.00"),
            }
        ]
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.get(
                "/guest/rooms/search",
                query_string={
                    "check_in_date": self.check_in.isoformat(),
                    "check_out_date": self.check_out.isoformat(),
                    "num_guests": "2",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"240.00", response.data)
        self.assertEqual(cursor.execute.call_count, 2)
        fallback_query, parameters = cursor.execute.call_args.args
        self.assertIn("FROM rooms AS rm", fallback_query)
        self.assertEqual(
            parameters,
            (
                self.check_out,
                self.check_in,
                self.check_out,
                self.check_in,
                2,
                self.check_out,
                self.check_in,
            ),
        )

    def test_booking_review_rechecks_selected_room(self) -> None:
        connection, cursor = Mock(), Mock()
        cursor.fetchall.return_value = [
            {
                "room_id": 101,
                "room_number": "101",
                "type_name": "Standard",
                "base_tariff": Decimal("120.00"),
                "max_occupancy": 2,
                "number_of_nights": 2,
                "estimated_total_price": Decimal("240.00"),
            }
        ]
        cursor.nextset.return_value = None
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.get(
                "/guest/book/101",
                query_string={
                    "check_in_date": self.check_in.isoformat(),
                    "check_out_date": self.check_out.isoformat(),
                    "num_guests": "2",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Review your reservation", response.data)
        self.assertIn(b"Confirm reservation", response.data)

    def test_invalid_date_range_is_rejected_before_query(self) -> None:
        connection = Mock()
        with patch("mysql.connector.connect", return_value=connection) as connect:
            response = self.client.get(
                "/guest/rooms/search",
                query_string={
                    "check_in_date": self.check_out.isoformat(),
                    "check_out_date": self.check_in.isoformat(),
                    "num_guests": "2",
                },
            )

        self.assertEqual(response.status_code, 400)
        connect.assert_not_called()
        self.assertIn(b"Check-out must be later than check-in.", response.data)

    def test_successful_booking_locks_room_and_commits_confirmed_reservation(self) -> None:
        connection, cursor = Mock(), Mock()
        cursor.lastrowid = 77
        cursor.fetchone.side_effect = [
            {"guest_id": 4},
            {"room_id": 101, "room_number": "101", "type_id": 1, "status": "Available"},
            {"type_name": "Standard", "base_tariff": Decimal("120.00"), "max_occupancy": 2},
            {"today": date.today()},
            None,
        ]
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post(
                "/guest/reservations",
                data={
                    "room_id": "101",
                    "check_in_date": self.check_in.isoformat(),
                    "check_out_date": self.check_out.isoformat(),
                    "num_guests": "2",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Reservation confirmed", response.data)
        self.assertIn(b"240.00", response.data)
        connection.start_transaction.assert_called_once()
        connection.commit.assert_called_once()
        executed_queries = [call.args[0] for call in cursor.execute.call_args_list]
        room_lock_index = next(
            index
            for index, query in enumerate(executed_queries)
            if "FROM rooms" in query and "FOR UPDATE" in query
        )
        overlap_check_index = next(
            index
            for index, query in enumerate(executed_queries)
            if "FROM reservations" in query and "check_in_date < %s" in query
        )
        self.assertLess(room_lock_index, overlap_check_index)
        insert_parameters = cursor.execute.call_args_list[5].args[1]
        self.assertEqual(insert_parameters, (4, 101, self.check_in, self.check_out, 2, Decimal("240.00")))
        self.assertIn("SET booking_status = 'Confirmed'", cursor.execute.call_args_list[6].args[0])

    def test_overlapping_booking_rolls_back_without_insert(self) -> None:
        connection, cursor = Mock(), Mock()
        cursor.fetchone.side_effect = [
            {"guest_id": 4},
            {"room_id": 101, "room_number": "101", "type_id": 1, "status": "Available"},
            {"type_name": "Standard", "base_tariff": Decimal("120.00"), "max_occupancy": 2},
            {"today": date.today()},
            {"reservation_id": 12},
        ]
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post(
                "/guest/reservations",
                data={
                    "room_id": "101",
                    "check_in_date": self.check_in.isoformat(),
                    "check_out_date": self.check_out.isoformat(),
                    "num_guests": "2",
                },
            )

        self.assertEqual(response.status_code, 302)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        self.assertFalse(any("INSERT INTO reservations" in call.args[0] for call in cursor.execute.call_args_list))

    def test_database_error_after_insert_rolls_back_the_whole_booking(self) -> None:
        connection, cursor = Mock(), Mock()
        cursor.lastrowid = 77
        cursor.fetchone.side_effect = [
            {"guest_id": 4},
            {"room_id": 101, "room_number": "101", "type_id": 1, "status": "Available"},
            {"type_name": "Standard", "base_tariff": Decimal("120.00"), "max_occupancy": 2},
            {"today": date.today()},
            None,
        ]
        cursor.execute.side_effect = [None, None, None, None, None, None, mysql.connector.Error("trigger failure")]
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post(
                "/guest/reservations",
                data={
                    "room_id": "101",
                    "check_in_date": self.check_in.isoformat(),
                    "check_out_date": self.check_out.isoformat(),
                    "num_guests": "2",
                },
            )

        self.assertEqual(response.status_code, 302)
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        self.assertEqual(cursor.execute.call_count, 7)

    def test_cancellation_updates_reservation_in_a_transaction(self) -> None:
        connection, cursor = Mock(), Mock()
        cursor.fetchone.side_effect = [
            {"guest_id": 4},
            {"room_id": 101},
            {"room_id": 101},
            {
                "guest_id": 4,
                "room_id": 101,
                "booking_status": "Confirmed",
                "check_in_date": self.check_in,
            },
            {"today": date.today()},
        ]
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post("/guest/reservations/77/cancel")

        self.assertEqual(response.status_code, 302)
        connection.start_transaction.assert_called_once()
        connection.commit.assert_called_once()
        self.assertIn("SET booking_status = 'Cancelled'", cursor.execute.call_args_list[-1].args[0])

    def test_receptionist_payment_is_transactional_and_cannot_overpay(self) -> None:
        with self.client.session_transaction() as user_session:
            user_session["role"] = "Receptionist"
            user_session["user_id"] = 2

        connection, cursor = Mock(), Mock()
        cursor.fetchone.side_effect = [
            {"total_amount": Decimal("240.00"), "booking_status": "Confirmed"},
            {"paid_total": Decimal("50.00")},
        ]
        connection.cursor.return_value = cursor
        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post(
                "/receptionist/reservations/77/payments",
                data={"amount_paid": "100.00", "payment_method": "Card"},
            )

        self.assertEqual(response.status_code, 302)
        connection.start_transaction.assert_called_once()
        connection.commit.assert_called_once()
        payment_query, payment_values = cursor.execute.call_args.args
        self.assertIn("INSERT INTO payments", payment_query)
        self.assertEqual(payment_values[:4], (77, 2, Decimal("100.00"), "Card"))
        self.assertTrue(payment_values[4].startswith("LOCAL-"))

        overpay_connection, overpay_cursor = Mock(), Mock()
        overpay_cursor.fetchone.side_effect = [
            {"total_amount": Decimal("240.00"), "booking_status": "Confirmed"},
            {"paid_total": Decimal("200.00")},
        ]
        overpay_connection.cursor.return_value = overpay_cursor
        with patch("mysql.connector.connect", return_value=overpay_connection):
            overpay_response = self.client.post(
                "/receptionist/reservations/77/payments",
                data={"amount_paid": "50.00", "payment_method": "Cash"},
            )

        self.assertEqual(overpay_response.status_code, 302)
        overpay_connection.rollback.assert_called_once()
        overpay_connection.commit.assert_not_called()
        self.assertFalse(any("INSERT INTO payments" in call.args[0] for call in overpay_cursor.execute.call_args_list))

    def test_receptionist_reservation_page_renders_payment_history(self) -> None:
        with self.client.session_transaction() as user_session:
            user_session["role"] = "Receptionist"
        connection, cursor = Mock(), Mock()
        cursor.fetchone.return_value = {
            "reservation_id": 77,
            "guest_name": "Guest Test",
            "email": "guest@example.test",
            "phone": "555",
            "room_number": "101",
            "type_name": "Standard",
            "check_in_date": self.check_in,
            "check_out_date": self.check_out,
            "num_guests": 2,
            "total_amount": Decimal("240.00"),
            "booking_status": "Confirmed",
            "created_at": self.check_in,
        }
        cursor.fetchall.return_value = []
        connection.cursor.return_value = cursor
        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.get("/receptionist/reservations/77")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Record a payment", response.data)

if __name__ == "__main__":
    unittest.main()
