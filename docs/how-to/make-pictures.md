# Make a picture on the storyboard

1. Choose a part and click **Make a picture**. Pick **Clip**, **Photo** or **Drawing**.
2. Edit the suggested request. Rushes starts with the missing shot or what the speaker says.
   Your profile supplies the look through `style.notes` and, for drawings, `scenes.style`.
   **Same look as** lets you pick an earlier version. Services that accept a reference get the still
   or the first frame of the clip. Other services get the look in words.
3. Pick **2**, **3** or **4** versions. Check the service, computer, estimated time and cost beside the button.
   The first time, Rushes shows the service timeout. Later estimates use recent timings on this computer.
4. Click **Make 3 clips** or the corresponding button. Keep editing while they run.
   **Stop** keeps finished versions. A service that cannot cancel a request may still finish it and charge for it.
5. Compare the versions side by side. Click one to enlarge it. **Make others** and **Change the request**
   keep earlier versions. **Use it** adds your choice as an ordinary edit. Start it on a word, change its length,
   remove it or undo the change. A clip can play up to its own length.

Versions live in `_rushes/.made` in the project. Remove a version from the edit before deleting it.
Rushes keeps files needed for undo. Deleting an unused version can remove its file permanently.

## Set up a service

Rushes prefers free services on this computer, then on [paired computers](two-computers.md).
For a local graphics card, follow [the WanGP setup](wangp.md) and add the service to your profile.
For a paired graphics card, use the address of the WanGP service on that computer.

```toml
[generate.providers."local:wangp"]
url = "http://127.0.0.1:8000"
timeout_s = 1800.0
```

For an [image service](../generate.md#provider-reference), list it in your profile and choose it in the studio.
Set the price per picture in the billing currency. Use zero only for a free service.
Without a price, an image API can cost money even if its address is on this computer.

```toml
[generate]
enabled = true
preference = ["api:openai-compatible"]

[generate.providers."api:openai-compatible"]
model = "gpt-image-model"
base_url_env = "MY_IMAGE_API_URL"
api_key_env = "MY_IMAGE_API_KEY"
price = 0.04
currency = "USD"
```

## Review and disclosure

Before offering a version, Rushes checks for jumps and frozen clips, and for writing if a local reader
is installed. A vision model can also spot logos, broken anatomy and impossible motion such as water
running uphill. A model on another computer needs `llm.frames = true` and the transcript privacy check.
The studio reports missing checks and describes a doubt under the version. Watch the whole clip before choosing it.

The finished video's `work/decisions.json`, **Outputs → Title, description, tags** and `out/meta.json` name
the generated pictures it shows, with their service, request and seed when available. Each Short has its own
record. Unused previews stay out of these details. The upload uses the existing generated-media flag.
An explicit `publish.synthetic_media` choice takes precedence. The request stays out of the public description.

## Terminal and MCP

```bash
rushes storyboard picture harbour --part 3 --plan
rushes storyboard picture harbour --part 3 --kind clip --request "Fog over the harbour wall" --versions 3
rushes storyboard pictures harbour --part 3
rushes look harbour --file made-001-fog-over-the-harbour-wall.mp4
rushes storyboard edit harbour --do '[{"do":"picture","part":3,"file":"made-001-fog-over-the-harbour-wall.mp4","word":"wall"}]'
```

Use `--suggest` for a new suggestion, `--like FILE` for a reference, `--seconds` for a clip's length
and `--service ID` to select a service. While a job runs, use `rushes storyboard pictures harbour --stop`
in another terminal. Add `--job ID` to stop only one request. Use `--delete FILE` or `--restore FILE` on
the same command to manage versions. Restore works while the file is still available.

For MCP, allow a free local or paired service under **Settings → AI services**, or list the choices with
`rushes mcp --services` and use `rushes mcp --allow` with the listed key. Use `rushes_storyboard_picture`
with `plan`, `suggest`, `make`, `list`, `stop`, `delete` or `restore`. Set `background` to true for `make`
and follow it with `rushes_progress`. Compare the files with `rushes_look` and choose one through
`rushes_storyboard_edit` with the same picture change as above.
