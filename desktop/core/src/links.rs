//! `rushes://` links.
//!
//! Any web page can open one, so a link only ever goes to a page of the studio. It cannot name a file or folder, start
//! or change anything, and what it names is checked the way the engine checks names (`safe_name` in
//! `src/rushes/serve/guard.py`).
//!
//! ```text
//! rushes://new                                  a new project
//! rushes://settings, rushes://setup
//! rushes://take/<project>[/<profile>[/<page>]]  page: run, review or outputs
//! ```

use crate::http::segment;

pub const SCHEME: &str = "rushes";
const DEFAULT_PROFILE: &str = "talking-head";

/// The studio route (the part after `#`) a link goes to. `None` for anything that is not exactly one of the above;
/// `rushes://` alone just brings the window to the front, as the empty route.
pub fn route(link: &str) -> Option<String> {
    let (scheme, rest) = link.split_once(':')?;
    if !scheme.eq_ignore_ascii_case(SCHEME) {
        return None;
    }
    let path = rest.split(['?', '#']).next()?.trim_matches('/');
    if path.is_empty() {
        return Some(String::new());
    }
    let parts: Vec<String> = path.split('/').map(decode).collect::<Option<_>>()?;
    let parts: Vec<&str> = parts.iter().map(String::as_str).collect();
    match parts.as_slice() {
        ["new"] => Some("/new".into()),
        ["settings"] => Some("/settings".into()),
        ["setup"] => Some("/setup".into()),
        ["take", take] => take_route(take, DEFAULT_PROFILE, "run"),
        ["take", take, profile] => take_route(take, profile, "run"),
        ["take", take, profile, page @ ("run" | "review" | "outputs")] => {
            take_route(take, profile, page)
        }
        _ => None,
    }
}

/// The route of a project's page, when both names are ones the engine would take.
pub fn take_route(take: &str, profile: &str, page: &str) -> Option<String> {
    (safe_name(take, true) && safe_name(profile, false) && !profile.contains('.'))
        .then(|| format!("/take/{}/{}/{page}", segment(take), segment(profile)))
}

/// `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, for a project also with spaces.
pub fn safe_name(name: &str, spaces: bool) -> bool {
    let inner =
        |c: char| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-') || (spaces && c == ' ');
    name.len() <= 128
        && name.starts_with(|c: char| c.is_ascii_alphanumeric())
        && name.chars().all(inner)
}

/// A percent-encoded part of a URL as text.
pub fn decode(part: &str) -> Option<String> {
    let mut bytes = Vec::new();
    let mut rest = part.bytes();
    while let Some(b) = rest.next() {
        if b == b'%' {
            let hex = [rest.next()?, rest.next()?];
            bytes.push(u8::from_str_radix(std::str::from_utf8(&hex).ok()?, 16).ok()?);
        } else {
            bytes.push(b);
        }
    }
    String::from_utf8(bytes).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn links_go_to_pages() {
        let to = |link: &str| route(link).unwrap();
        assert_eq!(to("rushes://new"), "/new");
        assert_eq!(to("rushes://settings/"), "/settings");
        assert_eq!(to("RUSHES:setup"), "/setup");
        assert_eq!(
            to("rushes://take/Team%20demo"),
            "/take/Team%20demo/talking-head/run"
        );
        assert_eq!(to("rushes://take/a/vlog/review?x=1"), "/take/a/vlog/review");
        assert_eq!(to("rushes://"), "");
    }

    #[test]
    fn a_link_can_name_nothing_else() {
        for link in [
            "https://example.com/new",
            "rushes://open?path=/etc",
            "rushes://open/etc",
            "rushes://take/..",
            "rushes://take/%2e%2e%2fsecret",
            "rushes://take/a%2Fb",
            "rushes://take/a/b/run/extra",
            "rushes://take/a/b/delete",
            "rushes://take/a/%zz",
            "rushes://take/a/x');alert(1)//",
            "new",
        ] {
            assert_eq!(route(link), None, "{link}");
        }
    }

    #[test]
    fn names_follow_the_engines_rule() {
        assert!(safe_name("Team demo 2", true) && !safe_name("Team demo 2", false));
        assert!(!safe_name("", true) && !safe_name(".hidden", true) && !safe_name("_rushes", true));
        assert!(safe_name(&"a".repeat(128), false) && !safe_name(&"a".repeat(129), false));
    }
}
