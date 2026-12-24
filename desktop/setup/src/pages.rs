//! What each window of the installer says and which buttons it has. No Windows in here, so every page is tested.

/// What this run of the installer is for.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Job {
    Install,
    /// Another version is there, the setup program's too.
    Update {
        from: String,
    },
    /// A newer version is there.
    GoBack {
        from: String,
    },
    /// This version is there: repair or remove?
    Choose,
    Repair,
    Remove,
}

#[derive(Clone, Debug)]
pub struct Facts {
    pub job: Job,
    /// As people know it: 0.4.0-beta.1.
    pub version: String,
    pub folder: String,
    /// Install a shortcut on the desktop. Not asked when a version is there: that one's answer stays.
    pub desktop: bool,
    /// Where the projects are, when the app has said so.
    pub projects: Option<String>,
    /// The size of what the app has downloaded and saved, once it is counted.
    pub data: Option<u64>,
    /// Remove that too.
    pub remove_data: bool,
    /// The file a repair copies from is still there.
    pub can_repair: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Page {
    Start,
    Options,
    Licence,
    /// Rushes is open and has to close first.
    Running,
    Working,
    /// Windows Installer cannot go on by itself.
    Problem(String),
    Done,
    Failed(String),
    /// Stopped by the person.
    Stopped,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Act {
    /// Do the job.
    Go,
    ChooseRepair,
    ChooseRemove,
    /// Open the page to download from.
    Download,
    Options,
    Folder,
    Licence,
    Back,
    CloseRushes,
    Stop,
    Retry,
    OpenRushes,
    Leave,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Check {
    Desktop,
    RemoveData,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct View {
    pub title: String,
    pub text: String,
    /// One quiet line under the strip.
    pub note: String,
    /// The one to press, the way out, and one that is not in the way (on the left).
    pub main: Option<(&'static str, Act)>,
    pub other: Option<(&'static str, Act)>,
    pub side: Option<(&'static str, Act)>,
    pub check: Option<(String, Check)>,
    pub folder: Option<String>,
    pub licence: bool,
    /// The strip shows how far it is.
    pub bar: bool,
}

/// 1.8 GB, 420 MB.
pub fn size(bytes: u64) -> String {
    let mb = bytes as f64 / 1e6;
    if mb >= 1000.0 {
        format!("{:.1} GB", mb / 1000.0)
    } else {
        format!("{:.0} MB", mb.max(1.0))
    }
}

pub fn view(page: &Page, facts: &Facts) -> View {
    let v = View::default();
    let version = &facts.version;
    match page {
        Page::Start => start(facts),
        Page::Options => View {
            title: "Options".into(),
            text: "Rushes is installed for you only, so it needs no administrator.".into(),
            folder: Some(facts.folder.clone()),
            check: Some(("Put Rushes on the desktop".into(), Check::Desktop)),
            main: Some(("Done", Act::Back)),
            side: Some(("Read the licence", Act::Licence)),
            ..v
        },
        Page::Licence => View {
            title: "Licence".into(),
            licence: true,
            main: Some(("Back", Act::Options)),
            ..v
        },
        Page::Running => View {
            title: "Rushes is open".into(),
            text: "It has to close first. An edit that is going stops. What is finished is kept, and the next run \
                   goes on from there."
                .into(),
            main: Some(("Close Rushes", Act::CloseRushes)),
            other: Some(("Cancel", Act::Leave)),
            ..v
        },
        Page::Working => View {
            title: match &facts.job {
                Job::Install | Job::Choose => "Installing Rushes".into(),
                Job::Update { .. } => format!("Updating to {version}"),
                Job::GoBack { .. } => format!("Going back to {version}"),
                Job::Repair => "Repairing Rushes".into(),
                Job::Remove => "Removing Rushes".into(),
            },
            note: "Getting ready".into(),
            bar: true,
            other: Some(("Cancel", Act::Stop)),
            ..v
        },
        Page::Problem(what) => View {
            title: "Something is in the way".into(),
            text: what.clone(),
            main: Some(("Try again", Act::Retry)),
            other: Some(("Cancel", Act::Stop)),
            ..v
        },
        Page::Done => done(facts),
        Page::Failed(why) => View {
            title: match facts.job {
                Job::Install | Job::Choose => "Rushes was not installed",
                Job::Update { .. } => "The update was not installed",
                Job::GoBack { .. } => "Going back did not work",
                Job::Repair => "Rushes was not repaired",
                Job::Remove => "Rushes was not removed",
            }
            .into(),
            text: format!("{why}\n{}", unchanged(&facts.job)),
            ..leave(facts)
        },
        Page::Stopped => View {
            title: "Stopped".into(),
            text: unchanged(&facts.job).into(),
            ..leave(facts)
        },
    }
}

fn unchanged(job: &Job) -> &'static str {
    match job {
        Job::Install | Job::Choose => "Nothing was changed on this computer.",
        Job::Update { .. } | Job::GoBack { .. } => "The version you had is still there.",
        Job::Repair | Job::Remove => "Rushes is still there as it was.",
    }
}

/// The buttons after it did not work: a version that is still there can be opened.
fn leave(facts: &Facts) -> View {
    match facts.job {
        Job::Update { .. } | Job::GoBack { .. } => View {
            main: Some(("Open Rushes", Act::OpenRushes)),
            other: Some(("Close", Act::Leave)),
            ..View::default()
        },
        _ => View {
            main: Some(("Close", Act::Leave)),
            ..View::default()
        },
    }
}

fn start(facts: &Facts) -> View {
    let v = View {
        other: Some(("Cancel", Act::Leave)),
        ..View::default()
    };
    let version = &facts.version;
    match &facts.job {
        Job::Install => View {
            title: "Install Rushes".into(),
            text: "The open-source video editor that runs AI on your own computer. You steer every edit, or let it \
                   run hands-off."
                .into(),
            note: format!("{version}. The first start downloads the engine, about 2 GB."),
            main: Some(("Install", Act::Go)),
            side: Some(("Options", Act::Options)),
            ..v
        },
        Job::Update { from } => View {
            title: if from == version {
                "Install Rushes again".into()
            } else {
                format!("Update to {version}")
            },
            text: format!("You have {from}. Your projects, settings and models stay."),
            main: Some((if from == version { "Install" } else { "Update" }, Act::Go)),
            ..v
        },
        Job::GoBack { from } => View {
            title: format!("Go back to {version}?"),
            text: format!("You have {from}, which is newer. Your projects, settings and models stay."),
            main: Some(("Go back", Act::Go)),
            ..v
        },
        Job::Choose | Job::Repair => View {
            title: "Rushes is installed".into(),
            text: if facts.can_repair {
                "Repair it when files are damaged or missing. Your projects, settings and models stay.".into()
            } else {
                "To repair it, install the newest version over it. Your projects, settings and models stay.".into()
            },
            note: version.clone(),
            main: Some(if facts.can_repair {
                ("Repair", Act::ChooseRepair)
            } else {
                ("Get the newest version", Act::Download)
            }),
            side: Some(("Remove Rushes", Act::ChooseRemove)),
            ..v
        },
        Job::Remove => View {
            title: "Remove Rushes?".into(),
            text: match &facts.projects {
                Some(folder) => format!("Your projects stay, in {folder}."),
                None => "Your projects stay in the folders you chose.".into(),
            },
            check: Some((
                match facts.data {
                    Some(bytes) => format!(
                        "Also remove the engine, the models and the settings ({})",
                        size(bytes)
                    ),
                    None => "Also remove the engine, the models and the settings".into(),
                },
                Check::RemoveData,
            )),
            main: Some(("Remove", Act::Go)),
            ..v
        },
    }
}

fn done(facts: &Facts) -> View {
    let version = &facts.version;
    let open = View {
        main: Some(("Open Rushes", Act::OpenRushes)),
        other: Some(("Close", Act::Leave)),
        ..View::default()
    };
    match &facts.job {
        Job::Install | Job::Choose => View {
            title: "Rushes is ready".into(),
            text: "You find it in the Start menu. The first start gets the engine and shows how far it is.".into(),
            ..open
        },
        Job::Update { .. } => View {
            title: "Rushes is up to date".into(),
            text: format!("This is {version}."),
            ..open
        },
        Job::GoBack { .. } => View {
            title: format!("You are back on {version}"),
            text: "Everything else stayed as it was.".into(),
            ..open
        },
        Job::Repair => View {
            title: "Rushes is repaired".into(),
            text: "Every file is there again.".into(),
            ..open
        },
        Job::Remove => View {
            title: "Rushes is removed".into(),
            text: match (&facts.projects, facts.remove_data) {
                (Some(folder), true) => format!("Your projects are still in {folder}."),
                (None, true) => "Your projects are still where they were.".into(),
                (_, false) => "Your projects, the engine, the models and the settings are still there. Install \
                               Rushes again and it goes on where you stopped."
                    .into(),
            },
            main: Some(("Close", Act::Leave)),
            ..View::default()
        },
    }
}

/// An error of Windows Installer in words that help. `code` is its number, `text` what it says itself.
pub fn problem(code: i32, text: &str) -> String {
    let own = text.trim();
    match code {
        1303 | 1310 | 1321 | 1925 => format!("Windows does not let Rushes write there. {own}"),
        1306 => format!("Another program uses a file that has to change. {own}"),
        1307 | 1601 => "There is not enough free space on this drive.".into(),
        1500 | 1618 => "Another installation is going. Let it finish, then try again.".into(),
        1625 | 1643 => {
            "This computer's rules do not allow it. Ask the person who looks after the computer.".into()
        }
        1706 | 1316 => "The file Rushes was installed from is gone. Download it again and open it.".into(),
        1720..=1723 if own.contains("WebView2") => {
            "WebView2 from Microsoft, which shows the window, could not be downloaded. Check the internet connection \
             and try again."
                .into()
        }
        _ if own.is_empty() => format!("Windows Installer stopped with error {code}."),
        _ => own.into(),
    }
}

/// The errors of Windows Installer that another program causes by holding a file: they can go away by themselves.
pub fn may_be_held(code: i32) -> bool {
    matches!(code, 1303 | 1304 | 1306 | 1310 | 1321)
}

/// Compare the first three numbers, as Windows Installer does.
pub fn newer(there: &str, this: &str) -> bool {
    let parts = |v: &str| -> Vec<u32> {
        let mut n: Vec<u32> = v
            .split('.')
            .map(|x| x.parse().unwrap_or(0))
            .take(3)
            .collect();
        n.resize(3, 0);
        n
    };
    parts(there) > parts(this)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn facts(job: Job) -> Facts {
        Facts {
            job,
            version: "0.4.0-beta.2".into(),
            folder: r"D:\Programs\Rushes".into(),
            desktop: true,
            projects: Some(r"D:\Videos\Rushes".into()),
            data: Some(3_100_000_000),
            remove_data: false,
            can_repair: true,
        }
    }

    fn jobs() -> Vec<Job> {
        let from = || "0.4.0-beta.1".to_string();
        vec![
            Job::Install,
            Job::Update { from: from() },
            Job::GoBack { from: from() },
            Job::Choose,
            Job::Repair,
            Job::Remove,
        ]
    }

    fn every_page() -> Vec<Page> {
        vec![
            Page::Start,
            Page::Options,
            Page::Licence,
            Page::Running,
            Page::Working,
            Page::Problem("A file is in use.".into()),
            Page::Done,
            Page::Failed("The disk is full.".into()),
            Page::Stopped,
        ]
    }

    #[test]
    fn every_page_says_something_fits_and_has_a_way_out() {
        for job in jobs() {
            for page in every_page() {
                let v = view(&page, &facts(job.clone()));
                assert!(
                    !v.title.is_empty() && v.title.len() <= 34,
                    "{page:?}: {}",
                    v.title
                );
                assert!(v.text.len() <= 175, "{page:?}: {} letters", v.text.len());
                assert!(v.main.is_some() || v.other.is_some(), "{page:?}");
                assert!(
                    !v.text.contains("  ") && !v.text.contains('!'),
                    "{}",
                    v.text
                );
                assert_eq!(v.bar, page == Page::Working);
                assert!(
                    !v.licence || v.text.is_empty(),
                    "the licence takes the text's place"
                );
            }
        }
    }

    #[test]
    fn a_first_install_is_one_button() {
        let v = view(&Page::Start, &facts(Job::Install));
        assert_eq!(v.main, Some(("Install", Act::Go)));
        assert!(v.check.is_none() && v.folder.is_none() && !v.licence);
        assert!(v.note.starts_with("0.4.0-beta.2"));
    }

    #[test]
    fn only_a_held_file_is_worth_trying_again() {
        assert!(may_be_held(1306) && may_be_held(1310));
        for code in [1301, 1307, 1601, 1602, 1603, 1618, 1706] {
            assert!(!may_be_held(code), "{code}");
        }
    }

    #[test]
    fn removing_says_what_stays_and_offers_the_rest() {
        let v = view(&Page::Start, &facts(Job::Remove));
        assert!(v.text.contains(r"Your projects stay, in D:\Videos\Rushes"));
        let (label, what) = v.check.unwrap();
        assert_eq!(what, Check::RemoveData);
        assert!(label.ends_with("(3.1 GB)"), "{label}");
        assert!(
            !facts(Job::Remove).remove_data,
            "nobody loses it without asking for it"
        );
    }

    #[test]
    fn a_failed_update_offers_the_version_that_is_still_there() {
        let from = "0.4.0-beta.1".to_string();
        let v = view(&Page::Failed("Why.".into()), &facts(Job::Update { from }));
        assert_eq!(v.main, Some(("Open Rushes", Act::OpenRushes)));
        let v = view(&Page::Failed("Why.".into()), &facts(Job::Install));
        assert_eq!(v.main, Some(("Close", Act::Leave)));
    }

    #[test]
    fn without_the_file_a_repair_is_not_offered() {
        let mut f = facts(Job::Choose);
        assert_eq!(
            view(&Page::Start, &f).main,
            Some(("Repair", Act::ChooseRepair))
        );
        f.can_repair = false;
        assert_eq!(view(&Page::Start, &f).main.unwrap().1, Act::Download);
    }

    #[test]
    fn versions_compare_as_windows_installer_compares_them() {
        assert!(newer("0.4.301", "0.4.300"));
        assert!(newer("0.5.1", "0.4.999"));
        assert!(!newer("0.4.301.7", "0.4.301.2"));
        assert!(!newer("0.4.301", "0.4.301"));
        assert!(newer("0.10.0", "0.9.9"));
    }

    #[test]
    fn known_errors_say_what_to_do() {
        assert!(problem(1618, "x").contains("Let it finish"));
        assert!(problem(1722, "MicrosoftEdgeWebview2Setup... WebView2").contains("internet"));
        assert_eq!(problem(1722, " Its own words. "), "Its own words.");
        assert!(problem(2999, "").contains("2999"));
        assert_eq!(size(420_000_000), "420 MB");
        assert_eq!(size(0), "1 MB");
    }
}
