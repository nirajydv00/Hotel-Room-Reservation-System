from contextlib import contextmanager
from typing import Iterator

import mysql.connector
from flask import Flask, current_app, g
from mysql.connector.connection import MySQLConnection
from mysql.connector.cursor import MySQLCursorDict


def get_db_connection() -> MySQLConnection:
    if "mysql_connection" not in g:
        connection_config = current_app.config["MYSQL_CONNECTION"]
        g.mysql_connection = mysql.connector.connect(**connection_config)
    return g.mysql_connection


@contextmanager
def get_dict_cursor() -> Iterator[MySQLCursorDict]:
    cursor = get_db_connection().cursor(dictionary=True)
    try:
        yield cursor
    finally:
        cursor.close()


def close_db_connection(_exception: BaseException | None = None) -> None:
    connection = g.pop("mysql_connection", None)
    if connection is not None:
        connection.close()


def rollback_db_connection() -> None:
    connection = g.get("mysql_connection")
    if connection is not None:
        connection.rollback()


def init_db_app(app: Flask) -> None:
    app.teardown_appcontext(close_db_connection)
