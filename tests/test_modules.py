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


class RoleModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def sign_in_as(self, role: str) -> None:
        with self.client.session_transaction() as user_session:
            user_session["user_id"] = 1
            user_session["full_name"] = "Test User"
            user_session["role"] = role

    def test_admin_dashboard_uses_database_aggregates(self) -> None:
        self.sign_in_as("Admin")
        connection = Mock()
        cursor = Mock()
        cursor.fetchone.side_effect = [
            {
                "room_count": 10,
                "occupied_count": 4,
                "operational_count": 9,
                "occupancy_percentage": 44.44,
            },
            {"total_revenue": 1250.00},
        ]
        cursor.fetchall.side_effect = [
            [{"type_name": "Standard", "category_revenue": 500.00}],
            [{"booking_status": "Confirmed", "reservation_count": 2}],
        ]
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.get("/admin/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"44.44%", response.data)
        self.assertIn(b"1250.0", response.data)

    def test_admin_room_creation_uses_parameterized_mysql_statement(self) -> None:
        self.sign_in_as("Admin")
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post(
                "/admin/rooms",
                data={
                    "room_number": "401",
                    "type_id": "1",
                    "floor_number": "4",
                    "status": "Available",
                },
            )

        self.assertEqual(response.status_code, 302)
        query, parameters = cursor.execute.call_args.args
        self.assertIn("VALUES (%s, %s, %s, %s)", query)
        self.assertEqual(parameters, ("401", 1, 4, "Available"))
        connection.commit.assert_called_once()

    def test_receptionist_checkin_updates_status_through_database(self) -> None:
        self.sign_in_as("Receptionist")
        connection = Mock()
        cursor = Mock()
        cursor.rowcount = 1
        cursor.fetchone.side_effect = [{"room_id": 5}, {"room_id": 5}]
        connection.cursor.return_value = cursor

        with patch("mysql.connector.connect", return_value=connection):
            response = self.client.post("/receptionist/reservations/3/check-in")

        self.assertEqual(response.status_code, 302)
        query, parameters = cursor.execute.call_args.args
        self.assertIn("SET booking_status = 'Checked-In'", query)
        self.assertIn("check_in_date <= CURRENT_DATE", query)
        self.assertEqual(parameters, (3, 5))
        executed_queries = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn("FOR UPDATE", executed_queries[1])
        self.assertIn("UPDATE reservations", executed_queries[2])
        connection.start_transaction.assert_called_once()
        connection.commit.assert_called_once()

    def test_guest_cannot_open_admin_room_management(self) -> None:
        self.sign_in_as("Guest")
        with patch("mysql.connector.connect") as connect:
            response = self.client.get("/admin/rooms")

        self.assertEqual(response.status_code, 403)
        connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
