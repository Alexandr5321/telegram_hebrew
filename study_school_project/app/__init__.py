import os
from flask import Flask
from dotenv import load_dotenv

from app.db import close_db
from app.routes import bp

load_dotenv()


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)

    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY")
    if test_config:
        app.config.update(test_config)
    if not app.config["SECRET_KEY"]:
        raise RuntimeError("SECRET_KEY не задан")

    app.register_blueprint(bp)
    app.teardown_appcontext(close_db)
    return app
