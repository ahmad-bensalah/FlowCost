FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra dashboard --no-install-project
COPY src ./src
COPY dashboard ./dashboard
COPY .streamlit ./.streamlit
COPY assets/flowcost-logo.svg assets/flowcost-wordmark.svg ./assets/
COPY dbt ./dbt
COPY config.toml config.ci.toml ./
RUN uv sync --frozen --no-dev --extra dashboard
USER 1000
EXPOSE 8000 8501
CMD ["flowcost", "serve"]
