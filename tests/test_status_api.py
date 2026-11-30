import os
import unittest
from unittest.mock import MagicMock, patch

from api.status import check_database_connection


class ConnectionStatusTests(unittest.TestCase):
    @patch("api.status.psycopg.connect")
    @patch.dict(os.environ, {"DATABASE_URL": "postgresql://example.invalid/kfa"})
    def test_connection_check_returns_when_database_is_reachable(self, connect):
        connection = MagicMock()
        connect.return_value.__enter__.return_value = connection

        check_database_connection()

        connect.assert_called_once_with(
            "postgresql://example.invalid/kfa",
            connect_timeout=4,
        )
        connection.execute.assert_called_once_with("SELECT 1")

    @patch("api.status.psycopg.connect", side_effect=RuntimeError("database unavailable"))
    @patch.dict(os.environ, {"DATABASE_URL": "postgresql://example.invalid/kfa"})
    def test_connection_check_raises_when_database_is_unavailable(self, connect):
        with self.assertRaisesRegex(RuntimeError, "database unavailable"):
            check_database_connection()

    @patch.dict(os.environ, {}, clear=True)
    def test_connection_check_requires_database_configuration(self):
        with self.assertRaisesRegex(RuntimeError, "DATABASE_URL is not configured"):
            check_database_connection()


if __name__ == "__main__":
    unittest.main()
