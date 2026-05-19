FROM nvidia/cuda:12.2.0-runtime-ubuntu22.04

# Avoid interactive prompts
ENV DEBIAN_FRONTEND=noninteractive
ENV NVIDIA_VISIBLE_DEVICES=all
ENV NVIDIA_DRIVER_CAPABILITIES=all,graphics,display

# Install dependencies - NO VNC, uses host X11
# Install multiple Java versions for different MC versions
RUN apt-get update && apt-get install -y \
    # Java versions
    openjdk-8-jdk \
    openjdk-17-jdk \
    openjdk-21-jdk \
    # Build tools
    python3 \
    python3-pip \
    curl \
    wget \
    jq \
    unzip \
    git \
    # X11/Graphics
    xdotool \
    libgl1-mesa-glx \
    libgl1-mesa-dri \
    libopengl0 \
    libglx-mesa0 \
    mesa-utils \
    libegl1 \
    libgles2 \
    libnvidia-gl-535 \
    libxcb1 \
    libx11-6 \
    libxext6 \
    libxrender1 \
    libxtst6 \
    libxi6 \
    sudo \
    && rm -rf /var/lib/apt/lists/*

# Install Gradle globally (latest version that works with all)
ENV GRADLE_VERSION=8.11
RUN wget -q https://services.gradle.org/distributions/gradle-${GRADLE_VERSION}-bin.zip -O /tmp/gradle.zip && \
    unzip -q /tmp/gradle.zip -d /opt && \
    ln -s /opt/gradle-${GRADLE_VERSION} /opt/gradle && \
    rm /tmp/gradle.zip

ENV PATH="/opt/gradle/bin:${PATH}"
ENV GRADLE_HOME="/opt/gradle"

# Install portablemc
RUN pip3 install portablemc

# Install Node.js 20 (required for Claude Code CLI)
RUN curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
    apt-get install -y nodejs && \
    npm install -g @anthropic-ai/claude-code && \
    rm -rf /var/lib/apt/lists/*

# Create minecraft user with sudo access
RUN useradd -m -s /bin/bash minecraft && \
    echo "minecraft ALL=(ALL) NOPASSWD:ALL" >> /etc/sudoers

# Set up working directory
WORKDIR /home/minecraft

# Create project structure
RUN mkdir -p /home/minecraft/project/client/mods \
    /home/minecraft/project/server/mods \
    /home/minecraft/project/server/world \
    /home/minecraft/.minecraft/mods \
    /home/minecraft/.minecraft/saves \
    /home/minecraft/minecraft-server \
    /home/minecraft/templates

# Copy version config and template generator
COPY version-config.json /home/minecraft/version-config.json
COPY generate-templates.sh /home/minecraft/generate-templates.sh
RUN chmod +x /home/minecraft/generate-templates.sh

# Copy entrypoint
COPY entrypoint.sh /home/minecraft/entrypoint.sh
RUN chmod +x /home/minecraft/entrypoint.sh && chown -R minecraft:minecraft /home/minecraft

# Switch to minecraft user for template generation
USER minecraft

# Generate all mod templates (this pre-creates the project structures)
RUN /home/minecraft/generate-templates.sh

# Pre-warm Gradle cache by doing a test build of one template
# This downloads all common dependencies
RUN cd /home/minecraft/templates/fabric-1.21.11 && \
    gradle wrapper --gradle-version ${GRADLE_VERSION} && \
    ./gradlew build --no-daemon || true && \
    cd /home/minecraft/templates/fabric-1.20.1 && \
    gradle wrapper --gradle-version 8.1 && \
    ./gradlew build --no-daemon || true

# Environment - uses HOST X11 display
ENV HOME=/home/minecraft
ENV __GLX_VENDOR_LIBRARY_NAME=nvidia
ENV __NV_PRIME_RENDER_OFFLOAD=1

# Java version selection helper
ENV JAVA_8_HOME=/usr/lib/jvm/java-8-openjdk-amd64
ENV JAVA_17_HOME=/usr/lib/jvm/java-17-openjdk-amd64
ENV JAVA_21_HOME=/usr/lib/jvm/java-21-openjdk-amd64
ENV JAVA_HOME=/usr/lib/jvm/java-21-openjdk-amd64

EXPOSE 25565

ENTRYPOINT ["/home/minecraft/entrypoint.sh"]
