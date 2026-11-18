"""
Test configuration.

The environment variables are set BEFORE any `src` module is imported, because
src/api/config.py builds the Settings object at import time and fails if the
required values are missing. They are assigned (not setdefault) so that real keys
from your shell or .env can never leak into a test run.
"""
import os

os.environ["GROQ_API_KEY"] = "test-groq-key"
os.environ["AMADEUS_API_KEY"] = "test-amadeus-key"
os.environ["AMADEUS_API_SECRET"] = "test-amadeus-secret"
os.environ["OPENWEATHER_API_KEY"] = "test-weather-key"
os.environ["ALLOWED_ORIGINS"] = '["http://localhost:8000"]'
