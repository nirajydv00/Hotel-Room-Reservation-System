import os

from dotenv import load_dotenv

load_dotenv()


def _required_environment_value(name: str, *, allow_empty: bool = False) -> str:
    value = os.getenv(name)
    if value is None or (not allow_empty and not value.strip()):
        raise RuntimeError(f"Required environment variable {name} is not set.")
    return value


def load_app_config() -> dict[str, object]:
    secret_key = _required_environment_value("FLASK_SECRET_KEY")
    db_host = _required_environment_value("DB_HOST")
    db_name = _required_environment_value("DB_NAME")
    db_user = _required_environment_value("DB_USER")
    db_password = _required_environment_value("DB_PASSWORD", allow_empty=True)
    raw_db_port = _required_environment_value("DB_PORT")

    try:
        db_port = int(raw_db_port)
    except ValueError as error:
        raise RuntimeError("DB_PORT must be an integer between 1 and 65535.") from error

    if not 1 <= db_port <= 65535:
        raise RuntimeError("DB_PORT must be an integer between 1 and 65535.")

    return {
        "SECRET_KEY": secret_key,
        "MYSQL_CONNECTION": {
            "host": db_host,
            "port": db_port,
            "database": db_name,
            "user": db_user,
            "password": db_password,
        },
    }
