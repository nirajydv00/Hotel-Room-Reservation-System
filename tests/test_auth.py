import os
import unittest
from unittest.mock import Mock, patch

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
from werkzeug.security import check_password_hash, generate_password_hash


class AuthenticationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def registration_form(self, *, age: str = "25") -> dict[str, str]:
        return {
            "full_name": "Jamie Example",
            "email": "jamie@example.test",
            "phone": "+1-555-0199",
            "city": "Example City",
            "id_proof_type": "Passport",
            "id_proof_number": "TEST-ID-0099",
            "age": age,
            "nationality": "Example",
            "address": "99 Test Street",
            "password": "ValidPass123",
            "confirm_password": "ValidPass123",
        }

    def test_registration_creates_user_and_guest_in_one_transaction(self) -> None:
        connection = Mock()
        cursor = Mock()
        cursor.lastrowid = 42
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post("/register", data=self.registration_form())

        self.assertEqual(response.status_code, 302)
        connection.start_transaction.assert_called_once()
        connection.commit.assert_called_once()
        self.assertEqual(cursor.execute.call_count, 2)

        user_parameters = cursor.execute.call_args_list[0].args[1]
        self.assertEqual(user_parameters[1], "jamie@example.test")
        self.assertTrue(check_password_hash(user_parameters[2], "ValidPass123"))
        self.assertNotEqual(user_parameters[2], "ValidPass123")
        guest_parameters = cursor.execute.call_args_list[1].args[1]
        self.assertEqual(guest_parameters[0], 42)
        cursor.close.assert_called_once()
        connection.close.assert_called_once()

    def test_registration_rejects_invalid_age_before_database_access(self) -> None:
        with patch("mysql.connector.connect") as connect:
            response = self.client.post("/register", data=self.registration_form(age="121"))

        self.assertEqual(response.status_code, 400)
        connect.assert_not_called()
        self.assertIn(b"Enter an age between 0 and 120.", response.data)

    def test_login_redirects_by_role_and_forbidden_role_is_blocked(self) -> None:
        connection = Mock()
        cursor = Mock()
        cursor.fetchone.side_effect = [
            {
                "user_id": 7,
                "full_name": "Guest Example",
                "email": "guest@example.test",
                "password_hash": generate_password_hash("ValidPass123"),
                "role": "Guest",
            },
            {"reservation_count": 0, "booked_total": 0},
            {"payment_count": 0, "completed_payments": 0},
        ]
        cursor.fetchall.return_value = []
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post(
                "/login",
                data={"email": "guest@example.test", "password": "ValidPass123"},
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Guest Dashboard", response.data)
        with self.client.session_transaction() as user_session:
            self.assertEqual(user_session["user_id"], 7)
            self.assertEqual(user_session["role"], "Guest")

        forbidden = self.client.get("/admin/dashboard")
        self.assertEqual(forbidden.status_code, 403)

    def test_invalid_password_does_not_create_a_session(self) -> None:
        connection = Mock()
        cursor = Mock()
        cursor.fetchone.return_value = {
            "user_id": 7,
            "full_name": "Guest Example",
            "email": "guest@example.test",
            "password_hash": generate_password_hash("ValidPass123"),
            "role": "Guest",
        }
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post(
                "/login",
                data={"email": "guest@example.test", "password": "WrongPass123"},
            )

        self.assertEqual(response.status_code, 401)
        with self.client.session_transaction() as user_session:
            self.assertNotIn("user_id", user_session)


if __name__ == "__main__":
    unittest.main()
