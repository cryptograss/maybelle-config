FROM ubuntu:26.04

# Install tini for proper init system (reaps zombie processes)
RUN apt-get update && apt-get install -y tini

# Install packages from list
COPY packages.txt /tmp/
RUN apt-get update \
    && xargs -a /tmp/packages.txt apt-get install -y

# Generate a UTF-8 locale. mosh-server refuses to start without one, and
# 26.04's base image ships without any locale generated. Setting LANG so
# child processes default to UTF-8 too.
RUN locale-gen en_US.UTF-8
ENV LANG=en_US.UTF-8 \
    LC_ALL=en_US.UTF-8

RUN mkdir -p /var/run/sshd

# Install code-server
RUN curl -fsSL https://code-server.dev/install.sh | sh

# Install Jinja2 syntax highlighting extension for code-server
RUN code-server --install-extension samuelcolvin.jinjahtml

# Create a non-root user with explicit UID/GID 1000
# Remove existing user/group with UID/GID 1000 if present (usually 'ubuntu')
RUN (userdel -r ubuntu 2>/dev/null || true) && \
    (groupdel ubuntu 2>/dev/null || true) && \
    groupadd -g 1000 magent && \
    useradd -u 1000 -g 1000 -m -s /bin/bash magent

# Configure tmux defaults for all users
RUN echo "# Enable mouse support" > /etc/tmux.conf && \
    echo "set -g mouse on" >> /etc/tmux.conf && \
    echo "" >> /etc/tmux.conf && \
    echo "# Increase scrollback buffer size" >> /etc/tmux.conf && \
    echo "set -g history-limit 10000" >> /etc/tmux.conf && \
    echo "" >> /etc/tmux.conf && \
    echo "# Multiplayer: size window to most recently active client" >> /etc/tmux.conf && \
    echo "set -g window-size latest" >> /etc/tmux.conf && \
    echo "setw -g aggressive-resize on" >> /etc/tmux.conf

# Install the Anthropic SDK and Playwright globally (as root)
RUN npm install -g @anthropic-ai/sdk playwright

# Claude Code, which magenta's Claude turns run on. Pinned: a new model's alias
# ('fable' for Fable 5.2) arrives with a new version, and unpinned, the build
# cache held the old one for days. To update it, raise this and redeploy hunter.
ARG CLAUDE_CODE_VERSION=2.1.354
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}

# Pi, the open-source harness other agents run on (memory-lane poller/pi_harness.py).
# Pinned: the runner's translation was written against this version's output.
# Its built-in model list is the Mood's model menu, so a new model needs a new Pi.
ARG PI_VERSION=1.12.0
RUN npm install -g @earendil-works/pi-coding-agent@${PI_VERSION}

# PickiPedia's MCP server, as every agent and magent run it: our fork of
# upstream's (cryptograss/pickipedia-mcp), which marks a bot's article edits
# as proposed, so the wiki's verification gate takes them. Upstream's doesn't,
# and the gate refuses its edits. Pinned: merging the fork changes nothing
# that runs until this line does. Outside /home, so no mount hides it.
ARG PICKIPEDIA_MCP_COMMIT=0999b90b67c65a0229f68aec42ad9ac7525be996
RUN git clone --quiet https://github.com/cryptograss/pickipedia-mcp.git /opt/pickipedia-mcp \
    && cd /opt/pickipedia-mcp && git checkout --quiet "$PICKIPEDIA_MCP_COMMIT" \
    && npm ci --ignore-scripts --no-audit --no-fund && npm run build \
    && npm prune --omit=dev --no-audit --no-fund \
    && test -f dist/index.js

# Install system dependencies for Playwright first (as root)
RUN npx playwright install-deps

# A browser for every emergent, not only magent (Justin, magent-self, 25 Oct
# 2026: "I want everyone to have playwright"): Microsoft's Playwright MCP
# server, run in each container over stdio, with its browser in the image.
# magent's runs through docker.sock instead, which only its container has
# (it is root on hunter); emergent-re and emergent-blu have none. Pinned: the
# server expects the browser build it was released with. Readable by every
# user; each emergent's server finds it by PLAYWRIGHT_BROWSERS_PATH
# (container_startup.playwright_server).
ARG PLAYWRIGHT_MCP_VERSION=0.0.83
RUN npm install -g --no-audit --no-fund @playwright/mcp@${PLAYWRIGHT_MCP_VERSION} \
    && PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright playwright-mcp install-browser chrome-for-testing \
    && chmod -R a+rX /opt/ms-playwright
RUN npx @modelcontextprotocol/server-puppeteer

# Install Docker CLI and add docker group
RUN apt-get update && apt-get install -y \
    ca-certificates \
    curl \
    gnupg \
    && install -m 0755 -d /etc/apt/keyrings \
    && curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg \
    && chmod a+r /etc/apt/keyrings/docker.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | tee /etc/apt/sources.list.d/docker.list > /dev/null \
    && apt-get update \
    && apt-get install -y docker-ce-cli

# Create docker group and add magent user to it
# Accept DOCKER_GID as build arg (defaults to 999 if not provided)
ARG DOCKER_GID=999
RUN groupadd -g ${DOCKER_GID} docker \
    && usermod -aG docker magent

# /moods: every Mood's directory, shared by every container on hunter
# (Cryptograss:Moods as Directories). Owned by the group moods, gid 3000 here
# and on hunter's disk; magent is in it, and each agent joins at startup
# (container_startup.py setup_agent). Git trusts the clones there whoever
# made them, since one agent's clone is another's to work in.
RUN groupadd -g 3000 moods \
    && usermod -aG moods magent \
    && git config --system --add safe.directory '/moods/*'

# Install GitHub CLI (following official docs)
RUN (type -p wget >dev/null || (apt update && apt install wget -y)) \
    && mkdir -p -m 755 /etc/apt/keyrings \
    && out=$(mktemp) && wget -nv -O$out https://cli.github.com/packages/githubcli-archive-keyring.gpg \
    && cat $out | tee /etc/apt/keyrings/githubcli-archive-keyring.gpg > /dev/null \
    && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && mkdir -p -m 755 /etc/apt/sources.list.d \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" | tee /etc/apt/sources.list.d/github-cli.list > /dev/null \
    && apt update \
    && apt install gh -y

# Install Godot 4 (headless-compatible binary for game development)
RUN GODOT_VERSION=$(curl -s https://api.github.com/repos/godotengine/godot/releases/latest | grep -oP '"tag_name": "\K[^"]+' | sed 's/-stable//') \
    && echo "Installing Godot ${GODOT_VERSION}" \
    && cd /tmp \
    && wget -q "https://github.com/godotengine/godot/releases/download/${GODOT_VERSION}-stable/Godot_v${GODOT_VERSION}-stable_linux.x86_64.zip" \
    && unzip -q Godot_v${GODOT_VERSION}-stable_linux.x86_64.zip \
    && mv Godot_v${GODOT_VERSION}-stable_linux.x86_64 /usr/local/bin/godot \
    && chmod +x /usr/local/bin/godot \
    && rm -f Godot_v${GODOT_VERSION}-stable_linux.x86_64.zip \
    && (godot --headless --version || echo "Godot installed (version check skipped)")

# Clone godogen (Claude Code skills for Godot game generation)
RUN git clone --depth 1 https://github.com/htdt/godogen.git /opt/godogen

USER magent
WORKDIR /home/magent

# Create directories as magent user
RUN mkdir -p /home/magent/.config/gh \
    && mkdir -p /home/magent/.ssh \
    && mkdir -p /home/magent/.claude \
    && mkdir -p /home/magent/workspace

# No repositories are cloned into the image. Every container mounts its home
# over /home/magent, which hid anything cloned here: the clones of arthel,
# magenta and memory-lane and arthel's npm install cost about 80 seconds a
# build and a good part of the image's size, for nothing. Each container
# clones what it needs into its own home at startup (container_startup.py
# setup_workspace), once, and keeps it.

# Switch to root to install uv and Python dependencies
USER root

# Install uv (as root for system-wide access)
RUN curl -LsSf https://astral.sh/uv/install.sh | sh
ENV PATH="/root/.local/bin:$PATH"

# memory-lane's Python dependencies, for the Mood poller (/usr/bin/python3),
# from its requirements file alone: rebuilt when the file changes, cached when
# it doesn't. production's, the code the poller runs (build-image's magenta-source).
ADD https://raw.githubusercontent.com/cryptograss/magenta/production/memory-lane/requirements.txt /tmp/memory-lane-requirements.txt
RUN /root/.local/bin/uv pip install --python /usr/bin/python3 --break-system-packages -r /tmp/memory-lane-requirements.txt

# Install godogen Python dependencies into a dedicated Python 3.12 venv.
# Ubuntu 26.04 ships Python 3.14, but the godogen ML pipeline pulls
# pymatting → numba → llvmlite which caps at Python 3.9. Isolating in a
# 3.12 venv keeps godogen's stack working without downgrading the base OS.
# Pin pymatting>=1.1.15: 1.1.14 declares `numba!=0.49.0` (no lower bound),
# which lets the resolver pick numba==0.53.1 (only builds on Python <3.10);
# 1.1.15 requires numba>=0.60 which supports 3.12 cleanly.
# Skip GPU-specific packages (onnxruntime-gpu, nvidia-cudnn) — hunter has no
# NVIDIA GPU; install CPU onnxruntime instead.
RUN /root/.local/bin/uv python install 3.12 \
    && /root/.local/bin/uv venv /opt/godogen-venv --python 3.12 \
    && /root/.local/bin/uv pip install --python /opt/godogen-venv/bin/python \
        google-genai xai-sdk requests numpy pillow rembg 'pymatting>=1.1.15' onnxruntime

# Put the godogen venv first in PATH so `python`/`python3` invocations from
# godogen's tools (documented as `python rembg_matting.py`) resolve to the
# ML stack. Nothing else in this image needs system Python at runtime —
# memory-lane runs from its own image.
ENV PATH="/opt/godogen-venv/bin:$PATH"

# Copy startup script
COPY container_startup.py /usr/local/bin/
RUN chmod +x /usr/local/bin/container_startup.py

# CLAUDE.md will be symlinked from magenta repo on container startup

# Expose ports
# SSH, code-server, preview ports, and mosh UDP range
EXPOSE 22 8080 4000 4050 60000-61000/udp

# Use tini as init system to properly reap zombie processes
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/usr/local/bin/container_startup.py"]
