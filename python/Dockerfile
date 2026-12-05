FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .
ENV SHARPEDGE_CACHE=/cache
CMD ["sharpedge", "moneypuck", "--every-hours", "24"]
