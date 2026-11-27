
/// Scratch: an Instant recording on a small volume, recorded until the app
/// stops it for low storage, against the mock server. Prints what reached the
/// server, the upload state and the files kept, then relaunches the app once
/// to see what it does with the recording on the next start.
#[ignore]
#[tokio::test(flavor = "multi_thread")]
async fn low_storage_instant_on_a_small_volume() {
    let recordings = PathBuf::from(std::env::var("PROOF_RECORDINGS").unwrap());
    std::fs::create_dir_all(&recordings).unwrap();
    let mock = MockCap::start(Vec::new()).await;
    let sandbox = Sandbox::new(&mock.url, 0);
    sandbox.set_general("disableAutoOpenLinks", json!(true));
    sandbox.set_general("hasCompletedStartup", json!(true));
    let mut env: Vec<(String, String)> = vec![
        ("CAP_GPUI_AUTO_RECORD".into(), "instant:7200".into()),
        (
            "CAP_GPUI_RECORDINGS_DIR".into(),
            recordings.to_string_lossy().into_owned(),
        ),
        (
            "RUST_LOG".into(),
            "cap_gpui=info,cap_recording=info,cap_utils=info".into(),
        ),
    ];
    if let Ok(extra) = std::env::var("PROOF_TARGET_ENV") {
        let extra: serde_json::Map<String, Value> = serde_json::from_str(&extra).unwrap();
        for (key, value) in extra {
            env.push((key, value.as_str().unwrap().to_string()));
        }
    }
    let borrowed: Vec<(&str, &str)> = env.iter().map(|(k, v)| (k.as_str(), v.as_str())).collect();
    let app = sandbox.launch("instant", &borrowed);
    let ended = |log: &str| {
        log.contains("recording finished")
            || log.contains("recording failed to stop cleanly")
            || log.contains("recording stop task died")
    };
    wait_for_app(
        &sandbox,
        &app,
        "the recording to end",
        Duration::from_secs(7800),
        || ended(&without_ansi(&sandbox.log("instant"))),
    )
    .await;
    let projects = || -> Vec<PathBuf> {
        let mut found: Vec<PathBuf> = std::fs::read_dir(&recordings)
            .map(|entries| {
                entries
                    .flatten()
                    .map(|entry| entry.path())
                    .filter(|path| path.extension().is_some_and(|ext| ext == "cap"))
                    .collect()
            })
            .unwrap_or_default();
        found.sort();
        found
    };
    let summarize = |label: &str| {
        let project = projects().pop();
        let files: Vec<(String, u64)> = project
            .as_ref()
            .map(|project| {
                walkdir_files(project)
                    .into_iter()
                    .map(|(path, bytes)| {
                        (
                            path.strip_prefix(project).unwrap().display().to_string(),
                            bytes,
                        )
                    })
                    .collect()
            })
            .unwrap_or_default();
        let log = without_ansi(&sandbox.log(label));
        let lines: Vec<&str> = log
            .lines()
            .filter(|line| {
                [
                    "Recording storage",
                    "Not enough storage",
                    "recording finished",
                    "failed to stop cleanly",
                    "upload",
                    "Upload",
                    "instant",
                    "Instant",
                    "panicked at",
                ]
                .iter()
                .any(|key| line.contains(key))
            })
            .map(|line| &line[..line.len().min(500)])
            .collect();
        let summary = json!({
            "label": label,
            "project": project.as_ref().map(|p| p.display().to_string()),
            "state": project.as_ref().and_then(|p| state(p)),
            "meta": project.as_ref().and_then(|p| meta(p)),
            "files": files.len(),
            "file_bytes": files.iter().map(|(_, b)| b).sum::<u64>(),
            "files_head": files.iter().take(40).collect::<Vec<_>>(),
            "created": mock.created(),
            "confirmations": mock.confirmations(),
            "deleted": mock.deleted(),
            "multipart_initiate": mock.count("POST", "/api/upload/multipart/initiate"),
            "multipart_complete": mock.count("POST", "/api/upload/multipart/complete"),
            "journal": sandbox.journal(),
            "lines": lines.iter().rev().take(80).rev().collect::<Vec<_>>(),
        });
        println!("INSTANT_SUMMARY {summary}");
    };
    tokio::time::sleep(Duration::from_secs(90)).await;
    summarize("instant");
    kill(app);
    println!("INSTANT_TIMELINE {}", mock.timeline().lines().rev().take(60).collect::<Vec<_>>().join(" | "));

    let app = sandbox.launch(
        "relaunch",
        &[(
            "CAP_GPUI_RECORDINGS_DIR",
            recordings.to_string_lossy().as_ref(),
        )],
    );
    tokio::time::sleep(Duration::from_secs(60)).await;
    summarize("relaunch");
    kill(app);
}

fn walkdir_files(root: &Path) -> Vec<(PathBuf, u64)> {
    let mut found = Vec::new();
    let mut pending = vec![root.to_path_buf()];
    while let Some(directory) = pending.pop() {
        for entry in std::fs::read_dir(&directory).into_iter().flatten().flatten() {
            let path = entry.path();
            if path.is_dir() {
                pending.push(path);
            } else if let Ok(metadata) = entry.metadata() {
                found.push((path, metadata.len()));
            }
        }
    }
    found.sort();
    found
}
