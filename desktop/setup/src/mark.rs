//! The Rushes icon, the r with its ring, read from the brand's own SVG when this is built, so there is no second drawing of it.

const SVG: &str = include_str!("../../../docs/assets/brand/rushes-ring-white.svg");

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Step {
    Move(f32, f32),
    Line(f32, f32),
    Curve([f32; 6]),
}

/// The canvas of the mark, which includes its clear space.
pub const CANVAS: f32 = 512.0;

/// The figures of the drawing, one after the other. scripts/build_brand.py reads the same file: absolute M, L, C and Z.
pub fn steps() -> Vec<Step> {
    let path = SVG.split(" d=\"").nth(1).and_then(|s| s.split('"').next());
    let mut out = Vec::new();
    let mut letter = ' ';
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
        if !n.is_empty() {
            out.push(match (letter, n.as_slice()) {
                ('M', [x, y]) => Step::Move(*x, *y),
                ('L', [x, y]) => Step::Line(*x, *y),
                ('C', [a, b, c, d, e, f]) => Step::Curve([*a, *b, *c, *d, *e, *f]),
                _ => return Vec::new(), // another kind of path: no mark is better than a wrong one, and the test says so
            });
        }
        letter = part.chars().last().unwrap_or(' ');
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
        let figures = steps.iter().filter(|s| matches!(s, Step::Move(..)));
        assert_eq!(figures.count(), 2, "the r and its ring");
    }
}
