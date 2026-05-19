#!/bin/bash
# generate-templates.sh - Creates pre-configured mod templates for all supported versions
# Run this during Docker build to pre-warm Gradle cache

set -e

TEMPLATES_DIR="/home/minecraft/templates"
VERSION_CONFIG="/home/minecraft/version-config.json"

# Ensure jq is available
if ! command -v jq &> /dev/null; then
    echo "ERROR: jq is required"
    exit 1
fi

# Create templates directory
mkdir -p "$TEMPLATES_DIR"

# ============================================
# FABRIC TEMPLATE GENERATOR
# ============================================
generate_fabric_template() {
    local mc_version="$1"
    local template_dir="$TEMPLATES_DIR/fabric-$mc_version"
    
    echo "[Template] Generating Fabric template for MC $mc_version..."
    
    # Read version config
    local fabric_api=$(jq -r ".fabric[\"$mc_version\"].fabric_api // empty" "$VERSION_CONFIG")
    local fabric_loader=$(jq -r ".fabric[\"$mc_version\"].fabric_loader // empty" "$VERSION_CONFIG")
    local yarn_mappings=$(jq -r ".fabric[\"$mc_version\"].yarn_mappings // empty" "$VERSION_CONFIG")
    local loom_version=$(jq -r ".fabric[\"$mc_version\"].loom_version // empty" "$VERSION_CONFIG")
    local gradle_version=$(jq -r ".fabric[\"$mc_version\"].gradle_version // empty" "$VERSION_CONFIG")
    local java_version=$(jq -r ".fabric[\"$mc_version\"].java_version // empty" "$VERSION_CONFIG")
    
    if [ -z "$fabric_api" ]; then
        echo "[Template] No Fabric config for MC $mc_version, skipping"
        return
    fi
    
    mkdir -p "$template_dir/src/main/java/com/example/mod"
    mkdir -p "$template_dir/src/main/resources"
    mkdir -p "$template_dir/src/client/java/com/example/mod/client"
    mkdir -p "$template_dir/gradle/wrapper"
    
    # build.gradle
    cat > "$template_dir/build.gradle" << EOF
plugins {
    id 'fabric-loom' version '$loom_version'
    id 'maven-publish'
}

version = project.mod_version
group = project.maven_group

base {
    archivesName = project.archives_base_name
}

repositories {
    maven { url 'https://maven.fabricmc.net/' }
    mavenCentral()
}

loom {
    splitEnvironmentSourceSets()
    
    mods {
        "examplemod" {
            sourceSet sourceSets.main
            sourceSet sourceSets.client
        }
    }
}

dependencies {
    minecraft "com.mojang:minecraft:\${project.minecraft_version}"
    mappings "net.fabricmc:yarn:\${project.yarn_mappings}:v2"
    modImplementation "net.fabricmc:fabric-loader:\${project.loader_version}"
    modImplementation "net.fabricmc.fabric-api:fabric-api:\${project.fabric_version}"
}

processResources {
    inputs.property "version", project.version
    filteringCharset "UTF-8"

    filesMatching("fabric.mod.json") {
        expand "version": project.version
    }
}

def targetJavaVersion = $java_version
java {
    def javaVersion = JavaVersion.toVersion(targetJavaVersion)
    sourceCompatibility = javaVersion
    targetCompatibility = javaVersion
    toolchain.languageVersion = JavaLanguageVersion.of(targetJavaVersion)
}

tasks.withType(JavaCompile).configureEach {
    it.options.release = targetJavaVersion
}

jar {
    from("LICENSE") {
        rename { "\${it}_\${project.archivesBaseName}" }
    }
}
EOF

    # gradle.properties
    cat > "$template_dir/gradle.properties" << EOF
# Gradle
org.gradle.jvmargs=-Xmx2G
org.gradle.parallel=true

# Mod Properties
mod_version=1.0.0
maven_group=com.example
archives_base_name=examplemod

# Minecraft/Fabric
minecraft_version=$mc_version
yarn_mappings=$yarn_mappings
loader_version=$fabric_loader
fabric_version=$fabric_api
EOF

    # settings.gradle
    cat > "$template_dir/settings.gradle" << EOF
pluginManagement {
    repositories {
        maven { url 'https://maven.fabricmc.net/' }
        gradlePluginPortal()
    }
}
rootProject.name = 'examplemod'
EOF

    # fabric.mod.json
    cat > "$template_dir/src/main/resources/fabric.mod.json" << 'EOF'
{
    "schemaVersion": 1,
    "id": "examplemod",
    "version": "${version}",
    "name": "Example Mod",
    "description": "A Fabric mod",
    "authors": ["Developer"],
    "contact": {},
    "license": "MIT",
    "icon": "assets/examplemod/icon.png",
    "environment": "*",
    "entrypoints": {
        "main": ["com.example.mod.ExampleMod"],
        "client": ["com.example.mod.client.ExampleModClient"]
    },
    "mixins": [],
    "depends": {
        "fabricloader": ">=0.15.0",
        "minecraft": "~$MC_VERSION_PLACEHOLDER",
        "java": ">=$JAVA_VERSION_PLACEHOLDER",
        "fabric-api": "*"
    }
}
EOF
    # Replace placeholders
    sed -i "s/\$MC_VERSION_PLACEHOLDER/$mc_version/g" "$template_dir/src/main/resources/fabric.mod.json"
    sed -i "s/\$JAVA_VERSION_PLACEHOLDER/$java_version/g" "$template_dir/src/main/resources/fabric.mod.json"

    # Main mod class
    cat > "$template_dir/src/main/java/com/example/mod/ExampleMod.java" << 'EOF'
package com.example.mod;

import net.fabricmc.api.ModInitializer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public class ExampleMod implements ModInitializer {
    public static final String MOD_ID = "examplemod";
    public static final Logger LOGGER = LoggerFactory.getLogger(MOD_ID);

    @Override
    public void onInitialize() {
        LOGGER.info("Initializing " + MOD_ID);
    }
}
EOF

    # Client mod class
    cat > "$template_dir/src/client/java/com/example/mod/client/ExampleModClient.java" << 'EOF'
package com.example.mod.client;

import net.fabricmc.api.ClientModInitializer;

public class ExampleModClient implements ClientModInitializer {
    @Override
    public void onInitializeClient() {
        // Client-side initialization
    }
}
EOF

    # Download Gradle wrapper for this version
    local wrapper_url="https://services.gradle.org/distributions/gradle-${gradle_version}-bin.zip"
    
    cat > "$template_dir/gradle/wrapper/gradle-wrapper.properties" << EOF
distributionBase=GRADLE_USER_HOME
distributionPath=wrapper/dists
distributionUrl=https\://services.gradle.org/distributions/gradle-${gradle_version}-bin.zip
networkTimeout=10000
validateDistributionUrl=true
zipStoreBase=GRADLE_USER_HOME
zipStorePath=wrapper/dists
EOF

    # Copy gradlew from global install
    cp /opt/gradle/bin/gradle "$template_dir/gradlew" 2>/dev/null || true
    chmod +x "$template_dir/gradlew" 2>/dev/null || true
    
    echo "[Template] Fabric $mc_version template created"
}

# ============================================
# FORGE TEMPLATE GENERATOR
# ============================================
generate_forge_template() {
    local mc_version="$1"
    local template_dir="$TEMPLATES_DIR/forge-$mc_version"
    
    echo "[Template] Generating Forge template for MC $mc_version..."
    
    # Read version config
    local forge_version=$(jq -r ".forge[\"$mc_version\"].forge_version // empty" "$VERSION_CONFIG")
    local mappings_channel=$(jq -r ".forge[\"$mc_version\"].mappings_channel // empty" "$VERSION_CONFIG")
    local mappings_version=$(jq -r ".forge[\"$mc_version\"].mappings_version // empty" "$VERSION_CONFIG")
    local forgegradle_version=$(jq -r ".forge[\"$mc_version\"].forgegradle_version // empty" "$VERSION_CONFIG")
    local gradle_version=$(jq -r ".forge[\"$mc_version\"].gradle_version // empty" "$VERSION_CONFIG")
    local java_version=$(jq -r ".forge[\"$mc_version\"].java_version // empty" "$VERSION_CONFIG")
    
    if [ -z "$forge_version" ]; then
        echo "[Template] No Forge config for MC $mc_version, skipping"
        return
    fi
    
    mkdir -p "$template_dir/src/main/java/com/example/mod"
    mkdir -p "$template_dir/src/main/resources/META-INF"
    mkdir -p "$template_dir/gradle/wrapper"
    
    # Check if using RetroFuturaGradle for legacy versions
    if [ "$forgegradle_version" = "rfg" ]; then
        generate_rfg_template "$mc_version" "$template_dir"
        return
    fi
    
    # Modern Forge build.gradle
    cat > "$template_dir/build.gradle" << EOF
plugins {
    id 'eclipse'
    id 'idea'
    id 'net.minecraftforge.gradle' version '$forgegradle_version'
}

version = mod_version
group = mod_group_id

base {
    archivesName = mod_id
}

java.toolchain.languageVersion = JavaLanguageVersion.of($java_version)

minecraft {
    mappings channel: '$mappings_channel', version: '$mappings_version'
    
    runs {
        client {
            workingDirectory project.file('run')
            property 'forge.logging.markers', 'REGISTRIES'
            property 'forge.logging.console.level', 'debug'
            mods {
                examplemod {
                    source sourceSets.main
                }
            }
        }
        server {
            workingDirectory project.file('run')
            property 'forge.logging.markers', 'REGISTRIES'
            property 'forge.logging.console.level', 'debug'
            mods {
                examplemod {
                    source sourceSets.main
                }
            }
        }
    }
}

repositories {
    maven { url 'https://maven.minecraftforge.net/' }
    mavenCentral()
}

dependencies {
    minecraft "net.minecraftforge:forge:${mc_version}-${forge_version}"
}

jar {
    manifest {
        attributes([
            "Specification-Title"     : mod_id,
            "Specification-Vendor"    : mod_authors,
            "Specification-Version"   : "1",
            "Implementation-Title"    : project.name,
            "Implementation-Version"  : project.jar.archiveVersion,
            "Implementation-Vendor"   : mod_authors,
            "Implementation-Timestamp": new Date().format("yyyy-MM-dd'T'HH:mm:ssZ")
        ])
    }
    finalizedBy 'reobfJar'
}

tasks.withType(JavaCompile).configureEach {
    options.encoding = 'UTF-8'
}
EOF

    # gradle.properties
    cat > "$template_dir/gradle.properties" << EOF
org.gradle.jvmargs=-Xmx3G
org.gradle.daemon=false
org.gradle.parallel=true

mod_id=examplemod
mod_name=Example Mod
mod_license=MIT
mod_version=1.0.0
mod_group_id=com.example
mod_authors=Developer
mod_description=A Forge mod

minecraft_version=$mc_version
forge_version=$forge_version
EOF

    # settings.gradle
    cat > "$template_dir/settings.gradle" << EOF
pluginManagement {
    repositories {
        gradlePluginPortal()
        maven { url = 'https://maven.minecraftforge.net/' }
    }
}
rootProject.name = 'examplemod'
EOF

    # mods.toml
    cat > "$template_dir/src/main/resources/META-INF/mods.toml" << EOF
modLoader="javafml"
loaderVersion="[1,)"
license="MIT"
issueTrackerURL=""

[[mods]]
modId="examplemod"
version="\${file.jarVersion}"
displayName="Example Mod"
authors="Developer"
description='''
A Forge mod
'''

[[dependencies.examplemod]]
modId="forge"
mandatory=true
versionRange="[${forge_version%.*},)"
ordering="NONE"
side="BOTH"

[[dependencies.examplemod]]
modId="minecraft"
mandatory=true
versionRange="[$mc_version]"
ordering="NONE"
side="BOTH"
EOF

    # Main mod class
    cat > "$template_dir/src/main/java/com/example/mod/ExampleMod.java" << EOF
package com.example.mod;

import net.minecraftforge.fml.common.Mod;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

@Mod(ExampleMod.MOD_ID)
public class ExampleMod {
    public static final String MOD_ID = "examplemod";
    public static final Logger LOGGER = LogManager.getLogger();

    public ExampleMod() {
        LOGGER.info("Initializing " + MOD_ID);
    }
}
EOF

    # Gradle wrapper properties
    cat > "$template_dir/gradle/wrapper/gradle-wrapper.properties" << EOF
distributionBase=GRADLE_USER_HOME
distributionPath=wrapper/dists
distributionUrl=https\://services.gradle.org/distributions/gradle-${gradle_version}-bin.zip
networkTimeout=10000
validateDistributionUrl=true
zipStoreBase=GRADLE_USER_HOME
zipStorePath=wrapper/dists
EOF

    echo "[Template] Forge $mc_version template created"
}

# ============================================
# RETROFUTURAGRADLE TEMPLATE (Legacy Forge)
# ============================================
generate_rfg_template() {
    local mc_version="$1"
    local template_dir="$2"
    
    echo "[Template] Generating RetroFuturaGradle template for MC $mc_version..."
    
    local forge_version=$(jq -r ".forge[\"$mc_version\"].forge_version // empty" "$VERSION_CONFIG")
    local mappings_channel=$(jq -r ".forge[\"$mc_version\"].mappings_channel // empty" "$VERSION_CONFIG")
    local mappings_version=$(jq -r ".forge[\"$mc_version\"].mappings_version // empty" "$VERSION_CONFIG")
    
    # RFG build.gradle
    cat > "$template_dir/build.gradle" << EOF
plugins {
    id 'com.gtnewhorizons.retrofuturagradle' version '1.3.+'
}

version = '1.0.0'
group = 'com.example'

minecraft {
    mcVersion = '$mc_version'
    username = 'Developer'
}

repositories {
    maven { url 'https://maven.minecraftforge.net/' }
}

dependencies {
}
EOF

    # settings.gradle
    cat > "$template_dir/settings.gradle" << EOF
pluginManagement {
    repositories {
        gradlePluginPortal()
        maven { url = 'https://maven.minecraftforge.net/' }
        maven { url = 'https://maven.gtnewhorizons.com/' }
    }
}
rootProject.name = 'examplemod'
EOF

    # gradle.properties
    cat > "$template_dir/gradle.properties" << EOF
org.gradle.jvmargs=-Xmx3G
org.gradle.daemon=false
EOF

    # Gradle wrapper
    cat > "$template_dir/gradle/wrapper/gradle-wrapper.properties" << EOF
distributionBase=GRADLE_USER_HOME
distributionPath=wrapper/dists
distributionUrl=https\://services.gradle.org/distributions/gradle-7.4-bin.zip
networkTimeout=10000
validateDistributionUrl=true
zipStoreBase=GRADLE_USER_HOME
zipStorePath=wrapper/dists
EOF

    if [ "$mc_version" = "1.12.2" ]; then
        # 1.12.2 mod class
        cat > "$template_dir/src/main/java/com/example/mod/ExampleMod.java" << 'EOF'
package com.example.mod;

import net.minecraftforge.fml.common.Mod;
import net.minecraftforge.fml.common.event.FMLInitializationEvent;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

@Mod(modid = ExampleMod.MOD_ID, name = "Example Mod", version = "1.0.0")
public class ExampleMod {
    public static final String MOD_ID = "examplemod";
    public static final Logger LOGGER = LogManager.getLogger();

    @Mod.EventHandler
    public void init(FMLInitializationEvent event) {
        LOGGER.info("Initializing " + MOD_ID);
    }
}
EOF
        
        # mcmod.info for 1.12.2
        mkdir -p "$template_dir/src/main/resources"
        cat > "$template_dir/src/main/resources/mcmod.info" << 'EOF'
[{
    "modid": "examplemod",
    "name": "Example Mod",
    "description": "A Forge mod",
    "version": "1.0.0",
    "mcversion": "1.12.2",
    "authorList": ["Developer"],
    "credits": ""
}]
EOF
    fi
    
    if [ "$mc_version" = "1.7.10" ]; then
        # 1.7.10 mod class
        cat > "$template_dir/src/main/java/com/example/mod/ExampleMod.java" << 'EOF'
package com.example.mod;

import cpw.mods.fml.common.Mod;
import cpw.mods.fml.common.event.FMLInitializationEvent;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

@Mod(modid = ExampleMod.MOD_ID, name = "Example Mod", version = "1.0.0")
public class ExampleMod {
    public static final String MOD_ID = "examplemod";
    public static final Logger LOGGER = LogManager.getLogger();

    @Mod.EventHandler
    public void init(FMLInitializationEvent event) {
        LOGGER.info("Initializing " + MOD_ID);
    }
}
EOF
        
        # mcmod.info for 1.7.10
        mkdir -p "$template_dir/src/main/resources"
        cat > "$template_dir/src/main/resources/mcmod.info" << 'EOF'
[{
    "modid": "examplemod",
    "name": "Example Mod",
    "description": "A Forge mod",
    "version": "1.0.0",
    "mcversion": "1.7.10",
    "authorList": ["Developer"],
    "credits": ""
}]
EOF
    fi
    
    echo "[Template] RFG $mc_version template created"
}

# ============================================
# NEOFORGE TEMPLATE GENERATOR
# ============================================
generate_neoforge_template() {
    local mc_version="$1"
    local template_dir="$TEMPLATES_DIR/neoforge-$mc_version"
    
    echo "[Template] Generating NeoForge template for MC $mc_version..."
    
    # Read version config
    local neoforge_version=$(jq -r ".neoforge[\"$mc_version\"].neoforge_version // empty" "$VERSION_CONFIG")
    local moddevgradle_version=$(jq -r ".neoforge[\"$mc_version\"].moddevgradle_version // empty" "$VERSION_CONFIG")
    local gradle_version=$(jq -r ".neoforge[\"$mc_version\"].gradle_version // empty" "$VERSION_CONFIG")
    local java_version=$(jq -r ".neoforge[\"$mc_version\"].java_version // empty" "$VERSION_CONFIG")
    
    if [ -z "$neoforge_version" ]; then
        echo "[Template] No NeoForge config for MC $mc_version, skipping"
        return
    fi
    
    mkdir -p "$template_dir/src/main/java/com/example/mod"
    mkdir -p "$template_dir/src/main/resources/META-INF"
    mkdir -p "$template_dir/gradle/wrapper"
    
    # build.gradle
    cat > "$template_dir/build.gradle" << EOF
plugins {
    id 'java-library'
    id 'eclipse'
    id 'idea'
    id 'net.neoforged.moddev' version '$moddevgradle_version'
}

version = mod_version
group = mod_group_id

base {
    archivesName = mod_id
}

java.toolchain.languageVersion = JavaLanguageVersion.of($java_version)

neoForge {
    version = project.neo_version
    
    runs {
        client {
            client()
        }
        server {
            server()
        }
    }
    
    mods {
        examplemod {
            sourceSet(sourceSets.main)
        }
    }
}

repositories {
    mavenCentral()
}

dependencies {
}

tasks.withType(JavaCompile).configureEach {
    options.encoding = 'UTF-8'
}
EOF

    # gradle.properties
    cat > "$template_dir/gradle.properties" << EOF
org.gradle.jvmargs=-Xmx3G
org.gradle.daemon=false
org.gradle.parallel=true

mod_id=examplemod
mod_name=Example Mod
mod_license=MIT
mod_version=1.0.0
mod_group_id=com.example
mod_authors=Developer
mod_description=A NeoForge mod

minecraft_version=$mc_version
neo_version=$neoforge_version
EOF

    # settings.gradle
    cat > "$template_dir/settings.gradle" << EOF
pluginManagement {
    repositories {
        gradlePluginPortal()
        maven { url = 'https://maven.neoforged.net/releases' }
    }
}
plugins {
    id 'org.gradle.toolchains.foojay-resolver-convention' version '0.8.0'
}
rootProject.name = 'examplemod'
EOF

    # neoforge.mods.toml
    cat > "$template_dir/src/main/resources/META-INF/neoforge.mods.toml" << EOF
modLoader="javafml"
loaderVersion="[1,)"
license="MIT"
issueTrackerURL=""

[[mods]]
modId="examplemod"
version="\${file.jarVersion}"
displayName="Example Mod"
authors="Developer"
description='''
A NeoForge mod
'''

[[dependencies.examplemod]]
modId="neoforge"
type="required"
versionRange="[${neoforge_version%%-*},)"
ordering="NONE"
side="BOTH"

[[dependencies.examplemod]]
modId="minecraft"
type="required"
versionRange="[$mc_version,)"
ordering="NONE"
side="BOTH"
EOF

    # Main mod class
    cat > "$template_dir/src/main/java/com/example/mod/ExampleMod.java" << EOF
package com.example.mod;

import net.neoforged.fml.common.Mod;
import org.apache.logging.log4j.LogManager;
import org.apache.logging.log4j.Logger;

@Mod(ExampleMod.MOD_ID)
public class ExampleMod {
    public static final String MOD_ID = "examplemod";
    public static final Logger LOGGER = LogManager.getLogger();

    public ExampleMod() {
        LOGGER.info("Initializing " + MOD_ID);
    }
}
EOF

    # Gradle wrapper properties
    cat > "$template_dir/gradle/wrapper/gradle-wrapper.properties" << EOF
distributionBase=GRADLE_USER_HOME
distributionPath=wrapper/dists
distributionUrl=https\://services.gradle.org/distributions/gradle-${gradle_version}-bin.zip
networkTimeout=10000
validateDistributionUrl=true
zipStoreBase=GRADLE_USER_HOME
zipStorePath=wrapper/dists
EOF

    echo "[Template] NeoForge $mc_version template created"
}

# ============================================
# MAIN - Generate all templates
# ============================================
echo "=========================================="
echo "Generating Mod Templates"
echo "=========================================="

# Fabric templates
for version in 1.21.11 1.21.4 1.21.1 1.20.6 1.20.4 1.20.1 1.19.4 1.19.2 1.18.2 1.16.5; do
    generate_fabric_template "$version"
done

# Forge templates
for version in 1.21.11 1.21.4 1.21.1 1.20.6 1.20.4 1.20.1 1.19.4 1.19.2 1.18.2 1.16.5 1.12.2 1.7.10; do
    generate_forge_template "$version"
done

# NeoForge templates
for version in 1.21.11 1.21.4 1.21.1 1.20.6 1.20.4; do
    generate_neoforge_template "$version"
done

echo "=========================================="
echo "Template generation complete!"
echo "Templates created in: $TEMPLATES_DIR"
ls -la "$TEMPLATES_DIR"
echo "=========================================="

