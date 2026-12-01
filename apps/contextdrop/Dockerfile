# ContextDrop engine for the combined BerrelEye stack.
# Build context: apps/contextdrop
FROM rust:1.85-bookworm AS build
WORKDIR /src

COPY Cargo.toml Cargo.lock rust-toolchain.toml ./
COPY crates ./crates
COPY fixtures ./fixtures

RUN cargo build --release -p contextdrop-server -p contextdrop-mcp

FROM debian:bookworm-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /src/target/release/contextdrop-server /usr/local/bin/contextdrop-server
COPY --from=build /src/target/release/contextdrop-mcp /usr/local/bin/contextdrop-mcp

WORKDIR /app
EXPOSE 8787

# The API is unauthenticated. Only enable non-loopback binding on a private
# container network; never publish this port to the internet.
ENV CONTEXTDROP_ALLOW_NON_LOOPBACK=true
CMD ["contextdrop-server", "--bind", "0.0.0.0:8787"]
