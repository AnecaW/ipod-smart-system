#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Builds the computer side of Mornye Link for the tests, from Mornye's own
# source: build_mornye_host.sh MORNYE_REPOSITORY OUTPUT_FOLDER
# Needs cargo; Mornye's repository names the version.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
backend=$(cd "$1/rust_backend" && pwd); mkdir -p "$2/build/src"; out=$(cd "$2" && pwd)
cp "$here/../virtual-machine/hardware-simulation/mornye-host/src/main.rs" "$out/build/src/"
cp "$backend/Cargo.lock" "$out/build/"
cat > "$out/build/Cargo.toml" <<EOF
[package]
name = "mornye-host"
version = "0.0.0"
edition = "2024"
publish = false

[dependencies]
mornye-link = { path = "$backend/crates/link", default-features = false }
futures-util = "0.3"
serde_json = "1"

[workspace]

[profile.dev]
debug = false
EOF
( cd "$out/build" && cargo build --target-dir "$out/target" )
cp "$out/target/debug/mornye-host" "$out/mornye-host"
echo "$out/mornye-host"
