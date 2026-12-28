// SPDX-License-Identifier: GPL-3.0-only
//! Mornye on a computer, without its window: the project's own `mornye-link`
//! crate, so the pairing, the certificate and the OpenSubsonic server that the
//! tests meet are the ones the desktop app runs.
//!
//! mornye-host STATE_DIR CATALOG.ndjson NAME
//! Prints one JSON object a line. Reads `pair`, `end`, `allow ID`, `deny ID`
//! and `quit`; the event `linkPairRequest` has the ID.

use futures_util::future::BoxFuture;
use mornye_link::{Host, HostError, LinkConfig, LinkServer};
use serde_json::{Value, json};
use std::io::BufRead;
use std::path::PathBuf;
use std::sync::Arc;

struct Printer;

impl Host for Printer {
    fn request(&self, op: &str, _device: &str, args: Value) -> BoxFuture<'static, Result<Value, HostError>> {
        println!("{}", json!({"request": op, "args": args}));
        Box::pin(async { Err(HostError::new("unavailable", "no app here")) })
    }

    fn event(&self, method: &str, args: Value) {
        println!("{}", json!({"event": method, "args": args}));
    }
}

fn main() -> Result<(), String> {
    let mut args = std::env::args().skip(1);
    let mut next = || args.next().ok_or("mornye-host STATE_DIR CATALOG NAME".to_owned());
    let state_dir = PathBuf::from(next()?);
    let catalog = PathBuf::from(next()?);
    let config = LinkConfig {
        temp_dir: state_dir.join("temp"),
        state_dir: state_dir.join("link"),
        name: next()?,
        port: 0,
        ffmpeg_path: None,
        app_version: "test".to_owned(),
        platform: "linux".to_owned(),
        // What the desktop app adds to the crate's own.
        features: Some(vec![mornye_link::PAIR_COMPARE_FEATURE.to_owned()]),
    };
    let server = LinkServer::start(config, Arc::new(Printer))?;
    server.set_catalog(&catalog)?;
    println!("{}", json!({
        "ready": server.port(),
        "fingerprint": server.fingerprint(),
        "serverId": server.server_id(),
        "discoveryError": server.discovery_error(),
    }));
    for line in std::io::stdin().lock().lines() {
        let line = line.unwrap_or_default();
        match line.trim().split_once(' ').unwrap_or((line.trim(), "")) {
            ("pair", _) => println!("{}", server.begin_pairing()?),
            ("end", _) => server.end_pairing(),
            (answer @ ("allow" | "deny"), id) => {
                server.answer_pair_request(id, answer == "allow")?;
            }
            _ => break,
        }
    }
    server.stop();
    Ok(())
}
