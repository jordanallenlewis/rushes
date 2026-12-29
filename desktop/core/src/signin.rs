//! Watch only the attempt the studio started. The window can be asleep in the tray.

pub const WATCH: &str = "/desktop/watch-signin";
pub const STATUS: &str = "/api/hub?signin=1";

#[derive(PartialEq, Debug)]
pub enum Next {
    Wait,
    Show,
    Stop,
}

pub fn next(body: &str, attempt: &mut String) -> Next {
    let Ok(reply) = serde_json::from_str::<serde_json::Value>(body) else {
        return Next::Stop;
    };
    let signin = &reply["data"]["signin"];
    let Some(id) = signin["attempt"].as_str().filter(|s| !s.is_empty()) else {
        return Next::Stop;
    };
    if attempt.is_empty() {
        id.clone_into(attempt);
    } else if attempt != id {
        return Next::Stop;
    }
    match signin["state"].as_str() {
        Some("waiting") => Next::Wait,
        Some("confirm" | "done") => Next::Show,
        _ => Next::Stop,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn restore_only_for_the_pending_attempt() {
        let mut id = String::new();
        let answer = |state: &str| {
            serde_json::json!({"data":{"signin":{"attempt":"one","state":state}}}).to_string()
        };
        assert_eq!(next(&answer("waiting"), &mut id), Next::Wait);
        assert_eq!(next(&answer("confirm"), &mut id), Next::Show);
        assert_eq!(next(&answer("done"), &mut id), Next::Show);
        assert_eq!(next(&answer("failed"), &mut id), Next::Stop);
        assert_eq!(next("{}", &mut id), Next::Stop);
        assert_eq!(next(&answer("done"), &mut "other".into()), Next::Stop);
    }
}
