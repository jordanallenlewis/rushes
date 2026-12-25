# Threat model: what Rushes protects, and how you can check it

Rushes works on private things: raw recordings, your voice, your screen, the keys of the services you use. This page says
what it guarantees, names the test that holds each guarantee, and says what it does **not** protect you from. Which
features can use the network, and what each one sends, is listed in
[the security policy](../../SECURITY.md#what-can-use-the-network).

## What is worth protecting

| What | Where it is |
|---|---|
| Your recordings and what is said and shown in them | the take folder and its `_rushes` folder |
| Keys of AI services | environment variables; a profile and the settings hold only the name of the variable |
| The studio's token | a file only you can read; the desktop app makes a new one at every start and writes it nowhere |
| Paired devices: tokens and certificates | files only you can read |
| The sign-in for shared styles | a file only you can read |

## Who could try something

| Who | What they can reach |
|---|---|
| A website open in your browser | the studio's address on your computer, but not its token |
| Somebody in your network | nothing by default; the sharing port once you switch on sharing; the studio only if you start it on a network address |
| A device you paired | this computer's processor and graphics chip: it may send work here until you remove the pair |
| Whoever wrote a shared style | the settings a style may hold, and nothing else |
| An AI agent, or text it has read in your transcript | the Rushes tools inside the one folder you gave it |
| An AI service you chose | what you let Rushes send, after the check for secrets |

## What Rushes guarantees

Every line names the test that fails when it is no longer true. `uv run pytest <name>` runs one.
`tests/test_guarantees.py` checks that each test named here exists.

| Guarantee | Held by |
|---|---|
| **Network.** A default run connects to nothing, from a recording with its transcript to the finished video. It only looks for a language model on this same computer. (Without a transcript, the speech model is downloaded the first time.) | `tests/test_guarantees.py::test_a_default_run_connects_to_nothing_but_a_model_on_this_computer` |
| With `llm.provider = "none"` the steps that could ask a model do not even do that. | `tests/test_guarantees.py::test_a_run_without_a_model_connects_to_nothing`, `tests/test_guarantees.py::test_the_whole_edit_with_a_worker_and_no_model_connects_to_the_worker_only` |
| A worker you set up is the only address that is added. | `tests/test_guarantees.py::test_the_whole_edit_with_a_worker_and_no_model_connects_to_the_worker_only`, `tests/test_guarantees.py::test_a_service_you_set_up_is_the_only_one_added` |
| A run never downloads a model from the model list by itself. | `tests/test_models.py::test_run_never_downloads` |
| A downloaded model is used only when its SHA-256 is the expected one. | `tests/test_models.py::test_fetch_verifies_hash` |
| Usage reports are not collected: there is no address, so nothing is written, sent or announced. | `tests/test_telemetry.py::test_the_address_is_empty_and_nothing_happens` |
| The usage reports of ONNX Runtime and of the model downloader are switched off. | `tests/test_guarantees.py::test_the_makers_of_two_libraries_get_no_usage_reports`, `tests/test_library_telemetry.py::test_onnxruntime_is_never_loaded_before_the_switch` |
| **Keys.** A key or token Rushes sends to a service stays out of the log and the records. | `tests/test_secrets_stay.py::test_every_place_that_uses_a_key_or_token_keeps_it_out`, `tests/test_secrets_stay.py::test_a_service_that_repeats_the_key_does_not_get_it_into_a_record_or_the_log` |
| A run whose model server and worker both repeat their keys leaves neither key in the run folder, the event stream, the log or the JSON envelope. | `tests/test_secrets_stay.py::test_a_run_whose_services_repeat_their_keys_leaves_none_of_them_anywhere`, `tests/test_secrets_stay.py::test_the_log_the_envelope_the_events_and_the_run_folder_hold_no_known_key` |
| A key typed into a profile where the name of its variable belongs is refused, and the message does not repeat it. | `tests/test_secrets_stay.py::test_a_key_typed_where_its_variable_belongs_is_refused_and_not_repeated` |
| So is an address of a service with a name, a password or a `?key=` in it. | `tests/test_secrets_stay.py::test_an_address_with_a_key_in_it_is_refused_and_not_repeated` |
| The studio's token is in a file only you can read (not on Windows, where your user folder protects it). The desktop app's is written nowhere. | `tests/test_serve_main.py::test_token_file_mode_is_private`, `tests/test_serve_supervised.py::test_supervised_token_is_never_stored` |
| A program that draws pages, and a plugin, do not get your keys. | `tests/test_closed.py::test_an_unlisted_variable_never_reaches_a_child`, `tests/test_closed.py::test_a_plugin_gets_the_driver_settings_but_no_sign_in_that_shares_their_prefix` |
| **The studio** listens on this computer only, unless you name a private network address. | `tests/test_guarantees.py::test_the_studio_listens_on_this_computer_only_and_asks_for_its_token`, `tests/test_serve_guard.py::test_bind_refuses_public_any_and_names` |
| No address of the studio answers without the token, on this computer or in the network. | `tests/test_guarantees.py::test_no_address_of_the_studio_answers_without_the_token`, `tests/test_serve_runs.py::test_ws_needs_token_host_origin` |
| A website cannot use the studio: other origins and other host names are refused. | `tests/test_serve_api.py::test_bad_origin_403`, `tests/test_serve_api.py::test_bad_host_421` |
| The studio hands out no file from outside the folder you opened, also not through a link. | `tests/test_serve_api.py::test_symlink_escape_refused_on_every_route` |
| **AI services.** Nothing goes to a hosted service when the transcript holds a secret, or was not checked yet. | `tests/test_disclosure.py::test_a_secret_in_the_transcript_means_zero_outbound_calls`, `tests/test_disclosure.py::test_no_transcript_yet_is_unchecked_and_refused` |
| Every way out to a service goes through that check. | `tests/test_disclosure.py::test_every_outbound_call_is_registered_and_gated`, `tests/test_guarantees.py::test_an_image_service_on_the_internet_is_not_asked_about_a_take_with_a_secret`, `tests/test_disclosure.py::test_unicode_phrase_visible_to_disclosure` |
| An agent cannot change where text is sent or which key is used. | `tests/test_agent.py::test_llm_credential_exfiltration_is_refused_before_any_child` |
| **Paired devices.** A code works once, for two minutes, for three tries. | `tests/test_lan_pairing.py::test_pairing_refuses_wrong_expired_and_reused_codes`, `tests/test_guarantees.py::test_a_pairing_code_ends_after_two_minutes` |
| A paired device is spoken to only with the certificate it had when you paired it. | `tests/test_lan_pairing.py::test_a_changed_certificate_is_refused` |
| A removed pair is refused at once. | `tests/test_lan_pairing.py::test_a_removed_pair_is_refused` |
| A worker on a public address gets nothing unless you say it is yours. | `tests/test_remote_disclosure.py::test_a_public_worker_is_refused_before_any_request` |
| **Shared styles.** The list of styles counts only with the right signature, and never goes back to an older one. | `tests/test_hub_index.py::test_a_list_that_is_not_the_hubs_is_refused`, `tests/test_hub_index.py::test_the_list_never_goes_back_even_with_an_empty_cache` |
| Importing a shared style that sets a program, an address or a file is refused. | `tests/test_share_safety.py::test_a_style_is_refused_and_says_why` |
| **Your video.** The finished files repeat nothing the camera wrote into the recording, such as the place or the owner. | `tests/test_e2e.py::test_no_output_repeats_what_the_phone_wrote_into_the_take` |
| An upload is private unless you confirm that it is public. | `tests/test_publish.py::test_privacy_always_explicit_default_private`, `tests/test_publish.py::test_public_needs_confirmation`, `tests/test_guarantees.py::test_an_upload_is_sent_as_private_and_a_public_answer_is_an_error` |

The first guarantee is measured, not read from the code: the test runs the whole edit and writes down every address the
run asks for. Where `strace` is installed it sees every program of the run. Without it, it sees the Python programs, but
not ffmpeg and not the few programs Rushes starts with an empty environment. The whole edit takes minutes, so it is
tested after a merge; shorter runs up to the plan are tested on every pull request.

The history of this repository is searched for keys and tokens with gitleaks on every pull request
(`scripts/scrub_check.sh`).

## What Rushes does not protect you from

- **Rushes is not a sandbox.** ffmpeg, plugins, your agent program and Rushes itself run with your rights. Treat a project
  folder, a plugin or an add-on from a stranger like a program from a stranger. Keep ffmpeg up to date.
- **Somebody who already uses your account on this computer** can read what you can read, the tokens too.
- **What a service does with what it gets.** Rushes decides what is sent, not what happens there.
- **A device you paired** is trusted with your recordings and with work on this computer. Pair only devices that are
  yours or that you would lend this computer to.
- **A network you do not trust.** The worker named by `RUSHES_REMOTE_URL` and a studio on a network address speak plain
  HTTP. Pair devices instead: that connection is encrypted.
- **A secret the check does not know.** The check for secrets and private passages finds known shapes and the words you
  list. Look at a video before you publish it.
- **A key shown in another form.** Rushes takes out a key as it was given. A service that answers with half of it, or with
  the key encoded, is not caught. A real key has 16 characters or more. One of 8 to 15, which people give to a server of
  their own, is taken out of the log and of error messages, but not out of whole files, where it may be the name of a
  folder. A shorter one, or a word of fewer than 24 letters with no digit in it (`not-needed`), counts as no key. A key that is
  also the name of the folder or file you edit stays in the files of that run: choose a random one. A key in
  the path of an address, in the name of a model, or one that looks like the name of a variable cannot be told from an
  ordinary one.

Found a hole? [Report it privately](../../SECURITY.md#reporting-a-vulnerability), please, not in an issue.
