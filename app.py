from datetime import date

import mysql.connector
from flask import Flask, render_template

from admin import admin
from auth import auth
from config import load_app_config
from db import get_dict_cursor, init_db_app
from guest import guest
from receptionist import receptionist


def create_app() -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(load_app_config())
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    init_db_app(app)
    app.register_blueprint(auth)
    app.register_blueprint(admin)
    app.register_blueprint(receptionist)
    app.register_blueprint(guest)

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.context_processor
    def inject_today() -> dict[str, str]:
        return {"today": date.today().isoformat()}

    @app.get("/health")
    def health() -> tuple[dict[str, str], int]:
        return {"status": "ok"}, 200

    @app.get("/health/database")
    def database_health() -> tuple[dict[str, str], int]:
        try:
            with get_dict_cursor() as cursor:
                cursor.execute("SELECT DATABASE() AS database_name")
                row = cursor.fetchone()
        except mysql.connector.Error:
            app.logger.exception("MySQL database health check failed.")
            return {"status": "error", "message": "Database connection failed."}, 503

        if row is None or row["database_name"] != app.config["MYSQL_CONNECTION"]["database"]:
            app.logger.error("MySQL connection did not select the configured database.")
            return {"status": "error", "message": "Configured database was not selected."}, 503

        return {"status": "ok", "database": row["database_name"]}, 200

    return app


app = create_app()


if __name__ == "__main__":
    app.run(port=5001)
