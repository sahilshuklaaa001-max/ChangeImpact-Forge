FROM python:3.13-slim

# Build this reviewed image ahead of time. Runtime containers have no network.
RUN python -m pip install --no-cache-dir "pytest>=8,<10"
