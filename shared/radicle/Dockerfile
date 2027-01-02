# Our Radicle seed (seed.py): radicle-node, radicle-httpd, and the publisher that gives them what githouse clears.
# trixie, not githouse's bookworm: Radicle 1.11 and later refuse git older than 2.47 and OpenSSH older than 9.5.
FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends git openssh-client python3 ca-certificates curl xz-utils \
    && rm -rf /var/lib/apt/lists/*
# Pinned by version and by checksum (files.radicle.dev, read 2 Jan 2027). A new version is a new line here.
ARG RADICLE=1.12.0
ARG RADICLE_SHA256=2c98d50dbb755faf92d517b7be087f3574f7c71c99032d8a9db7a1a77bc5fb5e
ARG HTTPD=0.32.0
ARG HTTPD_SHA256=c8ac0acd8b903572b2210350d3cb708e0aad5e1d5cf88f5c2671acaa7d70f0e3
RUN set -e; cd /tmp; base=https://files.radicle.dev/releases; t=x86_64-unknown-linux-musl; \
    curl -fsSL -o node.tar.xz "$base/$RADICLE/radicle-$RADICLE-$t.tar.xz"; \
    curl -fsSL -o httpd.tar.xz "$base/radicle-httpd/$HTTPD/radicle-httpd-$HTTPD-$t.tar.xz"; \
    echo "$RADICLE_SHA256  node.tar.xz" | sha256sum -c -; echo "$HTTPD_SHA256  httpd.tar.xz" | sha256sum -c -; \
    for f in node httpd; do tar -xJf $f.tar.xz --strip-components=1 -C /usr/local; rm $f.tar.xz; done
# It reads githouse's repositories, which another user owns; git asks to be told that's meant.
RUN git config --system --add safe.directory '*'
RUN useradd -u 2998 -d /radicle -M -s /usr/sbin/nologin radicle
COPY seed.py test_seed.py /opt/radicle/
# Against the real rad and radicle-node, cut off from the network, before this image can replace a running one.
RUN cd /opt/radicle && SEED_TESTS_NEED_RAD=1 python3 -m unittest -q test_seed && rm -rf __pycache__ /tmp/*
USER radicle
ENTRYPOINT ["python3", "-u", "/opt/radicle/seed.py"]
