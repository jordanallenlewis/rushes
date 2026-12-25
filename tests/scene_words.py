"""Words with times for the drawn-scene tests: unlike subjects, none of them known to the code under test."""

from rushes.scenes.say import Word, ends, stops

TEXTS = {
    "tree": "A single oak tree makes ten thousand acorns a year. Only one of those acorns becomes a new tree.",
    "ship": "The container ship leaves Shanghai, passes Singapore and reaches Rotterdam after thirty days.",
    "solar": "In 2010, solar was four percent. In 2018 it was seventeen percent. By 2025 it hit sixty two percent.",
    "coffee": "One coffee tree gives about two thousand cherries, and each cherry holds two beans.",
    "storm": "The storm crossed Miami, hit Havana and reached Mexico City in three days.",
    "sleep": "One in four adults sleeps less than six hours a night, and the phone keeps them awake.",
}
PLAIN = "So I was thinking about it and I am not really sure that it matters, but we will see how that goes from here."


def timed(text: str, start: float = 0.2) -> list[Word]:
    out, x = [], start
    for w in text.split():
        d = 0.12 + 0.045 * len(w)
        out.append(Word(round(x, 2), round(x + d, 2), w))
        x += d + 0.05 + (0.35 if stops(w) else 0.15 if ends(w) else 0)
    return out


def made(name: str, size: tuple[int, int] = (1920, 1080), fps: float = 30.0):
    from rushes.scenes import make, plan

    words = timed(TEXTS[name])
    (scene, *_) = plan.choose(words)
    return make.make(scene, words, fps, words[-1].t1 + 2, make.style_of({}), size)
