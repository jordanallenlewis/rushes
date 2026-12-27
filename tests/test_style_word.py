"""An editing style has one name for people, "style" (issue 1121): the check that keeps it so (``scripts/style_word.py``),
and the names from before, which keep working: ``rushes profile``, ``--profile``, ``--profile-path``, shared files."""

import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import cache, cli, profile_proposal, profiles
from rushes.cli import build_parser, main
from rushes.contract import RushesError, contract, contract_markdown

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("style_word", ROOT / "scripts" / "style_word.py")
W = importlib.util.module_from_spec(_spec)
sys.modules["style_word"] = W
_spec.loader.exec_module(W)


# ------------------------------------------------------------------------------------------------ the check
def found(name: str, text: str) -> list[str]:
    return [h.old for h in W.hits(name, text)]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.py", 'raise Error("the profile is missing")'),
        ("a.py", 'print(f"{n} profiles in {folder}")'),
        ("a.py", 'help="output folder (default <take>/_rushes/<profile>)"'),
        ("a.py", 'x = 1  # a comment\nfix="rushes profile list"'),
        ("a.py", 'p.add_argument("--x", help="a take\'s profile")'),
        ("a.py", '"""rushes: shows a profile."""\nprint(__doc__)'),
        ("a.svelte", "<p>Your profile</p>"),
        ("a.svelte", "{#if a}<b>x</b>{/if}<p>Your profile</p>"),
        ("a.svelte", "{#each list as x (x.id)}<i>{x.a / 2}</i>{/each} the profile"),
        ("a.svelte", '<button aria-label="Save the profile">x</button>'),
        ("a.svelte", "<button title={ok ? 'Save' : 'No profile yet'}>x</button>"),
        ("a.svelte", '<a href="#/profiles/{x}" title="A {name} profile">x</a>'),
        ("a.svelte", "<p>{n} {n === 1 ? 'profile' : 'profiles'}</p>"),
        ("a.svelte", "<p>{n > 1 ? 'profiles' : 'profile'}</p>"),
        ("a.svelte", '<Row name="Profile" /><i title="profile"></i>'),
        ("a.py", 'say(n, "profile" if n == 1 else "profiles")'),
        ("a.yml", "- title: profile\n  description: x"),
        ("a.toml", 'description = "profile"'),
        ("a.json", '{"title": "profile"}'),
        ("a.md", '<img src="x.png" title="profile">'),
        ("a.py", 'p.add_argument("x", metavar="profile")'),
        ("a.md", "Name your profile(s)."),
        ("a.py", """f"Open {'your profile' if a else 'the one'} first\""""),
        ("a.py", """f"{'my-profile' if a else 'x'}\""""),
        ("a.py", '"no such profile\\n"'),
        ("a.py", '"\\nprofile not found"'),
        ("a.ts", "if (/no profile called/.test(m)) x()"),
        ("a.json", '{"x": "The profile\\u0027s name"}'),
        ("a.svelte", "<script>const t = 'Profiles';</script>"),
        ("a.ts", "const t = `The profile ${n ? `of ${n}` : 'is a profile'}`;"),
        ("a.ts", "const a = b / 2; const t = 'my profile'; // it's"),
        ("a.html", '<img alt="a profile page">'),
        ("a.svg", "<svg><text>One profile</text></svg>"),
        ("a.rs", "fn f<'a>(x: &'a str) { warn(\"no profile here\") }"),
        ("a.md", "Start your own profile."),
        ("a.md", "```sh\nrushes run take --profile talking-head\n```"),
        ("a.md", "A file `x.rushes-profile.toml`, and a per-profile limit"),
        ("a.md", "- **Profile**: one file"),
        ("a.toml", "# the profile of this show\nx = 1"),
        ("a.toml", 'description = "a profile for talks"'),
        ("a.yml", "    label: Profile\n    id: profile"),
        ("a.yaml", 'summary: "rushes profile list"'),
        ("a.json", '{"description": "what the profile says", "profile": "x"}'),
        ("a.md", "A change of profile/preset, or a preset/profile."),
        ("a.md", "Preset/profile."),
        ("a.svelte", "<X label={'profiles'} />"),
        ("a.svelte", '<X title="{own ? `profile` : `preset`}" />'),
        ("a.svelte", "<b>{'profile'}</b>"),
        ("a.svelte", "<b>{own ? 'profile' : 'preset'}</b>"),
        ("a.svelte", "<b>{name || 'profile'}</b>"),
        ("a.sh", 'echo "no such profile"'),
        ("a.sh", "[ -f x ] || echo no such profile >&2"),
        ("a.sh", "cat <<'E'\nYour profile.\nE"),
        ("a.ps1", "Write-Host 'Your profile'"),
        ("a.md", 'Choose a "profile" for the video.'),
        ("a.md", "Choose a _profile_, __your profile__."),
        ("a.ts", "const a = { id: 'x', title: 'profile' };"),
        ("a.py", 'x = dict(label="profiles")'),
        ("a.svelte", "<script>const a = [{ id: 1, label: 'profile' }];</script>"),
        ("a.yml", "    attributes:\n      options: [Style, Profile]"),
        ("a.yml", "    attributes:\n      options: # to choose\n        - Profile"),
        ("a.yml", "    attributes:\n      options:\n        - Style\n        - Profile\n    validations: x"),
    ],
)
def test_every_kind_of_text_people_read_is_found(name, text):
    assert found(name, text), text


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.py", 'argv = ["run", take, "--profile", prof["profile"]]\nfrom .profiles import load  # the profile'),
        ("a.py", 'def f():\n    """What a profile is."""\n    return {"profile": 1, "profile_missing": 2}'),
        ("a.py", 'envelope("profile list", True)'),
        ("a.py", 'x = f"/api/profiles/{profile}/explain"'),
        ("a.py", 'old = "your profile"  # style_word: the old name'),
        ("a.svelte", '<a href="#/profiles" class="profile" data-profile={p}>{a[\'profile\']}</a><!-- the profile -->'),
        ("a.ts", "// the profile\nimport { x } from './profiles.svelte'; x.profile = 'profile';"),
        ("a.md", "[styles](docs/profiles.md), the field `profile`, `{take, profile, name}`, `data/profiles/base.toml`"),
        ("a.toml", "profile = 1\n[profile]\n"),
        ("a.yaml", "profile: {type: string}\nenum: [take, profile]\n- {name: profile, in: query}"),
        ("a.json", '{"profile": "x", "by": "profile"}'),
        ("a.py", 'x = "urn:mpeg:dash:profile:isoff-on-demand:2011 and more"'),
        ("a.md", "```toml\\n[profile]\\n```"),
        ("a.md", "The colour profile of a camera, a browser profile, a hardware profile."),
        ("a.md", "The folder `data/profile`, a/profile/b, /profile/x, profile/a.toml, https://x.y/profile"),
        ("a.svelte", "{#if kind === 'profile'}<b data-x={'profile'}>{go('profile')}{x['profile']}</b>{/if}"),
        ("a.svelte", "<X kind={'profile'} on={() => pick('profile')} />"),
        ("a.sh", '# the profile\nrushes run "$take" --profile "$profile"  # of a profile'),
        ("a.md", 'The field `"profile"`, `{"title": "profile"}`, `a_profile_b` and `_profile_`.\n\n```json\n"profile"\n```'),
        ("a.ts", "// title: 'profile'\nconst a = `label: \"profile\"`;"),
        ("a.svelte", "<script lang='ts'>\n// title: 'profile'\n</script>"),
        ("a.svelte", "<script>/* label: 'profiles' */</script>"),
        ("a.py", 'def f():\n    """Gives title="profile"."""'),
        ("a.ts", "type A = { title: 'profile' | 'preset' }; if (x.title === 'profile') go();"),
        ("a.ts", "type B = { label: 'profile'; n: 1 }\nexport interface C { label: 'profile' }"),
        ("a.svelte", '<!-- <X title="profile" /> --><p>x</p>'),
        ("a.yml", "take:\n  - profile\noptions:\n  - take\nkinds:\n  - profile"),
    ],
)
def test_names_in_code_and_other_meanings_are_left(name, text):
    assert not found(name, text), text


def test_every_text_of_this_repository_says_style():
    """What CI runs. ``--fix`` changes what this lists. It fails while WAITING holds a text: see the script's first lines."""
    r = subprocess.run([sys.executable, str(ROOT / "scripts/style_word.py")], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr


WAITS = {"ui/src/a.svelte": "<p>Open your profiles</p>"}


def test_a_text_that_waits_for_another_branch_fails_the_check_until_merging_is_over(repo, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(W, "WAITING", [("ui/src/a.svelte", "Open your profiles")])
    monkeypatch.delenv("STYLE_WORD_MERGING", raising=False)
    assert repo(WAITS) == repo(WAITS, "--fix") == (1, WAITS)
    said = capsys.readouterr().out
    assert "ui/src/a.svelte:1: [WAITING]" in said and "STYLE_WORD_MERGING=1" in said
    monkeypatch.setenv("STYLE_WORD_MERGING", "1")
    assert repo(WAITS) == repo(WAITS, "--fix") == (0, WAITS)
    assert "ui/src/a.svelte:1: [WAITING]" in capsys.readouterr().out
    assert repo(WAITS | {"docs/a.md": "Your profile."})[0] == 1  # the switch is for those texts alone
    (tmp_path / "docs/a.md").unlink()
    for value in ("0", "", "no"):
        monkeypatch.setenv("STYLE_WORD_MERGING", value)
        assert repo(WAITS) == (1, WAITS), value


def test_a_list_of_waiting_texts_that_are_gone_fails_too(repo, capsys, monkeypatch):
    monkeypatch.setattr(W, "WAITING", [("ui/src/a.svelte", "Open your profiles")])
    monkeypatch.delenv("STYLE_WORD_MERGING", raising=False)
    assert repo({"ui/src/a.svelte": "<p>Open your styles</p>"})[0] == 1
    assert "take them out" in capsys.readouterr().out


def test_ci_does_not_set_the_switch_for_merging():
    for f in (*(ROOT / ".github").rglob("*.yml"), ROOT / "scripts/check-fast.sh", ROOT / ".pre-commit-config.yaml"):
        assert W.MERGING not in f.read_text(encoding="utf-8"), f


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A small repository of its own, with the script's rules for which files are read."""
    if not shutil.which("git"):
        pytest.skip("needs git")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(W, "ROOT", tmp_path)
    monkeypatch.setattr(W, "WAITING", [])
    monkeypatch.chdir(tmp_path)

    def run(files: dict[str, str], *args: str) -> tuple[int, dict[str, str]]:
        for name, text in files.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_bytes(text.encode())
        monkeypatch.setattr(sys, "argv", ["style_word.py", *args])
        code = W.main()
        return code, {n: (tmp_path / n).read_bytes().decode() for n in files}

    return run


def test_the_check_fails_on_a_new_text_and_fix_settles_it_once(repo, capsys):
    text = {"src/rushes/new.py": 'say("your profiles: rushes profile list")\n'}
    assert repo(text)[0] == 1
    assert "src/rushes/new.py:1" in capsys.readouterr().out
    code, after = repo(text, "--fix")
    assert code == 0 and after["src/rushes/new.py"] == 'say("your styles: rushes style list")\n'
    assert repo(after, "--fix") == (0, after)  # again, as after a merge: nothing more changes


def test_a_sentence_that_says_style_already_waits_for_a_person(repo, capsys):
    text = {"docs/a.md": "A profile. A shared style is a profile.\r\n"}
    code, after = repo(text, "--fix")
    assert code == 1 and after["docs/a.md"] == "A style. A shared style is a profile.\r\n"  # line ends stay too
    assert "[says style already]" in capsys.readouterr().out
    assert repo(after, "--fix", "--all", "docs/a.md") == (0, {"docs/a.md": "A style. A shared style is a style.\r\n"})


def test_all_changes_only_the_lines_a_person_named(repo):
    text = {"docs/a.md": "`--profile`\n\n`--profile`\n", "docs/b.md": "`--profile`"}
    code, after = repo(text, "--fix", "--all", "docs/a.md:3")
    assert code == 0 and after == {"docs/a.md": "`--profile`\n\n`--style`\n", "docs/b.md": "`--profile`"}
    with pytest.raises(SystemExit):  # never everywhere at once
        repo(text, "--fix", "--all")


# What --fix cannot be sure of. The first are the ones a review planted, and the sentence of another branch.
UNSURE = [
    ("docs/reference/serve-api.yaml", "x:\n  description: One with neither decision nor profile has no part in the review.\n"),
    ("docs/reference/serve-api.yaml", "x:\n  description: The profile field, a take and profile, and any profile parameter.\n"),
    ("docs/a.md", "Run `cargo build --profile dist` first."),
    ("docs/a.md", "Run cargo build --profile dist, and rustup toolchain install stable --profile minimal."),
    ("docs/a.md", "`aws s3 cp x y --profile work`"),
    ("docs/a.md", "`rushes run take && aws s3 cp x y --profile work`"),
    ("docs/a.md", "`cargo build -p rushes --profile dist`, `cargo run -p rushes run --profile dist`"),
    ("docs/a.md", "`docker compose --profile gpu up`"),
    (
        "docs/a.md",
        "`rushes run take && mytool x --profile y`, `rushes run take&&mytool --profile y`, `rushes run take;mytool --profile y`",
    ),
    ("docs/a.md", "`rushes run take || mytool --profile y`, `rushes run take | mytool --profile y`"),
    ("docs/a.md", "`rushes worker start -- mytool --profile x`, `sudo -u rushes run --profile x`"),
    ("docs/a.md", "The microphone's profile is measured."),
    ("docs/a.md", "Record a noise print. This profile is then removed."),
    ("docs/a.md", "Open GitHub and edit your profile."),
    ("docs/a.md", "Put the link in your profile on Somewhere."),
    ("docs/a.md", "Put the link in your profile on [Somewhere](https://x.y)."),
    ("docs/a.md", "Put the link in your profile on somewhere."),
    ("docs/a.md", "Put the link in your profile on [the forum](https://x.y)."),
    ("docs/a.md", "Put the link in your profile on `x.y`, or your profile on <https://x.y>."),
    ("docs/a.md", "Put the link in your profile page."),
    ("ui/src/a.ts", "const a = [{ id: 'x', title: 'profile' }];"),
    ("ui/src/a.ts", "const t = { title: `profile` };"),
    (".github/ISSUE_TEMPLATE/a.yml", 'options: ["profile", "Other"]'),
    (".github/ISSUE_TEMPLATE/a.yaml", "options:\n  - Other\n  - 'profiles'"),
    ("ui/src/a.ts", "const tabs = [{ id: 1, label: 'profile' }];\nif (tabs[0].label === 'profile') go();"),
    ("ui/src/a.svelte", "{#each [{ label: 'profile' }] as t}{#if t.label === 'profile'}x{/if}{/each}"),
    ("ui/src/a.ts", "if (s.startsWith('<!--')) go();\nconst a = [{ title: 'profile' }];"),
    ("src/a.py", 'd = {"title": "profile", "x": 1}\n\n\ndef f(x):\n    return x["title"] == "profile"'),
    ("docs/a.md", "It is in the profile on Somewhere. The profile then shows it."),
    ("docs/a.md", "Put the link in your Somewhere profile. The profile then shows it."),
    ("docs/a.md", "Film with a flat profile. The profile keeps the bright parts."),
    ("docs/a.md", "Shoot in the camera's own profile. Your profile can stay as it is."),
    ("docs/a.md", 'Choose a "profile" for the video.'),
    ("docs/a.md", "- One\n\n      print('your profile')\n"),
    ("docs/a.md", "1. One\n\n   Text.\n\n       the profile\n"),
    ("docs/reference/serve-api.yaml", "x:\n  description: Sends the profile and take.\n"),
    ("docs/a.md", "After rushes run, use cargo with --profile dist."),
    ("docs/a.md", "The option `--profile`, also as --profile-path."),
    ("docs/a.md", "`aws x --profile <profile>`"),
    ("docs/a.md", "```sh\nrushes run take --profile vlog\ncargo build --profile dist\n```\n"),
    ("docs/a.md", "- One:\n\n  ~~~python\n  x = 'your profile'\n  ~~~\n"),
    ("docs/a.md", "So:\n\n    rushes profile list\n    # the profile\n\n"),
    ("docs/a.md", "<pre>the profile</pre>"),
    ("docs/a.md", "`print the profile`"),
    ("docs/a.md", "A microphone has a noise profile. A profile of the noise. Two noise profiles. Noise Profile."),
    ("docs/a.md", "The low-profile clip, a face in profile, a profile picture, to profile the run."),
    ("docs/a.md", "SELECT * FROM a profile WHERE x"),
    ("docs/a.md", "Rushes calls it a **profile**."),
    ("docs/a.md", "It sends takes, profiles and notes, or edits/profiles."),
    ("docs/reference/cli.md", "Your profile."),
    ("src/a.py", 'db.execute("SELECT profile, name FROM takes ORDER BY profile")'),
    ("src/a.py", 'db.execute("select name from profiles where id = 1")'),
    ("src/a.py", 'db.execute("""\nUPDATE takes\nSET a = 1\nWHERE the profile IS NULL\n""")'),
    ("src/a.py", 'OLD = "your profile"\n\n\ndef f(x):\n    return x == OLD'),
    ("src/a.py", 'OLD = (\n    "a",\n    "your profile",\n)\nif x in OLD:\n    pass'),
    ("src/a.py", 'WHY = {"a": "your profile"}\nif x == WHY["a"]:\n    pass'),
    ("ui/src/a.ts", "const OLD = 'your profile';\nif (x.why === OLD) go();"),
    ("ui/src/a.ts", "const OLD = 'your profile';\nif (why.includes(OLD)) go();"),
    ("desktop/a.rs", 'const OLD: &str = "your profile";\nif why.contains(OLD) {}'),
    ("ui/src/a.ts", "const M = new Set(['your profile']);\nif (M.has(w)) go();"),
    ("ui/src/a.ts", "if (['your profile', 'x'].includes(w)) go();"),
    ("src/a.py", 'if x.why in {"the profile"}:\n    pass'),
    ("src/a.py", 'q = ("update t " "set why = \'the profile\' where id = 1")'),
    ("src/a.py", 'x = {"Profile": 1}'),
    ("src/a.py", 'def f():\n    return {"ok": False, "why": "the profile changed"}'),
    ("docs/a.md", "Set the profile to High for old players."),
    ("ui/src/a.svelte", "<p>Any profile you made can become a style.</p>"),
    ("docs/a.md", "A profile is a style."),
    ("docs/a.md", "The probe ffprobe shows the profile, GOP and B-frames."),
    ("docs/a.md", "OBS keeps its settings in a profile."),
    ("scripts/a.sh", '[ "$log" = "the profile" ]'),
    ("scripts/a.sh", 'case "$error" in *"the profile"*) x;; esac'),
    ("scripts/a.sh", 'python3 - <<E\nif "the profile" in x: pass\nE'),
    ("ui/src/a.svelte", "<script>\nconst label = 'Your profile';\nif (x.label === label) go();\n</script>"),
    ("ui/src/a.ts", "x.title = 'Your profile';\nif (y.title === x.title) go();"),
    ("ui/src/a.svelte", "<pre>the profile</pre>"),
    ("ui/src/a.svelte", "<code>the profile</code>"),
    ("docs/a.md", "<code>the profile</code>"),
    ("src/a.py", 'raise E("x of your"\n  " profile")'),
    ("src/a.py", 'say("your " "profile")'),
    ("ui/src/a.svelte", "<b>{'profile' + s}</b>"),
    ("src/a.py", 'if x in ["a (b)", "your profile"]:\n    pass'),
    ("src/a.py", 'if why in (\n    "a",\n    "your profile",\n):\n    pass'),
    ("src/a.py", 'if x == \\\n    "Your profile":\n    pass'),
    ("src/a.py", 'match x:\n    case "a" | "your profile":\n        pass'),
    ("src/a.py", 'if ("the profile") in x:\n    pass'),
    ("src/a.py", 'fnmatch(x, "your profile*")'),
    ("src/a.py", 're.compile("a" r"the profile")'),
    ("src/a.py", 'x.get("The profile")'),
    ("src/a.py", 'y = {"the profile is gone": 1}.get(why)'),
    ("src/a.py", 'def f():\n    return "your profile"'),
    ("src/a.py", 'db.execute("SELECT x "\n  "AND the profile")'),
    ("src/a.py", 'say("```\\nthe profile\\n```")'),
    ("ui/src/a.ts", "if (x === `your profile`) go();"),
    ("ui/src/a.ts", "switch (x) { case `your profile`: go(); }"),
    ("ui/src/a.ts", "localStorage.getItem('Your profile')"),
    ("ui/src/a.ts", "type K = 'Profile' | 'Take';"),
    ("ui/src/a.svelte", "{#if why === `your profile`}x{/if}"),
    ("ui/src/a.svelte", '<option value="Profile">x</option>'),
    ("desktop/a.rs", 'match x { "your profile" => 1, "a" | "Profile" => 2, _ => 3 }'),
    ("desktop/a.rs", 'if x.eq("your profile") {}'),
    ("scripts/a.sh", 'log=$(error "the profile")'),
    ("docs/a.md", "`rushes tools run hyperfine --profile work`"),
    ("docs/a.md", "`rushes run mvn package --profile work`"),
    ("docs/a.md", "`rushes deps install bun run --profile x`"),
    ("docs/a.md", '`rushes run x --render-cmd "mvn --profile dist"`'),
    ("docs/a.md", "rushes run take # mvn --profile dist"),
    ("docs/a.md", '`sh -c "rushes run x" --profile y`'),
    ("docs/a.md", "1) ```\n   the profile\n   ```\n"),
    ("docs/a.md", "a. ~~~\n   the profile\n   ~~~\n"),
    ("docs/a.md", "Some `code\nof the profile` here, ``the profile`` there."),
    ("docs/a.md", "<script>\nconst x = 'the profile';\n</script>"),
    ("docs/a.md", "Profile your code first. Tools that profile."),
    ("docs/a.md", "Firefox keeps this in your profile."),
    ("docs/a.md", "The AWS CLI reads the profile from its folder."),
    ("docs/a.md", "The encoder's profile is Main 10."),
    ("docs/a.md", "| Field | Type |\n|---|---|\n| Profile | string |\n"),
    ("docs/a.json", '{"enum": ["Your profile"], "const": "The profile"}'),
    ("docs/a.yaml", "enum:\n  - your profile\n"),
    ("docs/a.toml", 'match = "your profile"'),
    ("src/a.py", 'x = row["Profile"]'),
    ("src/a.py", 'ENDING = ".rushes-profile.toml"'),
    ("src/a.py", 'x = f"{slug}.rushes-profile.toml"'),
    ("scripts/a.sh", 'grep "your profile" log'),
    ("scripts/a.sh", '[ "$why" = "your profile" ]'),
]


TOLD = [
    ("src/a.py", 'raise RushesError("usage", f"{name} is no profile", fix="first " + "choose your profile")'),
    (
        "src/a.py",
        'raise E(\n    "usage",\n    f"your profile {n}" if n else "your profile",\n    fix=(\n        "a"\n        "Open your profile."\n    ),\n)',
    ),
    ("src/a.py", 'p.add_argument("--x", help="your profile")'),
    ("src/a.py", 'd = {"id": 1, "message": f"your profile {x}"}'),
    ("src/a.py", 'lines += [f"the profile {x}"]'),
    ("ui/src/a.ts", "const a = { id: 'x', title: 'Your profile', hint: n ? 'a' : `Your profile` };"),
    ("docs/a.md", "Choose a _profile_, or __your profile__."),
    (
        "ui/src/a.svelte",
        "<p>Your profile</p><b title=\"Your profile\">{own ? 'Your profile' : 'x'}</b><X label={'Your profile'} />",
    ),
    ("desktop/a.rs", 'println!("your profile {}", x);'),
    ("scripts/a.sh", 'echo "Your profile"'),
    ("docs/a.json", '{"description": "Your profile."}'),
    ("docs/a.yaml", "description: Your profile.\ntext: |\n  One.\n  Your profile.\n"),
    ("docs/a.toml", 'about = "Your profile."  # the profile of this show'),
]


@pytest.mark.parametrize(("name", "text"), TOLD)
def test_fix_changes_what_a_program_tells_a_person(repo, name, text):
    code, after = repo({name: text}, "--fix")
    assert code == 0 and "profile" not in after[name].lower(), after


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("ui/src/a.svelte", "<p>x</p><!-- the profile"),
        ("ui/src/a.svelte", '<p title="your profile'),
        ("ui/src/a.html", "<p title=it's>the profile</p>"),
        ("ui/src/a.svelte", '<p title="{a">your profile</p>'),
        ("ui/src/a.svelte", "<script>/* x</script>the profile"),
        ("ui/src/a.svelte", "{/if the profile"),
        ("ui/src/a.ts", "/* the profile"),
        ("ui/src/a.ts", "if (x) /a/*b/.test(y); say('the profile')"),
        ("docs/a.md", "the profile " * 1500),
        ("ui/src/b.ts", "const a='the profile';\n" * 600),
        ("src/a.py", 'x = "the profile' + "\\\\" * 1500),
        ("ui/src/c.ts", "`${" * 1500 + "the profile"),
    ],
)
def test_no_file_stops_the_script(repo, name, text):
    """Broken or long files, too: in a program of its own, because a reader that hangs would hang these tests."""
    root = W.ROOT
    (root / name).parent.mkdir(parents=True)
    (root / name).write_text(text, encoding="utf-8")
    run = f"import sys, pathlib; sys.path.insert(0, {str(ROOT / 'scripts')!r}); import style_word as W; W.ROOT = pathlib.Path({str(root)!r}); W.WAITING = []; sys.argv = ['x', '--fix']; W.main()"
    r = subprocess.run([sys.executable, "-c", run], capture_output=True, text=True, timeout=20, cwd=root)
    assert r.returncode == 0 and " left" in r.stdout, r.stderr[-900:]


def test_the_placeholder_style_is_not_a_tag(repo):
    old = "Look in <take>/_rushes/<style>/out.\n\n## Share your profile\n\nOpen your profile.\n"
    new = 'Look in <take>/_rushes/<style>/out.\n\n<a id="share-your-profile"></a>\n\n## Share your style\n\nOpen your style.\n'
    assert repo({"docs/a.md": old}, "--fix") == (0, {"docs/a.md": new})


def test_a_long_paragraph_is_read_whole_each_time(repo):
    """Backticks before the word are counted from the start of the paragraph: a second run finds the same pairs."""
    text = {"docs/a.md": "Your profile, `a`. " * 150 + "`b` for another profile's run."}
    code, once = repo(text, "--fix")
    assert code == 0 and repo(once, "--fix") == (0, once)


def test_a_pattern_another_program_looks_for_counts_too(repo):
    text = {"src/a.py": 'raise E(f"no profile called {x}")', "src/b.py": 're.search(r"no profile called (\\w+)", why)'}
    assert repo(text, "--fix") == (1, text)


def test_a_text_another_program_looks_for_is_listed(repo, capsys):
    text = {"src/a.py": 'raise E("the profile is gone")', "ui/src/b.ts": "if (e.message === 'the profile is gone') go();"}
    assert repo(text, "--fix") == (1, text)
    assert "src/a.py:1: [another place looks" in capsys.readouterr().out


@pytest.mark.parametrize(("name", "text"), UNSURE)
def test_fix_changes_nothing_it_is_not_sure_of_and_lists_it(repo, capsys, name, text):
    assert repo({name: text}, "--fix") == (1, {name: text})
    said = capsys.readouterr().out
    assert re.search(rf"^{re.escape(name)}:(\d+:| a generated file)", said, re.M) and not re.search(r"\b0 left", said), said


def test_a_constant_that_another_file_compares_is_listed(repo, capsys):
    text = {"src/a.py": 'WHY = "your profile"', "src/b.py": "from a import WHY\nok = why == WHY"}
    assert repo(text, "--fix") == (1, text)
    assert "src/a.py:1: [kept as WHY" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("`rushes run take --profile vlog --profile-path x`", "`rushes run take --style vlog --style-path x`"),
        ("`uv run rushes run <take> --profile <profile>`", "`uv run rushes run <take> --style <style>`"),
        ('`rushes thread say t --text "a, b and c" --profile vlog`', '`rushes thread say t --text "a, b and c" --style vlog`'),
        ("`cargo build && rushes run take --profile vlog`", "`cargo build && rushes run take --style vlog`"),
        ("The files of `<take>/_rushes/<profile>/out`.", "The files of `<take>/_rushes/<style>/out`."),
        ("Your own profiles, this take's profile, the\nbuilt-in `vlog` profile.", "Your own styles, this take's style, the\nbuilt-in `vlog` style."),
        ("## Profiles\n\nProfiles are files. A list of profiles.", '<a id="profiles"></a>\n\n## Styles\n\nStyles are files. A list of styles.'),
        ("- One\n\n  Your profile.\n\n  - Two\n\n    Your profile.\n\nThe profile.", "- One\n\n  Your style.\n\n  - Two\n\n    Your style.\n\nThe style."),
        ("- **Profile**: one file, a per-profile limit", "- **Style**: one file, a per-style limit"),
        ("Send `x.rushes-profile.toml`.", "Send `x.rushes-style.toml`."),
    ],
)  # fmt: skip
def test_fix_changes_what_is_sure(repo, old, new):
    assert repo({"docs/a.md": old}, "--fix") == (0, {"docs/a.md": new})
    assert repo({"docs/a.md": new}, "--fix") == (0, {"docs/a.md": new})


def test_a_second_run_changes_nothing(repo, capsys):
    """Also over files where some places were left: this script runs again after each of many merges."""
    text = {}
    for i, (name, src) in enumerate(UNSURE):
        sure = {".md": "\n\n## Your profile\n\nThe profile. `rushes profile list`\n", ".py": '\nprint("the profile")\n'}
        text[f"docs/{i}/{Path(name).name}"] = src + sure.get(Path(name).suffix, "")
    code, once = repo(text, "--fix")
    assert code == 1 and once != text
    first = capsys.readouterr().out
    assert repo(once, "--fix") == (1, once)
    again = capsys.readouterr().out
    assert "\n0 changed" in again and [x for x in first.splitlines() if x.startswith("docs/")] != []
    assert len(first.splitlines()) == len(again.splitlines())


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        ("src/a.py", 'print("profile" if n == 1 else "profiles")', 'print("style" if n == 1 else "styles")'),
        ("src/a.py", """say(f"{{'message': 'your profile'}}\")""", """say(f"{{'message': 'your style'}}\")"""),
        ("src/a.py", 'raise E("no such profile")  # noqa: X', 'raise E("no such style")  # noqa: X'),
        (
            "src/a.py",
            """say(f"é {'your profile' if a else b} for the profile\")""",
            """say(f"é {'your style' if a else b} for the style\")""",
        ),
        ("ui/src/a.svelte", "{n === 1 ? 'profile' : 'profiles'}", "{n === 1 ? 'style' : 'styles'}"),
        ("src/a.py", 'd = {"profile": "profiles"}', 'd = {"profile": "profiles"}'),
    ],
)
def test_fix_changes_the_word_and_nothing_beside_it(repo, name, old, new):
    assert repo({name: old}, "--fix") == (0, {name: new})


def test_a_comment_behind_a_command_keeps_its_column(repo):
    old = "```sh\nrushes profile show a --profile-path b    # all\n```"
    assert repo({"docs/a.md": old}, "--fix", "--all", "docs/a.md") == (
        0,
        {"docs/a.md": "```sh\nrushes style show a --style-path b        # all\n```"},
    )


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("src/a.py", 'if x in ("your style", "your profile"): pass'),
        ("src/a.py", 're.compile(r"""no profile named""")'),
        ("src/a.py", 'x.partition("the profile")'),
        ("src/a.py", 'x.replace("your profile", "")'),
        ("src/a.py", 'PAT = r"your profile (\\w+)"'),
        ("ui/src/a.svelte", "{/your profile/.test(m) ? 1 : 2}"),
        ("ui/src/a.ts", "const path = own ? 'profile' : 'profiles';"),
    ],
)
def test_fix_leaves_what_a_program_looks_for(repo, name, text):
    assert repo({name: text}, "--fix") == (1, {name: text})


def test_a_comparison_waits_for_a_person(repo, capsys):
    text = {"src/a.py": 'if "your profile" in why:\n    say("the profile")\n    say("Open your profile.")\n'}
    code, after = repo(text, "--fix")
    assert code == 1 and after["src/a.py"] == text["src/a.py"].replace("the profile", "the style")
    assert "comparison" in capsys.readouterr().out


def test_names_and_folders_the_check_is_asked_for(repo):
    assert repo({"docs/z\u00e9.md": "Your profile."})[0] == 1
    with pytest.raises(SystemExit, match="not found: nosuch"):
        repo({}, "nosuch")
    with pytest.raises(SystemExit, match="not in this repository"):
        repo({}, str(ROOT))


def test_history_is_left_and_a_heading_keeps_its_old_link(repo):
    old = "## Add a profile\n\nThe profile.\n"
    keep = {n: old for n in ("CHANGELOG.md", "docs/design/adr/0001.md", "docs/design/plans/a.md", "tests/a.md")}
    code, after = repo(keep | {"docs/a.md": old}, "--fix")
    assert code == 0 and {n: after[n] for n in keep} == keep
    assert after["docs/a.md"] == '<a id="add-a-profile"></a>\n\n## Add a style\n\nThe style.\n'


def test_the_short_lists_are_reviewed():
    assert all(why for *_x, why in W.OTHER_MEANINGS) and len(W.OTHER_MEANINGS) <= 15


def test_the_first_lines_say_how_to_use_it_after_a_merge():
    said = (W.__doc__ or "").split("from __future__")[0]
    assert "after a merge" in said[:900].lower() and f"{W.MERGING}=1" in said and "check FAILS" in said
    commands = [
        "uv run rushes style schema > src/rushes/data/schema/profile.schema.json",
        "uv run rushes style schema --markdown > docs/profile-reference.md",
        "RUSHES_HUB_URL=none uv run rushes contract --markdown > docs/reference/cli.md",
        "uv run rushes deps docs ",
    ]  # other tests hold these very files against what the commands give
    for command in commands:
        assert command in said, command
        file = command.partition("> ")[2]
        assert not file or (ROOT / file).is_file() and W.GENERATED.fullmatch(file), file


def test_scripts_at_the_top_and_of_ci_are_read():
    for name in ("install.sh", "scripts/a.sh", ".github/scripts/a.sh", "desktop/scripts/a.ps1", "site/install.sh"):
        assert W.READ.fullmatch(name), name


def test_a_link_that_is_kept_is_not_kept_twice(repo):
    text = {"docs/a.md": '<a id="your-profile"></a>\n\n## Your profile\n'}
    assert repo(text, "--fix") == (0, {"docs/a.md": '<a id="your-profile"></a>\n\n## Your style\n'})


def test_old_links_to_headings_still_lead_there():
    """No heading that changed its words lost the address others may have saved."""
    for name, anchor in (
        ("docs/profile-reference.md", "profile-reference"),
        ("docs/profiles.md", "built-in-profiles"),
        ("docs/profiles.md", "where-profiles-live"),
        ("docs/how-to/first-run-profile.md", "share-a-profile"),
        ("docs/stages/cut.md", "profile-keys-it-reads"),
        ("docs/profiles.md", "profiles"),
        ("docs/explanation/house-style.md", "house-style-a-profile-that-edits-like-you"),
        ("docs/how-to/first-run-profile.md", "set-up-rushes-and-make-your-first-profile"),
        ("CONTRIBUTING.md", "add-a-graphics-template-a-card-style"),
        ("CONTRIBUTING.md", "add-a-profile-an-editing-style"),
    ):
        assert f'<a id="{anchor}"></a>' in (ROOT / name).read_text(encoding="utf-8"), (name, anchor)


# ------------------------------------------------------------------------------------------------ the commands
def options(parser) -> dict[str, dict]:
    """``{command: {option: its action}}``, nested commands under their own names."""
    out = {}

    def walk(p, name):
        out[name] = {s: a for a in p._actions for s in a.option_strings}
        for a in p._actions:
            if hasattr(a, "_name_parser_map"):
                for n, child in dict.items(a._name_parser_map):
                    walk(child, f"{name} {n}".strip())

    walk(parser, "")
    return out


def test_every_command_takes_the_old_option_beside_the_new_one():
    seen = 0
    for name, opts in options(build_parser()).items():
        for new, old in (("--style", "--profile"), ("--style-path", "--profile-path")):
            assert (old in opts) == (new in opts and opts[new].dest == old[2:].replace("-", "_")), (name, old)
            if old in opts:
                seen += 1
                assert opts[old].dest == opts[new].dest and type(opts[old]) is type(opts[new])
    assert seen > 40


@pytest.mark.parametrize("flag", ["--style", "--profile", "-p"])
def test_run_reads_the_style_from_each_name(flag):
    a = build_parser().parse_args(["run", "take", flag, "vlog"])
    assert a.profile == "vlog"
    a = build_parser().parse_args(["run", "take"])
    assert a.profile == "talking-head"


def test_the_scripts_take_what_their_pages_say():
    for name, new, old in (
        ("bench_jobs.py", "--style", "--profile"),
        ("bench_skills.py", "--style-path", "--profile-path"),
        ("make_site_replay.py", "--style", "--profile"),
    ):
        text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert f'add_argument("{new}", dest="{old[2:].replace("-", "_")}"' in text and f'add_argument("{old}"' in text, name


def test_repeated_options_add_up_across_both_names():
    p = build_parser()
    a = p.parse_args(["run", "t", "--style-path", "a", "--profile-path", "b"])
    assert a.profile_path == ["a", "b"]
    a = p.parse_args(["project", "delete", "t", "--profile", "x", "--style", "y", "-p", "z"])
    assert a.profile == ["x", "y", "z"]
    assert p.parse_args(["run", "t"]).profile_path == []


def test_help_and_docs_show_only_the_new_names(capsys):
    parser = build_parser()

    def helps(p):
        yield p.prog, p.format_help()
        for a in p._actions:
            if hasattr(a, "_name_parser_map"):
                for child in dict.values(a._name_parser_map):
                    yield from helps(child)

    for prog, text in helps(parser):
        said = re.sub(r"~/\.config/rushes/\s*profiles|\./profiles|rushes profile\b", "", text)
        if prog != "rushes profile":
            assert not re.search(r"\bprofiles?\b", said, re.I), (prog, said)
    page = contract_markdown(parser)
    assert "| `profile` |" not in page and "`--profile`" not in page and "| `style` | stable |" in page
    with pytest.raises(SystemExit):
        main(["nonsense"])
    assert "profile" not in capsys.readouterr().err


def test_the_json_contract_keeps_the_old_names():
    c = contract(build_parser())["commands"]
    assert {"--profile", "--profile-path", "--style"} <= set(c["run"]["flags"])
    assert {"profile", "profile_path"} <= set(c["run"]["inputSchema"]["properties"])  # the fields programs send
    assert c["profile"]["now"] == "style" and "inputSchema" in c["profile"]


def call(capsys, *argv) -> tuple[int, dict]:
    capsys.readouterr()
    code = main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def test_both_commands_give_the_same_answer(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for i, args in enumerate(
        (
            ["list"],
            ["show", "vlog"],
            ["explain", "vlog", "--keys", "cut"],
            ["diff", "vlog", "talking-head"],
            ["validate", "vlog"],
            ["history", "vlog"],
            ["notes", "vlog", "--text", "tight cuts"],
            ["new", "mine", "--extends", "vlog", "--dir", "{dir}"],
        )
    ):
        got = {}
        for word in ("style", "profile"):
            code, env = call(capsys, word, *(a.replace("{dir}", str(tmp_path / f"{word}{i}")) for a in args))
            assert code == 0 and env["command"] == f"{word} {args[0]}", env
            got[word] = json.dumps(env["data"]).replace(f"{word}{i}", "")
        assert got["style"] == got["profile"], args


def test_every_action_is_there_under_both_names():
    parser = build_parser()
    sub = next(a for a in parser._actions if hasattr(a, "_name_parser_map"))._name_parser_map
    nested = next(a for a in sub["style"]._actions if hasattr(a, "_name_parser_map"))._name_parser_map
    flat = next(a for a in sub["profile"]._actions if a.dest == "action").choices
    assert set(nested) - {"audio", "sting"} == {*cli.STYLE_ACTIONS, *cli.STYLE_HUB}
    assert all(name in flat for name in {*cli.STYLE_ACTIONS, *cli.STYLE_HUB})
    assert not set(flat) - set(nested), "a new action of the command belongs in STYLE_ACTIONS (src/rushes/cli.py)"
    # every option of the old command is on the action it is for, with the same default
    every = {a.dest: a.default for a in sub["profile"]._actions if a.dest not in ("help", "action")}
    for name, p in nested.items():
        if name not in ("audio", "sting"):
            missing = set(every) - {a.dest for a in p._actions} - set(p._defaults)
            assert not missing, (name, missing)
    asked = {
        "hub": [],
        "search": ["x"],
        "try": ["a", "b"],
        "fork": ["a", "b"],
        "diff": ["a", "b"],
        "sign-in": [],
        "sign-out": [],
        "list": [],
        "schema": [],
    }
    for name in set(nested) - {"audio", "sting"}:
        words = asked.get(name, ["x"])
        new, old = (vars(parser.parse_args([w, name, *words])) for w in ("style", "profile"))
        rest = {k: v for k, v in new.items() if k in old and k not in ("cmd", "fn")}
        assert rest == {k: v for k, v in old.items() if k not in ("cmd", "fn")}, name
    of_some = {a.dest for name, p in nested.items() for a in p._actions}
    assert set(every) <= of_some


@pytest.mark.parametrize(
    "args", [["hub"], ["sign-out"], ["remove", "nothing"], ["get", "a/b"], ["look", "a/b"], ["update"], ["publish", "x"]]
)
def test_actions_for_shared_styles_answer_the_same(args, mine, capsys, monkeypatch):
    monkeypatch.setenv("RUSHES_HUB_URL", "none")
    (code, new), (old_code, old) = (call(capsys, word, *args) for word in ("style", "profile"))
    assert code == old_code and new["error"] == old["error"] and new["data"] == old["data"], new
    assert (new["error"] or {}).get("kind") != "internal"


def test_a_shortened_option_means_what_it_meant():
    p = build_parser()
    assert p.parse_args(["status", "t", "--s", "cut.max_pause=1"]).set == ["cut.max_pause=1"]
    assert p.parse_args(["profile", "suggest", "a.mp4", "--sty"]).style is True
    with pytest.raises((SystemExit, RushesError)):  # not taken for --style-path
        p.parse_args(["style", "list", "--style", "x"])


@pytest.mark.parametrize(
    "option", ["--profile", "--prof", "--style", "--sty", "--profile=vlog", "--style-path", "--profile-path"]
)
def test_a_brand_folder_takes_no_style(mine, capsys, option):
    """There is nothing it could mean, so it is an error, as it was, and is not taken for --profile-path and left out."""
    (mine / "kit").mkdir()
    (mine / "kit/colors.json").write_text('{"accent": "#ff8800"}', encoding="utf-8")
    try:
        code = main(["style", "import", "kit", "--out", "o", option, *([] if "=" in option else ["vlog"])])
    except SystemExit as e:
        code = e.code
    assert code == 2 and not (mine / "o").exists(), capsys.readouterr()


def test_no_command_takes_the_whole_name_of_an_option_for_another():
    p = build_parser()
    for name in ("--style", "--profile", "--prof", "--sty"):
        with pytest.raises((SystemExit, RushesError)):
            p.parse_args(["style", "show", "vlog", name, "x"])
    assert p.parse_args(["serve", "--profile", "x"]).profile_path == ["x"]  # as main reads it
    # as before there was `rushes style`: the old command read it as short for --profile-path
    assert p.parse_args(["profile", "show", "vlog", "--profile", "x"]).profile_path == ["x"]
    assert p.parse_args(["style", "show", "vlog", "--style-p", "x"]).profile_path == ["x"]


def test_a_style_action_shows_only_its_own_options(capsys):
    with pytest.raises(SystemExit):
        main(["style", "notes", "--help"])
    text = capsys.readouterr().out
    assert "--text" in text and "--rows" in text and "--ask-again" not in text and "--lock" not in text


# ------------------------------------------------------------------------------------------------ files
@pytest.fixture
def mine(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.5\n', encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(("word", "ending"), [("style", ".rushes-style.toml"), ("profile", ".rushes-profile.toml")])
def test_each_command_exports_the_ending_its_scripts_look_for(mine, capsys, word, ending):
    code, env = call(capsys, word, "export", "my-show")
    assert code == 0 and Path(env["data"]["path"]).name == f"my-show{ending}", env
    assert [f.name for f in mine.glob("*.rushes-*")] == [f"my-show{ending}"]
    assert call(capsys, "style", "import", env["data"]["path"], "--dir", str(mine / "got"))[0] == 0
    code, env = call(capsys, word, "export", "my-show", "-o", "given.rushes-style.toml")
    assert code == 0 and Path(env["data"]["path"]).name == "given.rushes-style.toml", env  # a name that was given counts


def test_the_files_of_both_commands_lie_beside_each_other(mine, capsys):
    """They share one lock, which is never replaced unasked."""
    assert call(capsys, "style", "export", "my-show")[0] == 0
    code, env = call(capsys, "profile", "export", "my-show")
    assert code == 2 and "my-show@1.lock.json exists" in env["error"]["message"], env
    code, env = call(capsys, "profile", "export", "my-show", "--yes")
    assert code == 0 and env["data"]["also_replaced"] == [], env  # the same settings: nothing to renew
    a, b = ((mine / f"my-show.rushes-{x}.toml").read_bytes() for x in ("style", "profile"))
    assert a == b
    assert call(capsys, "profile", "export", "my-show")[0] == 2  # but its own file is never replaced unasked


@pytest.mark.parametrize("first", ["style", "profile"])
@pytest.mark.parametrize("then", [["style"], ["profile"], ["style", "-o", "my-show.toml"]])
def test_no_export_leaves_a_file_with_old_settings_beside_a_new_lock(mine, capsys, first, then):
    assert call(capsys, first, "export", "my-show")[0] == 0
    before = {f.name: f.read_bytes() for f in mine.iterdir() if f.is_file()}
    source = mine / "profiles/my-show.toml"
    source.write_text(source.read_text(encoding="utf-8").replace("0.5", "0.7"), encoding="utf-8")
    word, *rest = then
    code, env = call(capsys, word, "export", "my-show", *rest)
    assert code == 2 and f"my-show.rushes-{first}.toml" in env["error"]["message"], env  # says what --yes replaces
    assert before == {f.name: f.read_bytes() for f in mine.iterdir() if f.is_file()}
    code, env = call(capsys, word, "export", "my-show", *rest, "--yes")
    assert code == 0, env
    files = [mine / f"my-show.rushes-{first}.toml", Path(env["data"]["path"])]
    also = [str(files[0].resolve())] if files[0].name != files[1].name else []
    assert env["data"]["also_replaced"] == also
    for i, f in enumerate(files):
        code, env = call(capsys, "style", "import", str(f), "--dir", str(mine / f"got{i}"))
        assert code == 0 and env["data"]["lock"], env
        assert profiles.load(env["data"]["file"]).get("cut.max_pause") == 0.7


def received(mine, capsys, name: str, version: int) -> bytes:
    """A style somebody sent, with a lock of its own."""
    assert call(capsys, "style", "export", "my-show", "-o", "sent.rushes-style.toml")[0] == 0
    text = (mine / "sent.rushes-style.toml").read_text(encoding="utf-8")
    assert "version = 1\n" in text
    (mine / "sent.rushes-style.toml").unlink()
    (mine / name).write_bytes(text.replace("version = 1\n", f"version = {version}\n").encode())
    (mine / "sent@1.lock.json").rename(mine / f"my-show@{version}.lock.json")
    return (mine / name).read_bytes()


OTHERS = {
    "not UTF-8": b'description = "caf\xe9"\n',
    "no TOML": b"= not a style",
    "no style to share": b'extends = "vlog"\n',
    "refused": b'extends = "builtin:vlog"\n[plugins]\nallow = ["x/y"]\n[share]\nversion = 1\n',
    "too deep": b"a = " + b"[" * 3000 + b"]" * 3000 + b"\n",
    "too large": b"# " + b"x" * 100_000 + b"\n",
    "empty": b"",
}


@pytest.mark.parametrize("word", ["style", "profile"])
@pytest.mark.parametrize("yes", [False, True])
@pytest.mark.parametrize("what", OTHERS)
@pytest.mark.parametrize("plain", [False, True])
def test_a_file_that_is_no_shared_style_stays_and_stops_nothing(mine, capsys, word, yes, what, plain):
    other = mine / f"my-show{'' if plain else '.rushes-profile' if word == 'style' else '.rushes-style'}.toml"
    other.write_bytes(OTHERS[what])
    code, env = call(capsys, word, "export", "profiles/my-show.toml", *(["--yes"] if yes else []))
    assert code == 0 and env["data"]["also_replaced"] == [] and env["warnings"] == [], env
    assert other.read_bytes() == OTHERS[what] and Path(env["data"]["path"]).is_file()


@pytest.mark.parametrize("yes", [False, True])
@pytest.mark.parametrize("ending", [".rushes-style.toml", ".toml"])
def test_a_style_of_another_version_has_its_own_lock_and_stays(mine, capsys, yes, ending):
    text = received(mine, capsys, f"my-show{ending}", 7)
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    code, env = call(capsys, "profile", "export", "profiles/my-show.toml", *(["--yes"] if yes else []))
    assert code == 0 and env["data"]["also_replaced"] == [] and env["warnings"] == [], env
    assert (mine / f"my-show{ending}").read_bytes() == text
    if ending != ".toml":
        code, env = call(capsys, "style", "import", f"my-show{ending}", "--dir", str(mine / "got"))
        assert code == 0 and env["data"]["lock"], env


def test_a_file_nobody_may_read_or_that_is_no_file_stops_nothing(mine, capsys, monkeypatch):
    other = mine / "my-show.rushes-style.toml"
    other.mkdir()
    assert call(capsys, "profile", "export", "my-show")[0] == 0
    other.rmdir()
    if hasattr(os, "mkfifo"):
        os.mkfifo(other)  # reading it would wait for ever
        usual = signal.signal(signal.SIGALRM, lambda *_: pytest.fail("the export reads a pipe"))
        signal.alarm(60)
        (mine / "my-show.toml").symlink_to("nowhere")
        assert call(capsys, "profile", "export", "profiles/my-show.toml", "--yes")[0] == 0
        signal.alarm(0)
        signal.signal(signal.SIGALRM, usual)
        other.unlink()
    assert call(capsys, "style", "export", "my-show", "--yes")[0] == 0
    before = other.read_bytes()
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    real = Path.open

    def closed(self, *a, **kw):  # chmod does not stop every user
        if self.name == other.name:
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "open", closed)
    code, env = call(capsys, "profile", "export", "my-show", "--yes")
    monkeypatch.undo()
    assert code == 0 and other.read_bytes() == before, env


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no pipes here")
@pytest.mark.parametrize("name", ["my-show.rushes-profile.toml", "other.toml"])
def test_a_pipe_does_not_stop_an_agent_session_either(mine, capsys, monkeypatch, name):
    """There every style of the folder is read, to see that nothing the person is asked changes."""
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    os.mkfifo(mine / name)
    usual = signal.signal(signal.SIGALRM, lambda *_: pytest.fail("the export reads a pipe"))
    signal.alarm(60)
    code, env = call(capsys, "style", "export", "my-show", "--yes")
    signal.alarm(0)
    signal.signal(signal.SIGALRM, usual)
    assert code == 0, env


def test_a_twin_that_cannot_be_written_is_said_and_the_export_counts(mine, capsys, monkeypatch):
    """The file that was asked for is written by then: that is no failure."""
    assert call(capsys, "style", "export", "my-show")[0] == 0
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    real = cache.atomic_write

    def write(path):
        if Path(path).name == "my-show.rushes-style.toml":
            raise PermissionError(13, "it is open in another program")
        return real(path)

    monkeypatch.setattr(cache, "atomic_write", write)
    code, env = call(capsys, "profile", "export", "my-show", "--yes")
    assert code == 0 and env["data"]["also_replaced"] == [], env
    assert any("my-show.rushes-style.toml" in w and "old settings" in w for w in env["warnings"]), env


def test_a_pair_an_older_rushes_named_twice_still_opens(mine, capsys):
    """`-o x.toml.rushes-profile.toml` made the lock `x@1.lock.json`: both parts of the name went."""
    assert cli._style_name(Path("x.toml.rushes-profile.toml")) == "x"
    code, env = call(capsys, "profile", "export", "my-show", "-o", "x.toml.rushes-profile.toml")
    assert code == 0 and (mine / "x@1.lock.json").is_file(), env
    code, env = call(capsys, "style", "import", "x.toml.rushes-profile.toml", "--dir", str(mine / "got"))
    assert code == 0 and env["data"]["lock"] and (mine / "got/x.toml").is_file(), env
    assert [cli._style_name(Path(n)) for n in ("x.toml", "x", "x.toml.toml", "a.b.rushes-style.toml")] == [
        "x",
        "x",
        "x.toml",
        "a.b",
    ]


@pytest.mark.parametrize("word", ["profile", "style"])
@pytest.mark.parametrize("ending", [".Rushes-Profile.toml", ".RUSHES-STYLE.TOML", ".rushes-style.toml", ".TOML"])
def test_a_renamed_lock_cannot_choose_which_style_to_replace(mine, capsys, word, ending):
    file = f"my-show{ending}"
    received(mine, capsys, file, 1)
    (mine / "my-show@1.lock.json").rename(mine / "sent.lock.json")
    own = mine / "profiles/my-show.toml"
    own.write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    before = own.read_bytes()
    code, env = call(capsys, word, "import", file, "--lock", "sent.lock.json", "--dir", "profiles", "--yes")
    assert own.read_bytes() == before and list(own.parent.iterdir()) == [own]
    assert code == 2 and "nothing changed" in env["error"]["message"].lower(), env


@pytest.mark.parametrize("ending", [".Rushes-Profile", ".RUSHES-STYLE", ".rushes-style", ".toml.rushes-style"])
@pytest.mark.parametrize("other_lock", [False, True])
def test_an_older_export_keeps_its_lock_and_its_name(mine, capsys, monkeypatch, ending, other_lock):
    name = "my-show" + ending
    file = name + ".toml"
    received(mine, capsys, "old.toml", 1)
    (mine / "my-show@1.lock.json").rename(mine / f"{name}@1.lock.json")
    own = mine / "profiles/my-show.toml"
    own.write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    if other_lock:
        assert call(capsys, "style", "export", "my-show", "-o", "my-show.toml")[0] == 0
    (mine / "old.toml").rename(mine / file)
    opened = []
    real = Path.open

    def record(path, *args, **kwargs):
        if path.name.endswith(".lock.json"):
            opened.append(path.name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", record)
    before = own.read_bytes()
    code, env = call(capsys, "profile", "import", file, "--dir", "profiles", "--yes")
    assert code == 0 and env["data"]["lock"] and env["data"]["profile"] == name, env
    assert opened == [f"{name}@1.lock.json"]
    assert own.read_bytes() == before
    assert profiles.load(str(own.with_name(file))).get("cut.max_pause") == 0.5


@pytest.mark.parametrize("stale", [False, True])
def test_two_matching_locks_with_different_names_need_a_choice(mine, capsys, stale):
    file = "my-show.Rushes-Style.toml"
    received(mine, capsys, file, 1)
    old = "my-show.Rushes-Style@1.lock.json"
    shutil.copyfile("my-show@1.lock.json", old)
    if stale:
        (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
        assert call(capsys, "style", "export", "my-show", "-o", "other.toml")[0] == 0
        shutil.copyfile("other.toml", "my-show.toml")
        shutil.copyfile("other.toml", mine / "profiles" / file)
    argv = ["style", "import", file, "--dir", "profiles", "--yes"]
    before = {p: p.read_bytes() for p in (mine / "profiles").iterdir()}
    code, env = call(capsys, *argv)
    assert code == 2 and "--lock" in env["error"]["message"], env
    assert {p: p.read_bytes() for p in (mine / "profiles").iterdir()} == before
    code, env = call(capsys, *argv, "--lock", old)
    assert code == 0 and env["data"]["profile"] == "my-show.Rushes-Style", env


@pytest.mark.parametrize("file", ["my-show.Rushes-Profile.toml", "my-show.rushes-style.toml"])
def test_an_uncertain_name_cannot_replace_a_style_without_a_lock(mine, capsys, file):
    received(mine, capsys, file, 1)
    (mine / "my-show@1.lock.json").unlink()
    own = mine / "profiles/my-show.toml"
    before = own.read_bytes()
    code, env = call(capsys, "style", "import", file, "--dir", "profiles", "--yes")
    assert code == 2 and "nothing changed" in env["error"]["message"].lower(), env
    assert own.read_bytes() == before and list(own.parent.iterdir()) == [own]


@pytest.mark.parametrize("ending", [".Rushes-Style", ".Rushes-Profile", ".rushes-style"])
@pytest.mark.parametrize("old_lock", [False, True])
def test_a_plain_export_left_behind_does_not_hide_the_new_lock(mine, capsys, ending, old_lock):
    received(mine, capsys, "my-show.toml", 1)
    file = f"my-show{ending}.toml"
    if old_lock:
        shutil.copyfile("my-show.toml", file)
        shutil.copyfile("my-show@1.lock.json", f"my-show{ending}@1.lock.json")
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    assert call(capsys, "style", "export", "profiles/my-show.toml", "-o", file, "--yes")[0] == 0
    code, env = call(capsys, "style", "import", file, "--dir", "got")
    assert code == 0 and env["data"]["lock"] and env["data"]["profile"] == "my-show", env
    assert profiles.load(env["data"]["file"]).get("cut.max_pause") == 0.7


def test_a_longer_file_left_behind_does_not_hide_the_old_lock(mine, capsys):
    name = "my-show.Rushes-Profile"
    file = name + ".toml"
    received(mine, capsys, file, 1)
    (mine / "my-show@1.lock.json").rename(mine / f"{name}@1.lock.json")
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    assert call(capsys, "style", "export", "my-show", "-o", "other.toml")[0] == 0
    shutil.copyfile("other.toml", name + ".rushes-style.toml")
    code, env = call(capsys, "style", "import", file, "--dir", "got")
    assert code == 0 and env["data"]["lock"] and env["data"]["profile"] == name, env


def test_a_lock_an_older_rushes_named_after_the_whole_file_is_found(mine, capsys):
    assert call(capsys, "style", "export", "my-show", "-o", "Loud.RUSHES-PROFILE.TOML")[0] == 0
    (mine / "Loud@1.lock.json").rename(mine / "Loud.RUSHES-PROFILE.TOML@1.lock.json")
    code, env = call(capsys, "style", "import", "Loud.RUSHES-PROFILE.TOML", "--dir", str(mine / "got"))
    assert code == 0 and env["data"]["lock"], env
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    assert call(capsys, "style", "export", "my-show", "-o", "Loud.RUSHES-PROFILE.TOML", "--yes")[0] == 0
    code, env = call(capsys, "style", "import", "Loud.RUSHES-PROFILE.TOML", "--dir", str(mine / "got"), "--yes")
    assert code == 0 and env["data"]["lock"], env  # the new lock comes first


@pytest.mark.parametrize(
    ("file", "longer"),
    [
        ("x.toml", "x.toml.toml"),
        ("x.TOML", "x.TOML.toml"),
        ("x.Rushes-Style.Toml", "x.Rushes-Style.Toml.toml"),
        ("x.RUSHES-PROFILE.TOML", "x.RUSHES-PROFILE.TOML.toml"),
        ("x.rushes-style.toml", "x.rushes-style.rushes-style.toml"),
    ],
)
def test_the_lock_of_a_longer_name_is_not_taken_for_this_file(mine, capsys, file, longer):
    assert call(capsys, "style", "export", "my-show", "-o", longer)[0] == 0
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    assert call(capsys, "style", "export", "my-show", "-o", file)[0] == 0
    (mine / "x@1.lock.json").unlink()
    code, env = call(capsys, "style", "import", file, "--dir", str(mine / "got"))
    assert code == 0 and env["data"]["lock"] is None, env


def test_an_ending_in_capitals_is_the_same_ending(mine, capsys):
    code, env = call(capsys, "style", "export", "my-show", "-o", "Loud.RUSHES-STYLE.TOML")
    assert code == 0 and (mine / "Loud@1.lock.json").is_file(), env
    code, env = call(capsys, "style", "import", "Loud.RUSHES-STYLE.TOML", "--dir", str(mine / "got"))
    assert code == 0 and env["data"]["lock"] and (mine / "got/Loud.toml").is_file(), env
    assert main(["style", "export", "my-show", "-o", "Loud.RUSHES-STYLE.TOML", "--yes"]) == 0
    assert "0.4.0b2" in capsys.readouterr().out


@pytest.mark.parametrize("yes", [False, True])
@pytest.mark.parametrize(("folder", "given"), [("out", "out"), ("out", "."), ("out@1.lock.json", "out.rushes-style.toml")])
def test_a_folder_in_the_place_of_the_file_is_named(mine, capsys, folder, given, yes):
    (mine / folder).mkdir()
    code, env = call(capsys, "style", "export", "my-show", "-o", given, *(["--yes"] if yes else []))
    assert code == 2 and "is a folder" in env["error"]["message"], env
    assert [f.name for f in mine.glob("out*")] == [folder]


def test_an_older_export_under_a_plain_name_is_named(mine, capsys):
    """my-show.toml can be a style of the person's own, so it is not replaced; but its lock is gone, and that is said."""
    assert call(capsys, "style", "export", "my-show", "-o", "my-show.toml")[0] == 0
    plain = (mine / "my-show.toml").read_bytes()
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    code, env = call(capsys, "style", "export", "my-show", "--profile-path", "profiles", "--yes")
    assert code == 0 and (mine / "my-show.toml").read_bytes() == plain
    assert any("my-show.toml" in w and "old settings" in w for w in env["warnings"]), env
    code, env = call(capsys, "style", "export", "my-show", "--yes")
    assert code == 0 and len(env["warnings"]) == 1, env  # still so
    assert call(capsys, "style", "export", "my-show", "-o", "my-show.toml", "--yes")[0] == 0
    code, env = call(capsys, "style", "export", "my-show", "--yes")
    assert code == 0 and env["warnings"] == [], env  # the lock is the one of both


def test_an_export_asks_about_every_file_it_writes(mine, capsys, monkeypatch):
    """What an agent session may not change (rushes.profile_proposal) holds for the file with the other ending too."""
    assert call(capsys, "style", "export", "my-show")[0] == 0
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    asked = []
    monkeypatch.setattr(profile_proposal, "keep_what_is_asked", lambda texts, *_: asked.extend(f.name for f in texts))
    assert call(capsys, "profile", "export", "my-show", "--yes")[0] == 0
    assert asked == ["my-show.rushes-profile.toml", "my-show.rushes-style.toml"]


def test_a_link_to_the_exported_file_stays_a_link(mine, capsys):
    assert call(capsys, "style", "export", "my-show")[0] == 0
    link = mine / "my-show.rushes-profile.toml"
    try:
        link.symlink_to("my-show.rushes-style.toml")
    except OSError:
        pytest.skip("no links here")
    (mine / "profiles/my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.7\n', encoding="utf-8")
    code, env = call(capsys, "style", "export", "my-show", "--yes")
    assert code == 0 and link.is_symlink() and env["data"]["also_replaced"] == [], env


def test_the_export_says_what_an_older_rushes_can_open(mine, capsys):
    assert main(["style", "export", "my-show"]) == 0
    text = capsys.readouterr().out
    assert "0.4.0b2" in text and "rushes profile export" in text and "--yes" in text
    assert main(["profile", "export", "my-show"]) == 2  # what the tip is about: the lock of the first one is there
    assert "exists" in capsys.readouterr().err
    assert main(["profile", "export", "my-show", "--yes"]) == 0
    assert "do not know" not in capsys.readouterr().out
    for word in ("style", "profile"):
        with pytest.raises(SystemExit):
            main([word, "export", "--help"])
        assert f"<name>.rushes-{word}.toml" in "".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("word", ["style", "profile"])
@pytest.mark.parametrize("ending", [".rushes-style.toml", ".rushes-profile.toml"])
def test_files_with_either_ending_open_with_their_lock(mine, capsys, word, ending):
    assert call(capsys, "style", "export", "my-show")[0] == 0
    file = (mine / "my-show.rushes-style.toml").rename(mine / f"my-show{ending}")
    code, env = call(capsys, word, "import", str(file), "--dir", str(mine / "got"))
    assert code == 0 and env["data"]["profile"] == "my-show" and env["data"]["lock"], env
    assert (mine / "got/my-show.toml").is_file()
    assert profiles.load(str(file)).get("cut.max_pause") == 0.5  # used where it lies


@pytest.mark.parametrize("ending", [".rushes-style.toml", ".rushes-profile.toml", ".Rushes-Style.toml"])
def test_the_rules_for_files_of_others_hold_for_both_endings(mine, ending):
    bad = mine / f"bad{ending}"
    bad.write_text('extends = "builtin:talking-head"\n[plugins]\nallow = ["matte/x"]\n', encoding="utf-8")
    with pytest.raises(profiles.ProfileError, match="not a valid shared style"):
        profiles.load(str(bad))


def test_style_import_takes_a_brand_folder_or_a_style_file(mine, capsys):
    kit = mine / "kit"
    kit.mkdir()
    (kit / "colors.json").write_text('{"accent": "#ff8800"}', encoding="utf-8")
    code, env = call(capsys, "style", "import", str(kit), "--out", str(mine / "o"), "--name", "demo")
    assert code == 0 and (mine / "o/demo.toml").is_file(), env
    assert call(capsys, "style", "export", "my-show")[0] == 0
    file = str(mine / "my-show.rushes-style.toml")
    code, env = call(capsys, "style", "import", file, "--force")
    assert code == 2 and "--force" in env["error"]["message"]
    code, env = call(capsys, "style", "import", str(kit), "--lock", "x")
    assert code == 2 and "--lock" in env["error"]["message"]
    code, env = call(capsys, "style", "import", str(mine / "nothing"))
    assert code == 2 and "not found" in env["error"]["message"]
    code, env = call(capsys, "style", "import", str(mine / "nothing.toml"))
    assert code == 2 and "style file not found" in env["error"]["message"]
