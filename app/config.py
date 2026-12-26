"""Application configuration read from environment variables."""

import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./tickets.db")
MAX_UPLOAD_MB: float = float(os.getenv("MAX_UPLOAD_MB", "5"))
MAX_UPLOAD_BYTES: int = int(MAX_UPLOAD_MB * 1024 * 1024)
