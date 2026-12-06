FROM python:3.13-slim

# Build tools are provisioned before running the reviewed Click checkout offline.
RUN apt-get update && apt-get install -y --no-install-recommends less \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir 'flit_core>=3.11,<4' 'build>=1,<2' 'pytest>=8,<10'
