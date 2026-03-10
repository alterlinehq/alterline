<!-- PROJECT LOGO -->
<p align="center">
  <a href="https://github.com/alterlinehq/alterline">
    <h3 align="center">Alterline</h3>
  </a>

  <p align="center">
    Real-time voice anonymization infrastructure for everyone.
    <br />
    <a href="https://github.com/alterlinehq/alterline/blob/main/docs"><strong>Read the docs »</strong></a>
    <br />
    <br />
    <a href="https://www.alterline.co">Try it</a>
    ·
    <a href="https://github.com/alterlinehq/alterline/discussions">Discussions</a>
    ·
    <a href="https://github.com/alterlinehq/alterline/issues">Issues</a>
    ·
    <a href="https://www.alterline.co/contact/sales">Commercial Inquiries</a>
  </p>
</p>

<p align="center">
  <a href="https://github.com/alterlinehq/alterline/stargazers"><img src="https://img.shields.io/github/stars/alterlinehq/alterline" alt="GitHub Stars"></a>
  <a href="https://github.com/alterlinehq/alterline/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-AGPLv3-purple" alt="License"></a>
  <a href="https://github.com/alterlinehq/alterline/pulse"><img src="https://img.shields.io/github/commit-activity/m/alterlinehq/alterline" alt="Commits per month"></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/Pricing-Free-brightgreen" alt="Free">
</p>

---

## About the Project

**Alterline** is open-source, self-hosted voice anonymization infrastructure. Every speaker's voice is replaced with synthetic speech in real time — raw audio never leaves their private room. Drop it into any voice communication stack with a single API call.

No user ever hears another user's real voice. Anonymity is enforced structurally, not by policy.

### How it works

```
alice (user:alice)               bob (user:bob)
      ↓ mic                            ↓ mic
 agent:alice                      agent:bob
      ↓ STT → TTS                      ↓ STT → TTS
      ↓ synthetic voice                ↓ synthetic voice
           ↘                      ↙
            line:abc123 (shared room)
                 ↑
        alice & bob hear only synthetic audio
```

Each user publishes to their own private room. A dedicated bridge agent performs speech-to-text, then text-to-speech, and publishes the synthetic voice to a shared line room. Users only ever subscribe to synthetic audio.

### Built With

- [LiveKit](https://livekit.io) — WebRTC infrastructure
- [AssemblyAI](https://www.assemblyai.com) — Streaming speech-to-text
- [Cartesia](https://cartesia.ai) — Low-latency neural TTS
- [Flask](https://flask.palletsprojects.com) — HTTP API server
- [Python 3.10+](https://python.org)

---

## Getting Started

### Prerequisites

- Python 3.10 or higher
- `pipenv`
- A [LiveKit](https://livekit.io) server (cloud or self-hosted)
- An [AssemblyAI](https://www.assemblyai.com) API key
- A [Cartesia](https://cartesia.ai) API key

### Setup

1. **Clone the repository**

   ```sh
   git clone https://github.com/alterlinehq/alterline.git
   cd alterline
   ```

2. **Install dependencies**

   ```sh
   pipenv install
   pipenv shell
   ```

3. **Configure environment**

   ```sh
   cp .env.example .env
   ```

   Open `.env` and fill in your credentials:

   ```env
   LIVEKIT_URL=wss://your-livekit-instance.livekit.cloud
   LIVEKIT_API_KEY=your_api_key
   LIVEKIT_API_SECRET=your_api_secret
   ASSEMBLYAI_API_KEY=your_assemblyai_key
   CARTESIA_API_KEY=your_cartesia_key
   ```

4. **Start the server**

   ```sh
   python app.py
   ```

   The server starts on `http://localhost:4001`.

5. **Test with the CLI**

   ```sh
   # Connect solo (no line)
   python alterline.py connect --user alice

   # Create a line and connect
   python alterline.py connect --user alice --create-line

   # Join an existing line
   python alterline.py connect --user bob --line abc123def
   ```

---

## Lines

**Lines** are how you group users together. Users in the same line hear each other's anonymized voices. Users in different lines are completely isolated.

```sh
# User 1 — create a line
python alterline.py connect --user alice --create-line
# → Line created: abc123def

# User 2 — join the line
python alterline.py connect --user bob --line abc123def
```

Or via the API:

```sh
# Create a line
curl -X POST http://localhost:4001/api/lines/create \
  -H "Content-Type: application/json" \
  -d '{"user_id": "alice"}'

# Connect with a line
curl -X POST http://localhost:4001/api/users/connect \
  -H "Content-Type: application/json" \
  -d '{"user_id": "bob", "line_id": "abc123def"}'
```

---

## API Reference

### Users
| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/users/connect` | Connect a user and start their bridge agent |
| `POST` | `/api/users/:id/disconnect` | Disconnect a user |
| `GET` | `/api/users` | List active users |
| `GET` | `/api/users/:id/peers` | Get a user's peers |

### Lines
| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/lines/create` | Create a new line |
| `POST` | `/api/lines/:id/join` | Join an existing line |
| `GET` | `/api/lines/:id` | Get line info |
| `GET` | `/api/lines` | List all active lines |

Full documentation is in the [`/docs`](./docs) folder.

---

## Self-Hosting

### Docker

```sh
docker build -t alterline .
docker run -p 4001:4001 --env-file .env alterline
```

### Fly.io

```sh
fly launch
fly secrets import < .env
fly deploy
```

### Storage

Alterline supports swappable storage backends:

| Backend | Config | Use case |
|---------|--------|----------|
| In-memory | `STORAGE_TYPE=memory` | Development, single instance |
| Redis | `STORAGE_TYPE=redis` | Production, multi-instance |

```env
# Redis
STORAGE_TYPE=redis
REDIS_HOST=localhost
REDIS_PORT=6379
```

---

## Commercial Use

For commercial licensing, enterprise deployments, or custom integrations, contact our sales team.

<a href="https://www.alterline.co/contact/sales"><img src="https://img.shields.io/badge/Contact%20Sales-alterline.co-0D9373" alt="Contact Sales"></a>

---

## Contributing

Pull requests are welcome. For significant changes, please open an issue first to discuss the approach.

1. Fork the repository
2. Create your feature branch (`git checkout -b feature/my-feature`)
3. Commit your changes (`git commit -m 'Add my feature'`)
4. Push to the branch (`git push origin feature/my-feature`)
5. Open a pull request

---

## License

Distributed under the AGPLv3 License. See [`LICENSE`](./LICENSE) for details.
