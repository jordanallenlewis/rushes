//! Installs belong to the running studio. Keep one job across page changes,
//! including the idle engine restart needed to switch Python runtimes.

use crate::shared::{lock, Shared};
use crate::{boot, update::Updates, window};
use rushes_desktop_core::background::Work;
use rushes_desktop_core::engine::{output, Invocation};
use rushes_desktop_core::environment::find_program;
use rushes_desktop_core::managed::Bundle;
use rushes_desktop_core::parts::{self, Ask, Job, Nvidia, Part, Parts, Phase};
use std::ffi::OsString;
use std::fs;
use std::io::{self, BufRead, BufReader, Write};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, Url};

#[derive(Default)]
pub struct Installs {
    managed: AtomicBool,
    parts: Mutex<Parts>,
}

impl Installs {
    pub fn set_managed(&self, managed: bool) {
        // Each engine gets a new page. Wait for its own greeting and discovery.
        let mut parts = lock(&self.parts);
        parts.connection = None;
        parts.ffmpeg = false;
        self.managed.store(managed, Ordering::SeqCst);
    }

    pub fn busy(&self) -> bool {
        lock(&self.parts).busy()
    }

    /// The studio reports its connection on opening and whenever it changes.
    pub fn allows_background_checks(&self) -> bool {
        lock(&self.parts).allows_background_checks()
    }
}

pub fn download_size(bundle: &Bundle) -> Option<u32> {
    if std::env::var("CUDA_VISIBLE_DEVICES").is_ok_and(|v| matches!(v.trim(), "" | "-1")) {
        return None;
    }
    bundle.graphics.get(std::env::consts::OS).map(|d| d.mb)
}

fn current(shared: &Shared) -> Option<&Bundle> {
    shared.bundle.as_ref().filter(|b| {
        shared.parts.managed.load(Ordering::SeqCst)
            && !shared.quitting.load(Ordering::SeqCst)
            && shared.engines.is_installed(&b.version, Some(b))
    })
}

fn send(app: &AppHandle, parts: &Parts) {
    window::run_in_studio(app, &parts.tell());
}

fn runs(shared: &Shared, program: &std::path::Path) -> bool {
    output(
        &shared.outside(Invocation::new(program).arg("-version")),
        Duration::from_secs(5),
    )
    .is_some()
}

/// Before drawing, only check for shadowing of an already verified installation.
pub fn engine_path(shared: &Shared) -> OsString {
    let path = shared.path();
    let folder = shared.engines.ffmpeg_folder();
    if !folder.is_dir() {
        return path;
    }
    parts::ffmpeg_path(&path, &folder, |p| {
        p.starts_with(&folder) || runs(shared, p)
    })
    .unwrap_or(path)
}

fn needs_ffmpeg(shared: &Shared) -> bool {
    parts::ffmpeg_path(&shared.path(), &shared.engines.ffmpeg_folder(), |p| {
        runs(shared, p)
    })
    .is_none()
}

fn auto_ffmpeg(app: &AppHandle, shared: &Shared, parts: &mut Parts) -> bool {
    !app.state::<Updates>().installing.load(Ordering::SeqCst)
        && parts.auto_ffmpeg(lock(&shared.state).without_ffmpeg)
}

/// Only after the studio has drawn, so even a stalled driver cannot delay it.
pub fn discover(app: &AppHandle) {
    let shared = app.state::<Shared>();
    let Some(bundle) = current(&shared) else {
        return;
    };
    let launch = shared.launch.load(Ordering::SeqCst);
    let path = shared.path();
    let os = std::env::consts::OS;
    let mb = download_size(bundle)
        .and_then(|_| find_program("nvidia-smi", &path))
        .and_then(|smi| {
            output(
                &shared.outside(Invocation::new(smi).arg("-L")),
                Duration::from_secs(4),
            )
        })
        .and_then(|cards| bundle.nvidia_mb(os, &cards))
        .unwrap_or(0);
    let engines = &shared.engines;
    let version = &bundle.version;
    let marker = engines.graphics(version);
    let ffmpeg = needs_ffmpeg(&shared);
    let extras = bundle.optional.is_some()
        && find_program("auto-editor", &path).is_none()
        && find_program("auto-editor", engines.scripts(version).as_os_str()).is_none()
        && engines
            .python(version)
            .parent()
            .is_some_and(|d| find_program("auto-editor", d.as_os_str()).is_none());
    let mut parts = lock(&shared.parts.parts);
    if shared.launch.load(Ordering::SeqCst) != launch || parts.busy() {
        return;
    }
    parts.nvidia = Nvidia::from_marker(&marker, mb);
    parts.mb = mb;
    parts.ffmpeg = ffmpeg;
    parts.extras = extras;
    if ffmpeg && parts.connection.is_none() {
        return; // The greeting will start the job without flashing an install prompt.
    }
    let start = if auto_ffmpeg(app, &shared, &mut parts) {
        Some(Part::Ffmpeg)
    } else if !ffmpeg
        && marker == "refresh"
        && mb > 0
        && !app.state::<Updates>().installing.load(Ordering::SeqCst)
        && parts.begin(Part::Nvidia)
    {
        Some(Part::Nvidia)
    } else {
        None
    };
    send(app, &parts);
    drop(parts);
    if let Some(part) = start {
        install(app, &shared, bundle, part);
    }
}

pub fn asked(app: &AppHandle, url: &Url) {
    let Some(ask) = parts::ask(url.path(), url.query(), &app.state::<Updates>().key) else {
        return;
    };
    let app = app.clone();
    thread::spawn(move || {
        let shared = app.state::<Shared>();
        let Some(bundle) = current(&shared) else {
            // Even with an external engine the desktop app checks its own releases.
            if let Ask::Hello(connection) = ask {
                lock(&shared.parts.parts).connection = Some(connection);
                if connection == parts::Connection::Online {
                    crate::update::connected(&app);
                }
            }
            return;
        };
        let mut parts = lock(&shared.parts.parts);
        if ask == Ask::FfmpegSize && parts.ffmpeg && !parts.checking_size && !parts.busy() {
            parts.checking_size = true;
            send(&app, &parts);
            drop(parts);
            let query = Invocation::new(shared.engines.python(&bundle.version))
                .arg("-P")
                .arg(shared.resources.join("get_ffmpeg.py"))
                .arg("--size");
            let bytes = output(&shared.outside(query), Duration::from_secs(10))
                .and_then(|s| s.trim().parse().ok())
                .unwrap_or(0);
            let mut parts = lock(&shared.parts.parts);
            parts.checking_size = false;
            parts.ffmpeg_bytes = Some(bytes);
            if current(&shared).is_some() {
                send(&app, &parts);
            }
            return;
        }
        let start = match ask {
            Ask::Start(part) => (!app.state::<Updates>().installing.load(Ordering::SeqCst)
                && parts.begin(part))
            .then_some(part),
            _ => {
                if parts.control(ask) == Some(Part::Ffmpeg) {
                    shared.change(|s| s.without_ffmpeg = true);
                }
                (matches!(ask, Ask::Hello(_)) && auto_ffmpeg(&app, &shared, &mut parts))
                    .then_some(Part::Ffmpeg)
            }
        };
        send(&app, &parts);
        drop(parts);
        if ask == Ask::Hello(parts::Connection::Online) {
            crate::update::connected(&app);
        }
        if let Some(part) = start {
            install(&app, &shared, bundle, part);
        }
    });
}

fn change(app: &AppHandle, f: impl FnOnce(&mut Job)) {
    let shared = app.state::<Shared>();
    let mut parts = lock(&shared.parts.parts);
    if let Some(job) = parts.job.as_mut() {
        f(job);
        send(app, &parts);
    }
}

fn stopped(shared: &Shared) -> bool {
    !shared.parts.managed.load(Ordering::SeqCst)
        || shared.quitting.load(Ordering::SeqCst)
        || lock(&shared.parts.parts)
            .job
            .as_ref()
            .is_none_or(|j| j.cancel)
}

fn paused(shared: &Shared) -> bool {
    lock(&shared.parts.parts)
        .job
        .as_ref()
        .is_some_and(|j| j.state == Phase::Paused)
}

enum End {
    Pause,
    Cancel,
    Unreachable,
    Failed(String),
}

impl From<io::Error> for End {
    fn from(e: io::Error) -> Self {
        Self::Failed(e.to_string())
    }
}

/// Serialize the last cancellation with publishing the result. No child can mark
/// a runtime ready or replace FFmpeg after a cancellation was accepted.
fn publish(shared: &Shared) -> Result<(), End> {
    if current(shared).is_none() {
        return Err(End::Cancel);
    }
    let mut parts = lock(&shared.parts.parts);
    let job = parts.job.as_mut().ok_or(End::Cancel)?;
    if job.publish() {
        Ok(())
    } else if job.cancel {
        Err(End::Cancel)
    } else {
        Err(End::Pause)
    }
}

/// A single child, never a shell. Pausing uv ends it and resumes from its checked
/// cache into a fresh target. The reader only drains stderr, even on cancellation.
fn run(app: &AppHandle, shared: &Shared, step: Invocation, seconds: u64) -> Result<(), End> {
    let confirm = step.args.iter().any(|a| a == "--confirm");
    let mut child = step
        .env("NO_COLOR", "1")
        .command()
        .stdin(if confirm {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()?;
    let (tx, rx) = mpsc::channel();
    let stderr = child.stderr.take().expect("piped");
    thread::spawn(move || {
        for line in BufReader::new(stderr).split(b'\n').map_while(Result::ok) {
            let line = String::from_utf8_lossy(&line).trim().to_string();
            if !line.is_empty() && tx.send(line).is_err() {
                break;
            }
        }
    });
    let deadline = Instant::now() + Duration::from_secs(seconds);
    let reason = loop {
        let status = child.try_wait();
        let lines: Vec<_> = rx.try_iter().collect();
        if confirm && lines.iter().any(|line| line == "ready ffmpeg") {
            if let Err(reason) = publish(shared) {
                break reason;
            }
            if let Some(mut input) = child.stdin.take() {
                if let Err(e) = input.write_all(b"install\n") {
                    break End::from(e);
                }
            }
        }
        if !lines.is_empty() {
            change(app, |job| {
                for line in lines {
                    shared.log(&line);
                    job.line(line);
                }
            });
        }
        match status {
            Ok(Some(exit)) if exit.success() => return Ok(()),
            // get_ffmpeg.py distinguishes connection failures from rejected files.
            Ok(Some(exit)) if confirm && exit.code() == Some(3) => return Err(End::Unreachable),
            Ok(Some(exit)) => return Err(End::Failed(format!("The installer ended with {exit}."))),
            Err(e) => break End::from(e),
            Ok(None) => {}
        }
        // After confirmation let the script's bounded folder swap finish or roll back.
        if !confirm || child.stdin.is_some() {
            if stopped(shared) {
                break End::Cancel;
            }
            if paused(shared) {
                break End::Pause;
            }
            if Instant::now() >= deadline {
                break End::Failed("The installer took too long.".into());
            }
        }
        thread::sleep(Duration::from_millis(120));
    };
    let _ = child.kill();
    let _ = child.wait();
    Err(reason)
}

fn check_card(
    app: &AppHandle,
    shared: &Shared,
    version: &str,
    step: Invocation,
) -> Result<(), End> {
    {
        let mut parts = lock(&shared.parts.parts);
        let job = parts.job.as_mut().ok_or(End::Cancel)?;
        if !job.check("Checking NVIDIA support with a small model.") {
            return Err(if job.cancel { End::Cancel } else { End::Pause });
        }
        send(app, &parts);
    }
    run(app, shared, shared.engines.graphics_env(version, step), 90)?;
    publish(shared)
}

fn prepare(app: &AppHandle, shared: &Shared, bundle: &Bundle, part: Part) -> Result<(), End> {
    let engines = &shared.engines;
    let version = &bundle.version;
    let marker = engines.graphics(version);
    match part {
        Part::Processor => {
            publish(shared)?;
            engines.mark_graphics(
                bundle,
                if marker == "cuda" {
                    "disabled"
                } else {
                    "skipped"
                },
            )?;
        }
        Part::Nvidia if marker == "disabled" => {
            check_card(
                app,
                shared,
                version,
                shared.outside(engines.graphics_check(version)),
            )?;
            engines.mark_graphics(bundle, "cuda")?;
        }
        Part::Nvidia => {
            let mut result = Ok(());
            engines.install_graphics(
                bundle,
                std::env::consts::OS,
                &shared.resources,
                &shared.uv,
                |step| {
                    let check = step.program == engines.python(version);
                    let step = shared.outside(step);
                    result = if check {
                        check_card(app, shared, version, step)
                    } else {
                        run(app, shared, step, 3600)
                    };
                    result.is_ok() && !stopped(shared)
                },
            );
            result?;
            if engines.graphics(version) != "cuda" {
                return Err(End::Failed(
                    "The checked NVIDIA files could not be saved.".into(),
                ));
            }
        }
        Part::Ffmpeg => {
            // The user may have installed their own copy since discovery or Pause.
            if !needs_ffmpeg(shared) {
                return publish(shared);
            }
            let step = engines.ffmpeg_step(bundle, &shared.resources);
            let scratch = engines.ffmpeg_folder().with_extension("partial");
            fs::create_dir_all(&scratch)?;
            let result = run(
                app,
                shared,
                shared.outside(step.invocation.arg("--scratch").arg(&scratch)),
                3600,
            );
            let _ = fs::remove_dir_all(scratch);
            result?;
        }
        Part::Extras => {
            let step = engines
                .extras_step(bundle, &shared.resources, &shared.uv)
                .ok_or_else(|| End::Failed("This version has no extra tools.".into()))?;
            let dest = engines.extras(version);
            let temp = dest.with_extension("partial");
            if temp.exists() {
                fs::remove_dir_all(&temp)?;
            }
            let result = run(app, shared, shared.outside(step.invocation), 1800).and_then(|()| {
                let scripts = temp.join(if cfg!(windows) { "Scripts" } else { "bin" });
                if find_program("auto-editor", scripts.as_os_str()).is_none() {
                    return Err(End::Failed(
                        "The extra tools are missing from this package.".into(),
                    ));
                }
                publish(shared)?;
                if dest.exists() {
                    fs::remove_dir_all(&dest)?;
                }
                fs::rename(&temp, dest)?;
                Ok(())
            });
            let _ = fs::remove_dir_all(temp);
            result?;
        }
    }
    Ok(())
}

fn install(app: &AppHandle, shared: &Shared, bundle: &Bundle, part: Part) {
    let marker = || shared.engines.graphics(&bundle.version);
    let restart = part != Part::Processor || marker() == "cuda";
    let result = loop {
        if stopped(shared) {
            break Err(End::Cancel);
        }
        if paused(shared) {
            thread::sleep(Duration::from_millis(150));
            continue;
        }
        match prepare(app, shared, bundle, part) {
            Err(End::Pause) => continue,
            result => break result,
        }
    };
    if let Err(reason) = result {
        let mut parts = lock(&shared.parts.parts);
        if part == Part::Nvidia {
            if matches!(reason, End::Cancel) && marker() == "refresh" {
                let _ = shared.engines.mark_graphics(bundle, "skipped");
            }
            parts.nvidia = Nvidia::from_marker(&marker(), parts.mb);
        }
        if let Some(job) = parts.job.as_mut() {
            if job.cancel || matches!(reason, End::Cancel) {
                job.say(Phase::Cancelled, "The installation was cancelled.");
            } else if matches!(reason, End::Unreachable) {
                job.log.clear(); // The details are already in the app log.
                job.say(
                    Phase::Failed,
                    "Rushes could not reach the FFmpeg download server.",
                );
            } else if let End::Failed(why) = reason {
                job.line(why);
                job.say(Phase::Failed, if part == Part::Nvidia {
                    "NVIDIA support could not be installed. Editing can continue on the processor."
                } else {
                    "The installation did not finish. You can try again."
                });
            }
        }
        return send(app, &parts);
    }
    // A runtime or executable may already be cached in the running process.
    // Keep the page on screen while its engine changes, and return to its route.
    if restart {
        change(app, |j| {
            j.say(
                Phase::Waiting,
                "Ready to use when the current work finishes.",
            )
        });
        loop {
            if current(shared).is_none() {
                // A pending app update took over. Its next launch reads the checked marker.
                break;
            }
            if !app.state::<Updates>().installing.load(Ordering::SeqCst) && shared.is_idle() {
                if let Ok(_one) = shared.starting.try_lock() {
                    if shared.ready().is_some()
                        && current(shared).is_some()
                        && !app.state::<Updates>().installing.load(Ordering::SeqCst)
                        && shared.close_to_work().is_some_and(Work::is_none)
                    {
                        *lock(&shared.route) = window::current_route(app);
                        shared.stop_engine();
                        boot::start(app, shared);
                        if shared.ready().is_none() {
                            window::show_start_page(app);
                        }
                        break;
                    }
                }
            }
            thread::sleep(Duration::from_secs(1));
        }
    }
    let mut parts = lock(&shared.parts.parts);
    parts.nvidia = Nvidia::from_marker(&marker(), parts.mb);
    if part == Part::Ffmpeg {
        parts.ffmpeg = false;
        if lock(&shared.state).without_ffmpeg {
            shared.change(|s| s.without_ffmpeg = false);
        }
    }
    if part == Part::Extras {
        parts.extras = false;
    }
    let failed = part == Part::Nvidia && parts.nvidia != Nvidia::Installed;
    if let Some(job) = parts.job.as_mut() {
        if failed {
            job.say(
                Phase::Failed,
                "NVIDIA support did not start. Rushes is using the processor.",
            );
        } else {
            job.say(
                Phase::Done,
                match part {
                    Part::Nvidia => "NVIDIA support is ready.",
                    Part::Processor => "Rushes is using the processor.",
                    Part::Ffmpeg => "FFmpeg is ready to read and write video.",
                    Part::Extras => "The extra tools are ready.",
                },
            );
        }
    }
    if current(shared).is_some() {
        send(app, &parts);
    }
}
