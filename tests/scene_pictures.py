"""An image service for the made-scene tests: flat things on a flat ground, drawn as the prompt asks."""

import numpy as np
from PIL import Image, ImageDraw

from rushes.generate import Capability, Limits, Provider, ProviderKind
from rushes.generate.providers import Generated

GROUND = (190, 200, 212)


def picture(prompt: str, size: tuple[int, int] = (1536, 1536)) -> Image.Image:
    img = Image.new("RGB", size, GROUND)
    d = ImageDraw.Draw(img)
    w, h = size
    if prompt.startswith("Four"):
        spots = [(0.27, 0.27, 0.11), (0.73, 0.27, 0.10), (0.27, 0.73, 0.12), (0.73, 0.73, 0.09)]
        for k, (x, y, r) in enumerate(spots):
            d.ellipse([w * (x - r), h * (y - 0.8 * r), w * (x + r), h * (y + 0.8 * r)], fill=(150 + 12 * k, 30, 40))
    elif "from a little above" in prompt:
        d.rectangle([w * 0.2, h * 0.35, w * 0.8, h * 0.75], fill=(30, 90, 60))
    else:
        d.rectangle([w * 0.47, h * 0.5, w * 0.53, h * 0.9], fill=(90, 50, 30))
        d.ellipse([w * 0.2, h * 0.1, w * 0.8, h * 0.65], fill=(40, 100, 50))
    return img


class Service(Provider):
    name = "scene-test"
    kind = ProviderKind.LOCAL
    capabilities = frozenset({Capability.IMAGE})
    limits = Limits(max_refs=1)
    quality_rank = 999

    def __init__(self, bad=lambda prompt, n: False):
        self.bad = bad  # whether try ``n`` at this prompt goes wrong
        self.prompts, self.refs, self.tries = [], [], {}

    def available(self, settings=None):
        return True

    def generate(self, request):
        self.prompts.append(request.prompt)
        self.refs.append(request.refs)
        what = request.prompt.split("Style:")[0][-2000:]
        start = what[min(i for i in (what.find("Four loose"), what.find("One single")) if i >= 0) :]
        thing = start.split(",")[0]
        self.tries[thing] = self.tries.get(thing, 0) + 1
        img = picture(start, request.size)
        if self.bad(thing, self.tries[thing]):
            ImageDraw.Draw(img).rectangle([0, 0, 40, request.size[1]], fill=(20, 20, 20))
        request.output.parent.mkdir(parents=True, exist_ok=True)
        img.save(request.output)
        return Generated(request.output, "painter-1")


def art(needs, style_prompt=lambda n: "Four" if n.many else ("from a little above" if n.takes else "")):
    """The pictures of ``needs`` as arrays, without a service."""
    return {n.id: np.asarray(picture(style_prompt(n))) for n in needs}
