//! Shows one window of the installer without installing anything, to look at it (scripts/desktop_msi.py pictures).
//!
//!   windows RESOURCES NAME [SCALE] [contrast]
//!
//! RESOURCES has Inter-400.ttf, Inter-500.ttf, Inter-700.ttf and Rushes.ico. The window stays until it is closed.

#[cfg(not(windows))]
fn main() {
    eprintln!("The windows of the installer need Windows (or Wine).");
}

#[cfg(windows)]
fn main() {
    use rushes_setup::pages::{Facts, Job, Page};
    use rushes_setup::window::{Answer, Look, Ui};

    let args: Vec<String> = std::env::args().skip(1).collect();
    let from = || "0.4.0-beta.1".to_string();
    let install = Job::Install;
    let (job, page, share) = match args[1].as_str() {
        "install" => (install, Page::Start, 0.0),
        "options" => (install, Page::Options, 0.0),
        "licence" => (install, Page::Licence, 0.0),
        "installing" => (install, Page::Working, 0.46),
        "installed" => (install, Page::Done, 0.0),
        "failed" => {
            let why = "Another installation is going. Let it finish, then try again.";
            (install, Page::Failed(why.into()), 0.0)
        }
        "update" => (Job::Update { from: from() }, Page::Start, 0.0),
        "running" => (Job::Update { from: from() }, Page::Running, 0.0),
        "updating" => (Job::Update { from: from() }, Page::Working, 0.72),
        "goback" => (
            Job::GoBack {
                from: "0.4.0".into(),
            },
            Page::Start,
            0.0,
        ),
        "choose" => (Job::Choose, Page::Start, 0.0),
        "repairing" => (Job::Repair, Page::Working, 0.3),
        "remove" => (Job::Remove, Page::Start, 0.0),
        "removing" => (Job::Remove, Page::Working, 0.6),
        "removed" => (Job::Remove, Page::Done, 0.0),
        other => panic!("no window {other}"),
    };
    let facts = Facts {
        job,
        version: "0.4.0-beta.2".into(),
        folder: r"C:\Users\Sam\AppData\Local\Programs\Rushes".into(),
        desktop: true,
        projects: Some(r"C:\Users\Sam\Videos\Rushes".into()),
        data: Some(3_100_000_000),
        remove_data: false,
        can_repair: true,
    };
    let look = Look {
        scale: args.get(2).map(|s| s.parse().expect("a number")),
        high_contrast: args.iter().any(|a| a == "contrast"),
    };
    let ui = Ui::open(page, facts, args[0].clone().into(), look).expect("a window");
    if share > 0.0 {
        ui.progress(share, Some("Copying files"));
    }
    while ui.answer() != Answer::Leave {}
}
