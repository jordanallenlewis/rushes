//! The Rushes mark, read from the brand's own SVG when this is built, so there is no second drawing of it.

const SVG: &str = include_str!("../../../docs/assets/brand/rushes-mark-white.svg");

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Step {
    Move(f32, f32),
    Line(f32, f32),
    Curve([f32; 6]),
}

/// The canvas of the mark, which includes its clear space.
pub const CANVAS: f32 = 512.0;

/// The mark's one path. scripts/build_brand.py writes only absolute M, L, C and a final Z.
pub fn steps() -> Vec<Step> {
    let path = SVG.split(" d=\"").nth(1).and_then(|s| s.split('"').next());
    let mut out = Vec::new();
    for part in path
        .unwrap_or_default()
        .split_inclusive(|c: char| c.is_ascii_alphabetic())
    {
        // each part ends with the letter of the next one
        let numbers = part.trim_end_matches(|c: char| c.is_ascii_alphabetic());
        let n: Vec<f32> = numbers
            .split([' ', ','])
            .filter_map(|x| x.parse().ok())
            .collect();
        if n.is_empty() {
            continue;
        }
        out.push(match (out.is_empty(), n.as_slice()) {
            (true, [x, y]) => Step::Move(*x, *y),
            (false, [x, y]) => Step::Line(*x, *y),
            (false, [a, b, c, d, e, f]) => Step::Curve([*a, *b, *c, *d, *e, *f]),
            _ => return Vec::new(), // another kind of path: no mark is better than a wrong one, and the test says so
        });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_brands_mark_is_read_whole() {
        let steps = steps();
        let letters = SVG
            .split(" d=\"")
            .nth(1)
            .and_then(|s| s.split('"').next())
            .unwrap();
        let count = letters.chars().filter(|c| "MLC".contains(*c)).count();
        assert_eq!(steps.len(), count, "{letters}");
        assert!(count > 8 && letters.ends_with('Z'));
        assert_eq!(steps[0], Step::Move(80.4, 404.1));
    }
}
