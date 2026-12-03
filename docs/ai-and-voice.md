# Claude and voice

Both are optional. Without them you can still drive Beni, watch it, record, follow, play games and browse the
gallery. With them, Beni becomes a character: you talk to it, it answers out loud in a voice of its own, and
it can look around, move, film and explore on its own.

| You get… | …with |
|---|---|
| Chat in the **Talk** tab, typed | a Claude API key |
| Spoken replies from Beni's speaker | a Claude key + a TTS server |
| Hold-to-talk, and "Beni Beni" wake word from Beni's own mic | a Claude key + an STT server |
| The soundboard's robot voices, and **Make Beni say…** | a TTS server |

## Add your Claude key

1. Create an API key in the [Anthropic Console](https://console.anthropic.com/). API use is billed by
   Anthropic to your account.
2. Save it in a file on the gateway machine, readable only by you:
   ```sh
   install -d -m 700 ~/.config/beni-gateway
   ( umask 077; printf '%s' 'sk-ant-…your key…' > ~/.config/beni-gateway/anthropic.key )
   ```
3. In `app/deploy/.env`, point the gateway at it:
   ```sh
   BENI_ANTHROPIC_KEY_HOST=/home/you/.config/beni-gateway/anthropic.key
   ```
4. Apply: `docker compose up -d` (from `app/deploy`).

Open **Talk**: the "No Anthropic API key on the gateway" banner is gone, and Beni answers. The key is read at
runtime and never logged, committed or shown in the app.

**Running the gateway without Docker?** Set `ANTHROPIC_API_KEY`, or `BENI_ANTHROPIC_KEY_FILE` to the file's path.

**Android away mode** has its own copy of the key, kept encrypted on the phone. The app syncs it from your
gateway when you open the app at home, or you can type one under **Settings → Away from home → Claude API key**.
See [android-app.md](android-app.md#away-mode).

### Choose the model and how hard it thinks

| Setting (`.env`) | Default | |
|---|---|---|
| `BENI_BRAIN_MODEL` | `claude-opus-5-5` | Any Claude model id. |
| `BENI_BRAIN_EFFORT` | `low` | `low`, `medium`, `high`, `xhigh` or `max`. Low keeps spoken replies snappy. You can also change it in the app: **Talk → More → Personality & voice → Thinking effort**. |
| `BENI_BRAIN_VOICE` | `bf_emma` | The voice used for replies (each personality can bring its own). |

### What Claude can do

Each message runs a short loop in which Claude can use tools on Beni, then answers in character.

- **See:** take a photo and look at it, look around the room, read its own status and senses.
- **Move:** drive a set distance, turn, change height, sit down, do stunts, dance, go back to its charger.
- **Film:** record video, switch camera settings, run a camera move.
- **Follow:** pick a person and follow or watch them.
- **Explore:** map the walls, explore the room, spot and name things, remember places and go to them.
- **Express:** play sounds; its eyes show its mood while it thinks and talks.
- **Run commands:** look up and run Beni's own commands. Anything risky is blocked: network, security,
  firmware, system, storage and every command Beni marks as destructive.

It remembers the last few exchanges of the conversation. Start afresh with **Talk → More → New conversation**.

### Personalities

Ten, each with its own voice and sound: **cheeky** (the default), **tyrant**, **grump**, **computer**,
**curious**, **cute**, **centurion**, **starship**, **butler** and **pirate**. Pick one in **Talk → More →
Personality & voice**, where you can also preview voices, turn mood eyes and the hello-when-connected chime on
or off, and let Beni's own built-in personality take over for a while (**Let Beni be itself**).

<p align="center"><img src="assets/screenshots/web/talk.webp" width="200" alt="A conversation in Talk"> <img src="assets/screenshots/web/talk-personality.webp" width="200" alt="Personality and voice"></p>

### What is sent to Anthropic

Your messages, transcripts of what you said, photos Beni takes when Claude asks it to look, and the robot
status Claude reads. The gateway sends nothing to Mondo Robotics. The gateway keeps a local chat log and the photos
(`brain_log.jsonl` and `brain_shots/` in its data folder).

## Add a voice server

The gateway speaks and listens through **any server on your network with OpenAI-compatible speech endpoints**.
It was built and tested with:

- **TTS:** [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI). The gateway asks for the `kokoro` model
  and lists voices from `/v1/audio/voices`, so use a Kokoro-compatible server.
- **STT:** [speaches](https://github.com/speaches-ai/speaches) (faster-whisper). Any server with
  `/v1/audio/transcriptions` and the model you name should work.

They can run on the gateway machine or another box (a GPU helps Whisper but isn't required). Then in
`app/deploy/.env`:

```sh
BENI_TTS_URL=http://speech.home.arpa:8880/v1/audio/speech
BENI_STT_URL=http://speech.home.arpa:8000/v1/audio/transcriptions
# optional
BENI_TTS_VOICE=af_heart                                  # default voice for "Make Beni say…"
BENI_STT_MODEL=Systran/faster-distil-whisper-large-v3
```

Apply with `docker compose up -d`. Test it from **Drive → Sound → Intercom → Make Beni say…**, then hold the
mic button in **Talk**.

| Setting | Default | |
|---|---|---|
| `BENI_TTS_URL` | `http://stt.home.arpa:8880/v1/audio/speech` | POST `{model: "kokoro", input, voice, response_format: "mp3"}` |
| `BENI_TTS_VOICES_URL` | derived from `BENI_TTS_URL` (`…/v1/audio/voices`) | Voice list for the pickers. |
| `BENI_TTS_VOICE` | `af_heart` | Default voice. |
| `BENI_STT_URL` | `http://stt.home.arpa:8000/v1/audio/transcriptions` | Multipart upload of 16 kHz WAV. |
| `BENI_STT_MODEL` | `Systran/faster-distil-whisper-large-v3` | Model name sent to the STT server. |

## The wake word: "Beni Beni"

With a Claude key and an STT server, Beni can listen on its own microphone. Turn it on with the ear button in
**Talk**, then say "Beni Beni" and your question. After Beni answers you have about 10 seconds to follow up
without the wake word. Saying "stop" always stops it.

Pick the engine in **Settings → Listening & driving**, where you can also set the sensitivity and run
**Test the wake word**:

| Engine | |
|---|---|
| **Vosk** | Included in the gateway image. Works out of the box. |
| **Beni's model** | Beni's own wake-word models, which are part of its firmware and **not included here**. Copy the `.onnx` files into `app/deploy/data/models/kws/` (or `BENI_OWW_MODELS`). Without them the gateway falls back to Vosk. |
| **Both** | Either one can wake Beni. |

<p align="center"><img src="assets/screenshots/web/settings-listening.webp" width="200" alt="Settings, Listening and driving: wake word engine, sensitivity, test and chimes"></p>

## Away from home (Android)

In away mode the phone runs the gateway itself, so it uses the phone's own text-to-speech voices and Android's
speech recognition instead of a speech server, and the Claude key stored on the phone. See
[android-app.md](android-app.md#away-mode).
