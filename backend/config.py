import os

SECRET_KEY = os.environ.get("SECRET_KEY", "shopcontrol-secret-key-change-in-production")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "shopcontrol")
